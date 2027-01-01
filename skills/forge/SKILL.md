---
name: forge
description: Shared forge adapter for devloops. Wraps GitHub (gh) and Forgejo (stub) behind 16 remote forge operations and 3 local helpers (19 JSON subcommands).
---

# forge

Shared forge adapter used by `worker-loop`, `gatekeeper-loop`, `pm-loop`, `project-interview`, and `orchestrator-loop`.
Kept as a skill so `npx skills add` installs it alongside the loop skills.

## Script Selection

Read `forge` from `.devloops.yml` (default: `github`):
- `github` -> `skills/forge/github.sh` (requires `gh` and `jq`)
- `forgejo` -> `skills/forge/forgejo.sh` (phase 1 stub)

When installed via `npx skills add`, invoke the script from this skill's directory (the directory containing this `SKILL.md`).

## Invocation

Run from the target repository's working directory. The repo is derived from `git remote get-url origin`.

```bash
<forge-dir>/github.sh <subcommand> [args...]
```

- stdout: exactly one JSON value.
- stderr: error messages (with non-zero exit code).

## Operations

See `interface.md` in this directory for exact arguments and JSON outputs:
- `list_issues <label>`
- `create_issue <title> <body-file>`
- `update_issue <issue> <body-file>`
- `close_issue <issue> [comment]`
- `list_prs <base> [open|merged|closed|all]` (trailing `*` in `<base>` = branch-name prefix mode)
- `get_pr <pr>`
- `create_pr <base> <head> <title> <body-file>`
- `update_pr <pr> <body-file>`
- `retarget_pr <pr> <new-base>`
- `body_hash <get_pr-json-file|->` (local helper, no network)
- `issue_body_hash <list_issues-json-file|-> <issue-number>` (local helper, no network; issue-review body hash, V2.5)
- `issue_review <comment_list-json-file|->` (local helper, no network; parses issue-review markers, V2.5)
- `ensure_labels` (install/setup; idempotent)
- `label_add <target> <label>`
- `label_remove <target> <label>`
- `comment_add <target> <body-file>`
- `comment_list <target>`
- `ci_status <sha>`
- `merge <pr> <expect_head>` (exit 3 = head moved, exit 1 = other failure; method from `merge_method`; closes `Closes/Fixes/Resolves #<N>` issues when merging into a non-default branch)

## Prerequisites

Run all forge scripts with **bash** (on Windows use [Git Bash](https://git-scm.com/), not the WSL `bash` stub in System32).

Per `forge` in `.devloops.yml` (default `github`):

- **github**: `gh` and `jq`. Log in with the `workflow` scope (`gh auth refresh -s workflow`). Without it, a push that adds `.github/workflows/*.yml` is rejected.
- **forgejo**: (phase 1 stub)

`jq` on Windows without admin: download `jq-windows-amd64.exe` from the [jq release](https://github.com/jqlang/jq/releases), rename to `jq.exe`, and put it on `PATH` (a new shell may be needed before agents see it).

## Rules

- Comments are append-only (never delete or edit comments).
- Diffs are read locally in a git worktree via `git diff <base>...<head>`, not via forge API.
