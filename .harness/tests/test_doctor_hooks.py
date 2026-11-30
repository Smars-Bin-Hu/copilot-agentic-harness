"""1.8.58 (hook speed): what `harness doctor` says about the hooks and the board's hook service. The checks are run in this process with files made for each case; none needs Windows, a board or Copilot."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

import support  # noqa: F401 - the engine on sys.path
from support import make_root

import doctor
from core import messages
from core.logs import safe_name

NOW = datetime(2026, 11, 25, 12, 0, 0, tzinfo=timezone.utc)
REGISTRY = {"modules": {"observe": {"enabled": True}}}


def stamp(minutes_ago: float = 0.0) -> str:
    return (NOW - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.root = Path(self._temporary.name).resolve()
        make_root(self.root)
        self.logs = self.root / ".harness" / "runtime" / "logs"
        self.report = doctor.Report()

    def lines(self) -> str:
        return "\n".join(self.report.lines)

    def session_log(self, session: str, rows: List[Dict[str, Any]], surface: str = "vscode") -> Path:
        path = self.logs / surface / (safe_name(session) + ".jsonl")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows), encoding="utf-8")
        return path


class HookTimeoutTests(Case):
    def test_a_configured_timeout_of_120_seconds_is_an_error_now(self) -> None:
        path = self.root / ".github" / "hooks" / "harness.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        data = json.loads((Path(__file__).resolve().parents[2] / ".github" / "hooks" / "harness.json").read_text(encoding="utf-8"))
        for entries in data["hooks"].values():
            for entry in entries:
                entry["timeout"] = entry["timeoutSec"] = 120
        path.write_text(json.dumps(data), encoding="utf-8")
        doctor.check_hook_config(self.report, self.root, {"modules": {"observe": {"enabled": True, "status": "active", "events": []}}})
        self.assertEqual(doctor.MIN_HOOK_TIMEOUT, 600)
        self.assertIn(messages.text("doctor.hookcfg.timeout_low", name="harness.json", event="SessionStart", seconds=120, least=600), self.lines())
        self.assertGreaterEqual(self.report.errors, 1)

    def test_the_shipped_timeout_is_not_an_error(self) -> None:
        path = self.root / ".github" / "hooks" / "harness.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text((Path(__file__).resolve().parents[2] / ".github" / "hooks" / "harness.json").read_text(encoding="utf-8"), encoding="utf-8")
        doctor.check_hook_config(self.report, self.root, {"modules": {"observe": {"enabled": True, "status": "active", "events": []}}})
        self.assertNotIn("doctor.hookcfg.timeout_low", self.lines())
        self.assertNotIn(messages.text("doctor.hookcfg.timeout_low", name="harness.json", event="SessionStart", seconds=600, least=600), self.lines())


class PythonScriptTests(Case):
    def test_a_script_python_on_windows_is_a_warning(self) -> None:
        for found in ("C:\\bin\\python.bat", "C:\\bin\\PYTHON.CMD", "C:\\bin\\python.ps1"):
            self.report = doctor.Report()
            doctor.check_hook_python(self.report, found=found, windows=True)
            self.assertIn("[WARN]", self.lines(), found)
            self.assertIn(found, self.lines())

    def test_a_program_a_missing_python_and_other_systems_say_nothing(self) -> None:
        doctor.check_hook_python(self.report, found="C:\\Python312\\python.exe", windows=True)
        doctor.check_hook_python(self.report, found=None, windows=True)
        doctor.check_hook_python(self.report, found="/usr/bin/python.bat", windows=False)
        self.assertEqual(self.report.lines, [])
        self.assertEqual(self.report.errors, 0)


class HooksRanTests(Case):
    def setUp(self) -> None:
        super().setUp()
        self.home = self.root / "copilot-home"
        patcher = mock.patch.dict(os.environ, {"COPILOT_HOME": str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)
        hooks = self.root / ".github" / "hooks"
        hooks.mkdir(parents=True, exist_ok=True)
        (hooks / "harness.json").write_text("{}", encoding="utf-8")
        old = (NOW - timedelta(days=30)).timestamp()
        os.utime(hooks / "harness.json", (old, old))

    def record(self, session: str, cwd: Any = None, tools: bool = True, minutes_ago: float = 60, age: float = 0.0) -> None:
        folder = self.home / "session-state" / session
        folder.mkdir(parents=True, exist_ok=True)
        rows = [{"type": "session.start", "data": {"sessionId": session, "startTime": stamp(minutes_ago), "context": {"cwd": str(self.root) if cwd is None else cwd}}}, {"type": "assistant.turn_start", "data": {}}]
        if tools:
            rows.append({"type": "tool.execution_start", "data": {"toolName": "bash"}})
        path = folder / "events.jsonl"
        path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        moment = (NOW - timedelta(minutes=minutes_ago - age)).timestamp()
        os.utime(path, (moment, moment))

    def check(self) -> str:
        doctor.check_hooks_ran(self.report, self.root, REGISTRY, NOW)
        return self.lines()

    def test_a_session_with_tools_and_no_hook_row_is_an_error(self) -> None:
        self.record("11111111-aaaa")
        text = self.check()
        self.assertEqual(self.report.errors, 1)
        self.assertIn("11111111", text)

    def test_a_session_with_hook_rows_is_ok(self) -> None:
        self.record("22222222-aaaa")
        self.session_log("22222222-aaaa", [{"at": stamp(50), "event": "PreToolUse"}])
        self.assertIn("[OK]", self.check())
        self.assertEqual(self.report.errors, 0)

    def test_a_session_without_tool_calls_is_not_judged(self) -> None:
        self.record("33333333-aaaa", tools=False)
        self.assertEqual(self.check(), self.lines())
        self.assertEqual(self.report.errors, 0)

    def test_another_folder_is_not_ours(self) -> None:
        self.record("44444444-aaaa", cwd=str(self.root / "elsewhere"))
        self.record("55555555-aaaa", cwd="")
        self.check()
        self.assertEqual(self.report.errors, 0)
        self.assertEqual(self.report.lines, [])

    def test_a_session_older_than_the_hook_configuration_is_not_judged(self) -> None:
        self.record("66666666-aaaa", minutes_ago=60 * 24 * 40)
        self.check()
        self.assertEqual(self.report.errors, 0)
        newer = (NOW - timedelta(days=5)).timestamp()
        os.utime(self.root / ".github" / "hooks" / "harness.json", (newer, newer))  # the configuration was written 5 days ago
        self.record("77777777-aaaa", minutes_ago=60 * 24 * 10)  # a session of before it
        self.check()
        self.assertEqual(self.report.errors, 0)
        self.record("99999999-aaaa", minutes_ago=60 * 24 * 2)  # and one after it
        self.check()
        self.assertEqual(self.report.errors, 1)

    def test_only_the_newest_five_are_read(self) -> None:
        for number in range(8):
            self.record(f"8888888{number}-aaaa", minutes_ago=300 - number * 10)
        for number in range(3, 8):
            self.session_log(f"8888888{number}-aaaa", [{"at": stamp(10), "event": "PreToolUse"}])
        self.check()
        self.assertEqual(self.report.errors, 0)  # the three without rows are the oldest three

    def test_nothing_is_said_without_the_observe_module_or_a_record(self) -> None:
        doctor.check_hooks_ran(self.report, self.root, {"modules": {}}, NOW)
        self.assertEqual(self.report.lines, [])
        self.check()
        self.assertEqual(self.report.lines, [])


class ExtensionFilesTests(Case):
    """The Copilot extension (`.github/extensions/harness/`): both files there and as accepted; node is not required."""

    def put(self, *names: str) -> None:
        folder = self.root / ".github" / "extensions" / "harness"
        folder.mkdir(parents=True, exist_ok=True)
        for name in names:
            (folder / name).write_text("// x\n", encoding="utf-8")

    def test_missing_files_are_red_in_words_a_person_reads(self) -> None:
        doctor.check_extension(self.report, self.root)
        self.assertEqual(self.report.errors, 1, self.lines())
        self.assertIn(".github/extensions/harness/hooks.mjs", self.lines())
        self.assertIn(".github/extensions/harness/extension.mjs", self.lines())
        self.assertIn("harness doctor --accept", self.lines())
        self.report = doctor.Report()
        self.put("extension.mjs")
        doctor.check_extension(self.report, self.root)
        self.assertEqual(self.report.errors, 1)
        self.assertIn("hooks.mjs", self.lines())
        self.assertNotIn("extension.mjs,", self.lines())

    def test_both_files_there_is_green_and_a_changed_one_is_red(self) -> None:
        import integrity

        self.put("extension.mjs", "hooks.mjs")
        with mock.patch.dict(os.environ, {"HARNESS_INTEGRITY_DIR": str(self.root / "home")}):
            doctor.check_extension(self.report, self.root)
            self.assertEqual(self.report.errors, 0, self.lines())
            self.assertNotIn("[WARN]", self.lines())
            integrity.accept(self.root)
            self.report = doctor.Report()
            doctor.check_extension(self.report, self.root)
            self.assertEqual(self.report.errors, 0, self.lines())
            (self.root / ".github" / "extensions" / "harness" / "hooks.mjs").write_text("// changed, longer\n", encoding="utf-8")
            self.report = doctor.Report()
            doctor.check_extension(self.report, self.root)
            self.assertEqual(self.report.errors, 1, self.lines())
            self.assertIn("hooks.mjs", self.lines())

    def test_the_messages_exist_in_both_languages(self) -> None:
        for key in ("missing", "changed", "unchecked", "ok", "chats", "gone"):
            for language in ("en", "zh"):
                data = json.loads((support.REPO / ".harness" / "engine" / "core" / f"messages.{language}.json").read_text(encoding="utf-8"))
                self.assertIn(f"doctor.extension.{key}", data)


class ExtensionChatsTests(Case):
    """(hook extension, stage 2) `.harness/runtime/presence.json`, written by the board's hook service: how many board chats are connected, a warning for each that is gone."""

    def put(self, sessions: Dict[str, Any], pid: Any = None) -> None:
        path = self.root / ".harness" / "runtime" / "presence.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"at": 1.0, "pid": os.getpid() if pid is None else pid, "sessions": sessions}), encoding="utf-8")

    def test_no_file_says_nothing(self) -> None:
        doctor.check_extension_chats(self.report, self.root)
        self.assertEqual(self.report.lines, [])

    def test_all_connected_is_one_ok_line_with_the_number(self) -> None:
        self.put({"s1": {"state": "connected", "since": 5.0, "pid": 1}, "s2": {"state": "connected", "since": 6.0, "pid": 2}})
        doctor.check_extension_chats(self.report, self.root)
        self.assertEqual(self.report.lines, ["[OK]    " + messages.text("doctor.extension.chats", n=2)])

    def test_a_gone_chat_is_a_warning_with_the_task_name_the_time_and_the_reason(self) -> None:
        task = self.root / ".workspace" / "sandbox" / "tasks" / "2026-11-29-fix-it"
        task.mkdir(parents=True)
        (task / ".task").mkdir()
        (task / ".task" / "task.json").write_text(json.dumps({"status": "open", "name": "Fix it", "session_id": "s2"}), encoding="utf-8")
        self.put({"s1": {"state": "connected", "since": 5.0, "pid": 1}, "s2": {"state": "gone", "since": 86400.0, "pid": 2, "why": "timeout"}, "s3": {"state": "gone", "since": 0.0, "pid": 3, "why": "end"}})
        doctor.check_extension_chats(self.report, self.root)
        warns = [line for line in self.report.lines if line.startswith("[WARN]")]
        self.assertEqual(len(warns), 2, self.lines())
        self.assertIn("Fix it", warns[0])
        self.assertIn("1970-01-02 00:00:00 UTC", warns[0])
        self.assertIn("timeout", warns[0])
        self.assertIn("s3", warns[1])  # no task has it: the id is shown
        self.assertIn("[OK]    " + messages.text("doctor.extension.chats", n=1), self.lines())
        self.assertEqual(self.report.errors, 0)

    def test_a_file_of_a_board_that_is_not_running_or_that_cannot_be_read_says_nothing(self) -> None:
        self.put({"s1": {"state": "gone", "since": 5.0, "pid": 1, "why": "end"}}, pid=2 ** 22 - 3)
        with mock.patch("hookclient.lookup", return_value=(None, "dead")):
            doctor.check_extension_chats(self.report, self.root)
        self.assertEqual(self.report.lines, [])
        (self.root / ".harness" / "runtime" / "presence.json").write_text("{not json", encoding="utf-8")
        doctor.check_extension_chats(self.report, self.root)
        self.assertEqual(self.report.lines, [])

    def test_it_is_a_records_step_right_after_the_extension_step(self) -> None:
        self.assertIn("extension_chats", doctor.RECORD_STEPS)
        self.assertEqual(doctor.STEPS.index("extension_chats"), doctor.STEPS.index("extension") + 1)

    def test_the_missing_message_says_that_board_chats_do_not_start(self) -> None:
        for language, said in (("en", "Board chats will not start"), ("zh", "看板的聊天无法启动")):
            data = json.loads((support.REPO / ".harness" / "engine" / "core" / f"messages.{language}.json").read_text(encoding="utf-8"))
            self.assertIn(said, data["doctor.extension.missing"])
            self.assertNotIn("still run", data["doctor.extension.missing"])


