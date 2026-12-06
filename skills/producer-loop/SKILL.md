---
name: producer-loop
description: 'Producer loop that audits the repository on a schedule (security, e2e, uiux, regression, usage-logs, doc-drift, cleanup) and files deduplicated candidate issues for the gatekeeper to validate. Use when the user types "/producer-loop", "/producer-loop 24h", "/producer-loop <task>", or asks for scheduled audits that file issues.'
---

# Producer Loop

`$SKILL_DIR` is the directory of this file. `S` = `$SKILL_DIR/scripts`. Run every `*.py` below as `python3 $S/<script>`, from any directory.
The producer files issues with the labels `auto:producer` and `auto:<task>`. The gatekeeper validates them (`validated` or `rejected`). Only the owner adds `approved`; then the worker takes the issue.

## Tasks

See [references/tasks.md](references/tasks.md): `security`, `e2e`, `uiux`, `regression`, `usage-logs`, `doc-drift`, `cleanup`. The config sets the task list, the period of each task (`producer.default_period`, `producer.task_periods`), and the cap on new issues (`producer.max_new_issues_per_run`, `producer.task_max_new_issues`). `producer.task_skills` maps a task to a project skill or command. A task without a map uses the generic checks.

## Tick

1. `tick_lock.py --lock` prints `TOKEN TOKEN`. `BUSY` (exit 2): another producer tick runs; stop.
2. Select the task. For `/producer-loop <task>`, use that task. Else `producer_gate.py --next` prints the most overdue task. `NOOP` (exit 1): report `Idle: no task is due.`, run `tick_lock.py --unlock --token TOKEN`, and stop.
3. Do the audit:
   1. Read the task in [references/tasks.md](references/tasks.md). If `producer.task_skills.<task>` is set, use that skill or command.
   2. Read the repository only. For `e2e`, run unsafe actions only in a temporary directory outside the repository.
   3. Write each finding with [references/issue-template.md](references/issue-template.md): English, ASD-STE100, requirements and evidence, and a stable finding key (one key for each distinct defect).
4. File the findings: write them as a JSON array of `{"task", "key", "title", "body"}` to a file outside the repository, then `file_issue.py --task <task> --findings <file> --create`. Without `--create`, it is a dry run. The script:
   - skips a finding whose fingerprint (`sha256(task + key)`) is in any open or closed issue (`<!-- producer:fp=HEX -->`),
   - stops at the cap for the task,
   - adds `auto:producer` and `auto:<task>`.
5. `producer_gate.py --done <task>`, then `tick_lock.py --unlock --token TOKEN`.
6. Report in one or two sentences: the task, the issues created (with links), and the number skipped.

Exit 4 or `LEASE LOST` from any command: stop at once.

## Hard rules

- Only create issues. Never edit code, push, open PRs, merge, close, delete, comment, or change labels on existing items.
- Never add `approved` or `validated`.
- When several valid approaches change the result, list them as options and ask for an owner decision in the issue. Do not let the worker guess.
- `cleanup` only proposes, in one rolling issue each week. It never deletes branches or closes issues, and never proposes to delete the base branch.
- Never put secrets, tokens, auth headers, private paths, or private network addresses in an issue.
- Use `forge.py` for every forge read. Do not call the forge CLI or API directly.

Commands: `/producer-loop` runs one tick now. `/producer-loop <task>` runs that task now. `/producer-loop 24h` runs this loop again every 24h, then runs one tick now. `/producer-loop status` prints `producer_gate.py --status` and does no work. `/producer-loop stop` stops the recurring tick; running ticks finish.
