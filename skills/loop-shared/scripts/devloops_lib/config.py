"""devloops configuration: one file, `devloops.config.yaml`, in the project root.

The loader walks up from the current directory (from a worktree, it starts at
the main checkout) and merges the file over `DEFAULT_CONFIG`. It reads a small
YAML subset with the standard library only. A file that exists but cannot be
parsed raises ConfigError.

Required keys (D-004): `project.base_branch`, `commands`, and
`gatekeeper.required_checks`. The labels and markers are fixed in code
(`markers.py`); they are not settings (D-002).
"""
from __future__ import annotations

import copy
import sys
from pathlib import Path
from typing import Any, Callable, NoReturn, Optional

CONFIG_NAME = "devloops.config.yaml"

DEFAULT_CONFIG: dict[str, Any] = {
    "project": {"base_branch": "main"},
    "forge": {"type": "auto", "url": "", "remote": "origin", "token_env": ""},
    "commands": {"test": "", "lint": "", "build": ""},
    "state_dir": ".devloops",
    "producer": {
        "default_period": "24h",
        "max_new_issues_per_run": 3,
        "tasks": ["security", "e2e", "uiux", "regression", "usage-logs", "doc-drift", "cleanup"],
        "task_skills": {},
        "task_periods": {"cleanup": "7d"},
        "task_max_new_issues": {},
    },
    "gatekeeper": {"rubric_paths": [], "required_checks": []},
    "qa": {
        "max_new_issues_per_tick": 3,
        "issue_labels": ["bug"],
        "post_merge": {"build": "", "test": "", "e2e": ""},
    },
    "pm": {
        "default_interval": "10m",
        "default_slots": 1,
        "default_delegation": "cursor",
        "definition_of_done": {},
    },
    "board": {"provider": "", "url": "", "ref": "", "confirmed": False},
}


def _strip_comment(line: str) -> str:
    in_quote = False
    quote_char = ""
    for i, ch in enumerate(line):
        if ch in ('"', "'"):
            if not in_quote:
                in_quote = True
                quote_char = ch
            elif quote_char == ch:
                in_quote = False
        elif ch == "#" and not in_quote:
            return line[:i]
    return line


def _parse_scalar(val: str) -> Any:
    val = val.strip()
    if not val:
        return ""
    if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
        return val[1:-1]
    if val == "[]":
        return []
    if val == "{}":
        return {}
    if val.startswith("[") and val.endswith("]"):
        items = [x.strip() for x in val[1:-1].split(",") if x.strip()]
        return [_parse_scalar(x) for x in items]
    lower = val.lower()
    if lower == "true":
        return True
    if lower == "false":
        return False
    if lower in ("null", "none", "~"):
        return None
    try:
        return int(val)
    except ValueError:
        pass
    try:
        return float(val)
    except ValueError:
        pass
    return val


