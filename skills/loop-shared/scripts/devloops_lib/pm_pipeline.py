"""Pipeline counters for one pm-loop tick: who has work right now.

Each counter reuses the decider of the loop that owns the work, so the loops
and the PM never disagree about who is next:

  approvedIssues   - free `approved` issues (`issue_candidates.list_candidates`)
  prsNeedingWorker - my open PRs whose `pr_state` action is a worker action
  prsNeedingReview - my open PRs whose `pr_state` action is a gatekeeper action
  mergedToTest     - merged PRs that qa has not tested yet (`qa.untested_count`)

Parked PRs (`wait-owner`, `blocked`, `wait-ci`, `draft`) count nowhere.
"""
from __future__ import annotations

from typing import Any

from devloops_lib import issue_candidates, loop_state, pr_state, qa
from devloops_lib.config import base_branch, load_config, validate_required_checks
from devloops_lib.forge.base import Forge


def compute_counters(entries: list[dict], candidates: list[dict], merged_to_test: int) -> dict[str, Any]:
    return {
        "approvedIssues": len(candidates),
        "prsNeedingWorker": sum(1 for e in entries if e["action"] in pr_state.WORKER_ACTIONS),
        "prsNeedingReview": sum(1 for e in entries if e["action"] in pr_state.GATEKEEPER_ACTIONS),
        "mergedToTest": merged_to_test,
    }


def fetch_pipeline(forge: Forge, config: dict | None = None) -> dict[str, Any]:
    cfg = config or load_config()
    me = forge.whoami()
    entries = pr_state.queue(forge, me, validate_required_checks(cfg))
    candidates, _ = issue_candidates.list_candidates(forge, me, "pm")
    return compute_counters(entries, candidates, qa.untested_count(forge, base_branch(cfg), loop_state.load("qa")))

