#!/usr/bin/env python3
"""giveup: park an issue with `blocked:owner` after the worker gives up (#112, D-022).

Run this after the second implementation failure, or when the scope is too
large, once what is worth keeping is pushed. It does the forge and state steps
of the give-up path as one unit:

  1. post one comment that gives the reason, with the `worker-loop: needs-owner` marker,
  2. add the `blocked:owner` label: no loop works on the issue until the owner
     answers the comment or removes the label,
  3. release the issue claim,
  4. clear `current`.

The issue is a candidate again at the next tick once the owner answers or
removes the label. Reset the worktree afterwards with `worktree.py reset`.

Usage:
  giveup.py --worker NAME --token TOKEN --issue N --reason TEXT

Exit 0 on success, 2 on a usage or state error, 3 on a forge error, 4 on a lost lease.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "loop-shared" / "scripts"))

from devloops_lib import worker_claims, worker_slots, worker_state
from devloops_lib.config import load_config
from devloops_lib.forge import ForgeError
from devloops_lib.markers import BLOCKED_OWNER_LABEL, marker
from devloops_lib.worker_state import EXIT_LEASE_LOST, LeaseLost, StateFileCorrupt, worker_name


def give_up(forge, worker: str, token: str, number: int, reason: str) -> dict:
    """The give-up steps as one unit; `forge` is injectable, state paths follow the config."""
    if not worker_slots.holds_token(worker, token):
        raise LeaseLost(f"{worker} no longer holds this tick")
    reason = reason.strip()
    if not reason:
        raise ValueError("the reason is required: the comment must give it")
    body = f"{marker('worker-loop', 'needs-owner')}\n{reason}"
    forge.post_comment(number, body)
    forge.add_labels(number, [BLOCKED_OWNER_LABEL])
    worker_claims.release(worker, f"issue:{number}", token=token)
    worker_slots.set_current(worker, None, token=token)
    return {"issue": number, "label": BLOCKED_OWNER_LABEL, "comment": body}


def main(argv: list[str] | None = None, forge=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--worker", default=None, help="Worker name (default: $DEVLOOPS_WORKER)")
    parser.add_argument("--token", required=True, help="Tick token from `tick_gate.py --lock`")
    parser.add_argument("--issue", type=int, required=True, help="The issue number")
    parser.add_argument("--reason", required=True, help="Why the worker gives up; posted verbatim")
    args = parser.parse_args(argv)
    worker = worker_name(args.worker)
    try:
        if forge is None:
            from devloops_lib.forge import get_forge

            forge = get_forge(load_config())
        result = give_up(forge, worker, args.token, args.issue, args.reason)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except LeaseLost:
        print(f"LEASE LOST: {worker} no longer holds this tick; stop working")
        return EXIT_LEASE_LOST
    except ForgeError as e:
        sys.stderr.write(f"giveup error: {e}\n")
        return 3
    except (StateFileCorrupt, OSError, ValueError, TypeError, KeyError) as e:
        sys.stderr.write(f"giveup error: {e}\n")
        return 2


if __name__ == "__main__":
    from devloops_lib.config import run_main

    run_main(main)