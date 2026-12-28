#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
GITHUB_SH="${REPO_ROOT}/skills/forge/github.sh"
STUB_DIR="$(mktemp -d)"
TMP_GIT="$(mktemp -d)"
STATUS_FILE="${STUB_DIR}/status.json"
CHECKS_FILE="${STUB_DIR}/checks.json"
FAIL_COUNT_FILE="${STUB_DIR}/fail_count"
FAIL_MSG_FILE="${STUB_DIR}/fail_msg"
CALLS_FILE="${STUB_DIR}/calls"

cleanup() {
  rm -rf "$STUB_DIR" "$TMP_GIT"
}
trap cleanup EXIT

cat >"${STUB_DIR}/gh" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
echo "$*" >>"${GH_STUB_CALLS:?}"
if [[ -f "${GH_STUB_FAIL_COUNT:?}" ]]; then
  rem="$(cat "$GH_STUB_FAIL_COUNT")"
  if [[ "$rem" -gt 0 ]]; then
    echo $(( rem - 1 )) >"$GH_STUB_FAIL_COUNT"
    cat "${GH_STUB_FAIL_MSG:?}" >&2
    exit 1
  fi
fi
if [[ "$1" == "api" && "$2" == *"/status" ]]; then
  cat "${GH_STUB_STATUS:?}"
  exit 0
