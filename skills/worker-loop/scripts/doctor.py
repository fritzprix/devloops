#!/usr/bin/env python3
"""Diagnostic check for worker-loop prerequisites."""
from __future__ import annotations

import sys
from pathlib import Path

# devloops_lib lives in the loop-shared skill next to this skill.
_script_dir = Path(__file__).resolve().parents[2] / "loop-shared" / "scripts"
if str(_script_dir) not in sys.path:
    sys.path.insert(0, str(_script_dir))

from devloops_lib.doctor import *
from devloops_lib.doctor import main
from devloops_lib.config import run_main

if __name__ == "__main__":
    run_main(lambda: main(sys.argv[1:], skill_dir=_script_dir.parent))
