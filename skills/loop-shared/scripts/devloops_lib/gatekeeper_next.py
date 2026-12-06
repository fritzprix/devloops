#!/usr/bin/env python3
"""Print the next item the gatekeeper should do, as one JSON object. Read-only.

1. The oldest open PR of mine whose action (`pr_state.py`) is a gatekeeper
   action (`review`, `escalate`, `merge`): `{"kind": "pr", "number": N, "action": "...", ...}`.
2. Else the oldest `auto:producer` issue without `validated` or `rejected`:
   `{"kind": "issue", "number": N}`.
3. Else `{"kind": "none"}`.

A PR whose lookup failed is listed under `errors` and skipped this tick.
Exit 0 on success, 3 on a forge error that affects the whole queue.
"""
from __future__ import annotations

import argparse
import json
import sys

from devloops_lib import issue_validation
from devloops_lib import pr_state
from devloops_lib.forge.base import Forge, ForgeError

PR_KEYS = ("number", "action", "reason", "round", "headSha", "reviewedHead", "base",
           "ciState", "ciFailing", "ciPending", "url")


def next_item(forge: Forge, entries: list[dict]) -> dict:
    errors = [{"number": e["number"], "reason": e["reason"]} for e in entries if e["action"] == "error"]
    entry = next((e for e in entries if e["action"] in pr_state.GATEKEEPER_ACTIONS), None)
    if entry:
        item = {"kind": "pr", **{k: entry[k] for k in PR_KEYS}}
    else:
        issue = issue_validation.next_issue(forge)
        item = {"kind": "issue", "number": issue["number"], "title": issue["title"]} if issue else {"kind": "none"}
    return {**item, "errors": errors} if errors else item


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter).parse_args(argv)
    from devloops_lib.config import load_config, validate_required_checks
    from devloops_lib.forge import get_forge

    try:
        cfg = load_config()
        forge = get_forge(cfg)
        item = next_item(forge, pr_state.queue(forge, forge.whoami(), validate_required_checks(cfg)))
    except ForgeError as e:
        sys.stderr.write(f"next_item forge error: {e}\n")
        return 3
    print(json.dumps(item, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    from devloops_lib.config import run_main

    run_main(main)
