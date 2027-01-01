#!/usr/bin/env bash
set -euo pipefail

# Tests for the two local issue-review helpers in github.sh:
#   issue_body_hash <list_issues-json-file|-> <issue-number>
#   issue_review <comment_list-json-file|->
# Both are local (no forge calls); the gh stub only satisfies require_cmd.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
GITHUB_SH="${REPO_ROOT}/skills/forge/github.sh"
STUB_DIR="$(mktemp -d)"
TMP_GIT="$(mktemp -d)"
FIX="${TMP_GIT}/fix"

cleanup() {
  rm -rf "$STUB_DIR" "$TMP_GIT"
}
trap cleanup EXIT

cat >"${STUB_DIR}/gh" <<'STUB'
#!/usr/bin/env bash
printf 'stub gh: unexpected invocation: %s\n' "$*" >&2
exit 1
STUB
chmod +x "${STUB_DIR}/gh"

git init -q "$TMP_GIT"
cd "$TMP_GIT"
git remote add origin https://github.com/test-owner/test-repo.git

export PATH="${STUB_DIR}:${PATH}"

failures=0

pass() {
  printf 'PASS: %s\n' "$1"
}

fail() {
  printf 'FAIL: %s\n' "$1" >&2
  failures=$(( failures + 1 ))
}

check() {
  local desc="$1" want="$2" got="$3"
  if [[ "$got" == "$want" ]]; then
    pass "$desc"
  else
    fail "$desc (want: $want, got: $got)"
  fi
}

mkdir -p "$FIX"

# --- fixtures -------------------------------------------------------------
MARK_GK='<!-- devloops:issue-review role=gatekeeper body=3f9c1a7b2e4d result=validated round=1 -->'
MARK_WK='<!-- devloops:issue-review role=worker body=3f9c1a7b2e4d result=followup round=2 -->'

# comment_list fixture: ids 1, 12, 13, 14 carry valid markers (chronological);
# the rest are quoted/indented/fenced/off-first-line/malformed and must be
# ignored by the parser.
jq -n --arg gk "$MARK_GK" --arg wk "$MARK_WK" '[
  {id: 1, author: "bot", created_at: "2026-01-01T00:00:00Z", body: ($gk + "\nSSOT verified.")},
  {id: 2, author: "bot", created_at: "2026-01-02T00:00:00Z", body: ("> " + $gk)},
  {id: 3, author: "bot", created_at: "2026-01-03T00:00:00Z", body: ("  " + $gk)},
  {id: 4, author: "bot", created_at: "2026-01-04T00:00:00Z", body: ("```\n" + $gk + "\n```")},
  {id: 5, author: "bot", created_at: "2026-01-05T00:00:00Z", body: ("Please see:\n" + $gk)},
  {id: 6, author: "bot", created_at: "2026-01-06T00:00:00Z", body: "<!-- devloops:issue-review role=bot body=3f9c1a7b2e4d result=validated round=1 -->"},
  {id: 7, author: "bot", created_at: "2026-01-07T00:00:00Z", body: "<!-- devloops:issue-review role=worker body=3F9C1A7B2E4D result=accepted round=1 -->"},
  {id: 8, author: "bot", created_at: "2026-01-08T00:00:00Z", body: "<!-- devloops:issue-review role=worker body=3f9c1a7b2e4d result=approved round=1 -->"},
  {id: 9, author: "bot", created_at: "2026-01-09T00:00:00Z", body: "<!-- devloops:issue-review role=worker body=3f9c1a7b2e4d result=followup round=0 -->"},
  {id: 10, author: "bot", created_at: "2026-01-10T00:00:00Z", body: "<!-- devloops:issue-review role=worker body=3f9c1a7b2e4d result=followup -->"},
  {id: 11, author: "bot", created_at: "2026-01-11T00:00:00Z", body: "plain comment, no marker"},
  {id: 12, author: "bot", created_at: "2026-01-12T00:00:00Z", body: ($wk + "\n- [Q1] clarify scope")},
  {id: 13, author: "bot", created_at: "2026-01-13T00:00:00Z", body: ($gk + "\r\ntext after CRLF")},
  {id: 14, author: "bot", created_at: "2026-01-14T00:00:00Z", body: "<!-- devloops:issue-review role=worker body=3f9c1a7b2e4d result=accepted round=1 -->"}
]' >"${FIX}/comments.json"

jq -n '[
  {number: 7, title: "Alpha", body: "## Goal\n\nDo X\n\n", labels: ["draft"]},
  {number: 8, title: "Beta", body: "Other body", labels: ["approved"]}
]' >"${FIX}/issues.json"

