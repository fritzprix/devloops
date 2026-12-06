#!/usr/bin/env python3
"""Merge one PR when the decider says `merge`, bound to the approved head (D-018).

`pr_state.summarize` runs again here. Only when its action is `merge` does this
call `forge.merge_pr(N, headSha)`. The forge refuses when the head moved, and
the PR returns to the queue. After a merge, the gatekeeper posts
`<!-- gatekeeper-loop: merged head=SHA -->`. This is the only caller of `merge_pr`.

Usage: merge.py N
Exit codes: 0 merged, 1 not merged (the reason is printed), 3 error.
"""
from __future__ import annotations

import argparse
import json
import sys

from devloops_lib import pr_state
from devloops_lib.forge.base import Forge, ForgeError
from devloops_lib.markers import marker


def merge(forge: Forge, number: int, me: str, required_checks: list[str]) -> dict:
    entry = pr_state.summarize(forge, number, me, required_checks)
    if entry["action"] != "merge":
        return {"merged": False, "number": number, "reason": f"action is {entry['action']}: {entry['reason']}"}
    head = entry["headSha"]
    try:
        forge.merge_pr(number, head)
    except ForgeError as e:
        return {"merged": False, "number": number, "reason": f"the forge refused the merge at {head}: {e}"}
    forge.post_comment(number, f"{marker('gatekeeper-loop', f'merged head={head}')}\nMerged at `{head}`.")
    return {"merged": True, "number": number, "head": head}


def main(argv: list[str] | None = None, forge: Forge | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("number", type=int)
    args = parser.parse_args(argv)
    from devloops_lib.config import load_config, validate_required_checks
    from devloops_lib.forge import get_forge

    try:
        cfg = load_config()
        forge = forge or get_forge(cfg)
        result = merge(forge, args.number, forge.whoami(), validate_required_checks(cfg))
    except ForgeError as e:
        sys.stderr.write(f"merge forge error: {e}\n")
        return 3
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["merged"] else 1


if __name__ == "__main__":
    from devloops_lib.config import run_main

    run_main(main)
