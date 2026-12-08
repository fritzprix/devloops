#!/usr/bin/env python3
"""Tests for paths, JSON files, the mutex, claims, slots, and session identity."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from devloops_lib import worker_claims
from devloops_lib import worker_slots
from devloops_lib import worker_state
from devloops_lib.worker_state import Owner

# The reader in test_write_succeeds_while_a_reader_holds_the_file_open waits for a
# blocked rename; a rename that is never blocked is a failure, not a slow test.
READER_HOLD_TIMEOUT_SECONDS = 10.0


class WorkerStateTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.claims = self.root / "slots.json"

    def hold(self, worker):
        """Give `worker` a live lease (this process's PID), as a running tick has."""
        return worker_slots.acquire_slot(
            Owner(f"session:{worker}", "session", os.getpid(), None, True), "tick-token", worker,
            path=self.claims,
        )

    def test_records_are_keyed_per_worker(self):
        with patch.dict(os.environ, {"DEVLOOPS_STATE_DIR": str(self.root)}):
            self.assertNotEqual(worker_slots.slots_path(), self.root / "worker" / "slots.json")
            worker_slots.set_current("worker", {"ref": "issue:1"})
            worker_slots.set_current("worker-2", {"ref": "issue:2"})
            self.assertEqual(worker_slots.get_current("worker"), {"ref": "issue:1"})
            self.assertEqual(worker_slots.get_current("worker-2"), {"ref": "issue:2"})

    def test_worker_name_validation(self):
        self.assertEqual(worker_state.worker_name("worker-2"), "worker-2")
        for bad in ("../x", "Worker", "", "a b"):
            with self.assertRaises(ValueError):
                worker_state.worker_name(bad or "-")

    def test_claim_is_exclusive(self):
        self.hold("worker")
        self.hold("worker-2")
        self.assertIsNone(worker_claims.claim("worker", "issue:1", self.claims, token="tick-token"))
        self.assertIsNone(worker_claims.claim("worker", "issue:1", self.claims, token="tick-token"))
        self.assertEqual(worker_claims.claim("worker-2", "issue:1", self.claims, token="tick-token"), "worker")
        self.assertIsNone(worker_claims.claim("worker-2", "issue:2", self.claims, token="tick-token"))

    def test_release_only_by_holder(self):
        self.hold("worker")
        self.hold("worker-2")
        worker_claims.claim("worker", "pr:5", self.claims, token="tick-token")
        self.assertFalse(worker_claims.release("worker-2", "pr:5", self.claims, token="tick-token"))
        self.assertTrue(worker_claims.release("worker", "pr:5", self.claims, token="tick-token"))
        self.assertIsNone(worker_claims.claim("worker-2", "pr:5", self.claims, token="tick-token"))

    def test_claimed_by_other(self):
        self.hold("worker")
        worker_claims.claim("worker", "issue:7", self.claims, token="tick-token")
        claims = worker_claims.load_claims(self.claims)
        self.assertIsNone(worker_claims.claimed_by_other(claims, "issue:7", "worker"))
        self.assertEqual(worker_claims.claimed_by_other(claims, "issue:7", "worker-2"), "worker")
        self.assertIsNone(worker_claims.claimed_by_other(claims, "issue:8", "worker-2"))

    def test_invalid_ref_is_rejected(self):
        with self.assertRaises(ValueError):
            worker_claims.claim("worker", "2547", self.claims, token="tick-token")

    def test_atomic_write_leaves_no_temp_files(self):
        worker_state.atomic_write_json(self.claims, {"a": 1})
        self.assertEqual(json.loads(self.claims.read_text(encoding="utf-8")), {"a": 1})
        self.assertEqual([p.name for p in self.root.iterdir()], ["slots.json"])

    def test_write_waits_for_a_reader_that_holds_the_file(self):
        # a reader holding the target open makes `os.replace` fail with
        # PermissionError on Windows until it closes. The write waits it out.
        real_replace = os.replace
        blocked = []

        def replace_once_blocked(src, dst):
            if not blocked:
                blocked.append(dst)
                raise PermissionError(13, "Access is denied")
            return real_replace(src, dst)

        with patch.object(worker_state.os, "replace", replace_once_blocked):
            worker_state.atomic_write_json(self.claims, {"a": 2})

        self.assertEqual(json.loads(self.claims.read_text(encoding="utf-8")), {"a": 2})
        self.assertEqual([p.name for p in self.root.iterdir()], ["slots.json"])

    def test_write_fails_when_the_file_never_closes(self):
        # The retry is bounded: a handle that never closes is still an error, and
        # it leaves neither a half-written target nor a temp file behind.
        with (
            patch.object(worker_state, "REPLACE_RETRY_ATTEMPTS", 3),
            patch.object(worker_state, "REPLACE_RETRY_SECONDS", 0),
            patch.object(worker_state.os, "replace", side_effect=PermissionError(13, "Access is denied")),
        ):
            with self.assertRaises(PermissionError):
                worker_state.atomic_write_json(self.claims, {"a": 1})

        self.assertFalse(self.claims.exists())
        self.assertEqual(list(self.root.iterdir()), [])

    @unittest.skipUnless(sys.platform == "win32", "only Windows holds a rename back")
    def test_write_succeeds_while_a_reader_holds_the_file_open(self):
        # The real shape of a reader opens the file, reads it and closes it.
        # On Windows that handle blocks the rename, so the write waits it out.
        # The reader closes only after a rename has been blocked, so the test cannot
        # pass without exercising the retry. A handle held for the whole call is a
        # different case and still raises (test_write_fails_when_the_file_never_closes).
        worker_state.atomic_write_json(self.claims, {"a": 1})
        blocked = threading.Event()
        reading = threading.Event()
        reader_problems: list[str] = []
        real_replace = os.replace

        def replace_reporting_the_block(src, dst):
            try:
                real_replace(src, dst)
            except PermissionError:
                blocked.set()
                raise

        def read_once():
            try:
                with self.claims.open("rb") as handle:
                    reading.set()
                    json.load(handle)  # a partial file would raise here
                    # Close only after a rename has been blocked, so a passing write
                    # proves the retry waited for this reader.
                    if not blocked.wait(READER_HOLD_TIMEOUT_SECONDS):
                        reader_problems.append("no rename was blocked while the file was open")
            except BaseException as e:  # reported by the assertions below
                reader_problems.append(repr(e))

        reader = threading.Thread(target=read_once)
        reader.start()
        try:
            self.assertTrue(reading.wait(5), "the reader never opened the file")
            with patch.object(worker_state.os, "replace", replace_reporting_the_block):
                worker_state.atomic_write_json(self.claims, {"a": 2})
        finally:
            reader.join()

        self.assertEqual(reader_problems, [])
        self.assertTrue(blocked.is_set(), "the write never had to wait for the reader")
        self.assertEqual(json.loads(self.claims.read_text(encoding="utf-8")), {"a": 2})

    def test_read_json_tolerates_utf8_bom(self):
        payload = {"scheduler": {"kind": "scheduled_task", "id": "abc"}, "skipped": {"2390": "blocked"}}
        self.claims.write_bytes(b"\xef\xbb\xbf" + json.dumps(payload).encode("utf-8"))
        self.assertEqual(worker_state.read_json(self.claims), payload)

    def test_read_json_raises_on_corrupt_existing_file(self):
        # an existing file we cannot parse must raise, not return {} —
        # otherwise the next save silently wipes it.
        self.claims.write_text('{"current": "pr:1", broken', encoding="utf-8")
        with self.assertRaises(worker_state.StateFileCorrupt):
            worker_state.read_json(self.claims)

    def test_read_json_raises_on_non_object_json(self):
        self.claims.write_text("[1, 2]", encoding="utf-8")
        with self.assertRaises(worker_state.StateFileCorrupt):
            worker_state.read_json(self.claims)

    def test_read_json_missing_file_is_empty(self):
        self.assertEqual(worker_state.read_json(self.claims), {})

    def test_legacy_skipped_entry_loads_and_is_ignored(self):
        # #112/D-022: the old worker `skipped` state is gone. A state file that
        # still carries it loads without an error and no consumer sees it.
        self.hold("worker")
        data = json.loads(self.claims.read_text(encoding="utf-8"))
        data["skipped"] = {"2390": {"reason": "old skip", "updatedAt": "2026-11-27T00:00:00Z"}}
        self.claims.write_text(json.dumps(data, indent=2), encoding="utf-8")
        self.assertEqual(sorted(worker_slots.load_records(self.claims)), ["worker"])
        with patch.dict(os.environ, {"DEVLOOPS_STATE_DIR": str(self.root)}):
            status = worker_state.status()
        self.assertIn("worker", status["workers"])
        self.assertNotIn("skipped", status["workers"])

    def test_a_write_never_re_persists_a_legacy_skipped_key(self):
        # #112/D-022: load_records strips the legacy top-level `skipped` entry
        # and so do writes: `update()` — and every write that goes through it,
        # `acquire_slot` included — drops the dead key instead of saving it back.
        self.hold("worker")
        data = json.loads(self.claims.read_text(encoding="utf-8"))
        data["skipped"] = {"2390": {"reason": "old skip", "updatedAt": "2026-11-27T00:00:00Z"}}
        self.claims.write_text(json.dumps(data, indent=2), encoding="utf-8")
        worker_slots.update(lambda records: None, self.claims)
        self.assertNotIn("skipped", json.loads(self.claims.read_text(encoding="utf-8")))
        data = json.loads(self.claims.read_text(encoding="utf-8"))
        data["skipped"] = {"2390": {"reason": "old skip"}}
        self.claims.write_text(json.dumps(data, indent=2), encoding="utf-8")
        worker_slots.acquire_slot(Owner("test", "anon"), "acquire-token", path=self.claims)
        self.assertNotIn("skipped", json.loads(self.claims.read_text(encoding="utf-8")))

    def test_leftover_lock_file_does_not_block_claims(self):
        # A kernel lock has no stale state: a crashed writer's file is harmless.
        self.claims.with_name("claims.json.lock").write_text("")
        self.hold("worker")
        self.assertIsNone(worker_claims.claim("worker", "issue:1", self.claims, token="tick-token"))


class SlotTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.slots = self.root / "slots.json"
        env = patch.dict(os.environ, {"DEVLOOPS_STATE_DIR": str(self.root)})
        env.start()
        self.addCleanup(env.stop)

    def acquire(self, owner, token="t", requested=None):
        return worker_slots.acquire_slot(owner, token, requested, path=self.slots)

    def test_explicit_name_is_respected(self):
        owner = Owner("session:a", "session", os.getpid(), None, True)
        self.assertEqual(self.acquire(owner, requested="worker-3"), "worker-3")
        self.assertEqual(worker_slots.load_records(self.slots)["worker-3"]["pid"], os.getpid())

    def test_release_needs_the_token(self):
        self.acquire(Owner("anon:a", "anon"))
        self.assertFalse(worker_slots.release_lease("worker", "other", self.slots))
        self.assertTrue(worker_slots.release_lease("worker", "t", self.slots))
        self.assertEqual(worker_slots.load_records(self.slots), {})

    def test_dead_holder_frees_slot(self):
        self.acquire(Owner("session:dead", "session", 9999999, None, True))
        self.assertEqual(self.acquire(Owner("anon:b", "anon"), "u"), "worker")

    def test_live_session_process_keeps_slot(self):
        self.acquire(Owner("session:a", "session", os.getpid(), None, True))
        self.assertEqual(self.acquire(Owner("anon:b", "anon"), "u"), "worker-2")

    def test_anonymous_record_has_no_pid_field(self):
        self.acquire(Owner("anon:a", "anon"))
        self.assertNotIn("pid", worker_slots.load_records(self.slots)["worker"])

    def test_durable_fields_survive_release(self):
        # claims and `current` live in the same record as the lease and
        # stay behind when the lease ends — that is how the next tick resumes.
        self.acquire(Owner("session:a", "session", os.getpid(), None, True))
        worker_claims.claim("worker", "issue:1", self.slots, token="t")
        worker_slots.set_current("worker", {"ref": "issue:1"}, self.slots)
        self.assertTrue(worker_slots.release_lease("worker", "t", self.slots))
        record = worker_slots.load_records(self.slots)["worker"]
        self.assertNotIn("token", record)
        self.assertIn("issue:1", record["claims"])
        self.assertEqual(record["current"], {"ref": "issue:1"})

    def test_corrupt_record_file_raises_and_is_never_rewritten(self):
        # one file means corruption is loud, not silent. A corrupt
        # slots.json raises and stays byte-for-byte until a human looks at it.
        self.slots.write_text("{broken", encoding="utf-8")
        with self.assertRaises(worker_state.StateFileCorrupt):
            self.acquire(Owner("anon:a", "anon"))
        self.assertEqual(self.slots.read_text(encoding="utf-8"), "{broken")


class HolderResolutionTest(unittest.TestCase):
    def resolve(self, chain, start):
        with patch.object(worker_state, "_process_info_lookup", chain.get), patch("os.getppid", return_value=start), \
                patch.dict(os.environ):
            os.environ.pop("DEVLOOPS_HOLDER_PID", None)
            return worker_state.resolve_holder()

    def test_claude_code_is_a_session_holder(self):
        chain = {
            7061: worker_state.ProcessInfo("bash", ["/bin/bash", "-c", "source snapshot"], 5396),
            5396: worker_state.ProcessInfo("claude", ["claude"], 4995),
            4995: worker_state.ProcessInfo("bash", ["bash"], 1),
        }
        self.assertEqual(self.resolve(chain, 7061), (5396, "session"))

    def test_npm_claude_code_is_a_session_holder(self):
        chain = {
            10: worker_state.ProcessInfo("bash", ["bash", "-c", "x"], 11),
            11: worker_state.ProcessInfo("node", ["node", "/usr/local/bin/claude"], 1),
        }
        self.assertEqual(self.resolve(chain, 10), (11, "session"))

    def test_windows_image_names_carry_no_command_line(self):
        chain = {
            30: worker_state.ProcessInfo("python.exe", [], 31),
            31: worker_state.ProcessInfo("bash.exe", [], 32),
            32: worker_state.ProcessInfo("claude.exe", [], 33),
            33: worker_state.ProcessInfo("pwsh.exe", [], 1),
        }
        self.assertEqual(self.resolve(chain, 30), (32, "session"))

    def test_cursor_agent_has_no_holder(self):
        chain = {
            601: worker_state.ProcessInfo("python3", ["python3", "tick_gate.py"], 602),
            602: worker_state.ProcessInfo("node", ["/x/cursor-agent/node", "run", "shell"], 603),
            603: worker_state.ProcessInfo("node", ["node", "cursor-agent"], 1),
        }
        self.assertEqual(self.resolve(chain, 601), (None, None))

    def test_session_id_wins_and_survives_processes(self):
        with patch.object(worker_state, "_process_info_lookup", lambda pid: None), \
                patch.dict(os.environ, {"DEVLOOPS_SESSION_ID": "abc"}):
            first = worker_state.resolve_owner()
            second = worker_state.resolve_owner()
        self.assertEqual((first.id, first.scope), ("session:abc", "session"))
        self.assertEqual(first.id, second.id)

    def test_without_identity_each_owner_is_unique(self):
        with patch.object(worker_state, "_process_info_lookup", lambda pid: None), patch.dict(os.environ):
            for name in ("DEVLOOPS_SESSION_ID", "CLAUDE_CODE_SESSION_ID", "DEVLOOPS_HOLDER_PID"):
                os.environ.pop(name, None)
            self.assertEqual(worker_state.resolve_owner().scope, "anon")
            self.assertNotEqual(worker_state.resolve_owner().id, worker_state.resolve_owner().id)

    def test_macos_process_info_comes_from_ps(self):
        values = {"comm": "/usr/local/bin/claude", "ppid": "42", "args": "claude --flag"}
        with patch.object(worker_state.sys, "platform", "darwin"), \
                patch.object(worker_state, "Path", side_effect=lambda p: type("P", (), {"exists": lambda self: False})()), \
                patch.object(worker_state, "_ps", side_effect=lambda pid, field: values[field]):
            info = worker_state._process_info(7)
        self.assertEqual((info.comm, info.ppid, info.cmdline), (values["comm"], 42, ["claude", "--flag"]))


class WindowsProbeTest(unittest.TestCase):
    def test_open_process_error_distinguishes_dead_from_denied(self):
        import ctypes

        for code, expect_alive in ((87, False), (5, True)):
            with self.subTest(last_error=code):
                kernel32 = MagicMock()
                kernel32.OpenProcess.return_value = 0
                # create=True: these attributes exist only on Windows.
                with patch.object(ctypes, "WinDLL", return_value=kernel32, create=True), patch.object(
                    ctypes, "get_last_error", return_value=code, create=True
                ):
                    self.assertEqual(worker_state._win_pid_alive(4242), expect_alive)
                kernel32.OpenProcess.assert_called_once()
                kernel32.GetExitCodeProcess.assert_not_called()
                kernel32.CloseHandle.assert_not_called()

    @unittest.skipUnless(sys.platform == "win32", "needs the Windows process snapshot")
    def test_process_info_reads_name_and_parent_of_a_running_process(self):
        info = worker_state._process_info(os.getpid())
        self.assertEqual(info.ppid, os.getppid())
        self.assertEqual(worker_state._comm_base(info.comm), Path(sys.executable).stem.lower())
        self.assertIsNone(worker_state._process_info(0x7FFFFFF0))

    @unittest.skipUnless(sys.platform == "win32", "needs Windows processes")
    def test_a_tick_under_a_claude_process_is_bound_to_that_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            claude = Path(tmp) / "claude.exe"
            shutil.copy(Path(os.environ["SystemRoot"]) / "System32" / "cmd.exe", claude)
            code = "import json; from devloops_lib import worker_state; print(json.dumps(worker_state.resolve_holder()))"
            env = {k: v for k, v in os.environ.items() if k != "DEVLOOPS_HOLDER_PID"}
            proc = subprocess.Popen(
                [str(claude), "/c", sys.executable, "-c", code],
                cwd=Path(__file__).resolve().parent.parent / "skills" / "loop-shared" / "scripts", env=env, stdout=subprocess.PIPE, text=True,
            )
            out, _ = proc.communicate(timeout=30)
        self.assertEqual(json.loads(out), [proc.pid, "session"])

    def test_own_start_time_is_readable_and_stable(self):
        start = worker_state._pid_start(os.getpid())
        self.assertTrue(start)
        self.assertEqual(worker_state._pid_start(os.getpid()), start)

    @unittest.skipUnless(sys.platform == "win32", "needs Windows' 100ns creation times")
    def test_windows_start_time_differs_between_processes(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            start = worker_state._pid_start(child.pid)
            self.assertTrue(start)
            self.assertNotEqual(start, worker_state._pid_start(os.getpid()))
        finally:
            child.kill()
            child.wait()


class StateRootTest(unittest.TestCase):
    """The default state dir is `.devloops` in the main checkout."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.repo = Path(self._tmp.name).resolve() / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        env = {k: v for k, v in os.environ.items() if k != "DEVLOOPS_STATE_DIR"}
        patcher = patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self._cwd = os.getcwd()
        os.chdir(self.repo)
        self.addCleanup(os.chdir, self._cwd)

    def test_default_is_inside_the_main_checkout(self):
        self.assertEqual(worker_state.state_root(), self.repo / ".devloops")

    def test_env_override_wins(self):
        other = self.repo / "elsewhere"
        with patch.dict(os.environ, {"DEVLOOPS_STATE_DIR": str(other)}):
            self.assertEqual(worker_state.state_root(), other)

    def test_repo_ignores_the_state_dir(self):
        gitignore = Path(__file__).resolve().parents[1] / ".gitignore"
        self.assertIn(".devloops/", gitignore.read_text(encoding="utf-8").splitlines())


class NoSkippedStateTest(unittest.TestCase):
    """#112/D-022: the worker `skipped` state is gone from the code and the skills.

    The old worker recorded skips in its state file and hid those issues from
    the candidate list. The `is_skipped` filter name must not come back, and
    the worker skill and state modules must not reintroduce the state.
    `worker_slots.py` is the one exception: it strips a legacy `skipped` entry
    so an old state file loads and is ignored. The word also lives on in
    unrelated places (CI rollups, producer fingerprints, a queue picker's
    prose, test names), which this issue does not touch.
    """

    REPO_ROOT = Path(__file__).resolve().parent.parent
    WORKER_SURFACE = (
        "skills/worker-loop/SKILL.md",
        "skills/loop-shared/scripts/devloops_lib/worker_state.py",
        "skills/loop-shared/scripts/devloops_lib/worker_claims.py",
    )

    def test_is_skipped_identifier_is_gone(self):
        pattern = re.compile(r"\bis_skipped\b")
        offenders = []
        for path in sorted((self.REPO_ROOT / "skills").rglob("*.py")):
            for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if pattern.search(line):
                    offenders.append(f"{path.relative_to(self.REPO_ROOT)}:{i}")
        self.assertEqual(offenders, [], "`is_skipped` found:\n" + "\n".join(offenders))

    def test_worker_skill_and_state_have_no_skipped(self):
        offenders = []
        for rel in self.WORKER_SURFACE:
            text = (self.REPO_ROOT / rel).read_text(encoding="utf-8")
            for i, line in enumerate(text.splitlines(), 1):
                if "skipped" in line.lower():
                    offenders.append(f"{rel}:{i}: {line.strip()}")
        self.assertEqual(offenders, [], "worker `skipped` state found:\n" + "\n".join(offenders))


if __name__ == "__main__":
    unittest.main()
