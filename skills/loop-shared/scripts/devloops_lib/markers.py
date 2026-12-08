"""Loop comment markers, owner comments, and owner answers. One parser for every loop.

A loop comment starts with `<!-- <loop>: ... -->` (an optional UTF-8 BOM and
whitespace may come first). Every comment that a loop posts starts with a
marker. A comment without a marker is a human comment. It is an owner comment
when the loop account (`me`, which the owner may share) or a repository owner,
member, or collaborator wrote it, and the author is not a bot.

Markers:
  gatekeeper-loop: verdict=changes-requested|clean|approve round=R head=SHA
  gatekeeper-loop: ask-owner round=R head=SHA
  gatekeeper-loop: merged head=SHA
  gatekeeper-loop: issue-validation verdict=validated|rejected
  gatekeeper-loop: note
  worker-loop: response round=R head=SHA
  worker-loop: needs-owner
  qa-loop: post-merge check=NAME [build=SHA]   (qa issues and their comments)
  pm-loop: close-complete

Only markers that `me` wrote count. A quoted marker (not at the start) does not.

Owner labels (#108): `blocked:owner` stops all work on the item until the owner
answers in a comment or removes the label. `decision:owner` asks the owner to
set a criterion; the loops continue on the draft and no queue excludes it.
The worker question marker keeps its historical name `needs-owner`. The
gatekeeper asks the owner with `ask-owner` plus the `blocked:owner` label
(#113); it is a question, not a verdict, and does not consume a review round.
"""
from __future__ import annotations

import re
from typing import Iterable

from devloops_lib.forge.models import PrComment

LOOPS = ("gatekeeper-loop", "worker-loop", "qa-loop", "pm-loop", "producer-loop")
START_MARKER = re.compile(r"^(?:\ufeff)?\s*<!--\s*(" + "|".join(LOOPS) + r"):\s*(.*?)\s*-->")

BLOCKED_OWNER_LABEL = "blocked:owner"
DECISION_OWNER_LABEL = "decision:owner"
WORKER_DONE_LABEL = "worker:done"
OWNER_ASSOCIATIONS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})

GATEKEEPER_VERDICTS = frozenset({"changes-requested", "approve", "clean"})
ASK_OWNER = "ask-owner"
ASK_OWNER_MARKER = re.compile(r"^(?:\ufeff)?\s*<!--\s*gatekeeper-loop:\s*ask-owner\b")
WORKER_KINDS = frozenset({"response", "needs-owner"})


def marker(loop: str, text: str) -> str:
    """The marker line for a new comment."""
    if loop not in LOOPS:
        raise ValueError(f"unknown loop: {loop}")
    return f"<!-- {loop}: {text} -->"


def is_marked(comment: PrComment) -> bool:
    return START_MARKER.match(comment.body or "") is not None


def _fields(marker_text: str) -> dict[str, str]:
    return dict(kv.split("=", 1) for kv in marker_text.split() if "=" in kv)


def parse_markers(comments: Iterable[PrComment], me: str) -> tuple[list[dict], list[dict]]:
    """(gatekeeper verdict markers, worker markers), oldest first, written by `me` only.

    Each entry has the marker fields (`verdict`, `head`, `round`, ...) and the
    comment `createdAt` and `url`. Worker entries also have `kind` and `body`.
    """
    verdicts: list[dict] = []
    worker: list[dict] = []
    for comment in comments:
        match = START_MARKER.match(comment.body or "")
        if comment.author != me or not match:
            continue
        text = match.group(2)
        entry = {**_fields(text), "createdAt": comment.created_at, "url": comment.url}
        kind = (text.split() or [""])[0]
        if match.group(1) == "gatekeeper-loop":
            if kind.startswith("verdict=") and entry.get("verdict") in GATEKEEPER_VERDICTS:
                verdicts.append(entry)
        elif match.group(1) == "worker-loop" and kind in WORKER_KINDS:
            worker.append({**entry, "kind": kind, "body": comment.body or ""})
    return verdicts, worker


def is_owner_comment(comment: PrComment, me: str) -> bool:
    if comment.author.endswith("[bot]") or is_marked(comment):
        return False
    return comment.author == me or comment.association in OWNER_ASSOCIATIONS


def owner_comments(comments: Iterable[PrComment], me: str, since: str | None = None) -> list[dict]:
    """Owner comments newer than `since`, oldest first."""
    return [
        {"author": c.author, "createdAt": c.created_at, "url": c.url, "body": c.body}
        for c in comments
        if is_owner_comment(c, me) and (since is None or c.created_at > since)
    ]


def owner_answer(comments: list[PrComment], me: str) -> dict | None:
    """The first owner comment after the latest question to the owner, or None.

    A question is a worker `needs-owner` marker or a gatekeeper `ask-owner`
    marker (#113).
    """
    _, worker = parse_markers(comments, me)
    asked = [w["createdAt"] for w in worker if w["kind"] == "needs-owner"]
    asked += [c.created_at for c in comments
              if c.author == me and ASK_OWNER_MARKER.match(c.body or "")]
    if not asked:
        return None
    answers = owner_comments(comments, me, max(asked))
    return answers[0] if answers else None


def ask_owner_answered(comments: list[PrComment], me: str, after: str | None = None) -> bool:
    """True when a gatekeeper `ask-owner` newer than `after` has an owner answer after it (#113).

    Only the gatekeeper's `ask-owner` counts here; an answer to a worker
    `needs-owner` question stays on the worker path. `after` bounds the
    question by the caller's event: an answered question older than it has
    already been acted on and must not fire again, or a verdict posted after
    the answer would route the PR back to `review` forever.
    """
    asked = [c.created_at for c in comments
             if c.author == me and ASK_OWNER_MARKER.match(c.body or "")
             and (after is None or c.created_at > after)]
    return bool(asked) and bool(owner_comments(comments, me, max(asked)))


# Every label the loops read or write. `doctor.py --labels` creates the missing
# ones. `auto:<task>` labels are created when the producer files the first issue.
LABELS = {
    "approved": "Owner approved this issue for the worker",
    "auto:producer": "Filed by producer-loop",
    "validated": "Gatekeeper validated this producer issue",
    "rejected": "Gatekeeper rejected this producer issue",
    "gatekeeper:review-clean": "Gatekeeper review is clean; waiting for CI",
    "gatekeeper:changes-requested": "Gatekeeper requested changes",
    "gatekeeper:approved": "Gatekeeper approved the current head",
    WORKER_DONE_LABEL: "Worker addressed the review; gatekeeper reviews again",
    BLOCKED_OWNER_LABEL: "Work is stopped until the owner acts: answer in a comment or remove the label",
    DECISION_OWNER_LABEL: "A loop asks the owner to set a criterion and continues on the draft; no queue excludes this label",
}