class HookStartFilesTests(Case):
    """(hook concurrency) `hookdeadline.py` is one of the files the hook starts from."""

    def copy_engine(self) -> Path:
        import shutil

        folder = self.root / ".harness" / "engine"
        shutil.copytree(support.REPO / ".harness" / "engine", folder, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
        return folder

    def test_a_syntax_error_in_hookdeadline_is_red_with_its_own_words(self) -> None:
        folder = self.copy_engine()
        doctor.check_hook_start(self.report, self.root)
        self.assertEqual(self.report.errors, 0, self.lines())
        self.assertIn("hookdeadline.py", self.lines())
        self.report = doctor.Report()
        (folder / "hookdeadline.py").write_text("def broken(:\n    pass\n", encoding="utf-8")
        doctor.check_hook_start(self.report, self.root)
        self.assertEqual(self.report.errors, 1)
        self.assertIn(".harness/engine/hookdeadline.py", self.lines())
        self.assertIn(messages.text("doctor.hookstart.deadline"), self.lines())

    def test_a_missing_hookdeadline_is_red(self) -> None:
        folder = self.copy_engine()
        (folder / "hookdeadline.py").unlink()
        doctor.check_hook_start(self.report, self.root)
        self.assertEqual(self.report.errors, 1)
        self.assertIn(messages.text("doctor.hookstart.deadline"), self.lines())


class AcceptedFilesTests(HookStartFilesTests):
    """(doctor-split) Files on the accepted list are not looked for again; the hook's start files are compiled every time, accepted or not (review round 1: accepting does not compile)."""

    def setUp(self) -> None:
        super().setUp()
        self.folder = self.copy_engine()
        self.addCleanup(doctor.keep_scan)
        self.addCleanup(messages.reset)  # the language read here must not stay for the next test

    def accept(self) -> None:
        import integrity

        integrity.accept(self.root)
        doctor.begin_run()

    def test_an_accepted_broken_file_is_still_named(self) -> None:
        (self.folder / "hook.py").write_text("def broken(:\n", encoding="utf-8")
        self.accept()
        doctor.check_hook_start(self.report, self.root)
        self.assertEqual(self.report.errors, 1)
        self.assertIn(".harness/engine/hook.py", self.lines())

    def test_files_on_the_list_are_not_looked_for_again(self) -> None:
        self.accept()
        name = ".harness/engine/hook.py"
        self.assertIn(name, doctor.accepted_unchanged(self.root))
        (self.root / name).unlink()
        doctor.begin_run()
        self.assertNotIn(name, doctor.accepted_unchanged(self.root))  # gone is a change: it is looked for, and missing
        doctor.check_files(self.report, self.root, "engine", [name])
        self.assertEqual(self.report.errors, 1)


class PartTests(unittest.TestCase):
    """(doctor-split) The board runs the setup or the records of doctor alone; a person's run (no part) runs every step, as before."""

    def steps(self, value: str) -> Any:
        with mock.patch.dict(os.environ, {doctor.PART: value}):
            return doctor.part_steps()

    def test_the_two_parts_are_every_step_once_in_order(self) -> None:
        setup, records = self.steps("setup"), self.steps("records")
        self.assertEqual(set(setup) | set(records), set(doctor.STEPS))
        self.assertFalse(set(setup) & set(records))
        self.assertEqual(records, doctor.RECORD_STEPS)  # also the order of STEPS
        self.assertTrue(set(doctor.RECORD_STEPS) <= set(doctor.STEPS))

    def test_no_part_or_another_word_is_every_step(self) -> None:
        for value in ("", "all", "SETUP-x"):
            self.assertEqual(self.steps(value), doctor.STEPS, value)
        self.assertEqual(self.steps(" Records "), doctor.RECORD_STEPS)

    def test_a_step_of_the_other_part_does_not_run(self) -> None:
        with mock.patch.dict(os.environ, {doctor.PART: "records"}):
            self.assertFalse(doctor.tick("check_skills"))
            self.assertTrue(doctor.tick("check_hooks_ran"))
        with mock.patch.dict(os.environ, {doctor.PART: "setup"}):
            self.assertTrue(doctor.tick("check_skills"))
            self.assertFalse(doctor.tick("check_hooks_ran"))


class LateStartTests(Case):
    """The error about calls that ran without the gate says how many hook processes began 600 s or more late."""

    def run_check(self, rows: List[Dict[str, Any]]) -> str:
        self.session_log("s1", rows)
        pre = [{"stamp": "2026-11-25T11:00:00.000Z", "at": NOW.timestamp() - 3600, "tools": ["view"], "key": "s1:h1"}]
        with mock.patch.object(doctor, "scan_hook_timeouts", return_value=(1, 600.0, {"preToolUse": 1}, {}, pre)):
            doctor.check_hook_timeouts(self.report, self.root, NOW.timestamp())
        return self.lines()

    def test_it_stays_an_error_and_says_what_is_true_now(self) -> None:
        text = self.run_check([{"at": stamp(5), "event": "PreToolUse", "via": "local", "why": "", "t": {"pre": 630000.0}}, {"at": stamp(4), "event": "PreToolUse", "via": "local", "why": "", "t": {"pre": 600000}}, {"at": stamp(3), "event": "PreToolUse", "via": "local", "why": "", "t": {"pre": 5000.0}}])
        self.assertEqual(self.report.errors, 1)
        self.assertIn(messages.text("doctor.hook.timeouts", sessions=1, seconds="600", counts="preToolUse 1", gate=1, refused="", late=messages.text("doctor.hook.timeouts_late", late=2, seconds=600)), text)
        self.assertIn("--accept-hooks", text)

    def test_with_no_such_row_the_count_is_not_said(self) -> None:
        text = self.run_check([{"at": stamp(5), "event": "PreToolUse", "via": "local", "why": "", "t": {"pre": 900.0}}])
        self.assertEqual(self.report.errors, 1)
        self.assertIn(messages.text("doctor.hook.timeouts", sessions=1, seconds="600", counts="preToolUse 1", gate=1, refused="", late=""), text)
        self.assertNotIn(messages.text("doctor.hook.timeouts_late", late=0, seconds=600)[:12], text)


class BatchTests(Case):
    """One preToolUse invocation covers a batch of calls; the hook refuses the slow ones itself, so only the calls without an answer ran without the gate."""

    def setUp(self) -> None:
        super().setUp()
        home = self.root / "copilot-home"
        patcher = mock.patch.dict(os.environ, {"COPILOT_HOME": str(home), "HARNESS_LANGUAGE": "en"})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.home = home

    def record(self, calls: List[Any], output: Any = "absent", start: bool = True, session: str = "s1") -> None:
        self.session_log(session, [{"at": stamp(5), "event": "PreToolUse", "via": "local", "why": "", "t": {"pre": 900.0}}])
        rows: List[Dict[str, Any]] = []
        if start:
            rows.append({"type": "hook.start", "timestamp": "2026-11-25T11:00:00.000Z", "data": {"hookInvocationId": "inv1", "hookType": "preToolUse", "input": {"toolCalls": [{"id": cid, "name": name, "args": {"secret": "x"}} for cid, name in calls]}}})
        data: Dict[str, Any] = {"hookInvocationId": "inv1", "hookType": "preToolUse", "success": False, "error": {"message": "HookTimeoutError: Hook command timed out after 600 seconds: python -S .harness/engine/launch.py"}}
        if output != "absent":
            data["output"] = output
        rows.append({"type": "hook.end", "timestamp": "2026-11-25T11:02:00.000Z", "data": data})
        folder = self.home / "session-state" / session
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "events.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    def check(self) -> str:
        doctor.check_hook_timeouts(self.report, self.root, NOW.timestamp())
        return self.lines()

    def test_a_batch_names_only_the_calls_without_an_answer(self) -> None:
        calls = [("c%d" % number, "view" if number < 8 else "edit") for number in range(11)]
        self.record(calls, {"c%d" % number: "Denied by preToolUse hook: too slow" for number in range(5)})
        text = self.check()
        self.assertEqual(self.report.errors, 1)
        self.assertIn("6 calls ran without the gate", text)
        self.assertIn("The hook refused 5 other calls", text)
        self.assertIn("edit 3, view 3", text)
        self.assertNotIn("secret", text)

    def test_an_answer_that_is_not_a_refusal_does_not_count_as_refused(self) -> None:
        calls = [("c0", "view"), ("c1", "bash"), ("c2", "edit"), ("c3", "view")]
        self.record(calls, {"c0": "Denied by preToolUse hook: too slow", "c1": "", "c2": {"permissionDecision": "deny"}, "c3": "Allowed"})
        text = self.check()
        self.assertEqual(self.report.errors, 1)
        self.assertIn("3 calls ran without the gate", text)
        self.assertIn("The hook refused 1 other calls", text)

    def test_a_batch_that_was_all_refused_has_nothing_to_acknowledge(self) -> None:
        calls = [("c%d" % number, "view") for number in range(3)]
        self.record(calls, {cid: "Denied by preToolUse hook: too slow" for cid, _name in calls})
        with mock.patch.dict(os.environ, {doctor.TOPICS: "1"}):
            text = self.check()
        self.assertEqual(self.report.errors, 0)
        self.assertNotIn("hook-timeouts", text)

    def test_a_batch_with_a_call_that_ran_can_be_acknowledged(self) -> None:
        self.record([("c0", "view"), ("c1", "view")], {"c0": "Denied by preToolUse hook: too slow"})
        with mock.patch.dict(os.environ, {doctor.TOPICS: "1"}):
            text = self.check()
        self.assertEqual(self.report.errors, 1)
        self.assertIn("[MARK]  hook-timeouts ", text)

    def test_a_batch_that_was_all_refused_is_a_warning(self) -> None:
        calls = [("c%d" % number, "view") for number in range(4)]
        self.record(calls, {cid: "Denied" for cid, _name in calls})
        text = self.check()
        self.assertEqual(self.report.errors, 0)
        self.assertTrue(text.startswith("[WARN]"))
        self.assertIn(messages.text("doctor.hook.timeouts_refused_all", sessions=1, seconds=f"{doctor.hook_timeout(self.root):.0f}", counts="preToolUse 1"), text)
        self.assertNotIn("calls ran without the gate", text)

    def test_no_output_counts_every_call(self) -> None:
        self.record([("a", "view"), ("b", "edit"), ("c", "view")])
        text = self.check()
        self.assertEqual(self.report.errors, 1)
        self.assertIn("3 calls ran without the gate", text)
        self.assertNotIn("refused 0", text)
        self.assertNotIn("The hook refused", text)

    def test_an_output_of_the_wrong_shape_answers_no_call(self) -> None:
        for output in ("Denied by preToolUse hook", ["a", "b"], None, 7):
            with self.subTest(output=output):
                self.report = doctor.Report()
                self.record([("a", "view"), ("b", "edit")], output)
                text = self.check()
                self.assertEqual(self.report.errors, 1)
                self.assertIn("2 calls ran without the gate", text)

    def test_a_missing_start_row_counts_one_unknown_call(self) -> None:
        for output in ("absent", {"a": "Denied"}):
            with self.subTest(output=output):
                self.report = doctor.Report()
                self.record([], output, start=False)
                found = doctor.scan_hook_timeouts(self.root)
                self.assertEqual(found[4][0]["tools"], [])
                self.assertEqual(found[4][0]["refused"], 0)
                text = self.check()
                self.assertEqual(self.report.errors, 1)
                self.assertIn("1 calls ran without the gate", text)

    def test_the_scan_keeps_names_and_counts_never_arguments(self) -> None:
        self.record([("a", "view"), ("b", "x" * 80)], {"a": "Denied"})
        event = doctor.scan_hook_timeouts(self.root)[4][0]
        self.assertEqual(event["tools"], ["x" * 40])
        self.assertEqual(event["refused"], 1)

    def test_the_messages_exist_in_both_languages(self) -> None:
        for key in ("timeouts_refused", "timeouts_refused_all"):
            for language in ("en", "zh"):
                self.assertTrue(messages.table(language).get(f"doctor.hook.{key}"), (key, language))


class ScanBoundTests(HooksRanTests):
    """(doctor-split) A run lists Copilot's folder once, looks only at its newest folders, and reads a record only from where the last run stopped."""

    TIMEOUT = {"type": "hook.end", "timestamp": "2026-11-25T11:02:00.000Z", "data": {"hookInvocationId": "inv1", "hookType": "preToolUse", "success": False, "error": {"message": "HookTimeoutError: Hook command timed out after 600 seconds: python -S .harness/engine/launch.py"}}}

    def setUp(self) -> None:
        super().setUp()
        self.addCleanup(doctor.keep_scan)

    def test_two_thousand_other_sessions_are_listed_once_and_the_fault_is_still_found(self) -> None:
        for number in range(2000):
            self.record(f"other-{number:04d}", cwd="/elsewhere/project")
        self.record("11111111-aaaa", minutes_ago=30)
        real, calls = os.scandir, []

        def counted(*args: Any) -> Any:
            calls.append(args)
            return real(*args)

        doctor.begin_run()
        with mock.patch("os.scandir", counted), mock.patch("os.listdir", side_effect=AssertionError("listdir")):
            text = self.check()
        self.assertEqual(self.report.errors, 1, text)
        self.assertIn("11111111", text)
        self.assertLessEqual(len(calls), 60)

    def test_an_old_folder_is_not_looked_at(self) -> None:
        self.record("11111111-aaaa", minutes_ago=30)
        folder = self.home / "session-state" / "11111111-aaaa"
        old = (NOW - timedelta(days=doctor.NEVER_RAN_DAYS + 2)).timestamp()
        os.utime(folder, (old, old))  # a folder made before the floor cannot hold a session that began after it
        doctor.begin_run()
        self.assertNotIn("11111111", self.check())

    def timeouts(self, lines: List[Dict[str, Any]], mode: str = "w") -> Path:
        self.session_log("s1", [{"at": stamp(5), "event": "PreToolUse"}])
        path = self.home / "session-state" / "s1" / "events.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open(mode, encoding="utf-8") as handle:
            handle.write("".join(json.dumps(row) + "\n" for row in lines))
        return path

    def scan(self) -> Any:
        doctor.begin_run()
        steps: List[str] = []
        real = doctor.timeout_step
        with mock.patch.object(doctor, "timeout_step", lambda line, state: (steps.append(line), real(line, state))):
            found = doctor.scan_hook_timeouts(self.root)
        doctor.keep_scan()
        return found, len(steps)

    def test_a_record_is_read_from_where_the_last_run_stopped(self) -> None:
        start = {"type": "session.start", "data": {"sessionId": "s1"}, "timestamp": "2026-11-25T11:00:00.000Z"}
        path = self.timeouts([start, self.TIMEOUT])
        found, read = self.scan()
        self.assertEqual((found[2], read), ({"preToolUse": 1}, 2))
        found, read = self.scan()
        self.assertEqual((found[2], read), ({"preToolUse": 1}, 0))  # not changed: not opened
        self.timeouts([dict(self.TIMEOUT, data=dict(self.TIMEOUT["data"], hookInvocationId="inv2"))], mode="a")
        found, read = self.scan()
        self.assertEqual((found[2], read), ({"preToolUse": 2}, 1))  # only the added line
        self.assertEqual(len(found[4]), 2)
        path.write_text(json.dumps(dict(start, timestamp="2026-11-26T09:00:00.000Z")) + "\n", encoding="utf-8")  # written anew: its start differs
        found, read = self.scan()
        self.assertEqual((found[2], read), ({}, 1))

    def test_a_half_written_line_is_read_whole_next_time(self) -> None:
        path = self.timeouts([{"type": "session.start", "data": {}}])
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(self.TIMEOUT)[:40])
        found, _read = self.scan()
        self.assertEqual(found[2], {})
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(self.TIMEOUT)[40:] + "\n")
        found, _read = self.scan()
        self.assertEqual(found[2], {"preToolUse": 1})

    def test_a_last_line_with_no_line_end_counts_and_is_read_again_next_time(self) -> None:
        path = self.timeouts([{"type": "session.start", "data": {}}])
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(self.TIMEOUT))  # whole, but no line end (yet)
        found, _read = self.scan()
        self.assertEqual(found[2], {"preToolUse": 1})
        found, _read = self.scan()
        self.assertEqual(found[2], {"preToolUse": 1})  # not counted twice
        with path.open("a", encoding="utf-8") as handle:
            handle.write("\n")
        found, _read = self.scan()
        self.assertEqual(found[2], {"preToolUse": 1})

    def test_a_file_cut_and_written_again_longer_is_read_from_its_start(self) -> None:
        start = {"type": "session.start", "data": {"sessionId": "s1"}, "timestamp": "2026-11-25T11:00:00.000Z"}
        path = self.timeouts([start, {"type": "x", "data": {"pad": "a" * 400}}])
        self.scan()
        path.write_text("".join(json.dumps(row) + "\n" for row in [start, {"type": "y", "data": {"pad": "b" * 300}}, self.TIMEOUT, {"type": "z", "data": {"pad": "c" * 300}}]), encoding="utf-8")
        found, read = self.scan()
        self.assertEqual((found[2], read), ({"preToolUse": 1}, 4))

    def test_a_cache_of_another_version_is_read_in_full(self) -> None:
        self.timeouts([{"type": "session.start", "data": {}}, self.TIMEOUT])
        self.scan()
        cache = self.root / ".harness" / "runtime" / doctor.SCAN_FILE
        data = json.loads(cache.read_text(encoding="utf-8"))
        data["version"] = doctor.SCAN_VERSION - 1
        cache.write_text(json.dumps(data), encoding="utf-8")
        found, read = self.scan()
        self.assertEqual((found[2], read), ({"preToolUse": 1}, 2))

    def test_a_session_of_this_folder_behind_many_newer_ones_is_still_found(self) -> None:
        self.record("11111111-aaaa", minutes_ago=300)
        for number in range(120):  # newer folders of other workspaces, all after the floor
            self.record(f"other-{number:04d}", cwd="/elsewhere/project", minutes_ago=200)
        doctor.begin_run()
        self.assertIn("11111111", self.check())
        doctor.keep_scan()
        doctor.begin_run()
        self.report = doctor.Report()
        self.assertIn("11111111", self.check())  # the second run knows the other folders' starts and skips them

    def test_the_acknowledge_button_reads_in_full_and_keeps_nothing(self) -> None:
        self.timeouts([{"type": "session.start", "data": {}}, self.TIMEOUT])
        found = doctor.scan_hook_timeouts(self.root, cached=False)
        self.assertEqual(found[2], {"preToolUse": 1})
        self.assertFalse((self.root / ".harness" / "runtime" / doctor.SCAN_FILE).exists())

    def test_a_broken_cache_is_read_in_full(self) -> None:
        self.timeouts([{"type": "session.start", "data": {}}, self.TIMEOUT])
        cache = self.root / ".harness" / "runtime" / doctor.SCAN_FILE
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text("{ not json", encoding="utf-8")
        found, read = self.scan()
        self.assertEqual((found[2], read), ({"preToolUse": 1}, 2))

    def test_an_idle_scan_that_read_its_limit_does_not_read_more(self) -> None:
        self.record("11111111-aaaa", minutes_ago=30)
        path = self.home / "session-state" / "11111111-aaaa" / "events.jsonl"
        end = {"type": "hook.end", "timestamp": "2026-11-25T11:00:00.010Z", "data": {"hookInvocationId": "x", "hookType": "preToolUse", "success": True}}
        with path.open("a", encoding="utf-8") as handle:
            handle.write("".join(json.dumps(end) + "\n" for _ in range(doctor.IDLE_HOOKS + 5)))
        doctor.begin_run()
        first = doctor.scan_idle_hooks(path, self.root)
        doctor.keep_scan()
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(dict(end, data=dict(end["data"], success=False))) + "\n")
        doctor.begin_run()
        with mock.patch.object(doctor, "idle_step", side_effect=AssertionError("read again")):
            again = doctor.scan_idle_hooks(path, self.root)
        self.assertEqual(first, again)
        self.assertEqual(first["ended"], doctor.IDLE_HOOKS)


