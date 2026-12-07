"""The CLI way (1.10, step 7b): the clean-up of the board's own Copilot home (`runtimeclean`, kind `cli_sessions`), and what a deleted chat cost, kept for the task's report
and for the sum of the month. The model calls in the records are the real ones of `test_byokcost` (the 2026-12-06 spike)."""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, List
from unittest import mock

import support
from test_byokcost import S8_FIRST, S8_LAST, S8_SUB1, S10_LATE, S10_WARM, WANT, record

from core import acpbridge, byokcost, copilot_events, logs, tasks
from modules.task import runtimeclean, taskinsight

DAY = 86400.0
TASK_WEB = Path(support.ENGINE) / "modules" / "task"
STAMP = "2026-12-06T17:50:48.217Z"


class CliCleanCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        support.make_root(self.root)
        self.home = acpbridge.home_of(self.root)
        self.now = time.time()
        self.old = self.now - 40 * DAY
        patcher = mock.patch("core.config.load_policy", return_value={})  # the built-in price table
        patcher.start()
        self.addCleanup(patcher.stop)

    def task(self, name: str, status: str, sessions: List[str]) -> Path:
        path = tasks.state_file(self.root, f"{tasks.TASKS_DIR}/{name}")
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"name": name, "status": status, "surface": "vscode", "session_id": sessions[-1],
                                    "sessions": [{"session_id": one, "surface": "vscode"} for one in sessions]}), encoding="utf-8")
        return tasks.task_dir(self.root, f"{tasks.TASKS_DIR}/{name}")

    def chat(self, session: str, at: float, calls: Any = (S8_FIRST, S8_SUB1, S8_LAST)) -> Path:
        """A session folder as Copilot CLI leaves it: its record with other lines around the model calls, and a file beside it."""
        folder = self.home / "session-state" / session
        folder.mkdir(parents=True)
        lines = [json.dumps({"type": "user.message", "data": {"content": "hello"}})] + [record(one, STAMP) for one in calls] + [json.dumps({"type": "assistant.message", "data": {}})]
        (folder / "events.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
        (folder / "workspace.yaml").write_text("cwd: x\n", encoding="utf-8")
        for path in folder.iterdir():
            os.utime(path, (at, at))
        return folder

    def hook_log(self, session: str, parent: str) -> None:
        path = logs.session_log_path(self.root, "vscode", session)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"session_id": session, "event": "SessionStart", "at": "2026-10-01T00:00:00+00:00", "parent_session_id": parent}) + "\n", encoding="utf-8")

    def there(self, session: str) -> bool:
        return (self.home / "session-state" / session).is_dir()


