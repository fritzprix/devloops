#!/usr/bin/env python3
"""Who acts on each of my open PRs: the one decider for worker-loop and gatekeeper-loop. Read-only.

Rules, in this order:
1. A draft PR gets no work (`draft`).
2. Failing CI on the head goes to the worker (`fix-ci`). An open blocker,
   `blocked:owner`, and the last verdict do not stop it.
3. An open blocker of a closing issue parks the PR (`blocked`).
4. `blocked:owner` without an owner answer parks the PR (`wait-owner`).
5. A merge conflict goes to the worker (`resolve-conflict`).
6. Every blocked-by link of a closing issue is closed, the newest `clean`
   marker is at the head, and the head is behind the base (`behind_by` above
   zero): the worker rebases onto the base and pushes (`rebase`, #68). The
   push makes the head new and the branch up to date, so the rule is false
   until the base moves again or another blocker closes; a link that was
   already closed before the work started never triggers it. An open blocker
   still parks the PR (`blocked`) and `blocked:owner` still wins, so a parked
   PR resumes when its blocker closes or the owner answers.
7. A `changes-requested` verdict at the head goes to the worker
   (`address-gatekeeper`) until the PR has the `worker:done` label.
8. Pending CI waits (`wait-ci`). A required check with no green result is pending.
9. When the PR has an update after the last gatekeeper verdict, the gatekeeper
   reviews it. An update is a new head commit, an owner comment, `worker:done`,
   or green CI after a `clean` verdict (the gatekeeper can approve only then).
   When the worker declined the same `G` item twice, the gatekeeper escalates.
10. An `approve` verdict at the head with green CI and no `blocked:owner` label
   goes to the gatekeeper (`merge`). `merge.py` merges at that head only.
11. Without an update, `clean` waits for CI and `escalate` waits for the owner.

`action` (each action belongs to one loop at most, so no PR goes to both):
  review              gatekeeper  Not reviewed yet, or an update after the last verdict.
  escalate            gatekeeper  The worker declined the same `G` item twice.
  merge               gatekeeper  Approved at the head, CI green, no `blocked:owner`.
  address-gatekeeper  worker      `changes-requested` at the head, without `worker:done`.
  resolve-conflict    worker      The PR has a merge conflict.
  fix-ci              worker      A CI check failed on the head.
  rebase              worker      Every blocked-by link of a closing issue is
                                  closed, the `clean` marker is at the head,
                                  and the head is behind the base.
  wait-ci             -           CI runs on the head, or the last verdict is `clean`.
  wait-owner          -           `blocked:owner` without an owner answer, or an `escalate` verdict.
  blocked             -           A closing issue has an open blocker.
  draft               -           The PR is a draft.
  error               -           A forge lookup failed for this PR. Both loops skip it.

CI counts only `gatekeeper.required_checks` when the list is set, from the
latest run of each workflow (`ci_checks`). Labels show state and trigger CI;
the markers decide (D-024).

Usage: pr_state.py [--pr N]   (prints one JSON entry per PR)
"""
from __future__ import annotations

import argparse
import json
import re
import sys

from devloops_lib.forge.base import Forge, ForgeError
from devloops_lib.forge.models import CI_FAILURE, CI_PENDING, CiSummary, PrComment, PullRequest
from devloops_lib.issue_deps import pr_blockers
from devloops_lib.markers import BLOCKED_OWNER_LABEL, WORKER_DONE_LABEL, owner_answer, owner_comments, parse_markers

GATEKEEPER_ACTIONS = frozenset({"review", "escalate", "merge"})
WORKER_ACTIONS = frozenset({"address-gatekeeper", "resolve-conflict", "fix-ci", "rebase"})
DECLINED_ITEM = re.compile(r"\*\*(G\d+\.\d+)\*\*[^\n]*?\bdeclined\b", re.I)


def declined_twice(bodies: list[str]) -> list[str]:
    """`G` items that two worker responses declined."""
    counts: dict[str, int] = {}
    for body in bodies:
        for item in set(DECLINED_ITEM.findall(body)):
            counts[item] = counts.get(item, 0) + 1
    return sorted(item for item, n in counts.items() if n >= 2)


def clean_at_head(verdicts: list[dict], head: str) -> bool:
    """True when the newest `clean` marker is for `head` and no verdict came after it."""
    clean = next((v for v in reversed(verdicts) if v["verdict"] == "clean"), None)
    if clean is None or clean.get("head") != head:
        return False
    return not any(v["createdAt"] > clean["createdAt"] for v in verdicts)


