#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
GITHUB_SH="${REPO_ROOT}/skills/forge/github.sh"
STUB_DIR="$(mktemp -d)"
TMP_GIT="$(mktemp -d)"
GH_LOG="${STUB_DIR}/gh.log"
: >"$GH_LOG"
PRS="${STUB_DIR}/prs.json"

cleanup() {
  rm -rf "$STUB_DIR" "$TMP_GIT"
}
trap cleanup EXIT

cat >"${STUB_DIR}/gh" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
log="${GH_STUB_LOG:?}"
if [[ "$1" == "pr" && "$2" == "list" ]]; then
  shift 2
  printf 'pr-list' >>"$log"
  for arg in "$@"; do
    printf '|%s' "$arg" >>"$log"
  done
  printf '\n' >>"$log"
  # Emulate `gh pr list --base <b>`: the real CLI filters server-side by the exact
  # base branch name. Without --base every PR is returned (prefix-mode input).
  base=""
  args=("$@")
  i=0
  while [[ $i -lt ${#args[@]} ]]; do
    if [[ "${args[$i]}" == "--base" ]]; then
      base="${args[$(( i + 1 ))]}"
    fi
    i=$(( i + 1 ))
  done
  jq -c --arg b "$base" '[.[] | select($b == "" or .baseRefName == $b)]' "${GH_STUB_PRS:?}"
  exit 0
fi
printf 'stub gh: unexpected invocation: %s\n' "$*" >&2
exit 1
STUB
chmod +x "${STUB_DIR}/gh"

cat >"$PRS" <<'JSON'
[
  {"number": 3, "title": "Stacked C", "headRefName": "devloops/issue-2", "headRefOid": "aaa",
   "baseRefName": "devloops/issue-1", "isDraft": false, "labels": [], "state": "OPEN"},
  {"number": 1, "title": "Base A", "headRefName": "devloops/issue-1", "headRefOid": "bbb",
   "baseRefName": "main", "isDraft": false, "labels": [{"name": "approved"}], "state": "OPEN"},
  {"number": 2, "title": "Other B", "headRefName": "fix/x", "headRefOid": "ccc",
   "baseRefName": "docs", "isDraft": true, "labels": [], "state": "OPEN"}
]
JSON

git init -q "$TMP_GIT"
cd "$TMP_GIT"
git remote add origin https://github.com/test-owner/test-repo.git

failures=0

pass() {
  printf 'PASS: %s\n' "$1"
}

fail() {
  printf 'FAIL: %s\n' "$1" >&2
  failures=$(( failures + 1 ))
}

check() {
  # check <name> <jq-filter> <expected-json> <actual-json>
  local name="$1" filter="$2" want="$3" got="$4"
  if [[ "$(jq -cS "$filter" <<<"$got")" == "$(jq -cS . <<<"$want")" ]]; then
    pass "$name"
  else
    fail "$name (got: $(jq -cS "$filter" <<<"$got"), want: $(jq -cS . <<<"$want"))"
  fi
}

export GH_STUB_LOG="$GH_LOG"
export GH_STUB_PRS="$PRS"
export PATH="${STUB_DIR}:${PATH}"

# --- exact base mode: gh filters server-side; output mapping is unchanged ---
: >"$GH_LOG"
out="$(bash "$GITHUB_SH" list_prs main)"
check "exact base lists only PRs of that base with the mapped schema" '.' \
  '[{"number": 1, "title": "Base A", "head": "devloops/issue-1", "head_sha": "bbb",
     "base": "main", "draft": false, "labels": ["approved"], "state": "open"}]' "$out"
line="$(head -1 "$GH_LOG")"
if [[ "$line" == *"pr-list"* && "$line" == *"|--base|main|"* && "$line" == *"|--state|open|"* ]]; then
  pass "exact base passes --base and --state open to gh pr list"
else
  fail "exact base gh call shape (got: $line)"
fi

# --- prefix mode: no --base; client-side filter on the branch-name prefix ---
: >"$GH_LOG"
out="$(bash "$GITHUB_SH" list_prs 'devloops/issue-*' open)"
check "prefix mode keeps only PRs whose base starts with the prefix" '.' \
  '[{"number": 3, "title": "Stacked C", "head": "devloops/issue-2", "head_sha": "aaa",
     "base": "devloops/issue-1", "draft": false, "labels": [], "state": "open"}]' "$out"
line="$(head -1 "$GH_LOG")"
if [[ "$line" == *"pr-list"* && "$line" != *"|--base|"* && "$line" == *"|--limit|300|"* ]]; then
  pass "prefix mode lists all bases (no --base) with a raised limit"
else
  fail "prefix mode gh call shape (got: $line)"
fi

# --- prefix mode with a merged state is passed through ---
: >"$GH_LOG"
out="$(bash "$GITHUB_SH" list_prs 'devloops/issue-*' merged)"
line="$(head -1 "$GH_LOG")"
if [[ "$line" == *"|--state|merged|"* && "$line" != *"|--base|"* ]]; then
  pass "prefix mode passes the state through without --base"
else
  fail "prefix mode state passthrough (got: $line)"
fi

# --- invalid state is rejected before any gh call ---
set +e
err="$(bash "$GITHUB_SH" list_prs main bogus 2>&1)"
rc=$?
set -e
if [[ "$rc" -ne 0 && "$err" == *"invalid state"* ]]; then
  pass "list_prs rejects an invalid state"
else
  fail "list_prs invalid state (rc=$rc, err=$err)"
fi

# --- argument count ---
set +e
err="$(bash "$GITHUB_SH" list_prs 2>&1)"
rc=$?
set -e
if [[ "$rc" -ne 0 && "$err" == *"usage: github.sh list_prs"* ]]; then
  pass "list_prs rejects a missing base argument"
else
  fail "list_prs arity (rc=$rc, err=$err)"
fi

if [[ "$failures" -gt 0 ]]; then
  printf 'list_prs_test FAILED (%d failure(s))\n' "$failures" >&2
  exit 1
fi
printf 'list_prs_test: ALL TESTS PASSED\n'
