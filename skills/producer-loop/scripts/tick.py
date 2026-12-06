#!/usr/bin/env python3
"""Run one producer-loop tick: gate check, lock, agent command, unlock.

The same wrapper as `devloops tick producer`, for installs without the devloops command.
"""
from __future__ import annotations

import sys
from pathlib import Path

# devloops_lib lives in the loop-shared skill next to this skill.
_script_dir = Path(__file__).resolve().parents[2] / "loop-shared" / "scripts"
if str(_script_dir) not in sys.path:
    sys.path.insert(0, str(_script_dir))

from devloops_lib.cli import tick_main

if __name__ == "__main__":
    sys.exit(tick_main("producer", sys.argv[1:]))
