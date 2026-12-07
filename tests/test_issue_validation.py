#!/usr/bin/env python3
"""Tests for the gatekeeper validation of producer issues (issue_validation.py)."""
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path

from devloops_lib import issue_validation
from tests.loop_fakes import LoopForge, comment, make_issue

PRODUCER = ("auto:producer", "auto:security")


def forge_with(*issues):
    return LoopForge(issues=list(issues))


class NextTest(unittest.TestCase):
    def test_picks_the_oldest_unjudged_producer_issue(self):
        newer = replace(make_issue(3, labels=PRODUCER), created_at="2026-11-03T00:00:00Z")
        older = replace(make_issue(9, labels=PRODUCER), created_at="2026-10-01T00:00:00Z")
        forge = forge_with(newer, older, make_issue(1, labels=("bug",)))
        issue = issue_validation.next_issue(forge)
        self.assertEqual((issue["number"], issue["task"]), (9, "security"))

    def test_judged_issues_are_skipped(self):
        forge = forge_with(make_issue(1, labels=(*PRODUCER, "validated")), make_issue(2, labels=(*PRODUCER, "rejected")))
        self.assertIsNone(issue_validation.next_issue(forge))

    def test_blocked_owner_issues_are_skipped(self):
        # #108: the gatekeeper queue does no work on an item with blocked:owner.
        forge = forge_with(make_issue(1, labels=(*PRODUCER, "blocked:owner")))
        self.assertIsNone(issue_validation.next_issue(forge))
        forge = forge_with(make_issue(1, labels=(*PRODUCER, "blocked:owner")),
                           replace(make_issue(2, labels=PRODUCER), created_at="2026-10-01T00:00:00Z"))
        self.assertEqual(issue_validation.next_issue(forge)["number"], 2)

    def test_next_includes_the_comments(self):
        forge = forge_with(make_issue(1, labels=PRODUCER))
        forge.comments[1] = [comment("2026-11-02T00:00:00Z", "Seen on main too.", "reporter", "NONE")]
        self.assertEqual(issue_validation.next_issue(forge)["comments"],
                         [{"author": "reporter", "createdAt": "2026-11-02T00:00:00Z", "body": "Seen on main too."}])


class JudgeTest(unittest.TestCase):
    def test_validated_appends_evidence_and_adds_the_label(self):
        forge = forge_with(make_issue(1, labels=PRODUCER, body="Finding."))
        result = issue_validation.judge(forge, 1, "validated", "Reproduced at abc123.")
        self.assertEqual(result, {"issue": 1, "task": "security", "verdict": "validated"})
        issue = forge.get_issue(1)
        self.assertIn("validated", issue.labels)
        self.assertTrue(issue.body.startswith("Finding.\n\n<!-- gatekeeper-loop: issue-validation verdict=validated -->"))
        self.assertIn("Reproduced at abc123.", issue.body)

    def test_rejected_adds_the_rejected_label(self):
        forge = forge_with(make_issue(1, labels=PRODUCER))
        issue_validation.judge(forge, 1, "rejected", "Not reproducible.")
        self.assertIn("rejected", forge.get_issue(1).labels)

    def test_refusals(self):
        cases = {
            "already judged": make_issue(1, labels=(*PRODUCER, "validated")),
            "not a producer issue": make_issue(1, labels=("bug",)),
            "closed": make_issue(1, labels=PRODUCER, state="closed"),
        }
        for name, issue in cases.items():
            with self.subTest(case=name), self.assertRaises(ValueError):
                issue_validation.judge(forge_with(issue), 1, "validated", "Evidence.")
        with self.assertRaises(ValueError):
            issue_validation.judge(forge_with(make_issue(1, labels=PRODUCER)), 1, "validated", "  ")

    def test_never_approves_closes_or_comments(self):
        forge = forge_with(make_issue(1, labels=PRODUCER))
        issue_validation.judge(forge, 1, "validated", "Evidence.")
        issue = forge.get_issue(1)
        self.assertEqual((issue.state, set(issue.labels)), ("open", {*PRODUCER, "validated"}))
        self.assertEqual(forge.comments, {})

    def test_cli_judge_writes_no_local_state(self):
        forge = forge_with(make_issue(1, labels=PRODUCER))
        with tempfile.TemporaryDirectory() as tmp:
            reason = Path(tmp) / "reason.md"
            reason.write_text("Evidence.", encoding="utf-8")
            before = set(os.listdir(tmp))
            with redirect_stdout(io.StringIO()):
                code = issue_validation.main(["judge", "1", "--verdict", "validated", "--reason-file", str(reason)],
                                             forge=forge)
            self.assertEqual((code, set(os.listdir(tmp))), (0, before))
        with redirect_stdout(io.StringIO()):
            self.assertEqual(issue_validation.main(["next"], forge=forge), 1)


if __name__ == "__main__":
    unittest.main()
