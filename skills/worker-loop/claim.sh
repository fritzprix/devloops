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
  ttl_min="$(read_config "claim_ttl_min" "60")"
  ttl_sec=$(( ttl_min * 60 ))
fi

[[ "$ttl_sec" =~ ^[0-9]+$ && "$ttl_sec" -gt 0 ]] || die "claim TTL must be a positive integer (got: $ttl_sec)"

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
        gone="${claims_root}/.${target}.rel.$$.${RANDOM}"
        if mv "$lockdir" "$gone" 2>/dev/null; then
          rm -rf "$gone"
          printf 'ok\n'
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
