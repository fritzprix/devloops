#!/usr/bin/env python3
"""Tests for pr_state: the one decider for worker-loop and gatekeeper-loop.

The CI fixtures are recorded `statusCheckRollup` output (see fixtures/):
`failed` has a failed Windows test, `green` and `green_matrix` passed,
`running` and `running_one` were recorded while CI ran, and `skipped` holds
only runs where every job was skipped.
"""
import re
import unittest
from pathlib import Path

from devloops_lib import pr_state
from tests.loop_fakes import (ME, OLD, LoopForge, ask_owner, comment, make_issue, make_pr, marked, response,
                              rollup, verdict)

T0, T1, T2, T3, T4 = ("2026-11-29T10:00:00Z", "2026-11-29T10:30:00Z", "2026-11-29T11:00:00Z",
                      "2026-11-29T12:00:00Z", "2026-11-29T13:00:00Z")


def decide(comments=(), checks="green", labels=(), blockers=(), all_blockers=None, required=(),
           behind=None, **pr_args):
    pr = make_pr(labels=labels, checks=rollup(checks) if isinstance(checks, str) else checks, **pr_args)
    forge = LoopForge([pr])
    return pr_state.decide(pr, list(comments), forge.ci_status(pr, required_checks=required), ME, list(blockers),
                           None if all_blockers is None else list(all_blockers), behind)[0]


class UpdateRuleTest(unittest.TestCase):
    """Any update after the last verdict goes to the gatekeeper: review."""

    def test_never_reviewed(self):
        self.assertEqual(decide(), "review")

    def test_new_head(self):
        self.assertEqual(decide([verdict(T0, "changes-requested", OLD)]), "review")

    def test_worker_done(self):
        comments = [verdict(T0, "changes-requested"), response(T1)]
        self.assertEqual(decide(comments, labels=["worker:done"]), "review")

    def test_owner_comment_after_clean(self):
        self.assertEqual(decide([verdict(T0, "clean"), comment(T2, "Owner note.")]), "review")

    def test_comment_of_a_stranger_is_not_an_update(self):
        stranger = comment(T2, "drive-by", author="someone", association="NONE")
        self.assertEqual(decide([verdict(T0, "approve"), stranger]), "merge")

    def test_marked_comment_is_not_an_owner_comment(self):
        note = marked(T2, "gatekeeper-loop: note")
        self.assertEqual(decide([verdict(T0, "approve"), note]), "merge")

    def test_green_ci_after_clean_is_review(self):
        self.assertEqual(decide([verdict(T0, "clean")]), "review")

    def test_only_skipped_runs_are_no_ci(self):
        # No result is not a pass when a check is required.
        self.assertEqual(decide([verdict(T0, "clean")], "skipped", required=["Test (ubuntu-latest)"]), "wait-ci")
        self.assertEqual(decide([verdict(T0, "clean")], "skipped"), "review")


class ChangesRequestedTest(unittest.TestCase):
    def test_running_ci_does_not_hide_changes_requested(self):
        comments = [verdict(T0, "clean"), verdict(T1, "changes-requested")]
        for checks in ("running", "running_one"):
            with self.subTest(checks=checks):
                self.assertEqual(decide(comments, checks), "address-gatekeeper")

    def test_owner_comment_after_changes_requested_goes_to_the_worker(self):
        comments = [verdict(T0, "changes-requested"), comment(T2, "Do (a).")]
        self.assertEqual(decide(comments), "address-gatekeeper")

    def test_response_without_worker_done_stays_with_the_worker(self):
        self.assertEqual(decide([verdict(T0, "changes-requested"), response(T1)]), "address-gatekeeper")

    def test_worker_done_then_running_ci_waits(self):
        comments = [verdict(T0, "changes-requested"), response(T1)]
        self.assertEqual(decide(comments, "running", labels=["worker:done"]), "wait-ci")

    def test_worker_done_after_any_verdict_is_review(self):
        for kind in ("changes-requested", "clean", "approve"):
            with self.subTest(kind=kind):
                self.assertEqual(decide([verdict(T0, kind)], labels=["worker:done"]), "review")

    def test_owner_answer_to_blocked_owner_goes_back_to_the_worker(self):
        comments = [verdict(T0, "changes-requested"), marked(T1, "worker-loop: needs-owner")]
        self.assertEqual(decide(comments, labels=["blocked:owner"]), "wait-owner")
        comments.append(comment(T2, "(a)"))
        self.assertEqual(decide(comments, labels=["blocked:owner"]), "address-gatekeeper")