# --- issue_review parsing ---------------------------------------------------
out="$(bash "$GITHUB_SH" issue_review "${FIX}/comments.json")"
check "issue_review parses only the 4 valid markers" "4" "$(jq 'length' <<<"$out")"
check "issue_review keeps chronological order" "[1,12,13,14]" "$(jq -c '[.[].id]' <<<"$out")"
check "issue_review id=1 role" "gatekeeper" "$(jq -r '.[0].role' <<<"$out")"
check "issue_review id=1 body_hash" "3f9c1a7b2e4d" "$(jq -r '.[0].body_hash' <<<"$out")"
check "issue_review id=1 result" "validated" "$(jq -r '.[0].result' <<<"$out")"
check "issue_review id=1 round" "1" "$(jq -r '.[0].round' <<<"$out")"
check "issue_review id=1 author" "bot" "$(jq -r '.[0].author' <<<"$out")"
check "issue_review id=12 result" "followup" "$(jq -r '.[] | select(.id == 12) | .result' <<<"$out")"
check "issue_review id=12 round" "2" "$(jq -r '.[] | select(.id == 12) | .round' <<<"$out")"
check "issue_review id=14 role" "worker" "$(jq -r '.[] | select(.id == 14) | .role' <<<"$out")"

stdin_out="$(cat "${FIX}/comments.json" | bash "$GITHUB_SH" issue_review -)"
check "issue_review reads stdin" "$out" "$stdin_out"

empty_out="$(echo '[]' | bash "$GITHUB_SH" issue_review -)"
check "issue_review empty comment list" "[]" "$(jq -c . <<<"$empty_out")"

set +e
usage_err="$(bash "$GITHUB_SH" issue_review 2>&1)"
usage_rc=$?
set -e
if [[ "$usage_rc" -ne 0 && "$usage_err" == *"usage: github.sh issue_review"* ]]; then
  pass "issue_review rejects missing argument"
else
  fail "issue_review arity (rc=$usage_rc, err=$usage_err)"
fi

# --- issue_body_hash ---------------------------------------------------------
h="$(bash "$GITHUB_SH" issue_body_hash "${FIX}/issues.json" 7)"
if [[ "$h" =~ ^\"[0-9a-f]{12}\"$ ]]; then
  pass "issue_body_hash prints a quoted 12-hex hash"
else
  fail "issue_body_hash output shape (got: $h)"
fi

# One definition: the same body hashed through body_hash (get_pr-shaped JSON)
# must produce the identical hash.
jq -n '{body: "## Goal\n\nDo X\n\n"}' >"${FIX}/pr.json"
h_pr="$(bash "$GITHUB_SH" body_hash "${FIX}/pr.json")"
check "issue_body_hash matches body_hash for the same body" "$h_pr" "$h"

# Trailing whitespace and CRLF variants normalize to the same hash.
jq -n '[{number: 7, title: "Alpha", body: "## Goal\n\nDo X", labels: []}]' >"${FIX}/issues-trim.json"
check "issue_body_hash strips trailing whitespace" \
  "$h" "$(bash "$GITHUB_SH" issue_body_hash "${FIX}/issues-trim.json" 7)"
jq -n '[{number: 7, title: "Alpha", body: "## Goal\r\n\r\nDo X\r\n", labels: []}]' >"${FIX}/issues-crlf.json"
check "issue_body_hash normalizes CRLF" \
  "$h" "$(bash "$GITHUB_SH" issue_body_hash "${FIX}/issues-crlf.json" 7)"

h_stdin="$(cat "${FIX}/issues.json" | bash "$GITHUB_SH" issue_body_hash - 7)"
check "issue_body_hash reads stdin" "$h" "$h_stdin"

set +e
miss_err="$(bash "$GITHUB_SH" issue_body_hash "${FIX}/issues.json" 99 2>&1)"
miss_rc=$?
bad_err="$(bash "$GITHUB_SH" issue_body_hash "${FIX}/issues.json" abc 2>&1)"
bad_rc=$?
set -e
if [[ "$miss_rc" -ne 0 && "$miss_err" == *"not found"* ]]; then
  pass "issue_body_hash fails when the issue is absent"
else
  fail "issue_body_hash missing issue (rc=$miss_rc, err=$miss_err)"
fi
if [[ "$bad_rc" -ne 0 && "$bad_err" == *"not a positive integer"* ]]; then
  pass "issue_body_hash rejects a non-integer issue number"
else
  fail "issue_body_hash arity (rc=$bad_rc, err=$bad_err)"
fi

if [[ "$failures" -gt 0 ]]; then
  printf 'issue_review_test FAILED (%d failure(s))\n' "$failures" >&2
  exit 1
fi
printf 'issue_review_test: ALL TESTS PASSED\n'
