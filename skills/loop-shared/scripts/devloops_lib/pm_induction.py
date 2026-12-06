"""Project induction for pm-loop: policy priority without baking repo rules into PM."""
from __future__ import annotations

from typing import Any

POLICY_PRIORITY = ("skill", "config", "profile", "folklore")


def infer_project_type(signals: dict[str, Any]) -> str:
    """Classify project as software, research, writing, or mixed (default heuristic only)."""
    scores = {"software": 0, "research": 0, "writing": 0}
    if signals.get("hasCi"):
        scores["software"] += 2
    if signals.get("issueCount", 0) > 5:
        scores["software"] += 1
    if signals.get("markdownRatio", 0) > 0.5:
        scores["writing"] += 2
    if signals.get("notebookCount", 0) > 0:
        scores["research"] += 2
    top = max(scores, key=scores.get)
    if sum(1 for v in scores.values() if v == scores[top]) > 1:
        return "mixed"
    return top


def build_project_profile(
    *,
    config: dict[str, Any],
    signals: dict[str, Any] | None = None,
    skill_refs: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Build a durable profile from config + repo signals; never infer budget or merge authority."""
    signals = signals or {}
    skill_refs = skill_refs or {
        "worker": "worker-loop/SKILL.md",
        "gatekeeper": "gatekeeper-loop/SKILL.md",
        "producer": "producer-loop/SKILL.md",
        "qa": "qa-loop/SKILL.md",
    }
    project = config.get("project") or {}
    from devloops_lib.issue_close import profile_default_definition_of_done

    project_type = infer_project_type(signals)
    return {
        "projectType": project_type,
        "definitionOfDone": profile_default_definition_of_done(project_type),
        "baseBranch": project.get("base_branch"),
        "roleSkills": skill_refs,
        "policyOrder": list(POLICY_PRIORITY),
        "humanOnly": ["approved"],
        "note": (
            "Role skills and devloops.config.yaml override informal comment folklore. "
            "PM never sets approved, never merges, and never infers slot budget or delegation. "
            "Only the gatekeeper merges (merge.py)."
        ),
        "signals": signals,
    }


def induction_required(state: dict[str, Any], *, ambiguous: bool = False) -> bool:
    if "projectProfile" not in state:
        return True
    if ambiguous and not state.get("profileConfirmed"):
        return True
    return False


def apply_profile(state: dict[str, Any], profile: dict[str, Any], *, confirm: bool = False) -> dict[str, Any]:
    state = dict(state)
    state["projectProfile"] = profile
    if confirm:
        state["profileConfirmed"] = True
    return state
