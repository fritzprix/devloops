#!/usr/bin/env bash
# Tests for skills/worker-loop/validate_pr_body.sh.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
VALIDATE="${REPO_ROOT}/skills/worker-loop/validate_pr_body.sh"
STUB_DIR="$(mktemp -d)"
WT="$(mktemp -d)"

cleanup() {
  rm -rf "$STUB_DIR" "$WT"
}
trap cleanup EXIT

# Fake worktree: src/app.rs with exactly 3 lines.
mkdir -p "$WT/src"
printf 'line1\nline2\nline3\n' >"$WT/src/app.rs"

failures=0

pass() {
  printf 'PASS: %s\n' "$1"
}

fail() {
  printf 'FAIL: %s\n' "$1" >&2
  failures=$((failures + 1))
}

RC=0
OUT=""
ERR=""

run_validate() {
  set +e
  OUT="$(bash "$VALIDATE" "$1" "$2" 2>"${STUB_DIR}/err.txt")"
  RC=$?
  ERR="$(cat "${STUB_DIR}/err.txt")"
  set -e
}

BODY="${STUB_DIR}/body.md"

# 1. valid body -> exit 0, {"ok": true} on stdout
cat >"$BODY" <<'EOF'
Closes #42

## Evidence

- src/app.rs:2
- src/app.rs:1-3

## Tests

$ bash tests/claim_test.sh
claim_test: ALL TESTS PASSED
EOF
run_validate "$BODY" "$WT"
if [[ "$RC" -eq 0 && "$OUT" == '{"ok": true}' ]]; then
  pass "valid body exits 0 with {\"ok\": true}"
else
  fail "valid body (rc=$RC, out=$OUT, err=$ERR)"
fi

# 2. missing body file -> non-zero, clear message
run_validate "${STUB_DIR}/missing.md" "$WT"
if [[ "$RC" -ne 0 && "$ERR" == *"not a readable regular file"* ]]; then
  pass "missing body file rejected"
else
  fail "missing body file (rc=$RC, err=$ERR)"
fi

# 3. directory as body file -> non-zero
run_validate "$WT" "$WT"
if [[ "$RC" -ne 0 && "$ERR" == *"not a readable regular file"* ]]; then
  pass "directory body argument rejected"
else
  fail "directory body argument (rc=$RC, err=$ERR)"
fi

# 4. empty body file -> non-zero, "empty" message
: >"$BODY"
run_validate "$BODY" "$WT"
if [[ "$RC" -ne 0 && "$ERR" == *"empty"* ]]; then
  pass "empty body file rejected"
else
  fail "empty body file (rc=$RC, err=$ERR)"
fi

# 5. missing Closes #N -> non-zero, mentions Closes
cat >"$BODY" <<'EOF'
## Evidence

- src/app.rs:1

## Tests

- bash tests/claim_test.sh
EOF
run_validate "$BODY" "$WT"
if [[ "$RC" -ne 0 && "$ERR" == *"Closes"* ]]; then
  pass "missing Closes #N rejected"
else
  fail "missing Closes (rc=$RC, err=$ERR)"
fi

# 6. missing ## Evidence section -> non-zero
cat >"$BODY" <<'EOF'
Closes #42

## Tests

- bash tests/claim_test.sh
EOF
run_validate "$BODY" "$WT"
if [[ "$RC" -ne 0 && "$ERR" == *"missing '## Evidence' section"* ]]; then
  pass "missing ## Evidence rejected"
else
  fail "missing ## Evidence (rc=$RC, err=$ERR)"
fi

# 7. Evidence without any path:line reference -> non-zero
cat >"$BODY" <<'EOF'
Closes #42

## Evidence

- reviewed the parser wiring by hand

## Tests

- bash tests/claim_test.sh
EOF
run_validate "$BODY" "$WT"
if [[ "$RC" -ne 0 && "$ERR" == *"no path:line reference"* ]]; then
  pass "Evidence without path:line rejected"
else
  fail "Evidence without refs (rc=$RC, err=$ERR)"
fi

# 8. Evidence path not in worktree -> non-zero
cat >"$BODY" <<'EOF'
Closes #42

## Evidence

- src/nope.rs:1

## Tests

- bash tests/claim_test.sh
EOF
run_validate "$BODY" "$WT"
if [[ "$RC" -ne 0 && "$ERR" == *"not found in worktree"* ]]; then
  pass "nonexistent Evidence path rejected"
else
  fail "nonexistent Evidence path (rc=$RC, err=$ERR)"
fi

# 9. out-of-range start line -> non-zero
cat >"$BODY" <<'EOF'
Closes #42

## Evidence

- src/app.rs:99

## Tests

- bash tests/claim_test.sh
EOF
run_validate "$BODY" "$WT"
if [[ "$RC" -ne 0 && "$ERR" == *"out of range"* ]]; then
  pass "out-of-range start line rejected"
else
  fail "out-of-range start line (rc=$RC, err=$ERR)"
fi

# 10. out-of-range end of path:line-end -> non-zero
cat >"$BODY" <<'EOF'
Closes #42

## Evidence

- src/app.rs:2-9

## Tests

- bash tests/claim_test.sh
EOF
run_validate "$BODY" "$WT"
if [[ "$RC" -ne 0 && "$ERR" == *"line-end out of range"* ]]; then
  pass "out-of-range line-end rejected"
else
  fail "out-of-range line-end (rc=$RC, err=$ERR)"
fi

# 11. empty ## Tests section -> non-zero
cat >"$BODY" <<'EOF'
Closes #42