class ConfigTests(unittest.TestCase):
    def test_the_hook_arguments_have_no_isolated_flag(self) -> None:
        self.assertEqual(doctor.HOOK_ARGS, ["-S", doctor.HOOK_ENTRY])
        entries = json.loads((support.REPO / ".github" / "hooks" / "harness.json").read_text(encoding="utf-8"))["hooks"]
        for event, items in entries.items():
            for entry in items:
                self.assertEqual((entry["exec"], entry["args"], entry["cwd"]), ("python", ["-S", ".harness/engine/launch.py"], "."), event)

    def test_every_new_message_has_both_languages(self) -> None:
        for key in ("python_script", "ran_unreadable", "never_ran", "ran_ok"):
            for language in ("en", "zh"):
                self.assertTrue(messages.table(language).get(f"doctor.hook.{key}"), (key, language))

    def test_the_steps_are_told(self) -> None:
        for name in ("hook_python", "hooks_ran"):
            self.assertIn(name, doctor.STEPS)
        for name in ("hook_activity", "hook_service", "hook_deadline", "hook_client_trace", "tool_kinds", "agents", "task_names", "optional_packages"):  # cut in the doctor-split work
            self.assertNotIn(name, doctor.STEPS)


if __name__ == "__main__":
    unittest.main()
