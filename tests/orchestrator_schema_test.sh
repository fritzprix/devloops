#!/usr/bin/env bash
# Tests for skills/orchestrator-loop/orchestrator_schema.sh (validate + v1->v2 migrate).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
SCHEMA="${REPO_ROOT}/skills/orchestrator-loop/orchestrator_schema.sh"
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

run_schema() {
  set +e
  OUT="$(bash "$SCHEMA" "$1" "$2" 2>"${TMP}/err.txt")"
  RC=$?
  ERR="$(cat "${TMP}/err.txt")"
  set -e
}

expect_ok() { # expect_ok <desc> <jq-filter-on-OUT>
  local desc="$1" filter="$2"
  if [[ "$RC" -eq 0 ]] && jq -e "$filter" >/dev/null 2>&1 <<<"$OUT"; then
    pass "$desc"
  else
    fail "$desc (rc=$RC out=${OUT:-<empty>} err=${ERR:-<empty>})"
  fi
}

expect_fail() { # expect_fail <desc>
  local desc="$1"
  if [[ "$RC" -ne 0 ]]; then
    pass "$desc"
  else
    fail "$desc (expected nonzero exit, got rc=0 out=$OUT)"
  fi
}

# --- fixtures ---

V2_FIXTURE="${TMP}/v2.json"
cat >"$V2_FIXTURE" <<'EOF'
{
  "version": 2,
  "interval": "30m",
  "forge": "github",
  "devloops_repo": "fritzprix/devloops",
  "delegation": { "backend": "auto", "cli_cmd": "" },
  "models": {
    "orchestrator": "high",
    "pm": "high",
    "gatekeeper": "high",
    "worker": "standard"
  },
  "resources": {
    "max_total_threads": 6,
    "max_total_workers": 4,
    "max_total_gatekeepers": 1,
    "max_total_pms": 1
  },
  "scoring": {
    "priority_weights": { "p0": 10, "p1": 5, "p2": 2, "default": 1 },
    "urgent_bonus": 8,
    "aging_per_day": 0.5
  },
  "auditor": {
    "enabled": true,
    "heuristic_every_tick": true,
    "idle_deep_audit": true,
    "idle_sample_prs": 5,
    "auto_pause_on_violation": true
  },
  "postmortem": {
    "enabled": true,
    "stuck_changes_threshold": 3,
    "auto_create_project_issues": true,
    "auto_create_devloops_issues": false
  },
  "events": {
    "enabled": true,
    "watcher_debounce_ms": 2000,
    "wake_callbacks": {
      "worker": "default",
      "gatekeeper": "default",
      "pm": "default",
      "orchestrator": "default"
    },
    "orchestrator_subscriptions": ["backlog_empty", "audit_alert", "pr_updated", "human_unblocked"]
  },
  "projects": [
    {
      "name": "example-app",
      "path": "/abs/path/to/example-app",
      "repo": "owner/example-app",
      "forge": "github",
      "min_workers": 0,
      "max_workers": 2,
      "gatekeeper": true,
      "pm": true,
      "enabled": true,
      "ssot": { "spec": "spec.md", "milestone": "milestone.md" },
      "subscriptions": { "orchestrator": ["backlog_empty", "audit_alert", "pr_updated"] }
    }
  ]
}
EOF

V1_FIXTURE="${TMP}/v1.json"
cat >"$V1_FIXTURE" <<'EOF'
{
  "version": 1,
  "interval": "30m",
  "forge": "github",
  "devloops_repo": "fritzprix/devloops",
  "delegation": { "backend": "auto", "cli_cmd": "" },
  "resources": {
    "max_total_threads": 4,
    "max_total_workers": 3,
    "max_total_gatekeepers": 1
  },
  "postmortem": {
    "enabled": true,
    "stuck_changes_threshold": 3,
    "auto_create_project_issues": true,
    "auto_create_devloops_issues": false
  },
  "projects": [
    {
      "name": "legacy-app",
      "path": "/abs/path/to/legacy-app",
      "repo": "owner/legacy-app",
      "forge": "github",
      "min_workers": 1,
      "max_workers": 2,
      "gatekeeper": true,
      "enabled": true
    }
  ]
}
EOF

# 1. valid v2 fixture -> ok, version 2
run_schema validate "$V2_FIXTURE"
expect_ok "valid v2 fixture passes validate" '.ok == true and .version == 2'

# 2. valid v1 fixture -> ok, version 1 (legacy accepted)
run_schema validate "$V1_FIXTURE"
expect_ok "valid v1 fixture passes validate" '.ok == true and .version == 1'

