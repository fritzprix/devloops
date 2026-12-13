# devloops v2

Minimal agent loop skills for autonomous issue implementation and PR review.
All state lives in the forge (labels, comments, PRs) and a lightweight claim lock - no state database.

## Install

```bash
npx skills add <owner>/<repo>
```

This installs all three skills (`forge`, `worker-loop`, `gatekeeper-loop`).

Prerequisites: `git`, `gh` (logged in, with the `workflow` scope), `jq`.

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
