---
name: worker-loop
description: 'Runs devloops worker ticks: fixes changes-requested or failing devloops PRs, or implements one approved issue in a git worktree. Invoke as worker-loop (one tick now), worker-loop <interval> (for example worker-loop 10m; registers a recurring schedule first, then one tick), or worker-loop stop (cancels the recurring schedule).'
---

# worker-loop

One tick = one unit of work, then exit. No state DB; all state lives in the forge and claim store.

## Commands

- `worker-loop` (no interval): run one tick now and exit.
- `worker-loop <interval>` (for example `worker-loop 10m`): before starting the tick, check if a recurring schedule for `worker-loop` in this repository already exists in the host agent's scheduler. If none exists, create one that runs every `<interval>`. Then run one tick now.
- `worker-loop stop`: stop or remove the recurring `worker-loop` schedule for this repository; do not kill a tick that is already running.
- Schedule prompt rule: when creating the recurring schedule, set its prompt to invoke the `worker-loop` skill for one tick (read `SKILL.md` and follow every tick step in order). Do not paraphrase or omit tick steps in the scheduled prompt.
- If the host agent has no recurring scheduler tool, say so clearly and still run one tick now.

## Setup

- **Sync skills**: unless the current repository is devloops itself (a `skills/worker-loop/SKILL.md` file exists at the repository root) or this skill runs from a Claude Code plugin install (a `.claude-plugin/plugin.json` file exists next to the `skills/` directory above this file), run `npx skills add fritzprix/devloops --skill '*' -y`. If the command fails (for example offline), warn and continue with the installed copy. If this `SKILL.md` changed, re-read it before running the tick.
- Read `.devloops.yml`: `forge` (default `github`), `test_cmd`, `coverage_cmd` (optional), `coverage_min`, `gatekeeper_user` (empty = the forge account you run as; GitHub: `gh api user --jq .login`).
- Use the `forge` skill script (`github.sh` or `forgejo.sh`) for all forge operations.
- Use `claim.sh` in this skill's directory for locking (`claim`, `refresh`, `release`).
- `base` = current branch of CWD (`git rev-parse --abbrev-ref HEAD`).
- Run `git fetch origin` before any worktree or branch operation, so `origin/*` refs are current.
- Do all code edits in a temporary detached `git worktree` (`git worktree add --detach <dir> <start>`); remove it when done. `<dir>` must be a temporary directory outside the repository workspace (for example under the OS temp directory) and must be accessed by its absolute path, never inside the repository or an agent-internal directory. Detached worktrees do not collide with a branch that another worktree has checked out.

## Rules

- **No own PR**: any worker may claim and fix any target PR.
- **Target PR**: open, non-draft, `head` starts with `devloops/issue-`, `base` = CWD branch, no `blocked:human` label.
- **Valid verdict**: most recent comment, written by `gatekeeper_user` (check `author` in `comment_list`), whose first line matches `<!-- devloops:verdict head=<sha> body=<hash> result=approve|changes findings=G1:3,G2:1 -->` where `<sha>` equals the PR's current `head_sha` and `<hash>` equals the current body hash. Get the body hash with `body_hash` on the `get_pr` output; a verdict is valid only when both head and body hash match.
- **Claim lifecycle**: `claim <target>` returns `ok <token>` or `busy` (skip if `busy`). The claim renews its lease automatically: a background heartbeat keeps it alive until `release <target> <token>`, or until the host process that claimed it exits (the claim then expires after the TTL and another worker may take over). Call `release <target> <token>` when finished.
- Always push PR branches with an explicit lease: `git push --force-with-lease=refs/heads/<branch>:<expected remote sha, empty if the branch must not exist yet> origin HEAD:refs/heads/<branch>`. Read the expected sha with `git ls-remote origin refs/heads/<branch>` after a `git fetch`. A bare `--force-with-lease` is not safe here, because another local worker's `git fetch` moves the shared `origin/<branch>` ref.
- **Valid verdict marker**: the marker must be the first line of the comment. A marker that is quoted, indented, inside a code fence or written by another author is ignored.

## Tick (stop after completing one item)

