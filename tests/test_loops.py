#!/usr/bin/env python3
"""Tests for the gatekeeper, producer, pm, and qa loop locks and state (loop_lock.py, loop_state.py)."""
import io
from contextlib import redirect_stdout

from devloops_lib import lease, loop_lock, loop_state, worker_slots, worker_state
from tests.concurrency_case import StateDirCase, anon


class LoopLockTest(StateDirCase):
    def run_lock(self, *args):
        out = io.StringIO()
        with redirect_stdout(out):
            code = loop_lock.main(list(args))
        return code, out.getvalue()

    def lock(self, loop):
        code, out = self.run_lock("--loop", loop, "--lock")
        self.assertEqual(code, 0, out)
        return out.split("TOKEN ", 1)[1].split()[0]

    def test_one_tick_per_loop(self):
        token = self.lock("gatekeeper")
        self.assertEqual(self.run_lock("--loop", "gatekeeper", "--lock")[0], loop_lock.EXIT_BUSY)
        self.assertEqual(self.run_lock("--loop", "gatekeeper", "--renew", "--token", token)[0], 0)
        self.assertEqual(self.run_lock("--loop", "gatekeeper", "--unlock", "--token", token)[0], 0)
        self.lock("gatekeeper")

    def test_loops_do_not_block_each_other_or_the_workers(self):
        for loop in loop_state.LOOPS:
            self.lock(loop)
        held = lease.acquire(anon("w"))
        self.assertEqual(held.worker, "worker")
        self.assertEqual(set(worker_slots.load_records()), {*loop_state.LOOPS, "worker"})

    def test_a_stale_token_is_lease_lost(self):
        self.lock("pm")
        self.assertEqual(self.run_lock("--loop", "pm", "--renew", "--token", "stale")[0], worker_state.EXIT_LEASE_LOST)

    def test_unknown_loop_is_a_usage_error(self):
        with self.assertRaises(SystemExit):
            loop_lock.main(["--loop", "worker", "--lock"])


class LoopStateTest(StateDirCase):
    def test_update_saves_and_load_reads(self):
        with loop_state.update("qa") as state:
            state["mergedCursor"] = "2026-11-01T00:00:00Z"
        self.assertEqual(loop_state.load("qa"), {"mergedCursor": "2026-11-01T00:00:00Z"})
        self.assertEqual(loop_state.state_path("qa"), self.root / "qa.json")

    def test_an_error_in_the_block_saves_nothing(self):
        with self.assertRaises(RuntimeError):
            with loop_state.update("pm") as state:
                state["x"] = 1
                raise RuntimeError("boom")
        self.assertEqual(loop_state.load("pm"), {})

    def test_corrupt_state_is_never_written_over(self):
        path = loop_state.state_path("producer")
        path.write_text("{broken", encoding="utf-8")
        with self.assertRaises(worker_state.StateFileCorrupt):
            with loop_state.update("producer"):
                pass
        self.assertEqual(path.read_text(encoding="utf-8"), "{broken")

    def test_unknown_loop(self):
        with self.assertRaises(ValueError):
            loop_state.state_path("worker")
