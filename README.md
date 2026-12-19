# devloops v2

Minimal agent loop skills for autonomous issue implementation and PR review.
All state lives in the forge (labels, comments, PRs) and a lightweight claim lock - no state database.

## Install

Prerequisites: Node.js (`npx`), **bash**, `git`, `jq`, and the **forge CLI** for your adapter (see `skills/forge/SKILL.md`; default `github` uses `gh` logged in with the `workflow` scope: `gh auth login`, then `gh auth refresh -s workflow`). On **Windows**, run `.sh` scripts via Git Bash (`C:\Program Files\Git\bin\bash.exe`), not the System32 WSL `bash` stub; for `jq` without admin, see `skills/forge/SKILL.md`.

### For humans

```bash
npx skills add fritzprix/devloops --skill '*' -y
bash .agents/skills/forge/github.sh ensure_labels
```

The first command installs all three skills (`forge`, `worker-loop`, `gatekeeper-loop`) under `.agents/skills/` and records them in `skills-lock.json`. Prefer `--skill '*' -y` over `--all`: `--all` also passes `--agent '*'` and symlinks into every known agent folder (on Windows this can confuse `git`). The Snyk audit summary shown during install (`FAIL · HIGH`) is advisory and does not block installation. The second command uses the forge adapter (swap `github.sh` for `forgejo.sh` if `forge` in `.devloops.yml` is `forgejo`). Verify skills with `npx skills list` and labels with `bash .agents/skills/forge/github.sh ensure_labels` (stdout JSON should list all four devloops labels).

### Agent instruction (copy-paste)

Paste the block below into any agent that can run shell commands (Claude Code, Codex CLI, LibrAgent, ...), with its working directory set to the **target repository** workspace (the repo where devloops should run, not necessarily the devloops repo itself):

```text
Install the devloops skills for me in the current workspace.

1. Read `forge` from `.devloops.yml` (default `github`). Install prerequisites: Node.js/npx, bash, git, jq, and the forge CLI for that adapter (see `skills/forge/SKILL.md` — for `github`, run `gh auth status` and fix login or missing `workflow` scope with `gh auth login` / `gh auth refresh -s workflow`; these may open a browser). On Windows, use Git Bash for `.sh` scripts and follow the `jq` note in `skills/forge/SKILL.md` if needed.
2. Run: npx skills add fritzprix/devloops --skill '*' -y
3. If step 2 fails with SKILLS_PROMPT_REQUIRES_TTY or "Installation cancelled", rerun: npx skills add fritzprix/devloops --skill '*' -y --copy
4. From the repo root (git remote `origin` must point at this forge repo), run the forge setup script: `bash .agents/skills/forge/<forge>.sh ensure_labels` (e.g. `github.sh`). The JSON output must include all four labels: approved, blocked:human, gatekeeper:approved, gatekeeper:changes-requested.
5. Verify with `npx skills list`: forge, worker-loop and gatekeeper-loop must all be listed.
6. Report where the skills were installed and the result of each check. Do not start any loop yet.
```

## Skills

- `skills/forge`: Shared forge adapter with 12 JSON subcommands (`github.sh` via `gh`, `forgejo.sh` stub).
- `skills/worker-loop`: Runs one worker tick (fixes `changes`-requested or failing PRs, or implements an `approved` issue in a `git worktree`) using `claim.sh` for concurrency.
- `skills/gatekeeper-loop`: Single-instance PR reviewer with finding tracking, stuck detection, and auto-merge in `low` mode.

## Configuration (`.devloops.yml`)

| Field | Default | Description |
|---|---|---|
| `forge` | `github` | `github` or `forgejo` (stub) |
| `claim` | `local` | `local` (git common dir) or `git-ref` (stub) |
| `mode` | `high` | `high` (human merges) or `low` (gatekeeper merges) |
| `test_cmd` | - | Test command run by worker and gatekeeper |
| `coverage_cmd` | *(empty)* | Optional coverage command |
| `coverage_min` | `80` | Minimum coverage percentage when `coverage_cmd` is set |
| `stuck_rounds` | `10` | Consecutive rounds on a finding before `blocked:human` |
| `claim_ttl_min` | `60` | Claim lock TTL in minutes |
| `gatekeeper_user` | *(empty)* | Login whose verdict comments count. Empty = the forge account the loops run as (GitHub: `gh api user --jq .login`) |
| `merge_method` | `merge` | `merge`, `squash` or `rebase`. No automatic fallback; a failed merge labels the PR `blocked:human` |

## Labels

- `approved`: Added by a human to mark an issue ready for workers.
- `blocked:human`: Excludes an issue or PR from automated loops (added automatically when stuck).
- `gatekeeper:approved` / `gatekeeper:changes-requested`: Display-only verdict labels synced by the gatekeeper when posting a verdict (the verdict comment marker remains the single source of truth).

Create them on a new repo with `bash .agents/skills/forge/<forge>.sh ensure_labels` (see Install).

## Notes

- `Closes #N` closes the issue only when the PR merges into the repository's default branch. If the base branch is not the default branch, a human must close the issue after the merge. The worker skips an issue that already has a merged `devloops/issue-<N>` PR.
- To stop work on an issue, remove the `approved` label from it.