class FailingCiTest(unittest.TestCase):
    def test_failing_ci_goes_to_the_worker_after_any_verdict(self):
        for kind in ("clean", "approve", "changes-requested"):
            with self.subTest(kind=kind):
                self.assertEqual(decide([verdict(T0, kind)], "failed"), "fix-ci")
        self.assertEqual(decide([], "failed"), "fix-ci")

    def test_blocked_owner_and_blockers_do_not_hide_failing_ci(self):
        self.assertEqual(decide([marked(T1, "worker-loop: needs-owner")], "failed", labels=["blocked:owner"]), "fix-ci")
        self.assertEqual(decide([verdict(T0, "clean")], "failed", blockers=[9]), "fix-ci")

    def test_a_superseded_cancelled_run_is_not_a_failure(self):
        checks = [
            {"__typename": "CheckRun", "name": "Test", "conclusion": "CANCELLED", "workflowName": "CI",
             "startedAt": "2026-11-29T09:00:00Z", "completedAt": "2026-11-29T09:01:00Z",
             "detailsUrl": "https://github.com/acme/widgets/actions/runs/1/job/1"},
            {"__typename": "CheckRun", "name": "Test", "conclusion": "SUCCESS", "workflowName": "CI",
             "startedAt": "2026-11-29T09:05:00Z", "completedAt": "2026-11-29T09:09:00Z",
             "detailsUrl": "https://github.com/acme/widgets/actions/runs/2/job/1"},
        ]
        self.assertEqual(decide([verdict(T0, "clean")], checks), "review")

    def test_a_failed_check_that_is_not_required_is_ignored(self):
        self.assertEqual(decide([], "failed", required=["Test (ubuntu-latest)"]), "review")
        self.assertEqual(decide([], "failed", required=["test (windows-latest)"]), "fix-ci")

    def test_entry_lists_the_failed_check(self):
        forge = LoopForge([make_pr(checks=rollup("failed"))])
        entry = pr_state.summarize(forge, 7, ME, [])
        self.assertEqual((entry["action"], entry["ciState"], entry["ciFailing"]),
                         ("fix-ci", "failure", ["test (windows-latest)"]))


class NoUpdateTest(unittest.TestCase):
    """Without an update, the last verdict says who acts."""

    def test_after_each_verdict(self):
        expected = {"changes-requested": "address-gatekeeper", "approve": "merge"}
        for kind, action in expected.items():
            with self.subTest(kind=kind):
                self.assertEqual(decide([verdict(T0, kind)]), action)
        self.assertEqual(decide([verdict(T0, "clean")], "running"), "wait-ci")

    def test_ask_owner_then_owner_comment_is_review(self):
        # #113: an arbitration question parks the PR; the owner's answer is the update.
        self.assertEqual(decide([verdict(T0, "clean"), ask_owner(T1)], labels=["blocked:owner"]), "wait-owner")
        self.assertEqual(decide([verdict(T0, "clean"), ask_owner(T1), comment(T2, "Go with (b).")]), "review")


class MergeConditionTest(unittest.TestCase):
    """`merge` needs approve at the current head, green CI, no draft, no conflict, no blocked:owner."""

    APPROVED = [verdict(T0, "approve")]

    def test_approve_at_the_head_with_green_ci_merges(self):
        self.assertEqual(decide(self.APPROVED), "merge")
        self.assertEqual(decide(self.APPROVED, "green", required=["Test (ubuntu-latest)"]), "merge")

    def test_approve_at_an_old_head_is_review(self):
        self.assertEqual(decide([verdict(T0, "approve", OLD)]), "review")

    def test_owner_comment_after_approve_is_review(self):
        self.assertEqual(decide(self.APPROVED + [comment(T1, "Wait, also check X.")]), "review")

    def test_pending_or_missing_required_check_waits(self):
        self.assertEqual(decide(self.APPROVED, "running"), "wait-ci")
        self.assertEqual(decide(self.APPROVED, "green", required=["e2e"]), "wait-ci")

    def test_draft_conflict_blocked_owner_and_blocker_stop_the_merge(self):
        self.assertEqual(decide(self.APPROVED, draft=True), "draft")
        self.assertEqual(decide(self.APPROVED, mergeable=False), "resolve-conflict")
        self.assertEqual(decide(self.APPROVED, labels=["blocked:owner"]), "wait-owner")
        self.assertEqual(decide(self.APPROVED, blockers=[9]), "blocked")

    def test_answered_blocked_owner_still_blocks_the_merge_until_the_label_goes(self):
        comments = [ask_owner(T0), comment(T1, "Approved by me."), verdict(T2, "approve")]
        self.assertEqual(decide(comments, labels=["blocked:owner"]), "wait-owner")
        self.assertEqual(decide(comments), "merge")


