#!/usr/bin/env bash
# devloops-watch.sh - dual-mode event watcher for the devloops local event bus.
#
# Wraps OS file watchers (inotifywait on Linux, fswatch on macOS, stat-polling
# fallback for everything else) around the shared event bus
# `<git-common-dir>/devloops/events.jsonl` and wakes loop roles on state
# transitions. Design SSOT: designs/v2.5/design.md section 6.3.
#
# Usage:
#   devloops-watch.sh --project <path> [options]     standalone mode
#   devloops-watch.sh --config <orchestrator.json> [options]   orchestrator central mode
#
# Options:
#   --once            synchronous batch: process events newer than the saved
#                     offset (or all events with --from-start), dispatch, exit
#   --from-start      ignore saved offsets and process the whole file(s)
#   --duration <sec>  long-running mode: exit after ~N seconds (default: until SIGINT/SIGTERM)
#   --interval <sec>  stat-polling interval in seconds (default 3; design fallback range 2-5)
#   -h, --help        show help
#
# Standalone mode reads flat keys from <path>/.devloops.yml:
#   events_enabled (default false - opt-in), watcher_debounce_ms (2000),
#   watch_subscriptions (comma-separated event types; empty = all),
#   wake_callback_worker / wake_callback_gatekeeper / wake_callback_pm
#   (command templates; empty or "default" = advisory log only).
#
# Orchestrator mode reads orchestrator.json (v1 is migrated in memory via
# skills/orchestrator-loop/orchestrator_schema.sh): enabled projects' event
# files, per-project subscriptions.orchestrator (fallback: top-level
# events.orchestrator_subscriptions), events.wake_callbacks.<role>,
# events.watcher_debounce_ms, events.enabled. paused_by_audit and thread
# budget from .devloops-orchestrator/state.json next to the config gate role
# dispatch (human_unblocked/audit_alert bypass the pause gate).
#
# Security: event fields are data. Callback templates (trusted config) may use
# the placeholders {project_path} {role} {model} {event_type} {target_number};
# only catalog-validated event types and integer target numbers are ever
# substituted. Raw event text (meta/actor/repo/head_sha/project strings from
# the file) is never interpolated into a command. Callbacks additionally
# receive whitelisted env vars: DEVLOOPS_EVENT_TYPE, DEVLOOPS_PROJECT_PATH,
# DEVLOOPS_ROLE, DEVLOOPS_TARGET_NUM.
set -euo pipefail

die() {
  printf 'devloops-watch: %s\n' "$*" >&2
  exit 1
}

command -v jq >/dev/null 2>&1 || die "jq is required"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCHEMA_HELPER="${SCRIPT_DIR}/../orchestrator-loop/orchestrator_schema.sh"

CATALOG="issue_drafted issue_validated issue_accepted issue_followup issue_pm_done issue_approved pr_created pr_updated verdict_changes verdict_approved pr_merged backlog_empty audit_alert human_unblocked"

is_catalog_type() {
  local t="$1" c
  for c in $CATALOG; do [[ "$c" == "$t" ]] && return 0; done
  return 1
}

sanitize() {
  printf '%s' "$1" | tr -c 'A-Za-z0-9_-' '_'
}

# Current time in milliseconds (GNU date %3N when available; epoch*1000 elsewhere).
now_ms() {
  local ns
  ns="$(date +%s%3N 2>/dev/null)" || ns=""
  if [[ "$ns" =~ ^[0-9]+$ ]]; then
    printf '%s\n' "$ns"
  else
    printf '%s\n' "$(( $(date +%s) * 1000 ))"
  fi
}

