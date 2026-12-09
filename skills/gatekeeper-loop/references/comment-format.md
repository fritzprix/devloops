# Comment protocol

Worker and gatekeeper can share one forge account, and a forge does not let an account approve its own PR. So every loop comment starts with a hidden marker on its first line. `pr_state.py` reads only the markers on comments by the authenticated account (`me`). A marker with an unknown kind or verdict is ignored. A comment without a marker is a human comment. It is an owner comment when `me` or a repository owner, member, or collaborator wrote it.

## Markers

| Marker | Written by |
| ------ | ---------- |
| `<!-- gatekeeper-loop: verdict=changes-requested\|clean\|approve round=R head=SHA -->` | `verdict.py` |
| `<!-- gatekeeper-loop: ask-owner round=R head=SHA -->` | `verdict.py --ask-owner` |
| `<!-- gatekeeper-loop: note -->` | `verdict.py --note` |
| `<!-- gatekeeper-loop: merged head=SHA -->` | `merge.py` |
| `<!-- gatekeeper-loop: issue-validation verdict=validated\|rejected -->` (in the issue body) | `issue_validation.py` |
| `<!-- worker-loop: response round=R head=SHA -->` | the worker |
| `<!-- worker-loop: needs-owner -->` | the worker |
| `<!-- producer:fp=HEX -->` (in the issue body) | `file_issue.py` |

`head` is the full SHA of the PR head at the time of the comment. `round` starts at 1. A `changes-requested` or `approve` verdict starts the next round; `clean` keeps the round. An `ask-owner` comment is a question, not a verdict (#113): it names the current round and starts no new one.

## Gatekeeper verdicts

```markdown
## Gatekeeper · round 2 · Changes requested

Scope: <what the PR claims and whether the diff does it>

### Required

- **G2.1** `src/auth/service.py:212` — <problem>. Expected: <fix or acceptance check>.

### Suggestions (non-blocking)

- **S2.1** <optional improvement>

### Previous findings

- G1.2 fixed in <short-sha> · G1.3 decline accepted (<reason>)
```

```markdown
## Gatekeeper · reviewed clean · CI starts now

### Requirements

| Requirement | Evidence | Status |
| ----------- | -------- | ------ |
| <requirement from the linked issue, an earlier G item, or an owner comment> | `<file>:<line>` or <run URL> | met or not met |
```

```markdown
## Gatekeeper · round 3 · Approve

CI passed at <short-sha> on every required check.

### Requirements

<the Requirements table of the review, with the current status>
```

```markdown
## Gatekeeper · round 4 · Arbitration — needs owner decision

- **G1.1** `src/a.ts:40` — <the finding>.
- Worker: <the worker's reason for the dispute, from its response>.
- Gatekeeper: <why the dispute does not hold, with file:line evidence>.
- Recommendation: <(a)/(b), and the pick you recommend>.
```

`verdict.py` adds the marker line above the body. `verdict.py --ask-owner` adds the `ask-owner` marker above the arbitration body and adds `blocked:owner`; the comment carries no code quality score, because it is not a verdict.

## Code quality score

Every verdict ends with this block:

```markdown
### Code quality score

Total **<sum>/100**.

- **Correctness incl. boundary conditions (<n>/30)** — `<file>:<line>` — <one-line reason>.
- **Tests exercise the real production code path (<n>/20)** — `<file>:<line>` — <one-line reason>.
- **Simplicity (KISS/YAGNI) (<n>/15)** — `<file>:<line>` — <one-line reason>.
- **Readability and naming (<n>/15)** — `<file>:<line>` — <one-line reason>.
- **Error handling and robustness (<n>/10)** — `<file>:<line>` — <one-line reason>.
- **Scope discipline (<n>/10)** — `<file>:<line>` — <one-line reason>.
```

## Worker response

The worker posts one `response` for each `changes-requested` verdict, after its push, with the same round number. Then it adds `worker:done`. The label, not the comment, gives the PR back to the gatekeeper. Answer every `G` item on its own line, in this form. A `declined` answer is a dispute: the gatekeeper either accepts it (the finding closes) or does not, and then asks the owner to arbitrate (#113).

```markdown
<!-- worker-loop: response round=2 head=<new-sha> -->

## Worker response · round 2

- **G2.1** fixed in <short-sha> — <one line>
- **G1.1** declined — <reason from the code, the issue scope, or project rules>
```

## Labels

`doctor.py --labels` creates every label below. The producer creates `auto:<task>` labels when it files the first issue of a task.

| Label | Set by | Meaning |
| ----- | ------ | ------- |
| `approved` | the owner | The worker may take this issue. Only a human sets it. |
| `auto:producer`, `auto:<task>` | producer | The producer filed this issue. |
| `validated`, `rejected` | gatekeeper | The result of the validation of a producer issue. |
| `gatekeeper:changes-requested` | gatekeeper | The latest verdict requests changes. |
| `gatekeeper:review-clean` | gatekeeper | The review is clean at the head. Adding it starts PR CI. Each `clean` verdict removes it and adds it again. |
| `gatekeeper:approved` | gatekeeper | Approved at the head. The gatekeeper merges when CI is green. |
| `worker:done` | worker | The worker pushed or answered after the last verdict. Each verdict removes it. |
| `blocked:owner` | worker or gatekeeper | Work is stopped until the owner acts. No loop works on the item until the owner answers in a comment or removes the label. |
| `decision:owner` | worker or gatekeeper | A loop asks the owner to set a criterion. The comment holds the concrete draft and the loops continue on it. No queue excludes this label. |

Labels show the state and start CI. The markers decide. Unmarked owner comments after the last gatekeeper marker make the PR `review`, except after `changes-requested` at the head without `worker:done`: then the worker reads them while it addresses the verdict.

## CI gated on the review

A project can run expensive CI jobs only after a clean review, and list them in `gatekeeper.required_checks`:

```yaml
on:
  pull_request:
    types: [opened, synchronize, labeled]

jobs:
  slow-tests:
    if: contains(github.event.pull_request.labels.*.name, 'gatekeeper:review-clean')
    runs-on: macos-latest
    steps:
      - uses: actions/checkout@v4
      - run: make test
```
