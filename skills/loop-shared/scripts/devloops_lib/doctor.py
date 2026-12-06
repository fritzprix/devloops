#!/usr/bin/env python3
"""Check devloops prerequisites for this project.

Checks: Python >= 3.10, git, a valid devloops.config.yaml, forge detection and
auth, push permission, every devloops skill installed side by side with
loop-shared, and the loop labels on the repository.

  doctor.py            run all checks
  doctor.py --init     create devloops.config.yaml from the template, nothing else
  doctor.py --labels   also create the missing loop labels

Exit codes: 0 all checks passed, 1 one or more checks failed.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Sequence

from devloops_lib.config import (CONFIG_NAME, ConfigError, board_decision_issues, find_config_file,
                                 find_project_root, load_config, validate_required_checks)
from devloops_lib.markers import LABELS

SHARED_DIR = Path(__file__).resolve().parents[2]
SKILLS = ("loop-shared", "worker-loop", "gatekeeper-loop", "producer-loop", "pm-loop", "qa-loop")


def _report(ok: bool, name: str, detail: str = "", warn: bool = False) -> bool:
    tag = "OK" if ok else ("WARN" if warn else "FAIL")
    print(f"  [{tag}] {name}{': ' + detail if detail else ''}")
    return ok or warn


def _run(cmd: list[str]) -> tuple[bool, str]:
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    except FileNotFoundError:
        return False, f"command not found ({cmd[0]})"
    return res.returncode == 0, (res.stdout + res.stderr).strip()


def check_python() -> bool:
    return _report(sys.version_info >= (3, 10), "Python >= 3.10", sys.version.split()[0])


def check_git() -> bool:
    ok, out = _run(["git", "--version"])
    return _report(ok, "git", out)


def check_config() -> tuple[bool, dict[str, Any]]:
    if find_config_file() is None:
        _report(False, CONFIG_NAME, "not found; defaults apply. Run `doctor.py --init`", warn=True)
    try:
        cfg = load_config()
        required = validate_required_checks(cfg)
    except ConfigError as e:
        return _report(False, CONFIG_NAME, str(e)), {}
    _report(True, CONFIG_NAME, f"base_branch={cfg['project']['base_branch']}")
    if not required:
        _report(False, "gatekeeper.required_checks", "empty; every reported check must pass", warn=True)
    ok = True
    for level, message in board_decision_issues(cfg):
        ok &= _report(False, "board", message, warn=level != "fail")
    return ok, cfg


def check_forge(cfg: dict[str, Any], ensure_labels: bool, get_forge: Callable | None = None) -> bool:
    if get_forge is None:
        from devloops_lib.forge.detect import get_forge
    try:
        forge = get_forge(cfg)
        status = forge.auth_check()
    except Exception as e:  # detection and auth errors are both a failed check
        return _report(False, "forge", str(e))
    if not _report(status.ok, "forge auth", status.output):
        return False
    try:
        missing = [name for name in LABELS if name not in set(forge.list_labels())]
        if missing and ensure_labels:
            for name in missing:
                forge.ensure_label(name, description=LABELS[name])
            missing = []
    except Exception as e:
        return _report(False, "labels", str(e))
    return _report(not missing, "labels", "missing: " + ", ".join(missing) + " (run `doctor.py --labels`)"
                   if missing else "all present")


def check_push() -> bool:
    ok, out = _run(["git", "push", "--dry-run", "origin", "HEAD"])
    ok = ok or "non-fast-forward" in out or "fetch first" in out
    return _report(ok, "push permission", "" if ok else out.splitlines()[-1])


def check_skills(skills_dir: Path = SHARED_DIR.parent) -> bool:
    missing = [name for name in SKILLS if not (skills_dir / name / "SKILL.md").is_file()]
    return _report(not missing, "skills side by side", f"missing in {skills_dir}: {', '.join(missing)}"
                   if missing else str(skills_dir))


def init_config(start_dir: Path | None = None) -> int:
    existing = find_config_file(start_dir)
    if existing is not None:
        print(f"Config already exists, not changed: {existing}")
        return 0
    dest = find_project_root(start_dir) / CONFIG_NAME
    shutil.copyfile(SHARED_DIR / "assets" / CONFIG_NAME, dest)
    print(f"Created {dest}. Set project.base_branch, commands, and gatekeeper.required_checks.")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--init", action="store_true", help=f"Create {CONFIG_NAME} from the template and exit")
    parser.add_argument("--labels", action="store_true", help="Create the missing loop labels")
    args = parser.parse_args(argv)
    if args.init:
        return init_config()
    print("devloops doctor:")
    ok = check_python() & check_git() & check_skills()
    config_ok, cfg = check_config()
    ok &= config_ok
    if cfg:
        ok &= check_forge(cfg, args.labels) & check_push()
    print("Summary: " + ("all checks passed." if ok else "some checks failed."))
    return 0 if ok else 1


if __name__ == "__main__":
    from devloops_lib.config import run_main

    run_main(main)
