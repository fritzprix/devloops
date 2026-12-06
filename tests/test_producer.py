#!/usr/bin/env python3
"""Tests for the producer task schedule (producer.py) and issue filing (file_issue.py)."""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from devloops_lib import file_issue, loop_state, producer
from devloops_lib.config import DEFAULT_CONFIG
from tests.loop_fakes import LoopForge, make_issue

DAY = 86400


class StateDir(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"DEVLOOPS_STATE_DIR": str(Path(tmp.name))})
        env.start()
        self.addCleanup(env.stop)


class ScheduleTest(StateDir):
    def test_parse_period(self):
        for value, seconds in (("30s", 30), ("10m", 600), ("24h", DAY), ("7d", 7 * DAY), ("1w", 7 * DAY),
                               (90, 90), ("120", 120), ("", DAY), (None, DAY), ("bad", DAY)):
            with self.subTest(value=value):
                self.assertEqual(producer.parse_period(value), seconds)

    def test_most_overdue_task_first_and_per_task_periods(self):
        cfg = {"producer": {"tasks": ["security", "cleanup"], "default_period": "1d", "task_periods": {"cleanup": "7d"}}}
        now = 100 * DAY
        state = {"lastRun": {"security": now - 2 * DAY, "cleanup": now - 3 * DAY}}
        self.assertEqual(producer.select_next_task(cfg, state, now), "security")
        state["lastRun"]["cleanup"] = now - 9 * DAY
        self.assertEqual(producer.select_next_task(cfg, state, now), "cleanup")
        self.assertIsNone(producer.select_next_task(cfg, {"lastRun": {"security": now, "cleanup": now}}, now))

    def test_done_records_the_run_in_loop_state(self):
        producer.mark_task_done("security", now=1234)
        self.assertEqual(loop_state.load("producer"), {"lastRun": {"security": 1234}})

    def test_cli(self):
        with patch.object(producer, "load_config", return_value={"producer": {"tasks": ["e2e"]}}):
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(producer.main(["--next"]), 0)
                self.assertEqual(producer.main(["--done", "e2e"]), 0)
                self.assertEqual(producer.main(["--next"]), 1)
        self.assertEqual(out.getvalue().split(), ["e2e", "DONE:", "e2e", "NOOP"])
        with patch.object(producer, "load_config", return_value={"producer": {"tasks": ["e2e", "security"]}}):
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(producer.main(["--status"]), 0)
        status = json.loads(out.getvalue())
        self.assertEqual((list(status["lastRun"]), status["due"]), (["e2e"], ["security"]))


class FileIssueTest(unittest.TestCase):
    def finding(self, key, task="security"):
        return {"task": task, "key": key, "title": f"Finding {key}", "body": "Details."}

    def test_creates_issues_with_the_fingerprint_and_producer_labels(self):
        forge = LoopForge()
        result = file_issue.file_producer_issues(forge, [self.finding("a")], "security", DEFAULT_CONFIG, create=True)
        fp = producer.compute_fingerprint("security", "a")
        self.assertEqual(forge.created[0]["labels"], ["auto:producer", "auto:security"])
        self.assertTrue(forge.created[0]["body"].endswith(f"<!-- producer:fp={fp} -->\n"))
        self.assertEqual(len(result["created"]), 1)

    def test_known_fingerprint_in_an_open_or_closed_issue_is_skipped(self):
        fp = producer.compute_fingerprint("security", "a")
        forge = LoopForge(issues=[make_issue(1, state="closed", body=f"x\n<!-- producer:fp={fp} -->")])
        result = file_issue.file_producer_issues(forge, [self.finding("a"), self.finding("a")], "security",
                                                 DEFAULT_CONFIG, create=True)
        self.assertEqual((forge.created, len(result["skipped"])), ([], 2))

    def test_cap_per_run_and_per_task(self):
        findings = [self.finding(k) for k in "abcde"]
        result = file_issue.file_producer_issues(LoopForge(), findings, "security", DEFAULT_CONFIG)
        self.assertEqual((len(result["created"]), result["cap"], result["dry_run"]), (3, 3, True))
        cfg = {"producer": {"task_max_new_issues": {"security": 1}}}
        self.assertEqual(file_issue.max_new_issues("security", cfg), 1)
        self.assertEqual(file_issue.max_new_issues("security", cfg, override=4), 4)

    def test_dry_run_creates_nothing(self):
        forge = LoopForge()
        with redirect_stdout(io.StringIO()):
            self.assertEqual(file_issue.main(["--task", "e2e", "--key", "k", "--title", "T"], forge=forge), 0)
        self.assertEqual(forge.created, [])


if __name__ == "__main__":
    unittest.main()
