#!/usr/bin/env python3
"""Print the next item this worker should do, as one JSON object.

1. The oldest open PR of mine whose action (`pr_state.py`) is a worker action
   (`fix-ci`, `address-gatekeeper`, `resolve-conflict`, `rebase`) and that no other
   worker claimed: `{"kind": "pr", "number": N, "action": "...", ...}`.
2. Else the first free `approved` issue (`issue_candidates.py`):
   `{"kind": "issue", "number": N, "ownerAnswer": ...}`.
3. Else `{"kind": "none"}`.

A PR whose lookup failed is listed under `errors` and skipped this tick.
Exit 0 on success, 3 on a forge error that affects the whole queue.
"""
from __future__ import annotations

import argparse
import json
import sys

from devloops_lib import issue_candidates
from devloops_lib import pr_state
from devloops_lib import worker_claims
from devloops_lib import worker_state
from devloops_lib.forge.base import Forge, ForgeError

PR_KEYS = ("number", "action", "reason", "head", "headSha", "base", "ciFailing", "url")


def next_item(worker: str, forge: Forge | None = None, entries: list[dict] | None = None) -> dict | None:
    if forge is None or entries is None:
        from devloops_lib.config import load_config, validate_required_checks
        from devloops_lib.forge import get_forge

        cfg = load_config()
        forge = forge or get_forge(cfg)
        if entries is None:
            entries = pr_state.queue(forge, forge.whoami(), validate_required_checks(cfg))
    me = forge.whoami()
    errors = [{"number": e["number"], "reason": e["reason"]} for e in entries if e["action"] == "error"]
    claims = worker_claims.load_claims()
    entry = next((e for e in entries if e["action"] in pr_state.WORKER_ACTIONS
                  and not worker_claims.claimed_by_other(claims, f"pr:{e['number']}", worker)), None)
    if entry:
        item = {"kind": "pr", **{k: entry[k] for k in PR_KEYS}}
    else:
        candidates, _ = issue_candidates.list_candidates(forge, me, worker)
        if not candidates:
            return {"kind": "none", "errors": errors} if errors else None
        first = candidates[0]
        item = {"kind": "issue", "number": first["number"], "ownerAnswer": first["ownerAnswer"], "url": first["url"]}
    return {**item, "errors": errors} if errors else item


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--worker", default=None, help="Worker name (default: $DEVLOOPS_WORKER or 'worker')")
    args = parser.parse_args(argv)
    try:
        item = next_item(worker_state.worker_name(args.worker))
    except ForgeError as e:
        sys.stderr.write(f"next_item forge error: {e}\n")
        return 3
    print(json.dumps(item or {"kind": "none"}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    from devloops_lib.config import run_main

    run_main(main)
