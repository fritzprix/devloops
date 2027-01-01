#!/usr/bin/env bash
# Tests for skills/events/devloops-watch.sh (standalone + orchestrator modes,
# routing, subscriptions, debounce/coalescing, pause gating, callback safety,
# dotted-project-name pending-queue regression).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
WATCH="${REPO_ROOT}/skills/events/devloops-watch.sh"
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

check_lines() { # check_lines <desc> <expected-sorted-lines-file> <actual-file>
  local desc="$1" exp="$2" act="$3"
  if [[ -f "$act" ]] && diff -q <(sort "$exp") <(sort "$act") >/dev/null 2>&1; then
    pass "$desc"
  else
    fail "$desc (expected: $(tr '\n' ' ' <"$exp") | actual: $(tr '\n' ' ' <"$act" 2>/dev/null || echo '<missing>'))"
  fi
}

# mk_project <name>: creates a git repo project with event routing enabled and
# callbacks that log "<event_type>:<role>" lines to <name>-out.txt.
mk_project() {
  local name="$1"
  local dir="${TMP}/${name}"
  mkdir -p "$dir"
  git -C "$dir" init -q
  git -C "$dir" config user.email test@test
  git -C "$dir" config user.name test
  cat >"${dir}/.devloops.yml" <<EOF
events_enabled: true
watcher_debounce_ms: 100
watch_subscriptions: ""
wake_callback_worker: "echo \$DEVLOOPS_EVENT_TYPE:worker >> ${TMP}/${name}-out.txt"
wake_callback_gatekeeper: "echo \$DEVLOOPS_EVENT_TYPE:gatekeeper >> ${TMP}/${name}-out.txt"
wake_callback_pm: "echo \$DEVLOOPS_EVENT_TYPE:pm >> ${TMP}/${name}-out.txt"
EOF
  printf '%s\n' "$dir"
}

emit_in() { # emit_in <project-dir> <type> [extra emit args...]
  local dir="$1" type="$2"
  shift 2
  (cd "$dir" && bash "$EMIT" "$type" "$@" >/dev/null)
}

# ---------------------------------------------------------------- standalone

P1="$(mk_project proj1)"

# 1. default routing table: pr_created->gatekeeper, issue_drafted->gatekeeper+worker,
#    verdict_changes->worker. In one --once batch each role wakes exactly once with
#    the LATEST event of the batch (coalescing): gatekeeper keeps issue_drafted
#    (overwrites pr_created), worker keeps verdict_changes (overwrites issue_drafted).
emit_in "$P1" pr_created --actor worker --target-kind pr --target-num 1
emit_in "$P1" issue_drafted --actor pm --target-kind issue --target-num 2
emit_in "$P1" verdict_changes --actor gatekeeper --target-kind pr --target-num 1
bash "$WATCH" --project "$P1" --once
cat >"${TMP}/exp1.txt" <<'EOF'
issue_drafted:gatekeeper
verdict_changes:worker
EOF
check_lines "standalone: default routing table + latest-event coalescing per role" "${TMP}/exp1.txt" "${TMP}/proj1-out.txt"

# 2. second --once run does not re-dispatch (offset persisted)
: >"${TMP}/proj1-out.txt"
bash "$WATCH" --project "$P1" --once
if [[ ! -s "${TMP}/proj1-out.txt" ]]; then
  pass "standalone: saved offset prevents re-dispatch on the next --once"
else
  fail "standalone: offset prevents re-dispatch (unexpected: $(cat "${TMP}/proj1-out.txt"))"
fi

# 3. debounce/coalescing in --once: 3 issue_drafted events -> one wake per role
P2="$(mk_project proj2)"
emit_in "$P2" issue_drafted --actor pm --target-kind issue --target-num 1
emit_in "$P2" issue_drafted --actor pm --target-kind issue --target-num 2
emit_in "$P2" issue_drafted --actor pm --target-kind issue --target-num 3
bash "$WATCH" --project "$P2" --once
cat >"${TMP}/exp3.txt" <<'EOF'
issue_drafted:gatekeeper
issue_drafted:worker
EOF
check_lines "standalone: --once coalesces repeated events to one wake per role" "${TMP}/exp3.txt" "${TMP}/proj2-out.txt"

