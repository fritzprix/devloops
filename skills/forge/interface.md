# Forge Adapter Interface

Every forge script (`github.sh`, `forgejo.sh`) implements the same 16 remote forge operations + 3 local helpers (`body_hash`, `issue_body_hash`, `issue_review`).

## Conventions

- Run from inside a git repository; the target repository is resolved from `git remote get-url origin`.
- `stdout` emits exactly one valid JSON value on success.
- `stderr` receives error messages; exit status is non-zero on failure.
- Comments are append-only (no delete/edit operation).

## Subcommands

### `list_issues <label>`
Lists open issues carrying `<label>`, oldest first (ascending `number`). Pull requests are not listed.

Output:
```json
[
  {"number": 1, "title": "Fix bug", "body": "...", "labels": ["approved"], "blocked": false, "blocked_by": [], "linked_prs": [{"number": 12, "state": "merged", "head": "devloops/issue-1", "base": "main"}]}
]
```
`blocked` is `true` when the issue has at least one open native blocking dependency (blocked-by link) in the forge, or at least one open issue `#<N>` listed on a `Blocked-by:` (or `Blocked by:`) line in its body, `false` otherwise. Closed blockers (native or `#<N>` references) do not make `blocked` true. Body `#<N>` references are checked against all open issues in the repository, not only issues carrying `<label>`, so an unapproved open blocker still blocks.

`blocked_by` is the sorted, deduplicated array of open blocker issue numbers (kept for backward compatibility alongside `blocked`). It merges two sources: body `Blocked-by:` references that resolve to an open issue, and the numbers of native blocked-by links (fetched from the forge dependencies endpoint for issues whose summary reports an open native blocker; entries the endpoint reports as closed are excluded). An issue can be `blocked: true` with an empty `blocked_by` when the forge reports an open native blocker count but the dependencies endpoint returns no open blocker number. Stacked-PR eligibility in `worker-loop` requires `blocked_by` to hold exactly one number.

`linked_prs` lists the pull requests that close the issue, ascending `number`: `{"number": N, "state": "open"|"merged", "head": "<branch>", "base": "<branch>"}`. Populated via batched GraphQL `closedByPullRequestsReferences(first: 20, includeClosedPrs: true)` (up to 50 issues per request; PRs closed without merge are excluded; the lookup is skipped entirely when no open issues carry the label, so `linked_prs` is `[]` for every entry). Workers use it to skip issues that already have an open or merged closing PR, instead of listing every merged PR of the repository.

### `create_issue <title> <body-file>`
Creates an issue with title `<title>`. The issue body is the contents of the file `<body-file>` (a path; no shell quoting limits), as `create_pr` and `update_pr` do.

Output:
```json
{"number": 12, "url": "https://github.com/owner/repo/issues/12"}
```

### `update_issue <issue> <body-file>`
Replaces the body of issue `<issue>` with the contents of the file `<body-file>` (a path; no shell quoting limits), as `update_pr` does. `pm-loop` uses it to clarify an issue body when answering `request-followup`; the body edit changes the issue's body hash and invalidates earlier issue-review markers.

Output:
```json
{"ok": true, "issue": 12}
```

