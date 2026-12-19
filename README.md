# devloops v2

Minimal agent loop skills for autonomous issue implementation and PR review.
All state lives in the forge (labels, comments, PRs) and a lightweight claim lock - no state database.

## Install

Prerequisites: Node.js (`npx`), `git`, `jq`, and the GitHub CLI (`gh`) logged in with the `workflow` scope (`gh auth login`, then `gh auth refresh -s workflow`).

### For humans

```bash
npx skills add fritzprix/devloops --all
```

This installs all three skills (`forge`, `worker-loop`, `gatekeeper-loop`) into your agent's skill directory (`.agents/skills/`, plus agent-specific dirs such as `.claude/skills/`) and records them in `skills-lock.json`. The Snyk audit summary shown during install (`FAIL · HIGH`) is advisory and does not block installation. Verify with `npx skills list`.

### Agent instruction (copy-paste)

Paste the block below into any agent that can run shell commands (Claude Code, Codex CLI, LibrAgent, ...), with its working directory set to the workspace where the skills should be installed:

```text
Install the devloops skills for me in the current workspace.

1. Check prerequisites and fix anything missing: Node.js/npx (install Node.js if absent), git, jq, and GitHub CLI (gh). For gh, run `gh auth status`; if it is not logged in or lacks the `workflow` scope, run `gh auth login` and then `gh auth refresh -s workflow` - these may open a browser, so tell me when you need me to complete one.
2. Run: npx skills add fritzprix/devloops --all
3. If step 2 fails with SKILLS_PROMPT_REQUIRES_TTY or "Installation cancelled", rerun it as: npx skills add fritzprix/devloops --skill '*' --agent '*' --yes
4. Verify with `npx skills list`: forge, worker-loop and gatekeeper-loop must all be listed.
5. Report where the skills were installed and the result of each check. Do not start any loop yet.
```

## Skills

- `skills/forge`: Shared forge adapter with 11 JSON subcommands (`github.sh` via `gh`, `forgejo.sh` stub).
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

## Notes

- `Closes #N` closes the issue only when the PR merges into the repository's default branch. If the base branch is not the default branch, a human must close the issue after the merge. The worker skips an issue that already has a merged `devloops/issue-<N>` PR.
- To stop work on an issue, remove the `approved` label from it.
