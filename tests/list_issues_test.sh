#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
GITHUB_SH="${REPO_ROOT}/skills/forge/github.sh"
STUB_DIR="$(mktemp -d)"
TMP_GIT="$(mktemp -d)"
GH_LOG="${STUB_DIR}/gh.log"
: >"$GH_LOG"
PAGES="${STUB_DIR}/pages"
OPEN_PAGES="${STUB_DIR}/open_pages"
DEPS_DIR="${STUB_DIR}/deps"
mkdir -p "$PAGES" "$OPEN_PAGES" "$DEPS_DIR"

cleanup() {
  rm -rf "$STUB_DIR" "$TMP_GIT"
}
trap cleanup EXIT

cat >"${STUB_DIR}/gh" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
log="${GH_STUB_LOG:?}"
printf '%s\n' "$*" >>"$log"
if [[ "$1" != "api" ]]; then
  printf 'stub gh: unexpected invocation: %s\n' "$*" >&2
  exit 1
fi
shift
# Emulate `gh api --paginate <url> --jq <filter>`: the real gh applies --jq to each
# page and prints the filtered results as one concatenated stream. Fixture pages are
# page1.json, page2.json, ... in $GH_STUB_PAGES (labeled issues call) or
# $GH_STUB_OPEN_PAGES (repo-wide open issues call); one JSON array per page.
url=""
jq_filter="."
while [[ $# -gt 0 ]]; do
  case "$1" in
    --paginate)
      shift
      ;;
    --jq)
      jq_filter="$2"
      shift 2
      ;;
    *)
      if [[ -z "$url" ]]; then
        url="$1"
      fi
      shift
      ;;
  esac
done
case "$url" in
  repos/test-owner/test-repo/issues*) ;;
  *)
    printf 'stub gh: unexpected api url: %s\n' "$url" >&2
    exit 1
  esac
# The native dependencies call (issues/<n>/dependencies/blocked_by) serves the
# per-issue fixture $GH_STUB_DEPS/<n>.json; a missing file yields an empty
# stream (the endpoint returned no blockers).
if [[ "$url" =~ ^repos/test-owner/test-repo/issues/([0-9]+)/dependencies/blocked_by ]]; then
  dep_n="${BASH_REMATCH[1]}"
  if [[ -e "${GH_STUB_DEPS:?}/$dep_n.json" ]]; then
    jq -c "$jq_filter" "${GH_STUB_DEPS}/$dep_n.json"
  fi
  exit 0
fi
# The labeled call carries a labels= query parameter; the repo-wide open-issues call
# does not. Serve the matching fixture directory so tests can tell the two apart.
if [[ "$url" == *"labels="* ]]; then
  pages_dir="${GH_STUB_PAGES:?}"
else
  pages_dir="${GH_STUB_OPEN_PAGES:?}"
fi
for page in "$pages_dir"/page*.json; do
  [[ -e "$page" ]] || continue
  jq -c "$jq_filter" "$page"
done
STUB
chmod +x "${STUB_DIR}/gh"

git init -q "$TMP_GIT"
cd "$TMP_GIT"
git remote add origin https://github.com/test-owner/test-repo.git

failures=0

pass() {
  printf 'PASS: %s\n' "$1"
}

fail() {
  printf 'FAIL: %s\n' "$1" >&2
  failures=$(( failures + 1 ))
}

check() {
  # check <name> <jq-filter> <expected-json> <actual-json>
  local name="$1" filter="$2" want="$3" got="$4"
  if [[ "$(jq -cS "$filter" <<<"$got")" == "$(jq -cS . <<<"$want")" ]]; then
    pass "$name"
  else
    fail "$name (got: $(jq -cS "$filter" <<<"$got"), want: $(jq -cS . <<<"$want"))"
  fi
}

export GH_STUB_LOG="$GH_LOG"
export GH_STUB_PAGES="$PAGES"
export GH_STUB_OPEN_PAGES="$OPEN_PAGES"
export GH_STUB_DEPS="$DEPS_DIR"
export PATH="${STUB_DIR}:${PATH}"

# --- Case 1: blocked flag, pull-request filtering, sort across two pages ---
cat >"$PAGES/page1.json" <<'JSON'
[
  {"number": 9, "title": "No dependencies", "body": "b9", "labels": [{"name": "approved"}],
   "issue_dependencies_summary": {"blocked_by": 0, "blocking": 0, "total_blocked_by": 0, "total_blocking": 0}},
  {"number": 77, "title": "Pull request entry", "body": "b77", "labels": [{"name": "approved"}],
   "pull_request": {"url": "https://api.github.com/repos/test-owner/test-repo/pulls/77"},
   "issue_dependencies_summary": {"blocked_by": 1, "blocking": 0, "total_blocked_by": 1, "total_blocking": 0}},
  {"number": 5, "title": "Open blockers present", "body": "b5", "labels": [{"name": "approved"}],
   "issue_dependencies_summary": {"blocked_by": 1, "blocking": 0, "total_blocked_by": 2, "total_blocking": 0}}
]
JSON
cat >"$PAGES/page2.json" <<'JSON'
[
  {"number": 2, "title": "Only closed dependencies", "body": "b2", "labels": [{"name": "approved"}],
   "issue_dependencies_summary": {"blocked_by": 0, "blocking": 0, "total_blocked_by": 3, "total_blocking": 0}}
]
JSON

