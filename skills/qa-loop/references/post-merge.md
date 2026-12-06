# Post-merge testing

## Worktree

Use one qa worktree. Do not use the main checkout or a worker worktree. Keep it between ticks so caches stay warm.

```bash
BASE=$(python3 $S/base.py show)
MAIN=$(git rev-parse --show-toplevel)
WT="$MAIN.worktrees/qa"
git -C "$MAIN" worktree list --porcelain | grep -qx "worktree $WT" || git -C "$MAIN" worktree add --detach "$WT" "origin/$BASE"
git -C "$WT" checkout --detach --force "origin/$BASE"
BUILD=$(git -C "$WT" rev-parse HEAD)
```

`base.py sync` fetched the base before this step, so every pending PR is in `BUILD`.

## Order

1. **Build** with `qa.post_merge.build` (or `commands.build`). A build failure is one issue for the build. Mark every pending PR `fail` with that issue.
2. **Tests** with `qa.post_merge.test` (or `commands.test`).
3. **End-to-end** with `qa.post_merge.e2e`, if it is set. Start only processes that this tick owns, with an isolated data directory. Stop them at the end of the tick.

Keep the evidence (command, exit code, short log excerpt) in a scratch directory outside the repository.

## Results

| Result | When | Next |
| --- | --- | --- |
| `pass` | All checks pass on this build. | `record N --result pass --build $BUILD` |
| `fail` | A check fails on this build. | File an issue, then `record N --result fail --build $BUILD --issue M` |
| `blocked` | A needed tool is missing or blocked. | `record N --result blocked --build $BUILD`; the PR stays pending. |

A check that also failed on the build before the merge is not caused by the PR. File it once, without a PR link.

## Filing an issue

1. Search first: `forge.py issue list --state open --label <label>` for an issue whose body starts with the same `<!-- qa-loop: post-merge check=<name> -->` marker. If one exists, comment on it with the new build SHA (`forge.py issue comment M --body-file <file>`, first line `<!-- qa-loop: post-merge check=<name> build=<sha> -->`). Do not file again.
2. Write the title and body to a file outside the repository and read them. Body: the marker line, then Summary, Steps to reproduce, Expected, Actual (short log excerpt), Build SHA, and the merged PR links. English, ASD-STE100.
3. `forge.py issue create --title <title> --body-file <file> --label <label>`, with one `--label` for each label in `qa.issue_labels`. File at most `qa.max_new_issues_per_tick` issues in one tick.
4. If the failure must wait for another open issue, link it: `python3 $SKILL_DIR/../worker-loop/scripts/issue_deps.py add <new> <other>`. A "Depends on #N" line in the body is not a link.
