#!/usr/bin/env python3
"""Issue-candidates CLI. Implementation: devloops_lib.issue_candidates."""
from __future__ import annotations

import sys
from pathlib import Path

# devloops_lib lives in the loop-shared skill next to this skill.
_script_dir = Path(__file__).resolve().parents[2] / "loop-shared" / "scripts"
if str(_script_dir) not in sys.path:
    sys.path.insert(0, str(_script_dir))

from devloops_lib.config import run_main
from devloops_lib.issue_candidates import *  # noqa: F401,F403
from devloops_lib.issue_candidates import main

if __name__ == "__main__":
    run_main(main)