# Default routing table (design section 6.2): event type -> standalone roles.
# audit_alert has no standalone roles (orchestrator-only); human_unblocked
# wakes all roles (the affected role is not encoded in the event).
route_roles() { # route_roles <type> -> prints role list (may be empty)
  case "$1" in
    issue_drafted)    echo "gatekeeper worker" ;;
    issue_validated)  echo "pm" ;;
    issue_accepted)   echo "pm" ;;
    issue_followup)   echo "pm" ;;
    issue_pm_done)    echo "gatekeeper worker" ;;
    issue_approved)   echo "worker" ;;
    pr_created)       echo "gatekeeper" ;;
    pr_updated)       echo "gatekeeper" ;;
    verdict_changes)  echo "worker" ;;
    verdict_approved) echo "gatekeeper worker" ;;
    pr_merged)        echo "pm worker" ;;
    backlog_empty)    echo "pm" ;;
    audit_alert)      echo "" ;;
    human_unblocked)  echo "worker gatekeeper pm" ;;
    *)                echo "" ;;
  esac
}

is_single_instance() {
  case "$1" in
    gatekeeper|pm|orchestrator) return 0 ;;
    *) return 1 ;;
  esac
}

# ---------------------------------------------------------------- arguments
MODE=""
PROJECT_PATH=""
CONFIG_FILE=""
ONCE=0
FROM_START=0
DURATION=""
INTERVAL=3