fi
if [[ "$1" == "api" ]]; then
  paginate=0
  path=""
  for arg in "$@"; do
    [[ "$arg" == "--paginate" ]] && paginate=1
    if [[ "$arg" == repos/* ]]; then
      path="$arg"
    fi
  done
  if [[ "$path" == *"/check-runs"* ]]; then
    if [[ "$paginate" -eq 1 ]]; then
      jq -c '.check_runs[]' "${GH_STUB_CHECKS:?}"
    else
      jq -c '.check_runs[0:100][]' "${GH_STUB_CHECKS:?}"
    fi
    exit 0
  fi
fi
printf 'stub gh: unexpected invocation: %s\n' "$*" >&2
exit 1
STUB
chmod +x "${STUB_DIR}/gh"

git init -q "$TMP_GIT"
cd "$TMP_GIT"
git remote add origin https://github.com/test-owner/test-repo.git

failures=0
pass() { printf 'PASS: %s\n' "$1"; }
fail() { printf 'FAIL: %s\n' "$1" >&2; failures=$(( failures + 1 )); }

export GH_STUB_STATUS="$STATUS_FILE"
export GH_STUB_CHECKS="$CHECKS_FILE"
export GH_STUB_FAIL_COUNT="$FAIL_COUNT_FILE"
export GH_STUB_FAIL_MSG="$FAIL_MSG_FILE"
export GH_STUB_CALLS="$CALLS_FILE"
export DEVLOOPS_GH_RETRY_DELAYS="0.01 0.01"
export PATH="${STUB_DIR}:${PATH}"

run_case() {
  local name="$1" want="$2" st="$3" ch="$4" got
  printf '%s\n' "$st" >"$STATUS_FILE"
  printf '%s\n' "$ch" >"$CHECKS_FILE"
  echo 0 >"$FAIL_COUNT_FILE"
  : >"$CALLS_FILE"
  got="$(bash "$GITHUB_SH" ci_status abc123)"
  if [[ "$got" == "\"$want\"" ]]; then
    pass "$name"
  else
    fail "$name (got: $got, want: $want)"
  fi
}

# 1. Empty status and checks -> none
run_case "no checks and no statuses -> none" "none" \
  '{"state":"pending","total_count":0}' \
  '{"check_runs":[]}'

# 2. Failed run overridden by newer passed re-run -> pass
run_case "passed re-run overrides earlier failed check -> pass" "pass" \
  '{"state":"pending","total_count":0}' \
  '{"check_runs":[
    {"id":10,"name":"test","status":"completed","conclusion":"failure","started_at":"2026-01-01T00:00:00Z","check_suite":{"id":1}},
    {"id":20,"name":"test","status":"completed","conclusion":"success","started_at":"2026-01-01T00:05:00Z","check_suite":{"id":2}}
  ]}'

# 3. Passed run overridden by newer in-progress re-run -> pending
run_case "newer in-progress re-run overrides earlier pass -> pending" "pending" \
  '{"state":"pending","total_count":0}' \
  '{"check_runs":[
    {"id":10,"name":"test","status":"completed","conclusion":"success","started_at":"2026-01-01T00:00:00Z","check_suite":{"id":1}},
    {"id":20,"name":"test","status":"in_progress","conclusion":null,"started_at":"2026-01-01T00:05:00Z","check_suite":{"id":2}}
  ]}'

# 4. All-skipped suite with no statuses -> none
run_case "all-skipped suite only -> none" "none" \
  '{"state":"pending","total_count":0}' \
  '{"check_runs":[
    {"id":10,"name":"test","status":"completed","conclusion":"skipped","started_at":"2026-01-01T00:00:00Z","check_suite":{"id":1}},
    {"id":11,"name":"lint","status":"completed","conclusion":"skipped","started_at":"2026-01-01T00:00:00Z","check_suite":{"id":1}}
  ]}'

# 5. Newer all-skipped suite does not shadow earlier passing suite -> pass
run_case "newer all-skipped suite does not shadow earlier pass -> pass" "pass" \
  '{"state":"pending","total_count":0}' \
  '{"check_runs":[
    {"id":10,"name":"test","status":"completed","conclusion":"success","started_at":"2026-01-01T00:00:00Z","check_suite":{"id":1}},
    {"id":20,"name":"test","status":"completed","conclusion":"skipped","started_at":"2026-01-01T00:05:00Z","check_suite":{"id":2}}
  ]}'

# 6. Transient HTTP 502 error is retried and succeeds
printf '{"state":"pending","total_count":0}\n' >"$STATUS_FILE"
printf '{"check_runs":[{"id":1,"name":"test","status":"completed","conclusion":"success","started_at":"2026-01-01T00:00:00Z","check_suite":{"id":1}}]}\n' >"$CHECKS_FILE"
echo 1 >"$FAIL_COUNT_FILE"
printf 'gh: Bad Gateway (HTTP 502)\n' >"$FAIL_MSG_FILE"
: >"$CALLS_FILE"
got="$(bash "$GITHUB_SH" ci_status abc123)"
calls="$(wc -l <"$CALLS_FILE" | tr -d ' ')"
if [[ "$got" == '"pass"' && "$calls" -eq 3 ]]; then
  pass "transient HTTP 502 retries and succeeds"
else
  fail "transient HTTP 502 retry (got=$got, calls=$calls)"
fi

# 7. Non-transient HTTP 404 is not retried
echo 2 >"$FAIL_COUNT_FILE"
printf 'gh: Not Found (HTTP 404)\n' >"$FAIL_MSG_FILE"
: >"$CALLS_FILE"
rc=0
bash "$GITHUB_SH" ci_status abc123 >/dev/null 2>&1 || rc=$?
calls="$(wc -l <"$CALLS_FILE" | tr -d ' ')"
if [[ $rc -ne 0 && "$calls" -eq 1 ]]; then
  pass "non-transient HTTP 404 fails immediately without retry"
else
  fail "non-transient HTTP 404 check (rc=$rc, calls=$calls)"
fi

# 8. Failure on page 2 is still detected when check-runs are paginated
printf '{"state":"pending","total_count":0}\n' >"$STATUS_FILE"
jq -n '{
  check_runs: (
    [range(1; 101) | {id: ., name: ("ok-" + tostring), status: "completed", conclusion: "success", started_at: "2026-01-01T00:00:00Z", check_suite: {id: 1}}]
    + [{id: 101, name: "late-fail", status: "completed", conclusion: "failure", started_at: "2026-01-01T00:00:00Z", check_suite: {id: 2}}]
  )
}' >"$CHECKS_FILE"
echo 0 >"$FAIL_COUNT_FILE"
: >"$CALLS_FILE"
got="$(bash "$GITHUB_SH" ci_status abc123)"
if [[ "$got" == '"fail"' ]] && grep -q -- '--paginate' "$CALLS_FILE"; then
  pass "failing check on page 2 is detected as fail"
else
  fail "paginated check-runs failure (got=$got, calls=$(tr '\n' ' ' <"$CALLS_FILE"))"
fi

if [[ $failures -gt 0 ]]; then
  printf '%d test(s) failed\n' "$failures" >&2
  exit 1
fi
printf 'ALL TESTS PASSED\n'