class ArbitrationTest(unittest.TestCase):
    """#113: no round limit, no decline-counting rule. A dispute the gatekeeper
    does not accept becomes an `ask-owner` question; until then the PR stays on
    its verdict path."""

    def test_unresolved_finding_for_ten_rounds_stays_changes_requested(self):
        # AC: G1.1 stays unresolved for 10 rounds and the worker does not dispute
        # it. The PR keeps `changes-requested`; nothing parks it or asks the owner.
        comments = []
        for rnd in range(1, 11):
            comments.append(verdict(f"2026-11-29T1{rnd:02d}:00:00Z", "changes-requested", rnd=rnd))
            self.assertEqual(decide(list(comments)), "address-gatekeeper")

    def test_a_decline_is_not_an_action_anymore(self):
        # The old rule turned the second decline of one item into a gatekeeper
        # action; a decline is now just a dispute the gatekeeper settles.
        comments = [verdict(T0, "changes-requested"),
                    response(T1, 1, "- **G1.1** declined — out of scope"),
                    verdict(T2, "changes-requested", rnd=2),
                    response(T3, 2, "- **G1.1** declined — still out of scope")]
        self.assertEqual(decide(comments, labels=["worker:done"]), "review")

    def test_ask_owner_is_not_a_verdict(self):
        # The arbitration question parks the PR by its label, never by verdict
        # counting: without the label the worker still owes its answer.
        comments = [verdict(T0, "changes-requested"), ask_owner(T1)]
        self.assertEqual(decide(comments, labels=["blocked:owner"]), "wait-owner")
        self.assertEqual(decide(comments), "address-gatekeeper")

    def test_answered_ask_owner_returns_to_the_gatekeeper(self):
        # #113 G1.1: `changes-requested` -> worker response -> `ask-owner` ->
        # owner answer. `post_ask_owner` removed `worker:done`, so the pending
        # verdict would send the PR back to the worker; the answer returns it
        # to the gatekeeper even with `blocked:owner` still set.
        comments = [verdict(T0, "changes-requested"), response(T1), ask_owner(T2),
                    comment(T3, "Go with (b).")]
        self.assertEqual(decide(comments, labels=["blocked:owner"]), "review")

    def test_a_new_verdict_after_an_answered_ask_owner_goes_back_to_the_worker(self):
        # #113 round 2 (G1.1): the answer unblocks the pending verdict once.
        # After the gatekeeper posts a new `changes-requested`, the worker owes
        # that verdict again; the answered question must not loop to `review`.
        comments = [verdict(T0, "changes-requested"), response(T1), ask_owner(T2),
                    comment(T3, "Go with (b)."), verdict(T4, "changes-requested", rnd=2)]
        self.assertEqual(decide(comments), "address-gatekeeper")

    def test_no_round_limit(self):
        comments = []
        for rnd in range(1, 8):
            comments += [verdict(f"2026-11-29T1{rnd}:00:00Z", "changes-requested", rnd=rnd),
                         response(f"2026-11-29T1{rnd}:30:00Z", rnd, f"- **G{rnd}.1** fixed")]
        self.assertEqual(decide(comments, labels=["worker:done"]), "review")


class WaitTest(unittest.TestCase):
    def test_running_ci_waits_for_both_loops(self):
        for checks in ("running", "running_one"):
            with self.subTest(checks=checks):
                self.assertEqual(decide([comment(T3, "note")], checks), "wait-ci")

    def test_blocker_conflict_and_blocked_owner(self):
        self.assertEqual(decide(blockers=[9]), "blocked")
        self.assertEqual(decide(mergeable=False), "resolve-conflict")
        self.assertEqual(decide(labels=["blocked:owner"]), "wait-owner")


