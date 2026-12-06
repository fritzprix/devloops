#!/usr/bin/env python3
"""Tests for the worker and gatekeeper next items (worker_next.py, gatekeeper_next.py)."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from devloops_lib import gatekeeper_next, worker_next
from tests.loop_fakes import LoopForge, make_issue


def entry(number, action, reason="r"):
    return {"number": number, "action": action, "reason": reason, "round": 1, "head": "b", "headSha": "s",
            "reviewedHead": None, "base": "main", "ciState": "success", "ciFailing": [], "ciPending": [],
            "url": f"u/{number}"}


class StateDirCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"DEVLOOPS_STATE_DIR": str(Path(tmp.name))})
        env.start()
        self.addCleanup(env.stop)
        self.forge = LoopForge(issues=[make_issue(5)])


class WorkerNextTest(StateDirCase):
    def test_pr_work_comes_before_issues(self):
        item = worker_next.next_item("worker", self.forge, [entry(3, "review"), entry(4, "fix-ci")])
        self.assertEqual((item["kind"], item["number"], item["action"]), ("pr", 4, "fix-ci"))

    def test_gatekeeper_and_waiting_prs_are_skipped(self):
        entries = [entry(n, a) for n, a in enumerate(("review", "merge", "escalate", "wait-ci", "wait-owner",
                                                      "blocked", "draft"), 1)]
        self.assertEqual(worker_next.next_item("worker", self.forge, entries)["number"], 5)

    def test_rebase_after_a_blocker_closed_is_worker_work(self):
        item = worker_next.next_item("worker", self.forge, [entry(6, "rebase")])
        self.assertEqual((item["kind"], item["number"], item["action"]), ("pr", 6, "rebase"))

    def test_pr_claimed_by_another_worker_is_skipped(self):
        with patch.object(worker_next.worker_claims, "load_claims", return_value={"pr:4": {"worker": "w2"}}):
            item = worker_next.next_item("worker", self.forge, [entry(4, "fix-ci")])
        self.assertEqual((item["kind"], item["number"]), ("issue", 5))

    def test_failed_lookup_is_reported_and_skipped(self):
        item = worker_next.next_item("worker", self.forge, [entry(1, "error", "HTTP 504")])
        self.assertEqual(item["errors"], [{"number": 1, "reason": "HTTP 504"}])
        self.assertEqual(item["kind"], "issue")

    def test_none_when_nothing_is_actionable(self):
        self.assertIsNone(worker_next.next_item("worker", LoopForge(), []))


class GatekeeperNextTest(unittest.TestCase):
    def setUp(self):
        self.forge = LoopForge(issues=[make_issue(8, labels=("auto:producer",))])

    def test_pr_work_comes_before_issue_validation(self):
        for action in ("review", "escalate", "merge"):
            with self.subTest(action=action):
                item = gatekeeper_next.next_item(self.forge, [entry(4, "fix-ci"), entry(6, action)])
                self.assertEqual((item["kind"], item["number"], item["action"]), ("pr", 6, action))

    def test_worker_and_waiting_prs_are_skipped(self):
        entries = [entry(1, "fix-ci"), entry(2, "address-gatekeeper"), entry(3, "wait-ci"), entry(4, "wait-owner")]
        self.assertEqual(gatekeeper_next.next_item(self.forge, entries), {"kind": "issue", "number": 8, "title": "Issue 8"})

    def test_failed_lookup_is_reported_and_skipped(self):
        item = gatekeeper_next.next_item(LoopForge(), [entry(1, "error", "HTTP 504")])
        self.assertEqual(item, {"kind": "none", "errors": [{"number": 1, "reason": "HTTP 504"}]})


if __name__ == "__main__":
    unittest.main()
