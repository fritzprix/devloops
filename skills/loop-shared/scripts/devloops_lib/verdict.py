#!/usr/bin/env python3
"""Post one gatekeeper comment with its marker, and set the verdict labels.

  verdict.py N --verdict changes-requested|clean|approve --round R --body-file F
  verdict.py N --ask-owner --round R --body-file F
  verdict.py N --note --body-file F

The marker names the current head, read here. `approve` is refused unless CI
is green at that head (every required check has a green result). Labels after
each verdict:

  changes-requested  + gatekeeper:changes-requested   - gatekeeper:review-clean, gatekeeper:approved
  clean              + gatekeeper:review-clean        - gatekeeper:changes-requested, gatekeeper:approved
  approve            + gatekeeper:approved            - gatekeeper:changes-requested

Every verdict removes `worker:done`. A verdict posted while the gatekeeper's
owner question (#113, `ask-owner`) is the latest question removes
`blocked:owner`. A `clean` verdict removes `gatekeeper:review-clean` and
adds it again, so the `labeled` event starts PR CI for the new head. When the
head moves while an `approve` is posted, the `gatekeeper:approved` label is
removed again and the PR returns to the queue.

`--ask-owner` (#113) posts `<!-- gatekeeper-loop: ask-owner round=R head=SHA -->`
for arbitration: the gatekeeper adds `blocked:owner` and removes
`gatekeeper:approved` and `worker:done`. It is a question to the owner, not a
verdict; it does not consume a review round. `--note` posts
`<!-- gatekeeper-loop: note -->`; a note is never an owner comment.

Exit codes: 0 posted, 2 refused (the reason is printed), 3 error.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from devloops_lib import pr_state
from devloops_lib.forge.base import Forge, ForgeError
from devloops_lib.forge.models import CI_NONE, CI_SUCCESS
from devloops_lib.markers import (GATEKEEPER_VERDICTS, ASK_OWNER, ASK_OWNER_MARKER, BLOCKED_OWNER_LABEL,
                                  WORKER_DONE_LABEL, marker, parse_markers)

CHANGES = "gatekeeper:changes-requested"
CLEAN = "gatekeeper:review-clean"
APPROVED = "gatekeeper:approved"
LABELS = {
    "changes-requested": ([CHANGES], [CLEAN, APPROVED]),
    "clean": ([CLEAN], [CHANGES, APPROVED]),
    "approve": ([APPROVED], [CHANGES]),
}


class Refused(RuntimeError):
    pass


def _owner_question_open(forge: Forge, number: int, me: str) -> bool:
    """Is the latest question on this PR the gatekeeper's `ask-owner` (not a worker `needs-owner`)?"""
    comments = forge.list_comments(number)
    _, worker = parse_markers(comments, me)
    asks = [(w["createdAt"], "worker") for w in worker if w["kind"] == "needs-owner"]
    asks += [(c.created_at, "gatekeeper") for c in comments
             if c.author == me and ASK_OWNER_MARKER.match(c.body or "")]
    return bool(asks) and max(asks)[1] == "gatekeeper"


def post_verdict(forge: Forge, number: int, verdict: str, round_: int, body: str, me: str,
                 required_checks: list[str]) -> dict:
    if verdict not in GATEKEEPER_VERDICTS:
        raise ValueError(f"verdict must be one of {sorted(GATEKEEPER_VERDICTS)}")
    entry = pr_state.summarize(forge, number, me, required_checks)
    if entry["action"] == "error":
        raise ForgeError(entry["reason"])
    head = entry["headSha"]
    if verdict == "approve" and entry["ciState"] not in (CI_SUCCESS, CI_NONE):
        pending = ", ".join(entry["ciFailing"] + entry["ciPending"])
        raise Refused(f"CI is not green at {head} ({pending}); post `clean` and wait for CI")
    add, remove = LABELS[verdict]
    remove = [*remove, WORKER_DONE_LABEL]
    if BLOCKED_OWNER_LABEL in entry["labels"] and _owner_question_open(forge, number, me):
        remove.append(BLOCKED_OWNER_LABEL)
    forge.post_comment(number, f"{marker('gatekeeper-loop', f'verdict={verdict} round={round_} head={head}')}\n{body.strip()}\n")
    if verdict == "clean" and CLEAN in entry["labels"]:
        forge.remove_labels(number, [CLEAN])  # adding it again is the `labeled` event that starts PR CI
    forge.add_labels(number, add)
    forge.remove_labels(number, [name for name in remove if name in entry["labels"]])
    result = {"number": number, "verdict": verdict, "head": head, "added": add}
    if verdict == "approve" and forge.get_pr(number).head_sha != head:
        forge.remove_labels(number, [APPROVED])
        result["headMoved"] = True
    return result


def post_ask_owner(forge: Forge, number: int, round_: int, body: str, me: str,
                   required_checks: list[str]) -> dict:
    """Arbitration (#113): one question to the owner, held by the `blocked:owner` label.

    The body carries the finding, the worker's reason, the gatekeeper's evidence,
    and a recommendation. It is not a verdict and does not consume a round.
    """
    entry = pr_state.summarize(forge, number, me, required_checks)
    if entry["action"] == "error":
        raise ForgeError(entry["reason"])
    head = entry["headSha"]
    forge.post_comment(number, f"{marker('gatekeeper-loop', f'{ASK_OWNER} round={round_} head={head}')}\n{body.strip()}\n")
    add = [BLOCKED_OWNER_LABEL]
    remove = [APPROVED, WORKER_DONE_LABEL]
    forge.add_labels(number, add)
    forge.remove_labels(number, [name for name in remove if name in entry["labels"]])
    return {"number": number, "ask_owner": True, "head": head, "added": add}


def post_note(forge: Forge, number: int, body: str) -> dict:
    forge.post_comment(number, f"{marker('gatekeeper-loop', 'note')}\n{body.strip()}\n")
    return {"number": number, "note": True}


def main(argv: list[str] | None = None, forge: Forge | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("number", type=int)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--verdict", choices=sorted(GATEKEEPER_VERDICTS))
    group.add_argument("--ask-owner", action="store_true", help="post the arbitration question (#113)")
    group.add_argument("--note", action="store_true")
    parser.add_argument("--round", type=int, default=1)
    parser.add_argument("--body-file", type=Path, required=True)
    args = parser.parse_args(argv)
    from devloops_lib.config import load_config, validate_required_checks
    from devloops_lib.forge import get_forge

    try:
        body = args.body_file.read_text(encoding="utf-8")
        cfg = load_config()
        forge = forge or get_forge(cfg)
        if args.note:
            result = post_note(forge, args.number, body)
        elif args.ask_owner:
            result = post_ask_owner(forge, args.number, args.round, body, forge.whoami(),
                                    validate_required_checks(cfg))
        else:
            result = post_verdict(forge, args.number, args.verdict, args.round, body, forge.whoami(),
                                  validate_required_checks(cfg))
    except Refused as e:
        print(f"REFUSED: {e}")
        return 2
    except (ForgeError, ValueError, OSError) as e:
        sys.stderr.write(f"verdict error: {e}\n")
        return 3
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    from devloops_lib.config import run_main

    run_main(main)
