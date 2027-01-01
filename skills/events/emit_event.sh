#!/usr/bin/env bash
# emit_event.sh - atomic JSONL emitter for the devloops local event bus.
#
# Appends one typed JSON event per call to the shared event bus file
# `<git-common-dir>/devloops/events.jsonl` (same location convention as
# claim.sh's claim store: shared across worktrees, outside git tracking).
# Design SSOT: designs/v2.5/design.md section 6.2.
#
# Usage:
#   emit_event.sh <type> [options]
#
# Options:
#   --project <name>       project label (default: $DEVLOOPS_PROJECT or repo basename)
#   --repo <owner/name>    forge repo (default: $DEVLOOPS_REPO or origin remote, may be empty)
#   --actor <role>         emitting role: worker|gatekeeper|pm|orchestrator|fallback|unknown
#                          (default: $DEVLOOPS_ACTOR or "unknown")
#   --target-kind <kind>   issue|pr|project|none (default: none)
#   --target-num <N>       integer issue/PR number (default: none)
#   --head-sha <sha>       7-40 hex chars (default: none)
#   --meta '<json>'        JSON object with extra context (default: {})
#   --events-file <path>   override the bus file (default: <git-common-dir>/devloops/events.jsonl)
#
# The event type MUST be one of the standard catalog (section 6.2); unknown
# types are rejected so routing tables stay closed. `--meta` must be a JSON
# object; its content is data for consumers, never shell-interpolated by
# devloops-watch.
#
# Rotation: when the bus file exceeds 1000 lines, the most recent 200 lines
# are kept (truncate via atomic rename).
#
# On success prints the emitted JSON event line on stdout and exits 0.
set -euo pipefail

die() {
  printf 'emit_event: %s\n' "$*" >&2
  exit 1
}

command -v jq >/dev/null 2>&1 || die "jq is required"

# Standard event catalog (designs/v2.5/design.md section 6.2). Closed set.
EVENT_TYPES=(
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
)

is_catalog_type() {
  local t="$1" cand
  for cand in "${EVENT_TYPES[@]}"; do
    [[ "$cand" == "$t" ]] && return 0
  done
  return 1
}

