#!/usr/bin/env python3
"""gatekeeper-loop: run `devloops_lib.issue_validation` from the loop-shared skill. See `--help`."""
import runpy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "loop-shared" / "scripts"))
runpy.run_module("devloops_lib.issue_validation", run_name="__main__", alter_sys=False)
