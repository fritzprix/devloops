#!/usr/bin/env python3
"""Tests for pm-loop: invocation, budget, cascade, pipeline counters, and closable issues."""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from devloops_lib import pm, pm_pipeline
from devloops_lib.config import DEFAULT_CONFIG
from devloops_lib.issue_close import closable_issues, issue_numbers_linked
from devloops_lib.pm_command import parse_pm_invoke
from devloops_lib.pm_schedule import cascade_plan
from tests.loop_fakes import LoopForge, make_issue, make_pr, rollup

CFG = DEFAULT_CONFIG


class InvokeTest(unittest.TestCase):
    def test_parse(self):
        parsed = parse_pm_invoke("/pm-loop 10m slots: 3 delegation: claude")
        self.assertEqual((parsed.action, parsed.interval_seconds, parsed.slots, parsed.delegation),
                         ("tick", 600, 3, "claude"))
        self.assertEqual(parse_pm_invoke("/pm-loop stop").action, "stop")
        self.assertEqual(parse_pm_invoke("/pm-loop status").action, "status")
        with self.assertRaises(ValueError):
            parse_pm_invoke("/pm-loop slots: 0")


class CascadeTest(unittest.TestCase):
    def test_no_work_no_cascade(self):
        self.assertEqual(cascade_plan(slots=3, pipeline={}), [])

    def test_extra_slots_go_to_the_worker(self):
        plan = cascade_plan(slots=4, pipeline={"approvedIssues": 5, "prsNeedingReview": 1})
        self.assertEqual([(p["role"], p["slots"]) for p in plan], [("gatekeeper-loop", 1), ("worker-loop", 3)])

    def test_a_small_budget_rotates_so_no_role_starves(self):
        pipeline = {"approvedIssues": 1, "prsNeedingReview": 1, "mergedToTest": 1, "producerDue": 1}
        state = {}
        roles = [cascade_plan(slots=1, pipeline=pipeline, state=state)[0]["role"] for _ in range(4)]
        self.assertEqual(roles, ["gatekeeper-loop", "worker-loop", "qa-loop", "producer-loop"])


class PipelineTest(unittest.TestCase):
    def test_counters_use_the_loop_deciders(self):
        forge = LoopForge(
            prs=[make_pr(1, checks=rollup("failed")),     # fix-ci: worker
                 make_pr(2, checks=rollup("green")),      # review: gatekeeper
                 make_pr(3, checks=rollup("running")),    # wait-ci: nobody
                 make_pr(4, merged_at="2026-11-05T00:00:00Z")],
            issues=[make_issue(10), make_issue(11, labels=())],
        )
        with patch.object(pm_pipeline.loop_state, "load", return_value={"mergedCursor": "2026-11-01T00:00:00Z"}):
            counters = pm_pipeline.fetch_pipeline(forge, CFG)
        self.assertEqual(counters, {"approvedIssues": 1, "prsNeedingWorker": 1, "prsNeedingReview": 1,
                                    "mergedToTest": 1})

    def test_blocked_owner_items_count_nowhere(self):
        # #108: the PM counters reuse the loop deciders, so a blocked:owner
        # issue or PR counts in no PM queue.
        forge = LoopForge(
            prs=[make_pr(5, labels=("blocked:owner",), checks=rollup("green"))],
            issues=[make_issue(12, labels=("approved", "blocked:owner"))],
        )
        with patch.object(pm_pipeline.loop_state, "load", return_value={"mergedCursor": "2026-11-01T00:00:00Z"}):
            counters = pm_pipeline.fetch_pipeline(forge, CFG)
        self.assertEqual(counters, {"approvedIssues": 0, "prsNeedingWorker": 0, "prsNeedingReview": 0,
                                    "mergedToTest": 0})


class CloseTest(unittest.TestCase):
    def test_only_closing_keywords_link_issues(self):
        self.assertEqual(issue_numbers_linked({"body": "Fixes #3. Refs #4.", "title": "x"}), {3})

    def test_merged_work_closes_its_open_issue(self):
        issues = [{"number": 3, "state": "OPEN"}, {"number": 4, "state": "OPEN"}]
        items = [{"body": "Closes #3", "merged": True}, {"body": "Closes #4", "merged": False}]
        closable = closable_issues(issues, items, definition_of_done={"signals": ["merged_pr"]})
        self.assertEqual([c["issueNumber"] for c in closable], [3])


class CliTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"DEVLOOPS_STATE_DIR": str(Path(tmp.name))})
        env.start()
        self.addCleanup(env.stop)
        cfg = patch.object(pm, "load_config", return_value=CFG)
        cfg.start()
        self.addCleanup(cfg.stop)

    def run_pm(self, *args):
        out = io.StringIO()
        with redirect_stdout(out):
            code = pm.main(list(args))
        return code, json.loads(out.getvalue()) if code == 0 else None

    def test_budget_is_asked_once_then_kept(self):
        code, result = self.run_pm("invoke", "/pm-loop 10m")
        self.assertEqual((code, result["promptsNeeded"]), (0, ["slots", "delegation"]))
        self.run_pm("budget-answer", "--field", "slots", "--value", "2")
        self.run_pm("budget-answer", "--field", "delegation", "--value", "claude")
        _, status = self.run_pm("invoke", "/pm-loop status")
        self.assertTrue(status["budget"]["complete"])
        self.assertTrue(status["exclusivity"]["pmSchedulerActive"])
        _, stopped = self.run_pm("invoke", "/pm-loop stop")
        self.assertIsNone(stopped["scheduler"])

    def test_bad_input_is_a_usage_error(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(pm.main(["budget-answer", "--field", "delegation", "--value", "nope"]), 2)
            self.assertEqual(pm.main(["close", "--board-json", "[]"]), 2)

    def test_plan_counts_the_due_producer_task_and_never_merges(self):
        with patch("devloops_lib.forge.get_forge", return_value=LoopForge()):
            code, plan = self.run_pm("plan")
        self.assertEqual(code, 0)
        self.assertEqual(plan["pipeline"]["producerDue"], 1)
        self.assertEqual([c["role"] for c in plan["cascade"]], ["producer-loop"])
        self.assertTrue(plan["constraints"]["neverMerge"])
        self.assertIn("qa-loop", plan["roleSkills"])

    def test_profile_write(self):
        code, result = self.run_pm("profile", "--write", "--signals-json", '{"hasCi": true}')
        self.assertEqual((code, result["projectProfile"]["projectType"], result["inductionRequired"]),
                         (0, "software", False))
        self.assertEqual(result["projectProfile"]["humanOnly"], ["approved"])


if __name__ == "__main__":
    unittest.main()
