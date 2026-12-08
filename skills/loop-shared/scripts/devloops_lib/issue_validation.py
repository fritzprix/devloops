#!/usr/bin/env python3
"""Validate producer-loop issues for gatekeeper-loop.

Usage:
  issue_validation.py next
      -> JSON of the oldest open `auto:producer` issue without `validated` or `rejected`
         and without `blocked:owner`, or `NONE` (exit 1).
  issue_validation.py judge N --verdict validated|rejected --reason-file F
      -> append the reason and evidence to the issue body, then add the verdict label.

The gatekeeper only judges validity. This script never adds `approved`, closes
issues, comments, or changes a label other than `validated` / `rejected`.
An issue with `blocked:owner` gets no validation until the owner removes the
label (#108).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from devloops_lib.forge.base import Forge, ForgeError
from devloops_lib.markers import BLOCKED_OWNER_LABEL

PRODUCER_LABEL = "auto:producer"
VERDICTS = ("validated", "rejected")
TASK_LABEL_PREFIX = "auto:"
SECTION_MARKER = "<!-- gatekeeper-loop: issue-validation verdict={verdict} -->"


def producer_task(labels: list[str] | tuple[str, ...]) -> str:
    tasks = [name[len(TASK_LABEL_PREFIX):] for name in labels
             if name.startswith(TASK_LABEL_PREFIX) and name != PRODUCER_LABEL]
    return tasks[0] if tasks else "unknown"


def is_unjudged_producer_issue(labels: list[str] | tuple[str, ...]) -> bool:
    return PRODUCER_LABEL in labels and not any(verdict in labels for verdict in VERDICTS)


def next_issue(forge: Forge) -> dict | None:
    candidates = [i for i in forge.list_issues(state="open", labels=[PRODUCER_LABEL], limit=100)
                  if is_unjudged_producer_issue(i.labels) and BLOCKED_OWNER_LABEL not in i.labels]
    if not candidates:
        return None
    oldest = min(candidates, key=lambda i: (i.created_at, i.number))
    return {
        "number": oldest.number,
        "title": oldest.title,
        "task": producer_task(oldest.labels),
        "labels": list(oldest.labels),
        "comments": [{"author": c.author, "createdAt": c.created_at, "body": c.body}
                     for c in forge.list_comments(oldest.number)],
    }


def judge(forge: Forge, number: int, verdict: str, reason: str) -> dict:
    if verdict not in VERDICTS:
        raise ValueError(f"verdict must be one of {VERDICTS}")
    if not reason.strip():
        raise ValueError("reason and evidence are required")
    issue = forge.get_issue(number)
    if issue.state != "open":
        raise ValueError(f"issue #{number} is not open")
    if not is_unjudged_producer_issue(issue.labels):
        raise ValueError(f"issue #{number} is not an unjudged {PRODUCER_LABEL} issue")
    section = (f"{SECTION_MARKER.format(verdict=verdict)}\n"
               f"## Gatekeeper validation: {verdict}\n\n{reason.strip()}\n")
    forge.update_issue_body(number, f"{issue.body.rstrip()}\n\n{section}")
    forge.add_labels(number, [verdict])
    return {"issue": number, "task": producer_task(issue.labels), "verdict": verdict}


def main(argv: list[str] | None = None, forge: Forge | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("next")
    judge_parser = sub.add_parser("judge")
    judge_parser.add_argument("number", type=int)
    judge_parser.add_argument("--verdict", required=True, choices=VERDICTS)
    judge_parser.add_argument("--reason-file", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if forge is None:
            from devloops_lib.config import load_config
            from devloops_lib.forge import get_forge

            forge = get_forge(load_config())
        if args.command == "next":
            issue = next_issue(forge)
            if issue is None:
                print("NONE")
                return 1
            print(json.dumps(issue, ensure_ascii=False, indent=2))
            return 0
        result = judge(forge, args.number, args.verdict, args.reason_file.read_text(encoding="utf-8"))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (ForgeError, ValueError, OSError) as e:
        sys.stderr.write(f"issue_validation error: {e}\n")
        return 3


if __name__ == "__main__":
    from devloops_lib.config import run_main

    run_main(main)
