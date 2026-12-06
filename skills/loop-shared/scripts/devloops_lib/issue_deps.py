#!/usr/bin/env python3
"""Closing references and native blocked-by links, through the forge adapter.

- `closing_refs(pr)`: issues a PR closes (`Fixes #N` keywords in the title or
  body, plus the issue number at the end of the branch name, `<type>/<slug>-<n>`).
- `open_blockers(forge, n)`: open blocker numbers of issue `n`.
- `pr_blockers(forge, pr)`: every blocked-by link of the issues the PR closes,
  open and closed (issue #68).
- `pr_open_blockers(forge, pr)`: open blockers of the issues the PR closes by keyword.

A missing item is an error (ForgeError), never an empty list. GitHub accepts
links between issues only: to park a PR, add the link to its closing issue.

CLI:
  issue_deps.py open N        print the open blocker numbers of N
  issue_deps.py add N B       record that B blocks N (safe to call twice)
"""
from __future__ import annotations

import argparse
import re
import sys

from devloops_lib.forge.base import Forge
from devloops_lib.forge.models import Blocker, PullRequest

CLOSING_PATTERN = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#(\d+)\b", re.I)
# The branch name ends with the issue number: `fix/stale-claim-7`, `feat/merge-gate-112`.
BRANCH_REF_PATTERN = re.compile(r"-(\d+)$")


def closing_keyword_refs(pr: PullRequest) -> set[int]:
    """Issues closed by `Fixes #N` / `Closes #N` / `Resolves #N` in the title or body.

    Dependency lookups use only these, so a number in a branch name such as
    `chore/bump-deps-2026` is never read as an issue.
    """
    return {int(n) for n in CLOSING_PATTERN.findall(f"{pr.title} {pr.body}")}


def closing_refs(pr: PullRequest) -> set[int]:
    """Keyword refs plus the branch-name number. One rule for every loop."""
    match = BRANCH_REF_PATTERN.search(pr.head_ref or "")
    return closing_keyword_refs(pr) | ({int(match.group(1))} if match else set())


def open_blockers(forge: Forge, number: int) -> list[int]:
    return sorted(b.number for b in forge.blocked_by(number) if b.state == "open")


def pr_blockers(forge: Forge, pr: PullRequest) -> list[Blocker]:
    """Every blocked-by link of the issues `pr` closes, open and closed (issue #68).

    Dependency links live on issues, so a PR's blockers are the links of the issues
    it closes. Closed links are kept: they are what tells the worker that a parked
    PR is due for a rebase.
    """
    found: dict[int, Blocker] = {}
    for issue in closing_keyword_refs(pr):
        for blocker in forge.blocked_by(issue):
            found.setdefault(blocker.number, blocker)
    return sorted(found.values(), key=lambda b: b.number)


def pr_open_blockers(forge: Forge, pr: PullRequest) -> list[int]:
    return sorted(b.number for b in pr_blockers(forge, pr) if b.state == "open")


def main(argv: list[str] | None = None, forge: Forge | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p_open = sub.add_parser("open")
    p_open.add_argument("number", type=int)
    p_add = sub.add_parser("add")
    p_add.add_argument("number", type=int)
    p_add.add_argument("blocker", type=int)
    args = parser.parse_args(argv)
    from devloops_lib.forge import ForgeError, get_forge

    try:
        forge = forge or get_forge()
        if args.command == "add":
            forge.add_blocker(args.number, args.blocker)
            print(f"#{args.blocker} blocks #{args.number}")
        else:
            for n in open_blockers(forge, args.number):
                print(n)
    except ForgeError as e:
        sys.stderr.write(f"issue_deps error: {e}\n")
        return 3
    return 0


if __name__ == "__main__":
    from devloops_lib.config import run_main

    run_main(main)
