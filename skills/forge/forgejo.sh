#!/usr/bin/env bash
set -euo pipefail

# Stub. ci_status must return one JSON string: "pass" | "fail" | "pending" | "none"
# ("none" = no checks and no statuses at all on the commit; not a pass).
# body_hash: local helper, not a forge operation (see interface.md).
# merge: exit 3 = head moved (retry later), exit 1 = other failure. comment_list: author = login.

subcmd="${1:-}"

case "$subcmd" in
  list_issues|create_issue|update_issue|close_issue|list_prs|get_pr|create_pr|update_pr|retarget_pr|ensure_labels|label_add|label_remove|comment_add|comment_list|ci_status|merge)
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
