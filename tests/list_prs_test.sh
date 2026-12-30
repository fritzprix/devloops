#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
GITHUB_SH="${REPO_ROOT}/skills/forge/github.sh"
STUB_DIR="$(mktemp -d)"
TMP_GIT="$(mktemp -d)"
GH_LOG="${STUB_DIR}/gh.log"
: >"$GH_LOG"
PRS="${STUB_DIR}/prs.json"

cleanup() {
  rm -rf "$STUB_DIR" "$TMP_GIT"
}
trap cleanup EXIT

cat >"${STUB_DIR}/gh" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
log="${GH_STUB_LOG:?}"
if [[ "$1" == "api" ]]; then
  printf 'api' >>"$log"
  paginate=0
  path=""
  for arg in "$@"; do
    printf '|%s' "$arg" >>"$log"
    [[ "$arg" == "--paginate" ]] && paginate=1
    if [[ "$arg" == repos/* ]]; then
      path="$arg"
    fi
  done
  printf '\n' >>"$log"
  if [[ "$path" != *"/pulls?"* && "$path" != *"/pulls" ]]; then
    printf 'stub gh: unexpected api path: %s\n' "$path" >&2
    exit 1
  fi
  state="$(printf '%s' "$path" | sed -n 's/.*[?&]state=\([^&]*\).*/\1/p')"
  base_enc="$(printf '%s' "$path" | sed -n 's/.*[?&]base=\([^&]*\).*/\1/p')"
  base=""
  if [[ -n "$base_enc" ]]; then
    base="$(python3 -c 'import urllib.parse,sys; print(urllib.parse.unquote(sys.argv[1]))' "$base_enc")"
  fi
  # GitHub lists newest first. Without --paginate only the first page (100) is kept.
  filtered="$(jq -c --arg s "$state" --arg b "$base" '
    [.[] | select(
      ($s == "" or $s == "all" or .state == $s or ($s == "closed" and .merged_at != null))
      and ($b == "" or .base.ref == $b)
    )] | sort_by(.number) | reverse
  ' "${GH_STUB_PRS:?}")"
  if [[ "$paginate" -eq 0 ]]; then
    filtered="$(jq -c '.[0:100]' <<<"$filtered")"
  fi
  jq -c '.[]' <<<"$filtered"
  exit 0
fi
printf 'stub gh: unexpected invocation: %s\n' "$*" >&2
exit 1
STUB
chmod +x "${STUB_DIR}/gh"

cat >"$PRS" <<'JSON'
[
  {"number": 3, "title": "Stacked C", "state": "open", "draft": false, "merged_at": null,
   "head": {"ref": "devloops/issue-2", "sha": "aaa"}, "base": {"ref": "devloops/issue-1"}, "labels": []},
  {"number": 1, "title": "Base A", "state": "open", "draft": false, "merged_at": null,
   "head": {"ref": "devloops/issue-1", "sha": "bbb"}, "base": {"ref": "main"}, "labels": [{"name": "approved"}]},
  {"number": 2, "title": "Other B", "state": "open", "draft": true, "merged_at": null,
   "head": {"ref": "fix/x", "sha": "ccc"}, "base": {"ref": "docs"}, "labels": []},
  {"number": 4, "title": "Merged D", "state": "closed", "draft": false, "merged_at": "2026-01-02T00:00:00Z",
   "head": {"ref": "devloops/issue-4", "sha": "ddd"}, "base": {"ref": "main"}, "labels": []}
]
JSON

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
export GH_STUB_PRS="$PRS"
export DEVLOOPS_GH_RETRY_DELAYS="0"
export PATH="${STUB_DIR}:${PATH}"

# --- exact base mode: REST base filter; output mapping is unchanged ---
: >"$GH_LOG"
out="$(bash "$GITHUB_SH" list_prs main)"
check "exact base lists only PRs of that base with the mapped schema" '.' \
  '[{"number": 1, "title": "Base A", "head": "devloops/issue-1", "head_sha": "bbb",
     "base": "main", "draft": false, "labels": ["approved"], "state": "open"}]' "$out"
line="$(head -1 "$GH_LOG")"
if [[ "$line" == *"api"* && "$line" == *"|--paginate|"* && "$line" == *"/pulls?"* && "$line" == *"state=open"* && "$line" == *"base=main"* ]]; then
  pass "exact base paginates REST pulls with state=open and base=main"
else
  fail "exact base gh call shape (got: $line)"
fi

