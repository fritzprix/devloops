# devloops - phase 1 design (one page)

Goal: build from an empty folder. Two loop skills + a user-facing interview skill + a shared forge adapter + a claim interface. All state is in the forge (labels, comments, PRs) and in the claim store.

## Folders
```
skills/
  forge/         SKILL.md (install and call path), interface.md (operations and I/O), github.sh, forgejo.sh (stub)
  worker-loop/SKILL.md
  gatekeeper-loop/SKILL.md
  feature-interview/SKILL.md   (user-facing interactive spec interview; no forge calls)
```
`forge` is also a skill folder, so `npx skills add` installs it together with the loop skills. The claim script (`claim.sh`) and the PR body preflight (`validate_pr_body.sh`) are in `worker-loop` (only the worker uses them; the worker runs the preflight on the body file before `create_pr`/`update_pr`).

## feature-interview (user-facing, no forge)
`skills/feature-interview/SKILL.md` is the upstream entry point: `feature-interview <brief request>` runs a silent repo scan, an iterative decision interview (2-4 rounds, recommended defaults for every question), a decision gate, and then writes SSOT documents (`SPEC.md`, `DESIGN.md`, `MILESTONES.md`, `README.md`; greenfield at the repo root, brownfield under `docs/features/<slug>/`) with a cross-check (REQ mapping, milestone exit criteria, README links). It makes no forge calls and needs no git remote. `MILESTONES.md` intentionally stops at milestones (Goal, REQ scope, Depends on, Exit Criteria, Deferred/Risks) with no fixed per-issue lists: dynamic issue scaffolding from milestones + SSOT is a separate future planner/PM loop, out of scope here.

## Forge adapter (12 remote forge operations + 1 local helper (body_hash), subcommand call + stdout JSON)
list_issues(label) - list_prs(base, [open|merged|closed|all]) - get_pr(head sha, base, draft, mergeable, body, labels) - create_pr(base, head, title, body-file) - update_pr(pr, body-file) - ensure_labels() idempotent install setup for the four devloops labels - label_add(target, label) - label_remove(target, label) - comment_add(target, body) - comment_list(target -> id, author login, body, created_at) - ci_status(sha) -> pass|fail|pending|none, raw facts only (pending = checks or statuses exist and some are still running; none = no checks and no statuses at all; not a pass). Scripts do not read workflow files; the gatekeeper and worker decide from the workflow files at the PR head. - merge(pr, expect_head) - exit 0 merged, 3 head moved (not an error, next tick), 1 other failure
Read the diff locally in a worktree with `git diff base...head`. Comments are append-only (no delete). Forgejo implements the same operations (phase 1 is a stub).

## Configuration `.devloops.yml`
forge (github|forgejo) - claim (local|git-ref) - mode (high|low) - test_cmd - coverage_cmd (optional, skip if absent) - coverage_min - trust_ci (optional boolean, default false; gatekeeper skips the local test_cmd run only when trust_ci is true, ci_status(head) is pass, and coverage_cmd is unset) - stuck_rounds (10) - claim_ttl_min (15) - gatekeeper_user (empty = the forge account that runs the loops) - merge_method (merge|squash|rebase, default merge)

## Labels / marker
- 2 control labels: `approved` (a human adds it to an issue), `blocked:human` (excludes from the automated loops)
- 2 display-only verdict labels (synced by the gatekeeper for human visibility; never read by loops as state): `gatekeeper:approved`, `gatekeeper:changes-requested`
- 1 verdict comment marker (single source of truth): `<!-- devloops:verdict head=<sha> body=<hash> result=approve|changes findings=G1:3,G2:1 -->` (finding id : consecutive unresolved count)
  The `body_hash` helper computes `body=<hash>` (first 12 hex chars of the sha256 of the `get_pr` body, line endings normalized to `\n`, trailing whitespace removed).
  A verdict is valid only when it matches both the current head and the current body hash. If either differs, the gatekeeper reviews again. A verdict counts only when its comment author equals `gatekeeper_user` (both loops ignore markers from other authors). (Native forge reviews are not used, because the forge rejects a review of your own PR with 422.)
- Required PR body sections: `## Evidence` (`file:line` of the code read), `## Tests` (test_cmd and its output)
- Branch name `devloops/issue-<N>`: 1:1 between issue and PR, and distinct from human PRs. Target PR = head starts with `devloops/issue-*`, base = CWD branch, open, non-draft, no `blocked:human`.

