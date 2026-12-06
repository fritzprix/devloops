#!/usr/bin/env python3
"""pm-loop commands. State: `<state_dir>/pm.json` (budget, scheduler, project profile).

  pm.py invoke "/pm-loop 10m slots: 3 delegation: claude"   parse and store; `stop` and `status` too
  pm.py budget-answer --field slots|delegation --value V
  pm.py profile [--write] [--signals-json JSON] [--confirm]
  pm.py plan [--pipeline-json JSON]                          counters, cascade, constraints
  pm.py close --board-json '{"openIssues": [...], "workItems": [...]}'

Exit codes: 0 OK, 2 usage error, 3 forge or config error.
"""
from __future__ import annotations

import argparse
import json
import sys

from devloops_lib import loop_state
from devloops_lib.config import load_config
from devloops_lib.issue_close import closable_issues, resolve_definition_of_done
from devloops_lib.pm_budget import apply_invoke, budget_summary, get_budget, prompts_needed, record_user_budget_answer
from devloops_lib.pm_command import parse_pm_invoke
from devloops_lib.pm_induction import apply_profile, build_project_profile, induction_required
from devloops_lib.pm_schedule import cascade_plan, exclusivity_report, mark_pm_scheduler

ROLE_SKILLS = {
    "worker-loop": "worker-loop/SKILL.md",
    "gatekeeper-loop": "gatekeeper-loop/SKILL.md",
    "qa-loop": "qa-loop/SKILL.md",
    "producer-loop": "producer-loop/SKILL.md",
}


def _json_object(raw: str, name: str) -> dict:
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid {name}: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be a JSON object")
    return value


def _dod(cfg: dict, state: dict) -> dict:
    profile = state.get("projectProfile")
    return resolve_definition_of_done(cfg, profile if isinstance(profile, dict) else None)


def cmd_invoke(args, cfg) -> dict:
    parsed = parse_pm_invoke(args.invoke)
    with loop_state.update("pm") as state:
        if parsed.action == "stop":
            state.pop("scheduler", None)
            return {"action": "stop", "scheduler": None}
        if parsed.action == "status":
            return {"action": "status", "budget": budget_summary(state, cfg), "scheduler": state.get("scheduler"),
                    "exclusivity": exclusivity_report(state), "projectProfile": state.get("projectProfile") is not None}
        new_state, prompts = apply_invoke(state, parsed, cfg)
        if parsed.interval_seconds is not None:
            new_state = mark_pm_scheduler(new_state, kind="shell", intervalSeconds=parsed.interval_seconds)
        state.clear()
        state.update(new_state)
        return {"action": "tick",
                "parsed": {"intervalSeconds": parsed.interval_seconds, "slots": parsed.slots,
                           "delegation": parsed.delegation},
                "budget": budget_summary(state, cfg), "promptsNeeded": prompts,
                "exclusivity": exclusivity_report(state)}


def cmd_budget_answer(args, cfg) -> dict:
    with loop_state.update("pm") as state:
        state.update(record_user_budget_answer(state, args.field, args.value))
        return {"budget": budget_summary(state, cfg)}


def cmd_profile(args, cfg) -> dict:
    signals = _json_object(args.signals_json, "--signals-json")
    with loop_state.update("pm") as state:
        if args.write:
            state.update(apply_profile(state, build_project_profile(config=cfg, signals=signals), confirm=args.confirm))
        return {"inductionRequired": induction_required(state), "projectProfile": state.get("projectProfile"),
                "profileConfirmed": state.get("profileConfirmed", False)}


def cmd_plan(args, cfg) -> dict:
    from devloops_lib.forge import get_forge
    from devloops_lib.pm_pipeline import fetch_pipeline
    from devloops_lib.producer import select_next_task

    override = _json_object(args.pipeline_json, "--pipeline-json") if args.pipeline_json else {}
    pipeline = fetch_pipeline(get_forge(cfg), cfg)
    pipeline["producerDue"] = 1 if select_next_task(cfg, loop_state.load("producer")) else 0
    pipeline.update(override)
    with loop_state.update("pm") as state:
        budget = budget_summary(state, cfg)
        cascade = cascade_plan(slots=int(budget.get("slots") or 1), pipeline=pipeline, state=state)
        return {
            "budget": budget,
            "promptsNeeded": prompts_needed(get_budget(state)),
            "exclusivity": exclusivity_report(state),
            "inductionRequired": induction_required(state),
            "projectProfile": state.get("projectProfile"),
            "pipeline": pipeline,
            "cascade": cascade,
            "definitionOfDone": _dod(cfg, state),
            "constraints": {"neverApprove": True, "neverMerge": True, "producerLabelOnly": "auto:producer"},
            "roleSkills": ROLE_SKILLS,
        }


def cmd_close(args, cfg) -> dict:
    board = _json_object(args.board_json, "--board-json")
    open_issues = board.get("openIssues") or []
    work_items = board.get("workItems") or []
    if not isinstance(open_issues, list) or not isinstance(work_items, list):
        raise ValueError("openIssues and workItems must be arrays")
    dod = _dod(cfg, loop_state.load("pm"))
    if isinstance(board.get("definitionOfDone"), list) and board["definitionOfDone"]:
        dod = {**dod, "signals": [str(s) for s in board["definitionOfDone"]], "source": "board"}
    closable = closable_issues(open_issues, work_items, definition_of_done=dod)
    return {"definitionOfDone": dod, "closableIssues": closable, "count": len(closable)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("invoke")
    p.add_argument("invoke", nargs="?", default="/pm-loop")
    p = sub.add_parser("budget-answer")
    p.add_argument("--field", required=True, choices=["slots", "delegation"])
    p.add_argument("--value", required=True)
    p = sub.add_parser("profile")
    p.add_argument("--write", action="store_true")
    p.add_argument("--signals-json", default="{}")
    p.add_argument("--confirm", action="store_true")
    p = sub.add_parser("plan")
    p.add_argument("--pipeline-json", default=None)
    p = sub.add_parser("close")
    p.add_argument("--board-json", required=True)
    args = parser.parse_args(argv)
    handlers = {"invoke": cmd_invoke, "budget-answer": cmd_budget_answer, "profile": cmd_profile,
                "plan": cmd_plan, "close": cmd_close}
    from devloops_lib.config import ConfigError
    from devloops_lib.forge.base import ForgeError

    try:
        result = handlers[args.cmd](args, load_config())
    except ConfigError:
        raise
    except ValueError as e:
        sys.stderr.write(f"pm error: {e}\n")
        return 2
    except ForgeError as e:
        sys.stderr.write(f"pm forge error: {e}\n")
        return 3
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    from devloops_lib.config import run_main

    run_main(main)
