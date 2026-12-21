#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
GITHUB_SH="${REPO_ROOT}/skills/forge/github.sh"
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
if [[ "$1" == "pr" && "$2" == "create" ]]; then
  shift 2
  printf 'pr-create' >>"$log"
  for arg in "$@"; do
    printf '|%s' "$arg" >>"$log"
  done
  printf '\n' >>"$log"
  printf 'https://github.com/test-owner/test-repo/pull/12\n'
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

BODY_FILE="${STUB_DIR}/pr-body.md"
printf 'Closes #1\n\n## Evidence\n- skills/forge/github.sh:1\n\n## Tests\n- true\n' >"$BODY_FILE"

out="$(bash "$GITHUB_SH" create_pr main devloops/issue-1 "feat: sample" "$BODY_FILE")"
if [[ "$(jq -c . <<<"$out")" == "$(jq -c . <<<"{\"number\": 12, \"url\": \"https://github.com/test-owner/test-repo/pull/12\"}")" ]]; then
  pass "create_pr stdout JSON parsed from the gh pr create url"
else
  fail "create_pr stdout (got: $out)"
fi

mapfile -t log_lines <"$GH_LOG"
if [[ "${#log_lines[@]}" -eq 1 && "${log_lines[0]}" == pr-create* ]]; then
  pass "create_pr invokes gh pr create once"
else
  fail "create_pr gh call count (got ${#log_lines[@]}, want 1)"
fi

line="${log_lines[0]:-}"
if [[ "$line" == *"|--base|main|"* && "$line" == *"|--head|devloops/issue-1|"* ]]; then
  pass "create_pr passes base and head through"
else
  fail "create_pr base/head (log: $line)"
fi
if [[ "$line" == *"|--body-file|${BODY_FILE}" ]]; then
  pass "create_pr passes --body-file with the given path"
else
  fail "create_pr missing --body-file <path> (log: $line)"
fi
if [[ "$line" != *"|--body|"* ]]; then
  pass "create_pr does not pass inline --body"
else
  fail "create_pr still passes inline --body (log: $line)"
fi

set +e
err="$(bash "$GITHUB_SH" create_pr main devloops/issue-1 "feat: sample" "${STUB_DIR}/missing-body.md" 2>&1)"
rc=$?
set -e
if [[ "$rc" -ne 0 && "$err" == *"body file not readable"* ]]; then
  pass "create_pr rejects a missing body file"
else
  fail "create_pr missing body file (rc=$rc, err=$err)"
fi

set +e
err_dir="$(bash "$GITHUB_SH" create_pr main devloops/issue-1 "feat: sample" "$STUB_DIR" 2>&1)"
rc_dir=$?
set -e
if [[ "$rc_dir" -ne 0 && "$err_dir" == *"body file not readable"* ]]; then
  pass "create_pr rejects a non-file body argument"
else
  fail "create_pr directory body argument (rc=$rc_dir, err=$err_dir)"
fi

mapfile -t log_lines_after <"$GH_LOG"
if [[ "${#log_lines_after[@]}" -eq 1 ]]; then
  pass "create_pr does not call gh pr create when the body file is not readable"
else
  fail "create_pr gh call count after failures (got ${#log_lines_after[@]}, want 1)"
fi

if [[ "$failures" -gt 0 ]]; then
  printf 'create_pr_test FAILED (%d failure(s))\n' "$failures" >&2
  exit 1
fi
printf 'create_pr_test: ALL TESTS PASSED\n'
