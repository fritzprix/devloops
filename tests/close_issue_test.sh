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
if [[ "$1" == "issue" && "$2" == "close" ]]; then
  shift 2
  printf 'issue-close' >>"$log"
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
export DEVLOOPS_GH_RETRY_DELAYS="0"
export PATH="${STUB_DIR}:${PATH}"

# --- close_issue without comment ---
out="$(bash "$GITHUB_SH" close_issue 12)"
if [[ "$(jq -cS . <<<"$out")" == "$(jq -cS . <<<"{\"ok\": true, \"issue\": 12}")" ]]; then
  pass "close_issue stdout JSON reports ok and issue number"
else
  fail "close_issue stdout (got: $out)"
fi

line="$(sed -n 1p "$GH_LOG")"
want='issue-close|12|--repo|test-owner/test-repo|--reason|completed'
if [[ "$line" == "$want" ]]; then
  pass "close_issue without comment invokes gh issue close with --reason completed"
else
  fail "close_issue gh call shape (got: $line, want: $want)"
fi

# --- close_issue with comment ---
out="$(bash "$GITHUB_SH" close_issue 218 "Closed by merged PR #221 into \`dev/0.2.0\`.")"
if [[ "$(jq -cS . <<<"$out")" == "$(jq -cS . <<<"{\"ok\": true, \"issue\": 218}")" ]]; then
  pass "close_issue with comment returns expected JSON"
else
  fail "close_issue with comment stdout (got: $out)"
fi

line="$(sed -n 2p "$GH_LOG")"
want='issue-close|218|--repo|test-owner/test-repo|--reason|completed|--comment|Closed by merged PR #221 into `dev/0.2.0`.'
if [[ "$line" == "$want" ]]; then
  pass "close_issue passes --comment when non-empty"
else
  fail "close_issue comment gh call shape (got: $line, want: $want)"
fi

# --- close_issue with empty comment omits --comment ---
out="$(bash "$GITHUB_SH" close_issue 34 "")"
line="$(sed -n 3p "$GH_LOG")"
want='issue-close|34|--repo|test-owner/test-repo|--reason|completed'
if [[ "$line" == "$want" ]]; then
  pass "close_issue with empty comment omits --comment"
else
  fail "close_issue empty comment gh call shape (got: $line, want: $want)"
fi

# --- argument validation: no gh call on usage or validation errors ---
set +e
err="$(bash "$GITHUB_SH" close_issue 2>&1)"
rc=$?
set -e
if [[ "$rc" -ne 0 && "$err" == *"usage: github.sh close_issue"* ]]; then
  pass "close_issue rejects missing issue argument"
else
  fail "close_issue missing arg (rc=$rc, err=$err)"
fi

set +e
err="$(bash "$GITHUB_SH" close_issue 12 "c1" "extra" 2>&1)"
rc=$?
set -e
if [[ "$rc" -ne 0 && "$err" == *"usage: github.sh close_issue"* ]]; then
  pass "close_issue rejects extra arguments"
else
  fail "close_issue extra args (rc=$rc, err=$err)"
fi

set +e
err="$(bash "$GITHUB_SH" close_issue abc 2>&1)"
rc=$?
set -e
if [[ "$rc" -ne 0 && "$err" == *"not a positive integer"* ]]; then
  pass "close_issue rejects non-integer issue number"
else
  fail "close_issue non-integer (rc=$rc, err=$err)"
fi

gh_calls="$(wc -l <"$GH_LOG")"
if [[ "$gh_calls" -eq 3 ]]; then
  pass "close_issue does not call gh when validation fails"
else
  fail "expected 3 gh calls after validation failures, got $gh_calls"
fi

# --- forgejo.sh stub recognizes close_issue ---
set +e
fj_err="$(bash "$FORGEJO_SH" close_issue 12 2>&1)"
fj_rc=$?
set -e
if [[ "$fj_rc" -ne 0 && "$fj_err" == *"close_issue is not implemented"* ]]; then
  pass "forgejo.sh recognizes close_issue as a stubbed subcommand"
else
  fail "forgejo.sh close_issue stub (rc=$fj_rc, err=$fj_err)"
fi

if [[ "$failures" -gt 0 ]]; then
  printf 'close_issue_test FAILED (%d failure(s))\n' "$failures" >&2
  exit 1
fi
printf 'close_issue_test: ALL TESTS PASSED\n'
