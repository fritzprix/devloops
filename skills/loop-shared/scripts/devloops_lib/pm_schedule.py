"""PM schedule exclusivity: only the PM arms a cron; peers tick when cascaded."""
from __future__ import annotations

from typing import Any


def _scheduler_active(scheduler: Any) -> bool:
    if not isinstance(scheduler, dict):
        return False
    kind = scheduler.get("kind")
    if kind == "process":
        return bool(scheduler.get("id"))
    if kind == "cron":
        return bool(scheduler.get("armed"))
    if kind == "shell":
        return bool(scheduler.get("intervalSeconds") or scheduler.get("armed"))
    return False


def pm_scheduler_active(state: dict[str, Any]) -> bool:
    return _scheduler_active(state.get("scheduler"))


def exclusivity_report(pm_state: dict[str, Any]) -> dict[str, Any]:
    """While the PM scheduler is armed, only the PM schedules ticks."""
    pm_active = pm_scheduler_active(pm_state)
    return {
        "pmSchedulerActive": pm_active,
        "instruction": (
            "Disarm the peer-loop schedulers while pm-loop is armed; "
            "the PM starts the worker, gatekeeper, qa, and producer ticks."
            if pm_active
            else "Peer loops may use their own schedulers only when pm-loop is not armed."
        ),
    }


def mark_pm_scheduler(state: dict[str, Any], *, kind: str, **fields: Any) -> dict[str, Any]:
    """Record PM scheduler metadata when the user arms /pm-loop <interval>."""
    return {**state, "scheduler": {"kind": kind, **fields}}


# Fixed base order for cascade allocation; round-robin rotates through this
# tuple when the slot budget is smaller than the number of roles with work.
CASCADE_ROLES = ("gatekeeper-loop", "worker-loop", "qa-loop", "producer-loop")


def cascade_plan(
    *,
    slots: int,
    pipeline: dict[str, int] | None = None,
    state: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Allocate delegate slots across roles inside the user cap (generic heuristic).

    Counters come from devloops_lib.pm_pipeline. A worker slot is armed by an
    approved issue backlog or by open PRs that need worker action, so PR work
    keeps the loop alive with an empty issue board. Parked work (wait-owner,
    blocked, wait-ci) is counted nowhere and never cascades.

    When the slot budget is smaller than the number of roles with work, roles
    are chosen in round-robin order starting after ``state["lastCascadeRole"]``
    (starting at ``gatekeeper-loop`` when absent) so no role starves.
    When ``state`` is provided and at least one role is planned,
    ``state["lastCascadeRole"]`` is updated in place to the last planned role.
    """
    pipeline = pipeline or {}
    approved_backlog = max(0, int(pipeline.get("approvedIssues", 0)))
    pr_work = max(0, int(pipeline.get("prsNeedingWorker", 0)))
    review_queue = max(0, int(pipeline.get("prsNeedingReview", 0)))
    qa_queue = max(0, int(pipeline.get("mergedToTest", 0)))
    producer_due = max(0, int(pipeline.get("producerDue", 0)))

    worker_backlog = approved_backlog + pr_work
    worker_reason = (
        "approved backlog"
        if not pr_work
        else ("PR work" if not approved_backlog else "approved backlog + PR work")
    )

    active: dict[str, dict[str, Any]] = {}
    if review_queue:
        active["gatekeeper-loop"] = {"role": "gatekeeper-loop", "slots": 1, "reason": "review bottleneck"}
    if worker_backlog:
        active["worker-loop"] = {"role": "worker-loop", "slots": 1, "reason": worker_reason}
    if qa_queue:
        active["qa-loop"] = {"role": "qa-loop", "slots": 1, "reason": "merged PRs to test"}
    if producer_due:
        active["producer-loop"] = {"role": "producer-loop", "slots": 1, "reason": "producer task due"}

    if not active:
        return []

    budget = max(1, slots)
    if budget >= len(active):
        plan = [dict(active[role]) for role in CASCADE_ROLES if role in active]
        extra = budget - len(plan)
        if extra > 0 and "worker-loop" in active and worker_backlog > 1:
            for item in plan:
                if item["role"] == "worker-loop":
                    item["slots"] += min(extra, worker_backlog - 1)
                    break
    else:
        last_role = state.get("lastCascadeRole") if isinstance(state, dict) else None
        if last_role in CASCADE_ROLES:
            start = (CASCADE_ROLES.index(last_role) + 1) % len(CASCADE_ROLES)
        else:
            start = 0
        rotated = CASCADE_ROLES[start:] + CASCADE_ROLES[:start]
        plan = [dict(active[role]) for role in rotated if role in active][:budget]

    if isinstance(state, dict) and plan:
        state["lastCascadeRole"] = plan[-1]["role"]
    return plan
