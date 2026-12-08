#!/usr/bin/env python3
"""qa-loop: test the base branch after merges, and file issues for failures.

qa does not review open PRs, and the gatekeeper merge does not wait for qa.
After PRs merge into `project.base_branch`, qa builds and tests the base in
its own worktree and files one issue per failure (`file_issue` rules).

State: `<state_dir>/qa.json` holds `mergedCursor` (newest merge already
queued), `pendingTests` (merged PRs not tested yet), and `tested`.

Usage:
  qa.py merged [--since YYYY-MM-DD]    queue PRs merged after the cursor
  qa.py record N --result pass|fail|blocked --build SHA [--issue M ...]
  qa.py status
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from typing import Callable

from devloops_lib import loop_state
from devloops_lib.config import base_branch, load_config
from devloops_lib.forge.base import Forge, ForgeError
from devloops_lib.forge.models import PullRequest
from devloops_lib.markers import BLOCKED_OWNER_LABEL


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def advance_merged(state: dict, merged: list[PullRequest], now: Callable[[], str] = _now) -> dict:
    """Add PRs merged after the cursor to `pendingTests`; move the cursor.

    A merged PR with `blocked:owner` is not queued: qa does no work on an item
    with that label until the owner removes it (#108). The cursor never moves to
    or past such a PR, so removing the label returns the PR to the queue at the
    next tick.

    First run (no cursor): set the cursor to the newest merge (or now) and queue
    nothing, so a new install does not test the whole history.
    """
    cursor = state.get("mergedCursor")
    pending = state.setdefault("pendingTests", {})
    tested = state.setdefault("tested", {})
    merged = sorted(merged, key=lambda p: p.merged_at)
    # Merged PRs with blocked:owner that this run skips and that are neither
    # queued nor tested yet. The cursor must stay strictly before the earliest
    # of them: once merged_at <= cursor, removing the label could never
    # re-queue the PR, and the item would leave the queue forever.
    parked = [p.merged_at for p in merged
              if BLOCKED_OWNER_LABEL in p.labels and (cursor is None or p.merged_at > cursor)
              and str(p.number) not in tested and str(p.number) not in pending]
    newest = max((p.merged_at for p in merged), default="")
    if parked:
        newest = max((p.merged_at for p in merged if p.merged_at < min(parked)), default="")
    if cursor is None:
        if parked:
            state["mergedCursor"] = newest  # "" queues from the next run; stays recoverable
        else:
            state["mergedCursor"] = newest or now()
        return state
    for pr in merged:
        key = str(pr.number)
        if pr.merged_at <= cursor or key in tested or key in pending:
            continue
        if BLOCKED_OWNER_LABEL in pr.labels:
            continue  # blocked:owner parks qa work until the owner removes the label (#108)
        pending[key] = {"number": pr.number, "title": pr.title, "url": pr.url, "mergedAt": pr.merged_at}
    if newest > cursor:
        state["mergedCursor"] = newest
    return state


def record_test(state: dict, number: int, result: str, build: str, issues: list[int],
                now: Callable[[], str] = _now) -> dict:
    """Move one PR from pendingTests to tested. `blocked` keeps it pending for a later tick."""
    if result not in ("pass", "fail", "blocked"):
        raise ValueError(f"unknown result: {result}")
    key = str(number)
    pending = state.setdefault("pendingTests", {})
    entry = {**(pending.get(key) or {"number": number}), "result": result, "build": build,
             "issues": issues, "at": now()}
    if result == "blocked":
        entry["attempts"] = int(entry.get("attempts", 0)) + 1
        pending[key] = entry
    else:
        pending.pop(key, None)
        state.setdefault("tested", {})[key] = entry
    return state


def merged_into(forge: Forge, base: str, limit: int = 50) -> list[PullRequest]:
    return [pr for pr in forge.list_prs(state="merged", limit=limit) if pr.base_ref == base]


def untested_count(forge: Forge, base: str, state: dict) -> int:
    """Merged PRs that qa has to test: pending ones plus merges after the cursor."""
    preview = advance_merged(json.loads(json.dumps(state)), merged_into(forge, base))
    return len(preview.get("pendingTests", {}))


def main(argv: list[str] | None = None, forge: Forge | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("merged")
    p.add_argument("--since", help="Queue PRs merged on or after this date")
    p = sub.add_parser("record")
    p.add_argument("number", type=int)
    p.add_argument("--result", required=True, choices=["pass", "fail", "blocked"])
    p.add_argument("--build", required=True, help="Commit SHA that was built and tested")
    p.add_argument("--issue", type=int, action="append", default=[], help="Issue filed for a failure")
    sub.add_parser("status")
    args = parser.parse_args(argv)
    try:
        if args.cmd == "status":
            print(json.dumps(loop_state.load("qa"), ensure_ascii=False, indent=2))
            return 0
        if args.cmd == "record":
            with loop_state.update("qa") as state:
                record_test(state, args.number, args.result, args.build, args.issue)
            print(json.dumps({"pendingTests": list(state["pendingTests"].values())}, ensure_ascii=False, indent=2))
            return 0
        cfg = load_config()
        base = base_branch(cfg)
        if forge is None:
            from devloops_lib.forge import get_forge

            forge = get_forge(cfg)
        merged = merged_into(forge, base)
        with loop_state.update("qa") as state:
            if args.since:
                state["mergedCursor"] = args.since
            advance_merged(state, merged)
        pending = list(state.get("pendingTests", {}).values())
        print(json.dumps({"base": base, "mergedCursor": state["mergedCursor"], "pendingTests": pending},
                         ensure_ascii=False, indent=2))
        return 0 if pending else 1
    except ForgeError as e:
        sys.stderr.write(f"qa forge error: {e}\n")
        return 3


if __name__ == "__main__":
    from devloops_lib.config import run_main

    run_main(main)