def parse_yaml_subset(text: str) -> dict[str, Any]:
    """Parse a minimal YAML subset into nested dicts, lists, and scalars."""
    root: dict[str, Any] = {}
    # stack holds (indent, container, key_name)
    stack: list[tuple[int, Any, str | None]] = [(-1, root, None)]

    for raw_line in text.splitlines():
        line = _strip_comment(raw_line)
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        content = line.strip()

        while len(stack) > 1 and stack[-1][0] >= indent:
            stack.pop()
        parent_indent, container, key_name = stack[-1]

        if content.startswith("- "):
            val = _parse_scalar(content[2:])
            if isinstance(container, list):
                container.append(val)
            elif isinstance(container, dict):
                if len(stack) >= 2 and isinstance(container, dict) and len(container) == 0 and key_name:
                    parent = stack[-2][1]
                    new_list = [val]
                    parent[key_name] = new_list
                    stack[-1] = (parent_indent, new_list, key_name)
                elif key_name and key_name in container and isinstance(container[key_name], list):
                    container[key_name].append(val)
        elif ":" in content:
            key, val = content.split(":", 1)
            key = key.strip()
            val = val.strip()
            if isinstance(container, dict):
                if val == "":
                    new_dict: dict[str, Any] = {}
                    container[key] = new_dict
                    stack.append((indent, new_dict, key))
                else:
                    container[key] = _parse_scalar(val)
    return root


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge override into base."""
    result = copy.deepcopy(base)
    for k, v in override.items():
        if k in result and isinstance(result[k], dict) and isinstance(v, dict):
            result[k] = deep_merge(result[k], v)
        else:
            result[k] = copy.deepcopy(v)
    return result


def resolve_worktree_main_root(start_dir: Path | str | None = None) -> Path | None:
    """If start_dir (or cwd) is inside a git worktree, return the main checkout root.

    Resolves via the git common directory (commondir) so that sibling worktrees
    share their state directory and config file with the main checkout.
    """
    current = Path(start_dir).resolve() if start_dir else Path.cwd().resolve()
    for directory in [current, *current.parents]:
        git_target = directory / ".git"
        if git_target.is_file():
            try:
                content = git_target.read_text(encoding="utf-8").strip()
                if content.startswith("gitdir:"):
                    raw = content[len("gitdir:"):].strip()
                    git_dir = Path(raw)
                    if not git_dir.is_absolute():
                        git_dir = (directory / git_dir).resolve()
                    else:
                        git_dir = git_dir.resolve()

                    commondir_file = git_dir / "commondir"
                    if commondir_file.is_file():
                        commondir_rel = commondir_file.read_text(encoding="utf-8").strip()
                        common_git = (git_dir / commondir_rel).resolve()
                        if common_git.name == ".git" and common_git.parent.is_dir():
                            return common_git.parent
                        if common_git.is_dir():
                            return common_git

                    # Fallback if commondir is missing but git_dir is <main>/.git/worktrees/<name>
                    if git_dir.parent.name == "worktrees" and git_dir.parent.parent.name == ".git":
                        main_root = git_dir.parent.parent.parent
                        if main_root.is_dir():
                            return main_root
            except OSError:
                pass
    return None


def find_project_root(start_dir: Path | str | None = None) -> Path:
    """Find project root by walking up from start_dir (or cwd) for config or .git.

    When start_dir (or cwd) is inside a git worktree, resolves to the main
    checkout via the git common directory.
    """
    main_root = resolve_worktree_main_root(start_dir)
    current = main_root if main_root is not None else (Path(start_dir).resolve() if start_dir else Path.cwd().resolve())
    for directory in [current, *current.parents]:
        if (directory / CONFIG_NAME).is_file():
            return directory
        if (directory / ".git").exists():
            return directory
    return current


def find_config_file(start_dir: Path | str | None = None) -> Path | None:
    """Find devloops.config.yaml by walking up.

    When start_dir (or cwd) is inside a git worktree, resolves from the main
    checkout via the git common directory.
    """
    main_root = resolve_worktree_main_root(start_dir)
    current = main_root if main_root is not None else (Path(start_dir).resolve() if start_dir else Path.cwd().resolve())
    for directory in [current, *current.parents]:
        yaml_file = directory / CONFIG_NAME
        if yaml_file.is_file():
            return yaml_file
    return None


class ConfigError(ValueError):
    """Raised when a config file exists but cannot be read or parsed."""


EXIT_CONFIG_ERROR = 3


def run_main(main: Callable[[], Optional[int]]) -> NoReturn:
    """Run a script's main() and exit with its code.

    An unusable config exits 3 (ERROR) with a message. An uncaught exception
    would exit 1, which the gates use for NOOP, so a broken config would look
    like "nothing to do".
    """
    try:
        code = main()
    except ConfigError as e:
        sys.stderr.write(f"devloops config error: {e}\n")
        code = EXIT_CONFIG_ERROR
    sys.exit(code)


def load_config(start_dir: Path | str | None = None) -> dict[str, Any]:
    """Load devloops configuration with defaults.

    Without a config file the defaults apply. A config file that exists but cannot
    be read or parsed raises ConfigError: silently using the defaults would, for
    example, switch the base branch to `main` without anyone noticing.
    """
    cfg_file = find_config_file(start_dir)
    if cfg_file is None:
        return copy.deepcopy(DEFAULT_CONFIG)

    try:
        data = parse_yaml_subset(cfg_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ConfigError(f"cannot load {cfg_file}: {e}") from e
    if not isinstance(data, dict):
        raise ConfigError(f"cannot load {cfg_file}: the top level must be a mapping")
    merged = deep_merge(DEFAULT_CONFIG, data)
    validate_required_checks(merged)
    return merged


def validate_required_checks(cfg: dict[str, Any]) -> list[str]:
    """Validate gatekeeper.required_checks: must be a list of non-empty strings."""
    gk = cfg.get("gatekeeper")
    if not isinstance(gk, dict):
        return []
    raw = gk.get("required_checks", [])
    if not isinstance(raw, list) or any(not isinstance(item, str) or not item.strip() for item in raw):
        raise ConfigError(
            f"gatekeeper.required_checks must be a list of non-empty strings, got {raw!r}"
        )
    return [item.strip() for item in raw]


BOARD_PROVIDERS = ("forge", "ak5", "jira", "none")


def resolve_board(cfg: dict[str, Any]) -> dict[str, Any]:
    """The board decision: {provider, url, ref, confirmed}. provider is "" when unset."""
    board = cfg.get("board") or {}
    return {
        "provider": str(board.get("provider") or "").strip(),
        "url": str(board.get("url") or ""),
        "ref": str(board.get("ref") or ""),
        "confirmed": bool(board.get("confirmed")),
    }


def board_decision_issues(cfg: dict[str, Any]) -> list[tuple[str, str]]:
    """Board decision findings as (level, message) pairs, level "warn" or "fail"."""
    decided = resolve_board(cfg)
    provider = decided["provider"]
    if not provider:
        return [("warn", "provider UNSET: confirm the board during setup (board.provider: forge | ak5 | jira | none)")]
    if provider not in BOARD_PROVIDERS:
        return [("fail", f"provider unknown: {provider!r} (expected one of {', '.join(BOARD_PROVIDERS)})")]
    if not decided["confirmed"]:
        return [("warn", f"provider {provider} unconfirmed: confirm during setup")]
    return []


def base_branch(cfg: dict[str, Any] | None = None) -> str:
    """The one branch that every PR targets (D-007)."""
    cfg = cfg if cfg is not None else load_config()
    value = str((cfg.get("project") or {}).get("base_branch") or "").strip()
    if not value:
        raise ConfigError("project.base_branch must be set")
    return value


def get_state_dir(cfg: dict[str, Any] | None = None, start_dir: Path | str | None = None) -> Path:
    """`<main checkout>/<state_dir>`: the loop state that every worktree shares."""
    cfg = cfg if cfg is not None else load_config(start_dir)
    return (find_project_root(start_dir) / str(cfg.get("state_dir") or ".devloops")).resolve()
