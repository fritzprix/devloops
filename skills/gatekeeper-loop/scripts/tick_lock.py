#!/usr/bin/env python3
"""gatekeeper-loop: run `devloops_lib.loop_lock` from the loop-shared skill. See `--help`."""
import runpy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "loop-shared" / "scripts"))
sys.argv[1:1] = ["--loop", "gatekeeper"]
runpy.run_module("devloops_lib.loop_lock", run_name="__main__", alter_sys=False)
