#!/usr/bin/env python3
"""Tests for tick_gate logic."""
import io
import os
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from devloops_lib import lease_heartbeat
from devloops_lib import tick_gate
from devloops_lib import worker_slots
from devloops_lib import worker_state
from devloops_lib.worker_state import Owner


class TickGateTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp_dir = Path(self._tmp.name)
        self.slots = self.tmp_dir / "slots.json"
        self._loop_env = patch.dict(
            os.environ,
            {
                "DEVLOOPS_STATE_DIR": str(self.tmp_dir),
                tick_gate.loop_base.SKIP_SYNC_ENV: "1",
                # `--lock` starts a real heartbeat; keep leaked ones short.
                "DEVLOOPS_HEARTBEAT_SECONDS": "0.2",
                "DEVLOOPS_HEARTBEAT_MAX_SECONDS": "2",
            },
        )
        self._loop_env.start()
        self.addCleanup(self._loop_env.stop)
        self.addCleanup(self._release_all)
        for name in ("DEVLOOPS_WORKER", "DEVLOOPS_SESSION_ID", "CLAUDE_CODE_SESSION_ID", "DEVLOOPS_HOLDER_PID",
                     "DEVLOOPS_TOKEN", "DEVLOOPS_INHERITED_TOKEN"):
            os.environ.pop(name, None)
        no_processes = patch.object(tick_gate.worker_state, "_process_info_lookup", lambda pid: None)
        no_processes.start()
        self.addCleanup(no_processes.stop)
        no_items = patch.object(tick_gate.worker_next, "next_item", return_value=None)
        no_items.start()
        self.addCleanup(no_items.stop)

    def _release_all(self):
        try:
            workers = list(worker_slots.load_records())
        except worker_state.StateFileCorrupt:
            return  # the corrupt-file test leaves the record file broken on purpose
        for worker in workers:
            lease_heartbeat.stop(worker)
            worker_slots.force_release_lease(worker)

    def _run(self, *args):
        """Run tick_gate.main; return (exit code, stdout)."""
        buffer = io.StringIO()
        with redirect_stdout(buffer), redirect_stderr(buffer), \
             patch("sys.argv", ["tick_gate.py", *args]), \
             self.assertRaises(SystemExit) as cm:
            tick_gate.main()
        return cm.exception.code, buffer.getvalue()

    def _lock(self, *args):
        """--lock; return (exit code, worker, token)."""
        code, out = self._run("--lock", *args)
        token = next((line.split()[1] for line in out.splitlines() if line.startswith("TOKEN ")), None)
        worker = next((line.split()[1] for line in out.splitlines() if line.startswith("WORKER ")), None)
        return code, worker, token

    def test_corrupt_slots_json_is_never_overwritten_by_lock(self):
        # a corrupt existing record file must make --lock fail
        # hard, byte-identical, instead of silently rewriting it as {}.
        corrupt = '{"worker": {"token": "abc", broken'
        self.slots.write_text(corrupt, encoding="utf-8")
        buffer = io.StringIO()
        with redirect_stderr(buffer), \
             patch("sys.argv", ["tick_gate.py", "--lock"]), \
             self.assertRaises(SystemExit) as cm:
            tick_gate.main()
        self.assertEqual(cm.exception.code, tick_gate.EXIT_ERROR)
        self.assertIn("state file error", buffer.getvalue())
        self.assertEqual(self.slots.read_bytes(), corrupt.encode("utf-8"))

    def test_lease_acquire_and_release(self):
        # One record: acquiring writes the lease fields, and only the
        # token that acquired them may clear them.
        worker = worker_slots.acquire_slot(Owner("session:a", "session", os.getpid(), None, True), "t1")
        self.assertTrue(worker_slots.is_live(worker))
        self.assertFalse(worker_slots.release_lease(worker, "other"))
        self.assertTrue(worker_slots.is_live(worker))
        self.assertTrue(worker_slots.release_lease(worker, "t1"))
        self.assertEqual(worker_slots.load_records(), {})

    def test_lease_with_a_dead_pid_is_not_live(self):
        worker = worker_slots.acquire_slot(Owner("session:dead", "session", 9999999, None, True), "t1")
        self.assertFalse(worker_slots.is_live(worker))

    def test_lease_expires_after_ttl(self):
        self.assertEqual(worker_state.LEASE_TTL_SECONDS, 1800)
        worker = worker_slots.acquire_slot(Owner("anon:a", "anon"), "t1")
        records = worker_slots.load_records()
        records[worker]["renewedAt"] = time.time() - worker_state.LEASE_TTL_SECONDS - 10
        worker_state.atomic_write_json(self.slots, records)
        self.assertTrue(worker_state.lease_expired(records[worker]))
        self.assertFalse(worker_slots.is_live(worker))

    def _gate_with(self, item):
        return patch.object(tick_gate.worker_next, "next_item", return_value=item)

    def test_noop_only_when_there_is_no_next_item(self):
        with self._gate_with(None):
            code, out = self._run("--lock")
        self.assertEqual(code, tick_gate.EXIT_NOOP)
        self.assertIn("NOOP", out)
        self.assertEqual(worker_slots.load_records(), {})

    def test_actionable_pr_runs_every_time(self):
        # no idle memo. The same actionable PR wakes every tick.
        item = {"kind": "pr", "number": 7, "action": "fix-ci", "url": "u"}
        with self._gate_with(item):
            for _ in range(2):
                code, worker, token = self._lock()
                self.assertEqual(code, tick_gate.EXIT_RUN)
                self.assertEqual(
                    self._run("--worker", worker, "--token", token, "--unlock")[0],
                    tick_gate.EXIT_RUN,
                )

    def test_free_issue_runs_after_an_idle_tick(self):
        with self._gate_with({"kind": "issue", "number": 12, "ownerAnswer": None, "url": "u"}):
            code, worker, token = self._lock()
            self.assertEqual(code, tick_gate.EXIT_RUN)
            self.assertEqual(self._run("--worker", worker, "--token", token, "--unlock")[0], tick_gate.EXIT_RUN)
            code, out = self._run("--lock")
        self.assertEqual(code, tick_gate.EXIT_RUN)
        self.assertIn("issue #12", out)

    def test_current_work_runs_without_looking_for_items(self):
        # A crash-resumed slot carries `current` in its record: a tick
        # that inherits it runs without asking what is next.
        worker_slots.set_current("worker", {"ref": "issue:3", "branch": "b"})
        with self._gate_with(None) as found:
            code, worker, _ = self._lock()
        self.assertEqual(code, tick_gate.EXIT_RUN)
        self.assertEqual(worker, "worker")
        found.assert_not_called()

    def test_orphaned_work_gates_run_with_orphaned_lines(self):
        # A dead slot that left `current` work: a tick pinned elsewhere sees it
        # as `ORPHANED <slot> <ref>` and `worker_worktree.py takeover` resumes it.
        worker_state.atomic_write_json(self.slots, {"worker-2": {
            "token": "dead-token", "renewedAt": time.time() - 7300,
            "current": {"ref": "issue:9", "branch": "fix/9"},
        }})
        with self._gate_with(None):
            code, out = self._run("--lock", "--worker", "worker-3")
        self.assertEqual(code, tick_gate.EXIT_RUN)
        self.assertIn("ORPHANED worker-2 issue:9 branch=fix/9", out)

    def test_github_error_is_not_noop(self):
        with patch.object(tick_gate.worker_next, "next_item", side_effect=tick_gate.ForgeError("boom")):
            code, _ = self._run("--lock")
        self.assertEqual(code, tick_gate.EXIT_ERROR)
        self.assertEqual(worker_slots.load_records(), {})

    def _hold(self):
        """Take a lease as a running tick would; return (worker, token)."""
        with self._gate_with({"kind": "issue", "number": 1, "url": "u"}):
            _, worker, token = self._lock()
        return worker, token

    def test_unlock_releases_the_lease(self):
        worker, token = self._hold()
        self.assertTrue(worker_slots.is_live(worker))
        self.assertEqual(self._run("--worker", worker, "--token", token, "--unlock")[0], tick_gate.EXIT_RUN)
        self.assertFalse(worker_slots.is_live(worker))

    def test_unlock_error_still_releases_the_lease(self):
        worker, token = self._hold()
        with patch.object(tick_gate.worker_claims, "release_finished",
                          side_effect=tick_gate.ForgeError("simulated gh failure")):
            code, _ = self._run("--worker", worker, "--token", token, "--unlock")
        self.assertEqual(code, tick_gate.EXIT_ERROR)
        self.assertFalse(worker_slots.is_live(worker))

    def test_a_stale_token_unlocks_nothing(self):
        worker, _ = self._hold()
        code, out = self._run("--worker", worker, "--token", "a-token-from-an-older-run", "--unlock")
        self.assertEqual(code, tick_gate.EXIT_LEASE_LOST)
        self.assertIn("LEASE LOST", out)
        self.assertTrue(worker_slots.is_live(worker))

    # --- base sync gate (setUp skips it; these tests re-enable it) ---

    def test_lock_errors_without_a_slot_when_the_base_cannot_be_read(self):
        os.environ.pop(tick_gate.loop_base.SKIP_SYNC_ENV, None)
        error = tick_gate.loop_base.BaseError("the main checkout is on a detached HEAD")
        with patch.object(tick_gate.loop_base, "sync", side_effect=error):
            code, out = self._run("--lock")
        self.assertEqual(code, tick_gate.EXIT_ERROR)
        self.assertIn("detached HEAD", out)
        self.assertNotIn("TOKEN", out)
        self.assertEqual(worker_slots.load_records(), {})


if __name__ == "__main__":
    unittest.main()
