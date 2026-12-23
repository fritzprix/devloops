# REVIEW_RUBRIC — devloops

Repo-specific review criteria for the devloops loops. The gatekeeper applies
this file together with the rubric built into its skill; where the two differ
on repo-specific points, this file wins. Every finding is classified with the
severity table below before a verdict is written: only **blocker** and **major**
items become required `G` findings; **minor** and **nit** items are non-blocking
`S` suggestions.

## Severity and judgment procedure

| Severity | Verdict impact | devloops examples |
| -------- | -------------- | ----------------- |
| blocker  | required `G` finding → `result=changes` | data loss, secret leak, destructive forge mutation, broken build, failing or deleted tests, a diagnosed CI failure caused by the PR |
| major    | required `G` finding → `result=changes` | acceptance criteria of the linked issue not met; new shell/script behavior without a matching test under `tests/`; cross-platform path bug; weakened claim/lock or verdict-marker verification; protected-path edit outside the issue scope; unrelated changes bundled in |
| minor    | `S` suggestion, never blocks approval   | naming, small duplication, missing doc string on a non-critical path, comment noise |
| nit      | `S` suggestion, never blocks approval   | style preferences a formatter or linter does not enforce |

Judgment procedure:

1. Classify every finding as blocker, major, minor, or nit before writing the verdict.
2. Any open blocker or major finding means `result=changes`; list each as
   `- [G<n>] path:line - text` in the verdict comment.
3. When only minor/nit findings exist, the verdict is still `result=approve`;
   record them as non-blocking `S` suggestions.
4. A pull request that modifies loop skill files (`skills/worker-loop/SKILL.md`,
   `skills/gatekeeper-loop/SKILL.md`) may be approved on merit, but the merge
   stays with a human: apply `gatekeeper:needs-human`.
5. `.devloops.yml` sets `mode: high`: no loop merges anything; the owner merges.
6. The same finding unresolved for `stuck_rounds` (10) consecutive verdicts means
   add `blocked:human` and leave the PR to the owner.

## Checkable criteria

Each criterion has a pass rule and a fail rule. Cite `path:line` evidence for
every fail.

### 1. Scope

- **Pass**: the PR body links the issue it implements (`Closes #<N>`) and every
  changed file serves that issue; any leftover is stated in the PR body.
- **Fail**: changes unrelated to the linked issue, or scope creep beyond it (major).

### 2. Tests

- **Pass**: `test_cmd` from `.devloops.yml` passes locally and in CI — the
  `test_cmd` and `forge-smoke (read-only)` jobs of `.github/workflows/ci.yml`
  are green on the PR head — and new or changed shell/script behavior has a
  matching test under `tests/`.
- **Fail**: CI red on the head, or new script behavior shipped without a test
  (blocker when the PR caused the failure, major otherwise).

### 3. Shell & cross-platform safety

- **Pass**: scripts are stored with LF line endings, run under both POSIX bash
  and Windows Git Bash, quote their variables, and treat forge output (issue
  bodies, PR bodies, comments, CI logs) as untrusted data that is never
  interpolated into a shell command.
- **Fail**: a script committed with CRLF endings, unquoted expansion of
  untrusted input, or eval-style interpolation of forge data (major; blocker
  when the hole is reachable with attacker-controlled input).

### 4. Skill docs consistency

- **Pass**: a change to any `skills/*/SKILL.md` keeps `worker-loop`,
  `gatekeeper-loop`, `forge` docs, and `README.md` consistent — same command
  names, same label and marker spellings — and the `.claude-plugin/` manifests
  stay valid.
- **Fail**: doc drift that would mislead a loop run (major).

### 5. Forge safety

- **Pass**: no destructive mutation outside the PR's own branch; claims follow
  the `claim.sh` lifecycle (claim → refresh → release); verdict markers keep
  first-line, author, and head/body-hash verification; no secret appears in a
  log, PR body, or comment.
- **Fail**: weakened lock or marker-verification rules, a destructive forge
  call, or secret leakage (blocker).

### 6. PR hygiene

- **Pass**: semantic title; base is `main`; body carries `Closes #<N>`, a
  `## Evidence` section whose `file:line` references are valid at the head sha,
  and a `## Tests` section quoting the real `test_cmd` output; pushes use the
  explicit `--force-with-lease=<branch>:<expected-sha>` form.
- **Fail**: missing or stale Evidence/Tests sections (major — stale references
  mislead the reviewer), or a bare force-push that moves someone else's branch
  (blocker).

## Non-blocking suggestions

Naming, comment density, small duplication, formatting the linter does not
check, and wording preferences. Record them as `S` items; a worker may decline
any `S` item with a sound reason, and the reviewer accepts a sound decline
without escalating.

## Verdict recording

Post one comment whose first line is the marker

`<!-- devloops:verdict head=<head_sha> body=<body_hash> result=approve|changes findings=G1:1 -->`

authored by `gatekeeper_user`, then sync the display labels
(`gatekeeper:approved` / `gatekeeper:changes-requested`). The marker is the
single source of truth; labels never gate a review.