[[ $# -ge 1 ]] || die "usage: emit_event.sh <type> [--project N] [--repo R] [--actor A] [--target-kind K] [--target-num N] [--head-sha S] [--meta JSON] [--events-file PATH]"
type="$1"
shift

project=""
repo=""
actor=""
kind="none"
num=""
head_sha=""
meta="{}"
events_file="${DEVLOOPS_EVENTS_FILE:-}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --project) [[ $# -ge 2 ]] || die "--project needs a value"; project="$2"; shift 2 ;;
    --repo) [[ $# -ge 2 ]] || die "--repo needs a value"; repo="$2"; shift 2 ;;
    --actor) [[ $# -ge 2 ]] || die "--actor needs a value"; actor="$2"; shift 2 ;;
    --target-kind) [[ $# -ge 2 ]] || die "--target-kind needs a value"; kind="$2"; shift 2 ;;
    --target-num) [[ $# -ge 2 ]] || die "--target-num needs a value"; num="$2"; shift 2 ;;
    --head-sha) [[ $# -ge 2 ]] || die "--head-sha needs a value"; head_sha="$2"; shift 2 ;;
    --meta) [[ $# -ge 2 ]] || die "--meta needs a value"; meta="$2"; shift 2 ;;
    --events-file) [[ $# -ge 2 ]] || die "--events-file needs a value"; events_file="$2"; shift 2 ;;
    *) die "unknown option: $1" ;;
  esac
done

# --- validate the type against the closed catalog ---
is_catalog_type "$type" || die "unknown event type: $type (catalog: ${EVENT_TYPES[*]})"

# --- validate field shapes (they travel into env/JSON consumers; keep them tame) ---
[[ "$actor" == "" || "$actor" =~ ^[a-z][a-z0-9_-]{0,31}$ ]] || die "actor must match ^[a-z][a-z0-9_-]{0,31}$ (got: $actor)"
[[ "$kind" =~ ^(issue|pr|project|none)$ ]] || die "target-kind must be issue|pr|project|none (got: $kind)"
[[ "$num" == "" || "$num" =~ ^[0-9]+$ ]] || die "target-num must be an integer (got: $num)"
[[ "$head_sha" == "" || "$head_sha" =~ ^[0-9a-fA-F]{7,40}$ ]] || die "head-sha must be 7-40 hex chars (got: $head_sha)"
[[ "$project" == "" || "$project" =~ ^[A-Za-z0-9._-]{1,100}$ ]] || die "project must match ^[A-Za-z0-9._-]{1,100}$ (got: $project)"
[[ "$repo" == "" || "$repo" =~ ^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$ ]] || die "repo must be owner/name (got: $repo)"
jq -e 'type == "object"' >/dev/null 2>&1 <<<"$meta" || die "meta must be a JSON object (got: $meta)"

# --- resolve defaults ---
in_git_repo=0
if git rev-parse --git-dir >/dev/null 2>&1; then
  in_git_repo=1
fi

if [[ -z "$events_file" ]]; then
  [[ "$in_git_repo" -eq 1 ]] || die "not inside a git repository and no --events-file/DEVLOOPS_EVENTS_FILE given"
  git_common_dir="$(git rev-parse --git-common-dir)"
  git_common_dir="$(cd "$git_common_dir" && pwd)"
  events_file="${git_common_dir}/devloops/events.jsonl"
fi

if [[ -z "$project" ]]; then
  project="${DEVLOOPS_PROJECT:-}"
fi
if [[ -z "$project" ]]; then
  if [[ "$in_git_repo" -eq 1 ]]; then
    project="$(basename "$(git rev-parse --show-toplevel)")"
  else
    project="$(dirname "$events_file")"
    project="$(basename "$project")"
  fi
fi
[[ "$project" =~ ^[A-Za-z0-9._-]{1,100}$ ]] || die "resolved project name is invalid: $project"

if [[ -z "$repo" ]]; then
  repo="${DEVLOOPS_REPO:-}"
fi
if [[ -z "$repo" && "$in_git_repo" -eq 1 ]]; then
  url="$(git remote get-url origin 2>/dev/null || true)"
  if [[ "$url" =~ github\.com[:/]([^/]+)/([^/.]+) ]]; then
    repo="${BASH_REMATCH[1]}/${BASH_REMATCH[2]}"
  elif [[ "$url" =~ ^https?://[^/]+/([^/]+)/([^/.]+) ]]; then
    repo="${BASH_REMATCH[1]}/${BASH_REMATCH[2]}"
  fi
fi
[[ "$repo" == "" || "$repo" =~ ^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$ ]] || die "resolved repo is invalid: $repo"

if [[ -z "$actor" ]]; then
  actor="${DEVLOOPS_ACTOR:-unknown}"
fi
[[ "$actor" =~ ^[a-z][a-z0-9_-]{0,31}$ ]] || die "resolved actor is invalid: $actor"

# --- build the event ---
ts="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
id="evt_$(date -u +%Y%m%dT%H%M%SZ)_$(od -An -tx1 -N3 /dev/urandom | tr -d ' \n')"

num_json="null"
[[ -z "$num" ]] || num_json="$num"

event="$(jq -cn \
  --arg id "$id" \
  --arg ts "$ts" \
  --arg project "$project" \
  --arg repo "$repo" \
  --arg type "$type" \
  --arg actor "$actor" \
  --arg kind "$kind" \
  --argjson num "$num_json" \
  --arg head "$head_sha" \
  --argjson meta "$meta" \
  '{
    id: $id,
    ts: $ts,
    project: $project,
    repo: $repo,
    type: $type,
    actor: $actor,
    target: {
      kind: $kind,
      number: $num,
      head_sha: (if $head == "" then null else $head end)
    },
    meta: $meta
  }')"

# --- atomic append (single O_APPEND write of one line) ---
mkdir -p "$(dirname "$events_file")"
printf '%s\n' "$event" >>"$events_file"

# --- rotation: keep the most recent 200 lines past 1000 ---
lines="$(wc -l <"$events_file" | tr -d ' ')"
if (( lines > 1000 )); then
  tmp="${events_file}.rot.$$"
  tail -n 200 "$events_file" >"$tmp"
  mv "$tmp" "$events_file"
fi

printf '%s\n' "$event"