class CleanTests(CliCleanCase):
    def test_an_old_chat_of_a_closed_task_goes_and_its_calls_are_in_the_task_first(self) -> None:
        folder = self.task("closed-one", "closed", ["s-closed"])
        self.chat("s-closed", self.old)
        turns = self.home / acpbridge.TURNS_DIR / "s-closed.jsonl"
        turns.parent.mkdir(parents=True)
        turns.write_text('{"turn": "t1", "lead": "hello"}\n')
        result = runtimeclean.run(self.root, self.now)
        self.assertFalse(self.there("s-closed"))
        self.assertFalse(turns.exists(), "the board's list of its turns goes with it")
        self.assertEqual(result["kinds"]["cli_sessions"]["files"], 1)
        self.assertGreater(result["kinds"]["cli_sessions"]["bytes"], 0)
        kept = logs.task_usage_path(folder, "s-closed").read_text(encoding="utf-8").splitlines()
        self.assertEqual([json.loads(line)["data"]["usage"]["model"] for line in kept], ["claude-haiku-5-5", "gpt-6-luna", "claude-haiku-5-5"], "every model call, and nothing else of the record")

    def test_what_is_in_use_stays(self) -> None:
        self.task("open-one", "open", ["s-open"])
        for session in ("s-open", "s-open-child", "s-held", "s-unsure"):
            self.chat(session, self.old)
        self.chat("s-today", self.now)
        self.chat("s-orphan", self.old)
        self.hook_log("s-open-child", "s-open")  # a subagent the open task started

        def known(session: str) -> bool:
            if session == "s-unsure":
                raise RuntimeError("the link cannot say")
            return session == "s-held"

        result = runtimeclean.run(self.root, self.now, known=known)
        self.assertEqual({name: self.there(name) for name in ("s-open", "s-open-child", "s-held", "s-unsure", "s-today", "s-orphan")},
                         {"s-open": True, "s-open-child": True, "s-held": True, "s-unsure": True, "s-today": True, "s-orphan": False},
                         "an open task's chat, its subagent's, one the board holds, one it cannot answer for, and a new one stay")
        self.assertEqual(result["kinds"]["cli_sessions"]["files"], 1)
        self.assertTrue((self.home / byokcost.USAGE_KEPT / "s-orphan.jsonl").is_file(), "a chat no task owns: its calls are kept in the home, for the sum of the month")

    def test_calls_that_cannot_be_kept_keep_the_chat(self) -> None:
        self.task("closed-one", "closed", ["s-closed"])
        self.chat("s-closed", self.old)
        with mock.patch.object(logs.os, "replace", side_effect=OSError("disk full")):
            result = runtimeclean.run(self.root, self.now)
        self.assertTrue(self.there("s-closed"), "not deleted this time")
        self.assertEqual(result["kinds"]["cli_sessions"]["files"], 0)
        self.assertEqual(runtimeclean.run(self.root, self.now)["kinds"]["cli_sessions"]["files"], 1, "the next run keeps them and deletes it")
        self.assertFalse(self.there("s-closed"))

    def test_counting_only_and_a_clean_up_that_is_off_delete_nothing(self) -> None:
        folder = self.task("closed-one", "closed", ["s-closed"])
        self.chat("s-closed", self.old)
        counted = runtimeclean.run(self.root, self.now, apply=False)
        self.assertEqual(counted["kinds"]["cli_sessions"]["files"], 1)
        self.assertTrue(self.there("s-closed"))
        self.assertFalse(logs.task_usage_path(folder, "s-closed").exists(), "counting writes nothing")
        runtimeclean.save(self.root, False, 30)
        watch = runtimeclean.Watch(self.root)
        watch.once(start=True)
        watch.once()
        self.assertTrue(self.there("s-closed"), "off: nothing is deleted")

    def test_old_logs_of_copilot_cli_go_and_kept_calls_stay_for_the_month(self) -> None:
        (self.home / "logs").mkdir(parents=True)
        (self.home / byokcost.USAGE_KEPT).mkdir(parents=True)
        files = {"old-log": self.home / "logs" / "old.log", "new-log": self.home / "logs" / "new.log",
                 "kept-40": self.home / byokcost.USAGE_KEPT / "a.jsonl", "kept-90": self.home / byokcost.USAGE_KEPT / "b.jsonl"}
        for name, path in files.items():
            path.write_text("x")
            at = {"old-log": self.old, "new-log": self.now, "kept-40": self.old, "kept-90": self.now - 90 * DAY}[name]
            os.utime(path, (at, at))
        runtimeclean.run(self.root, self.now)
        self.assertEqual({name: path.exists() for name, path in files.items()}, {"old-log": False, "new-log": True, "kept-40": True, "kept-90": False})

    def test_a_computer_that_never_used_the_cli_way_has_nothing_to_do(self) -> None:
        result = runtimeclean.run(self.root, self.now)
        self.assertEqual(result["kinds"]["cli_sessions"], {"files": 0, "bytes": 0})
        self.assertNotIn("failed", result)
        self.assertEqual(runtimeclean.cli_size(self.root), 0)
        self.assertEqual(set(runtimeclean.settings(self.root)), {"on", "days", "last"}, "the settings are what they were")
        self.assertFalse(self.home.exists(), "and nothing is made there")

    def test_the_room_the_chats_take_is_told(self) -> None:
        self.chat("s-one", self.now)
        self.assertGreater(runtimeclean.cli_size(self.root), 100)
        self.assertIn('{**found, "cli_bytes": room} if room else found', (TASK_WEB / "boardserve.py").read_text(encoding="utf-8"))


