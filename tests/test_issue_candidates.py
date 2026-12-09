#!/usr/bin/env python3
"""Tests for the worker issue candidates (issue_candidates.py)."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from devloops_lib import issue_candidates
from devloops_lib.forge.base import ForgeError
from devloops_lib.forge.models import Blocker
from tests.loop_fakes import ME, LoopForge, comment, make_issue, make_pr, marked

MERGED_AT = "2026-11-10T00:00:00Z"


class CandidateCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"DEVLOOPS_STATE_DIR": str(Path(tmp.name))})
        env.start()
        self.addCleanup(env.stop)
        self.forge = LoopForge()

    def issue(self, number, **kwargs):
        self.forge.issues[number] = make_issue(number, **kwargs)

    def pr(self, number, state=None, **kwargs):
        pr = make_pr(number, **kwargs)
        self.forge.prs[number] = pr
        self.forge.pr_state[number] = state or ("merged" if pr.merged_at else "open")

    def run_list(self):
        candidates, excluded = issue_candidates.list_candidates(self.forge, ME, "worker")
        return [c["number"] for c in candidates], {e["number"]: e["reason"] for e in excluded}


class ApprovalTest(CandidateCase):
    def test_approved_label_is_the_only_approval(self):
        self.issue(1)
        self.issue(2, labels=("validated", "auto:producer"))
        self.assertEqual(self.run_list(), ([1], {}))  # unapproved issues are not even listed

    def test_excluded_labels_still_apply_after_approval(self):
        for n, label in enumerate(sorted(issue_candidates.EXCLUDED_LABELS), 1):
            self.issue(n, labels=("approved", label))
        candidates, excluded = self.run_list()
        self.assertEqual(candidates, [])
        self.assertTrue(all(r.startswith("label: ") for r in excluded.values()))

    def test_assignment_rules_and_order(self):
        self.issue(1)
        self.issue(2, assignees=(ME,))
        self.issue(3, assignees=("someone",))
        candidates, excluded = self.run_list()
        self.assertEqual(candidates, [2, 1])
        self.assertEqual(excluded[3], "assigned to someone")

    def test_issue_claimed_by_another_worker_is_excluded(self):
        self.issue(1)
        with patch.object(issue_candidates.worker_claims, "load_claims",
                          return_value={"issue:1": {"worker": "worker-2"}}):
            self.assertEqual(self.run_list(), ([], {1: "claimed by worker-2"}))


class CoveringPrTest(CandidateCase):
    def test_open_pr_covers_by_keyword_not_branch(self):
        self.issue(1)
        self.issue(2)
        self.issue(3)
        self.pr(10, body="Fixes #1")
        self.pr(11, body="", branch="fix/thing-2")
        self.pr(12, body="Refs #3", branch="feature")
        candidates, excluded = self.run_list()
        self.assertEqual(candidates, [2, 3])
        self.assertIn("#10", excluded[1])
        self.assertNotIn(2, excluded)  # #146: a branch name alone covers nothing

    def test_merged_pr_without_a_closing_keyword_does_not_cover(self):
        # #146: the branch name is never read as an issue number: a merged PR
        # with branch `feat/x-7` and body `Refs #7` leaves issue 7 a candidate.
        self.issue(7)
        self.pr(10, body="Refs #7", branch="feat/x-7", merged_at=MERGED_AT)
        self.assertEqual(self.run_list()[0], [7])

    def test_merged_pr_covers_until_the_issue_is_reopened(self):
        self.issue(1)
        self.pr(10, body="Fixes #1", merged_at=MERGED_AT)
        self.assertEqual(self.run_list()[0], [])
        self.forge.reopened[1] = ["2026-11-01T00:00:00Z"]  # reopened before the merge
        self.assertEqual(self.run_list()[0], [])
        self.forge.reopened[1].append("2026-11-11T00:00:00Z")
        self.assertEqual(self.run_list()[0], [1])

    def test_closed_unmerged_pr_does_not_cover(self):
        self.issue(1)
        self.pr(10, body="Fixes #1", state="closed")
        self.assertEqual(self.run_list()[0], [1])

    def test_events_are_read_only_for_merged_closing_prs(self):
        self.issue(1)
        self.pr(10, body="Fixes #1")
        with patch.object(self.forge, "reopened_at", side_effect=AssertionError("no events read")):
            self.run_list()


class WaitingTest(CandidateCase):
    def test_parent_issue_is_excluded(self):
        self.issue(1)
        self.forge.sub_issues[1] = [4, 5]
        self.assertEqual(self.run_list(), ([], {1: "parent issue with sub-issues #4, #5"}))

    def test_open_blocker_waits_and_closed_does_not(self):
        self.issue(1)
        self.forge.blockers[1] = [Blocker(9, "open")]
        self.assertEqual(self.run_list(), ([], {1: "blocked by open #9"}))
        self.forge.blockers[1] = [Blocker(9, "closed")]
        self.assertEqual(self.run_list()[0], [1])

    def test_body_text_dependency_lines_are_ignored(self):
        self.issue(1, body="Blocked by #9\nDepends on #8")
        self.assertEqual(self.run_list()[0], [1])

    def test_blocked_by_failure_is_raised(self):
        self.issue(1)
        with patch.object(self.forge, "blocked_by", side_effect=ForgeError("HTTP 404")):
            with self.assertRaises(ForgeError):
                self.run_list()

    def test_blocked_owner_waits_for_an_owner_answer(self):
        self.issue(1, labels=("approved", "blocked:owner"))
        self.forge.comments[1] = [marked("2026-11-02T00:00:00Z", "worker-loop: needs-owner")]
        self.assertEqual(self.run_list()[1], {1: "blocked:owner: waiting for the owner's answer"})
        self.forge.comments[1].append(marked("2026-11-02T01:00:00Z", "gatekeeper-loop: note"))
        self.forge.comments[1].append(comment("2026-11-02T02:00:00Z", "me too", "stranger", "NONE"))
        self.assertEqual(self.run_list()[0], [])
        self.forge.comments[1].append(comment("2026-11-03T00:00:00Z", "Use (a)."))
        candidates, _ = issue_candidates.list_candidates(self.forge, ME, "worker")
        self.assertEqual(candidates[0]["ownerAnswer"]["body"], "Use (a).")

    def test_decision_owner_stays_a_candidate(self):
        # #108: decision:owner asks for a criterion; the loops continue on the draft.
        self.issue(1, labels=("approved", "decision:owner"))
        self.forge.comments[1] = [marked("2026-11-02T00:00:00Z", "worker-loop: needs-owner")]
        candidates, excluded = issue_candidates.list_candidates(self.forge, ME, "worker")
        self.assertEqual([c["number"] for c in candidates], [1])
        self.assertEqual(excluded, [])

    def test_owner_removing_the_label_returns_the_issue(self):
        # #112 D4: the issue is a candidate again at the next list once the
        # owner removes the label.
        self.issue(1, labels=("approved", "blocked:owner"))
        self.forge.comments[1] = [marked("2026-11-02T00:00:00Z", "worker-loop: needs-owner")]
        self.assertEqual(self.run_list(), ([], {1: "blocked:owner: waiting for the owner's answer"}))
        self.forge.issues[1] = make_issue(1, labels=("approved",))  # the owner removes the label
        self.assertEqual(self.run_list()[0], [1])

    def test_answered_issue_still_waits_on_an_open_blocker(self):
        self.issue(1, labels=("approved", "blocked:owner"))
        self.forge.comments[1] = [marked("2026-11-02T00:00:00Z", "worker-loop: needs-owner"),
                                  comment("2026-11-03T00:00:00Z", "Use (a).")]
        self.forge.blockers[1] = [Blocker(9, "open")]
        self.assertEqual(self.run_list(), ([], {1: "blocked by open #9"}))


if __name__ == "__main__":
    unittest.main()