# 4. subscription filtering
P3="$(mk_project proj3)"
sed -i 's/^watch_subscriptions: ""/watch_subscriptions: pr_merged/' "${P3}/.devloops.yml"
emit_in "$P3" issue_drafted --actor pm
emit_in "$P3" pr_merged --actor gatekeeper --target-kind pr --target-num 9
bash "$WATCH" --project "$P3" --once
cat >"${TMP}/exp4.txt" <<'EOF'
pr_merged:pm
pr_merged:worker
EOF
check_lines "standalone: watch_subscriptions filters event types" "${TMP}/exp4.txt" "${TMP}/proj3-out.txt"

# 5. callback safety: malformed lines ignored, no shell injection, env-var contract
P4="$(mk_project proj4)"
emit_in "$P4" pr_updated --actor worker --target-kind pr --target-num 5 --meta '{"evil":"; touch pwned_marker"}'
EVENTS4="$(git -C "$P4" rev-parse --git-common-dir)"
EVENTS4="$(cd "$P4" && cd "$EVENTS4" && pwd)/devloops/events.jsonl"
printf 'not json at all\n' >>"$EVENTS4"
printf '{"type":"pr_updated; touch pwned_marker","target":{"number":1}}\n' >>"$EVENTS4"
printf '{"type":"pr_updated","target":{"number":"42; rm -rf /"}}\n' >>"$EVENTS4"
bash "$WATCH" --project "$P4" --once
cat >"${TMP}/exp5.txt" <<'EOF'
pr_updated:gatekeeper
EOF
check_lines "standalone: malformed lines ignored, only the valid event routes" "${TMP}/exp5.txt" "${TMP}/proj4-out.txt"
if [[ ! -e "${TMP}/pwned_marker" && ! -e "$REPO_ROOT/pwned_marker" && ! -e "/tmp/pwned_marker" ]]; then
  pass "standalone: no shell injection from event fields"
else
  fail "standalone: injection marker file exists"
fi

# 6. opt-in gate: events_enabled false -> watcher refuses
P5="$(mk_project proj5)"
sed -i 's/^events_enabled: true/events_enabled: false/' "${P5}/.devloops.yml"
set +e
bash "$WATCH" --project "$P5" --once >/dev/null 2>&1
RC=$?
set -e
if [[ "$RC" -ne 0 ]]; then
  pass "standalone: events_enabled false refuses to route (opt-in)"
else
  fail "standalone: events_enabled false refuses to route (rc=0)"
fi

# 7. advisory mode: no callback configured -> logged, nothing executed
P6="$(mk_project proj6)"
sed -i '/wake_callback_worker/d' "${P6}/.devloops.yml"
emit_in "$P6" issue_approved --actor pm --target-kind issue --target-num 3
bash "$WATCH" --project "$P6" --once
COMMON6="$(cd "$P6" && cd "$(git rev-parse --git-common-dir)" && pwd)"
if [[ ! -e "${TMP}/proj6-out.txt" ]] && grep -q "ADVISORY role=worker" "${COMMON6}/devloops/watch.state/watch.log" 2>/dev/null; then
  pass "standalone: missing callback falls back to advisory log"
else
  fail "standalone: advisory fallback (out exists: $(ls "${TMP}/proj6-out.txt" 2>/dev/null), log: $(cat "${COMMON6}/devloops/watch.state/watch.log" 2>/dev/null))"
fi

# ---------------------------------------------------------------- orchestrator