cat >"$DEPS_DIR/5.json" <<'JSON'
[
  {"number": 4, "state": "open"},
  {"number": 3, "state": "closed"}
]
JSON
: >"$GH_LOG"
out="$(bash "$GITHUB_SH" list_issues approved)"
check "sorted by ascending number across pages" '. | map(.number)' '[2, 5, 9]' "$out"
check "blocked true when open blockers exist" '[.[] | select(.number == 5) | .blocked]' '[true]' "$out"
check "blocked false when no dependencies exist" '[.[] | select(.number == 9) | .blocked]' '[false]' "$out"
check "blocked false when dependencies are all closed" '[.[] | select(.number == 2) | .blocked]' '[false]' "$out"
check "pull request entries filtered out" '[.[] | select(.number == 77)] | length' '0' "$out"
check "every entry has the full schema" '[.[] | keys] | unique' '[["blocked", "blocked_by", "body", "labels", "number", "title"]]' "$out"
check "labels stay label-name strings" '[.[] | .labels]' '[["approved"], ["approved"], ["approved"]]' "$out"
check "blocked_by lists open native blockers, closed excluded" '[.[] | select(.number == 5) | .blocked_by]' '[[4]]' "$out"
check "blocked_by empty when there are no blockers" '[.[] | select(.number == 2 or .number == 9) | .blocked_by]' '[[], []]' "$out"

# --- Case 2: missing issue_dependencies_summary falls back to blocked false ---
rm -f "$PAGES"/page*.json
cat >"$PAGES/page1.json" <<'JSON'
[
  {"number": 3, "title": "No dependency summary", "body": "b3", "labels": []}
]
JSON
out="$(bash "$GITHUB_SH" list_issues approved)"
check "missing summary yields blocked false" '.' '[{"number": 3, "title": "No dependency summary", "body": "b3", "labels": [], "blocked": false, "blocked_by": []}]' "$out"

# --- Case 3: no open issues yields an empty array ---
rm -f "$PAGES"/page*.json
echo '[]' >"$PAGES/page1.json"
out="$(bash "$GITHUB_SH" list_issues approved)"
check "empty issue list yields empty array" '.' '[]' "$out"

