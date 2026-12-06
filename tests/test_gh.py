#!/usr/bin/env python3
"""Tests for the gh helper that the GitHub adapter uses."""
import unittest
from unittest.mock import MagicMock, patch

from devloops_lib.gh import GhError, gh


class GhHelperTest(unittest.TestCase):
    def test_gh_success_returns_stdout(self):
        with patch("devloops_lib.gh.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout='{"login": "testuser"}\n', stderr="")
            out = gh("api", "user")
            self.assertEqual(out, '{"login": "testuser"}\n')
            mock_run.assert_called_once_with(
                ["gh", "api", "user"], capture_output=True, text=True, encoding="utf-8"
            )

    def test_gh_nonzero_exit_raises_gh_error(self):
        with patch("devloops_lib.gh.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=1, stdout="", stderr="authentication failed")
            with self.assertRaises(GhError) as cm:
                gh("repo", "view")
            self.assertIn("authentication failed", str(cm.exception))
            self.assertIn("code 1", str(cm.exception))

    def test_gh_command_not_found_raises_gh_error(self):
        with patch("devloops_lib.gh.subprocess.run", side_effect=FileNotFoundError("gh not found")):
            with self.assertRaises(GhError) as cm:
                gh("repo", "view")
            self.assertIn("Failed to execute gh", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
