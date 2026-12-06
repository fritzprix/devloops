#!/usr/bin/env python3
"""producer-loop task schedule: which task is due, and when each task last ran.

State: `<state_dir>/producer.json` holds `lastRun` (task -> UNIX time) only.
Issues carry the fingerprint marker `<!-- producer:fp=HEX -->` for duplicate checks.

Usage:
  producer_gate.py --next          print the most overdue task, or NOOP (exit 1)
  producer_gate.py --done TASK     record that TASK ran now
  producer_gate.py --status        print the last run of each task and the due tasks
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from typing import Any

from devloops_lib import loop_state
from devloops_lib.config import load_config

# Named constants
DEFAULT_TASK_PERIOD = "24h"
DEFAULT_TASK_PERIOD_SECONDS = 86400  # 1 day
DEFAULT_TASKS = [
    "security",
    "e2e",
    "uiux",
    "regression",
    "usage-logs",
    "doc-drift",
    "cleanup",
]
DEFAULT_MAX_NEW_ISSUES_PER_RUN = 3
FP_MARKER_PREFIX = "<!-- producer:fp="
FP_MARKER_REGEX = re.compile(r"<!--\s*producer:fp=([a-fA-F0-9]+)\s*-->")


def parse_period(val: str | int | float | None) -> int:
    """Parse human readable period (e.g. 24h, 10m, 7d, 30s) or seconds into integer seconds."""
    if val is None:
        return DEFAULT_TASK_PERIOD_SECONDS
    if isinstance(val, (int, float)):
        return int(val)
    val_str = str(val).strip().lower()
    if not val_str:
        return DEFAULT_TASK_PERIOD_SECONDS
    if val_str.isdigit():
        return int(val_str)

    units = {
        "s": 1,
        "m": 60,
        "h": 3600,
        "d": 86400,
        "w": 604800,
    }
    unit = val_str[-1]
    number_part = val_str[:-1]
    if unit in units:
        try:
            return int(float(number_part) * units[unit])
        except ValueError:
            pass
    return DEFAULT_TASK_PERIOD_SECONDS


def get_task_period(task: str, config: dict[str, Any]) -> int:
    """The period of a task: per-task config, else the default period."""
    producer_cfg = config.get("producer", {})
    task_periods = producer_cfg.get("task_periods") or {}
    if task in task_periods:
        return parse_period(task_periods[task])
    if "default_period" in producer_cfg:
        return parse_period(producer_cfg["default_period"])
    return DEFAULT_TASK_PERIOD_SECONDS


def compute_fingerprint(task: str, stable_key: str) -> str:
    """Compute sha256(task + stable finding key)."""
    payload = (task + stable_key).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def get_due_tasks(
    config: dict[str, Any],
    state: dict[str, Any],
    now: float | None = None,
) -> list[tuple[str, float]]:
    """Return all due tasks sorted by overdue duration descending (most overdue first)."""
    current_time = time.time() if now is None else now
    tasks = config.get("producer", {}).get("tasks", DEFAULT_TASKS)
    last_runs = state.get("lastRun") or {}

    due_tasks: list[tuple[str, float]] = []
    for task in tasks:
        period = get_task_period(task, config)
        last_run = last_runs.get(task, 0)
        due_at = last_run + period
        if current_time >= due_at:
            overdue_duration = current_time - due_at
            due_tasks.append((task, overdue_duration))

    # Sort descending by overdue duration; tie-break by original task order
    task_order = {t: i for i, t in enumerate(tasks)}
    due_tasks.sort(key=lambda item: (-item[1], task_order.get(item[0], 999)))
    return due_tasks


def select_next_task(
    config: dict[str, Any],
    state: dict[str, Any],
    now: float | None = None,
) -> str | None:
    """Select the most overdue task, or None if no task is due."""
    due = get_due_tasks(config, state, now=now)
    if not due:
        return None
    return due[0][0]


def mark_task_done(task: str, now: float | None = None) -> dict[str, Any]:
    """Record that `task` ran now."""
    with loop_state.update("producer") as state:
        state.setdefault("lastRun", {})[task] = int(time.time() if now is None else now)
    return state


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--next", action="store_true")
    group.add_argument("--done", metavar="TASK")
    group.add_argument("--status", action="store_true")
    args = parser.parse_args(argv)
    if args.done:
        mark_task_done(args.done)
        print(f"DONE: {args.done}")
        return 0
    if args.status:
        state = loop_state.load("producer")
        due = [task for task, _ in get_due_tasks(load_config(), state)]
        print(json.dumps({"lastRun": state.get("lastRun") or {}, "due": due}, indent=2))
        return 0
    task = select_next_task(load_config(), loop_state.load("producer"))
    if not task:
        print("NOOP")
        return 1
    print(task)
    return 0


if __name__ == "__main__":
    from devloops_lib.config import run_main

    run_main(main)
