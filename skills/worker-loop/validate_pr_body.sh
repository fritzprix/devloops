#!/usr/bin/env bash
# validate_pr_body.sh - preflight check of a devloops PR body file before
# create_pr/update_pr. Catches contract failures locally so the gatekeeper
# never spends a review round on them:
#   - body file is a readable, non-empty regular file
#   - body contains a `Closes #<N>` reference (or `Fixes #<N>` / `Resolves #<N>`),
#     unless --no-closes is passed (for updating existing PRs that have no
#     linked issue, e.g. human-authored PRs handled by worker tick 1-2)
#   - `## Evidence` section exists, carries at least one `path:line`
#     (or `path:line-end`) reference, and every referenced path exists inside
#     the worktree with line numbers within the file's real line count
#   - `## Tests` section exists with non-whitespace content under it
#
# Usage: validate_pr_body.sh [--no-closes] <body-file> <worktree-dir>
# Success: prints {"ok": true} on stdout, exit 0.
# Failure: each reason on stderr, exit 1 (usage errors exit 2).
set -euo pipefail

PROG="validate_pr_body"

require_closes=1
positional=()
for arg in "$@"; do
  case "$arg" in
    --no-closes) require_closes=0 ;;
    --*)
      printf '%s: unknown option: %s\n' "$PROG" "$arg" >&2
      printf '%s: usage: validate_pr_body.sh [--no-closes] <body-file> <worktree-dir>\n' "$PROG" >&2
      exit 2
      ;;
    *) positional+=("$arg") ;;
  esac
done

if [[ ${#positional[@]} -ne 2 ]]; then
  printf '%s: usage: validate_pr_body.sh [--no-closes] <body-file> <worktree-dir>\n' "$PROG" >&2
  exit 2
fi

body_file="${positional[0]}"
worktree_dir="${positional[1]}"

fail() {
  printf '%s: %s\n' "$PROG" "$1" >&2
}

# --- fatal preconditions: without these the content checks cannot run ---
if [[ ! -f "$body_file" ]]; then
  fail "body file not a readable regular file: $body_file"
  exit 1
fi
if [[ ! -r "$body_file" ]]; then
  fail "body file not readable: $body_file"
  exit 1
fi
if [[ ! -s "$body_file" ]]; then
  fail "body file is empty: $body_file"
  exit 1
fi
if [[ ! -d "$worktree_dir" ]]; then
  fail "worktree dir not a directory: $worktree_dir"
  exit 1
fi

failures=0
note() {
  fail "$1"
  failures=$((failures + 1))
}

# Print the lines under `## <section>` (heading excluded) up to the next
# `## ` heading or EOF. Section headings must match exactly after trimming
# trailing whitespace (`## Evidence`, `## Tests`).
extract_section() {
  awk -v sec="$1" '
    /^##[[:space:]]/ {
      heading = $0
      sub(/^##[[:space:]]+/, "", heading)
      sub(/[[:space:]]+$/, "", heading)
      inside = (heading == sec)
      next
    }
    inside { print }
  ' "$body_file"
}

has_section() {
  grep -Eq "^##[[:space:]]+$1[[:space:]]*$" "$body_file"
}

# --- Closes/Fixes/Resolves #<N> (skipped with --no-closes) ---
if ((require_closes)) && ! grep -Eqi '(closes|fixes|resolves):?[[:space:]]*#[0-9]+' "$body_file"; then
  note "missing 'Closes #<N>' (or 'Fixes #<N>' / 'Resolves #<N>') reference in body"
fi

# --- Evidence section ---
if ! has_section "Evidence"; then
  note "missing '## Evidence' section"
else
  evidence="$(extract_section "Evidence")"
  # Token = run of path chars (whitespace, backtick, quotes, parens, braces,
  # comma and colon excluded) ending in :<line> or :<line>-<line>. `]`/`[` are
  # deliberately not in the class: a `]` inside a POSIX bracket expression
  # closes it early (grep: Invalid content of \{\}).
  refs="$(grep -Eo '[^[:space:]`"(),{}:,]+:[0-9]+(-[0-9]+)?' <<<"$evidence" | grep -v '://' || true)"
  if [[ -z "$refs" ]]; then
    note "'## Evidence' has no path:line reference"
  else
    seen_ref=" "
    while IFS= read -r ref; do
      [[ -z "$ref" ]] && continue
      # refs always end with the line number: strip trailing sentence punctuation
      while [[ -n "$ref" && ! "$ref" =~ [0-9]$ ]]; do
        ref="${ref%?}"
      done
      [[ -z "$ref" ]] && continue
      case "$seen_ref" in
        *" $ref "*) continue ;;
      esac
      seen_ref="${seen_ref}${ref} "
      if [[ ! "$ref" =~ ^(.+):([0-9]+)(-([0-9]+))?$ ]]; then
        note "unparsable Evidence reference: $ref"
        continue
      fi
      ref_path="${BASH_REMATCH[1]}"
      ref_start="${BASH_REMATCH[2]}"
      ref_end="${BASH_REMATCH[4]}"
      if [[ ! -f "$worktree_dir/$ref_path" ]]; then
        note "Evidence path not found in worktree: $ref_path (ref $ref)"
        continue
      fi
      total_lines="$(awk 'END{print NR}' "$worktree_dir/$ref_path")"
      if [[ "$ref_start" -lt 1 || "$ref_start" -gt "$total_lines" ]]; then
        note "Evidence line out of range (file has $total_lines lines): $ref"
      fi
      if [[ -n "$ref_end" ]]; then
        if [[ "$ref_end" -lt 1 || "$ref_end" -gt "$total_lines" ]]; then
          note "Evidence line-end out of range (file has $total_lines lines): $ref"
        fi
      fi
    done <<<"$refs"
  fi
fi

# --- Tests section ---
if ! has_section "Tests"; then
  note "missing '## Tests' section"
else
  tests_body="$(extract_section "Tests")"
  if ! grep -Eq '[^[:space:]]' <<<"$tests_body"; then
    note "'## Tests' section has no content"
  fi
fi

if ((failures > 0)); then
  exit 1
fi
printf '{"ok": true}\n'