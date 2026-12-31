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
if [[ "$1" == "issue" && "$2" == "create" ]]; then
  shift 2
  printf 'issue-create' >>"$log"
  for arg in "$@"; do
    printf '|%s' "$arg" >>"$log"
  done
  printf '\n' >>"$log"
  printf 'https://github.com/test-owner/test-repo/issues/42\n'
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
printf '## Goal\nImplement M1-1\n\nBlocked-by: #10\n' >"$BODY_FILE"

out="$(bash "$GITHUB_SH" create_issue "feat: bootstrap project" "$BODY_FILE")"
if [[ "$(jq -c . <<<"$out")" == "$(jq -c . <<<"{\"number\": 42, \"url\": \"https://github.com/test-owner/test-repo/issues/42\"}")" ]]; then
  pass "create_issue stdout JSON parsed from the gh issue create url"
else
  fail "create_issue stdout (got: $out)"
fi

mapfile -t log_lines <"$GH_LOG"
if [[ "${#log_lines[@]}" -eq 1 && "${log_lines[0]}" == issue-create* ]]; then
  pass "create_issue invokes gh issue create once"
else
  fail "create_issue gh call count (got ${#log_lines[@]}, want 1)"
fi

line="${log_lines[0]:-}"
if [[ "$line" == *"|--repo|test-owner/test-repo|"* && "$line" == *"|--title|feat: bootstrap project|"* ]]; then
  pass "create_issue passes repo and title through"
else
  fail "create_issue repo/title (log: $line)"
fi
if [[ "$line" == *"|--body-file|${BODY_FILE}" ]]; then
  pass "create_issue passes --body-file with the given path"
else
  fail "create_issue missing --body-file <path> (log: $line)"
fi
if [[ "$line" != *"|--body|"* ]]; then
  pass "create_issue does not pass inline --body"
else
  fail "create_issue still passes inline --body (log: $line)"
fi

set +e
err_empty="$(bash "$GITHUB_SH" create_issue "" "$BODY_FILE" 2>&1)"
rc_empty=$?
set -e
if [[ "$rc_empty" -ne 0 && "$err_empty" == *"empty issue title"* ]]; then
  pass "create_issue rejects an empty title"
else
  fail "create_issue empty title (rc=$rc_empty, err=$err_empty)"
fi

set +e
err="$(bash "$GITHUB_SH" create_issue "feat: sample" "${STUB_DIR}/missing-body.md" 2>&1)"
rc=$?
set -e
if [[ "$rc" -ne 0 && "$err" == *"body file not readable"* ]]; then
  pass "create_issue rejects a missing body file"
else
  fail "create_issue missing body file (rc=$rc, err=$err)"
fi

set +e
err_dir="$(bash "$GITHUB_SH" create_issue "feat: sample" "$STUB_DIR" 2>&1)"
rc_dir=$?
set -e
if [[ "$rc_dir" -ne 0 && "$err_dir" == *"body file not readable"* ]]; then
  pass "create_issue rejects a non-file body argument"
else
  fail "create_issue directory body argument (rc=$rc_dir, err=$err_dir)"
fi

mapfile -t log_lines_after <"$GH_LOG"
if [[ "${#log_lines_after[@]}" -eq 1 ]]; then
  pass "create_issue does not call gh issue create when validation fails"
else
  fail "create_issue gh call count after failures (got ${#log_lines_after[@]}, want 1)"
fi

set +e
err_fj="$(bash "$FORGEJO_SH" create_issue "feat: sample" "$BODY_FILE" 2>&1)"
rc_fj=$?
set -e
if [[ "$rc_fj" -ne 0 && "$err_fj" == *"not implemented (phase 1 stub)"* ]]; then
  pass "forgejo.sh recognizes create_issue as a stubbed subcommand"
else
  fail "forgejo.sh create_issue (rc=$rc_fj, err=$err_fj)"
fi

if [[ "$failures" -gt 0 ]]; then
  printf 'create_issue_test FAILED (%d failure(s))\n' "$failures" >&2
  exit 1
fi
printf 'create_issue_test: ALL TESTS PASSED\n'
