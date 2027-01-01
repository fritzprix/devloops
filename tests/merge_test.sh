#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
GITHUB_SH="${REPO_ROOT}/skills/forge/github.sh"
STUB_DIR="$(mktemp -d)"
TMP_GIT="$(mktemp -d)"
GH_LOG="${STUB_DIR}/gh.log"
: >"$GH_LOG"
PR_META="${STUB_DIR}/pr_meta.json"

cleanup() {
  rm -rf "$STUB_DIR" "$TMP_GIT"
}
trap cleanup EXIT

cat >"${STUB_DIR}/gh" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
log="${GH_STUB_LOG:?}"
printf '%s\n' "$*" >>"$log"

if [[ "$1" == "pr" && "$2" == "view" ]]; then
  if [[ "$*" == *"--jq .headRefOid"* ]]; then
    jq -r '.headRefOid' "${GH_STUB_PR_META:?}"
  else
    cat "${GH_STUB_PR_META:?}"
  fi
  exit 0
fi

if [[ "$1" == "pr" && "$2" == "merge" ]]; then
  if [[ "${GH_STUB_MERGE_FAIL:-0}" == "1" ]]; then
    printf 'GraphQL: Pull Request is not mergeable\n' >&2
    exit 1
  fi
  exit 0
fi

if [[ "$1" == "api" && "$2" == "repos/test-owner/test-repo" ]]; then
  printf '%s\n' "${GH_STUB_DEFAULT_BRANCH:-main}"
  exit 0
fi

if [[ "$1" == "issue" && "$2" == "close" ]]; then
  issue_num="$3"
  if [[ ",${GH_STUB_CLOSE_FAIL_ISSUES:-}," == *",${issue_num},"* ]]; then
    printf 'HTTP 404: Not Found (issue #%s)\n' "$issue_num" >&2
    exit 1
  fi
  exit 0
fi

printf 'stub gh: unexpected invocation: %s\n' "$*" >&2
exit 1
STUB
chmod +x "${STUB_DIR}/gh"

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
  local name="$1" filter="$2" want="$3" got="$4"
  if [[ "$(jq -cS "$filter" <<<"$got")" == "$(jq -cS . <<<"$want")" ]]; then
    pass "$name"
  else
    fail "$name (got: $(jq -cS "$filter" <<<"$got"), want: $(jq -cS . <<<"$want"))"
  fi
}

export GH_STUB_LOG="$GH_LOG"
export GH_STUB_PR_META="$PR_META"
export GH_STUB_DEFAULT_BRANCH="main"
export DEVLOOPS_GH_RETRY_DELAYS="0"
export PATH="${STUB_DIR}:${PATH}"

# --- Case 1: merge into default branch does not call gh issue close ---
cat >"$PR_META" <<'JSON'
{"headRefOid": "sha111", "baseRefName": "main", "body": "Closes #218\n\n## Evidence\n- a:1"}
JSON
: >"$GH_LOG"
out="$(bash "$GITHUB_SH" merge 221 sha111)"
check "default-branch merge reports closed_issues []" '.' \
  '{"ok": true, "pr": 221, "head_sha": "sha111", "method": "merge", "closed_issues": []}' "$out"
if ! grep -q '^issue close ' "$GH_LOG"; then
  pass "default-branch merge does not invoke gh issue close"
else
  fail "default-branch merge should not close issues (log: $(tr '\n' ';' <"$GH_LOG"))"
fi

# --- Case 2: merge into non-default branch (dev/0.2.0) closes referenced issues ---
cat >"$PR_META" <<'JSON'
{"headRefOid": "sha222", "baseRefName": "dev/0.2.0", "body": "Closes #218\nFixes: #219\nResolves #218\nnot prefixes #999\nCloses #221"}
JSON
: >"$GH_LOG"
out="$(bash "$GITHUB_SH" merge 221 sha222)"
check "non-default-branch merge closes unique closing-keyword issues (excluding self and non-keywords)" '.' \
  '{"ok": true, "pr": 221, "head_sha": "sha222", "method": "merge", "closed_issues": [218, 219]}' "$out"
