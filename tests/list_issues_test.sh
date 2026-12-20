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
mkdir -p "$PAGES"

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
# page1.json, page2.json, ... in $GH_STUB_PAGES (one JSON array per page).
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
pages_dir="${GH_STUB_PAGES:?}"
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

: >"$GH_LOG"
out="$(bash "$GITHUB_SH" list_issues approved)"
check "sorted by ascending number across pages" '. | map(.number)' '[2, 5, 9]' "$out"
check "blocked true when open blockers exist" '[.[] | select(.number == 5) | .blocked]' '[true]' "$out"
check "blocked false when no dependencies exist" '[.[] | select(.number == 9) | .blocked]' '[false]' "$out"
check "blocked false when dependencies are all closed" '[.[] | select(.number == 2) | .blocked]' '[false]' "$out"
check "pull request entries filtered out" '[.[] | select(.number == 77)] | length' '0' "$out"
check "every entry has the full schema" '[.[] | keys] | unique' '[["blocked", "body", "labels", "number", "title"]]' "$out"
check "labels stay label-name strings" '[.[] | .labels]' '[["approved"], ["approved"], ["approved"]]' "$out"

# --- Case 2: missing issue_dependencies_summary falls back to blocked false ---
rm -f "$PAGES"/page*.json
cat >"$PAGES/page1.json" <<'JSON'
[
  {"number": 3, "title": "No dependency summary", "body": "b3", "labels": []}
]
JSON
out="$(bash "$GITHUB_SH" list_issues approved)"
check "missing summary yields blocked false" '.' '[{"number": 3, "title": "No dependency summary", "body": "b3", "labels": [], "blocked": false}]' "$out"

# --- Case 3: no open issues yields an empty array ---
rm -f "$PAGES"/page*.json
echo '[]' >"$PAGES/page1.json"
out="$(bash "$GITHUB_SH" list_issues approved)"
check "empty issue list yields empty array" '.' '[]' "$out"

# --- Case 4: REST call shape: paginated endpoint, URL-encoded label ---
: >"$GH_LOG"
out="$(bash "$GITHUB_SH" list_issues 'my label')"
log_line="$(head -1 "$GH_LOG")"
want_log='api --paginate repos/test-owner/test-repo/issues?state=open&labels=my%20label&per_page=100 --jq .[]'
if [[ "$log_line" == "$want_log" ]]; then
  pass "gh api call uses paginated REST issues endpoint with encoded label"
else
  fail "gh api call shape (got: $log_line)"
fi

# --- Case 5: argument count ---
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
