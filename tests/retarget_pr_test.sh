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
if [[ "$1" == "pr" && "$2" == "edit" ]]; then
  shift 2
  printf 'pr-edit' >>"$log"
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

# --- retarget_pr changes the base branch and reports it ---
out="$(bash "$GITHUB_SH" retarget_pr 12 main)"
if [[ "$(jq -cS . <<<"$out")" == "$(jq -cS . <<<"{\"ok\": true, \"pr\": 12, \"base\": \"main\"}")" ]]; then
  pass "retarget_pr stdout JSON reports ok, pr and the new base"
else
  fail "retarget_pr stdout (got: $out)"
fi

line="$(head -1 "$GH_LOG")"
want='pr-edit|12|--repo|test-owner/test-repo|--base|main'
if [[ "$line" == "$want" ]]; then
  pass "retarget_pr invokes gh pr edit with --base once"
else
  fail "retarget_pr gh call shape (got: $line, want: $want)"
fi

# --- the new base is passed through unchanged ---
out="$(bash "$GITHUB_SH" retarget_pr 34 dev)"
if [[ "$(jq -r .base <<<"$out")" == "dev" ]]; then
  pass "retarget_pr passes the new base through"
else
  fail "retarget_pr new base (got: $out)"
fi

# --- argument validation: no gh call on usage or validation errors ---
set +e
err="$(bash "$GITHUB_SH" retarget_pr 2>&1)"
rc=$?
set -e
if [[ "$rc" -ne 0 && "$err" == *"usage: github.sh retarget_pr"* ]]; then
  pass "retarget_pr rejects a missing new-base argument"
else
  fail "retarget_pr arity (rc=$rc, err=$err)"
fi

set +e
err="$(bash "$GITHUB_SH" retarget_pr abc main 2>&1)"
rc=$?
set -e
if [[ "$rc" -ne 0 && "$err" == *"not a positive integer"* ]]; then
  pass "retarget_pr rejects a non-integer pr number"
else
  fail "retarget_pr non-integer pr (rc=$rc, err=$err)"
fi

set +e
err="$(bash "$GITHUB_SH" retarget_pr 12 "" 2>&1)"
rc=$?
set -e
if [[ "$rc" -ne 0 && "$err" == *"empty new base"* ]]; then
  pass "retarget_pr rejects an empty new base"
else
  fail "retarget_pr empty base (rc=$rc, err=$err)"
fi

gh_calls="$(wc -l <"$GH_LOG")"
if [[ "$gh_calls" -eq 2 ]]; then
  pass "retarget_pr does not call gh when validation fails"
else
  fail "expected 2 gh calls after the failure cases, got $gh_calls"
fi

if [[ "$failures" -gt 0 ]]; then
  printf 'retarget_pr_test FAILED (%d failure(s))\n' "$failures" >&2
  exit 1
fi
printf 'retarget_pr_test: ALL TESTS PASSED\n'