class QueueTest(unittest.TestCase):
    def test_action_sets_do_not_overlap(self):
        self.assertFalse(pr_state.GATEKEEPER_ACTIONS & pr_state.WORKER_ACTIONS)

    def test_one_failed_lookup_skips_only_that_pr(self):
        forge = LoopForge([make_pr(1), make_pr(2)])
        forge.fail.add(1)
        entries = pr_state.queue(forge, ME, [])
        self.assertEqual([(e["number"], e["action"]) for e in entries], [(1, "error"), (2, "review")])

    def test_only_my_open_non_draft_prs(self):
        forge = LoopForge([make_pr(1), make_pr(2, author="other"), make_pr(3, draft=True),
                           make_pr(4, merged_at="2026-11-01T00:00:00Z")])
        self.assertEqual([e["number"] for e in pr_state.queue(forge, ME, [])], [1])

    def test_entry_fields(self):
        forge = LoopForge([make_pr()])
        forge.comments[7] = [verdict(T0, "changes-requested", OLD), ask_owner(T1, OLD)]
        entry = pr_state.summarize(forge, 7, ME, [])
        # The ask-owner question is not a verdict: it adds no round and is not
        # the last verdict (#113).
        self.assertEqual((entry["round"], entry["reviewedHead"], entry["lastVerdict"], entry["ciState"]),
                         (2, OLD, "changes-requested", "success"))

    def test_open_blocker_of_a_closing_issue_parks_the_pr(self):
        forge = LoopForge([make_pr(body="Fixes #5")])
        forge.add_blocker(5, 9)
        self.assertEqual(pr_state.summarize(forge, 7, ME, [])["action"], "blocked")

    def test_a_closed_blocker_of_a_closing_issue_rebases_the_pr(self):
        forge = LoopForge([make_pr(body="Fixes #5")], [make_issue(5), make_issue(9, state="closed")])
        forge.add_blocker(5, 9)
        forge.behind[7] = 2
        forge.comments[7] = [verdict(T0, "clean")]
        self.assertEqual(pr_state.summarize(forge, 7, ME, [])["action"], "rebase")

    def test_a_link_that_closed_before_the_base_moved_is_not_rebase(self):
        # The blocker is closed, but the base never moved: nothing to rebase onto.
        forge = LoopForge([make_pr(body="Fixes #5")], [make_issue(5), make_issue(9, state="closed")])
        forge.add_blocker(5, 9)
        forge.comments[7] = [verdict(T0, "clean")]
        self.assertEqual(pr_state.summarize(forge, 7, ME, [])["action"], "review")

    def test_a_closed_blocker_without_a_clean_at_head_is_not_rebase(self):
        forge = LoopForge([make_pr(body="Fixes #5")], [make_issue(5), make_issue(9, state="closed")])
        forge.add_blocker(5, 9)
        self.assertEqual(pr_state.summarize(forge, 7, ME, [])["action"], "review")


