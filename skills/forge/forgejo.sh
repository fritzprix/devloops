#!/usr/bin/env bash
set -euo pipefail

subcmd="${1:-}"

case "$subcmd" in
  list_issues|list_prs|get_pr|create_pr|label_add|comment_add|comment_list|ci_status|merge)
    printf 'forge/forgejo: %s is not implemented (phase 1 stub)\n' "$subcmd" >&2
    exit 1
    ;;
  "")
    printf 'forge/forgejo: usage: forgejo.sh <subcommand> [args...]\n' >&2
    exit 1
    ;;
  *)
    printf 'forge/forgejo: unknown subcommand: %s\n' "$subcmd" >&2
    exit 1
    ;;
esac
