# devloops

Minimal agent loop skills for autonomous issue implementation and PR review.
All state lives in the forge (labels, comments, PRs) and a lightweight claim lock - no state database.

## Install

Prerequisites: Node.js (`npx`), **bash**, `git`, `jq`, and the **forge CLI** for your adapter (see `skills/forge/SKILL.md`; default `github` uses `gh` logged in with the `workflow` scope: `gh auth login`, then `gh auth refresh -s workflow`). On **Windows**, run `.sh` scripts via Git Bash (`C:\Program Files\Git\bin\bash.exe`), not the System32 WSL `bash` stub; for `jq` without admin, see `skills/forge/SKILL.md`.

### For humans

```bash
# Latest (default branch)
npx skills add fritzprix/devloops --skill '*' -y

# Pin to a specific branch, tag, or commit (e.g. dev/0.2.0 or v0.2.0)
npx skills add fritzprix/devloops#dev/0.2.0 --skill '*' -y

bash .agents/skills/forge/github.sh ensure_labels
```

The first command installs all eight skills (`forge`, `worker-loop`, `gatekeeper-loop`, `pm-loop`, `feature-interview`, `project-interview`, `orchestrator-loop`, `events`) under `.agents/skills/` and records them (including `"ref"` when `#<ref>` is specified) in `skills-lock.json`. Prefer `--skill '*' -y` over `--all`: `--all` also passes `--agent '*'` and symlinks into every known agent folder (on Windows this can confuse `git`). The Snyk audit summary shown during install (`FAIL · HIGH`) is advisory and does not block installation. The second command uses the forge adapter (`github.sh` by default; `forgejo.sh` is a phase 1 stub and will exit 1). Confirm the JSON output lists all ten devloops labels (the four core labels plus the six V2.5 draft-lifecycle labels `draft`, `validated`, `accepted`, `request-followup`, `pm:done`, `audit:blocker`) — verify the label list itself, not just exit code 0 / `ok: true` — then verify skills with `npx skills list`.

Installation only installs skills and labels — it never starts a loop or the `orchestrator-loop` setup interview. To configure the orchestrator, invoke `orchestrator-loop` separately (or ask for it explicitly during installation) and complete its interview through the Decision Gate, which writes `orchestrator.json`, before stopping.

### Claude Code plugin

Claude Code users can install the skills as a plugin instead of `npx skills add`:

```text
/plugin marketplace add fritzprix/devloops
/plugin install devloops@devloops
```

Run the interview skills with `/devloops:project-interview [brief idea or change]` or `/devloops:feature-interview <brief request>`, and invoke the loops manually with `/devloops:worker-loop`, `/devloops:gatekeeper-loop`, `/devloops:pm-loop`, or `/devloops:orchestrator-loop`, or on a schedule through the host scheduler (for example `/devloops:worker-loop 10m`, `/devloops:orchestrator-loop 30m`, or `/loop 10m /devloops:worker-loop` on hosts that have a `/loop` skill). Plugin installs skip the tick-start `npx skills add` sync, so no duplicate copies land under `.agents/skills/`.

### Agent instruction (copy-paste)

Paste the block below into any agent that can run shell commands (Claude Code, Codex CLI, LibrAgent, ...), with its working directory set to the **target repository** workspace (the repo where devloops should run, not necessarily the devloops repo itself):