ORCH_DIR="${TMP}/orch"
PA="$(mk_project pa)"
PB="$(mk_project pb)"
mkdir -p "$ORCH_DIR"
cat >"${ORCH_DIR}/orchestrator.json" <<EOF
{
  "version": 2,
  "interval": "30m",
  "forge": "github",
  "devloops_repo": "owner/orch",
  "delegation": { "backend": "auto", "cli_cmd": "" },
  "models": { "orchestrator": "high", "pm": "high", "gatekeeper": "high", "worker": "standard" },
  "resources": { "max_total_threads": 6, "max_total_workers": 4, "max_total_gatekeepers": 1, "max_total_pms": 1 },
  "scoring": { "priority_weights": { "p0": 10, "p1": 5, "p2": 2, "default": 1 }, "urgent_bonus": 8, "aging_per_day": 0.5 },
  "auditor": { "enabled": true, "heuristic_every_tick": true, "idle_deep_audit": true, "idle_sample_prs": 5, "auto_pause_on_violation": true },
  "postmortem": { "enabled": true, "stuck_changes_threshold": 3, "auto_create_project_issues": true, "auto_create_devloops_issues": false },
  "events": {
    "enabled": true,
    "watcher_debounce_ms": 100,
    "wake_callbacks": {
      "worker": "echo \$DEVLOOPS_EVENT_TYPE:worker:\$DEVLOOPS_PROJECT_PATH >> ${TMP}/orch-out.txt",
      "gatekeeper": "echo \$DEVLOOPS_EVENT_TYPE:gatekeeper:{model} >> ${TMP}/orch-out.txt",
      "pm": "echo \$DEVLOOPS_EVENT_TYPE:pm >> ${TMP}/orch-out.txt",
      "orchestrator": "echo \$DEVLOOPS_EVENT_TYPE:orchestrator >> ${TMP}/orch-out.txt"
    },
    "orchestrator_subscriptions": ["backlog_empty", "audit_alert", "pr_updated", "human_unblocked"]
  },
  "projects": [
    {
      "name": "pa", "path": "${PA}", "repo": "owner/pa",
      "min_workers": 0, "max_workers": 1, "gatekeeper": true, "pm": false, "enabled": true,
      "subscriptions": { "orchestrator": ["pr_updated", "human_unblocked", "audit_alert"] }
    },
    {
      "name": "pb", "path": "${PB}", "repo": "owner/pb",
      "min_workers": 0, "max_workers": 1, "gatekeeper": true, "pm": false, "enabled": true,
      "subscriptions": { "orchestrator": ["issue_drafted", "pr_merged"] }
    }
  ]
}
EOF

# 8. per-project subscriptions + role routing + {model} placeholder
emit_in "$PA" pr_updated --actor worker --target-kind pr --target-num 11
emit_in "$PA" pr_created --actor worker --target-kind pr --target-num 11   # not subscribed for pa
emit_in "$PB" issue_drafted --actor pm --target-kind issue --target-num 12
emit_in "$PB" verdict_changes --actor gatekeeper --target-kind pr --target-num 11  # not subscribed for pb
bash "$WATCH" --config "${ORCH_DIR}/orchestrator.json" --once
cat >"${TMP}/exp8.txt" <<EOF
pr_updated:gatekeeper:high
issue_drafted:gatekeeper:high
issue_drafted:worker:${PB}
EOF
check_lines "orchestrator: per-project subscriptions + {model} substitution" "${TMP}/exp8.txt" "${TMP}/orch-out.txt"

# 9. audit_alert routes to the orchestrator role only; human_unblocked wakes roles + orchestrator
#    (separate runs: both events would coalesce onto the same pa__orchestrator pending key)
: >"${TMP}/orch-out.txt"
emit_in "$PA" audit_alert --actor orchestrator
bash "$WATCH" --config "${ORCH_DIR}/orchestrator.json" --once
cat >"${TMP}/exp9.txt" <<EOF
audit_alert:orchestrator
EOF
check_lines "orchestrator: audit_alert routes to the orchestrator role only" "${TMP}/exp9.txt" "${TMP}/orch-out.txt"

