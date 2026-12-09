#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
CLAIM_SH="${REPO_ROOT}/skills/worker-loop/claim.sh"

TMPDIR_TEST="$(mktemp -d)"
cleanup() {
  rm -rf "$TMPDIR_TEST"
}
trap cleanup EXIT

git init -q "$TMPDIR_TEST/repo"
cd "$TMPDIR_TEST/repo"

failures=0

pass() {
  printf 'PASS: %s\n' "$1"
}

fail() {
  printf 'FAIL: %s\n' "$1" >&2
  failures=$(( failures + 1 ))
}

# 1. N concurrent claims on the same target -> exactly one ok
N=16
outdir="$TMPDIR_TEST/concurrent"
mkdir -p "$outdir"
pids=()
for i in $(seq 1 "$N"); do
  (bash "$CLAIM_SH" claim issue-1 > "$outdir/$i.out") &
  pids+=("$!")
done
for pid in "${pids[@]}"; do
  wait "$pid"
done

ok_count=0
busy_count=0
other_count=0
winner_token=""
for i in $(seq 1 "$N"); do
  line="$(cat "$outdir/$i.out")"
  if [[ "$line" =~ ^ok\ ([a-f0-9]+)$ ]]; then
    ok_count=$(( ok_count + 1 ))
    winner_token="${BASH_REMATCH[1]}"
  elif [[ "$line" == "busy" ]]; then
    busy_count=$(( busy_count + 1 ))
  else
    other_count=$(( other_count + 1 ))
  fi
done

if [[ "$ok_count" -eq 1 && "$busy_count" -eq $(( N - 1 )) && "$other_count" -eq 0 ]]; then
  pass "concurrent claims ($N parallel -> 1 ok, $(( N - 1 )) busy)"
else
  fail "concurrent claims (expected 1 ok / $(( N - 1 )) busy, got ok=$ok_count busy=$busy_count other=$other_count)"
fi

# 2. Refresh and release with a wrong token -> lost
res_ref_wrong="$(bash "$CLAIM_SH" refresh issue-1 "wrong-token")"
res_rel_wrong="$(bash "$CLAIM_SH" release issue-1 "wrong-token")"
if [[ "$res_ref_wrong" == "lost" && "$res_rel_wrong" == "lost" ]]; then
  pass "refresh/release with wrong token returns lost"
else
  fail "refresh/release with wrong token (got refresh=$res_ref_wrong release=$res_rel_wrong)"
fi

# 3. Refresh with right token -> ok, then release -> ok
res_ref_ok="$(bash "$CLAIM_SH" refresh issue-1 "$winner_token")"
res_rel_ok="$(bash "$CLAIM_SH" release issue-1 "$winner_token")"
if [[ "$res_ref_ok" == "ok" && "$res_rel_ok" == "ok" ]]; then
  pass "refresh and release with valid token returns ok"
else
  fail "refresh/release with valid token (got refresh=$res_ref_ok release=$res_rel_ok)"
fi

# 4. Claim after release -> ok
res_after_rel="$(bash "$CLAIM_SH" claim issue-1)"
if [[ "$res_after_rel" =~ ^ok\ ([a-f0-9]+)$ ]]; then
  second_token="${BASH_REMATCH[1]}"
  pass "claim after release returns ok"
else
  second_token=""
  fail "claim after release (got: $res_after_rel)"
fi

# Release for clean state
if [[ -n "$second_token" ]]; then
  bash "$CLAIM_SH" release issue-1 "$second_token" >/dev/null
fi

# 5. Expired lock takeover
res_exp1="$(DEVLOOPS_CLAIM_TTL_SEC=1 bash "$CLAIM_SH" claim pr-42)"
if [[ "$res_exp1" =~ ^ok\ ([a-f0-9]+)$ ]]; then
  old_token="${BASH_REMATCH[1]}"
else
  old_token=""
  fail "initial claim for expiry test failed (got: $res_exp1)"
fi

sleep 2

res_exp2="$(DEVLOOPS_CLAIM_TTL_SEC=1 bash "$CLAIM_SH" claim pr-42)"
if [[ "$res_exp2" =~ ^ok\ ([a-f0-9]+)$ ]]; then
  new_token="${BASH_REMATCH[1]}"
  old_ref="$(DEVLOOPS_CLAIM_TTL_SEC=1 bash "$CLAIM_SH" refresh pr-42 "$old_token")"
  old_rel="$(DEVLOOPS_CLAIM_TTL_SEC=1 bash "$CLAIM_SH" release pr-42 "$old_token")"
  if [[ "$new_token" != "$old_token" && "$old_ref" == "lost" && "$old_rel" == "lost" ]]; then
    pass "expired lock takeover succeeds and old token is lost"
  else
    fail "expired lock takeover state mismatch (old_ref=$old_ref old_rel=$old_rel)"
  fi
  bash "$CLAIM_SH" release pr-42 "$new_token" >/dev/null
else
  fail "expired lock takeover failed (got: $res_exp2)"
fi

# 6. git-ref stub exits non-zero with 'not implemented'
printf 'claim: git-ref\n' > "$TMPDIR_TEST/repo/.devloops.yml"
set +e
stub_err="$(bash "$CLAIM_SH" claim issue-99 2>&1)"
stub_rc=$?
set -e
if [[ "$stub_rc" -ne 0 && "$stub_err" == *"not implemented"* ]]; then
  pass "git-ref backend stub fails with not implemented"
else
  fail "git-ref stub (rc=$stub_rc, err=$stub_err)"
fi

if [[ "$failures" -gt 0 ]]; then
  printf 'FAILED (%d failure(s))\n' "$failures" >&2
  exit 1
fi
printf 'ALL TESTS PASSED\n'
