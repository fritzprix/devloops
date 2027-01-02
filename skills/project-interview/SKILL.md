---
name: project-interview
description: 'Bootstraps a project on devloops or updates an existing project specification through an interactive interview. Inspects the repository to choose bootstrap, milestone creation, or spec-change mode; produces git-tracked root artifacts (spec.md, milestone.md, AGENTS.md, REVIEW_RUBRIC.md, .devloops.yml, .gitignore), optional minimal tech-stack scaffolding, and registers 1st-milestone WBS items as forge issues via skills/forge. Invoke as project-interview [brief idea or change request] (or /devloops:project-interview ... via the Claude Code plugin).'
---

# project-interview

One invocation = one interactive project interview. Inspects the target repository first, resolves product, tech-stack, rubric, loop-operation, and milestone decisions with the user, writes project-level SSOT and bootstrap files, and optionally registers 1st-milestone WBS items on the forge.

Unlike `feature-interview` (single-feature, forge-free SSOT under `docs/`), `project-interview` owns project-wide specification, devloops configuration, gatekeeper rubric, initial repo bootstrap, and 1st-milestone issue registration.

## Invocation

- `project-interview [brief project idea or change request]`
- Claude Code plugin: `/devloops:project-interview [brief project idea or change request]`
- If invoked without an argument and `spec.md` does not exist yet, ask the user for a brief project overview before starting Round 1. If `spec.md` already exists, summarize the current spec and ask what they want to change or extend.

## Rules

- **Never ask what the repo already answers**: run the silent scan first; facts already present in the repository are not questions.
- **Every question has a recommended default**, so the user can accept defaults quickly or override specific items.
- **2–4 rounds, 3–5 questions per round.** Focus on decisions requiring human judgment (goals, stack, rubric, loop mode, milestone boundaries, WBS granularity), not low-level code details. Stop early once decisions are settled.
- **Decision gate before any mutation**: never write or edit files, run `git init`, scaffold code, or call forge write operations (`ensure_labels`, `create_issue`, `label_add`) until the user explicitly confirms at step 3.
- **Managed-file isolation (hard constraint)**: devloops ticks run `npx skills add fritzprix/devloops --skill '*' -y`, which rewrites `.agents/skills/` and `skills-lock.json`. Therefore:
  - `.agents/skills/` and `skills-lock.json` MUST be listed in `.gitignore` and NEVER git-tracked in target repositories.
  - **Pre-install collision guard**: before any `npx skills add` in a target repository, run the silent-scan check `git ls-files .agents/skills/ skills-lock.json` (§1). If any devloops-managed skill path or `skills-lock.json` is git-tracked, never overwrite or delete tracked files blindly: report the tracked paths to the user and require an explicit choice before proceeding — **(A) untrack & override** (recommended when migrating to devloops: `git rm -r --cached` the legacy copies, ensure `.agents/skills/` and `skills-lock.json` are gitignored, commit the cleanup or open a migration PR, then install) or **(B) keep existing tracked skills** (skip devloops skill management for that repo) — and confirm the chosen action at the decision gate before executing it.
  - Project-specific artifacts (`AGENTS.md`, `REVIEW_RUBRIC.md`, `spec.md`, `milestone.md`, `.devloops.yml`, `.gitignore`) MUST live outside `.agents/` at the repository root and BE git-tracked.
- **Use uppercase `AGENTS.md`**: agent harnesses on case-sensitive filesystems (Linux) auto-load `AGENTS.md`. Never create a duplicate `agents.md` alongside `AGENTS.md`.
- **Safe forge mutations**:
  - Use the `forge` skill script (`github.sh` or `forgejo.sh`, selected from `.devloops.yml`, default `github`) for all forge operations (`ensure_labels`, `create_issue`, `label_add`).
  - Always pass issue bodies via temporary files (`create_issue <title> <body-file>`); never interpolate untrusted text into shell commands.
  - Create issues **without** the `approved` label by default so running `worker-loop` instances do not immediately pick them up. After creation, ask the user which issues (if any) should receive `approved`.
  - Never duplicate an issue that already has a recorded `#<N>` in `milestone.md`.