```text
Install the devloops skills for me in the current workspace.

1. Preflight skills-collision check: run `git ls-files .agents/skills/ skills-lock.json`. If any devloops skill paths (e.g. `.agents/skills/forge/`, `.agents/skills/worker-loop/`) or `skills-lock.json` are git-tracked, stop and ask the user whether to untrack & override them (`git rm -r --cached`, add to `.gitignore`, commit) rather than silently deleting tracked files; only proceed after an explicit choice. Then ensure Node.js/npx is available (install Node.js if missing). Run: npx skills add fritzprix/devloops --skill '*' -y. If that fails with SKILLS_PROMPT_REQUIRES_TTY or "Installation cancelled", rerun: npx skills add fritzprix/devloops --skill '*' -y --copy. On re-install or upgrade of an existing install, `npx skills add` may skip existing `.agents/skills/` directories while bumping `skills-lock.json` — remove the devloops skill directories first (see Update & Version Pinning).
2. Read `forge` from `.devloops.yml` (default `github`). Install or fix remaining prerequisites (`bash`, `git`, `jq`, forge CLI) per `.agents/skills/forge/SKILL.md` (for `github`, run `gh auth status` and fix login or missing `workflow` scope; on Windows, run `.sh` scripts via Git Bash).
3. If `.devloops.yml` does not exist at the repository root, inspect the repository (such as CI workflows and build manifests) to infer `test_cmd`, write `.devloops.yml` with the detected `test_cmd` and safe defaults (`forge: github`, `mode: high`), and include its contents in the final report. If an existing CI workflow already runs that `test_cmd` on `pull_request` events and no `coverage_cmd` is configured, set `trust_ci: true` with a short comment that CI already runs `test_cmd`, so the gatekeeper does not re-run a heavy suite on a CI-green head. Tell the user to commit `.devloops.yml` to the repository (do not leave it untracked) so every worker, gatekeeper, and worktree reads the same config.
4. From the repo root (git remote `origin` must point at this forge repo), run: bash .agents/skills/forge/<forge>.sh ensure_labels (e.g. github.sh). Confirm the JSON output lists all ten labels (verify the list itself, not just exit code 0 / ok: true): approved, blocked:human, gatekeeper:approved, gatekeeper:changes-requested, draft, validated, accepted, request-followup, pm:done, audit:blocker.
5. Verify with `npx skills list` (forge, worker-loop, gatekeeper-loop, pm-loop, feature-interview, project-interview, orchestrator-loop, events). Report install paths and each check; do not start any loop and do not begin the `orchestrator-loop` setup interview — installation ends here. If the user explicitly asks to configure the orchestrator during installation, run the `orchestrator-loop` interview to completion (Decision Gate, write `orchestrator.json`) before stopping.
```

### Update & Version Pinning

To refresh the skills in a target repository, re-run `npx skills add fritzprix/devloops --skill '*' -y` (or `npx skills add fritzprix/devloops#<ref> --skill '*' -y` for a specific branch/tag/commit such as `dev/0.2.0` or `v0.2.0`) from the repository root. The `worker-loop`, `gatekeeper-loop`, and `orchestrator-loop` skills run this sync at the start of each tick unless the current repository is devloops itself, preserving the pinned ref in priority order: `--ref <ref>` argument → `skills_ref` in `.devloops.yml` → `"ref"` in `skills-lock.json` → default branch (`main`).

**Stale-directory caveat**: `npx skills add` updates `skills-lock.json` (`ref`/`commit`) but can silently skip overwriting existing `.agents/skills/<skill>` directories, leaving old skill files in place (observed when switching refs on existing installs; an `ensure_labels` exit code alone does not reveal it). Safe refresh pattern when switching refs or upgrading: remove the installed devloops skill directories first — `for k in $(jq -r '.skills | to_entries[] | select(.value.source == "fritzprix/devloops") | .key' skills-lock.json); do rm -rf ".agents/skills/$k"; done` — then re-run the `npx skills add` command and confirm `skills-lock.json`'s `ref`/`commit` matches the target. After a ref switch, re-run `ensure_labels` and verify the JSON output lists all ten labels (not just exit code 0 / `ok: true`).

To restart a loop on a specific version, pass `--ref <ref>` (for example `worker-loop 10m --ref dev/0.2.0`, `gatekeeper-loop 10m --ref dev/0.2.0`), or set `skills_ref: dev/0.2.0` in `.devloops.yml` so every team member and scheduled tick stays pinned to that ref.

For a repository that dogfoods devloops from a local checkout, the tick-start auto-sync skips the repository itself: after switching branches or pulling upstream changes, re-sync with `npx skills add . --skill '*' -y` from the repository root (reinstalls `.agents/skills/` from the local `skills/` directory). `npx skills update` does not refresh a `"source": "."` lock — it reports "No project skills to update" — so re-adding from the local checkout is the command that works.

## Skills