## Claim (concurrent workers, one interface)
`target` = `issue-N` or `pr-N`. 3 operations: claim(target) -> ok+token | busy, refresh(target, token), release(target, token). The token is the proof of ownership that claim returns. refresh and release work only when the token equals the current owner; otherwise they return `lost`. When a worker gets `lost`, it stops without pushing (another worker took the claim after it expired).
- **local** (phase 1 default, same PC): create the directory `$(git rev-parse --git-common-dir)/devloops/claims/<target>` atomically with `mkdir`. If it exists, the result is busy. On creation, write a random token to a file in the lock directory. refresh = `touch` if the token matches. release = delete if the token matches. Expired = mtime is older than claim_ttl_min. An expired lock is moved aside with `mv`, then `mkdir` runs again (so a new lock is not deleted). One reaper at a time holds a per-target guard and re-checks expiry under it. On `claim`, a detached background heartbeat (its PID recorded as `heartbeat.pid` in the lock directory) touches the lock every `ttl_sec / 3` seconds (minimum 1) so the lease stays fresh without worker action. It watches an ancestor PID - resolved by walking up past transient `sh -c`/`bash -c` shells that invoke `claim.sh`, so it watches the enclosing agent/harness process - and exits when the token file disappears or changes, when the watched PID dies, or when a max lifetime ceiling is reached (default 7200 s, `DEVLOOPS_CLAIM_HEARTBEAT_MAX_SEC`; `0` disables the heartbeat). `release` stops the recorded heartbeat PID before removing the lock.
- **git-ref** (multiple machines, added later): a non-force push of a new commit to the remote ref `refs/devloops/claims/<target>` succeeds for only one worker. release = `push :ref` with `--force-with-lease=<ref>:<my-sha>` using my commit sha as the expected value. token = my claim commit sha. refresh = push a new empty commit with `--force-with-lease=<ref>:<my-sha>`; on success, the token changes to the new sha. Expired = the commit time of the ref is older than claim_ttl_min. Takeover of an expired ref uses `--force-with-lease=<ref>:<old-sha>`.
The skills call only the interface. Both implementations use only the git common dir / git remote, and do not use the forge API or comments.
The heartbeat keeps the lease fresh while the host process lives; `refresh` remains supported but is no longer required per step. The worker releases when finished. After a crash the heartbeat stops with the host process and the claim expires after `claim_ttl_min`.
PR branch pushes use `--force-with-lease=<branch>:<start sha>` with an explicit expected value (if a claim expires and two workers overlap, only the first push applies; workers on the same PC share the `origin/<branch>` tracking ref, so a lease without an expected value is not safe).

## Worker tick (one tick = one unit of work, then exit)
base = current branch of the CWD. Work is done in a `git worktree`.
**There is no "own PR".** Any worker can claim and fix a target PR.
1. Target PR with a valid verdict of `changes` -> claim -> fix and test -> push -> summary comment -> release. For an Evidence/Tests finding, get the body with `get_pr`, fix it, and upload it with `update_pr` (a changed body changes the body hash, so the PR is reviewed again).
2. Target PR with ci_status fail or none, or mergeable false -> claim -> fix (rebase for conflicts) -> push -> release. If none, read the workflow files at the PR head: if no workflow runs test_cmd on pull requests to this base, add a minimal CI workflow for the forge (it runs test_cmd), or add the pull_request trigger to an existing workflow; if a workflow should run on these pull requests, skip this PR this tick. If `git merge-tree --write-tree origin/<base> <head_sha>` exits non-zero (the PR has a merge conflict), do not skip the PR; rebase it and push. (mergeable=null is undecided; skip it.)
3. If there is none above: an issue that is `approved`, is not `blocked:human`, has no open blocking dependency (`blocked: true` from `list_issues`: an open native blocked-by link or an open `Blocked-by: #N` line in the issue body), and has no open or merged PR whose head is `devloops/issue-N` (`list_prs` with merged) -> claim -> `git fetch` -> check again (open PR: skip, the PR flow handles it; merged PR: skip) -> new worktree from base, always start fresh -> read the code and implement -> test_cmd -> push with `--force-with-lease=refs/heads/devloops/issue-N:<current remote sha, or empty if none>` to `HEAD:refs/heads/devloops/issue-N` (overwrites an existing remote branch) -> write the PR body (`Closes #N`, Evidence, Tests) to a file and pass the file to `create_pr` (`<body-file>`) -> release. If the repository has no CI workflow for the forge that runs on pull requests, add a minimal workflow that runs test_cmd (or add the pull_request trigger to an existing workflow) to the same PR.

