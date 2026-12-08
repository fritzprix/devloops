#!/usr/bin/env python3
"""Tests for qa-loop post-merge tracking (qa.py)."""
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from dataclasses import replace

from devloops_lib import loop_state, qa
from tests.loop_fakes import LoopForge, make_pr


def merged(number, at, base="main"):
    return make_pr(number, merged_at=at, base=base)


class AdvanceTest(unittest.TestCase):
    def test_first_run_sets_the_cursor_and_queues_nothing(self):
        state = qa.advance_merged({}, [merged(1, "2026-11-02T00:00:00Z")])
        self.assertEqual((state["mergedCursor"], state["pendingTests"]), ("2026-11-02T00:00:00Z", {}))

    def test_merges_after_the_cursor_are_queued_once(self):
        state = {"mergedCursor": "2026-11-01T00:00:00Z"}
        prs = [merged(1, "2026-10-30T00:00:00Z"), merged(2, "2026-11-02T00:00:00Z"), merged(3, "2026-11-03T00:00:00Z")]
        qa.advance_merged(state, prs)
        self.assertEqual(sorted(state["pendingTests"]), ["2", "3"])
        self.assertEqual(state["mergedCursor"], "2026-11-03T00:00:00Z")
        qa.advance_merged(state, prs)
        self.assertEqual(sorted(state["pendingTests"]), ["2", "3"])

    def test_blocked_owner_merges_are_not_queued(self):
        # #108: qa does no work on an item with blocked:owner until the owner removes it.
        # The cursor stays strictly before the parked PR so removing the label
        # returns it to the queue at the next tick.
        state = {"mergedCursor": "2026-11-01T00:00:00Z"}
        prs = [merged(1, "2026-11-02T00:00:00Z"),
               replace(merged(2, "2026-11-03T00:00:00Z"), labels=("blocked:owner",))]
        qa.advance_merged(state, prs)
        self.assertEqual(sorted(state["pendingTests"]), ["1"])
        self.assertEqual(state["mergedCursor"], "2026-11-02T00:00:00Z")
        released = [merged(1, "2026-11-02T00:00:00Z"), merged(2, "2026-11-03T00:00:00Z")]
        qa.advance_merged(state, released)
        self.assertEqual(sorted(state["pendingTests"]), ["1", "2"])
        self.assertEqual(state["mergedCursor"], "2026-11-03T00:00:00Z")

    def test_a_merge_after_a_parked_pr_still_queues(self):
        state = {"mergedCursor": "2026-11-01T00:00:00Z"}
        prs = [replace(merged(1, "2026-11-02T00:00:00Z"), labels=("blocked:owner",)),
               merged(2, "2026-11-03T00:00:00Z")]
        qa.advance_merged(state, prs)
        self.assertEqual(sorted(state["pendingTests"]), ["2"])
        self.assertEqual(state["mergedCursor"], "2026-11-01T00:00:00Z")

    def test_first_run_with_only_blocked_merges_keeps_them_recoverable(self):
        state = qa.advance_merged({}, [replace(merged(1, "2026-11-02T00:00:00Z"), labels=("blocked:owner",))])
        self.assertEqual(state["pendingTests"], {})
        self.assertLess(state["mergedCursor"], "2026-11-02T00:00:00Z")

    def test_record_moves_pass_and_fail_and_keeps_blocked(self):
        state = {"pendingTests": {"2": {"number": 2}, "3": {"number": 3}}}
        qa.record_test(state, 2, "pass", "abc", [], now=lambda: "t")
        qa.record_test(state, 3, "blocked", "abc", [], now=lambda: "t")
        self.assertEqual(state["tested"]["2"]["result"], "pass")
        self.assertEqual(state["pendingTests"]["3"]["attempts"], 1)
        with self.assertRaises(ValueError):
            qa.record_test(state, 3, "skip", "abc", [])

    def test_only_merges_into_the_base_count(self):
        forge = LoopForge([merged(1, "2026-11-02T00:00:00Z"), merged(2, "2026-11-02T00:00:00Z", base="other"),
                           make_pr(3)])
        self.assertEqual([p.number for p in qa.merged_into(forge, "main")], [1])
        self.assertEqual(qa.untested_count(forge, "main", {"mergedCursor": "2026-11-01T00:00:00Z"}), 1)


class CliTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"DEVLOOPS_STATE_DIR": str(Path(tmp.name))})
        env.start()
        self.addCleanup(env.stop)

    def test_merged_then_record(self):
        forge = LoopForge([merged(5, "2026-11-05T00:00:00Z")])
        with redirect_stdout(io.StringIO()):
            self.assertEqual(qa.main(["merged", "--since", "2026-11-01"], forge=forge), 0)
            self.assertEqual(list(loop_state.load("qa")["pendingTests"]), ["5"])
            self.assertEqual(qa.main(["record", "5", "--result", "fail", "--build", "abc", "--issue", "9"]), 0)
            self.assertEqual(qa.main(["merged"], forge=forge), 1)  # nothing pending
        self.assertEqual(loop_state.load("qa")["tested"]["5"]["issues"], [9])


if __name__ == "__main__":
    unittest.main()