: >"${TMP}/orch-out.txt"
emit_in "$PA" human_unblocked --actor fallback --target-kind issue --target-num 4
bash "$WATCH" --config "${ORCH_DIR}/orchestrator.json" --once
cat >"${TMP}/exp9.txt" <<EOF
human_unblocked:worker:${PA}
human_unblocked:gatekeeper:high
human_unblocked:pm
human_unblocked:orchestrator
EOF
check_lines "orchestrator: human_unblocked wakes routed roles + orchestrator" "${TMP}/exp9.txt" "${TMP}/orch-out.txt"

# 10. paused_by_audit gate: paused project drops events except human_unblocked/audit_alert
mkdir -p "${ORCH_DIR}/.devloops-orchestrator"
jq -n '{paused_by_audit: {pa: {issue: 99, detected_at: "2027-01-01T00:00:00Z"}}}' >"${ORCH_DIR}/.devloops-orchestrator/state.json"
: >"${TMP}/orch-out.txt"
emit_in "$PA" pr_updated --actor worker --target-kind pr --target-num 13   # dropped (paused)
emit_in "$PA" human_unblocked --actor fallback --target-kind issue --target-num 4  # passes the gate
emit_in "$PB" issue_drafted --actor pm --target-kind issue --target-num 14 # not paused -> routes
bash "$WATCH" --config "${ORCH_DIR}/orchestrator.json" --once
cat >"${TMP}/exp10.txt" <<EOF
human_unblocked:worker:${PA}
human_unblocked:gatekeeper:high
human_unblocked:pm
human_unblocked:orchestrator
issue_drafted:gatekeeper:high
issue_drafted:worker:${PB}
EOF
check_lines "orchestrator: paused project drops events except unblock/audit alerts" "${TMP}/exp10.txt" "${TMP}/orch-out.txt"
rm -f "${ORCH_DIR}/.devloops-orchestrator/state.json"

# 11. long-running smoke test: dispatcher wakes on a late event within --duration
P7="$(mk_project proj7)"
( bash "$WATCH" --project "$P7" --duration 4 --interval 1 >/dev/null 2>&1 ) &
WPID=$!
sleep 1
emit_in "$P7" verdict_approved --actor gatekeeper --target-kind pr --target-num 21
wait "$WPID" || true
cat >"${TMP}/exp11.txt" <<'EOF'
verdict_approved:gatekeeper
verdict_approved:worker
EOF
check_lines "long-running: late event dispatched by the background dispatcher" "${TMP}/exp11.txt" "${TMP}/proj7-out.txt"

# 12. G1 regression: project names containing dots are sanitized to '_' in
#     pending filenames (my.app -> my_app); both the --once drain and the
#     long-running dispatcher must still resolve the source via the src_idx
#     stored in the pending JSON instead of dropping the events silently.
PD1="$(mk_project my.app)"
emit_in "$PD1" pr_created --actor worker --target-kind pr --target-num 31
bash "$WATCH" --project "$PD1" --once
cat >"${TMP}/exp12.txt" <<'EOF'
pr_created:gatekeeper
EOF
check_lines "regression: dotted project name routes through pending queue (--once drain)" "${TMP}/exp12.txt" "${TMP}/my.app-out.txt"

PD2="$(mk_project dot2.app)"
( bash "$WATCH" --project "$PD2" --duration 4 --interval 1 >/dev/null 2>&1 ) &
WPID2=$!
sleep 1
emit_in "$PD2" verdict_approved --actor gatekeeper --target-kind pr --target-num 32
wait "$WPID2" || true
cat >"${TMP}/exp12b.txt" <<'EOF'
verdict_approved:gatekeeper
verdict_approved:worker
EOF
check_lines "regression: dotted project name dispatched by the long-running dispatcher" "${TMP}/exp12b.txt" "${TMP}/dot2.app-out.txt"

if [[ "$failures" -gt 0 ]]; then
  printf '%d test(s) failed\n' "$failures" >&2
  exit 1
fi
printf 'All devloops-watch tests passed.\n'