1. **PR with valid verdict `changes`**:
   - Find a target PR whose valid verdict has `result=changes`.
   - `claim pr-<N>`. Checkout its branch in a `git worktree`.
   - Fix all findings, run `test_cmd` (and `coverage_cmd` against `coverage_min` when set).
   - For an Evidence or Tests finding: take the body from `get_pr`, fix the section, write it to a temp file, run `validate_pr_body.sh <body-file> <worktree-dir>` (this skill's directory) and fix every reported error, and call `update_pr <pr> <body-file>`. The new body changes the body hash, so the old verdict is no longer valid and the gatekeeper reviews again.
   - Push (explicit lease), add a summary comment (`comment_add`), `release pr-<N> <token>`.

2. **PR with failing CI or merge conflict**:
   - Find a target PR where `ci_status(head_sha)` is `fail` or `none`, or `git merge-tree --write-tree origin/<base> <head_sha>` exits non-zero (the PR has a merge conflict).
   - `claim pr-<N>`. Checkout in a `git worktree`.
   - Fix CI failure or rebase onto `origin/<base>` for conflicts, run `test_cmd`.
   - **Evidence & Tests**: the fix or rebase moves `HEAD`, so the PR body's `## Evidence` (`file:line` references) and `## Tests` (`test_cmd` output) can go stale for the gatekeeper's checks. Take the body from `get_pr`, update both sections for the new `HEAD` and the `test_cmd` run, write it to a temp file, run `validate_pr_body.sh <body-file> <worktree-dir>` and fix every reported error, and call `update_pr <pr> <body-file>` before finishing the tick.
   - **CI must exist**: if `ci_status` is `none`, read the workflow files at the PR head yourself. If no workflow runs `test_cmd` on pull requests to `<base>`, add a minimal CI workflow for the forge that runs `test_cmd`, or add the `pull_request` trigger to an existing workflow. If a workflow should run on these pull requests, do nothing and skip this PR this tick (checks are not created yet). If `git merge-tree --write-tree origin/<base> <head_sha>` exits non-zero (the PR has a merge conflict), do not skip the PR; rebase it and push.
   - Push (explicit lease), `release pr-<N> <token>`.

3. **New approved issue**:
   - If steps 1-2 found nothing, run `list_issues approved`.
   - Filter out issues with `blocked:human`, `blocked: true` in the `list_issues` output (an open blocking dependency), an existing open PR, or a merged PR whose head is `devloops/issue-<N>` (check `list_prs <base> merged`).
   - `claim issue-<N>`, then `git fetch origin`. Check again with `list_prs <base> all`: if an open PR from `devloops/issue-<N>` exists, skip it (the PR flow handles it); if a merged PR exists, skip it. Otherwise continue. If you skip, `release` and stop.
   - Always start fresh: create a detached `git worktree` at `origin/<base>`, then `git switch -c devloops/issue-<N>` in it. If a local branch of that name already exists from a crashed run, delete it first (`git branch -D`). Do not resume an old remote `devloops/issue-<N>` branch; the push below overwrites it.
   - Read relevant code, implement the fix, run `test_cmd` (and `coverage_cmd` against `coverage_min` when set).
   - **CI must exist**: read the workflow files yourself. If none runs `test_cmd` on pull requests to `<base>`, add a minimal one that runs `test_cmd` (or add the `pull_request` trigger to an existing workflow), in this same PR.
   - Push with the explicit lease `--force-with-lease=refs/heads/devloops/issue-<N>:<current remote sha, or empty if none>` to `HEAD:refs/heads/devloops/issue-<N>`. This overwrites an existing remote `devloops/issue-<N>` (for example from a crashed run or a PR closed without merge).
   - Write the PR body to a temp file containing:
     - `Closes #<N>`
     - `## Evidence` (`file:line` references you read)
     - `## Tests` (`test_cmd` and its output)
   - Run `validate_pr_body.sh <body-file> <worktree-dir>` (this skill's directory) and fix every reported error; then `create_pr` into `<base>` with that file as `<body-file>` (as with `update_pr`, a path; the file's contents become the PR body; never pass the body text itself).
   - `release issue-<N> <token>`.