## Gatekeeper tick (only 1 runs, phase 1: PR review only)
1. Every tick, for every target PR (this step does not depend on the PR lacking a valid verdict and is not skipped when ci_status is none): if a target PR duplicates, or is superseded by, another open or already-merged PR (found with `list_prs <base> open` and `list_prs <base> merged`), and a routine rebase cannot resolve it, add `blocked:human`, remove `gatekeeper:approved` if it is present, and post one short comment that names the other PR, describes the overlap, and asks the owner whether to close or reconcile this PR. Never close a PR or issue; the owner decides.
2. Low mode: for a target PR with a valid (current head and body hash both match) verdict of approve, ci=pass, and mergeable, first check the linked issue (extract `<N>` from the branch `devloops/issue-<N>`): if its `blocked` is `true` in `list_issues approved` (a confirmed open blocked-by dependency: a native blocked-by link or an open `Blocked-by: #N` line in the issue body), skip merging that PR this tick - no `blocked:human`, no verdict. Otherwise call merge(pr, expect_head) (`merge_method`). Exit 3: skip. Other failure: add the `blocked:human` label and a comment with the failure reason; do not retry automatically with another method.
3. Every target PR without a valid verdict (current head and body hash), oldest first:
   - Open and verify the `file:line` references in Evidence, and check that the Tests section exists. If not, `changes`.
   - If ci_status(head) is none, read the workflow files at the PR head: if a workflow should run test_cmd on pull requests to this base, wait (skip this PR this tick, no verdict, does not count toward stuck); otherwise finding: CI does not run on pull requests.
   - Run test_cmd (and coverage_cmd) in its own worktree. If tests fail or coverage < coverage_min, `changes`. Skip the local test_cmd run only when `trust_ci` is true, ci_status(head) is `pass`, and coverage_cmd is unset, or when the rebase fast-path below applies; Evidence verification and the diff review always run.
   - Rebase fast-path: skip the local test_cmd run only when the most recent previous verdict from gatekeeper_user was `approve` for an earlier `<prev_head>`, `<prev_base>` resolves cleanly (`git merge-base <prev_head> origin/<base>`), `git range-diff <prev_base>..<prev_head> origin/<base>..<head_sha>` shows no patch changes, ci_status(head) is `pass`, and coverage_cmd is unset; run test_cmd normally whenever any condition is uncertain. Evidence verification and the diff review always run.
   - Review the diff and write `path:line` for each finding. If there are findings, `changes`; if none, `approve`.
   - Post the verdict comment, sync display verdict labels (`gatekeeper:approved` / `gatekeeper:changes-requested`), track findings, and run the stuck check (steps 4-5) before moving to the next PR.
4. Finding tracking: before posting a verdict, read the previous verdict marker of this PR (it can be for an older head). A still-unresolved previous finding keeps its id and its count + 1; a resolved finding is dropped; a new finding gets a new id with count 1. Write `- [G1] path:line - text` in the body. Missing Evidence/Tests, no CI checks (none), test failure and coverage below the minimum get an id like other findings.
5. Stuck: if a finding count reaches `stuck_rounds` (10), add `blocked:human` (both modes).

## Merge policy
| | high | low |
|---|---|---|
| issue `approved` | human | human (automatic approval is phase 2) |
| PR verdict | gatekeeper verdict | gatekeeper verdict |
| merge | human | gatekeeper: valid verdict=approve, ci=pass, mergeable, linked issue not `blocked: true` (`merge_method`; on failure `blocked:human`) |
| stuck | `blocked:human` | `blocked:human` |

## Out of scope
Issue validity check and automatic approval (phase 2) - `devloop` orchestrator, RFC issues (phase 3) - real Forgejo implementation - git-ref claim implementation (when needed) - multiple repositories - dynamic issue scaffolding from `MILESTONES.md` + SSOT (future planner/PM loop; `feature-interview` generates the SSOT documents and milestones only).