# --- merged maps REST closed+merged_at to state merged ---
: >"$GH_LOG"
out="$(bash "$GITHUB_SH" list_prs main merged)"
check "merged lists only merged PRs of that base" '.' \
  '[{"number": 4, "title": "Merged D", "head": "devloops/issue-4", "head_sha": "ddd",
     "base": "main", "draft": false, "labels": [], "state": "merged"}]' "$out"

# --- prefix mode: no base query; client-side filter on the branch-name prefix ---
: >"$GH_LOG"
out="$(bash "$GITHUB_SH" list_prs 'devloops/issue-*' open)"
check "prefix mode keeps only PRs whose base starts with the prefix" '.' \
  '[{"number": 3, "title": "Stacked C", "head": "devloops/issue-2", "head_sha": "aaa",
     "base": "devloops/issue-1", "draft": false, "labels": [], "state": "open"}]' "$out"
line="$(head -1 "$GH_LOG")"
if [[ "$line" == *"api"* && "$line" == *"|--paginate|"* && "$line" != *"base="* ]]; then
  pass "prefix mode paginates all bases without a base query"
else
  fail "prefix mode gh call shape (got: $line)"
fi

# --- wildcard base: list_prs '*' open lists every open PR across all bases ---
: >"$GH_LOG"
out="$(bash "$GITHUB_SH" list_prs '*' open)"
check "wildcard base keeps the open PRs of every base" 'map(.number)' '[1, 2, 3]' "$out"
line="$(head -1 "$GH_LOG")"
if [[ "$line" == *"state=open"* && "$line" != *"base="* ]]; then
  pass "wildcard base paginates without a base query"
else
  fail "wildcard base gh call shape (got: $line)"
fi

# --- prefix mode with a merged state is passed through ---
: >"$GH_LOG"
out="$(bash "$GITHUB_SH" list_prs 'devloops/issue-*' merged)"
line="$(head -1 "$GH_LOG")"
if [[ "$line" == *"state=closed"* && "$line" != *"base="* ]]; then
  pass "prefix mode fetches closed pulls for merged without a base query"
else
  fail "prefix mode state passthrough (got: $line)"
fi

# --- more than 100 PRs: oldest items survive pagination ---
MANY="${STUB_DIR}/many.json"
jq -n '[range(1; 102) | {
  number: .,
  title: ("PR " + tostring),
  state: "closed",
  draft: false,
  merged_at: "2026-01-01T00:00:00Z",
  head: {ref: ("devloops/issue-" + tostring), sha: ("sha" + tostring)},
  base: {ref: "main"},
  labels: []
}]' >"$MANY"
export GH_STUB_PRS="$MANY"
: >"$GH_LOG"
out="$(bash "$GITHUB_SH" list_prs main merged)"
count="$(jq 'length' <<<"$out")"
oldest="$(jq '.[0].number' <<<"$out")"
newest="$(jq '.[-1].number' <<<"$out")"
if [[ "$count" -eq 101 && "$oldest" -eq 1 && "$newest" -eq 101 ]]; then
  pass "list_prs paginates past 100 and keeps the oldest merged PR"
else
  fail "list_prs pagination (count=$count oldest=$oldest newest=$newest)"
fi
line="$(head -1 "$GH_LOG")"
if [[ "$line" == *"|--paginate|"* ]]; then
  pass "list_prs uses --paginate for the multi-page listing"
else
  fail "list_prs missing --paginate (got: $line)"
fi
export GH_STUB_PRS="$PRS"

# --- invalid state is rejected before any gh call ---
set +e
err="$(bash "$GITHUB_SH" list_prs main bogus 2>&1)"
rc=$?
set -e
if [[ "$rc" -ne 0 && "$err" == *"invalid state"* ]]; then
  pass "list_prs rejects an invalid state"
else
  fail "list_prs invalid state (rc=$rc, err=$err)"
fi

# --- argument count ---
set +e
err="$(bash "$GITHUB_SH" list_prs 2>&1)"
rc=$?
set -e
if [[ "$rc" -ne 0 && "$err" == *"usage: github.sh list_prs"* ]]; then
  pass "list_prs rejects a missing base argument"
else
  fail "list_prs arity (rc=$rc, err=$err)"
fi

if [[ "$failures" -gt 0 ]]; then
  printf 'list_prs_test FAILED (%d failure(s))\n' "$failures" >&2
  exit 1
fi
printf 'list_prs_test: ALL TESTS PASSED\n'