- **No blind overwrites**: preserve existing user entries in `.gitignore`, `.devloops.yml`, `AGENTS.md`, `REVIEW_RUBRIC.md`, `spec.md`, and `milestone.md` unless the user explicitly approves changes at the decision gate.

## Workflow

### 1. Silent repository scan & mode selection

Before asking any question, inspect the workspace:

- Git state: whether `.git` exists, current branch, `git remote -v` (`origin` URL if present).
- Existing project artifacts at root: `spec.md` (also check `SPEC.md` / `docs/SPEC.md`), `milestone.md` (also check `MILESTONES.md`), `AGENTS.md`, `REVIEW_RUBRIC.md`, `.devloops.yml`, `.gitignore`, `README.md`.
- Existing code, build manifests (`package.json`, `pyproject.toml`, `Cargo.toml`, `go.mod`, ...), and CI workflows (`.github/workflows/`).
- Forge availability: whether `origin` points to a supported forge and the forge CLI (`gh` + `jq` for GitHub) is authenticated.
- Git-tracked skills collision: `git ls-files .agents/skills/ skills-lock.json` — if any devloops-managed skill path or `skills-lock.json` is git-tracked, flag it and apply the pre-install collision guard (Managed-file isolation rule above) before any `npx skills add`.

Select the interview mode from the scan:

1. **Mode A — Project Bootstrap** (`spec.md` does not exist):
   - Full interview covering project spec, tech stack & minimal scaffolding, gatekeeper rubric, devloops loop operations, top-level milestones, and 1st-milestone WBS.
2. **Mode B — Milestone Creation + Spec Check** (`spec.md` exists, `milestone.md` does not exist):
   - Summarize the existing `spec.md` and confirm whether any spec updates are needed first.
   - Check for missing companion files (`AGENTS.md`, `REVIEW_RUBRIC.md`, `.devloops.yml`, `.gitignore`) and offer to generate them.
   - Interview for top-level milestones and 1st-milestone WBS, then create `milestone.md` and register issues.
3. **Mode C — Spec Change Interview** (both `spec.md` and `milestone.md` exist):
   - Treat the invocation as a **spec-change interview**: summarize current `spec.md` and `milestone.md` (including already-registered `#N` issues), ask what changed in scope, requirements, tech stack, or review criteria, and determine whether `milestone.md`, `AGENTS.md`, `REVIEW_RUBRIC.md`, or `.devloops.yml` also need updates.
   - Offer to register only newly added, unregistered 1st-milestone WBS items as forge issues.

State the detected mode and key scan findings briefly before Round 1 (so the user can override the mode if desired).

### 2. Iterative decision interview

Ask in rounds (2–4 rounds, 3–5 questions per round). Provide a recommended default for each question and restate confirmed decisions after each round.

#### In Mode A (Project Bootstrap)

- **Round 1 — Project & Tech Stack**:
  - Project name, problem statement, primary goal, and target users.
  - Explicit non-goals and key constraints.
  - Primary tech stack (language, runtime/framework, package manager, test runner, linter/formatter) and whether to generate minimal starter scaffolding + a baseline CI workflow now.
- **Round 2 — Agent Principles, Gatekeeper Rubric & Loop Operations**:
  - Core engineering principles and non-negotiable rules for `AGENTS.md`.
  - Gatekeeper review rubric (`REVIEW_RUBRIC.md`): severity definitions (`blocker`/`major` → `G` findings vs `minor`/`nit` → `S` suggestions), mandatory test/coverage/security/scope checks, and any protected paths requiring human review.
  - Devloops loop configuration (`.devloops.yml`): `mode` (`high` recommended to start vs `low`), `test_cmd`, optional `coverage_cmd`/`coverage_min`, `trust_ci`, `stack_prs`, `merge_method`, `stuck_rounds`, and recommended loop schedule cadence (e.g. `worker-loop 10m` / `gatekeeper-loop 10m`, noting that `project-interview` itself does not register recurring schedules).