### `close_issue <issue> [comment]`
Closes issue `<issue>` with reason `completed`. When `[comment]` is provided and non-empty, posts it as the closing comment. Idempotent: succeeds if the issue is already closed. Used to close issues whose closing PR merged into a non-default base branch (where GitHub's native `Closes #N` auto-close does not run).

Output:
```json
{"ok": true, "issue": 12}
```

### `list_prs <base> [open|merged|closed|all]`
Lists PRs targeting branch `<base>`, oldest first (ascending `number`). The optional second argument selects the state; the default is `open`. `closed` includes merged PRs and PRs closed without merge; use the `state` field to tell them apart. Use `merged` to find an issue whose `devloops/issue-<N>` PR is already merged.

When `<base>` ends with `*`, it is a branch-name prefix: every PR of the selected state is listed and only those whose base branch starts with the prefix (the part before `*`) are kept. This is the stacked-PR discovery mode, e.g. `list_prs devloops/issue-* open` lists all open PRs whose base is a `devloops/issue-*` branch. `<base>` = `*` alone (empty prefix) lists PRs of the selected state across all bases, e.g. `list_prs '*' open` lists every open PR of the repository.

Output:
```json
[
  {
    "number": 12,
    "title": "Fix bug",
    "head": "devloops/issue-1",
    "head_sha": "abc123...",
    "base": "main",
    "draft": false,
    "labels": [],
    "state": "open"
  }
]
```
`state` is `open`, `merged` or `closed`.

### `get_pr <pr>`
Returns details for PR `<pr>`.
`mergeable` is `true`, `false`, or `null` (when the forge has not yet computed mergeability). `state` is the lowercased PR state: `"open"`, `"merged"`, or `"closed"`. Stacked-PR parent checks call `get_pr <parent_pr>` directly and read `state` instead of listing PRs.

Output:
```json
{
  "number": 12,
  "title": "Fix bug",
  "head": "devloops/issue-1",
  "head_sha": "abc123...",
  "base": "main",
  "draft": false,
  "mergeable": true,
  "state": "open",
  "body": "Closes #1\n...",
  "labels": []
}
```

### `body_hash <get_pr-json-file|->`
Helper, not a forge operation (local only, no network). Computes the body hash for the verdict marker: save the output of `get_pr <pr>` to a file (or pipe it with `-`) and call it.
Definition: SHA-256 of the PR `body`, with `\r\n` and `\r` replaced by `\n` and all trailing whitespace removed, taking the first 12 hex characters. Worker and gatekeeper always use this helper, never their own hashing.

Output:
```json
"3f9c1a7b2e4d"
```

### `issue_body_hash <list_issues-json-file|-> <issue-number>`
Helper, not a forge operation (local only, no network). Computes the body hash for the issue-review marker (V2.5 draft-issue verification, `designs/v2.5/design.md` §4.2): save the output of `list_issues <label>` to a file (or pipe it with `-`) and call it with the issue number. Uses the exact same hash definition as `body_hash` (one definition, reused): line endings normalized, trailing whitespace removed, first 12 hex characters of the SHA-256 of the issue body. Fails (exit `1`) when the JSON is invalid or the issue number is not present. Callers always use this helper, never their own hashing; a PM body edit changes the hash and invalidates earlier `validated`/`accepted`/`followup` markers.

Output:
```json
"3f9c1a7b2e4d"
```

### `issue_review <comment_list-json-file|->`
Helper, not a forge operation (local only, no network). Parses the issue-review markers out of the output of `comment_list <issue>` (file or `-` = stdin) and prints the raw facts as one JSON array, chronological order preserved:

```json
[
  {"id": 123456789, "author": "octocat", "role": "gatekeeper", "body_hash": "3f9c1a7b2e4d", "result": "validated", "round": 1}
]
```

A marker only counts when it is the entire first line of the comment body and matches the grammar exactly (single spaces, fixed attribute order):

```
<!-- devloops:issue-review role=gatekeeper|worker body=<12-hex> result=validated|accepted|followup round=<positive-int> -->
```

Quoted, indented, fenced, off-first-line, or malformed markers are ignored. `issue_review` reports facts only: author validity (`gatekeeper_user` for `role=gatekeeper`, the running forge account for `role=worker`) and body-hash validity (must equal the current issue body hash from `issue_body_hash`) are judged by the callers, exactly like verdict markers. The latest valid marker per role wins; a changed body hash invalidates all earlier markers.

### `create_pr <base> <head> <title> <body-file>`
Creates a PR from `<head>` into `<base>`. The PR body is the contents of the file `<body-file>` (a path; no shell quoting limits), as `update_pr` does.

Output:
```json
{"number": 12, "url": "https://github.com/owner/repo/pull/12"}
```

### `update_pr <pr> <body-file>`
Replaces the body of PR `<pr>` with the contents of the file `<body-file>` (a path; no shell quoting limits). Only the body changes; the head commit does not.

Output:
```json
{"ok": true, "pr": 12}
```

### `retarget_pr <pr> <new-base>`
Changes the base branch of PR `<pr>` to `<new-base>`. Used to promote a stacked PR (base `devloops/issue-*`) to the CWD base branch after its parent PR merged (see `worker-loop`). Only the base changes; the body and head commit do not.

Output:
```json
{"ok": true, "pr": 12, "base": "main"}
```

### `ensure_labels`
Creates the devloops labels on the repository if they do not exist, or updates them idempotently if they do. Run once during install so humans can pick `approved` in the forge UI and `label_add` succeeds on a fresh repo.

Labels: the four core labels `approved`, `blocked:human`, `gatekeeper:approved`, `gatekeeper:changes-requested`, plus the six V2.5 draft-issue lifecycle labels (`designs/v2.5/design.md` §4.2, used by `pm-loop` and the adversarial draft-issue verification in worker/gatekeeper): `draft`, `validated`, `accepted`, `request-followup`, `pm:done`, `audit:blocker`.

Output:
```json
{"ok": true, "labels": ["accepted", "approved", "audit:blocker", "blocked:human", "draft", "gatekeeper:approved", "gatekeeper:changes-requested", "pm:done", "request-followup", "validated"]}
```
The `labels` array is sorted by name.

### `label_add <target> <label>`
Adds `<label>` to issue or PR number `<target>`.

Output:
```json
{"ok": true, "target": 12, "label": "blocked:human"}
```

### `label_remove <target> <label>`
Removes `<label>` from issue or PR number `<target>`. Idempotent: succeeds if the label is not present.

Output:
```json
{"ok": true, "target": 12, "label": "gatekeeper:changes-requested"}
```

### `comment_add <target> <body-file>`
Appends a comment to issue or PR number `<target>`. The comment body is the contents of the file `<body-file>` (a path; no shell quoting limits), as `create_pr` and `update_pr` do.

Output:
```json
{"ok": true, "target": 12, "url": "https://github.com/owner/repo/issues/12#issuecomment-..."}
```

### `comment_list <target>`
Lists comments on issue or PR number `<target>` in chronological order. `author` is the account login of the commenter (never empty for a normal account). Callers use it to accept verdict markers only from `gatekeeper_user`, and to parse issue-review markers (V2.5) with the `issue_review` helper, accepting them only from the respective reviewing role/account.

Output:
```json
[
  {
    "id": 123456789,
    "author": "octocat",
    "body": "...",
    "created_at": "2026-01-01T00:00:00Z"
  }
]
```

### `ci_status <sha>`
Returns the aggregate CI status for commit `<sha>` as a single JSON string: `"pass"`, `"fail"`, `"pending"`, or `"none"`. `"none"` means the commit has no checks and no statuses at all; it is not a pass. `ci_status` reports raw facts only and does not look at workflow files. `"pending"` means checks or statuses exist and some are still running.

Output:
```json
"pass"
```

### `merge <pr> <expect_head>`
Merges PR `<pr>` only if its current head SHA equals `<expect_head>`. The method is `merge_method` from `.devloops.yml` (`merge` | `squash` | `rebase`, default `merge`). There is no fallback to another method.

When the PR's base branch is **not** the repository's default branch (for example `dev/0.2.0`), GitHub does not auto-close issues referenced by `Closes #N` / `Fixes #N` / `Resolves #N` in the PR body. After a successful merge into a non-default branch, `merge` closes each referenced issue (`--reason completed`) on a best-effort basis and lists the closed issue numbers in `closed_issues` (any close failure warns on stderr without failing the already-completed merge). When merging into the default branch or when the PR body has no closing keywords, `closed_issues` is `[]`.

Exit status:
- `0`: merged.
- `3`: the head SHA moved (stale `<expect_head>`). Nothing was merged. This is not an error; try again on a later tick.
- `1`: any other failure (for example the method is not allowed in the repository, a protected branch, or a conflict). The reason is on stderr.

Output (exit `0`):
```json
{"ok": true, "pr": 12, "head_sha": "abc123...", "method": "merge", "closed_issues": []}
```