class RebaseAfterBlockersTest(unittest.TestCase):
    """Issue #68: the exit of a parked PR. When every blocked-by link of a closing
    issue is closed, the newest `clean` marker is still at the head, and the head
    is behind the base, the worker rebases onto the base. No loop else acts on it."""

    def test_rebase_when_every_blocker_closed_at_the_clean_head(self):
        self.assertEqual(decide([verdict(T0, "clean")], all_blockers=[9], behind=2), "rebase")

    def test_an_unknown_behind_count_does_not_rebase(self):
        # A forge that cannot answer keeps the PR on its normal path.
        self.assertEqual(decide([verdict(T0, "clean")], all_blockers=[9]), "review")

    def test_a_link_that_closed_before_the_work_started_is_not_rebase(self):
        # The base has not moved, so there is nothing to rebase onto: the clean
        # verdict keeps its own place in the queue instead of looping on `rebase`.
        self.assertEqual(decide([verdict(T0, "clean")], all_blockers=[9], behind=0), "review")
        self.assertEqual(decide([verdict(T0, "clean")], "running", all_blockers=[9], behind=0), "wait-ci")

    def test_a_clean_after_a_real_rebase_is_not_a_second_rebase(self):
        # The worker rebased H1 onto the base and pushed H2, so H2 is up to date;
        # the gatekeeper's new `clean` at H2 goes to review, not to `rebase` again.
        comments = [verdict(T0, "clean", OLD), verdict(T1, "clean")]
        self.assertEqual(decide(comments, all_blockers=[9], behind=0), "review")

    def test_an_open_blocker_still_parks(self):
        self.assertEqual(decide([verdict(T0, "clean")], blockers=[9], all_blockers=[9]), "blocked")

    def test_no_link_never_rebases(self):
        self.assertEqual(decide([verdict(T0, "clean")]), "review")

    def test_a_clean_marker_at_an_old_head_is_not_rebase(self):
        self.assertEqual(decide([verdict(T0, "clean", OLD)], all_blockers=[9]), "review")

    def test_a_verdict_after_the_clean_is_not_rebase(self):
        comments = [verdict(T0, "clean"), verdict(T1, "changes-requested")]
        self.assertEqual(decide(comments, all_blockers=[9]), "address-gatekeeper")

    def test_blocked_owner_parks_over_rebase(self):
        self.assertEqual(decide([verdict(T0, "clean")], labels=["blocked:owner"], all_blockers=[9]), "wait-owner")

    def test_failing_ci_still_goes_first(self):
        self.assertEqual(decide([verdict(T0, "clean")], "failed", all_blockers=[9]), "fix-ci")

    def test_a_conflict_is_resolved_before_the_rebase(self):
        self.assertEqual(decide([verdict(T0, "clean")], mergeable=False, all_blockers=[9]), "resolve-conflict")

    def test_rebase_belongs_to_the_worker_only(self):
        self.assertIn("rebase", pr_state.WORKER_ACTIONS)
        self.assertNotIn("rebase", pr_state.GATEKEEPER_ACTIONS)


class NoEscalationMechanismTest(unittest.TestCase):
    """#113: the round-limit escalation mechanism stays out of the tree.

    The search patterns are assembled at runtime so this file does not match
    itself. `docs/decisions.md` and `RELEASE.md` are exempt (the issue's AC).
    The worker's own owner question keeps its historical contract (#108): the
    worker skill may use the old owner-question wording only on a line that
    also names the contract (`needs-owner`, `blocked:owner`, or
    `decision:owner`).
    """

    REPO = Path(__file__).resolve().parents[1]
    EXEMPT = {Path("docs/decisions.md"), Path("RELEASE.md")}
    WORKER_QUESTION = Path("skills/worker-loop/SKILL.md")
    OWNER_CONTRACT = ("needs-owner", "blocked:owner", "decision:owner")

    def _files(self, roots):
        for root in roots:
            for path in sorted((self.REPO / root).rglob("*")):
                if path.is_file() and path.suffix in (".py", ".md", ".yaml", ".yml"):
                    rel = path.relative_to(self.REPO)
                    if rel not in self.EXEMPT:
                        yield rel, path

    def _offenders(self, pat, roots):
        return [f"{rel}:{i}" for rel, path in self._files(roots)
                for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
                if pat.search(line)]

    def test_round_limit_names_are_gone(self):
        pat = re.compile("MAX_" + "ROUNDS|max_" + "rounds", re.I)
        self.assertEqual(self._offenders(pat, ("skills", "tests", "docs")), [],
                         "round-limit names found")

    def test_second_decline_rule_is_gone(self):
        pat = re.compile(r"declin\w*\s+the\s+same|declin\w*\s+twice|twice\s+declin|second\s+declin"
                         r"|second\s+rebuttal|second\s+dispute|restate\s+once", re.I)
        self.assertEqual(self._offenders(pat, ("skills",)), [],
                         "the second-decline rule is back in the skills")

    def test_owner_question_mechanism_is_gone(self):
        word = re.compile("esc" + "alate", re.I)
        label = "gatekeeper:esc" + "alated"
        offenders = []
        for rel, path in self._files(("skills", "tests")):
            for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if label.lower() in line.lower():
                    offenders.append(f"{rel}:{i}: {label}")
                elif word.search(line) and not (rel == self.WORKER_QUESTION
                                                and any(k in line for k in self.OWNER_CONTRACT)):
                    offenders.append(f"{rel}:{i}: {line.strip()[:80]}")
        self.assertEqual(offenders, [], "the owner-question mechanism is back:\n" + "\n".join(offenders))


if __name__ == "__main__":
    unittest.main()
