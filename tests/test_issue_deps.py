#!/usr/bin/env python3
"""Tests for closing references and blocked-by links (issue_deps.py)."""
import io
import unittest
from contextlib import redirect_stdout

from devloops_lib import issue_deps
from devloops_lib.forge.base import ForgeError
from devloops_lib.forge.models import Blocker
from tests.loop_fakes import LoopForge, make_issue, make_pr


class ClosingRefsTest(unittest.TestCase):
    def test_keywords_in_title_and_body(self):
        pr = make_pr(body="Fixes #12, closes #3 and resolved #4. Refs #5.", branch="feature")
        self.assertEqual(issue_deps.closing_refs(pr), {3, 4, 12})

    def test_branch_name_ends_with_the_issue_number(self):
        for branch, expected in (("fix/stale-claim-7", {7}), ("feat/merge-gate-112", {112}),
                                 ("chore/bump-deps", set()), ("fix/7-stale", set()), ("main", set())):
            with self.subTest(branch=branch):
                self.assertEqual(issue_deps.closing_refs(make_pr(body="", branch=branch)), expected)

    def test_dependency_lookups_use_keywords_only(self):
        pr = make_pr(body="", branch="chore/bump-deps-2026")
        self.assertEqual(issue_deps.closing_keyword_refs(pr), set())
        self.assertEqual(issue_deps.pr_open_blockers(LoopForge([pr]), pr), [])


class BlockersTest(unittest.TestCase):
    def setUp(self):
        self.forge = LoopForge([make_pr(body="Fixes #1")], [make_issue(1), make_issue(2), make_issue(3, state="closed")])

    def test_only_open_blockers_are_returned(self):
        self.forge.blockers[1] = [Blocker(2, "open"), Blocker(3, "closed")]
        self.assertEqual(issue_deps.open_blockers(self.forge, 1), [2])

    def test_pr_blockers_read_the_closing_issue(self):
        self.forge.blockers[1] = [Blocker(2, "open")]
        self.assertEqual(issue_deps.pr_open_blockers(self.forge, self.forge.get_pr(7)), [2])

    def test_pr_blockers_keep_closed_links(self):
        self.forge.blockers[1] = [Blocker(3, "closed"), Blocker(2, "open")]
        pr = self.forge.get_pr(7)
        self.assertEqual([b.number for b in issue_deps.pr_blockers(self.forge, pr)], [2, 3])
        self.assertEqual(issue_deps.pr_open_blockers(self.forge, pr), [2])

    def test_forge_errors_are_raised_not_empty(self):
        class Broken(LoopForge):
            def blocked_by(self, number):
                raise ForgeError("HTTP 404")
        with self.assertRaises(ForgeError):
            issue_deps.open_blockers(Broken(), 1)

    def test_cli_add_is_idempotent_and_open_prints_numbers(self):
        for _ in range(2):
            with redirect_stdout(io.StringIO()):
                self.assertEqual(issue_deps.main(["add", "1", "2"], forge=self.forge), 0)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(issue_deps.main(["open", "1"], forge=self.forge), 0)
        self.assertEqual(out.getvalue().split(), ["2"])


if __name__ == "__main__":
    unittest.main()
