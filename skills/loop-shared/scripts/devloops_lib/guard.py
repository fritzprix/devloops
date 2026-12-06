#!/usr/bin/env python3
"""Pre-create guard for a worker PR (D-025).

  guard.py --worker W --token T --issue N -- CMD...

Renews the lease first; a lost lease runs nothing. Then it looks for an open
PR that closes issue N (`issue_deps.closing_refs`). If one exists, the issue
claim is released and CMD does not run. Else CMD runs (normally the
`forge.py pr create` command).

The check is not atomic: two workers that check at the same moment can both
pass. The issue claim in `slots.json` makes this rare.

Exit codes: the exit code of CMD; 3 error; 4 LEASE LOST; 6 DUPLICATE PR.
"""
from __future__ import annotations

import argparse
import subprocess
import sys

from devloops_lib import lease
from devloops_lib import worker_claims
from devloops_lib import worker_state
from devloops_lib.forge.base import Forge, ForgeError
from devloops_lib.issue_deps import closing_refs

EXIT_ERROR = 3
EXIT_DUPLICATE = 6


def find_open_closing_prs(forge: Forge, issue: int) -> list[int]:
    """Open PR numbers that close `issue`."""
    return sorted(pr.number for pr in forge.list_prs(state="open", limit=200) if issue in closing_refs(pr))


def main(argv: list[str] | None = None, forge: Forge | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--worker", default=None, help="Worker slot (default: $DEVLOOPS_WORKER)")
    parser.add_argument("--token", required=True, help="Tick token from `tick_gate.py --lock`")
    parser.add_argument("--issue", type=int, required=True)
    parser.add_argument("cmd", nargs=argparse.REMAINDER, help="Command to run, after --")
    args = parser.parse_args(argv)
    cmd = args.cmd[1:] if args.cmd[:1] == ["--"] else args.cmd
    if not cmd:
        parser.error("a command after -- is required")
    worker = worker_state.worker_name(args.worker)
    if not lease.renew(worker, args.token):
        print(f"LEASE LOST: {worker} is not held by this token; nothing was run")
        return worker_state.EXIT_LEASE_LOST
    try:
        if forge is None:
            from devloops_lib.config import load_config
            from devloops_lib.forge import get_forge

            forge = get_forge(load_config())
        existing = find_open_closing_prs(forge, args.issue)
        if existing:
            worker_claims.release(worker, f"issue:{args.issue}", token=args.token)
            print(f"DUPLICATE PR: issue #{args.issue} already has open PR #{', #'.join(map(str, existing))}; "
                  "released the claim and created nothing")
            return EXIT_DUPLICATE
    except worker_state.LeaseLost:
        print(f"LEASE LOST: {worker} no longer holds this tick; nothing was run")
        return worker_state.EXIT_LEASE_LOST
    except (ForgeError, worker_state.StateFileCorrupt, OSError) as e:
        sys.stderr.write(f"guard error: {e}\n")
        return EXIT_ERROR
    return subprocess.run(cmd).returncode


if __name__ == "__main__":
    from devloops_lib.config import run_main

    run_main(main)
