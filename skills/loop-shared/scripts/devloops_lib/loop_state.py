"""Small per-loop state for gatekeeper, producer, pm, and qa: `<state_dir>/<loop>.json`.

Worker slots live in `slots.json` (`worker_slots.py`). The other loops keep only
what the forge cannot hold, for example the producer's last run time per task
and the pm budget. Every write is one read-modify-write under one mutex, and a
corrupt file raises StateFileCorrupt: it is never written over.
"""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from devloops_lib import worker_state

LOOPS = ("gatekeeper", "producer", "pm", "qa")


def state_path(loop: str) -> Path:
    if loop not in LOOPS:
        raise ValueError(f"unknown loop: {loop}")
    return worker_state.state_root() / f"{loop}.json"


def load(loop: str) -> dict:
    return worker_state.read_json(state_path(loop))


@contextmanager
def update(loop: str) -> Iterator[dict]:
    """Yield the state; it is saved when the block ends without an error."""
    path = state_path(loop)
    with worker_state.exclusive(path.with_name(path.name + ".lock")):
        state = worker_state.read_json(path)
        yield state
        worker_state.atomic_write_json(path, state)
