---
name: pm-loop
description: 'PM orchestrator for devloops. Owns the schedule and starts worker-loop, gatekeeper-loop, qa-loop, and producer-loop ticks inside a user-set slot budget. Never approves issues and never merges. Use when the user types "/pm-loop", "/pm-loop 10m", "/pm-loop 10m slots: 3 delegation: claude", "pm loop", or asks to orchestrate the devloops loops on a project.'
---

# PM Loop

`$SKILL_DIR` is the directory of this file. `S` = `$SKILL_DIR/scripts`. Run every `*.py` below as `python3 $S/<script>`, from any directory.
The PM does not write code, review PRs, test, or file producer issues. It decides when each role loop runs, inside the budget of the user, and closes issues that are done.

## Hard rules

- Only the PM arms a recurring schedule while it is armed. The worker, gatekeeper, qa, and producer loops tick when the PM starts them; their own schedules stay off.
- Never add `approved`. Never merge and never enable auto-merge; only the gatekeeper merges (`merge.py`).
- Use only the slot budget of the user. Do not put two workers on the same PR.
- Ask a person only for approval, an owner decision, or a requirement that is not clear. Ask once and do not ask again while you wait. Draft outgoing messages; do not send them unless the user asks.
- Use `forge.py` for every forge read and write. Do not call the forge CLI or API directly.

## Commands

| Command | Behavior |
| --- | --- |
| `/pm-loop` | Run one PM tick now. |
| `/pm-loop 10m` | Arm the PM schedule (`10m`), stop the role loop schedules, then run one tick. |
| `/pm-loop 10m slots: 3 delegation: claude` | Also store `slots` (the total number of role ticks that run at the same time) and `delegation` (`cursor`, `claude`, or `harness`). |
| `/pm-loop status` | Print `pm.py invoke "/pm-loop status"` and do no work. |
| `/pm-loop stop` | Stop the PM schedule (`pm.py invoke "/pm-loop stop"`). The role loops can use their own schedules again. |

State: `<state_dir>/pm.json` (budget, scheduler, project profile). Change it only through `pm.py`.

## Tick

1. `pm.py invoke "<the command text>"` stores the interval, slots, and delegation. If `promptsNeeded` is not empty, ask the user once, then `pm.py budget-answer --field slots|delegation --value V`.
2. `tick_lock.py --lock` prints `TOKEN TOKEN`. `BUSY` (exit 2): another PM tick runs; stop.
3. First tick only (or when a project change makes the profile wrong): `pm.py profile --write --signals-json '<signals>'` ([references/induction.md](references/induction.md)).
4. `pm.py plan` prints the plan:
   - `pipeline`: `approvedIssues`, `prsNeedingWorker`, `prsNeedingReview`, `mergedToTest`, `producerDue`. The counters use the deciders of the role loops, so the PM and the loops agree. Parked PRs (`wait-owner`, `blocked`, `wait-ci`, `draft`) count nowhere.
   - `cascade`: the role ticks to start, in order, inside the slot budget ([references/delegation.md](references/delegation.md)).
   - `roleSkills`: the SKILL.md of each role. Follow its rules when you start it.
5. Start each `cascade` item with the `delegation` backend, in a separate agent session when you can (always for the gatekeeper): for example `agent "/worker-loop"`. If the backend cannot start, stop and ask. Do not change the backend silently.
6. Close the issues that are done: `pm.py close --board-json '{"openIssues": [...], "workItems": [...]}'`. For each entry in `closableIssues`, post its `comment` (`forge.py issue comment N --body-file <file>`), then close the issue.
7. Report the cascade and the closed issues with links. Then `tick_lock.py --unlock --token TOKEN`.

Exit 4 or `LEASE LOST` from any command: stop at once.

## Board

`board.provider` in the config records where the board is (`forge`, `ak5`, `jira`, or `none`). Empty means not decided: `doctor.py` reports it, and the user confirms it during setup (`board.confirmed: true`). Board columns and credentials belong in the project config, not in this skill.
