"""1.9.8 (the person): old runtime records go by themselves (30 days, on by default); a closed task keeps a copy of its hook logs, and its readers read the copy."""
from __future__ import annotations

import json
import os
import re
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import support  # noqa: F401 - the engine on sys.path
from core import logs, tasks
from core.paths import logs_dir, runtime_dir
from modules.task import runtimeclean

DAY = 86400
TASK_WEB = Path(runtimeclean.__file__).resolve().parent


class CleanTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        support.make_root(self.root)
        self.now = time.time()
        self.old = self.now - 40 * DAY
        self.task("open-one", "open", [("vscode", "s-open")])
        self.task("closed-one", "closed", [("vscode", "s-closed")])
        self.log("s-open", self.old)
        self.log("s-closed", self.old)
        self.log("s-child", self.old, parent="s-closed")  # a subagent of the closed task
        self.log("s-open-child", self.old, parent="s-open")
        self.log("s-orphan", self.old)
        self.log("s-new", self.now)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def task(self, name: str, status: str, sessions: list) -> None:
        path = tasks.state_file(self.root, f"{tasks.TASKS_DIR}/{name}")
        path.parent.mkdir(parents=True)
        surface, session = sessions[-1]
        path.write_text(json.dumps({"name": name, "status": status, "surface": surface, "session_id": session,
                                    "sessions": [{"session_id": one, "surface": where} for where, one in sessions]}), encoding="utf-8")

    def log(self, session: str, at: float, parent: str = "") -> Path:
        path = logs.session_log_path(self.root, "vscode", session)
        path.parent.mkdir(parents=True, exist_ok=True)
        first = {"session_id": session, "event": "SessionStart", "at": "2026-10-01T00:00:00+00:00", **({"parent_session_id": parent} if parent else {})}
        path.write_text(json.dumps(first) + "\n" + json.dumps({"session_id": session, "event": "PreToolUse", "at": "2026-10-01T00:01:00+00:00"}) + "\n", encoding="utf-8")
        os.utime(path, (at, at))
        return path

    def aged(self, path: Path, at: float, text: str = "x") -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        os.utime(path, (at, at))
        return path

    def test_settings_are_on_and_30_days_until_the_person_changes_them(self) -> None:
        self.assertEqual(runtimeclean.settings(self.root), {"on": True, "days": 30, "last": None})
        self.assertTrue(runtimeclean.due(self.root))
        runtimeclean.save(self.root, False, "45")
        self.assertEqual(runtimeclean.settings(self.root)["days"], 45)
        self.assertFalse(runtimeclean.due(self.root))
        for bad in ("0", "abc", "", 4000, True, None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                runtimeclean.save(self.root, True, bad)

    def test_old_logs_go_but_never_an_open_task_s_and_a_closed_task_keeps_its_copy(self) -> None:
        result = runtimeclean.run(self.root, self.now)
        gone = lambda session: not logs.session_log_path(self.root, "vscode", session).exists()  # noqa: E731
        self.assertFalse(gone("s-open"))
        self.assertFalse(gone("s-open-child"))  # a subagent of an open task
        self.assertFalse(gone("s-new"))
        for session in ("s-closed", "s-child", "s-orphan"):
            self.assertTrue(gone(session), session)
        self.assertEqual(result["kinds"]["logs"]["files"], 3)
        folder = tasks.task_dir(self.root, f"{tasks.TASKS_DIR}/closed-one")
        for session in ("s-closed", "s-child"):
            copy = logs.task_copy_path(folder, "vscode", session)
            self.assertTrue(copy.is_file(), session)
            self.assertEqual(logs.reading_path(self.root, "vscode", session), copy)
        self.assertEqual(len(logs.read_session(self.root, "vscode", "s-closed")), 2)  # the readers of the task (Agent actions, report, review) read the copy
        self.assertEqual(logs.read_session(self.root, "vscode", "s-orphan"), [])
        self.assertEqual(runtimeclean.settings(self.root)["last"]["files"], result["files"])

    def test_a_child_s_copy_is_found_by_its_parent_as_before(self) -> None:
        from modules.task import common
        runtimeclean.run(self.root, self.now)
        found = common.child_sessions(self.root, "vscode", "s-closed", "")
        self.assertEqual([one["session_id"] for one in found], ["s-child"])

    def test_super_days_go_but_today_and_the_kept_state_stay(self) -> None:
        base = runtime_dir(self.root)
        today = datetime.fromtimestamp(self.now).astimezone().strftime("%Y-%m-%d")
        old_day = (datetime.fromtimestamp(self.now) - timedelta(days=40)).strftime("%Y-%m-%d")
        recent = (datetime.fromtimestamp(self.now) - timedelta(days=3)).strftime("%Y-%m-%d")
        for path in (base / "super-history" / f"{old_day}.json", base / "super-history" / "archived" / f"{old_day}.json", base / "super-history" / f"{recent}.json",
                     base / "super-history" / f"{today}.json"):
            self.aged(path, self.old, "{}")
        kept = [self.aged(base / name, self.old, "{}") for name in ("super.json", "super-home.json", "pace.json", "doctor-scan.json", "host-models.json", "state/vscode/s-open.json",
                                                                       "agent-host/server/data/User/settings.json")]
        runtimeclean.run(self.root, self.now)
        self.assertFalse((base / "super-history" / f"{old_day}.json").exists())
        self.assertFalse((base / "super-history" / "archived" / f"{old_day}.json").exists())
        self.assertTrue((base / "super-history" / f"{recent}.json").exists())
        self.assertTrue((base / "super-history" / f"{today}.json").exists())  # today never, whatever its file's time
        for path in kept:
            self.assertTrue(path.exists(), path)

    def test_captures_chats_the_old_board_log_and_the_host_s_logs(self) -> None:
        base = runtime_dir(self.root)
        old_capture = self.aged(base / "capture" / "vscode" / "a.json", self.old)
        new_capture = self.aged(base / "capture" / "vscode" / "b.json", self.now)
        old_iso = datetime.fromtimestamp(self.old, timezone.utc).isoformat()
        new_iso = datetime.fromtimestamp(self.now, timezone.utc).isoformat()
        (base / "board-chats.jsonl").write_text(json.dumps({"at": old_iso, "skill": "a"}) + "\n" + json.dumps({"at": new_iso, "skill": "b"}) + "\nnot json\n", encoding="utf-8")
        board_old = self.aged(base / "board.log.1", self.old)
        board_now = self.aged(base / "board.log", self.old)
        host = base / "agent-host" / "server" / "data" / "logs"
        self.aged(host / "20261001T000000" / "main.log", self.old)
        self.aged(host / "20261205T000000" / "main.log", self.now)
        result = runtimeclean.run(self.root, self.now)
        self.assertFalse(old_capture.exists())
        self.assertTrue(new_capture.exists())
        lines = (base / "board-chats.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[1:], ["not json"])
        self.assertIn('"b"', lines[0])
        self.assertFalse(board_old.exists())
        self.assertTrue(board_now.exists())  # rotated by size; its lines carry no time
        self.assertFalse((host / "20261001T000000").exists())
        self.assertTrue((host / "20261205T000000").exists())
        self.assertGreater(result["freed"], 0)

    def test_counting_only_deletes_nothing(self) -> None:
        result = runtimeclean.run(self.root, self.now, apply=False)
        self.assertEqual(result["kinds"]["logs"]["files"], 3)
        self.assertTrue(logs.session_log_path(self.root, "vscode", "s-orphan").exists())
        self.assertIsNone(runtimeclean.settings(self.root)["last"])

    def test_keep_task_logs_copies_once_and_again_when_the_log_grew(self) -> None:
        folder = tasks.task_dir(self.root, f"{tasks.TASKS_DIR}/closed-one")
        data = tasks.read(self.root, f"{tasks.TASKS_DIR}/closed-one") or {}
        self.assertEqual(logs.keep_task_logs(self.root, folder, data), 2)  # its session and its subagent's
        self.assertEqual(logs.keep_task_logs(self.root, folder, data), 0)
        with logs.session_log_path(self.root, "vscode", "s-closed").open("a", encoding="utf-8") as handle:
            handle.write("{}\n")
        self.assertEqual(logs.keep_task_logs(self.root, folder, data), 1)


class WiringTests(unittest.TestCase):
    def test_archive_and_close_copy_the_logs_and_the_board_runs_the_clean(self) -> None:
        archive = (TASK_WEB / "taskarchive.py").read_text(encoding="utf-8")
        self.assertLess(archive.index("logs.keep_task_logs(root, source, data)"), archive.index("shutil.move(long_path(source)"))
        self.assertIn("logs.keep_task_logs(root, tasks.task_dir(root, task)", (TASK_WEB / "task.py").read_text(encoding="utf-8"))
        serve = (TASK_WEB / "boardserve.py").read_text(encoding="utf-8")
        self.assertIn("board.clean.start()", serve)
        self.assertIn('"/api/storage"', serve)

    def test_the_storage_tab_and_its_words(self) -> None:
        from core import messages
        settings = (TASK_WEB / "web" / "settings.js").read_text(encoding="utf-8")
        self.assertIn('"older", "storage"]', settings)
        self.assertIn("storage: storageSection", settings)
        keys = set(re.findall(r't\("(settings\.storage\.[a-z.]+)"', settings)) | {"settings.p.storage", "settings.storage.days.bad"}
        self.assertGreater(len(keys), 8)
        from modules.task import taskhtml
        for key in keys:
            self.assertTrue(key.startswith(taskhtml.TEXT_PREFIXES), key)  # the page gets only these prefixes: another key shows bare on the page
        for language in ("en", "zh"):
            table = messages.table(language)
            for key in keys:
                self.assertIn(key, table, (key, language))


if __name__ == "__main__":
    unittest.main()
