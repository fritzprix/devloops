#!/usr/bin/env python3
"""Tests for doctor.py: config init, skills layout, forge auth, and labels."""
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from devloops_lib import doctor
from devloops_lib.config import CONFIG_NAME, DEFAULT_CONFIG
from devloops_lib.forge.models import AuthStatus
from devloops_lib.markers import LABELS


class LabelForge:
    def __init__(self, labels=(), auth=True):
        self.labels = set(labels)
        self.auth = auth

    def auth_check(self):
        return AuthStatus(ok=self.auth, output="logged in" if self.auth else "not logged in")

    def list_labels(self):
        return sorted(self.labels)

    def ensure_label(self, name, *, color="ededed", description=""):
        self.labels.add(name)


def quiet(fn, *args, **kwargs):
    out = io.StringIO()
    with redirect_stdout(out):
        result = fn(*args, **kwargs)
    return result, out.getvalue()


class ForgeCheckTest(unittest.TestCase):
    def check(self, forge, ensure=False):
        return quiet(doctor.check_forge, DEFAULT_CONFIG, ensure, get_forge=lambda cfg: forge)

    def test_missing_labels_fail_and_name_the_fix(self):
        ok, out = self.check(LabelForge(["approved"]))
        self.assertFalse(ok)
        self.assertIn("blocked:owner", out)
        self.assertIn("doctor.py --labels", out)

    def test_labels_flag_creates_the_missing_labels(self):
        forge = LabelForge(["approved"])
        ok, _ = self.check(forge, ensure=True)
        self.assertTrue(ok)
        self.assertEqual(forge.labels, set(LABELS))

    def test_auth_failure_fails(self):
        self.assertFalse(self.check(LabelForge(LABELS, auth=False))[0])

    def test_detection_error_fails(self):
        def boom(cfg):
            raise RuntimeError("no remote")
        ok, out = quiet(doctor.check_forge, DEFAULT_CONFIG, False, get_forge=boom)
        self.assertFalse(ok)
        self.assertIn("no remote", out)


class LayoutTest(unittest.TestCase):
    def test_skills_side_by_side(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing = doctor.SKILLS[-1]
            for name in doctor.SKILLS[:-1]:
                (root / name).mkdir()
                (root / name / "SKILL.md").write_text("x", encoding="utf-8")
            ok, out = quiet(doctor.check_skills, root)
            self.assertFalse(ok)
            self.assertIn(missing, out)
            (root / missing).mkdir()
            (root / missing / "SKILL.md").write_text("x", encoding="utf-8")
            self.assertTrue(quiet(doctor.check_skills, root)[0])

    def test_the_repository_layout_passes(self):
        self.assertTrue(quiet(doctor.check_skills)[0])

    def test_init_copies_the_template_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".git").mkdir()
            quiet(doctor.init_config, root)
            dest = root / CONFIG_NAME
            self.assertTrue(dest.is_file())
            dest.write_text("project:\n  base_branch: dev\n", encoding="utf-8")
            quiet(doctor.init_config, root)
            self.assertIn("dev", dest.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
