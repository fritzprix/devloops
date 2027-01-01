#!/usr/bin/env bash
# Tests for skills/events/emit_event.sh (event bus emitter: schema, catalog, rotation).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
EMIT="${REPO_ROOT}/skills/events/emit_event.sh"
TMP="$(mktemp -d)"

cleanup() {
  rm -rf "$TMP"
}
trap cleanup EXIT

failures=0

pass() {
  printf 'PASS: %s\n' "$1"
}

fail() {
  printf 'FAIL: %s\n' "$1" >&2
  failures=$((failures + 1))
}

RC=0
OUT=""
ERR=""

run_emit() { # run_emit [args...] inside the fixture repo
  set +e
  OUT="$( (cd "$REPO" && bash "$EMIT" "$@") 2>"${TMP}/err.txt")"
  RC=$?
  ERR="$(cat "${TMP}/err.txt")"
  set -e
}

# Fixture git repo (event bus lives at <git-common-dir>/devloops/events.jsonl).
REPO="${TMP}/repo"
mkdir -p "$REPO"
git -C "$REPO" init -q
git -C "$REPO" config user.email test@test
git -C "$REPO" config user.name test
EVENTS="${REPO}/.git/devloops/events.jsonl"

# 1. emit writes a valid schema-conformant JSON line to the bus file
run_emit pr_created --actor worker --target-kind pr --target-num 42 --head-sha abc1234 --meta '{"reason":"unit-test"}'
if [[ "$RC" -eq 0 && -f "$EVENTS" ]] && jq -e '
  (.id | test("^evt_[0-9]{8}T[0-9]{6}Z_[0-9a-f]{6}$"))
  and (.ts | test("^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$"))
  and (.project == "repo")
  and (.repo == "")
  and (.type == "pr_created")
  and (.actor == "worker")
  and (.target.kind == "pr" and .target.number == 42 and .target.head_sha == "abc1234")
  and (.meta.reason == "unit-test")
' "$EVENTS" >/dev/null && [[ "$OUT" == "$(cat "$EVENTS")" ]]; then
  pass "emit writes schema-conformant JSONL event and echoes it"
else
  fail "emit writes schema-conformant JSONL event (rc=$RC err=$ERR out=$OUT)"
fi

# 2. explicit --project/--repo/--actor overrides
run_emit issue_drafted --project my-proj --repo owner/name --actor pm --target-kind issue --target-num 7
if [[ "$RC" -eq 0 ]] && jq -e '.project == "my-proj" and .repo == "owner/name" and .actor == "pm" and .target.number == 7' <(tail -1 "$EVENTS") >/dev/null; then
  pass "explicit --project/--repo/--actor overrides honored"
else
  fail "explicit overrides honored (rc=$RC err=$ERR line=$(tail -1 "$EVENTS"))"
fi

# 3. unknown event type rejected, nothing appended
before="$(wc -l <"$EVENTS")"
run_emit bogus_type
if [[ "$RC" -ne 0 ]] && [[ "$(wc -l <"$EVENTS")" == "$before" ]]; then
  pass "unknown event type rejected without appending"
else
  fail "unknown event type rejected (rc=$RC err=$ERR)"
fi

# 4. malformed field values rejected
run_emit pr_updated --meta 'not-json'
rc_meta=$RC
run_emit pr_updated --target-num '42; rm -rf /'
rc_num=$RC
run_emit pr_updated --head-sha 'zzz'
rc_sha=$RC
run_emit pr_updated --actor 'Bad Actor'
rc_actor=$RC
if [[ "$rc_meta" -ne 0 && "$rc_num" -ne 0 && "$rc_sha" -ne 0 && "$rc_actor" -ne 0 ]]; then
  pass "malformed meta/target-num/head-sha/actor rejected"
else
  fail "malformed values rejected (meta=$rc_meta num=$rc_num sha=$rc_sha actor=$rc_actor)"
fi

