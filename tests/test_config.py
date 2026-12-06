#!/usr/bin/env python3
"""Tests for devloops_lib/config.py."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from devloops_lib import config

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "skills" / "loop-shared" / "assets" / "devloops.config.yaml"


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp_dir = Path(self._tmp.name).resolve()

    def test_template_has_exactly_the_default_keys(self):
        parsed = config.parse_yaml_subset(TEMPLATE.read_text(encoding="utf-8"))
        self.assertEqual(parsed, config.DEFAULT_CONFIG)

    def test_parse_yaml_subset(self):
        parsed = config.parse_yaml_subset(
            "# comment\nproject:\n  base_branch: develop\ncommands:\n  test: pytest -q  # note\n"
            "gatekeeper:\n  required_checks: [lint, \"test (3.10)\"]\nlist:\n  - a\n  - b\nflag: true\n"
        )
        self.assertEqual(parsed["project"]["base_branch"], "develop")
        self.assertEqual(parsed["commands"]["test"], "pytest -q")
        self.assertEqual(parsed["gatekeeper"]["required_checks"], ["lint", "test (3.10)"])
        self.assertEqual(parsed["list"], ["a", "b"])
        self.assertIs(parsed["flag"], True)

    def test_load_walks_up_and_merges_defaults(self):
        nested = self.tmp_dir / "a" / "b"
        nested.mkdir(parents=True)
        (self.tmp_dir / config.CONFIG_NAME).write_text("commands:\n  test: npm test\n", encoding="utf-8")
        cfg = config.load_config(start_dir=nested)
        self.assertEqual(cfg["commands"]["test"], "npm test")
        self.assertEqual(cfg["project"]["base_branch"], "main")
        self.assertEqual(cfg["state_dir"], ".devloops")

    def test_defaults_when_missing(self):
        self.assertEqual(config.load_config(start_dir=self.tmp_dir), config.DEFAULT_CONFIG)

    def test_required_checks_must_be_names(self):
        self.assertEqual(config.validate_required_checks({"gatekeeper": {"required_checks": [" ci "]}}), ["ci"])
        for bad in ("ci", [""], [1], None):
            with self.subTest(value=bad), self.assertRaises(config.ConfigError):
                config.validate_required_checks({"gatekeeper": {"required_checks": bad}})

    def test_base_branch_must_be_set(self):
        self.assertEqual(config.base_branch({"project": {"base_branch": "develop"}}), "develop")
        with self.assertRaises(config.ConfigError):
            config.base_branch({"project": {"base_branch": ""}})

    def test_worktree_resolves_to_main_checkout(self):
        def git(*args, cwd):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                            "-c", "commit.gpgsign=false", *args], cwd=cwd, check=True, capture_output=True)

        main = self.tmp_dir / "proj"
        main.mkdir()
        git("init", "-q", cwd=main)
        (main / config.CONFIG_NAME).write_text("state_dir: .custom\n", encoding="utf-8")
        git("add", config.CONFIG_NAME, cwd=main)
        git("commit", "-q", "-m", "init", cwd=main)
        wt = self.tmp_dir / "wt"
        git("worktree", "add", "-q", "--detach", str(wt), "HEAD", cwd=main)
        nested = wt / "sub"
        nested.mkdir()
        self.assertEqual(config.find_project_root(nested), main.resolve())
        self.assertEqual(config.find_config_file(wt), (main / config.CONFIG_NAME).resolve())
        self.assertEqual(config.get_state_dir(start_dir=wt), (main / ".custom").resolve())


class ConfigErrorTest(unittest.TestCase):
    def test_unreadable_config_raises_instead_of_using_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / config.CONFIG_NAME
            path.write_bytes(b"project:\n  base_branch: \xff\xfe\n")  # not UTF-8
            with self.assertRaises(config.ConfigError):
                config.load_config(start_dir=tmp)
            path.write_text("gatekeeper:\n  required_checks: ci\n", encoding="utf-8")
            with self.assertRaises(config.ConfigError):
                config.load_config(start_dir=tmp)

    def test_entry_points_exit_3_not_1_on_a_broken_config(self):
        # Exit 1 means NOOP to the gates, so a broken config must not look like "nothing to do".
        skills = ROOT / "skills"
        scripts = [
            [skills / "worker-loop" / "scripts" / "tick_gate.py", "--lock"],
            [skills / "worker-loop" / "scripts" / "next_item.py"],
            [skills / "gatekeeper-loop" / "scripts" / "next_item.py"],
            [skills / "gatekeeper-loop" / "scripts" / "tick_lock.py", "--lock"],
            [skills / "producer-loop" / "scripts" / "producer_gate.py", "--next"],
            [skills / "pm-loop" / "scripts" / "pm.py", "plan"],
            [skills / "qa-loop" / "scripts" / "qa_queue.py", "merged"],
        ]
        env = {k: v for k, v in os.environ.items() if not k.startswith("DEVLOOPS_")}
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / ".git").mkdir()
            (Path(tmp) / config.CONFIG_NAME).write_text("gatekeeper:\n  required_checks: ci\n", encoding="utf-8")
            for argv in scripts:
                with self.subTest(script=f"{argv[0].parents[1].name}/{argv[0].name}"):
                    result = subprocess.run([sys.executable, *map(str, argv)], cwd=tmp, env=env,
                                            capture_output=True, text=True, timeout=60)
                    self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
                    self.assertIn("required_checks", result.stderr)


class BoardDecisionTest(unittest.TestCase):
    def test_unset_board_warns(self):
        self.assertEqual([lvl for lvl, _ in config.board_decision_issues(config.DEFAULT_CONFIG)], ["warn"])

    def test_unknown_provider_fails(self):
        self.assertEqual(config.board_decision_issues({"board": {"provider": "trello"}})[0][0], "fail")

    def test_unconfirmed_provider_warns(self):
        self.assertEqual(config.board_decision_issues({"board": {"provider": "forge"}})[0][0], "warn")

    def test_confirmed_board_has_no_issues(self):
        self.assertEqual(config.board_decision_issues({"board": {"provider": "forge", "confirmed": True}}), [])


if __name__ == "__main__":
    unittest.main()