def decide(
    pr: PullRequest, comments: list[PrComment], ci: CiSummary, me: str, open_blockers: list[int],
    blockers: list[int] | None = None, behind: int | None = None,
) -> tuple[str, str]:
    """Return (action, reason) for one PR. See the module docstring.

    `open_blockers` are the open blocked-by links of the closing issues; `blockers`
    are all of them, open and closed (#68). `behind` is the number of base commits
    the head does not have, or `None` when the forge cannot answer. `rebase` needs
    one above zero, so a link that closed before the work started, and a second
    `clean` after a real rebase, both leave the PR alone.
    """
    labels = set(pr.labels)
    verdicts, worker = parse_markers(comments, me)
    last = verdicts[-1] if verdicts else None
    head = pr.head_sha

    if pr.is_draft:
        return "draft", "draft PR"
    if ci.state == CI_FAILURE:
        return "fix-ci", f"CI failed on the head ({', '.join(ci.failing)})"
    if open_blockers:
        return "blocked", f"open blocker #{', #'.join(map(str, open_blockers))}"
    if BLOCKED_OWNER_LABEL in labels and owner_answer(comments, me) is None:
        return "wait-owner", f"{BLOCKED_OWNER_LABEL}; the owner answers first"
    if pr.mergeable is False:
        return "resolve-conflict", "merge conflict"
    if blockers and not open_blockers and behind and clean_at_head(verdicts, head):
        return "rebase", (f"blocker #{', #'.join(map(str, blockers))} closed and the head is "
                          f"{behind} commit(s) behind {pr.base_ref}; rebase onto the base")
    done = WORKER_DONE_LABEL in labels
    if last is not None and last["verdict"] == "changes-requested" and last.get("head") == head and not done:
        return "address-gatekeeper", "changes requested; the worker answers"
    if ci.state == CI_PENDING:
        return "wait-ci", f"CI pending on the head ({', '.join(ci.pending)})"
    if last is None:
        return "review", "not reviewed yet"
    if last.get("head") != head:
        return "review", "new head after the last verdict"
    if owner_comments(comments, me, last["createdAt"]):
        return "review", "owner comment after the last verdict"
    if done:
        escalated = max((v["createdAt"] for v in verdicts if v["verdict"] == "escalate"), default="")
        declined = declined_twice([w["body"] for w in worker
                                   if w["kind"] == "response" and w["createdAt"] > escalated])
        if declined:
            return "escalate", f"the worker declined {', '.join(declined)} twice"
        return "review", f"{WORKER_DONE_LABEL} after the last verdict"
    if last["verdict"] == "clean":
        return "review", "CI green after the clean verdict"
    if last["verdict"] == "approve":
        if BLOCKED_OWNER_LABEL in labels:
            return "wait-owner", f"approved, but {BLOCKED_OWNER_LABEL} is set"
        return "merge", "approved at the head and CI green"
    if last["verdict"] == "escalate":
        return "wait-owner", "escalated; the owner answers in a comment"
    return "wait-ci", "changes requested; waiting for the worker"


def summarize(forge: Forge, number: int, me: str, required_checks: list[str]) -> dict:
    """One entry. A forge failure gives action `error` for this PR only."""
    try:
        pr = forge.get_pr(number)
        comments = forge.list_comments(number)
        ci = forge.ci_status(pr, required_checks=required_checks)
        links = pr_blockers(forge, pr)
    except (ForgeError, ValueError) as e:
        return {"number": number, "action": "error", "reason": str(e)}
    open_blockers = [b.number for b in links if b.state == "open"]
    try:
        # One extra read, and only for a PR that could be due for a rebase (#68).
        behind = forge.behind_by(pr) if links and not open_blockers else None
    except (ForgeError, ValueError) as e:
        return {"number": number, "action": "error", "reason": str(e)}
    action, reason = decide(pr, comments, ci, me, open_blockers, [b.number for b in links], behind)
    verdicts, _ = parse_markers(comments, me)
    escalated = max((v["createdAt"] for v in verdicts if v["verdict"] == "escalate"), default="")
    reviewed = [v for v in verdicts if v["verdict"] != "escalate"]
    return {
        "number": pr.number,
        "action": action,
        "reason": reason,
        "round": 1 + sum(1 for v in verdicts if v["verdict"] != "clean" and v["createdAt"] > escalated),
        "head": pr.head_ref,
        "headSha": pr.head_sha,
        "reviewedHead": reviewed[-1].get("head") if reviewed else None,
        "lastVerdict": verdicts[-1]["verdict"] if verdicts else None,
        "base": pr.base_ref,
        "ciState": ci.state,
        "ciFailing": ci.failing,
        "ciPending": ci.pending,
        "labels": sorted(pr.labels),
        "title": pr.title,
        "url": pr.url,
    }


def queue(forge: Forge, me: str, required_checks: list[str], only: int | None = None) -> list[dict]:
    """Entries for my open non-draft PRs, oldest first."""
    if only:
        numbers = [only]
    else:
        numbers = sorted(p.number for p in forge.list_prs(state="open", author=me, limit=200) if not p.is_draft)
    return [summarize(forge, n, me, required_checks) for n in numbers]


def default_queue(only: int | None = None) -> list[dict]:
    """`queue` for the repository of the current directory, with its config."""
    from devloops_lib.config import load_config, validate_required_checks
    from devloops_lib.forge import get_forge

    cfg = load_config()
    forge = get_forge(cfg)
    return queue(forge, forge.whoami(), validate_required_checks(cfg), only)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pr", type=int, help="Only this PR number")
    args = parser.parse_args(argv)
    try:
        entries = default_queue(only=args.pr)
    except ForgeError as e:
        sys.stderr.write(f"pr_state forge error: {e}\n")
        return 3
    print(json.dumps(entries, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    from devloops_lib.config import run_main

    run_main(main)