# 5. rotation: past 1000 lines keep the most recent 200
awk 'BEGIN{for(i=0;i<1000;i++) print "{\"seed\":true}"}' >"$EVENTS"
run_emit backlog_empty --actor worker
lines="$(wc -l <"$EVENTS")"
if [[ "$lines" == "200" ]] && jq -e '.type == "backlog_empty"' <(tail -1 "$EVENTS") >/dev/null; then
  pass "rotation keeps the most recent 200 lines past 1000"
else
  fail "rotation keeps 200 lines (lines=$lines)"
fi

# 6. concurrent appends stay line-atomic and valid
: >"$EVENTS"
i=0
while (( i < 20 )); do
  (cd "$REPO" && bash "$EMIT" pr_updated --actor worker --target-kind pr --target-num "$i" >/dev/null) &
  i=$((i + 1))
done
wait
if [[ "$(wc -l <"$EVENTS")" == "20" ]] && jq -s 'length == 20 and all(.[]; .type == "pr_updated")' "$EVENTS" >/dev/null; then
  pass "20 concurrent emits append 20 valid lines"
else
  fail "concurrent appends (lines=$(wc -l <"$EVENTS"))"
fi

# 7. outside a git repo: fails without --events-file, works with it
NOT_GIT="${TMP}/not-git"
mkdir -p "$NOT_GIT"
set +e
OUT="$( (cd "$NOT_GIT" && bash "$EMIT" pr_updated) 2>&1 )"
RC=$?
set -e
if [[ "$RC" -ne 0 ]]; then
  pass "emit outside a git repo fails without --events-file"
else
  fail "emit outside a git repo fails without --events-file (rc=0)"
fi
set +e
OUT="$( (cd "$NOT_GIT" && bash "$EMIT" pr_updated --events-file "${TMP}/explicit.jsonl") 2>&1 )"
RC=$?
set -e
if [[ "$RC" -eq 0 && -f "${TMP}/explicit.jsonl" ]] && jq -e '.type == "pr_updated"' "${TMP}/explicit.jsonl" >/dev/null; then
  pass "emit with explicit --events-file works outside a git repo"
else
  fail "emit with explicit --events-file (rc=$RC out=$OUT)"
fi

# 8. DEVLOOPS_EVENTS_FILE env override
set +e
OUT="$( (cd "$NOT_GIT" && DEVLOOPS_EVENTS_FILE="${TMP}/env.jsonl" bash "$EMIT" audit_alert --actor orchestrator) 2>&1 )"
RC=$?
set -e
if [[ "$RC" -eq 0 ]] && jq -e '.type == "audit_alert"' "${TMP}/env.jsonl" >/dev/null; then
  pass "DEVLOOPS_EVENTS_FILE env override honored"
else
  fail "DEVLOOPS_EVENTS_FILE env override (rc=$RC out=$OUT)"
fi

# 9. every catalog type is accepted
cat >"${TMP}/catalog.txt" <<'EOF'
issue_drafted
issue_validated
issue_accepted
issue_followup
issue_pm_done
issue_approved
pr_created
pr_updated
verdict_changes
verdict_approved
pr_merged
backlog_empty
audit_alert
human_unblocked
EOF
: >"${TMP}/catalog.jsonl"
catalog_ok=1
while read -r t; do
  [[ -n "$t" ]] || continue
  set +e
  (cd "$NOT_GIT" && DEVLOOPS_EVENTS_FILE="${TMP}/catalog.jsonl" bash "$EMIT" "$t" --actor fallback) >/dev/null 2>&1
  rc_type=$?
  set -e
  if [[ "$rc_type" -ne 0 ]]; then
    catalog_ok=0
    fail "catalog type accepted: $t (rc=$rc_type)"
  fi
done <"${TMP}/catalog.txt"
if [[ "$catalog_ok" == "1" ]] && [[ "$(wc -l <"${TMP}/catalog.jsonl")" == "14" ]]; then
  pass "all 14 catalog event types accepted"
fi

if [[ "$failures" -gt 0 ]]; then
  printf '%d test(s) failed\n' "$failures" >&2
  exit 1
fi
printf 'All emit_event tests passed.\n'