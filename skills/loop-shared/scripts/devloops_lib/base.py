#!/usr/bin/env python3
"""The loop base: `project.base_branch` from the config. Every PR targets it (D-007).

`sync` fetches `origin/<base>`. Worktrees start from `origin/<base>`, so the
main checkout is never moved.

Usage:
  base.py show    # print the base branch
  base.py sync    # prints `BASE <branch> <sha>`

Exit codes: 0 OK, 3 error.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

from devloops_lib.config import ConfigError, base_branch, find_project_root

EXIT_OK = 0
EXIT_ERROR = 3
# Tests set this so a loop gate does not touch git; the CLI never skips.
SKIP_SYNC_ENV = "DEVLOOPS_BASE_SYNC_SKIP"


class BaseError(RuntimeError):
    """No config base, not a repository, or a git failure."""


def base(cwd: Path | None = None) -> tuple[str, Path]:
    """(base branch, main checkout)."""
    try:
        return base_branch(), find_project_root(cwd)
    except ConfigError as e:
        raise BaseError(str(e)) from e


def sync(cwd: Path | None = None) -> str:
    branch, checkout = base(cwd)
    fetch = subprocess.run(["git", "-C", str(checkout), "fetch", "origin", branch, "--quiet"],
                           capture_output=True, text=True, encoding="utf-8")
    if fetch.returncode != 0:
        raise BaseError(f"git fetch origin {branch} failed: {fetch.stderr.strip()}")
    sha = subprocess.run(["git", "-C", str(checkout), "rev-parse", "--short", f"origin/{branch}"],
                         capture_output=True, text=True, encoding="utf-8").stdout.strip()
    return f"BASE {branch} {sha}"


def gate_sync() -> int | None:
    """Loop gate helper: None when the tick may go on, else the exit code."""
    if os.environ.get(SKIP_SYNC_ENV):
        return None
    try:
        print(sync(), file=sys.stderr)
        return None
    except BaseError as e:
        print(f"BASE ERROR: {e}", file=sys.stderr)
        return EXIT_ERROR


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["show", "sync"])
    args = parser.parse_args(argv)
    try:
        print(base()[0] if args.command == "show" else sync())
    except BaseError as e:
        print(f"BASE ERROR: {e}", file=sys.stderr)
        return EXIT_ERROR
    return EXIT_OK


if __name__ == "__main__":
    from devloops_lib.config import run_main

    run_main(main)