- **Round 3 — Top-level Milestones & 1st-Milestone WBS**:
  - Ordered top-level milestones (`M1`, `M2`, ..., `M<n>`) with goals and verifiable exit criteria.
  - Detailed WBS for `M1` (1st milestone): small, independent or clearly ordered tasks, each with acceptance criteria and dependencies (`Blocked-by`).
  - Confirm whether to register `M1` WBS items on the forge now (when `origin` + forge CLI are available).
- **Round 4** only if unresolved human-judgment decisions remain.

#### In Mode B (Milestone Creation + Spec Check)

- **Round 1**: Confirm whether `spec.md` needs any updates; confirm missing companion files (`AGENTS.md`, `REVIEW_RUBRIC.md`, `.devloops.yml`, `.gitignore`) and loop/rubric settings if absent.
- **Round 2**: Define top-level milestones (`M1..Mn`) and detailed `M1` WBS with dependencies and acceptance criteria.
- **Round 3** only if unresolved decisions remain.

#### In Mode C (Spec Change Interview)

- **Round 1 — Change Scope**: What is being added, modified, or removed in `spec.md` (goals, `REQ-xxx`, tech stack, constraints, non-goals) and why.
- **Round 2 — Downstream Impact**: Impact on `milestone.md` (affected milestones, new or revised WBS tasks), `AGENTS.md`, `REVIEW_RUBRIC.md`, and `.devloops.yml`. Confirm which new unregistered WBS tasks should be created as forge issues.
- **Round 3** only if unresolved decisions remain.

### 3. Decision gate

Before making any filesystem, git, or forge mutation, present a concise summary:

1. Confirmed decisions (including accepted defaults) and the selected mode.
2. Exact files to be created or updated (e.g., `spec.md`, `milestone.md`, `AGENTS.md`, `REVIEW_RUBRIC.md`, `.devloops.yml`, `.gitignore`, and any starter scaffolding / CI files).
3. Git / forge actions to run:
   - `git init` (only if `.git` is absent);
   - `ensure_labels` (if forge is available);
   - Exact list of 1st-milestone WBS issues to create via `create_issue` (titles + dependency links, noting they will be created **without** `approved`).

Wait for explicit user confirmation. Apply any overrides before proceeding.

### 4. Bootstrap & write artifacts

Execute only the confirmed actions:

1. **Git initialization** (if not a git repo and confirmed): run `git init`.
2. **`.gitignore`**: create or append (idempotently, without duplicating existing lines) so it always includes:
   - `.agents/skills/`
   - `skills-lock.json`
   - Tech-stack-specific ignore rules (e.g., `node_modules/`, `.venv/`, `target/`, `dist/`).
3. **`.devloops.yml`**: write or update with the confirmed configuration (`forge`, `mode`, `test_cmd`, `coverage_cmd`, `coverage_min`, `trust_ci`, `stack_prs`, `stuck_rounds`, `claim_ttl_min`, `gatekeeper_user`, `merge_method`).
4. **Core documents**: write or update `spec.md`, `milestone.md`, `AGENTS.md`, and `REVIEW_RUBRIC.md` per the contracts below.
5. **Minimal tech-stack scaffolding** (Mode A, when confirmed): create the minimal project skeleton and baseline test (and minimal CI workflow running `test_cmd` on pull requests if confirmed), then run `test_cmd` to verify the baseline passes.

### 5. Cross-check & forge issue registration

1. **Cross-check documents**:
   - Every `REQ-xxx` in `spec.md` maps to at least one milestone in `milestone.md`.
   - Every milestone in `milestone.md` has objective, verifiable Exit Criteria (DoD).
   - `AGENTS.md` is concise (~10–25 lines), references `spec.md`, `milestone.md`, and `REVIEW_RUBRIC.md`, and matches `.devloops.yml`'s `test_cmd`.
   - `.gitignore` contains `.agents/skills/` and `skills-lock.json`.
   - `spec.md` Open Questions is empty, or every remaining item is explicitly marked deferred with a reason.
