#!/usr/bin/env python3
"""Tests for the give-up path (#112/D-022): giveup.py parks an issue with blocked:owner."""
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "worker-loop" / "scripts"))

import giveup
from devloops_lib import worker_claims, worker_slots, worker_state
from devloops_lib.forge import ForgeError
from tests.loop_fakes import LoopForge, make_issue


class GiveUpTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"DEVLOOPS_STATE_DIR": str(Path(tmp.name))})
        env.start()
        self.addCleanup(env.stop)
        self.token = "giveup-token"
        worker_slots.acquire_slot(worker_state.Owner("test", "anon"), self.token)

    def test_failing_twice_leaves_one_reason_comment_and_the_label(self):
        # #112 AC: the implementation fails twice, then the give-up path runs.
        # The issue has one new comment with the reason and the blocked:owner
        # label; the claim is released and `current` is cleared.
        forge = LoopForge(issues=[make_issue(7, labels=("approved",))])
        worker_claims.claim("worker", "issue:7", token=self.token)
        worker_slots.set_current("worker", {"ref": "issue:7", "branch": "feat/x-7"}, token=self.token)
        # The two failures leave no state behind: D-022 removed the skip state.
        result = giveup.give_up(forge, "worker", self.token, 7, "The scope does not fit one PR.")
        self.assertEqual(result["issue"], 7)
        comments = forge.comments[7]
        self.assertEqual(len(comments), 1)
        self.assertTrue(comments[0].body.startswith("<!-- worker-loop: needs-owner -->"))
        self.assertIn("The scope does not fit one PR.", comments[0].body)
        self.assertIn("blocked:owner", forge.issues[7].labels)
        self.assertIn("approved", forge.issues[7].labels)  # give-up adds, never removes
        self.assertNotIn("issue:7", worker_claims.load_claims())
        self.assertIsNone(worker_slots.get_current("worker"))

    def test_main_runs_the_sequence(self):
        forge = LoopForge(issues=[make_issue(7, labels=("approved",))])
        worker_claims.claim("worker", "issue:7", token=self.token)
        rc = giveup.main(["--worker", "worker", "--token", self.token, "--issue", "7",
                          "--reason", "Two implementation failures."], forge=forge)
        self.assertEqual(rc, 0)
        self.assertEqual(len(forge.comments[7]), 1)
        self.assertIn("blocked:owner", forge.issues[7].labels)
        self.assertNotIn("issue:7", worker_claims.load_claims())

    def test_a_lost_token_posts_nothing(self):
        # A stale run cannot park an issue: the lease check runs before any write.
        forge = LoopForge(issues=[make_issue(7, labels=("approved",))])
        worker_claims.claim("worker", "issue:7", token=self.token)
        with self.assertRaises(worker_state.LeaseLost):
            giveup.give_up(forge, "worker", "stale-token", 7, "nope")
        self.assertEqual(forge.comments.get(7, []), [])
        self.assertNotIn("blocked:owner", forge.issues[7].labels)
        self.assertIn("issue:7", worker_claims.load_claims())  # the claim is untouched

    def test_a_forge_error_exits_3_without_a_traceback(self):
        # S2.1 (PR #143): a transient forge error exits 3 with a clean stderr
        # message instead of an unhandled traceback, and leaves no partial state.
        forge = LoopForge(issues=[make_issue(7, labels=("approved",))])
        worker_claims.claim("worker", "issue:7", token=self.token)
        err = io.StringIO()
        with patch.object(forge, "post_comment", side_effect=ForgeError("forge unreachable")):
            with patch.object(sys, "stderr", err):
                rc = giveup.main(["--worker", "worker", "--token", self.token, "--issue", "7",
                                  "--reason", "Two implementation failures."], forge=forge)
        self.assertEqual(rc, 3)
        self.assertIn("forge unreachable", err.getvalue())
        self.assertNotIn("blocked:owner", forge.issues[7].labels)  # nothing was written
        self.assertIn("issue:7", worker_claims.load_claims())  # the claim is untouched


if __name__ == "__main__":
    unittest.main()