# --- Case 4: body Blocked-by lines resolve against open repo issues ---
rm -f "$PAGES"/page*.json "$OPEN_PAGES"/page*.json "$DEPS_DIR"/*.json
cat >"$PAGES/page1.json" <<'JSON'
[
  {"number": 20, "title": "Body ref to labeled open issue", "body": "Depends on work.\nBlocked-by: #21\n",
   "labels": [{"name": "approved"}]},
  {"number": 21, "title": "Labeled blocker", "body": "Blocker work.", "labels": [{"name": "approved"}]},
  {"number": 22, "title": "Body ref to unlabeled open issue", "body": "- Blocked by: #23",
   "labels": [{"name": "approved"}]},
  {"number": 24, "title": "Body ref to closed issue", "body": "Blocked-by: #25",
   "labels": [{"name": "approved"}]},
  {"number": 26, "title": "Self reference ignored", "body": "Blocked-by: #26",
   "labels": [{"name": "approved"}]},
  {"number": 27, "title": "Prose without numbers ignored", "body": "Blocked by the weather team\nBlocked-by: TBD",
   "labels": [{"name": "approved"}]},
  {"number": 28, "title": "Native blocker with body ref", "body": "Blocked-by: #29",
   "labels": [{"name": "approved"}],
   "issue_dependencies_summary": {"blocked_by": 1, "blocking": 0, "total_blocked_by": 1, "total_blocking": 0}},
  {"number": 30, "title": "No dependencies", "body": "Nothing to wait for.", "labels": [{"name": "approved"}]},
  {"number": 32, "title": "Body ref to open pull request", "body": "Blocked-by: #31",
   "labels": [{"name": "approved"}]}
]
JSON
cat >"$OPEN_PAGES/page1.json" <<'JSON'
[
  {"number": 20, "title": "Body ref to labeled open issue", "body": "...", "labels": [{"name": "approved"}]},
  {"number": 21, "title": "Labeled blocker", "body": "...", "labels": [{"name": "approved"}]},
  {"number": 23, "title": "Unlabeled open blocker", "body": "...", "labels": []},
  {"number": 31, "title": "Open pull request", "body": "...", "labels": [],
   "pull_request": {"url": "https://api.github.com/repos/test-owner/test-repo/pulls/31"}}
]
JSON
cat >"$DEPS_DIR/28.json" <<'JSON'
[
  {"number": 29, "state": "closed"}
]
JSON
: >"$GH_LOG"
out="$(bash "$GITHUB_SH" list_issues approved)"
check "blocked = native or open body Blocked-by ref (labeled, unlabeled, closed, self, prose, PR)" \
  'map({number, blocked})' \
  '[{"number": 20, "blocked": true},
    {"number": 21, "blocked": false},
    {"number": 22, "blocked": true},
    {"number": 24, "blocked": false},
    {"number": 26, "blocked": false},
    {"number": 27, "blocked": false},
    {"number": 28, "blocked": true},
    {"number": 30, "blocked": false},
    {"number": 32, "blocked": false}]' "$out"
check "blocked_by = open body refs; closed native entries excluded" 'map({number, blocked_by})' \
  '[{"number": 20, "blocked_by": [21]},
    {"number": 21, "blocked_by": []},
    {"number": 22, "blocked_by": [23]},
    {"number": 24, "blocked_by": []},
    {"number": 26, "blocked_by": []},
    {"number": 27, "blocked_by": []},
    {"number": 28, "blocked_by": []},
    {"number": 30, "blocked_by": []},
    {"number": 32, "blocked_by": []}]' "$out"
open_log_line="$(sed -n 2p "$GH_LOG")"
want_open_log='api --paginate repos/test-owner/test-repo/issues?state=open&per_page=100 --jq .[]'
if [[ "$open_log_line" == "$want_open_log" ]]; then
  pass "open-issues lookup uses the unfiltered paginated REST endpoint"
else
  fail "open-issues call shape (got: $open_log_line)"
fi
call_count="$(wc -l <"$GH_LOG")"
if [[ "$call_count" -eq 3 ]]; then
  pass "exactly three API calls when body refs and native deps need resolving"
else
  fail "expected 3 API calls, got $call_count"
fi

# --- Case 5: no extra open-issues call when no unblocked issue has body refs ---
rm -f "$PAGES"/page*.json "$OPEN_PAGES"/page*.json "$DEPS_DIR"/*.json
cat >"$PAGES/page1.json" <<'JSON'
[
  {"number": 40, "title": "Plain body", "body": "No dependency lines here", "labels": [{"name": "approved"}]},
  {"number": 41, "title": "Native blocked with body ref", "body": "Blocked-by: #42",
   "labels": [{"name": "approved"}],
   "issue_dependencies_summary": {"blocked_by": 1, "blocking": 0, "total_blocked_by": 1, "total_blocking": 0}}
]
JSON
: >"$GH_LOG"
cat >"$DEPS_DIR/41.json" <<'JSON'
[
  {"number": 42, "state": "open"}
]
JSON
out="$(bash "$GITHUB_SH" list_issues approved)"
check "native blocker stays blocked; plain issue not blocked" 'map({number, blocked})' \
  '[{"number": 40, "blocked": false}, {"number": 41, "blocked": true}]' "$out"
check "blocked_by from the native dependencies endpoint" 'map({number, blocked_by})' \
  '[{"number": 40, "blocked_by": []}, {"number": 41, "blocked_by": [42]}]' "$out"
call_count="$(wc -l <"$GH_LOG")"
if [[ "$call_count" -eq 2 ]]; then
  pass "labeled call plus one native deps call"
else
  fail "expected 2 API calls (labeled + native deps), got $call_count"
fi
if ! grep -q 'issues?state=open&per_page' "$GH_LOG"; then
  pass "repo-wide open-issues lookup skipped when no unblocked issue has body refs"
else
  fail "repo-wide open-issues lookup should be skipped (log: $(tr '\n' ';' <"$GH_LOG"))"
fi

# --- Case 6: REST call shape: paginated endpoint, URL-encoded label ---
rm -f "$PAGES"/page*.json "$OPEN_PAGES"/page*.json "$DEPS_DIR"/*.json
echo '[]' >"$PAGES/page1.json"
: >"$GH_LOG"
out="$(bash "$GITHUB_SH" list_issues 'my label')"
log_line="$(head -1 "$GH_LOG")"
want_log='api --paginate repos/test-owner/test-repo/issues?state=open&labels=my%20label&per_page=100 --jq .[]'
if [[ "$log_line" == "$want_log" ]]; then
  pass "gh api call uses paginated REST issues endpoint with encoded label"
else
  fail "gh api call shape (got: $log_line)"
fi

# --- Case 7: argument count ---
set +e
usage_err="$(bash "$GITHUB_SH" list_issues 2>&1)"
usage_rc=$?
set -e
if [[ "$usage_rc" -ne 0 && "$usage_err" == *"usage: github.sh list_issues"* ]]; then
  pass "list_issues rejects missing label argument"
else
  fail "list_issues arity (rc=$usage_rc, err=$usage_err)"
fi

if [[ "$failures" -gt 0 ]]; then
  printf 'list_issues_test FAILED (%d failure(s))\n' "$failures" >&2
  exit 1
fi
printf 'list_issues_test: ALL TESTS PASSED\n'
