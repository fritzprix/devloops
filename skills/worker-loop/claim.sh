#!/usr/bin/env bash
set -euo pipefail

die() {
  printf 'claim: %s\n' "$*" >&2
  exit 1
}

read_config() {
  local key="$1" default="$2" cfg=""
  if [[ -f ".devloops.yml" ]]; then
    cfg=".devloops.yml"
  else
    local top
    top="$(git rev-parse --show-toplevel 2>/dev/null || true)"
    [[ -n "$top" && -f "$top/.devloops.yml" ]] && cfg="$top/.devloops.yml"
  fi
  if [[ -n "$cfg" ]]; then
    local val
    val="$(awk -v k="$key" '
      /^[[:space:]]*#/ || /^[[:space:]]*$/ { next }
      $0 ~ "^[[:space:]]*" k "[[:space:]]*:" {
        sub("^[[:space:]]*" k "[[:space:]]*:[[:space:]]*", "")
        sub("[[:space:]]+#.*$", "")
        gsub(/^[[:space:]]+|[[:space:]]+$|\r/, "")
        gsub(/^["'\'']|["'\'']$/, "")
        print
        exit
      }
    ' "$cfg")"
    if [[ -n "$val" ]]; then
      printf '%s\n' "$val"
      return
    fi
  fi
  printf '%s\n' "$default"
}

gen_token() {
  od -An -tx1 -N16 /dev/urandom | tr -d ' \n'
}

dir_mtime() {
  stat -c %Y "$1" 2>/dev/null || stat -f %m "$1"
}

is_expired() {
  local dir="$1" ttl_sec="$2" mtime now
  mtime="$(dir_mtime "$dir" 2>/dev/null)" || return 1
  now="$(date +%s)"
  (( now - mtime > ttl_sec ))
}

# Resolve the PID the heartbeat should watch: walk up from the parent of the
# claim process, skipping transient one-shot shells that invoke claim.sh (for
# example `sh -c "bash claim.sh claim x"`), so the heartbeat watches the
# enclosing agent/harness process instead of the short-lived wrapper. Prints
# the PID, or nothing when no ancestor could be resolved (the heartbeat then
# relies on the token check and the max lifetime ceiling alone). Bash and ps
# only; no /proc, no setsid. Works on Linux, macOS and Windows Git Bash.
resolve_watch_pid() {
  local pid="$1" args i
  for (( i = 0; i < 16; i++ )); do
    if ! [[ "$pid" =~ ^[0-9]+$ ]] || (( pid <= 1 )); then
      return 0
    fi
    args="$(ps -o args= -p "$pid" 2>/dev/null || ps -o command= -p "$pid" 2>/dev/null || true)"
    if [[ "$args" == *"claim.sh"* ]]; then
      pid="$(ps -o ppid= -p "$pid" 2>/dev/null | tr -d ' ' || true)"
      continue
    fi
    printf '%s\n' "$pid"
    return 0
  done
  return 0
}

# Start a detached background heartbeat that keeps the claim fresh (lock dir
# mtime) until the lock is released, the token disappears or changes, the
# watched process dies, or the max lifetime ceiling is reached. stdin, stdout
# and stderr are closed (/dev/null) so the caller never blocks. `max_sec <= 0`
# disables the heartbeat entirely (no process is started, no pid file written).
start_heartbeat() {
  local lockdir="$1" token="$2" ttl_sec="$3" watch_pid="$4" max_sec="$5"
  local interval=$(( ttl_sec / 3 ))
  if (( interval < 1 )); then
    interval=1
  fi
  if (( max_sec <= 0 )); then
    return 0
  fi
  (
    hb_start="$(date +%s)"
    while :; do
      hb_now="$(date +%s)"
      if (( hb_now - hb_start >= max_sec )); then
        exit 0
      fi
      if [[ ! -f "${lockdir}/token" ]]; then
        exit 0
      fi
      if [[ "$(cat "${lockdir}/token" 2>/dev/null || true)" != "$token" ]]; then
        exit 0
      fi
      if [[ -n "$watch_pid" ]] && ! kill -0 "$watch_pid" 2>/dev/null; then
        exit 0
      fi
      touch -c "${lockdir}" 2>/dev/null || exit 0
      sleep "$interval"
    done
  ) </dev/null >/dev/null 2>&1 &
  printf '%s\n' "$!" > "${lockdir}/heartbeat.pid"
}

validate_target() {
  local t="$1"
  [[ "$t" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ && "$t" != *".."* ]] || die "invalid target: $t"
}

subcmd="${1:-}"
[[ -n "$subcmd" ]] || die "usage: claim.sh <claim|refresh|release> <target> [token]"
shift

backend="$(read_config "claim" "local")"
case "$backend" in
  local) ;;
  git-ref)
    die "claim backend 'git-ref' is not implemented (phase 1 stub)"
    ;;
  *)
    die "unknown claim backend: $backend"
    ;;
esac

