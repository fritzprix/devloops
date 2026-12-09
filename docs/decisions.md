# Design decisions

Each entry is one rule of the target design. The code and the skills follow these rules. When a rule changes, change the entry; this file has no history.

| ID | Area | Decision |
| -- | ---- | -------- |
| D-001 | Install | The install agent shows the config draft to the owner. It commits the draft only after the owner approves it. |
| D-002 | Contract | The contract between the loops is fixed in core and is not a config value: the labels, the comment markers, the decider (`pr_state`), and the forge adapter (GitHub, Gitea, Forgejo). |
| D-003 | Install | In an existing repository, the install agent infers the config values first and asks only for confirmation. In an empty repository, it proposes the template defaults. |
| D-004 | Config | The required config values are `project.base_branch`, `commands`, and `gatekeeper.required_checks`. All other values have defaults. |
| D-005 | Install | `doctor.py` reports missing prerequisites, labels, and permissions. It changes nothing, except with `--init` (create the config from the template) or `--labels` (create the missing labels). |
| D-006 | Scheduling | Each loop runs from the repeat command of the agent (`/<loop> 10m`). While the PM schedule is armed, only the PM starts the other loops. |
| D-007 | Branches | The project has one base branch (`project.base_branch`). Every PR targets it. There are no staging or release layers. |
| D-008 | Branches | One issue has one branch (`<type>/<slug>-<n>`) and one PR. The worker rebases the branch on the base and pushes with `--force-with-lease`. There are no stacked PRs. |
| D-014 | Loops | The loops are worker, gatekeeper, producer, pm, and qa. qa tests the base after merges only; it does not review open PRs, and the merge does not wait for it. |
| D-016 | Owner | One human owner. The owner adds `approved` and answers `blocked:owner` and `decision:owner` items. |
| D-018 | Merge | The gatekeeper merges a PR only at the head X that it approved, when the required checks are green at X, the PR is not a draft, it has no conflict, and it has no `blocked:owner`. If the head moved, it does not merge. `merge.py` is the only caller of `forge.merge_pr`. |
| D-019 | Owner | `blocked:owner` is the only label that stops work: no loop works on an item with this label until the owner answers in a comment or removes the label. `decision:owner` asks the owner to set a criterion; the loops continue on the draft and no queue excludes the item. |
| D-020 | State | A waiting state is a label on the issue or PR. The slot state file does not keep it. |
| D-021 | Review | There is no review round limit. The gatekeeper keeps requesting changes until a finding is fixed. When the worker disputes a finding and the gatekeeper does not accept the dispute, the gatekeeper adds `blocked:owner` with one comment holding the finding, the worker's reason, its own evidence, and a recommendation. |
| D-022 | Worker | The worker has no skipped state. When it cannot finish an item, it posts the reason and adds `blocked:owner`. |
| D-023 | Comments | Every loop comment starts with a loop marker. A comment without a marker is a human comment; it is an owner comment when the loop account or a repository owner, member, or collaborator wrote it. |
| D-024 | Decider | The latest markers decide the state. Labels show the state and start CI. |
| D-025 | Worker | Just before it opens a PR, the worker checks for an open PR that closes the same issue. If one exists, it stops. |
| D-027 | CI | CI counts only the checks in `gatekeeper.required_checks` (all checks when the list is empty), from the latest run of each check. A required check without a green result is pending. |
| D-029 | State | Loop state is in one file, `<state_dir>/slots.json`, with one mutex, token leases, a PID liveness check, claims, and `current`. Each other loop keeps only what the forge cannot hold in `<state_dir>/<loop>.json`. |
| D-030 | Decider | `pr_state.decide` is the only PR decider. The worker, the gatekeeper, and the PM use it. |
| D-031 | Issues | An issue candidate has `approved`. The worker leaves out an issue that an open PR closes, or that a merged PR closed if it was not reopened after the merge; a parent issue (with sub-issues); and an issue with an open blocker. |
| D-032 | Review | Before a verdict, the gatekeeper writes a requirement table. A row without evidence, or `not met`, is a `G` item. |
| D-033 | Layout | The shared code is only in `skills/loop-shared`. The other skills have thin wrapper scripts and no copies. |
