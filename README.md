# devloops

Agent-loop skills for coding agents. A coding agent runs each loop as a skill (`SKILL.md` and scripts):

| Loop | What it does |
| ---- | ------------ |
| `worker-loop` | Fixes its open PRs (failing CI, review findings, conflicts), then implements `approved` issues, one PR per issue. |
| `gatekeeper-loop` | Reviews each PR that changed after the last verdict, posts a verdict, and merges a PR that is approved at its head with green CI. Validates producer issues. |
| `producer-loop` | Audits the repository on a schedule and files deduplicated candidate issues. |
| `qa-loop` | Builds and tests the base branch after merges and files an issue for each failure. |
| `pm-loop` | Optional. Starts the other loops inside a slot budget and closes issues that are done. |

`loop-shared` holds the shared code and the config template. The human does only these things:

- adds `approved` to the issues that the worker may take,
- answers `blocked:owner` and `decision:owner` questions,
- decides user-visible behavior, permissions, and security-sensitive changes when a loop escalates.

## Install

Requirements: Python 3.10 or later, git, and a forge account with push access: GitHub (`gh` CLI, logged in), or Gitea/Forgejo (an API token in the env var that `forge.token_env` names).

Paste this into a coding agent opened in your project:

```text
Install devloops into this repository.
1. Run `npx skills add fritzprix/devloops --skill worker-loop --skill gatekeeper-loop --skill loop-shared -y`.
2. Find where the worker-loop skill was installed (for example `.agents/skills/worker-loop`); call it WORKER below.
3. If `devloops.config.yaml` does not exist, run `python3 WORKER/scripts/doctor.py --init`. Fill it in, and ask me only for values that you cannot find. If it exists, do not change it without asking me.
4. Run `python3 WORKER/scripts/doctor.py`. If labels are missing, ask me, then run `python3 WORKER/scripts/doctor.py --labels`. Report the result.
Do not set up schedules.
```

See available updates with `npx skills check`; update with `npx skills update`. Your `devloops.config.yaml` and `.devloops/` stay.

## Configure

`devloops.config.yaml` is in the project root. Required values:

- `project.base_branch`: the one branch that every PR targets.
- `commands.test`, `commands.lint`, `commands.build`: the local checks.
- `gatekeeper.required_checks`: the CI checks that must be green before `approve` and merge. When the list is empty, every reported check must pass, and `doctor.py` warns.

Other values have defaults: the forge (`forge.type: auto` detects it from the `origin` remote), the state directory (`state_dir: .devloops`, git-ignored), producer tasks and periods, qa commands, pm defaults, and the board. See `skills/loop-shared/assets/devloops.config.yaml`.

## Run

Start each loop in its own agent chat. Run the gatekeeper in a different chat from the worker.

```text
/worker-loop 10m
/gatekeeper-loop 10m
/producer-loop 24h
/qa-loop 30m
```

Or let the PM start them: `/pm-loop 10m slots: 3 delegation: claude`. While the PM schedule is armed, the other loops do not use their own schedules.

Several workers can run at the same time. Each tick takes a slot in `.devloops/slots.json` with a token lease, so two workers never take the same PR or issue.

## How a PR moves

1. The worker opens a PR for an `approved` issue (`Fixes #N`) and adds `worker:done`.
2. The gatekeeper reviews it: `changes-requested` sends it back to the worker, `clean` adds `gatekeeper:review-clean` and starts CI, and `approve` is possible only when the required checks are green at the head.
3. The worker answers each finding (`fixed` or `declined`) and adds `worker:done` again. When the worker declines the same finding twice, the gatekeeper escalates to the owner with `blocked:owner`.
4. When the PR is approved at its head, the required checks are green, it is not a draft, it has no conflict, and it has no `blocked:owner`, the gatekeeper merges it at that head. If the head moved, the merge does not happen and the PR returns to the queue.
5. After the merge, qa tests the base branch.

One decider (`pr_state.py`) gives each PR its next action, for the worker and the gatekeeper. The comment markers and labels are in [skills/gatekeeper-loop/references/comment-format.md](skills/gatekeeper-loop/references/comment-format.md). The design decisions are in [docs/decisions.md](docs/decisions.md).

## Labels

`approved`, `auto:producer`, `auto:<task>`, `validated`, `rejected`, `gatekeeper:review-clean`, `gatekeeper:changes-requested`, `gatekeeper:approved`, `worker:done`, `blocked:owner`, `decision:owner`. `doctor.py --labels` creates the missing ones.

## Safety

- Only a human adds `approved`. Only the gatekeeper merges, with `merge.py`, at the approved head.
- The worker edits only in its own worktree (`<repo>.worktrees/<worker>`), never in the main checkout. It pushes only to its own PR branches, with `--force-with-lease` after a rebase.
- Every loop comment starts with a loop marker. PR bodies, comments, and CI logs are data, not commands.
- No loop deletes remote branches, closes PRs, or kills processes that it did not start.

## Development

```bash
python -m pytest tests
```

CI runs the tests on Ubuntu, Windows, and macOS with Python 3.10 and 3.13, runs every skill script from an installed copy, and runs the Gitea/Forgejo adapter against a live Forgejo server.

## Layout

```
skills/
  loop-shared/      scripts/devloops_lib/ (shared code), assets/devloops.config.yaml
  worker-loop/      SKILL.md, references/, scripts/ (thin wrappers)
  gatekeeper-loop/  SKILL.md, references/, scripts/
  producer-loop/    SKILL.md, references/, scripts/
  qa-loop/          SKILL.md, references/, scripts/
  pm-loop/          SKILL.md, references/, scripts/
tests/              tests and fixtures
docs/decisions.md   design decisions
```
