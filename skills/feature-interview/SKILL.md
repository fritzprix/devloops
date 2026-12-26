---
name: feature-interview
description: 'Turns a brief, rough feature request into production-ready SSOT documents (SPEC.md, DESIGN.md, MILESTONES.md, README.md) through an interactive decision interview with recommended defaults and a decision gate. Purely in-repo: makes no forge calls and needs no git remote or forge CLI. Invoke as feature-interview <brief request> (or /devloops:feature-interview <brief request> via the Claude Code plugin).'
---

# feature-interview

One invocation = one interview. Takes a brief request, interactively resolves the decisions that require human judgment, then generates SSOT documents that both humans and a future planner/PM loop can consume.

## Invocation

- `feature-interview <brief request>` — the argument is the rough idea or request.
- Claude Code plugin: `/devloops:feature-interview <brief request>`.
- If invoked without a brief request, ask the user for one before anything else.

## Rules

- **No forge mutations**: never call the forge adapter (`skills/forge/*`) and never create or modify issues, labels, PRs, or milestones. The skill must also work in an empty directory with no git remote and no forge CLI configured.
- **Never ask what the repo already answers**: run the silent scan first; facts present in the repository are not questions.
- **Every question has a recommended default**, so the user can accept defaults quickly or override specific items.
- **2–4 rounds, 3–5 questions per round.** Focus only on decisions requiring human judgment — not low-level implementation details. Stop early when the remaining decisions are resolved.
- **Write files only after the decision gate** (step 3) and explicit user confirmation.

## Workflow

### 1. Silent repository scan

Before asking anything, inspect the repository: layout, `README.md`, `docs/`, `.devloops.yml`, CI workflows, build manifests (`package.json`, `pyproject.toml`, `Cargo.toml`, ...), and `git remote -v`. Record:

- the tech stack and existing conventions;
- existing documents that must not be blindly overwritten (especially `README.md` and `docs/design.md`);
- whether this is a **greenfield** (empty or new project) or **brownfield** (feature inside an existing repo) case — this drives file placement below.

### 2. Iterative decision interview

Ask in rounds (2–4 rounds, 3–5 questions each). Give a recommended default for every question and restate the confirmed decisions after each round so the user can correct or override.

- **Round 1 — problem & scope**: the problem to solve and its value; target users; core flows (happy path and key alternates); in-scope vs out-of-scope; explicit non-goals; success criteria.
- **Round 2 — architecture & contracts**: components and their responsibilities; data and interface contracts; integration points; error and failure policies (retries, degradation, recovery); compatibility constraints.
- **Round 3 — production readiness & milestones**: security requirements; testing strategy; observability (logging, metrics, alerts); rollout and migration plan; milestone breakdown and ordering.
- **Round 4** only when unresolved human-judgment decisions remain.

Low-level implementation details (library choice inside one component, naming, refactoring steps) are decided during implementation, not in the interview.

### 3. Decision gate

Before writing any file, present to the user:

1. a summary of all confirmed decisions (including accepted defaults);
2. the exact file paths that will be created or updated (from the placement rules below, with `<slug>` resolved).

Wait for explicit user confirmation. Treat overrides as the answer.

### 4. Write & cross-check SSOT documents

Write the documents per the contracts below, then cross-check before finishing:

- every `REQ-xxx` in `SPEC.md` maps to a component in `DESIGN.md` and to at least one milestone in `MILESTONES.md`;
- every milestone in `MILESTONES.md` has objective, verifiable exit criteria (DoD);
- every relative link in `README.md` resolves to an existing file;
- `SPEC.md` Open Questions is empty, or each entry is explicitly marked deferred with a reason.

Fix any inconsistency found, then report the created/updated paths and the cross-check result.

## File placement

- **Greenfield / whole-project**: `README.md`, `docs/SPEC.md`, `docs/DESIGN.md`, `docs/MILESTONES.md`.
- **Brownfield / feature in an existing repo**: `docs/features/<slug>/SPEC.md`, `docs/features/<slug>/DESIGN.md`, `docs/features/<slug>/MILESTONES.md`, plus a minimal, user-confirmed update to the root `README.md` (add a link to the feature docs; never blindly overwrite an existing `README.md` or `docs/design.md`).
- `<slug>` is kebab-case derived from the feature name and is confirmed at the decision gate.

## SSOT document contracts

Structured so both humans and a future planner/PM loop can consume them.

### SPEC.md

- **Problem & Goal**: the problem, its value, and the goal of the feature.
- **Requirements**: numbered `REQ-001`, `REQ-002`, ... Each requirement has verifiable **Acceptance Criteria**.
- **Non-goals**: explicit statements of what is out of scope.
- **Constraints & Edge Cases**: compatibility, performance, security, and edge-case constraints.
- **Decision Log**: each confirmed decision with rationale and date.
- **Open Questions**: target empty when the interview finishes; otherwise each entry explicitly deferred with a reason.

### DESIGN.md

- **Architecture & Components**: components mapped to `REQ-xxx`.
- **Data/Interface Contracts**: schemas, APIs, and their error behavior.
- **Key Trade-offs**: ADR-style summary of rejected alternatives.
- **Production Readiness**: security, recovery, observability, deployment/migration.
- **Verification & Test Strategy**: how each requirement is verified.

### MILESTONES.md

Ordered milestones `M1`, `M2`, ..., `M<n>: Production`. Each milestone specifies:

- **Goal** and the `REQ-xxx` scope it delivers;
- **Depends on** (earlier milestones);
- **Exit Criteria** — objective, verifiable DoD;
- **Deferred Decisions / Risks**.

Do **not** pre-generate fixed per-issue lists: dynamic issue scaffolding belongs to a future planner/PM loop that reads the current milestone, the SSOT documents, and the repository state as work progresses.

### README.md

- Overview of the feature or project.
- Quick start / usage.
- Link index to `SPEC.md`, `DESIGN.md`, and `MILESTONES.md`.

## Out of scope

- Forge mutations (issues, labels, PRs, milestones) — this skill makes no forge calls and requires no changes to `skills/forge/`.
- Automated issue scaffolding / PM loop (tracked separately; a future skill consumes `MILESTONES.md` + SSOT + repo state).
- Changes to `worker-loop` or `gatekeeper-loop` tick logic.
