#!/usr/bin/env python3
"""Tests for the gatekeeper merge (merge.py) and the verdict poster (verdict.py).

The merge cases cover a merge that must not happen: an approve at an old
head, CI that is not green, a draft, a merge conflict, `blocked:owner`, and a
head that moves between the decision and the merge.
"""
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path

from devloops_lib import merge, verdict
from tests.loop_fakes import HEAD, ME, OLD, LoopForge, comment, make_pr, rollup
from tests.loop_fakes import verdict as verdict_comment

T0, T1, T2 = "2026-11-29T10:00:00Z", "2026-11-29T11:00:00Z", "2026-11-29T12:00:00Z"


def approved_forge(**pr_args):
    forge = LoopForge([make_pr(labels=pr_args.pop("labels", ("gatekeeper:approved",)), **pr_args)])
    forge.comments[7] = [verdict_comment(T0, "approve")]
    return forge


class MergeTest(unittest.TestCase):
    def test_merges_at_the_approved_head_and_posts_the_marker(self):
        forge = approved_forge()
        self.assertEqual(merge.merge(forge, 7, ME, []), {"merged": True, "number": 7, "head": HEAD})
        self.assertEqual(forge.merged, [(7, HEAD)])
        self.assertTrue(forge.comments[7][-1].body.startswith(f"<!-- gatekeeper-loop: merged head={HEAD} -->"))

    def test_no_merge_without_the_merge_action(self):
        cases = {
            "approve at an old head": dict(head=OLD),
            "CI pending": dict(checks=rollup("running")),
            "CI failed": dict(checks=rollup("failed")),
            "draft": dict(draft=True),
            "conflict": dict(mergeable=False),
            "blocked:owner": dict(labels=("gatekeeper:approved", "blocked:owner")),
        }
        for name, args in cases.items():
            with self.subTest(case=name):
                forge = approved_forge(**args)
                result = merge.merge(forge, 7, ME, [])
                self.assertFalse(result["merged"])
                self.assertEqual(forge.merged, [])

    def test_missing_required_check_blocks_the_merge(self):
        forge = approved_forge()
        self.assertFalse(merge.merge(forge, 7, ME, ["e2e"])["merged"])
        self.assertTrue(merge.merge(forge, 7, ME, ["Test (ubuntu-latest)"])["merged"])

    def test_head_that_moves_before_the_merge_is_refused_by_the_forge(self):
        forge = approved_forge()
        real_merge = forge.merge_pr

        def push_then_merge(number, expected):
            forge.prs[number] = replace(forge.prs[number], head_sha="ffff")
            real_merge(number, expected)

        forge.merge_pr = push_then_merge
        result = merge.merge(forge, 7, ME, [])
        self.assertFalse(result["merged"])
        self.assertIn("refused", result["reason"])

    def test_cli_exit_codes(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(merge.main(["7"], forge=approved_forge()), 0)
            self.assertEqual(merge.main(["7"], forge=approved_forge(draft=True)), 1)


    def test_merge_py_is_the_only_caller_of_merge_pr(self):
        lib = Path(merge.__file__).resolve().parent
        callers = sorted(str(p.relative_to(lib)) for p in lib.rglob("*.py")
                         if ".merge_pr(" in p.read_text(encoding="utf-8"))
        self.assertEqual(callers, ["merge.py"])


class VerdictTest(unittest.TestCase):
    def post(self, forge, kind, round_=1):
        return verdict.post_verdict(forge, 7, kind, round_, "Body.", ME, [])

    def test_marker_names_the_current_head_and_labels_follow(self):
        forge = LoopForge([make_pr(labels=("worker:done", "gatekeeper:changes-requested"))])
        result = self.post(forge, "clean")
        self.assertEqual(result["head"], HEAD)
        self.assertTrue(forge.comments[7][-1].body.startswith(
            f"<!-- gatekeeper-loop: verdict=clean round=1 head={HEAD} -->"))
        self.assertEqual(set(forge.prs[7].labels), {"gatekeeper:review-clean"})

    def test_clean_adds_review_clean_again_to_start_ci(self):
        forge = LoopForge([make_pr(labels=("gatekeeper:review-clean",))])
        calls = []
        remove, add = forge.remove_labels, forge.add_labels
        forge.remove_labels = lambda n, names: (calls.append(("remove", list(names))), remove(n, names))
        forge.add_labels = lambda n, names: (calls.append(("add", list(names))), add(n, names))
        self.post(forge, "clean")
        self.assertEqual(calls[:2], [("remove", ["gatekeeper:review-clean"]), ("add", ["gatekeeper:review-clean"])])
        self.assertIn("gatekeeper:review-clean", forge.prs[7].labels)

    def test_approve_is_refused_unless_ci_is_green(self):
        for checks in ("running", "failed"):
            with self.subTest(checks=checks):
                forge = LoopForge([make_pr(checks=rollup(checks))])
                with self.assertRaises(verdict.Refused):
                    self.post(forge, "approve")
                self.assertEqual(forge.comments.get(7, []), [])
        forge = LoopForge([make_pr()])
        with self.assertRaises(verdict.Refused):
            verdict.post_verdict(forge, 7, "approve", 1, "Body.", ME, ["e2e"])

    def test_approve_with_green_ci(self):
        forge = LoopForge([make_pr(labels=("gatekeeper:review-clean",))])
        self.post(forge, "approve")
        self.assertEqual(set(forge.prs[7].labels), {"gatekeeper:review-clean", "gatekeeper:approved"})

    def test_ask_owner_sets_blocked_owner_and_a_later_verdict_clears_it(self):
        # #113: arbitration is a question to the owner, not a verdict.
        forge = LoopForge([make_pr()])
        with tempfile.TemporaryDirectory() as tmp:
            body = Path(tmp) / "b.md"
            body.write_text("The finding, the worker's reason, the evidence, the recommendation.", encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                self.assertEqual(verdict.main(["7", "--ask-owner", "--round", "2", "--body-file", str(body)],
                                              forge=forge), 0)
        self.assertTrue(forge.comments[7][-1].body.startswith(
            f"<!-- gatekeeper-loop: ask-owner round=2 head={HEAD} -->"))
        self.assertIn("blocked:owner", forge.prs[7].labels)
        forge.comments[7].append(comment("2026-12-02T00:00:00Z", "Keep (a)."))
        self.post(forge, "changes-requested", 2)
        self.assertNotIn("blocked:owner", forge.prs[7].labels)

    def test_ask_owner_removes_approved_and_worker_done(self):
        forge = LoopForge([make_pr(labels=("gatekeeper:approved", "worker:done"))])
        verdict.post_ask_owner(forge, 7, 1, "Body.", ME, [])
        self.assertNotIn("gatekeeper:approved", forge.prs[7].labels)
        self.assertNotIn("worker:done", forge.prs[7].labels)
        self.assertIn("blocked:owner", forge.prs[7].labels)

    def test_no_verdict_adds_blocked_owner(self):
        # #113 AC: only arbitration asks the owner; no verdict parks the PR.
        for kind in sorted(verdict.GATEKEEPER_VERDICTS):
            with self.subTest(kind=kind):
                forge = LoopForge([make_pr()])
                self.post(forge, kind)
                self.assertNotIn("blocked:owner", forge.prs[7].labels)

    def test_worker_question_keeps_blocked_owner(self):
        forge = LoopForge([make_pr(labels=("blocked:owner",))])
        forge.comments[7] = [comment(T1, "<!-- worker-loop: needs-owner -->\nWhich one?")]
        self.post(forge, "changes-requested")
        self.assertIn("blocked:owner", forge.prs[7].labels)

    def test_head_moved_while_approving_removes_the_approved_label(self):
        forge = LoopForge([make_pr()])
        real_post = forge.post_comment

        def post_then_push(number, body):
            real_post(number, body)
            forge.prs[number] = replace(forge.prs[number], head_sha="ffff")

        forge.post_comment = post_then_push
        self.assertTrue(self.post(forge, "approve")["headMoved"])
        self.assertNotIn("gatekeeper:approved", forge.prs[7].labels)

    def test_note_is_marked_and_cli_refusal_exits_2(self):
        forge = LoopForge([make_pr(checks=rollup("running"))])
        with tempfile.TemporaryDirectory() as tmp:
            body = Path(tmp) / "b.md"
            body.write_text("See G1.1.", encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                self.assertEqual(verdict.main(["7", "--note", "--body-file", str(body)], forge=forge), 0)
                self.assertEqual(verdict.main(["7", "--verdict", "approve", "--body-file", str(body)], forge=forge), 2)
        self.assertTrue(forge.comments[7][0].body.startswith("<!-- gatekeeper-loop: note -->"))
        self.assertEqual(len(forge.comments[7]), 1)


if __name__ == "__main__":
    unittest.main()
