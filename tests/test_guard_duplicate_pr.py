#!/usr/bin/env python3
"""Tests for the pre-create guard (guard.py): no second PR for one issue."""
import io
import sys
from contextlib import redirect_stdout

from devloops_lib import guard, lease, worker_claims
from tests.concurrency_case import StateDirCase, anon
from tests.loop_fakes import LoopForge, make_pr

OK = [sys.executable, "-c", "import sys; sys.exit(0)"]


class GuardTest(StateDirCase):
    def setUp(self):
        super().setUp()
        self.held = lease.acquire(anon(), "worker")
        worker_claims.claim(self.held.worker, "issue:5", token=self.held.token)

    def run_guard(self, forge, token=None):
        out = io.StringIO()
        with redirect_stdout(out):
            code = guard.main(["--worker", self.held.worker, "--token", token or self.held.token,
                               "--issue", "5", "--", *OK], forge=forge)
        return code, out.getvalue()

    def test_runs_the_command_when_no_pr_closes_the_issue(self):
        forge = LoopForge([make_pr(3, body="Fixes #4", branch="fix/other-4")])
        self.assertEqual(self.run_guard(forge)[0], 0)
        self.assertIn("issue:5", worker_claims.load_claims())

    def test_open_pr_by_keyword_is_a_duplicate(self):
        code, out = self.run_guard(LoopForge([make_pr(3, body="Closes #5", branch="x")]))
        self.assertEqual(code, guard.EXIT_DUPLICATE)
        self.assertIn("DUPLICATE PR", out)
        self.assertNotIn("issue:5", worker_claims.load_claims())

    def test_branch_name_alone_is_not_a_duplicate(self):
        # #146: the branch name is never read as an issue number.
        code, out = self.run_guard(LoopForge([make_pr(3, body="", branch="fix/thing-5")]))
        self.assertEqual(code, 0)
        self.assertIn("issue:5", worker_claims.load_claims())

    def test_merged_pr_is_not_a_duplicate(self):
        forge = LoopForge([make_pr(3, body="Fixes #5", merged_at="2026-11-01T00:00:00Z")])
        self.assertEqual(self.run_guard(forge)[0], 0)

    def test_lost_lease_runs_nothing(self):
        code, out = self.run_guard(LoopForge(), token="stale")
        self.assertEqual(code, 4)
        self.assertIn("LEASE LOST", out)
