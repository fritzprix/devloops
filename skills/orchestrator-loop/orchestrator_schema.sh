#!/usr/bin/env bash
# Schema validation and v1 -> v2 migration for orchestrator.json
# (skills/orchestrator-loop, designs/v2.5/design.md section 5.1).
#
# Usage:
#   orchestrator_schema.sh validate <file>   Prints {"ok": true, "version": N} on success;
#                                            prints an error on stderr and exits 1 on failure.
#                                            Accepts version 1 (legacy) and version 2.
#   orchestrator_schema.sh migrate  <file>   Prints the completed v2 JSON to stdout without
#                                            touching the input file. Idempotent: a valid v2
#                                            file passes through unchanged. Fills defaults for
#                                            missing v2 sections (models, scoring, auditor,
#                                            events, resources.max_total_pms, per-project
#                                            pm/ssot/subscriptions) and validates the result
#                                            before printing.
set -euo pipefail

die() {
  printf 'orchestrator_schema: %s\n' "$*" >&2
  exit 1
}

command -v jq >/dev/null 2>&1 || die "jq is required"

[[ $# -eq 2 ]] || die "usage: orchestrator_schema.sh <validate|migrate> <file>"
subcmd="$1"
file="$2"
case "$subcmd" in
  validate|migrate) ;;
  *) die "unknown subcommand: $subcmd" ;;
esac
[[ -f "$file" && -r "$file" ]] || die "file not readable: $file"
jq empty "$file" >/dev/null 2>&1 || die "invalid JSON: $file"

version_of() {
  jq -r 'if (.version | type) == "number" then (.version | tostring) else "missing" end' "$1"
}

# check <jq-expression> <error-message>: the expression must evaluate truthy on $file.
check() {
  jq -e "$1" "$file" >/dev/null 2>&1 || die "$2"
}

# run_checks <file>: full structural validation of a v1 or v2 config.
run_checks() {
  file="$1"
  local version
  version="$(version_of "$file")"
  [[ "$version" =~ ^(1|2)$ ]] || die "version must be 1 or 2 (got: $version)"

  # --- common checks (v1 and v2) ---
  check '.interval | type == "string"' 'interval must be a string'
  check '(.forge == "github") or (.forge == "forgejo")' 'forge must be "github" or "forgejo"'
  check '.devloops_repo | type == "string"' 'devloops_repo must be a string'
  check '(.delegation | type == "object") and (.delegation.backend | type == "string")' \
    'delegation must be an object with a string backend'
  check '(.resources | type == "object")' 'resources must be an object'
  check '(.resources.max_total_threads | type == "number")' 'resources.max_total_threads must be a number'
  check '(.resources.max_total_workers | type == "number")' 'resources.max_total_workers must be a number'
  check '(.resources.max_total_gatekeepers | type == "number")' 'resources.max_total_gatekeepers must be a number'
  check '(.postmortem | type == "object")' 'postmortem must be an object'
  check '(.projects | type == "array")' 'projects must be an array'
  check '(.projects | all(
    type == "object"
    and (.name | type == "string")
    and (.path | type == "string")
    and (.repo | type == "string")
    and ((.forge? == null) or (.forge == "github" or .forge == "forgejo"))
    and ((.min_workers? == null) or (.min_workers | type == "number"))
    and ((.max_workers? == null) or (.max_workers | type == "number"))
    and ((.gatekeeper? == null) or (.gatekeeper | type == "boolean"))
    and ((.enabled? == null) or (.enabled | type == "boolean"))
  ))' 'every project needs name/path/repo strings and typed optional forge/min_workers/max_workers/gatekeeper/enabled'

  # --- optional backends/roles maps (v2 extension; absent = legacy behavior) ---
  check '(.backends? == null) or (.backends | type == "object")' 'backends must be an object when present'
  check '(.backends == null) or (.backends | all(
    (.type == "subagent" or .type == "cli" or .type == "dry-run")
  ))' 'backends entries need type subagent|cli|dry-run'
  check '(.backends == null) or (.backends | all(
    (.cli_cmd? == null) or ((.cli_cmd | type) == "string" and (.cli_cmd | length > 0))
  ))' 'backends cli_cmd must be a non-empty string when present'
  check '(.backends == null) or (.backends | all(
    (.type != "cli") or ((.cli_cmd | type) == "string" and (.cli_cmd | length > 0))
  ))' 'backends entries with type cli need a non-empty cli_cmd'
  check '(.backends == null) or (.backends | all(
    (.max_concurrency? == null) or (
      (.max_concurrency | type == "number")
      and (.max_concurrency == (.max_concurrency | floor))
      and (.max_concurrency > 0)
    )
  ))' 'backends max_concurrency must be a positive integer when present'
  check '(.roles? == null) or (.roles | type == "object")' 'roles must be an object when present'
  check '(.roles == null) or (.roles | all(type == "object"))' 'roles entries must be objects'
  check '(.roles == null) or (.roles | all(
    (.backend? == null) or (.backend | type == "string")
  ))' 'roles backend must be a string when present'
  check '(.roles == null) or (.roles | all(
    (.model? == null) or (.model | type == "string")
  ))' 'roles model must be a string when present'
  check '(.roles == null) or (.roles | all(
    (.max_concurrency? == null) or (
      (.max_concurrency | type == "number")
      and (.max_concurrency == (.max_concurrency | floor))
      and (.max_concurrency > 0)
    )
  ))' 'roles max_concurrency must be a positive integer when present'
  check '(.backends == null) or (.roles == null) or (
    (([.roles[].backend] | map(select(. != null))) - (.backends | keys) | length) == 0
  )' 'every roles.<r>.backend must reference a declared backends key when backends is present'

  # --- v2-only checks ---
  if [[ "$version" == "2" ]]; then
    check '(.models | type == "object")
      and (.models | has("orchestrator") and has("pm") and has("gatekeeper") and has("worker"))
      and ([.models.orchestrator, .models.pm, .models.gatekeeper, .models.worker] | all(type == "string"))' \
      'models must define orchestrator/pm/gatekeeper/worker as strings'
    check '(.resources.max_total_pms | type == "number")' 'resources.max_total_pms must be a number'
    check '(.scoring | type == "object")
      and (.scoring.priority_weights | type == "object")
      and (.scoring.priority_weights | has("p0") and has("p1") and has("p2") and has("default"))
      and ([.scoring.priority_weights.p0, .scoring.priority_weights.p1, .scoring.priority_weights.p2, .scoring.priority_weights.default] | all(type == "number"))
      and (.scoring.urgent_bonus | type == "number")
      and (.scoring.aging_per_day | type == "number")' \
      'scoring must define priority_weights (p0/p1/p2/default numbers), urgent_bonus and aging_per_day numbers'
    check '(.auditor | type == "object")
      and (.auditor.enabled | type == "boolean")
      and (.auditor.heuristic_every_tick | type == "boolean")
      and (.auditor.idle_deep_audit | type == "boolean")
      and (.auditor.idle_sample_prs | type == "number")
      and (.auditor.auto_pause_on_violation | type == "boolean")' \
      'auditor must define enabled/heuristic_every_tick/idle_deep_audit/auto_pause_on_violation booleans and idle_sample_prs number'
    check '(.events | type == "object")' 'events must be an object'
    check '(.projects | all(
      (.pm? == null) or (.pm | type == "boolean")
    ))' 'project pm must be a boolean when present'
    check '(.projects | all(
      (.ssot? == null) or ((.ssot | type == "object")
        and ((.ssot.spec? == null) or (.ssot.spec | type == "string"))
        and ((.ssot.milestone? == null) or (.ssot.milestone | type == "string")))
    ))' 'project ssot must be an object with string spec/milestone when present'
    check '(.projects | all(
      (.subscriptions? == null) or (.subscriptions | type == "object")
    ))' 'project subscriptions must be an object when present'
  fi
}

