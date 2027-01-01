#!/usr/bin/env bash
set -euo pipefail

die() {
  printf 'forge/github: %s\n' "$*" >&2
  exit 1
}

require_cmd() {
  command -v "$1" >/dev/null 2>&1 || die "missing required command: $1"
}

resolve_repo() {
  local url
  url="$(git remote get-url origin 2>/dev/null)" || die "no git remote 'origin' in current directory"
  url="${url%/}"
  url="${url%.git}"
  url="${url%/}"
  if [[ "$url" =~ ^https?://[^/]+/(.+/.+)$ ]]; then
    printf '%s\n' "${BASH_REMATCH[1]}"
  elif [[ "$url" =~ ^ssh://[^/]+/(.+/.+)$ ]]; then
    printf '%s\n' "${BASH_REMATCH[1]}"
  elif [[ "$url" =~ ^[^@]+@[^:]+:(.+/.+)$ ]]; then
    printf '%s\n' "${BASH_REMATCH[1]}"
  else
    die "unsupported git remote URL: $url"
  fi
}

read_config() {
  local key="$1" default="$2" cfg="" top val
  if [[ -f ".devloops.yml" ]]; then
    cfg=".devloops.yml"
  else
    top="$(git rev-parse --show-toplevel 2>/dev/null || true)"
    [[ -n "$top" && -f "$top/.devloops.yml" ]] && cfg="$top/.devloops.yml"
  fi
  if [[ -n "$cfg" ]]; then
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

# The one definition of the body hash: sha256 of the PR body as returned by get_pr,
# with \r\n and lone \r turned into \n and all trailing whitespace (including blank
# lines at the end) removed; first 12 hex chars. The trailing "x" keeps the trailing
# newlines out of command substitution.
body_hash() {
  local b="$1" h
  # mawk ignores \r in sed regexes, so awk does the line-ending normalization.
  h="$(printf '%sx' "$b" \
        | awk 'BEGIN { RS = "^$" } { gsub(/\r\n?/, "\n"); sub(/x$/, ""); sub(/[[:space:]]+$/, ""); printf "%sx", $0 }')"
  h="${h%x}"
  printf '%s' "$h" | sha256_hex | cut -c1-12
}

sha256_hex() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum | cut -d' ' -f1
  else
    shasum -a 256 | cut -d' ' -f1
  fi
}

need_int() {
  [[ "$1" =~ ^[1-9][0-9]*$ ]] || die "not a positive integer: $1"
}

# Extract unique sorted issue numbers referenced by GitHub closing keywords
# (Closes/Fixes/Resolves #N, case-insensitive) in a PR body, excluding self_pr.
closing_issues_from_body() {
  local body="$1" self_pr="${2:-0}"
  jq -rn --arg body "$body" --argjson self "$self_pr" '
    $body
    | [scan("(?i)(?:^|[^A-Za-z0-9_])(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?):?\\s*#([0-9]+)") | .[0] | tonumber]
    | map(select(. != $self))
    | unique | sort | .[]
  '
}

require_cmd git
require_cmd gh
require_cmd jq

# Retry transient gh CLI failures (502/503/504, network/TLS timeouts).
# Override delays via DEVLOOPS_GH_RETRY_DELAYS (space-separated seconds, default "2 5"; "0" disables).
gh() {
  local delays="${DEVLOOPS_GH_RETRY_DELAYS:-2 5}"
  local tmp_out tmp_err rc d err
  tmp_out="$(mktemp)"
  tmp_err="$(mktemp)"
  while true; do
    rc=0
    command gh "$@" >"$tmp_out" 2>"$tmp_err" || rc=$?
    if [[ $rc -eq 0 ]]; then
      cat "$tmp_out"
      cat "$tmp_err" >&2
      rm -f "$tmp_out" "$tmp_err"
      return 0
    fi
    err="$(cat "$tmp_err")"
    if [[ -n "$delays" && "$delays" != "0" ]] && printf '%s' "$err" | grep -qiE 'HTTP 50[234]|Bad Gateway|Service Unavailable|Gateway Timeout|timed out|connection reset|TLS handshake|unexpected EOF'; then
      d="${delays%% *}"
      if [[ "$delays" == *" "* ]]; then
        delays="${delays#* }"
      else
        delays=""
      fi
      sleep "$d"
      continue
    fi
    cat "$tmp_out"
    cat "$tmp_err" >&2
    rm -f "$tmp_out" "$tmp_err"
    return $rc
  done
}

subcmd="${1:-}"
[[ -n "$subcmd" ]] || die "usage: github.sh <subcommand> [args...]"
shift

REPO="$(resolve_repo)"

case "$subcmd" in
  list_issues)
    [[ $# -eq 1 ]] || die "usage: github.sh list_issues <label>"
    label="$1"
    # The REST issues endpoint is the only one that returns issue_dependencies_summary;
    # `gh issue list --json` has no blocked-by summary. blocked_by counts open blockers
    # only (total_blocked_by counts open and closed together). --paginate + --jq '.[]'
    # flattens pages into one stream that jq -s slurps back (same pattern as comment_list).
    # REST /issues also lists pull requests, so drop them here.
    #
    # `blocked` combines two signals: the native blocked-by link (above), and open issue
    # numbers referenced on `Blocked-by:` / `Blocked by:` lines in the issue body. The
    # body form keeps dependency ordering working on forges without a native dependency
    # API and for dependencies declared in the body. Body references resolve against all
    # open non-PR issues in the repository (not only issues carrying <label>), so an
    # unapproved open blocker still blocks; closed blockers (native or body) do not.
    encoded_label="$(jq -rn --arg l "$label" '$l | @uri')"
    listed="$(gh api --paginate "repos/$REPO/issues?state=open&labels=$encoded_label&per_page=100" --jq '.[]' \
      | jq -s '[.[] | select(.pull_request == null)
          | {number, title, body, labels: [.labels[].name],
             native_blocked: ((.issue_dependencies_summary.blocked_by // 0) > 0),
             body_refs: (. as $it
                          | [((.body // "")
                              | split("\n")[]
                              | select(test("^[[:space:]]*([-*][[:space:]]+)?blocked[- ]by[[:space:]]*:"; "i"))
                              | scan("#[0-9]+")
                              | ltrimstr("#")
                              | tonumber)]
                          | map(select(. != $it.number))
                          | unique)}]')"
    # Resolve body references only when needed: if no non-natively-blocked issue has any
    # `Blocked-by:` #N reference, the extra open-issues call is skipped.
    pending_refs="$(jq '[.[] | select(.native_blocked | not) | .body_refs[]] | unique' <<<"$listed")"
    open_issues="[]"
    if [[ "$(jq 'length' <<<"$pending_refs")" -gt 0 ]]; then
      open_issues="$(gh api --paginate "repos/$REPO/issues?state=open&per_page=100" --jq '.[]' \
        | jq -s '[.[] | select(.pull_request == null) | .number] | unique')"
    fi
    # `blocked_by` lists the numbers of the open blockers. Body references resolve against
    # open_issues above. The native summary only exposes counts, so for natively blocked
    # issues the numbers are fetched from the dependencies endpoint; entries whose state
    # is closed are excluded. Only natively blocked issues trigger these extra calls.
    deps_json="[]"
    native_numbers="$(jq -r '[.[] | select(.native_blocked) | .number | tostring] | .[]' <<<"$listed")"
    if [[ -n "$native_numbers" ]]; then
      deps_json="$(
        for n in $native_numbers; do
          gh api "repos/$REPO/issues/$n/dependencies/blocked_by?per_page=100" --jq '.[] | {number, state}' \
            | jq -s --argjson n "$n" '[.[] | . + {issue: $n}]'
        done | jq -s 'add // []'
      )"
    fi
    # linked_prs: the PRs that close each issue (state "open" or "merged"; PRs closed
    # without merge are excluded), via batched GraphQL closedByPullRequestsReferences
    # (up to 50 issues per request, `first: 20` PRs per issue, aliases i<issue number>).
    # The whole lookup is skipped when no issues are listed, so the common empty case
    # costs no extra API call. Workers use it to deduplicate issue -> PR without
    # listing every merged PR of the repository (list_prs <base> merged noise).
    linked_json="[]"
    if [[ "$(jq 'length' <<<"$listed")" -gt 0 ]]; then
      gq_owner="${REPO%%/*}"
      gq_name="${REPO#*/}"
      numbers_json="$(jq -c '[.[].number] | sort' <<<"$listed")"
      n_issues="$(jq 'length' <<<"$numbers_json")"
      i=0
      while [[ $i -lt $n_issues ]]; do
        chunk="$(jq -c ".[$i:$((i + 50))]" <<<"$numbers_json")"
        fields=""
        while read -r num; do
          [[ -n "$num" ]] || continue
          fields="${fields:+$fields }i${num}: issue(number: ${num}) { closedByPullRequestsReferences(first: 20, includeClosedPrs: true) { nodes { number state headRefName baseRefName } } }"
        done < <(jq -r '.[]' <<<"$chunk")
        # One single-line query per batch: the gh stub in tests logs one line per call.
        query="query { repository(owner: \"${gq_owner}\", name: \"${gq_name}\") { ${fields} } }"
        part="$(gh api graphql -f query="$query" \
          | jq -c '[.data.repository // {} | to_entries[]
              | (.key | ltrimstr("i") | tonumber) as $issue
              | (.value.closedByPullRequestsReferences.nodes // [])[]
              | select(.state == "OPEN" or .state == "MERGED")
              | {issue: $issue, number: .number,
                 state: (if .state == "MERGED" then "merged" else "open" end),
                 head: .headRefName, base: .baseRefName}]')"
        linked_json="$(jq -c -n --argjson a "$linked_json" --argjson b "$part" '$a + $b')"
        i=$((i + 50))
      done
    fi
    jq --argjson open "$open_issues" --argjson deps "$deps_json" --argjson linked "$linked_json" \
      '[.[] | . as $it
          | ($it.body_refs | map(select(. as $r | $open | index($r)))) as $body_open
          | ($deps | map(select(.issue == $it.number and ((.state // "open") != "closed")) | .number)) as $native_open
          | {number, title, body, labels,
             blocked: ($it.native_blocked or ($body_open | length > 0)),
             blocked_by: (($body_open + $native_open) | unique | sort),
             linked_prs: ($linked | map(select(.issue == $it.number) | {number, state, head, base}) | sort_by(.number))}]
       | sort_by(.number)' <<<"$listed"
    ;;

  list_prs)
    [[ $# -ge 1 && $# -le 2 ]] || die "usage: github.sh list_prs <base> [open|merged|closed|all]"
    base="$1"
    state="${2:-open}"
    case "$state" in
      open|merged|closed|all) ;;
      *) die "invalid state: $state (open|merged|closed|all)" ;;
    esac
    # REST pulls has no "merged" state: fetch closed and keep merged_at.
    rest_state="$state"
    [[ "$state" == "merged" ]] && rest_state="closed"
    map_prs='
      sort_by(.number) | [.[] | {
        number,
        title,
        head: .head.ref,
        head_sha: .head.sha,
        base: .base.ref,
        draft: (.draft // false),
        labels: [(.labels // [])[].name],
        state: (if .merged_at != null then "merged" else (.state | ascii_downcase) end)
      }]
    '
    if [[ "$base" == *\* ]]; then
      # Prefix mode (trailing `*`): REST `base` matches exact branch names only,
      # so list every PR of this state and filter base.ref client-side. Used for
      # stacked-PR discovery with the pattern `devloops/issue-*`.
      prefix="${base%\*}"
      gh api --paginate "repos/$REPO/pulls?state=$rest_state&per_page=100" --jq '.[]' \
        | jq -s --arg p "$prefix" --arg want "$state" '
            map(select(.base.ref | startswith($p)))
            | map(select($want != "merged" or .merged_at != null))
            | '"$map_prs"
    else
      encoded_base="$(jq -rn --arg b "$base" '$b | @uri')"
      gh api --paginate "repos/$REPO/pulls?state=$rest_state&base=$encoded_base&per_page=100" --jq '.[]' \
        | jq -s --arg want "$state" '
            map(select($want != "merged" or .merged_at != null))
            | '"$map_prs"
    fi
    ;;

  get_pr)
    [[ $# -eq 1 ]] || die "usage: github.sh get_pr <pr>"
    pr="$1"
    need_int "$pr"
    gh pr view "$pr" --repo "$REPO" \
      --json number,title,headRefName,headRefOid,baseRefName,isDraft,mergeable,body,labels,state \
      | jq '{
          number,
          title,
          head: .headRefName,
          head_sha: .headRefOid,
          base: .baseRefName,
          draft: .isDraft,
          mergeable: (if .mergeable == "MERGEABLE" then true elif .mergeable == "CONFLICTING" then false else null end),
          # Lowercased forge state (gh reports OPEN/CLOSED/MERGED in uppercase).
          # Stacked-PR parent checks use get_pr <P> directly instead of list_prs.
          state: (.state | ascii_downcase),
          body,
          labels: [.labels[].name]
        }'
    ;;

  body_hash)
    # Prints the hash of the body of get_pr output read from a file (- = stdin).
    [[ $# -eq 1 ]] || die "usage: github.sh body_hash <get_pr-json-file|->"
    body="$(jq -j '.body' "$1")" || die "not valid get_pr JSON: $1"
    jq -n --arg h "$(body_hash "$body")" '$h'
    ;;

  issue_body_hash)
    # Prints the issue-review body hash of issue <N> from list_issues output
    # (file or - = stdin). Same hash definition as body_hash (one definition,
    # reused, never re-implemented): line endings normalized, trailing
    # whitespace removed, first 12 hex chars of the sha256 of the issue body.
    [[ $# -eq 2 ]] || die "usage: github.sh issue_body_hash <list_issues-json-file|-> <issue-number>"
    [[ "$2" =~ ^[1-9][0-9]*$ ]] || die "not a positive integer: $2"
    # Buffer stdin once: the hash needs the JSON twice (existence check + body
    # extraction), and a pipe is consumed by the first reader.
    src="$1"
    if [[ "$src" == "-" ]]; then
      src="$(mktemp)" || die "mktemp failed"
      trap 'rm -f "$src"' EXIT
      cat >"$src" || die "cannot read stdin"
    fi
    found="$(jq --argjson n "$2" '[.[] | select(.number == $n)] | length' "$src")" \
      || die "not valid list_issues JSON: $1"
    [[ "$found" -eq 1 ]] || die "issue $2 not found in list_issues JSON"
    body="$(jq -j --argjson n "$2" '[.[] | select(.number == $n)][0].body' "$src")"
    jq -n --arg h "$(body_hash "$body")" '$h'
    ;;

  issue_review)
    # Parses issue-review markers from comment_list output (file or - = stdin)
    # and prints the raw facts as one JSON array, chronological order preserved:
    #   [{"id":1,"author":"octocat","role":"gatekeeper",
    #     "body_hash":"3f9c1a7b2e4d","result":"validated","round":1}]
    # A marker only counts when it is the entire first line of the comment body
    # and matches the grammar exactly:
    #   <!-- devloops:issue-review role=gatekeeper|worker body=<12-hex> result=validated|accepted|followup round=<positive-int> -->
    # Quoted, indented, fenced, or malformed markers are ignored. Author
    # validity (gatekeeper_user / the running worker account) and body-hash
    # validity (current issue body hash) are judged by the callers, like verdict
    # markers; this helper reports facts only.
    [[ $# -eq 1 ]] || die "usage: github.sh issue_review <comment_list-json-file|->"
    jq -c '[.[] | . as $c
        | (($c.body // "") | gsub("\r\n"; "\n") | split("\n") | .[0]) as $first
        | ($first | capture("^(<!-- devloops:issue-review role=(?<role>gatekeeper|worker) body=(?<body_hash>[0-9a-f]{12}) result=(?<result>validated|accepted|followup) round=(?<round>[1-9][0-9]*) -->)$") // empty)
        | {id: $c.id, author: ($c.author // ""), role: .role, body_hash: .body_hash,
           result: .result, round: (.round | tonumber)}]' "$1"
    ;;

  create_issue)
    [[ $# -eq 2 ]] || die "usage: github.sh create_issue <title> <body-file>"
    title="$1"
    body_file="$2"
    [[ -n "$title" ]] || die "empty issue title"
    [[ -f "$body_file" && -r "$body_file" ]] || die "body file not readable: $body_file"
    url="$(gh issue create --repo "$REPO" --title "$title" --body-file "$body_file")"
    number="${url##*/}"
    [[ "$number" =~ ^[0-9]+$ ]] || die "unexpected issue url from gh: $url"
    jq -n --arg url "$url" --argjson number "$number" '{number: $number, url: $url}'
    ;;

  update_issue)
    [[ $# -eq 2 ]] || die "usage: github.sh update_issue <issue> <body-file>"
    issue="$1"
    need_int "$issue"
    body_file="$2"
    [[ -f "$body_file" && -r "$body_file" ]] || die "body file not readable: $body_file"
    # Replaces the issue body (used by pm-loop when answering request-followup:
    # the body edit changes the body hash and invalidates earlier issue-review markers).
    gh issue edit "$issue" --repo "$REPO" --body-file "$body_file" >/dev/null
    jq -n --argjson issue "$issue" '{ok: true, issue: $issue}'
    ;;

  create_pr)
    [[ $# -eq 4 ]] || die "usage: github.sh create_pr <base> <head> <title> <body-file>"
    base="$1"
    head="$2"
    title="$3"
    body_file="$4"
    [[ -f "$body_file" && -r "$body_file" ]] || die "body file not readable: $body_file"
    url="$(gh pr create --repo "$REPO" --base "$base" --head "$head" --title "$title" --body-file "$body_file")"
    number="${url##*/}"
    [[ "$number" =~ ^[0-9]+$ ]] || die "unexpected pr url from gh: $url"
    jq -n --arg url "$url" --argjson number "$number" '{number: $number, url: $url}'
    ;;

  update_pr)
    [[ $# -eq 2 ]] || die "usage: github.sh update_pr <pr> <body-file>"
    pr="$1"
    need_int "$pr"
    body_file="$2"
    [[ -f "$body_file" && -r "$body_file" ]] || die "body file not readable: $body_file"
    gh pr edit "$pr" --repo "$REPO" --body-file "$body_file" >/dev/null
    jq -n --argjson pr "$pr" '{ok: true, pr: $pr}'
    ;;

  retarget_pr)
    [[ $# -eq 2 ]] || die "usage: github.sh retarget_pr <pr> <new-base>"
    pr="$1"
    need_int "$pr"
    new_base="$2"
    [[ -n "$new_base" ]] || die "empty new base"
    # Changes the base branch of PR <pr>. Used to promote a stacked PR (base
    # devloops/issue-*) to the CWD base branch after its parent PR merged.
    gh pr edit "$pr" --repo "$REPO" --base "$new_base" >/dev/null
    jq -n --argjson pr "$pr" --arg base "$new_base" '{ok: true, pr: $pr, base: $base}'
    ;;

  label_add)
    [[ $# -eq 2 ]] || die "usage: github.sh label_add <target> <label>"
    target="$1"
    need_int "$target"
    label="$2"
    # REST issues API works for both issues and PRs.
    gh api -X POST "repos/$REPO/issues/$target/labels" -f "labels[]=$label" >/dev/null
    jq -n --argjson target "$target" --arg label "$label" '{ok: true, target: $target, label: $label}'
    ;;

  ensure_labels)
    [[ $# -eq 0 ]] || die "usage: github.sh ensure_labels"
    # Idempotent: create or update the labels devloops uses (see README / design.md):
    # the four core labels plus the six V2.5 draft-issue lifecycle labels
    # (designs/v2.5/design.md section 4.2, used by pm-loop and adversarial
    # draft-issue verification in worker/gatekeeper).
    devloops_labels=(
      approved
      blocked:human
      gatekeeper:approved
      gatekeeper:changes-requested
      draft
      validated
      accepted
      request-followup
      pm:done
      audit:blocker
    )
    for label in "${devloops_labels[@]}"; do
      gh label create "$label" --repo "$REPO" --force >/dev/null
    done
    jq -n --argjson labels "$(printf '%s\n' "${devloops_labels[@]}" | jq -R . | jq -s 'sort')" \
      '{ok: true, labels: $labels}'
    ;;

  label_remove)
    [[ $# -eq 2 ]] || die "usage: github.sh label_remove <target> <label>"
    target="$1"
    need_int "$target"
    label="$2"
    encoded="$(jq -rn --arg l "$label" '$l | @uri')"
    # Idempotent: ignore 404 when the label is not on the target.
    if ! err="$(gh api -X DELETE "repos/$REPO/issues/$target/labels/$encoded" 2>&1 >/dev/null)"; then
      if [[ "$err" != *"404"* && "$err" != *"Not Found"* && "$err" != *"Label does not exist"* ]]; then
        die "label_remove failed: $err"
      fi
    fi
    jq -n --argjson target "$target" --arg label "$label" '{ok: true, target: $target, label: $label}'
    ;;

  comment_add)
    [[ $# -eq 2 ]] || die "usage: github.sh comment_add <target> <body-file>"
    target="$1"
    need_int "$target"
    body_file="$2"
    [[ -f "$body_file" && -r "$body_file" ]] || die "body file not readable: $body_file"
    # -F body=@file reads the file verbatim so markdown, backticks, and newlines
    # are not expanded by the shell (unlike -f body="$body").
    url="$(gh api -X POST "repos/$REPO/issues/$target/comments" -F "body=@${body_file}" --jq '.html_url')"
    jq -n --argjson target "$target" --arg url "$url" '{ok: true, target: $target, url: $url}'
    ;;

  comment_list)
    [[ $# -eq 1 ]] || die "usage: github.sh comment_list <target>"
    target="$1"
    need_int "$target"
    gh api --paginate "repos/$REPO/issues/$target/comments?per_page=100" --jq '.[]' \
      | jq -s '[.[] | {id, author: (.user.login // ""), body, created_at}]'
    ;;

  ci_status)
    [[ $# -eq 1 ]] || die "usage: github.sh ci_status <sha>"
    sha="$1"
    status_json="$(gh api "repos/$REPO/commits/$sha/status")"
    checks_json="$(gh api --paginate "repos/$REPO/commits/$sha/check-runs?per_page=100" --jq '.check_runs[]' | jq -s '{check_runs: .}')"
    result="$(jq -n --argjson st "$status_json" --argjson ch "$checks_json" '
      ($ch.check_runs // []) as $raw |
      # Drop check suites where every run is skipped (empty/label-triggered runs),
      # then keep only the latest run per check name so a passed re-run overrides an older failure.
      (
        ($raw | map(select(.check_suite.id != null)) | group_by(.check_suite.id)
          | map(select(all(.status == "completed" and .conclusion == "skipped") | not)) | add // [])
        + ($raw | map(select(.check_suite.id == null and ((.status == "completed" and .conclusion == "skipped") | not))))
      ) | group_by(.name // "") | map(max_by([(.started_at // ""), (.id // 0)])) as $runs |
      ($runs | any(.conclusion == "failure" or .conclusion == "timed_out" or .conclusion == "cancelled" or .conclusion == "action_required" or .conclusion == "startup_failure" or .conclusion == "stale")) as $run_fail |
      ($st.state == "failure" or $st.state == "error") as $st_fail |
      ($runs | any(.status != "completed")) as $run_pending |
      (($st.total_count // 0) > 0 and $st.state == "pending") as $st_pending |
      (($runs | length) + ($st.total_count // 0)) as $total |
      if $total == 0 then "none"
      elif ($run_fail or $st_fail) then "fail"
      elif ($run_pending or $st_pending) then "pending"
      else "pass"
      end
    ')"
    # Raw facts only: "none" = no checks and no statuses at all. Whether CI should run on
    # pull requests is decided by the gatekeeper and the worker from the workflow files.
    printf '%s\n' "$result"
    ;;

  close_issue)
    [[ $# -ge 1 && $# -le 2 ]] || die "usage: github.sh close_issue <issue> [comment]"
    issue="$1"
    need_int "$issue"
    comment="${2:-}"
    if [[ -n "$comment" ]]; then
      gh issue close "$issue" --repo "$REPO" --reason completed --comment "$comment" >/dev/null
    else
      gh issue close "$issue" --repo "$REPO" --reason completed >/dev/null
    fi
    jq -n --argjson issue "$issue" '{ok: true, issue: $issue}'
    ;;

  merge)
    [[ $# -eq 2 ]] || die "usage: github.sh merge <pr> <expect_head>"
    pr="$1"
    need_int "$pr"
    expect_head="$2"
    method="$(read_config merge_method merge)"
    case "$method" in
      merge|squash|rebase) ;;
      *) die "invalid merge_method: $method (merge|squash|rebase)" ;;
    esac
    # Exit 3 = head moved (not an error: try again on a later tick). Exit 1 = any other failure.
    pr_meta="$(gh pr view "$pr" --repo "$REPO" --json headRefOid,baseRefName,body)"
    current="$(jq -r '.headRefOid // ""' <<<"$pr_meta")"
    pr_base="$(jq -r '.baseRefName // ""' <<<"$pr_meta")"
    pr_body="$(jq -r '.body // ""' <<<"$pr_meta")"
    if [[ "$current" != "$expect_head" ]]; then
      printf 'forge/github: head moved: expected %s, now %s\n' "$expect_head" "$current" >&2
      exit 3
    fi
    if ! err="$(gh pr merge "$pr" --repo "$REPO" "--$method" --match-head-commit "$expect_head" 2>&1 >/dev/null)"; then
      current="$(gh pr view "$pr" --repo "$REPO" --json headRefOid --jq .headRefOid 2>/dev/null || true)"
      if [[ -n "$current" && "$current" != "$expect_head" ]]; then
        printf 'forge/github: head moved: expected %s, now %s\n' "$expect_head" "$current" >&2
        exit 3
      fi
      die "merge failed: $err"
    fi
    # GitHub only auto-closes `Closes #N` when a PR merges into the repository's default
    # branch. For non-default base branches (e.g. `dev/0.2.0`), close linked issues
    # explicitly (best-effort: the PR is already merged, so a close failure only warns).
    closed_json="[]"
    closing_nums="$(closing_issues_from_body "$pr_body" "$pr")"
    if [[ -n "$closing_nums" && -n "$pr_base" ]]; then
      default_branch="$(gh api "repos/$REPO" --jq '.default_branch // ""' 2>/dev/null || true)"
      if [[ -n "$default_branch" && "$pr_base" != "$default_branch" ]]; then
        closed_list=()
        while IFS= read -r issue_num; do
          [[ -n "$issue_num" ]] || continue
          if gh issue close "$issue_num" --repo "$REPO" --reason completed \
              --comment "Closed by merged PR #$pr into \`$pr_base\`." >/dev/null 2>&1; then
            closed_list+=("$issue_num")
          else
            printf 'forge/github: warning: merged PR #%s into %s, but failed to close issue #%s\n' \
              "$pr" "$pr_base" "$issue_num" >&2
          fi
        done <<<"$closing_nums"
        if [[ ${#closed_list[@]} -gt 0 ]]; then
          closed_json="$(printf '%s\n' "${closed_list[@]}" | jq -s '.')"
        fi
      fi
    fi
    jq -n --argjson pr "$pr" --arg head_sha "$expect_head" --arg method "$method" \
      --argjson closed_issues "$closed_json" \
      '{ok: true, pr: $pr, head_sha: $head_sha, method: $method, closed_issues: $closed_issues}'
    ;;

  *)
    die "unknown subcommand: $subcmd"
    ;;
esac
