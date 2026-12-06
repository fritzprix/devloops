#!/usr/bin/env python3
"""One running tick per loop for gatekeeper, producer, pm, and qa.

The lock is a lease on the slot named after the loop in `slots.json`: the
same token lease, heartbeat, and PID liveness check as the worker slots.

  loop_lock.py --loop L --lock             prints `TOKEN <token>`; BUSY exits 2
  loop_lock.py --loop L --renew --token T  exit 4 when this tick lost the lock
  loop_lock.py --loop L --unlock --token T

Exit codes: 0 OK, 2 BUSY, 3 error, 4 LEASE LOST.
"""
from __future__ import annotations

import argparse
import sys

from devloops_lib import lease
from devloops_lib import worker_slots
from devloops_lib import worker_state
from devloops_lib.loop_state import LOOPS

EXIT_OK = 0
EXIT_BUSY = 2
EXIT_ERROR = 3


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--loop", required=True, choices=LOOPS)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--lock", action="store_true")
    action.add_argument("--renew", action="store_true")
    action.add_argument("--unlock", action="store_true")
    parser.add_argument("--token", default=None)
    parser.add_argument("--session", default=None, help="Stable session ID (default: $DEVLOOPS_SESSION_ID, or detected)")
    args = parser.parse_args(argv)
    try:
        if args.lock:
            owner = worker_state.resolve_owner(None, args.session)
            try:
                held = lease.acquire(owner, args.loop)
            except worker_slots.SlotBusy as e:
                print(f"BUSY reason={e.reason} ({e})")
                return EXIT_BUSY
            print(f"TOKEN {held.token}")
            return EXIT_OK
        if not args.token:
            parser.error("--token is required")
        if args.renew:
            if lease.renew(args.loop, args.token):
                print(f"RENEWED {args.loop}")
                return EXIT_OK
            print(f"LEASE LOST: {args.loop} is not held by this token; stop working")
            return worker_state.EXIT_LEASE_LOST
        lease.release(args.loop, args.token)
        print("UNLOCKED")
        return EXIT_OK
    except (lease.HeartbeatFailed, worker_state.StateFileCorrupt, TimeoutError, OSError) as e:
        sys.stderr.write(f"loop_lock error: {e}\n")
        return EXIT_ERROR


if __name__ == "__main__":
    from devloops_lib.config import run_main

    run_main(main)
