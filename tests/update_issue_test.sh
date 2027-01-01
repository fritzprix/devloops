#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
GITHUB_SH="${REPO_ROOT}/skills/forge/github.sh"
FORGEJO_SH="${REPO_ROOT}/skills/forge/forgejo.sh"
STUB_DIR="$(mktemp -d)"
TMP_GIT="$(mktemp -d)"
GH_LOG="${STUB_DIR}/gh.log"
: >"$GH_LOG"

cleanup() {
  rm -rf "$STUB_DIR" "$TMP_GIT"
}
trap cleanup EXIT

cat >"${STUB_DIR}/gh" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
log="${GH_STUB_LOG:?}"
if [[ "$1" == "issue" && "$2" == "edit" ]]; then
  shift 2
  printf 'issue-edit' >>"$log"
  for arg in "$@"; do
    printf '|%s' "$arg" >>"$log"
  done
  printf '\n' >>"$log"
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

export GH_STUB_LOG="$GH_LOG"
export PATH="${STUB_DIR}:${PATH}"

BODY_FILE="${STUB_DIR}/issue-body.md"
printf '## Goal\nClarified scope for M1-1\n' >"$BODY_FILE"

out="$(bash "$GITHUB_SH" update_issue 42 "$BODY_FILE")"
if [[ "$(jq -c . <<<"$out")" == "$(jq -c . <<<"{\"ok\": true, \"issue\": 42}")" ]]; then
  pass "update_issue stdout JSON reports ok and the issue number"
else
  fail "update_issue stdout (got: $out)"
fi

mapfile -t log_lines <"$GH_LOG"
if [[ "${#log_lines[@]}" -eq 1 && "${log_lines[0]}" == issue-edit* ]]; then
  pass "update_issue invokes gh issue edit once"
else
  fail "update_issue gh call count (got ${#log_lines[@]}, want 1)"
fi

line="${log_lines[0]:-}"
if [[ "$line" == "issue-edit|42|--repo|test-owner/test-repo|"* ]]; then
  pass "update_issue passes the issue number and repo through"
else
  fail "update_issue number/repo (log: $line)"
fi
if [[ "$line" == *"|--body-file|${BODY_FILE}" ]]; then
  pass "update_issue passes --body-file with the given path"
else
  fail "update_issue missing --body-file <path> (log: $line)"
fi
if [[ "$line" != *"|--body|"* ]]; then
  pass "update_issue does not pass inline --body"
else
  fail "update_issue still passes inline --body (log: $line)"
fi

set +e
err_int="$(bash "$GITHUB_SH" update_issue abc "$BODY_FILE" 2>&1)"
rc_int=$?
set -e
if [[ "$rc_int" -ne 0 && "$err_int" == *"not a positive integer"* ]]; then
  pass "update_issue rejects a non-integer issue number"
else
  fail "update_issue non-integer (rc=$rc_int, err=$err_int)"
fi

set +e
err="$(bash "$GITHUB_SH" update_issue 42 "${STUB_DIR}/missing-body.md" 2>&1)"
rc=$?
set -e
if [[ "$rc" -ne 0 && "$err" == *"body file not readable"* ]]; then
  pass "update_issue rejects a missing body file"
else
  fail "update_issue missing body file (rc=$rc, err=$err)"
fi

set +e
err_dir="$(bash "$GITHUB_SH" update_issue 42 "$STUB_DIR" 2>&1)"
rc_dir=$?
set -e
if [[ "$rc_dir" -ne 0 && "$err_dir" == *"body file not readable"* ]]; then
  pass "update_issue rejects a non-file body argument"
else
  fail "update_issue directory body argument (rc=$rc_dir, err=$err_dir)"
fi

mapfile -t log_lines_after <"$GH_LOG"
if [[ "${#log_lines_after[@]}" -eq 1 ]]; then
  pass "update_issue does not call gh issue edit when validation fails"
else
  fail "update_issue gh call count after failures (got ${#log_lines_after[@]}, want 1)"
fi

set +e
err_fj="$(bash "$FORGEJO_SH" update_issue 42 "$BODY_FILE" 2>&1)"
rc_fj=$?
set -e
if [[ "$rc_fj" -ne 0 && "$err_fj" == *"not implemented (phase 1 stub)"* ]]; then
  pass "forgejo.sh recognizes update_issue as a stubbed subcommand"
else
  fail "forgejo.sh update_issue (rc=$rc_fj, err=$err_fj)"
fi

if [[ "$failures" -gt 0 ]]; then
  printf 'update_issue_test FAILED (%d failure(s))\n' "$failures" >&2
  exit 1
fi
printf 'update_issue_test: ALL TESTS PASSED\n'
