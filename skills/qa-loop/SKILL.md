---
name: qa-loop
description: 'Post-merge QA loop. Each tick finds PRs merged into the base branch since the last tick, builds and tests the base in its own worktree, and files one issue for each failure. It does not review open PRs, and the gatekeeper merge does not wait for it. Use when the user types "/qa-loop", "/qa-loop 30m", "qa loop", or asks for a loop that tests merged changes.'
---

# QA Loop

`$SKILL_DIR` is the directory of this file. `S` = `$SKILL_DIR/scripts`. Run every `*.py` below as `python3 $S/<script>`, from any directory.
qa tests what was merged, on the base branch, not on PR branches. Read [references/post-merge.md](references/post-merge.md) before the first run.

## Tick

1. `tick_lock.py --lock` prints `TOKEN TOKEN`. `BUSY` (exit 2): another qa tick runs; stop.
2. `base.py sync`. Non-zero exit: report, unlock, and stop.
3. `qa_queue.py merged` prints the merged PRs that qa did not test yet (`pendingTests`). Exit 1: nothing to test; report `Idle: no merged PR to test.`, unlock, and stop. The first run only sets the cursor. To test older merges, use `qa_queue.py merged --since YYYY-MM-DD`.
4. Build and test the base once for all pending PRs ([references/post-merge.md](references/post-merge.md)).
5. For each pending PR, record the result: `qa_queue.py record N --result pass|fail|blocked --build SHA [--issue M]`. `blocked` keeps the PR pending for the next tick.
6. Report the build SHA, the results, and the issues with links. Then `tick_lock.py --unlock --token TOKEN`.

Before a long build, run `tick_lock.py --renew --token TOKEN`. Exit 4 or `LEASE LOST` from any command: stop at once.

## Hard rules

- Never edit product code, push, open PRs, merge, or close issues.
- Never add `approved`. A human approves the work.
- Never stop a process that this tick did not start.
- Use `forge.py` for every forge read and write. Do not call the forge CLI or API directly.
- Never put secrets, tokens, private paths, or personal names in an issue.

Commands: `/qa-loop` runs one tick now. `/qa-loop 30m` runs this loop again every 30m, then runs one tick now. `/qa-loop status` prints `qa_queue.py status` and does no work. `/qa-loop stop` stops the recurring tick; running ticks finish.
