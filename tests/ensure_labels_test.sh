#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
GITHUB_SH="${REPO_ROOT}/skills/forge/github.sh"
STUB_DIR="$(mktemp -d)"
TMP_GIT="$(mktemp -d)"
GH_LOG="${STUB_DIR}/gh.log"
: >"$GH_LOG"

cleanup() {
  rm -rf "$STUB_DIR" "$TMP_GIT"
}
trap cleanup EXIT

cat >"${STUB_DIR}/gh" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
log="${GH_STUB_LOG:?}"
if [[ "$1" == "label" && "$2" == "create" ]]; then
  shift 2
  name="$1"
  shift
  repo=""
  force=0
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --repo)
        repo="$2"
        shift 2
        ;;
      --force)
        force=1
        shift
        ;;
      *)
        printf 'stub gh: unexpected arg: %s\n' "$1" >&2
        exit 1
        ;;
    esac
  done
  printf 'create|%s|%s|%s\n' "$name" "$repo" "$force" >>"$log"
  exit 0
fi
printf 'stub gh: unexpected invocation: %s\n' "$*" >&2
exit 1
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

export GH_STUB_LOG="$GH_LOG"
export PATH="${STUB_DIR}:${PATH}"

expected_sorted='["accepted","approved","audit:blocker","blocked:human","draft","gatekeeper:approved","gatekeeper:changes-requested","pm:done","request-followup","validated"]'

out="$(bash "$GITHUB_SH" ensure_labels)"
if [[ "$(jq -c . <<<"$out")" == "$(jq -c . <<<"{\"ok\": true, \"labels\": $expected_sorted}")" ]]; then
  pass "ensure_labels stdout JSON sorted"
else
  fail "ensure_labels stdout (got: $out)"
fi

mapfile -t log_lines <"$GH_LOG"
if [[ "${#log_lines[@]}" -eq 10 ]]; then
  pass "ensure_labels invokes gh label create ten times"
else
  fail "ensure_labels gh call count (got ${#log_lines[@]}, want 10)"
fi

for want in \
  'create|approved|test-owner/test-repo|1' \
  'create|blocked:human|test-owner/test-repo|1' \
  'create|gatekeeper:approved|test-owner/test-repo|1' \
  'create|gatekeeper:changes-requested|test-owner/test-repo|1' \
  'create|draft|test-owner/test-repo|1' \
  'create|validated|test-owner/test-repo|1' \
  'create|accepted|test-owner/test-repo|1' \
  'create|request-followup|test-owner/test-repo|1' \
  'create|pm:done|test-owner/test-repo|1' \
  'create|audit:blocker|test-owner/test-repo|1'
do
  found=0
  for line in "${log_lines[@]}"; do
    if [[ "$line" == "$want" ]]; then
      found=1
      break
    fi
  done
  if [[ "$found" -eq 1 ]]; then
    pass "gh label create: $want"
  else
    fail "missing gh invocation: $want"
  fi
done

set +e
usage_err="$(bash "$GITHUB_SH" ensure_labels extra 2>&1)"
usage_rc=$?
set -e
if [[ "$usage_rc" -ne 0 && "$usage_err" == *"usage: github.sh ensure_labels"* ]]; then
  pass "ensure_labels rejects extra arguments"
else
  fail "ensure_labels arity (rc=$usage_rc, err=$usage_err)"
fi

if [[ "$failures" -gt 0 ]]; then
  printf 'ensure_labels_test FAILED (%d failure(s))\n' "$failures" >&2
  exit 1
fi
printf 'ensure_labels_test: ALL TESTS PASSED\n'