while [[ $# -gt 0 ]]; do
  case "$1" in
    --project) [[ $# -ge 2 ]] || die "--project needs a value"; PROJECT_PATH="$2"; MODE="standalone"; shift 2 ;;
    --config) [[ $# -ge 2 ]] || die "--config needs a value"; CONFIG_FILE="$2"; MODE="orchestrator"; shift 2 ;;
    --once) ONCE=1; shift ;;
    --from-start) FROM_START=1; shift ;;
    --duration) [[ $# -ge 2 ]] || die "--duration needs a value"; DURATION="$2"; shift 2 ;;
    --interval) [[ $# -ge 2 ]] || die "--interval needs a value"; INTERVAL="$2"; shift 2 ;;
    -h|--help) sed -n '2,40p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown option: $1" ;;
  esac
done

[[ -n "$MODE" ]] || die "one of --project <path> or --config <orchestrator.json> is required"
[[ "$INTERVAL" =~ ^[0-9]+$ ]] && (( INTERVAL >= 1 )) || die "--interval must be a positive integer"
[[ -z "$DURATION" || "$DURATION" =~ ^[0-9]+$ ]] || die "--duration must be a non-negative integer"

# ---------------------------------------------------------------- mode config
# Each watched source contributes: name, events file, project_path,
# subscriptions (space-separated or "*"), debounce_ms, per-role callback.
SRC_NAMES=()
SRC_FILES=()
SRC_PATHS=()
SRC_SUBS=()
DEBOUNCE_MS=2000
declare -A CALLBACKS=()   # key "<src>|<role>" -> template ("" = advisory)
PAUSED_PROJECTS=""        # space-separated (orchestrator mode)
BUDGET_TOTAL=""           # max_total_threads (orchestrator mode; "" = unknown)
BUDGET_USED=""            # current thread count from state.json

read_flat_key() { # read_flat_key <file> <key> <default>
  local awk_out=""
  if [[ -f "$1" ]]; then
    awk_out="$(awk -v k="$2" '
      /^[[:space:]]*#/ || /^[[:space:]]*$/ { next }
      $0 ~ "^[[:space:]]*" k "[[:space:]]*:" {
        sub("^[[:space:]]*" k "[[:space:]]*:[[:space:]]*", "")
        sub("[[:space:]]+#.*$", "")
        gsub(/^[[:space:]]+|[[:space:]]+$|\r/, "")
        gsub(/^["'\'']|["'\'']$/, "")
        print
        exit
      }
    ' "$1")"
  fi
  [[ -n "$awk_out" ]] && printf '%s\n' "$awk_out" || printf '%s\n' "$3"
}

git_common_dir_of() { # git_common_dir_of <repo-path> -> abs common dir or ""
  local d=""
  d="$(git -C "$1" rev-parse --git-common-dir 2>/dev/null)" || return 1
  [[ "$d" = /* ]] || d="$1/$d"
  (cd "$d" && pwd)
}

add_source() { # add_source <name> <events-file> <project-path> <subs> <cb-worker> <cb-gk> <cb-pm> <cb-orch>
  SRC_NAMES+=("$1")
  SRC_FILES+=("$2")
  SRC_PATHS+=("$3")
  SRC_SUBS+=("$4")
  [[ -n "$5" ]] && CALLBACKS["$1|worker"]="$5"
  [[ -n "$6" ]] && CALLBACKS["$1|gatekeeper"]="$6"
  [[ -n "$7" ]] && CALLBACKS["$1|pm"]="$7"
  [[ -n "$8" ]] && CALLBACKS["$1|orchestrator"]="$8"
  return 0
}

if [[ "$MODE" == "standalone" ]]; then
  [[ -d "$PROJECT_PATH" ]] || die "project path does not exist: $PROJECT_PATH"
  PROJECT_PATH="$(cd "$PROJECT_PATH" && pwd)"
  yml="${PROJECT_PATH}/.devloops.yml"
  enabled="$(read_flat_key "$yml" events_enabled false)"
  [[ "$enabled" == "true" ]] || die "events_enabled is not true in ${yml} (event routing is opt-in)"
  DEBOUNCE_MS="$(read_flat_key "$yml" watcher_debounce_ms 2000)"
  [[ "$DEBOUNCE_MS" =~ ^[0-9]+$ ]] || die "watcher_debounce_ms must be an integer"
  subs_raw="$(read_flat_key "$yml" watch_subscriptions "")"
  cb_worker="$(read_flat_key "$yml" wake_callback_worker "")"
  cb_gk="$(read_flat_key "$yml" wake_callback_gatekeeper "")"
  cb_pm="$(read_flat_key "$yml" wake_callback_pm "")"
  common="$(git_common_dir_of "$PROJECT_PATH")" || die "not a git repository: $PROJECT_PATH"
  name="$(basename "$PROJECT_PATH")"
  add_source "$name" "${common}/devloops/events.jsonl" "$PROJECT_PATH" \
    "$(printf '%s' "$subs_raw" | tr ',' ' ')" \
    "$cb_worker" "$cb_gk" "$cb_pm" ""
else
  [[ -f "$CONFIG_FILE" ]] || die "config not readable: $CONFIG_FILE"
  [[ -x "$SCHEMA_HELPER" || -f "$SCHEMA_HELPER" ]] || die "schema helper missing: $SCHEMA_HELPER"
  cfg_dir="$(cd "$(dirname "$CONFIG_FILE")" && pwd)"
  norm="$(bash "$SCHEMA_HELPER" migrate "$CONFIG_FILE")" || die "orchestrator.json failed validation/migration"
  ev_enabled="$(jq -r '.events.enabled // true' <<<"$norm")"
  [[ "$ev_enabled" == "true" ]] || die "events.enabled is false in $CONFIG_FILE"
  DEBOUNCE_MS="$(jq -r '.events.watcher_debounce_ms // 2000' <<<"$norm")"
  [[ "$DEBOUNCE_MS" =~ ^[0-9]+$ ]] || die "events.watcher_debounce_ms must be an integer"
  top_subs="$(jq -r '((.events.orchestrator_subscriptions // []) | join(" "))' <<<"$norm")"
  BUDGET_TOTAL="$(jq -r '.resources.max_total_threads // empty' <<<"$norm")"
  for role in worker gatekeeper pm orchestrator; do
    cb="$(jq -r --arg r "$role" '.events.wake_callbacks[$r] // ""' <<<"$norm")"
    [[ "$cb" == "null" ]] && cb=""
    CALLBACKS["__top|${role}"]="$cb"
  done
  MODEL_JSON="$(jq -c '.models // {}' <<<"$norm")"
  state_file="${cfg_dir}/.devloops-orchestrator/state.json"
  if [[ -f "$state_file" ]]; then
    PAUSED_PROJECTS="$(jq -r '(.paused_by_audit // {}) | keys | join(" ")' "$state_file" 2>/dev/null || echo "")"
    BUDGET_USED="$(jq -r '((.projects // {}) | to_entries | map(.value.threads // [] | length) | add) // 0' "$state_file" 2>/dev/null || echo 0)"
    [[ "$BUDGET_USED" =~ ^[0-9]+$ ]] || BUDGET_USED=0
  fi
  n_projects="$(jq '.projects | length' <<<"$norm")"
  i=0
  while (( i < n_projects )); do
    p_name="$(jq -r ".projects[$i].name" <<<"$norm")"
    p_enabled="$(jq -r ".projects[$i].enabled // true" <<<"$norm")"
    p_path="$(jq -r ".projects[$i].path" <<<"$norm")"
    p_subs="$(jq -r "((.projects[$i].subscriptions.orchestrator // []) | join(\" \"))" <<<"$norm")"
    if [[ "$p_enabled" == "true" ]]; then
      if [[ -d "$p_path" ]] && common="$(git_common_dir_of "$p_path")"; then
        eff_subs="$p_subs"
        [[ -n "$eff_subs" ]] || eff_subs="$top_subs"
        add_source "$p_name" "${common}/devloops/events.jsonl" "$p_path" "$eff_subs" \
          "${CALLBACKS[__top|worker]}" "${CALLBACKS[__top|gatekeeper]}" "${CALLBACKS[__top|pm]}" "${CALLBACKS[__top|orchestrator]}"
      else
        printf 'devloops-watch: warning: skipping project %s (path not a git repo: %s)\n' "$p_name" "$p_path" >&2
      fi
    fi
    i=$((i + 1))
  done
  (( ${#SRC_NAMES[@]} > 0 )) || die "no enabled projects with a valid git path in $CONFIG_FILE"
fi

STATE_DIR=""
for f in "${SRC_FILES[@]}"; do
  d="$(dirname "$f")"
  STATE_DIR="$d"
  break
done
STATE_DIR="${STATE_DIR}/watch.state"
mkdir -p "$STATE_DIR"
LOG_FILE="${STATE_DIR}/watch.log"

log() {
  printf '%s mode=%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$MODE" "$*" >>"$LOG_FILE"
}

# ---------------------------------------------------------------- routing
subscribed() { # subscribed <src-index> <type>
  local subs="${SRC_SUBS[$1]}"
  [[ "$subs" == "*" || -z "$subs" ]] && return 0
  local s
  for s in $subs; do [[ "$s" == "$2" ]] && return 0; done
  return 1
}

project_paused() { # project_paused <name>
  local p
  for p in $PAUSED_PROJECTS; do [[ "$p" == "$1" ]] && return 0; done
  return 1
}

budget_exhausted() {
  [[ -n "$BUDGET_TOTAL" && -n "$BUDGET_USED" ]] || return 1
  (( BUDGET_USED >= BUDGET_TOTAL ))
}

refresh_runtime_state() { # re-read paused projects + thread budget from state.json (orchestrator mode)
  # Long-running watchers read state.json once at startup; mid-run pauses,
  # resumes, and thread allocations only take effect after a refresh (S1).
  [[ "$MODE" == "orchestrator" ]] || return 0
  PAUSED_PROJECTS=""
  BUDGET_USED=""
  if [[ -n "${state_file:-}" && -f "$state_file" ]]; then
    PAUSED_PROJECTS="$(jq -r '(.paused_by_audit // {}) | keys | join(" ")' "$state_file" 2>/dev/null || echo "")"
    BUDGET_USED="$(jq -r '((.projects // {}) | to_entries | map(.value.threads // [] | length) | add) // 0' "$state_file" 2>/dev/null || echo 0)"
    [[ "$BUDGET_USED" =~ ^[0-9]+$ ]] || BUDGET_USED=0
  fi
  return 0
}

# ---------------------------------------------------------------- callbacks
run_callback() { # run_callback <src-index> <role> <event_type> <target_num> <foreground:0|1>
  local idx="$1" role="$2" etype="$3" tnum="$4" fg="$5"
  local name="${SRC_NAMES[$idx]}" ppath="${SRC_PATHS[$idx]}"
  local tpl="${CALLBACKS[${name}|${role}]:-}"
  # orchestrator-mode sources register per-role templates under __top|role via add_source
  if [[ -z "$tpl" && "$MODE" == "orchestrator" ]]; then
    tpl="${CALLBACKS[__top|${role}]:-}"
  fi

  # Re-validate event data before it can touch a command line (defense in depth).
  is_catalog_type "$etype" || { log "SKIP role=${role} project=${name} reason=invalid-type"; return 0; }
  [[ -z "$tnum" || "$tnum" =~ ^[0-9]+$ ]] || tnum=""

  if [[ -z "$tpl" || "$tpl" == "default" ]]; then
    log "ADVISORY role=${role} project=${name} type=${etype} target=${tnum:-none} (no callback configured)"
    return 0
  fi

  local model=""
  if [[ "$MODE" == "orchestrator" && -n "${MODEL_JSON:-}" ]]; then
    model="$(jq -rn --arg r "$role" --argjson m "$MODEL_JSON" '$m[$r] // ""' 2>/dev/null || echo "")"
  fi

  # Placeholder substitution: trusted config values + strictly validated event data only.
  local cmd="$tpl"
  cmd="${cmd//\{project_path\}/$ppath}"
  cmd="${cmd//\{role\}/$role}"
  cmd="${cmd//\{model\}/$model}"
  cmd="${cmd//\{event_type\}/$etype}"
  cmd="${cmd//\{target_number\}/$tnum}"

  log "DISPATCH role=${role} project=${name} type=${etype} target=${tnum:-none}"
  if [[ "$fg" == "1" ]]; then
    DEVLOOPS_EVENT_TYPE="$etype" DEVLOOPS_PROJECT_PATH="$ppath" DEVLOOPS_ROLE="$role" DEVLOOPS_TARGET_NUM="$tnum" \
      bash -c "$cmd" || log "CALLBACK-FAIL role=${role} project=${name} type=${etype}"
  else
    ( DEVLOOPS_EVENT_TYPE="$etype" DEVLOOPS_PROJECT_PATH="$ppath" DEVLOOPS_ROLE="$role" DEVLOOPS_TARGET_NUM="$tnum" \
      bash -c "$cmd" ) &
    local pid=$!
    if is_single_instance "$role"; then
      printf '%s\n' "$pid" >"${STATE_DIR}/running.$(sanitize "${name}__${role}").pid"
    fi
    # Fire-and-forget: reap_running reaps the pid (and honors the coalescing
    # rerun flag) on the dispatcher's next tick.
  fi
}

# ---------------------------------------------------------------- ingest
offset_key() { # offset_key <src-index> -> state file for the byte offset
  if [[ "$ONCE" == "1" ]]; then
    printf '%s\n' "${STATE_DIR}/offset.once.$(sanitize "${SRC_NAMES[$1]}")"
  else
    printf '%s\n' "${STATE_DIR}/offset.live.$(sanitize "${SRC_NAMES[$1]}")"
  fi
}

pending_key() {
  printf '%s\n' "${STATE_DIR}/pending.$(sanitize "${1}__${2}").json"
}

find_src_idx_sanitized() { # find_src_idx_sanitized <sanitized-name-from-filename> -> source index ("" if none)
  local i=0
  while (( i < ${#SRC_NAMES[@]} )); do
    [[ "$(sanitize "${SRC_NAMES[$i]}")" == "$1" ]] && { printf '%s\n' "$i"; return 0; }
    i=$((i + 1))
  done
  return 0
}

pending_src_idx() { # pending_src_idx <pending-file> <name-from-filename> -> source index ("" if none)
  # Pending filenames are sanitized (e.g. "my.app" -> "my_app"), so the
  # filename alone cannot identify the source. Prefer the src_idx stored in
  # the pending JSON (G1 fix); fall back to matching the sanitized source
  # name for pending files written by older versions.
  local idx
  idx="$(jq -r '.src_idx // ""' "$1" 2>/dev/null || echo "")"
  if [[ "$idx" =~ ^[0-9]+$ ]] && (( idx < ${#SRC_NAMES[@]} )); then
    printf '%s\n' "$idx"
    return 0
  fi
  find_src_idx_sanitized "$2"
}

mark_pending() { # mark_pending <src-index> <role> <event_type> <target_num>
  local idx="$1" role="$2" etype="$3" tnum="$4"
  local name="${SRC_NAMES[$idx]}"
  local pf
  pf="$(pending_key "$name" "$role")"
  local deadline=$(( $(now_ms) + DEBOUNCE_MS ))
  local count=1
  if [[ -f "$pf" ]]; then
    count="$(jq -r '.count // 1' "$pf" 2>/dev/null || echo 1)"
    count=$((count + 1))
  fi
  local tmp="${pf}.tmp.$$"
  jq -n --argjson deadline "$deadline" --arg type "$etype" --arg num "$tnum" --argjson count "$count" --argjson src "$idx" \
    '{deadline_ms: $deadline, event_type: $type, target_num: (if $num == "" then null else ($num | tonumber) end), count: $count, src_idx: $src}' >"$tmp"
  mv "$tmp" "$pf"
}

ingest_source() { # ingest_source <src-index> -> route new events of one source
  local idx="$1"
  local name="${SRC_NAMES[$idx]}" file="${SRC_FILES[$idx]}"
  local of off size
  of="$(offset_key "$idx")"
  off=0
  [[ -f "$of" ]] && off="$(cat "$of" 2>/dev/null || echo 0)"
  [[ "$FROM_START" == "1" ]] && off=0
  [[ -f "$file" ]] || return 0
  size="$(wc -c <"$file" | tr -d ' ')"
  if (( size < off )); then
    off=0 # file was truncated/rotated
  fi
  (( size > off )) || { printf '%s\n' "$size" >"$of"; return 0; }

  local new_text
  new_text="$(tail -c +"$((off + 1))" "$file")"
  printf '%s\n' "$size" >"$of"

  local line etype tnum eproject
  while IFS= read -r line; do
    [[ -n "$line" ]] || continue
    # Validate: JSON object, catalog type, integer-or-null target number.
    if ! jq -e 'type == "object" and (.type | type == "string") and ((.target.number? // null) == null or ((.target.number | tostring) | test("^[0-9]+$")))' >/dev/null 2>&1 <<<"$line"; then
      log "IGNORE source=${name} reason=invalid-line"
      continue
    fi
    etype="$(jq -r '.type' <<<"$line")"
    tnum="$(jq -r '(.target.number? // "") | tostring' <<<"$line")"
    eproject="$(jq -r '.project // ""' <<<"$line")"
    is_catalog_type "$etype" || { log "IGNORE source=${name} reason=unknown-type"; continue; }

    # Orchestrator mode: per-project subscription filter + pause gate.
    if [[ "$MODE" == "orchestrator" ]]; then
      subscribed "$idx" "$etype" || continue
      if project_paused "$name"; then
        case "$etype" in
          human_unblocked|audit_alert) : ;;
          *) log "SKIP project=${name} type=${etype} reason=paused_by_audit"; continue ;;
        esac
      fi
    else
      subscribed "$idx" "$etype" || continue
    fi

    # Roles to wake.
    local roles
    if [[ "$MODE" == "orchestrator" ]]; then
      # Central mode: the three orchestrator-default event types also wake the
      # orchestrator role; all other events route per the default table.
      roles="$(route_roles "$etype")"
      case "$etype" in
        backlog_empty|audit_alert|human_unblocked) roles="${roles:+$roles }orchestrator" ;;
      esac
    else
      roles="$(route_roles "$etype")"
    fi

    local role
    for role in $roles; do
      if [[ "$MODE" == "orchestrator" && "$role" != "orchestrator" ]]; then
        # Budget pre-check for per-role dispatch (heuristic; the orchestrator
        # tick is the authoritative allocator). Critical events still route.
        if budget_exhausted; then
          case "$etype" in
            backlog_empty|audit_alert|human_unblocked) : ;;
            *) log "SKIP project=${name} role=${role} type=${etype} reason=thread-budget"; continue ;;
          esac
        fi
      fi
      # Route through the pending queue; --once drains it once at the end so
      # repeated events coalesce into a single wake per (project, role), while
      # long-running mode lets the background dispatcher apply debounce.
      mark_pending "$idx" "$role" "$etype" "$tnum"
    done
  done <<<"$new_text"
}

ingest_all() {
  local i=0
  while (( i < ${#SRC_NAMES[@]} )); do
    ingest_source "$i" || true
    i=$((i + 1))
  done
}

# ---------------------------------------------------------------- dispatcher (long-running)
drain_pending_once() {
  # Synchronous batch drain for --once: one foreground dispatch per pending
  # (project, role) pair, ignoring deadlines and single-instance locks (a
  # batch run is itself coalesced).
  local pf key name role etype tnum idx
  for pf in "${STATE_DIR}"/pending.*.json; do
    [[ -f "$pf" ]] || continue
    key="$(basename "$pf")"; key="${key#pending.}"; key="${key%.json}"
    role="${key##*__}"
    name="${key%__*}"
    etype="$(jq -r '.event_type // ""' "$pf" 2>/dev/null || echo "")"
    tnum="$(jq -r '.target_num // "" | tostring' "$pf" 2>/dev/null || echo "")"
    [[ "$tnum" == "null" ]] && tnum=""
    # Resolve the source BEFORE removing the pending file (src_idx lives in it).
    idx="$(pending_src_idx "$pf" "$name")"
    rm -f "$pf"
    [[ -n "$idx" ]] || continue
    run_callback "$idx" "$role" "$etype" "$tnum" 1
  done
}

dispatch_pending_once() {
  local pf name role key
  for pf in "${STATE_DIR}"/pending.*.json; do
    [[ -f "$pf" ]] || continue
    key="$(basename "$pf")"; key="${key#pending.}"; key="${key%.json}"
    # key format: <project>__<role> (sanitized)
    role="${key##*__}"
    name="${key%__*}"
    local deadline
    deadline="$(jq -r '.deadline_ms // 0' "$pf" 2>/dev/null || echo 0)"
    local now
    now="$(now_ms)"
    (( now >= deadline )) || continue
    local etype tnum idx
    etype="$(jq -r '.event_type // ""' "$pf")"
    tnum="$(jq -r '.target_num // "" | tostring' "$pf")"
    [[ "$tnum" == "null" ]] && tnum=""
    # Resolve the source BEFORE removing the pending file (src_idx lives in it).
    idx="$(pending_src_idx "$pf" "$name")"
    rm -f "$pf"
    [[ -n "$idx" ]] || continue
    local running_file="${STATE_DIR}/running.$(sanitize "${name}__${role}").pid"
    if is_single_instance "$role" && [[ -f "$running_file" ]]; then
      local rpid
      rpid="$(cat "$running_file" 2>/dev/null || echo "")"
      if [[ -n "$rpid" ]] && kill -0 "$rpid" 2>/dev/null; then
        # Coalescing: single-instance role busy -> one re-run flag after it finishes.
        printf '%s\n' "$etype" >"${STATE_DIR}/rerun.$(sanitize "${name}__${role}")"
        continue
      fi
      rm -f "$running_file"
    fi
    run_callback "$idx" "$role" "$etype" "$tnum" 0
  done
}

reap_running() {
  local pidfile
  for pidfile in "${STATE_DIR}"/running.*.pid; do
    [[ -f "$pidfile" ]] || continue
    local pid key rkey
    pid="$(cat "$pidfile" 2>/dev/null || echo "")"
    if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
      continue
    fi
    key="$(basename "$pidfile")"; key="${key#running.}"; key="${key%.pid}"
    rm -f "$pidfile"
    local rerun_file="${STATE_DIR}/rerun.${key}"
    if [[ -f "$rerun_file" ]]; then
      local etype
      etype="$(cat "$rerun_file" 2>/dev/null || echo "")"
      rm -f "$rerun_file"
      # Re-arm a single pending dispatch for the coalesced events.
      local role="${key##*__}" name="${key%__*}"
      local deadline=$(( $(now_ms) + DEBOUNCE_MS ))
      local src_idx
      src_idx="$(find_src_idx_sanitized "$name")"
      local tmp="${STATE_DIR}/pending.${key}.json.tmp.$$"
      jq -n --argjson deadline "$deadline" --arg type "$etype" --argjson src "${src_idx:-null}" \
        '{deadline_ms: $deadline, event_type: $type, target_num: null, count: 1, src_idx: $src}' >"$tmp"
      mv "$tmp" "${STATE_DIR}/pending.${key}.json"
    fi
  done
}

dispatcher_loop() {
  while :; do
    reap_running || true
    refresh_runtime_state || true
    dispatch_pending_once || true
    sleep 0.5
  done
}

# ---------------------------------------------------------------- main
cleanup() {
  trap - INT TERM
  if [[ -n "${DISP_PID:-}" ]] && kill -0 "${DISP_PID:-}" 2>/dev/null; then
    kill "${DISP_PID}" 2>/dev/null || true
  fi
  exit 0
}

if [[ "$ONCE" == "1" ]]; then
  ingest_all
  drain_pending_once
  # Clear any stale pending entries left by interrupted long-running mode.
  rm -f "${STATE_DIR}"/pending.*.json 2>/dev/null || true
  exit 0
fi

END_TS=""
if [[ -n "$DURATION" ]]; then
  END_TS=$(( $(date +%s) + DURATION ))
fi

trap cleanup INT TERM
dispatcher_loop &
DISP_PID=$!
log "START watcher=inotifywait:$(command -v inotifywait >/dev/null 2>&1 && echo yes || echo no),fswatch:$(command -v fswatch >/dev/null 2>&1 && echo yes || echo no),interval=${INTERVAL}"

watch_alive() {
  if [[ -n "$END_TS" ]]; then
    (( $(date +%s) < END_TS )) && return 0 || return 1
  fi
  return 0
}

if command -v inotifywait >/dev/null 2>&1; then
  # inotifywait doubles as the loop timer (-t): wakes on events or every INTERVAL.
  watched_dirs=()
  i=0
  while (( i < ${#SRC_FILES[@]} )); do
    d="$(dirname "${SRC_FILES[$i]}")"
    mkdir -p "$d" 2>/dev/null || true
    watched_dirs+=("$d")
    i=$((i + 1))
  done
  while watch_alive; do
    inotifywait -qq -t "$INTERVAL" -e modify,close_write,moved_to,create --include 'events\.jsonl$' "${watched_dirs[@]}" >/dev/null 2>&1 || true
    refresh_runtime_state || true
    ingest_all || true
  done
elif command -v fswatch >/dev/null 2>&1; then
  watched_dirs=()
  i=0
  while (( i < ${#SRC_FILES[@]} )); do
    d="$(dirname "${SRC_FILES[$i]}")"
    mkdir -p "$d" 2>/dev/null || true
    watched_dirs+=("$d")
    i=$((i + 1))
  done
  # fswatch streams NUL-separated paths and has no timeout flag (unlike
  # inotifywait -t, which doubles as the loop timer), so the reader runs in a
  # subshell that the watch window terminates; the background dispatcher
  # handles debounce deadlines independently of event arrival (S2).
  (
    fswatch -0 "${watched_dirs[@]}" 2>/dev/null | while IFS= read -r -d '' _f; do
      refresh_runtime_state || true
      ingest_all || true
    done
  ) &
  FSW_PID=$!
  while watch_alive; do
    sleep "$INTERVAL"
  done
  pkill -P "$FSW_PID" 2>/dev/null || true
  kill "$FSW_PID" 2>/dev/null || true
else
  # Stat-polling fallback (design: 2-5s; default 3s).
  while watch_alive; do
    refresh_runtime_state || true
    ingest_all || true
    sleep "$INTERVAL"
  done
fi

cleanup