if [[ "$subcmd" == "validate" ]]; then
  run_checks "$file"
  jq -n --argjson version "$(version_of "$file")" '{ok: true, version: $version}'
  exit 0
fi

# --- migrate: fill v2 defaults, validate the result, print to stdout ---
version_in="$(version_of "$file")"
[[ "$version_in" =~ ^(1|2)$ ]] || die "version must be 1 or 2 (got: $version_in); run the setup interview to create orchestrator.json"

migrated="$(jq '
  .version = 2
  | .models //= {orchestrator: "high", pm: "high", gatekeeper: "high", worker: "standard"}
  | .resources //= {}
  | .resources.max_total_pms //= 1
  | .scoring //= {
      priority_weights: {p0: 10, p1: 5, p2: 2, default: 1},
      urgent_bonus: 8,
      aging_per_day: 0.5
    }
  | .auditor //= {
      enabled: true,
      heuristic_every_tick: true,
      idle_deep_audit: true,
      idle_sample_prs: 5,
      auto_pause_on_violation: true
    }
  | .events //= {
      enabled: true,
      watcher_debounce_ms: 2000,
      wake_callbacks: {worker: "default", gatekeeper: "default", pm: "default", orchestrator: "default"},
      orchestrator_subscriptions: ["backlog_empty", "audit_alert", "pr_updated", "human_unblocked"]
    }
  | .projects = ((.projects // []) | map(. + {
      pm: (.pm // false),
      ssot: (.ssot // {spec: "spec.md", milestone: "milestone.md"}),
      subscriptions: (.subscriptions // {})
    }))
' "$file")"

tmp="$(mktemp)"
trap 'rm -f "$tmp"' EXIT
printf '%s\n' "$migrated" >"$tmp"
# The migrated document must itself be a fully valid v2 config before we print it.
run_checks "$tmp"

printf '%s\n' "$migrated"