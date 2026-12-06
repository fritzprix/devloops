#!/usr/bin/env python3
"""Tests for automatic agent slot check-ins."""
from __future__ import annotations

import multiprocessing
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from devloops_lib.config import AGENT_ID_ENV, get_state_path
from devloops_lib.sessions import (
    _atomic_write_json,
    _exclusive,
    CheckinError,
    acquire_checkin,
    is_checkin_stale,
    load_checkins,
    release_checkin,
)


def _acquire_in_child(loop_dir: str, session: str, out: multiprocessing.Queue) -> None:
    try:
        root = Path(__file__).resolve().parent.parent
        env = {
            "LOOP_STATE_DIR": loop_dir,
            "DEVLOOPS_SESSION_ID": session,
            "PYTHONPATH": str(root / "skills" / "loop-shared" / "scripts"),
        }
        with patch.dict(os.environ, env, clear=False):
            out.put(acquire_checkin(None, Path(loop_dir) / "checkins.json", session=session))
    except Exception as exc:
        out.put(exc)


class SessionsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "worker-loop"
        self.root.mkdir(parents=True)
        self.checkins = self.root / "checkins.json"
        self.env = {"LOOP_STATE_DIR": str(self.root.parent / "worker-loop")}

    def test_two_sessions_get_distinct_slots(self):
        with patch.dict(os.environ, {"LOOP_STATE_DIR": str(self.root)}, clear=True):
            # TTL-only holders (no pid): avoid fake PIDs that may be alive on some hosts.
            a = acquire_checkin(None, self.checkins, session="session-a", holder=None)
            b = acquire_checkin(None, self.checkins, session="session-b", holder=None)
        self.assertEqual(a, "default")
        self.assertEqual(b, "default-2")

    def test_stale_slot_reclaimed(self):
        stale = {"host": "x", "sessionKey": "gone", "startedAt": 1, "pid": 999999}
        self.checkins.write_text('{"default": ' + __import__("json").dumps(stale) + "}", encoding="utf-8")
        self.assertTrue(is_checkin_stale(stale))
        with patch.dict(os.environ, {"LOOP_STATE_DIR": str(self.root)}, clear=True):
            slot = acquire_checkin(None, self.checkins, session="new", holder=os.getpid())
        self.assertEqual(slot, "default")

    def test_explicit_agent_id_respected(self):
        with patch.dict(os.environ, {"LOOP_STATE_DIR": str(self.root)}, clear=True):
            slot = acquire_checkin("worker-a", self.checkins, session="s1", holder=os.getpid())
            self.assertEqual(slot, "worker-a")
            self.assertEqual(os.environ[AGENT_ID_ENV], "worker-a")

    def test_release_frees_slot(self):
        with patch.dict(os.environ, {"LOOP_STATE_DIR": str(self.root)}, clear=True):
            acquire_checkin(None, self.checkins, session="s1", holder=os.getpid())
            self.assertTrue(release_checkin("default", self.checkins, session="s1", holder=os.getpid()))
            self.assertEqual(load_checkins(self.checkins), {})

    def test_concurrent_acquire_distinct_slots(self):
        ctx = multiprocessing.get_context("spawn")
        q: multiprocessing.Queue = ctx.Queue()
        root = str(self.root)
        procs = [
            ctx.Process(target=_acquire_in_child, args=(root, f"s{i}", q))
            for i in range(2)
        ]
        env_patch = patch.dict(os.environ, {"LOOP_STATE_DIR": root}, clear=False)
        for p in procs:
            p.start()
        for p in procs:
            p.join(timeout=30)
            self.assertEqual(p.exitcode, 0)
        results = [q.get(timeout=5) for _ in procs]
        for item in results:
            self.assertIsInstance(item, str)
        self.assertNotEqual(results[0], results[1])

    def test_checkin_scopes_state_path(self):
        with patch.dict(os.environ, {"LOOP_STATE_DIR": str(self.root)}, clear=True):
            acquire_checkin(None, self.checkins, session="scoped", holder=None)
            path = get_state_path("worker-loop")
        self.assertEqual(path.parent.name, "default")
        self.assertEqual(path.parent.parent.name, "agents")



class ExclusiveCheckinLockTest(unittest.TestCase):
    """_exclusive must treat Windows PermissionError as a busy lock, not a crash."""

    def test_permission_error_on_open_is_retried(self):
        real_open = os.open
        calls = []

        def flaky_open(path, flags, mode=0o777):
            calls.append(path)
            if len(calls) == 1:
                raise PermissionError(13, "Permission denied", path)
            return real_open(path, flags, mode)

        with tempfile.TemporaryDirectory() as tmp:
            lock = Path(tmp) / "checkins.json.lock"
            with patch("devloops_lib.sessions.os.open", side_effect=flaky_open):
                with _exclusive(lock):
                    self.assertTrue(lock.exists())
        self.assertEqual(len(calls), 2)

    def test_permission_error_on_unlink_is_retried(self):
        real_unlink = Path.unlink
        calls = 0

        def flaky_unlink(path_self, *args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise PermissionError(13, "sharing violation")
            return real_unlink(path_self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            lock = Path(tmp) / "checkins.json.lock"
            with patch.object(Path, "unlink", flaky_unlink):
                with _exclusive(lock):
                    self.assertTrue(lock.exists())
            self.assertFalse(lock.exists())
        self.assertEqual(calls, 2)

    def test_atomic_write_json_retries_replace_on_permission_error(self):
        real_replace = Path.replace
        calls = 0

        def flaky_replace(path_self, target):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise PermissionError(13, "sharing violation")
            return real_replace(path_self, target)

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "checkins.json"
            with patch.object(Path, "replace", flaky_replace):
                _atomic_write_json(target, {"default": {"sessionKey": "s1"}})
            self.assertEqual(load_checkins(target), {"default": {"sessionKey": "s1"}})
        self.assertEqual(calls, 2)

    def test_release_checkin_skips_lock_when_file_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            checkins = Path(tmp) / "checkins.json"
            self.assertFalse(release_checkin("race", checkins, session="s1", holder=None))
            self.assertFalse(checkins.with_name("checkins.json.lock").exists())


if __name__ == "__main__":
    unittest.main()