# 3. v1 -> migrate -> valid v2 with documented defaults
run_schema migrate "$V1_FIXTURE"
if [[ "$RC" -eq 0 ]]; then
  MIG="${TMP}/v1-migrated.json"
  printf '%s\n' "$OUT" >"$MIG"
  run_schema validate "$MIG"
  expect_ok "migrated v1 validates as v2" '.ok == true and .version == 2'
  for spec in \
    '.models.orchestrator == "high"@@models.orchestrator default high' \
    '.models.worker == "standard"@@models.worker default standard' \
    '.resources.max_total_pms == 1@@resources.max_total_pms default 1' \
    '.scoring.priority_weights.p0 == 10 and .scoring.priority_weights.default == 1@@scoring priority_weights defaults' \
    '.scoring.urgent_bonus == 8 and .scoring.aging_per_day == 0.5@@scoring urgent_bonus/aging_per_day defaults' \
    '.auditor.enabled == true and .auditor.idle_sample_prs == 5@@auditor defaults' \
    '.events.enabled == true and (.events.orchestrator_subscriptions | length) == 4@@events defaults' \
    '.projects[0].pm == false@@migrated project pm defaults to false' \
    '.projects[0].ssot.spec == "spec.md" and .projects[0].ssot.milestone == "milestone.md"@@migrated project ssot defaults' \
    '.projects[0].subscriptions == {}@@migrated project subscriptions default {}'
  do
    filter="${spec%%@@*}"
    desc="${spec#*@@}"
    if jq -e "$filter" >/dev/null 2>&1 "$MIG"; then
      pass "migrate: $desc"
    else
      fail "migrate: $desc (file=$(head -c 200 "$MIG"))"
    fi
  done
else
  fail "migrate v1 fixture (rc=$RC err=$ERR)"
fi

# 4. migrate preserves existing values (no clobbering)
CUSTOM="${TMP}/v1-custom.json"
jq '.resources.max_total_workers = 7 | .projects[0].gatekeeper = false' "$V1_FIXTURE" >"$CUSTOM"
run_schema migrate "$CUSTOM"
if [[ "$RC" -eq 0 ]] && jq -e '.resources.max_total_workers == 7 and .projects[0].gatekeeper == false' >/dev/null <<<"$OUT"; then
  pass "migrate preserves existing values"
else
  fail "migrate preserves existing values (rc=$RC out=$(head -c 200 <<<"$OUT"))"
fi

# 5. migrate is idempotent on v2 (unchanged, still valid)
run_schema migrate "$V2_FIXTURE"
if [[ "$RC" -eq 0 ]]; then
  printf '%s\n' "$OUT" >"${TMP}/v2-migrated.json"
  if jq -S . "$V2_FIXTURE" | diff -q - <(jq -S . "${TMP}/v2-migrated.json") >/dev/null; then
    pass "migrate is idempotent on v2"
  else
    fail "migrate is idempotent on v2 (output differs)"
  fi
else
  fail "migrate v2 fixture (rc=$RC err=$ERR)"
fi

# 6. invalid JSON -> validate fails
BAD_JSON="${TMP}/bad.json"
printf '{ not json' >"$BAD_JSON"
run_schema validate "$BAD_JSON"
expect_fail "invalid JSON rejected"

# 7. v2 missing models -> validate fails
NO_MODELS="${TMP}/no-models.json"
jq 'del(.models)' "$V2_FIXTURE" >"$NO_MODELS"
run_schema validate "$NO_MODELS"
expect_fail "v2 missing models rejected"

# 8. v2 missing scoring.priority_weights.p0 -> validate fails
NO_P0="${TMP}/no-p0.json"
jq 'del(.scoring.priority_weights.p0)' "$V2_FIXTURE" >"$NO_P0"
run_schema validate "$NO_P0"
expect_fail "v2 missing scoring.priority_weights.p0 rejected"

# 9. v2 auditor missing auto_pause_on_violation -> validate fails
NO_PAUSE="${TMP}/no-pause.json"
jq 'del(.auditor.auto_pause_on_violation)' "$V2_FIXTURE" >"$NO_PAUSE"
run_schema validate "$NO_PAUSE"
expect_fail "v2 missing auditor.auto_pause_on_violation rejected"

# 10. unknown version -> validate and migrate fail
V3="${TMP}/v3.json"
jq '.version = 3' "$V2_FIXTURE" >"$V3"
run_schema validate "$V3"
expect_fail "version 3 rejected by validate"
run_schema migrate "$V3"
expect_fail "version 3 rejected by migrate"

# 11. v1 without projects -> migrate yields empty projects array and validates
NO_PROJECTS="${TMP}/no-projects.json"
jq 'del(.projects)' "$V1_FIXTURE" >"$NO_PROJECTS"
run_schema migrate "$NO_PROJECTS"
if [[ "$RC" -eq 0 ]] && jq -e '(.projects | type == "array") and (.projects | length == 0)' >/dev/null <<<"$OUT"; then
  pass "migrate handles missing projects array"
else
  fail "migrate handles missing projects array (rc=$RC out=$(head -c 200 <<<"$OUT"))"
fi

# 12. project with bad types -> validate fails
BAD_PROJECT="${TMP}/bad-project.json"
jq '.projects[0].min_workers = "lots"' "$V2_FIXTURE" >"$BAD_PROJECT"
run_schema validate "$BAD_PROJECT"
expect_fail "project with non-number min_workers rejected"

if [[ "$failures" -gt 0 ]]; then
  printf '%d test(s) failed\n' "$failures" >&2
  exit 1
fi
printf 'All orchestrator_schema tests passed.\n'