close_lines="$(grep -c '^issue close ' "$GH_LOG" || true)"
if [[ "$close_lines" -eq 2 ]] \
  && grep -q 'issue close 218 --repo test-owner/test-repo --reason completed --comment Closed by merged PR #221 into `dev/0.2.0`\.' "$GH_LOG" \
  && grep -q 'issue close 219 --repo test-owner/test-repo --reason completed --comment Closed by merged PR #221 into `dev/0.2.0`\.' "$GH_LOG"; then
  pass "non-default-branch merge invokes gh issue close with --reason completed and comment for #218 and #219"
else
  fail "unexpected gh issue close calls (log: $(tr '\n' ';' <"$GH_LOG"))"
fi

# --- Case 3: non-default-branch merge with no closing keywords skips default_branch lookup ---
cat >"$PR_META" <<'JSON'
{"headRefOid": "sha333", "baseRefName": "dev/0.2.0", "body": "Maintenance PR without closing keywords"}
JSON
: >"$GH_LOG"
out="$(bash "$GITHUB_SH" merge 222 sha333)"
check "PR without closing keywords reports closed_issues []" '.closed_issues' '[]' "$out"
if ! grep -q '^api repos/' "$GH_LOG" && ! grep -q '^issue close ' "$GH_LOG"; then
  pass "PR without closing keywords skips repo default_branch lookup and issue close"
else
  fail "unexpected extra calls when no closing keywords exist (log: $(tr '\n' ';' <"$GH_LOG"))"
fi

# --- Case 4: best-effort close failure warns on stderr but still exits 0 ---
cat >"$PR_META" <<'JSON'
{"headRefOid": "sha444", "baseRefName": "dev/0.2.0", "body": "Closes #218\nCloses #219"}
JSON
: >"$GH_LOG"
err_file="${STUB_DIR}/stderr.txt"
out="$(GH_STUB_CLOSE_FAIL_ISSUES="218" bash "$GITHUB_SH" merge 223 sha444 2>"$err_file")"
check "partial close failure still returns ok and lists succeeded issue" '.' \
  '{"ok": true, "pr": 223, "head_sha": "sha444", "method": "merge", "closed_issues": [219]}' "$out"
if grep -q 'warning: merged PR #223 into dev/0.2.0, but failed to close issue #218' "$err_file"; then
  pass "close failure emits warning on stderr without failing merge"
else
  fail "expected warning on stderr (got: $(cat "$err_file"))"
fi

# --- Case 5: head moved exits 3 without merging or closing ---
cat >"$PR_META" <<'JSON'
{"headRefOid": "sha_new", "baseRefName": "dev/0.2.0", "body": "Closes #218"}
JSON
: >"$GH_LOG"
set +e
bash "$GITHUB_SH" merge 224 sha_old >/dev/null 2>&1
rc=$?
set -e
if [[ "$rc" -eq 3 ]] && ! grep -q '^pr merge ' "$GH_LOG" && ! grep -q '^issue close ' "$GH_LOG"; then
  pass "stale expect_head exits 3 without calling merge or issue close"
else
  fail "head moved handling (rc=$rc, log: $(tr '\n' ';' <"$GH_LOG"))"
fi

# --- Case 6: merge failure exits 1 without closing issues ---
cat >"$PR_META" <<'JSON'
{"headRefOid": "sha555", "baseRefName": "dev/0.2.0", "body": "Closes #218"}
JSON
: >"$GH_LOG"
set +e
GH_STUB_MERGE_FAIL=1 bash "$GITHUB_SH" merge 225 sha555 >/dev/null 2>&1
rc=$?
set -e
if [[ "$rc" -eq 1 ]] && ! grep -q '^issue close ' "$GH_LOG"; then
  pass "merge failure exits 1 without closing linked issues"
else
  fail "merge failure handling (rc=$rc, log: $(tr '\n' ';' <"$GH_LOG"))"
fi

if [[ "$failures" -gt 0 ]]; then
  printf 'merge_test FAILED (%d failure(s))\n' "$failures" >&2
  exit 1
fi
printf 'merge_test: ALL TESTS PASSED\n'
