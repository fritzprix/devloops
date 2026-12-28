#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
GITHUB_SH="${REPO_ROOT}/skills/forge/github.sh"
STUB_DIR="$(mktemp -d)"
TMP_GIT="$(mktemp -d)"
GH_LOG="${STUB_DIR}/gh.log"
BODY_CAPTURE="${STUB_DIR}/posted-body"
: >"$GH_LOG"
: >"$BODY_CAPTURE"

cleanup() {
  rm -rf "$STUB_DIR" "$TMP_GIT"
}
trap cleanup EXIT

cat >"${STUB_DIR}/gh" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
log="${GH_STUB_LOG:?}"
capture="${GH_STUB_BODY_CAPTURE:?}"
if [[ "$1" == "api" ]]; then
  printf 'api' >>"$log"
  body_file=""
  prev=""
  for arg in "$@"; do
    printf '|%s' "$arg" >>"$log"
    if [[ "$prev" == "-F" && "$arg" == body=@* ]]; then
      body_file="${arg#body=@}"
    fi
    prev="$arg"
  done
  printf '\n' >>"$log"
  if [[ -n "$body_file" ]]; then
    cat "$body_file" >"$capture"
  fi
  printf 'https://github.com/test-owner/test-repo/issues/12#issuecomment-99\n'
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
export GH_STUB_BODY_CAPTURE="$BODY_CAPTURE"
export DEVLOOPS_GH_RETRY_DELAYS="0"
export PATH="${STUB_DIR}:${PATH}"

BODY_FILE="${STUB_DIR}/comment-body.md"
# Backticks, a slash, and a newline: the old -f body="$body" path lost these.
printf 'Fix `resolve_new_folder_name` and `/`.\nSecond line stays.\n' >"$BODY_FILE"

out="$(bash "$GITHUB_SH" comment_add 12 "$BODY_FILE")"
if [[ "$(jq -c . <<<"$out")" == "$(jq -c . <<<"{\"ok\": true, \"target\": 12, \"url\": \"https://github.com/test-owner/test-repo/issues/12#issuecomment-99\"}")" ]]; then
  pass "comment_add stdout JSON includes target and url"
else
  fail "comment_add stdout (got: $out)"
fi

mapfile -t log_lines <"$GH_LOG"
if [[ "${#log_lines[@]}" -eq 1 && "${log_lines[0]}" == api* ]]; then
  pass "comment_add invokes gh api once"
else
  fail "comment_add gh call count (got ${#log_lines[@]}, want 1)"
fi

line="${log_lines[0]:-}"
if [[ "$line" == *"|-F|body=@${BODY_FILE}"* || "$line" == *"|-F|body=@${BODY_FILE}" ]]; then
  pass "comment_add passes -F body=@<path>"
else
  fail "comment_add missing -F body=@<path> (log: $line)"
fi
if [[ "$line" != *"|-f|body="* ]]; then
  pass "comment_add does not pass inline -f body="
else
  fail "comment_add still passes inline -f body= (log: $line)"
fi

if cmp -s "$BODY_FILE" "$BODY_CAPTURE"; then
  pass "comment_add preserves backticks and newlines verbatim"
else
  fail "comment_add body mismatch (posted: $(cat "$BODY_CAPTURE"))"
fi

set +e
err="$(bash "$GITHUB_SH" comment_add 12 "${STUB_DIR}/missing-body.md" 2>&1)"
rc=$?
set -e
if [[ "$rc" -ne 0 && "$err" == *"body file not readable"* ]]; then
  pass "comment_add rejects a missing body file"
else
  fail "comment_add missing body file (rc=$rc, err=$err)"
fi

set +e
err_dir="$(bash "$GITHUB_SH" comment_add 12 "$STUB_DIR" 2>&1)"
rc_dir=$?
set -e
if [[ "$rc_dir" -ne 0 && "$err_dir" == *"body file not readable"* ]]; then
  pass "comment_add rejects a non-file body argument"
else
  fail "comment_add directory body argument (rc=$rc_dir, err=$err_dir)"
fi

set +e
err_inline="$(bash "$GITHUB_SH" comment_add 12 'literal comment text' 2>&1)"
rc_inline=$?
set -e
if [[ "$rc_inline" -ne 0 && "$err_inline" == *"body file not readable"* ]]; then
  pass "comment_add rejects an inline body string"
else
  fail "comment_add inline body string (rc=$rc_inline, err=$err_inline)"
fi

mapfile -t log_lines_after <"$GH_LOG"
if [[ "${#log_lines_after[@]}" -eq 1 ]]; then
  pass "comment_add does not call gh when the body file is not readable"
else
  fail "comment_add gh call count after failures (got ${#log_lines_after[@]}, want 1)"
fi

if [[ "$failures" -gt 0 ]]; then
  printf 'comment_add_test FAILED (%d failure(s))\n' "$failures" >&2
  exit 1
fi
printf 'comment_add_test: ALL TESTS PASSED\n'