if [[ -n "${DEVLOOPS_CLAIM_TTL_SEC:-}" ]]; then
  ttl_sec="$DEVLOOPS_CLAIM_TTL_SEC"
elif [[ -n "${DEVLOOPS_CLAIM_TTL_MIN:-}" ]]; then
  ttl_sec=$(( DEVLOOPS_CLAIM_TTL_MIN * 60 ))
else
  ttl_min="$(read_config "claim_ttl_min" "15")"
  ttl_sec=$(( ttl_min * 60 ))
fi

[[ "$ttl_sec" =~ ^[0-9]+$ && "$ttl_sec" -gt 0 ]] || die "claim TTL must be a positive integer (got: $ttl_sec)"

# Max lifetime of the background heartbeat, in seconds. 0 disables the heartbeat.
hb_max_sec="${DEVLOOPS_CLAIM_HEARTBEAT_MAX_SEC:-7200}"
[[ "$hb_max_sec" =~ ^[0-9]+$ ]] || die "DEVLOOPS_CLAIM_HEARTBEAT_MAX_SEC must be a non-negative integer (got: $hb_max_sec)"

git_common_dir="$(git rev-parse --git-common-dir 2>/dev/null)" || die "not inside a git repository"
git_common_dir="$(cd "$git_common_dir" && pwd)"
claims_root="${git_common_dir}/devloops/claims"
mkdir -p "$claims_root"

case "$subcmd" in
  claim)
    [[ $# -eq 1 ]] || die "usage: claim.sh claim <target>"
    target="$1"
    validate_target "$target"
    lockdir="${claims_root}/${target}"

    if mkdir "$lockdir" 2>/dev/null; then
      token="$(gen_token)"
      printf '%s\n' "$token" > "${lockdir}/token"
      claim_parent_pid="$PPID"
      watch_pid="$(resolve_watch_pid "$claim_parent_pid" || true)"
      start_heartbeat "$lockdir" "$token" "$ttl_sec" "$watch_pid" "$hb_max_sec"
      printf 'ok %s\n' "$token"
      exit 0
    fi

    if is_expired "$lockdir" "$ttl_sec"; then
      # One reaper at a time. Re-check expiry while holding the guard, so a
      # lock that another worker just took over is never removed.
      guard="${claims_root}/.${target}.reap"
      if is_expired "$guard" 60; then rm -rf "$guard"; fi   # guard left by a crashed reaper
      if mkdir "$guard" 2>/dev/null; then
        trap 'rmdir "$guard" 2>/dev/null || true' EXIT
        if is_expired "$lockdir" "$ttl_sec"; then
          stale="${claims_root}/.${target}.expired.$$.${RANDOM}"
          if mv "$lockdir" "$stale" 2>/dev/null; then
            rm -rf "$stale"
          fi
        fi
        if mkdir "$lockdir" 2>/dev/null; then
          token="$(gen_token)"
          printf '%s\n' "$token" > "${lockdir}/token"
          claim_parent_pid="$PPID"
          watch_pid="$(resolve_watch_pid "$claim_parent_pid" || true)"
          start_heartbeat "$lockdir" "$token" "$ttl_sec" "$watch_pid" "$hb_max_sec"
          printf 'ok %s\n' "$token"
          exit 0
        fi
      fi
    fi

    printf 'busy\n'
    ;;

  refresh)
    [[ $# -eq 2 ]] || die "usage: claim.sh refresh <target> <token>"
    target="$1"
    token="$2"
    validate_target "$target"
    lockdir="${claims_root}/${target}"

    if [[ -d "$lockdir" && -f "${lockdir}/token" ]]; then
      current="$(cat "${lockdir}/token" 2>/dev/null || true)"
      if [[ "$current" == "$token" ]]; then
        touch -c "$lockdir"
        printf 'ok\n'
        exit 0
      fi
    fi
    printf 'lost\n'
    ;;

  release)
    [[ $# -eq 2 ]] || die "usage: claim.sh release <target> <token>"
    target="$1"
    token="$2"
    validate_target "$target"
    lockdir="${claims_root}/${target}"

    if [[ -d "$lockdir" && -f "${lockdir}/token" ]]; then
      current="$(cat "${lockdir}/token" 2>/dev/null || true)"
      if [[ "$current" == "$token" ]]; then
        if [[ -f "${lockdir}/heartbeat.pid" ]]; then
          hb_pid="$(cat "${lockdir}/heartbeat.pid" 2>/dev/null || true)"
          if [[ "$hb_pid" =~ ^[0-9]+$ ]]; then
            kill "$hb_pid" 2>/dev/null || true
          fi
        fi
        gone="${claims_root}/.${target}.rel.$$.${RANDOM}"
        if mv "$lockdir" "$gone" 2>/dev/null; then
          rm -rf "$gone"
          printf 'ok\n'
          printf 'claim: released %s; check tick steps 1-3 for the next valid work item before exiting.\n' "$target" >&2
          exit 0
        fi
      fi
    fi
    printf 'lost\n'
    ;;

  *)
    die "unknown subcommand: $subcmd"
    ;;
esac