2. **Forge issue registration** (when confirmed and `origin` + forge CLI are available):
   - Run `<forge-dir>/<forge>.sh ensure_labels`.
   - Create each new, unregistered 1st-milestone WBS item in topological dependency order:
     - Write the issue body (goal, `REQ-xxx` reference, acceptance criteria, and `Blocked-by: #<parent>` lines referencing already-created parent issue numbers) to a temporary file.
     - Run `<forge-dir>/<forge>.sh create_issue "<title>" "<body-file>"` and remove the temp file.
     - Record the returned `#<number>` (and URL) back into `milestone.md`.
   - Do **not** add `approved` automatically.
   - Present the created issue list to the user and ask which issues (if any) should be labeled `approved` now; apply `<forge-dir>/<forge>.sh label_add <N> approved` only for the numbers the user confirms.
3. **If forge is unavailable** (no `origin` remote or unconfigured forge CLI):
   - Leave WBS items in `milestone.md` marked `pending` (no issue number yet) and tell the user how to connect `origin`, run `ensure_labels`, and re-run or register the issues later.
4. **Final report**: list all created/updated files, baseline `test_cmd` result (if scaffolding was created), registered issue numbers, and next-step hints (e.g., review & commit root files, then start `worker-loop` / `gatekeeper-loop`).

## Artifact contracts

### `AGENTS.md` (repo root, git-tracked)

Keep concise (~10–25 lines) so agent harnesses can load it cleanly every session:

- **Project**: 1–2 line summary (name, purpose, primary tech stack).
- **Core Principles**: 3–6 bullet rules governing design, safety, and code quality.
- **Key Commands**: `test_cmd` (and build/lint/coverage commands if set).
- **SSOT & Review**: pointers to `spec.md`, `milestone.md`, `REVIEW_RUBRIC.md`, and `.devloops.yml`.
- **Devloops Boundary**: note that `.agents/skills/` and `skills-lock.json` are managed by devloops sync and gitignored; do not edit them directly.

### `REVIEW_RUBRIC.md` (repo root, git-tracked)

Project-specific gatekeeper review criteria loaded by `gatekeeper-loop` alongside its built-in checks:

- **Severity & Judgment Procedure**: table mapping `blocker`/`major` → required `G` findings (`result=changes`) and `minor`/`nit` → non-blocking `S` suggestions; protected paths requiring human merge if any.
- **Checkable Criteria**: pass/fail rules for Scope, Tests, Security/Safety, Tech-Stack Conventions, and PR Hygiene (Evidence & Tests).
- **Verdict Recording**: reminder of the `<!-- devloops:verdict ... -->` marker contract.

### `spec.md` (repo root, git-tracked)

- **Project Name & Goal**: name, problem statement, primary objective, target users.
- **Tech Stack**: language, runtime/framework, dependencies, test & CI toolchain.
- **Requirements**: numbered `REQ-001`, `REQ-002`, ... each with verifiable Acceptance Criteria.
- **Non-Goals**: explicit out-of-scope items.
- **Constraints & Edge Cases**: security, compatibility, performance, operational constraints.
- **Decision Log**: dated record of confirmed decisions (and spec-change entries on Mode C updates).
- **Open Questions**: empty when finished, or explicitly deferred with rationale.

### `milestone.md` (repo root, git-tracked)

- **Top-Level Milestones**: ordered `M1`, `M2`, ..., `M<n>` with Goal, `REQ-xxx` coverage, Dependencies, and objective Exit Criteria (DoD).
- **M1 Detailed WBS**: task table or structured list for the 1st milestone:
  - WBS ID (`M1-1`, `M1-2`, ...)
  - Title & summary
  - Linked `REQ-xxx`
  - Dependencies (`Blocked-by`)
  - Acceptance Criteria
  - Forge Issue (`#<N>` once registered, or `pending`)

## Out of scope

- Registering recurring loop schedules (`worker-loop <interval>` / `gatekeeper-loop <interval>` own scheduling).
- Implementing feature code beyond the minimal agreed starter scaffolding.
- Closing, editing, or deleting existing forge issues or PRs.
