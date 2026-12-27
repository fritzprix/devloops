#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
CLAIM_SH="${REPO_ROOT}/skills/worker-loop/claim.sh"

TMPDIR_TEST="$(mktemp -d)"
CLAIMS_ROOT="$TMPDIR_TEST/repo/.git/devloops/claims"
cleanup() {
  local pf hb
  # Leave no stray heartbeat processes behind on exit.
  for pf in "$CLAIMS_ROOT"/*/heartbeat.pid; do
    [[ -f "$pf" ]] || continue
    hb="$(cat "$pf" 2>/dev/null || true)"
    if [[ "$hb" =~ ^[0-9]+$ ]]; then
      kill "$hb" 2>/dev/null || true
    fi
  done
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

# 3. Refresh with right token -> ok, then release -> ok (and stderr next-item hint)
res_ref_ok="$(bash "$CLAIM_SH" refresh issue-1 "$winner_token")"
rel_err_file="$TMPDIR_TEST/rel_ok.err"
res_rel_ok="$(bash "$CLAIM_SH" release issue-1 "$winner_token" 2>"$rel_err_file")"
rel_err="$(cat "$rel_err_file")"
if [[ "$res_ref_ok" == "ok" && "$res_rel_ok" == "ok" && "$rel_err" == *"released issue-1"* && "$rel_err" == *"next valid work item"* ]]; then
  pass "refresh and release with valid token returns ok and emits next-item hint on stderr"
else
  fail "refresh/release with valid token (got refresh=$res_ref_ok release=$res_rel_ok stderr=$rel_err)"
fi

# 3b. Release with wrong/lost token does not emit next-item hint on stderr
rel_lost_err_file="$TMPDIR_TEST/rel_lost.err"
res_rel_lost="$(bash "$CLAIM_SH" release issue-1 "$winner_token" 2>"$rel_lost_err_file")"
rel_lost_err="$(cat "$rel_lost_err_file")"
if [[ "$res_rel_lost" == "lost" && -z "$rel_lost_err" ]]; then
  pass "lost release returns lost with no stderr hint"
else
  fail "lost release stderr check (got release=$res_rel_lost stderr=$rel_lost_err)"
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
  bash "$CLAIM_SH" release issue-1 "$second_token" >/dev/null 2>&1
fi

# 5. Expired lock takeover (heartbeat disabled via DEVLOOPS_CLAIM_HEARTBEAT_MAX_SEC=0:
# simulates a claim whose host process is gone, so nothing renews the lock)
res_exp1="$(DEVLOOPS_CLAIM_TTL_SEC=1 DEVLOOPS_CLAIM_HEARTBEAT_MAX_SEC=0 bash "$CLAIM_SH" claim pr-42)"
if [[ "$res_exp1" =~ ^ok\ ([a-f0-9]+)$ ]]; then
  old_token="${BASH_REMATCH[1]}"
else
  old_token=""
  fail "initial claim for expiry test failed (got: $res_exp1)"
fi

sleep 2

res_exp2="$(DEVLOOPS_CLAIM_TTL_SEC=1 DEVLOOPS_CLAIM_HEARTBEAT_MAX_SEC=0 bash "$CLAIM_SH" claim pr-42)"
if [[ "$res_exp2" =~ ^ok\ ([a-f0-9]+)$ ]]; then
  new_token="${BASH_REMATCH[1]}"
  old_ref="$(DEVLOOPS_CLAIM_TTL_SEC=1 bash "$CLAIM_SH" refresh pr-42 "$old_token")"
  old_rel="$(DEVLOOPS_CLAIM_TTL_SEC=1 bash "$CLAIM_SH" release pr-42 "$old_token")"
  if [[ "$new_token" != "$old_token" && "$old_ref" == "lost" && "$old_rel" == "lost" ]]; then
    pass "expired lock takeover succeeds and old token is lost"
  else
    fail "expired lock takeover state mismatch (old_ref=$old_ref old_rel=$old_rel)"
  fi
  bash "$CLAIM_SH" release pr-42 "$new_token" >/dev/null 2>&1
else
  fail "expired lock takeover failed (got: $res_exp2)"
fi

# 6. Heartbeat keeps a held claim alive past the TTL (second worker gets busy)
res_hb1="$(DEVLOOPS_CLAIM_TTL_SEC=3 bash "$CLAIM_SH" claim hb-alive)"
if [[ "$res_hb1" =~ ^ok\ ([a-f0-9]+)$ ]]; then
  hb1_token="${BASH_REMATCH[1]}"
  hb1_pid="$(cat "$CLAIMS_ROOT/hb-alive/heartbeat.pid" 2>/dev/null || true)"
  sleep 5
  res_hb2="$(DEVLOOPS_CLAIM_TTL_SEC=3 bash "$CLAIM_SH" claim hb-alive)"
  hb1_state=dead
  if [[ -n "$hb1_pid" ]] && kill -0 "$hb1_pid" 2>/dev/null; then
    hb1_state=alive
  fi
  bash "$CLAIM_SH" release hb-alive "$hb1_token" >/dev/null 2>&1
  if [[ "$res_hb2" == "busy" && "$hb1_state" == "alive" ]]; then
    pass "heartbeat keeps claim alive past TTL (second claim busy, heartbeat alive)"
  else
    fail "heartbeat alive (second=$res_hb2 heartbeat=$hb1_state)"
  fi
else
  fail "heartbeat alive: initial claim failed (got: $res_hb1)"
fi

# 7. Release stops the heartbeat process and frees the claim
res_hb3="$(DEVLOOPS_CLAIM_TTL_SEC=3 bash "$CLAIM_SH" claim hb-release)"
if [[ "$res_hb3" =~ ^ok\ ([a-f0-9]+)$ ]]; then
  hb3_token="${BASH_REMATCH[1]}"
  hb3_pid="$(cat "$CLAIMS_ROOT/hb-release/heartbeat.pid" 2>/dev/null || true)"
  res_hb4="$(bash "$CLAIM_SH" release hb-release "$hb3_token" 2>/dev/null)"
  hb3_dead=no
  for _ in 1 2 3 4; do
    if [[ -z "$hb3_pid" ]] || ! kill -0 "$hb3_pid" 2>/dev/null; then
      hb3_dead=yes
      break
    fi
    sleep 0.5
  done
  res_hb5="$(DEVLOOPS_CLAIM_TTL_SEC=3 DEVLOOPS_CLAIM_HEARTBEAT_MAX_SEC=0 bash "$CLAIM_SH" claim hb-release)"
  if [[ "$res_hb4" == "ok" && "$hb3_dead" == "yes" && "$res_hb5" =~ ^ok\ ([a-f0-9]+)$ ]]; then
    hb3_new="${BASH_REMATCH[1]}"
    bash "$CLAIM_SH" release hb-release "$hb3_new" >/dev/null 2>&1
    pass "release stops the heartbeat process and frees the claim"
  else
    fail "release stops heartbeat (release=$res_hb4 heartbeat_dead=$hb3_dead reclaim=$res_hb5)"
  fi
else
  fail "release stops heartbeat: initial claim failed (got: $res_hb3)"
fi

# 8. Heartbeat stops at the max lifetime ceiling; takeover works after TTL
res_hb6="$(DEVLOOPS_CLAIM_TTL_SEC=2 DEVLOOPS_CLAIM_HEARTBEAT_MAX_SEC=2 bash "$CLAIM_SH" claim hb-max)"
if [[ "$res_hb6" =~ ^ok\ ([a-f0-9]+)$ ]]; then
  hb6_token="${BASH_REMATCH[1]}"
  hb6_pid="$(cat "$CLAIMS_ROOT/hb-max/heartbeat.pid" 2>/dev/null || true)"
  sleep 6
  hb6_dead=no
  for _ in 1 2 3 4 5 6; do
    if [[ -z "$hb6_pid" ]] || ! kill -0 "$hb6_pid" 2>/dev/null; then
      hb6_dead=yes
      break
    fi
    sleep 0.5
  done
  res_hb7="$(DEVLOOPS_CLAIM_TTL_SEC=2 DEVLOOPS_CLAIM_HEARTBEAT_MAX_SEC=0 bash "$CLAIM_SH" claim hb-max)"
  if [[ "$hb6_dead" == "yes" && "$res_hb7" =~ ^ok\ ([a-f0-9]+)$ && "${BASH_REMATCH[1]}" != "$hb6_token" ]]; then
    hb7_new="${BASH_REMATCH[1]}"
    old_ref="$(bash "$CLAIM_SH" refresh hb-max "$hb6_token")"
    bash "$CLAIM_SH" release hb-max "$hb7_new" >/dev/null 2>&1
    if [[ "$old_ref" == "lost" ]]; then
      pass "heartbeat max lifetime ceiling stops it; takeover after TTL works"
    else
      fail "heartbeat max lifetime: old token still valid (old_ref=$old_ref)"
    fi
  else
    fail "heartbeat max lifetime (dead=$hb6_dead takeover=$res_hb7)"
  fi
else
  fail "heartbeat max lifetime: initial claim failed (got: $res_hb6)"
fi

# 9. Heartbeat stops when the watched process exits; takeover works after TTL.
# The claim runs inside `bash -s`, which exits right after the claim completes,
# so the watched ancestor dies while the test script keeps running.
res_hb8="$(printf 'bash %q claim hb-watch\n' "$CLAIM_SH" | DEVLOOPS_CLAIM_TTL_SEC=2 bash -s)"
if [[ "$res_hb8" =~ ^ok\ ([a-f0-9]+)$ ]]; then
  hb8_token="${BASH_REMATCH[1]}"
  hb8_pid="$(cat "$CLAIMS_ROOT/hb-watch/heartbeat.pid" 2>/dev/null || true)"
  sleep 5
  hb8_dead=no
  for _ in 1 2 3 4 5 6; do
    if [[ -z "$hb8_pid" ]] || ! kill -0 "$hb8_pid" 2>/dev/null; then
      hb8_dead=yes
      break
    fi
    sleep 0.5
  done
  res_hb9="$(DEVLOOPS_CLAIM_TTL_SEC=2 DEVLOOPS_CLAIM_HEARTBEAT_MAX_SEC=0 bash "$CLAIM_SH" claim hb-watch)"
  if [[ "$hb8_dead" == "yes" && "$res_hb9" =~ ^ok\ ([a-f0-9]+)$ && "${BASH_REMATCH[1]}" != "$hb8_token" ]]; then
    hb9_new="${BASH_REMATCH[1]}"
    old_ref="$(bash "$CLAIM_SH" refresh hb-watch "$hb8_token")"
    bash "$CLAIM_SH" release hb-watch "$hb9_new" >/dev/null 2>&1
    if [[ "$old_ref" == "lost" ]]; then
      pass "heartbeat stops when the watched process exits; takeover after TTL works"
    else
      fail "heartbeat watch-exit: old token still valid (old_ref=$old_ref)"
    fi
  else
    fail "heartbeat watch-exit (dead=$hb8_dead takeover=$res_hb9)"
  fi
else
  fail "heartbeat watch-exit: claim via bash -s failed (got: $res_hb8)"
fi

# 10. git-ref stub exits non-zero with 'not implemented'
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