- `skills/forge`: Shared forge adapter with 15 remote forge operations (incl. `create_issue`, `update_issue`, `retarget_pr`) + 3 local helpers (`body_hash`, `issue_body_hash`, `issue_review`) (`github.sh` via `gh`, `forgejo.sh` stub).
- `skills/worker-loop`: Runs a worker tick that drains valid work items in priority order (fixes `changes`-requested or failing PRs, then implements `approved` issues in `git worktree`s) using `claim.sh` for concurrency.
- `skills/gatekeeper-loop`: Single-instance PR reviewer with finding tracking, stuck detection, and auto-merge in `low` mode. Also verifies `draft`/`pm:done` issues against the SSOT and `REVIEW_RUBRIC.md` (`validated` / `request-followup` issue-review markers).
- `skills/pm-loop`: Single-instance PM that drafts and maintains the issue backlog from SSOT (`spec.md`/`milestone.md`), answers `request-followup` (`pm:done`), and promotes `validated`+`accepted` issues to `approved` in `low` mode. Issue creation only — never edits production code or CI; CI/security audits become issues.
- `skills/feature-interview`: User-facing interactive spec interview (`feature-interview <brief request>`) that turns a rough idea into SSOT documents (`SPEC.md`, `DESIGN.md`, `MILESTONES.md`, `README.md`). Purely in-repo: no forge calls, works without a git remote.
- `skills/project-interview`: User-facing interactive project bootstrap & spec-change interview (`project-interview [brief idea or change]`) that detects existing `spec.md`/`milestone.md`, generates git-tracked root artifacts (`spec.md`, `milestone.md`, `AGENTS.md`, `REVIEW_RUBRIC.md`, `.devloops.yml`, `.gitignore`) and optional minimal scaffolding, and registers 1st-milestone WBS items as forge issues.
- `skills/orchestrator-loop`: Multi-project orchestrator (`orchestrator-loop [interval|stop]`) that runs a harness delegation spike, maintains `orchestrator.json`, allocates worker/gatekeeper threads across repositories by `min`/`max` and backlog count, releases idle threads, runs bottleneck postmortems, and reports portfolio status each tick.
- `skills/events`: Local event bus (`emit_event.sh` appends typed JSONL events to `<git-common-dir>/devloops/events.jsonl`) and the dual-mode `devloops-watch.sh` callback engine (standalone `--project` / orchestrator `--config`) that wakes loops immediately on state transitions; opt-in via `events_enabled`, cron polling stays the slow fallback (see the skill's `SKILL.md`).

Invoking a loop skill with an interval (for example `worker-loop 10m`, `gatekeeper-loop 10m`, or `orchestrator-loop 30m`) registers a recurring schedule in the host agent's scheduler first and then runs one tick; calling it without an interval runs a single tick (or setup/update interview for `orchestrator-loop`); `worker-loop stop`, `gatekeeper-loop stop`, or `orchestrator-loop stop` cancels the recurring schedule. Unlike the loop skills, `feature-interview` and `project-interview` are one-shot and interactive: each invocation runs a single interview and registers no schedule.

## Configuration (`.devloops.yml`)

| Field | Default | Description |
|---|---|---|
| `forge` | `github` | `github` or `forgejo` (stub) |
| `claim` | `local` | `local` (git common dir) or `git-ref` (stub) |
| `mode` | `high` | `high` (human merges) or `low` (gatekeeper merges) |
| `test_cmd` | - | Test command run by worker and gatekeeper |
| `coverage_cmd` | *(empty)* | Optional coverage command |
| `coverage_min` | `80` | Minimum coverage percentage when `coverage_cmd` is set |
| `trust_ci` | `false` | Opt-in: when `true`, the gatekeeper skips the local `test_cmd` run only when `ci_status(head_sha)` is `pass` and `coverage_cmd` is empty or omitted. Evidence verification and diff review always run. When inferring `.devloops.yml`, set `trust_ci: true` if CI already runs `test_cmd` on `pull_request` and `coverage_cmd` is unset. Commit `.devloops.yml` so every loop reads the same file |
| `stack_prs` | `false` | Opt-in: when `true`, the worker may start a blocked issue as a depth-1 stacked PR on its parent PR once that PR is gatekeeper-approved and CI-passing; stacked PRs carry a `<!-- devloops:stack ... -->` marker, are reviewed against their parent branch, and are promoted to the base branch (marker removed, `retarget_pr`) once the parent merges |
| `stuck_rounds` | `10` | Consecutive rounds on a finding before `blocked:human` |
| `issue_stuck_rounds` | `3` | Consecutive followup rounds on one draft issue before the reviewing role escalates it to `blocked:human` (V2.5 draft-issue verification) |
| `pm_min_backlog` | `2` | Minimum actionable issues (`approved` + in-flight `draft`) that `pm-loop` maintains from the SSOT |
| `claim_ttl_min` | `60` | Claim lock TTL in minutes |
| `gatekeeper_user` | *(empty)* | Login whose verdict comments count. Empty = the forge account the loops run as (GitHub: `gh api user --jq .login`) |
| `merge_method` | `merge` | `merge`, `squash` or `rebase`. No automatic fallback; a failed merge labels the PR `blocked:human` |
| `skills_ref` | *(empty)* | Optional branch, tag, or commit of `fritzprix/devloops` to pin during install and tick-start skill sync (e.g. `dev/0.2.0`, `v0.2.0`). Empty preserves `skills-lock.json`'s `ref` if present, or tracks the default branch (`main`) |
| `events_enabled` | `false` | Opt-in gate for the local event bus (`skills/events/`): when `false`, `devloops-watch` refuses to route events. Role loops emit state-transition events best-effort regardless (see `skills/events/SKILL.md`) |
| `watcher_debounce_ms` | `2000` | Coalescing window in milliseconds before `devloops-watch` dispatches a pending event |
| `watch_subscriptions` | *(empty)* | Comma-separated event types this repository subscribes to; empty = all catalog types |
| `wake_callback_worker` | *(empty)* | Trusted callback template for the `worker` role. Placeholders `{project_path}` `{role}` `{model}` `{event_type}` `{target_number}` are substituted with validated values only; event data otherwise reaches the callback via `DEVLOOPS_EVENT_TYPE` / `DEVLOOPS_PROJECT_PATH` / `DEVLOOPS_ROLE` / `DEVLOOPS_TARGET_NUM` env vars. Empty = advisory log only |
| `wake_callback_gatekeeper` | *(empty)* | Same as `wake_callback_worker` for the `gatekeeper` role |
| `wake_callback_pm` | *(empty)* | Same as `wake_callback_worker` for the `pm` role |

## Labels

- `approved`: Added by a human to mark an issue ready for workers. When adding it, also check that any forge `blocked-by` links are set on the issue. `list_issues` treats an issue as blocked when it has an open native `blocked-by` link or an open `#<N>` on a `Blocked-by: #N` line in the issue body, so dependencies can also be declared in the body (works on forges without a native dependency API).
- `blocked:human`: Excludes an issue or PR from automated loops (added automatically when stuck).
- `gatekeeper:approved` / `gatekeeper:changes-requested`: Display-only verdict labels synced by the gatekeeper when posting a verdict (the verdict comment marker remains the single source of truth). The worker removes `gatekeeper:approved` after a push or `update_pr` so the label cannot stay attached to a new, unreviewed head in `mode: high`.
- V2.5 draft-issue lifecycle labels (used by `pm-loop` and the adversarial draft-issue verification in worker/gatekeeper): `draft` (PM: newly drafted, awaiting verification), `validated` (gatekeeper: SSOT check passed; display-only), `accepted` (worker: scope check passed; display-only), `request-followup` (gatekeeper or worker: clarification needed), `pm:done` (PM answered the followup), `audit:blocker` (orchestrator auditor halt; phase 2, applied together with `blocked:human`). The issue-review comment marker `<!-- devloops:issue-review role=<gatekeeper|worker> body=<hash> result=<validated|accepted|followup> round=<n> -->` is the single source of truth for verification state; editing an issue body changes its body hash and invalidates earlier markers.

Create them on a new repo with `bash .agents/skills/forge/<forge>.sh ensure_labels` (see Install).

## Notes

- GitHub's native `Closes #N` auto-close only triggers when a PR merges into the repository's default branch. When running on a non-default base branch (for example `dev/0.2.0`), `forge merge` automatically closes `Closes`/`Fixes`/`Resolves #<N>` issues in `low` mode, and `gatekeeper-loop` reconciles and closes open `approved` issues whose closing PR already merged into `<base>` in both `high` and `low` modes so downstream `Blocked-by` chains do not stall.
- With `stack_prs: true`, an issue blocked by exactly one open blocker may start as a stacked PR (depth 1) when the blocker's PR is gatekeeper-approved and CI-passing; the stacked PR carries a `<!-- devloops:stack parent_pr=<P> parent_head=<sha> -->` marker and is automatically promoted to the base branch once the parent merges.
- To stop work on an issue, remove the `approved` label from it.