## Evidence

- src/app.rs:1

## Tests


EOF
run_validate "$BODY" "$WT"
if [[ "$RC" -ne 0 && "$ERR" == *"no content"* ]]; then
  pass "empty ## Tests rejected"
else
  fail "empty ## Tests (rc=$RC, err=$ERR)"
fi

# 12. missing ## Tests section -> non-zero
cat >"$BODY" <<'EOF'
Closes #42

## Evidence

- src/app.rs:1
EOF
run_validate "$BODY" "$WT"
if [[ "$RC" -ne 0 && "$ERR" == *"missing '## Tests' section"* ]]; then
  pass "missing ## Tests rejected"
else
  fail "missing ## Tests (rc=$RC, err=$ERR)"
fi

# 13. missing worktree dir -> non-zero
run_validate "$BODY" "${STUB_DIR}/no-such-dir"
if [[ "$RC" -ne 0 && "$ERR" == *"not a directory"* ]]; then
  pass "missing worktree dir rejected"
else
  fail "missing worktree dir (rc=$RC, err=$ERR)"
fi

# 14. multiple failures are all reported
cat >"$BODY" <<'EOF'
## Evidence

- src/app.rs:1

## Tests

   
EOF
run_validate "$BODY" "$WT"
if [[ "$RC" -ne 0 && "$ERR" == *"Closes"* && "$ERR" == *"no content"* ]]; then
  pass "all failure reasons reported together"
else
  fail "multi-failure reporting (rc=$RC, err=$ERR)"
fi

# 15. wrong argument count -> exit 2 (usage)
set +e
bash "$VALIDATE" "$BODY" >"${STUB_DIR}/err.txt" 2>&1
usage_rc=$?
set -e
if [[ "$usage_rc" -eq 2 ]]; then
  pass "usage error exits 2"
else
  fail "usage error (rc=$usage_rc)"
fi

# 16. backtick-quoted and bullet-prefixed refs parse correctly
cat >"$BODY" <<'EOF'
Closes #42

## Evidence

- `src/app.rs:3` fixed here
- src/app.rs:1-2 unchanged

## Tests

```
$ bash tests/validate_pr_body_test.sh
validate_pr_body_test: ALL TESTS PASSED
```
EOF
run_validate "$BODY" "$WT"
if [[ "$RC" -eq 0 && "$OUT" == '{"ok": true}' ]]; then
  pass "backtick and fenced-block refs accepted"
else
  fail "backtick/fenced refs (rc=$RC, out=$OUT, err=$ERR)"
fi

# 17. --no-closes accepts a body without any closing keyword
cat >"$BODY" <<'EOF'
## Evidence

- src/app.rs:1

## Tests

- bash tests/validate_pr_body_test.sh
EOF
set +e
OUT="$(bash "$VALIDATE" --no-closes "$BODY" "$WT" 2>"${STUB_DIR}/err.txt")"
RC=$?
ERR="$(cat "${STUB_DIR}/err.txt")"
set -e
if [[ "$RC" -eq 0 && "$OUT" == '{"ok": true}' ]]; then
  pass "--no-closes accepts a body without a closing keyword"
else
  fail "--no-closes (rc=$RC, out=$OUT, err=$ERR)"
fi

# 18. --no-closes still enforces the Evidence and Tests sections
cat >"$BODY" <<'EOF'
just a body without any section
EOF
set +e
OUT="$(bash "$VALIDATE" --no-closes "$BODY" "$WT" 2>"${STUB_DIR}/err.txt")"
RC=$?
ERR="$(cat "${STUB_DIR}/err.txt")"
set -e
if [[ "$RC" -ne 0 && "$ERR" == *"missing '## Evidence' section"* && "$ERR" == *"missing '## Tests' section"* ]]; then
  pass "--no-closes still checks Evidence and Tests"
else
  fail "--no-closes section checks (rc=$RC, err=$ERR)"
fi

# 19. Fixes #<N> is accepted as a closing keyword
cat >"$BODY" <<'EOF'
Fixes #42

## Evidence

- src/app.rs:2

## Tests

- bash tests/validate_pr_body_test.sh
EOF
run_validate "$BODY" "$WT"
if [[ "$RC" -eq 0 && "$OUT" == '{"ok": true}' ]]; then
  pass "Fixes #<N> accepted"
else
  fail "Fixes (rc=$RC, out=$OUT, err=$ERR)"
fi

# 20. Resolves #<N> is accepted as a closing keyword
cat >"$BODY" <<'EOF'
Resolves #42

## Evidence

- src/app.rs:3

## Tests

- bash tests/validate_pr_body_test.sh
EOF
run_validate "$BODY" "$WT"
if [[ "$RC" -eq 0 && "$OUT" == '{"ok": true}' ]]; then
  pass "Resolves #<N> accepted"
else
  fail "Resolves (rc=$RC, out=$OUT, err=$ERR)"
fi

# 21. unknown option -> exit 2 (usage)
set +e
bash "$VALIDATE" --nope "$BODY" "$WT" >"${STUB_DIR}/err.txt" 2>&1
opt_rc=$?
set -e
if [[ "$opt_rc" -eq 2 ]]; then
  pass "unknown option exits 2"
else
  fail "unknown option (rc=$opt_rc)"
fi

if [[ "$failures" -gt 0 ]]; then
  printf 'validate_pr_body_test FAILED (%d failure(s))\n' "$failures" >&2
  exit 1
fi
printf 'validate_pr_body_test: ALL TESTS PASSED\n'