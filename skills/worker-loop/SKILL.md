---
name: worker-loop
description: Runs one devloops worker tick: fixes changes-requested or failing devloops PRs, or implements one approved issue in a git worktree.
---

# worker-loop

One tick = one unit of work, then exit. No state DB; all state lives in the forge and claim store.

## Setup

- Read `.devloops.yml`: `forge` (default `github`), `test_cmd`, `coverage_cmd` (optional), `coverage_min`, `gatekeeper_user` (empty = the forge account you run as; GitHub: `gh api user --jq .login`).
- Use the `forge` skill script (`github.sh` or `forgejo.sh`) for all forge operations.
- Use `claim.sh` in this skill's directory for locking (`claim`, `refresh`, `release`).
- `base` = current branch of CWD (`git rev-parse --abbrev-ref HEAD`).
- Run `git fetch origin` before any worktree or branch operation, so `origin/*` refs are current.
- Do all code edits in a temporary detached `git worktree` (`git worktree add --detach <dir> <start>`); remove it when done. Detached worktrees do not collide with a branch that another worktree has checked out.

## Rules

- **No own PR**: any worker may claim and fix any target PR.
- **Target PR**: open, non-draft, `head` starts with `devloops/issue-`, `base` = CWD branch, no `blocked:human` label.
- **Valid verdict**: most recent comment, written by `gatekeeper_user` (check `author` in `comment_list`), whose first line matches `<!-- devloops:verdict head=<sha> body=<hash> result=approve|changes findings=G1:3,G2:1 -->` where `<sha>` equals the PR's current `head_sha` and `<hash>` equals the current body hash. Get the body hash with `body_hash` on the `get_pr` output; a verdict is valid only when both head and body hash match.
- **Claim lifecycle**: `claim <target>` returns `ok <token>` or `busy` (skip if `busy`). Call `refresh <target> <token>` at each step. If `refresh` returns `lost`, stop immediately and do not push. Call `release <target> <token>` when finished.
- Always push PR branches with an explicit lease: `git push --force-with-lease=<branch>:<sha-you-started-from> origin HEAD:refs/heads/<branch>` (for a new branch use `--force-with-lease=<branch>:`). A bare `--force-with-lease` is not safe here, because another local worker's `git fetch` moves the shared `origin/<branch>` ref.
- **Valid verdict marker**: the marker must be the first line of the comment. A marker that is quoted, indented, inside a code fence or written by another author is ignored.

## Tick (stop after completing one item)

1. **PR with valid verdict `changes`**:
   - Find a target PR whose valid verdict has `result=changes`.
   - `claim pr-<N>`. Checkout its branch in a `git worktree`.
   - Fix all findings, run `test_cmd` (and `coverage_cmd` against `coverage_min` when set), `refresh pr-<N> <token>`.
   - For an Evidence or Tests finding: take the body from `get_pr`, fix the section, write it to a temp file, and call `update_pr <pr> <body-file>`. The new body changes the body hash, so the old verdict is no longer valid and the gatekeeper reviews again.
   - Push (explicit lease), add a summary comment (`comment_add`), `release pr-<N> <token>`.

2. **PR with failing CI or merge conflict**:
   - Find a target PR where `ci_status(head_sha)` is `fail` or `none`, or `get_pr` has `mergeable: false` (skip `mergeable: null`).
   - `claim pr-<N>`. Checkout in a `git worktree`.
   - Fix CI failure or rebase onto `origin/<base>` for conflicts, run `test_cmd`, `refresh pr-<N> <token>`.
   - **CI must exist**: if `ci_status` is `none`, make CI run on pull requests on this PR: add a minimal CI workflow for the forge that runs `test_cmd`, or add the `pull_request` trigger to an existing workflow that lacks it.
   - Push (explicit lease), `release pr-<N> <token>`.

3. **New approved issue**:
   - If steps 1-2 found nothing, run `list_issues approved`.
   - Filter out issues with `blocked:human`, an existing open PR, or a merged PR whose head is `devloops/issue-<N>` (check `list_prs <base> merged`). A remote branch `devloops/issue-<N>` with no open or merged PR is an orphan from a crashed worker; do not skip it.
   - `claim issue-<N>`. Check again with `list_prs <base> all` that no open or merged PR has head `devloops/issue-<N>` (another worker may have finished after you listed); if one exists, `release` and stop.
   - **Orphan branch**: if remote `devloops/issue-<N>` exists and has no open or merged PR, resume on it: create a detached `git worktree` at `origin/devloops/issue-<N>`, check the work, run `test_cmd`, then open the PR with `create_pr` (body as below). Do not re-implement the issue.
   - Otherwise create a detached `git worktree` at `origin/<base>`, then `git switch -c devloops/issue-<N>` in it. If a local branch of that name already exists from a crashed run, delete it first (`git branch -D`; it has no remote and no PR).
   - Read relevant code, implement the fix, run `test_cmd` (and `coverage_cmd` against `coverage_min` when set), `refresh issue-<N> <token>`.
   - **CI must exist**: if the repo has no CI workflow for the forge that runs on pull requests, add a minimal one that runs `test_cmd` (or add the `pull_request` trigger to an existing workflow), in this same PR.
   - Push (explicit lease, new branch).
   - `create_pr` into `<base>` with body containing:
     - `Closes #<N>`
     - `## Evidence` (`file:line` references you read)
     - `## Tests` (`test_cmd` and its output)
   - `release issue-<N> <token>`.