class SpendTests(CliCleanCase):
    """What a task cost on the API key is the same before and after its chat's folder is deleted."""

    def test_the_report_and_the_month_say_the_same_after_the_clean_up(self) -> None:
        folder = self.task("closed-one", "closed", ["s-first", "s-closed"])
        self.chat("s-first", self.old, calls=(S10_WARM, S10_LATE))
        self.chat("s-closed", self.old)
        self.chat("s-orphan", self.old, calls=(S8_FIRST,))
        task = f"{tasks.TASKS_DIR}/closed-one"
        now = time.mktime((2026, 12, 20, 12, 0, 0, 0, 0, -1))
        before = taskinsight.key_spend(self.root, task, ["s-first", "s-closed"])
        month = byokcost.month(self.root, self.home, now=now)
        self.assertEqual((before["calls"], before["unpriced"]), (4, 0), "the Copilot subagent's call is not on the key")
        self.assertAlmostEqual(before["usd"], round(sum(WANT.values()), 6), places=6)
        self.assertEqual((month["calls"], month["chats"]), (5, 3))

        runtimeclean.run(self.root, self.now)
        self.assertFalse(any(self.there(name) for name in ("s-first", "s-closed", "s-orphan")))
        self.assertEqual(taskinsight.key_spend(self.root, task, ["s-first", "s-closed"]), before, "read from the task's copy")
        self.assertEqual(byokcost.month(self.root, self.home, now=now), month, "the copies in the tasks and in the home count for the month")
        self.assertEqual(sorted(path.name for path in (folder / logs.TASK_USAGE).iterdir()), ["s-closed.jsonl", "s-first.jsonl"])

    def test_a_session_counts_once_when_its_folder_and_a_copy_are_both_there(self) -> None:
        folder = self.task("closed-one", "closed", ["s-closed"])
        chat = self.chat("s-closed", self.old)
        self.assertEqual(logs.keep_task_usage(self.home, folder, tasks.read(self.root, f"{tasks.TASKS_DIR}/closed-one")), set())
        now = time.mktime((2026, 12, 20, 12, 0, 0, 0, 0, -1))
        self.assertEqual(byokcost.month(self.root, self.home, now=now)["calls"], 2)
        self.assertEqual([path.parent.name for path in byokcost.usage_files(self.root, self.home)], [chat.name], "the session's own record wins")

    def test_a_copy_is_written_again_only_when_the_record_grew(self) -> None:
        events = self.chat("s-one", self.now) / "events.jsonl"
        target = self.root / "copy.jsonl"
        self.assertTrue(logs.keep_usage(events, target))
        first = target.stat().st_mtime_ns
        self.assertTrue(logs.keep_usage(events, target))
        self.assertEqual(target.stat().st_mtime_ns, first)
        with open(events, "a") as handle:
            handle.write(record(S10_LATE, STAMP) + "\n")
        self.assertTrue(logs.keep_usage(events, target))
        self.assertEqual(len(target.read_text().splitlines()), 4)
        self.assertFalse(logs.keep_usage(self.root / "no-such-file", target), "a record that cannot be read is not kept: its folder must stay")

    def test_a_task_with_no_call_on_the_key_has_no_such_number(self) -> None:
        self.task("open-one", "open", ["s-open"])
        self.chat("s-open", self.now, calls=(S8_SUB1,))
        self.assertEqual(taskinsight.key_spend(self.root, f"{tasks.TASKS_DIR}/open-one", ["s-open", "../x"])["calls"], 0)


class EventsPathTests(unittest.TestCase):
    def test_a_chat_of_the_cli_way_is_found_in_the_boards_own_copilot_home(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        events = acpbridge.home_of(root) / "session-state" / "s-cli" / "events.jsonl"
        events.parent.mkdir(parents=True)
        events.write_text("{}\n")
        with mock.patch.object(copilot_events, "repo_root", return_value=root), mock.patch.object(copilot_events, "home", return_value=root / "person-home"):
            self.assertEqual(copilot_events.cli_home(), acpbridge.home_of(root))
            self.assertEqual(copilot_events._events_path("s-cli"), events)
            self.assertIsNone(copilot_events._events_path("s-none"))
            (root / "person-home" / "session-state" / "s-cli").mkdir(parents=True)
            (root / "person-home" / "session-state" / "s-cli" / "events.jsonl").write_text("{}\n")
            self.assertEqual(copilot_events._events_path("s-cli").parent.parent.parent.name, "person-home", "the person's own home first, as before")


class WiringTests(unittest.TestCase):
    def test_the_board_tells_the_clean_up_which_chats_it_holds_and_the_pages_have_their_words(self) -> None:
        from core import messages
        self.assertIn("runtimeclean.Watch(root, known=lambda session: self.link.knows_session(session))", (TASK_WEB / "boardserve.py").read_text(encoding="utf-8"))
        self.assertIn("run(self.root, known=self.known)", (TASK_WEB / "runtimeclean.py").read_text(encoding="utf-8"))
        self.assertIn("keyKpi(totals.key)", (TASK_WEB / "web" / "task.js").read_text(encoding="utf-8"))
        self.assertIn('t("settings.storage.cli"', (TASK_WEB / "web" / "settings.js").read_text(encoding="utf-8"))
        for language in ("en", "zh"):
            table = messages.table(language)
            for key in ("report.kpi.key", "report.kpi.key.calls", "report.kpi.key.how", "report.kpi.key.real", "report.kpi.key.unpriced", "settings.storage.cli"):
                self.assertTrue(table.get(key), (language, key))
            self.assertIn("Copilot CLI", table["settings.storage.what"])


if __name__ == "__main__":
    unittest.main()
