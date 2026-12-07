#!/usr/bin/env python3
"""Tests for the fixed loop marker kinds and owner comments (markers.py)."""
from __future__ import annotations

import unittest

from devloops_lib.forge.models import PrComment
from devloops_lib.markers import (BLOCKED_OWNER_LABEL, DECISION_OWNER_LABEL, GATEKEEPER_VERDICTS, LABELS,
                                  WORKER_KINDS, is_owner_comment, marker, owner_answer, owner_comments,
                                  parse_markers)


def comment(body: str, login: str = "me", created: str = "t1", assoc: str = "NONE") -> PrComment:
    return PrComment(author=login, created_at=created, body=body, url="u", association=assoc)


class MarkerTests(unittest.TestCase):
    def test_fixed_sets(self):
        self.assertEqual(set(GATEKEEPER_VERDICTS), {"changes-requested", "approve", "clean"})
        self.assertEqual(set(WORKER_KINDS), {"response", "needs-owner"})

    def test_marker_line(self):
        self.assertEqual(marker("gatekeeper-loop", "note"), "<!-- gatekeeper-loop: note -->")
        with self.assertRaises(ValueError):
            marker("other-loop", "note")

    def test_unknown_kinds_and_verdicts_are_ignored(self):
        comments = [
            comment("<!-- gatekeeper-loop: verdict=ci-report head=sha1 -->"),
            comment("<!-- gatekeeper-loop: note -->"),
            comment("<!-- gatekeeper-loop: ask-owner round=1 head=sha1 -->"),
            comment("<!-- worker-loop: ci-attempt n=1 -->"),
        ]
        self.assertEqual(parse_markers(comments, "me"), ([], []))

    def test_markers_from_other_authors_or_not_at_the_start_are_ignored(self):
        comments = [
            comment("<!-- gatekeeper-loop: verdict=approve head=sha1 -->", login="other"),
            comment("> <!-- gatekeeper-loop: verdict=approve head=sha1 -->"),
            comment("Previous:\n<!-- worker-loop: response round=1 -->"),
        ]
        self.assertEqual(parse_markers(comments, "me"), ([], []))

    def test_fields_and_kinds_are_parsed(self):
        comments = [
            comment("\ufeff<!-- gatekeeper-loop: verdict=changes-requested round=2 head=sha1 -->"),
            comment("<!-- worker-loop: response round=2 head=sha2 -->", created="t2"),
        ]
        verdicts, worker = parse_markers(comments, "me")
        self.assertEqual((verdicts[0]["verdict"], verdicts[0]["head"], verdicts[0]["round"]),
                         ("changes-requested", "sha1", "2"))
        self.assertEqual((worker[0]["kind"], worker[0]["createdAt"]), ("response", "t2"))


class OwnerCommentTests(unittest.TestCase):
    def test_owner_comments_skip_markers_bots_and_outsiders(self):
        comments = [
            comment("<!-- worker-loop: response round=1 -->", created="t1"),
            comment("lgtm", login="ci[bot]", created="t2", assoc="MEMBER"),
            comment("drive-by", login="stranger", created="t3"),
            comment("keep a", login="maintainer", created="t4", assoc="MEMBER"),
            comment("shared account answer", created="t5"),
            comment("<!-- gatekeeper-loop: note -->\nsee G1.1", created="t6"),
            comment("<!-- qa-loop: post-merge result=fail build=abc -->", created="t7"),
        ]
        self.assertEqual([c["createdAt"] for c in owner_comments(comments, "me")], ["t4", "t5"])
        self.assertEqual([c["createdAt"] for c in owner_comments(comments, "me", "t4")], ["t5"])
        self.assertFalse(is_owner_comment(comments[5], "me"))

    def test_owner_answer_follows_the_latest_question(self):
        comments = [
            comment("<!-- worker-loop: needs-owner -->", created="t1"),
            comment("(a)", created="t2"),
            comment("<!-- worker-loop: needs-owner -->", created="t3"),
        ]
        self.assertIsNone(owner_answer(comments, "me"))
        comments.append(comment("(b)", created="t4"))
        self.assertEqual(owner_answer(comments, "me")["createdAt"], "t4")
        self.assertIsNone(owner_answer([comment("no question", created="t1")], "me"))

    def test_gatekeeper_ask_owner_is_a_question(self):
        # #113: the arbitration comment is a question to the owner, not a verdict.
        comments = [comment("<!-- gatekeeper-loop: ask-owner round=3 head=s -->", created="t1")]
        self.assertIsNone(owner_answer(comments, "me"))
        comments.append(comment("Take (b).", login="maintainer", created="t2", assoc="COLLABORATOR"))
        self.assertEqual(owner_answer(comments, "me")["body"], "Take (b).")


class LabelSetTest(unittest.TestCase):
    def test_the_label_set_is_the_target_set(self):
        self.assertEqual(set(LABELS), {
            "approved", "auto:producer", "validated", "rejected", "gatekeeper:review-clean",
            "gatekeeper:changes-requested", "gatekeeper:approved", "worker:done",
            "blocked:owner", "decision:owner"})

    def test_owner_labels_are_the_contract_constants(self):
        # #108: blocked:owner stops work, decision:owner continues on the draft.
        self.assertEqual(BLOCKED_OWNER_LABEL, "blocked:owner")
        self.assertEqual(DECISION_OWNER_LABEL, "decision:owner")
        self.assertIn(BLOCKED_OWNER_LABEL, LABELS)
        self.assertIn(DECISION_OWNER_LABEL, LABELS)


if __name__ == "__main__":
    unittest.main()
