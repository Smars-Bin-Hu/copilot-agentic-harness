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


class ServiceUseTests(Case):
    def rows(self, served: int, local: Dict[str, int]) -> List[Dict[str, Any]]:
        rows = [{"at": stamp(100 - n), "event": "PreToolUse", "via": "service", "why": ""} for n in range(served)]
        for why, count in local.items():
            rows += [{"at": stamp(50 - n), "event": "PreToolUse", "via": "local", "why": why} for n in range(count)]
        return sorted(rows, key=lambda row: row["at"])

    def test_a_board_that_answers_is_ok(self) -> None:
        doctor.check_hook_service(self.report, self.root, self.rows(30, {"absent": 4}))
        self.assertIn("[OK]", self.lines())
        self.assertEqual(self.report.errors, 0)

    def test_no_board_says_nothing(self) -> None:
        doctor.check_hook_service(self.report, self.root, self.rows(0, {"absent": 20, "dead": 10}))
        doctor.check_hook_service(self.report, self.root, [{"at": stamp(), "event": "PreToolUse"}])
        self.assertEqual(self.report.lines, [])

    def test_a_board_that_runs_and_is_not_used_is_a_warning_with_the_reasons(self) -> None:
        doctor.check_hook_service(self.report, self.root, self.rows(10, {"tmp": 20, "python": 5, "absent": 3}))
        text = self.lines()
        self.assertIn("[WARN]", text)
        self.assertIn("tmp 20", text)
        self.assertIn("python 5", text)
        self.assertNotIn("absent", text)

    def test_stale_says_to_restart_the_board(self) -> None:
        stale = [{"at": stamp(100 - n), "event": "PreToolUse", "via": "service", "why": ""} for n in range(5)] + [{"at": stamp(10 - n / 10), "event": "PreToolUse", "via": "local", "why": "stale"} for n in range(30)]
        doctor.check_hook_service(self.report, self.root, stale)
        self.assertIn("stale", self.lines())
        self.assertIn(messages.text("doctor.hook.service_stale"), self.lines())
        self.report = doctor.Report()
        doctor.check_hook_service(self.report, self.root, self.rows(5, {"tmp": 30}))
        self.assertNotIn(messages.text("doctor.hook.service_stale"), self.lines())

    def test_half_or_less_is_ok(self) -> None:
        doctor.check_hook_service(self.report, self.root, self.rows(20, {"tmp": 20}))
        self.assertIn("[OK]", self.lines())

    def test_it_reads_the_session_logs_of_the_root(self) -> None:
        self.session_log("s1", self.rows(10, {"python": 25}))
        doctor.check_hook_service(self.report, self.root)
        self.assertIn("python 25", self.lines())

    def test_a_service_that_never_answered_is_a_warning_too(self) -> None:
        """Equivalence N1: with no `via: service` row at all the check used to say nothing, and a service that never worked (another temp folder, another python) went unseen."""
        doctor.check_hook_service(self.report, self.root, self.rows(0, {"tmp": 30, "absent": 5}))
        text = self.lines()
        self.assertIn("[WARN]", text)
        self.assertIn("tmp 30", text)
        self.assertNotIn("[OK]", text)

    def test_a_few_calls_of_a_reason_of_their_own_are_not_a_warning_and_other_reasons_than_absent_all_count(self) -> None:
        doctor.check_hook_service(self.report, self.root, self.rows(0, {"connect": 2}))
        self.assertEqual(self.report.lines, [])
        for why in ("connect", "file", "wait", "reply", "mac", "client:ImportError", "born"):
            self.report = doctor.Report()
            doctor.check_hook_service(self.report, self.root, self.rows(0, {why: 12}))
            self.assertIn("[WARN]", self.lines(), why)
            self.assertIn(f"{why} 12", self.lines(), why)

    def test_born_is_a_problem_and_dead_is_quiet(self) -> None:
        """The client says `born` when the system would not tell when the board began (Windows: access denied) and `dead` when there is no such process (red team N7)."""
        self.assertNotIn("born", doctor.SERVICE_QUIET)
        self.assertIn("dead", doctor.SERVICE_QUIET)
        doctor.check_hook_service(self.report, self.root, self.rows(0, {"dead": 30}))
        self.assertEqual(self.report.lines, [])
        doctor.check_hook_service(self.report, self.root, self.rows(3, {"born": 30}))
        self.assertIn(messages.text("doctor.hook.service_born"), self.lines())


class ServiceFileTests(Case):
    """The board runs and the hook service is on in the settings, but `hookserve.json` is not there: the service did not start (equivalence N2)."""

    def board(self, pid: int, minutes_ago: float = 10) -> None:
        path = self.root / ".harness" / "runtime" / "board-serve.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"port": 8765, "pid": pid, "started": stamp(minutes_ago)}), encoding="utf-8")

    def check(self) -> str:
        doctor.check_hook_service(self.report, self.root, [], NOW)
        return self.lines()

    def test_a_running_board_without_the_file_is_a_warning_that_says_where_the_reason_is(self) -> None:
        self.board(os.getpid())
        text = self.check()
        self.assertIn("[WARN]", text)
        self.assertIn(str(os.getpid()), text)
        self.assertIn("hook service not started", text)
        self.assertIn("hookserve.json", text)

    def test_the_file_a_board_that_is_gone_a_switch_off_and_a_board_just_begun_say_nothing(self) -> None:
        self.board(os.getpid())
        (self.root / ".harness" / "runtime" / "hookserve.json").write_text("{}", encoding="utf-8")
        self.assertEqual(self.check(), "")
        (self.root / ".harness" / "runtime" / "hookserve.json").unlink()
        self.board(os.getpid(), minutes_ago=0.1)  # 6 s ago
        self.assertEqual(self.check(), "")
        import subprocess
        import sys

        done = subprocess.Popen([sys.executable, "-c", "pass"])
        done.wait()
        self.board(done.pid)
        self.assertEqual(self.check(), "")
        self.board(os.getpid())
        (self.root / ".harness" / "policies" / "task.override.json").write_text(json.dumps({"board": {"hook_service": False}}), encoding="utf-8")
        self.assertEqual(self.check(), "")

    def test_no_board_file_or_one_that_is_not_one_says_nothing(self) -> None:
        self.assertEqual(self.check(), "")
        path = self.root / ".harness" / "runtime" / "board-serve.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        for text in ("not json", "[1]", json.dumps({"pid": "x"}), json.dumps({"pid": True}), json.dumps({"pid": -4})):
            path.write_text(text, encoding="utf-8")
            self.assertEqual(self.check(), "", text)

    def test_a_pid_the_system_will_not_tell_about_counts_as_a_board_that_may_run(self) -> None:
        self.board(os.getpid())
        with mock.patch("hookclient.lookup", return_value=(None, "born")):
            self.assertIn("[WARN]", self.check())


class ClientTraceTests(Case):
    def client(self, rows: List[Dict[str, Any]]) -> None:
        self.logs.mkdir(parents=True, exist_ok=True)
        (self.logs / "hookclient.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    def line(self, nonce: str, minutes_ago: float = 30, session: str = "s1") -> Dict[str, Any]:
        return {"at": stamp(minutes_ago), "nonce": nonce, "session_id": session, "event": "PreToolUse"}

    def test_every_answer_has_a_record(self) -> None:
        self.client([self.line("aa" * 16), self.line("bb" * 16, 20)])
        self.session_log("s1", [{"at": stamp(30), "nonce": "aa" * 16, "via": "service"}, {"at": stamp(20), "nonce": "bb" * 16, "via": "service"}])
        doctor.check_hook_client_trace(self.report, self.root, NOW)
        self.assertIn("[OK]", self.lines())
        self.assertEqual(self.report.errors, 0)

    def test_an_answer_with_no_record_is_an_error_with_the_newest_time(self) -> None:
        self.client([self.line("aa" * 16, 300), self.line("cc" * 16, 120), self.line("dd" * 16, 45), self.line("ee" * 16, 200)])
        self.session_log("s1", [{"at": stamp(300), "nonce": "aa" * 16}, {"at": stamp(200), "nonce": "ee" * 16}])
        doctor.check_hook_client_trace(self.report, self.root, NOW)
        self.assertEqual(self.report.errors, 1)
        text = self.lines()
        self.assertIn("[ERROR]", text)
        self.assertIn((NOW - timedelta(minutes=45)).strftime("%Y-%m-%d %H:%M") + " UTC", text)
        self.assertIn("2", text)

    def test_the_record_may_be_in_any_session_log(self) -> None:
        self.client([self.line("ab" * 16, session="s9")])
        self.session_log("other-session", [{"at": stamp(30), "nonce": "ab" * 16}], surface="vscode")
        doctor.check_hook_client_trace(self.report, self.root, NOW)
        self.assertEqual(self.report.errors, 0)

    def test_old_lines_and_very_new_ones_and_broken_ones_are_not_counted(self) -> None:
        self.client([self.line("aa" * 16, 60 * 24 * 9), self.line("bb" * 16, 0.2), {"at": "yesterday", "nonce": "cc" * 16}, {"at": stamp(10)}, {"at": stamp(10), "nonce": 5}])
        with (self.logs / "hookclient.jsonl").open("a", encoding="utf-8") as handle:
            handle.write("not json\n{half")
        doctor.check_hook_client_trace(self.report, self.root, NOW)
        self.assertEqual(self.report.errors, 0)
        self.assertEqual(self.report.lines, [])

    def test_no_trace_says_nothing(self) -> None:
        doctor.check_hook_client_trace(self.report, self.root, NOW)
        self.assertEqual(self.report.lines, [])

    def test_a_trace_is_read_from_its_end(self) -> None:
        old = [self.line(f"{n:032x}", 60 * 24 * 3) for n in range(10)]
        self.client(old)
        with (self.logs / "hookclient.jsonl").open("a", encoding="utf-8") as handle:
            handle.write("x" * (doctor.CLIENT_TAIL_BYTES + 10) + "\n" + json.dumps(self.line("ff" * 16, 10)) + "\n")
        doctor.check_hook_client_trace(self.report, self.root, NOW)
        self.assertEqual(self.report.errors, 1)  # the old lines are before the part that is read; the one at the end has no record

    def test_the_nonce_is_the_field_of_a_row_not_a_text_anywhere_in_it(self) -> None:
        """Red team N2: a nonce that only appears inside another field of a row (a command, a reason) is not a record of the call."""
        self.client([self.line("aa" * 16)])
        self.session_log("s1", [{"at": stamp(30), "reason": 'said "nonce": "' + "aa" * 16 + '"', "target": {"command": "echo " + "aa" * 16}}, {"at": stamp(29), "nonce": ""}, {"at": stamp(28), "nonce": 5}])
        doctor.check_hook_client_trace(self.report, self.root, NOW)
        self.assertEqual(self.report.errors, 1)

    def test_the_record_is_found_at_the_end_of_a_long_log(self) -> None:
        self.client([self.line("ab" * 16, 30)])
        path = self.session_log("s1", [{"at": stamp(500 + n), "event": "PreToolUse", "pad": "x" * 200} for n in range(40000)] + [{"at": stamp(30), "nonce": "ab" * 16}])
        self.assertGreater(path.stat().st_size, doctor.CLIENT_TAIL_BYTES)
        doctor.check_hook_client_trace(self.report, self.root, NOW)
        self.assertEqual(self.report.errors, 0)
        self.assertIn("[OK]", self.lines())

    def test_a_line_older_than_the_part_of_a_long_log_that_is_read_is_not_told(self) -> None:
        self.client([self.line("ab" * 16, 60 * 24 * 3), self.line("cd" * 16, 5)])
        self.session_log("s1", [{"at": stamp(60 * 24 * 3), "nonce": "ab" * 16}] + [{"at": stamp(4000 - n * 0.09), "event": "PreToolUse", "pad": "x" * 200} for n in range(40000)] + [{"at": stamp(5), "nonce": "cd" * 16}])
        doctor.check_hook_client_trace(self.report, self.root, NOW)
        self.assertEqual(self.report.errors, 0, self.lines())  # the first one is in the beginning that is not read; the second is at the end

    def test_a_pruned_log_is_not_a_fault_when_the_line_is_a_day_old_and_is_when_it_is_younger(self) -> None:
        self.client([self.line("aa" * 16, 60 * 25, session="gone"), self.line("bb" * 16, 60 * 5, session="gone-too")])
        self.session_log("elsewhere", [{"at": stamp(10), "nonce": "cc" * 16}])
        doctor.check_hook_client_trace(self.report, self.root, NOW)
        self.assertEqual(self.report.errors, 1)  # the one of 5 hours cannot have been pruned by a prune that deletes logs idle for days; the one of 25 hours may
        self.assertIn((NOW - timedelta(minutes=300)).strftime("%Y-%m-%d %H:%M"), self.lines())
        self.report = doctor.Report()
        self.client([self.line("aa" * 16, 60 * 25, session="gone")])
        doctor.check_hook_client_trace(self.report, self.root, NOW)
        self.assertEqual(self.report.errors, 0)

    def test_a_session_whose_log_is_there_without_the_nonce_is_a_fault_whatever_its_age(self) -> None:
        self.client([self.line("aa" * 16, 60 * 25, session="s1")])
        self.session_log("s1", [{"at": stamp(60 * 25), "nonce": "bb" * 16}])
        doctor.check_hook_client_trace(self.report, self.root, NOW)
        self.assertEqual(self.report.errors, 1)

    def test_nothing_is_said_without_the_observe_module(self) -> None:
        """No observe module, no records: every line would be a fault that is not one (red team N2)."""
        self.client([self.line("aa" * 16)])
        doctor.check_hook_client_trace(self.report, self.root, NOW, {"modules": {"observe": {"enabled": False}}})
        doctor.check_hook_client_trace(self.report, self.root, NOW, {"modules": {}})
        self.assertEqual(self.report.lines, [])
        doctor.check_hook_client_trace(self.report, self.root, NOW, REGISTRY)
        self.assertEqual(self.report.errors, 1)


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
        for key in ("missing", "changed", "unchecked", "ok"):
            for language in ("en", "zh"):
                data = json.loads((support.REPO / ".harness" / "engine" / "core" / f"messages.{language}.json").read_text(encoding="utf-8"))
                self.assertIn(f"doctor.extension.{key}", data)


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


class DeadlineRowsTests(Case):
    def row(self, why: str, minutes_ago: float, **stages: float) -> Dict[str, Any]:
        return {"at": stamp(minutes_ago), "event": "PreToolUse", "via": "local", "why": why, "decision": "deny", "kind": "engine", "t": dict(stages)}

    def test_each_reason_is_counted_with_the_newest_time_and_the_slowest_stage(self) -> None:
        rows = [self.row("deadline", 30, pre=500.0, lock_hold=60000.0), self.row("deadline", 20, pre=400.0, lock_hold=70000.0), self.row("deadline-start", 10, pre=105000.0), self.row("deadline-arm", 5, pre=300.0)]
        rows += [{"at": stamp(40), "event": "PreToolUse", "via": "service", "why": ""}]
        self.session_log("s1", rows)
        doctor.check_hook_deadline(self.report, self.root)
        text = self.lines()
        self.assertEqual(self.report.errors, 0)
        self.assertIn("[WARN]", text)
        self.assertIn(messages.text("doctor.hook.deadline", count=4, reasons="deadline 2, deadline-arm 1, deadline-start 1", when="2026-11-25 11:55:00 UTC"), text)
        self.assertIn(messages.text("doctor.hook.deadline_refused", count=4), text)
        self.assertNotIn(messages.text("doctor.hook.deadline_other", count=1)[:20], text)
        self.assertIn(messages.text("doctor.hook.deadline_stage", stage="lock_hold", seconds="70"), text)  # the middle value of each stage: lock_hold 70 s beats pre 0.5 s

    def test_rows_of_other_events_are_not_called_refused_tool_calls(self) -> None:
        rows = [dict(self.row("deadline", 5), event="PostToolUse"), dict(self.row("deadline", 4), event="UserPromptSubmit"), dict(self.row("deadline-start", 3), event="Stop")]
        doctor.check_hook_deadline(self.report, self.root, rows)
        text = self.lines()
        self.assertIn("[WARN]", text)
        self.assertIn(messages.text("doctor.hook.deadline", count=3, reasons="deadline 2, deadline-start 1", when="2026-11-25 11:57:00 UTC"), text)
        self.assertIn(messages.text("doctor.hook.deadline_other", count=3), text)
        self.assertNotIn(messages.text("doctor.hook.deadline_refused", count=1)[:20], text)
        self.assertNotIn("none ran without the gate", text)

    def test_tool_calls_and_other_calls_are_counted_apart(self) -> None:
        rows = [self.row("deadline", 5), self.row("deadline", 4), dict(self.row("deadline", 3), event="Stop")]
        doctor.check_hook_deadline(self.report, self.root, rows)
        text = self.lines()
        self.assertIn(messages.text("doctor.hook.deadline_refused", count=2), text)
        self.assertIn(messages.text("doctor.hook.deadline_other", count=1), text)

    def test_the_stage_is_left_out_when_no_row_has_one(self) -> None:
        doctor.check_hook_deadline(self.report, self.root, [{"at": stamp(5), "event": "PreToolUse", "via": "local", "why": "deadline"}])
        self.assertIn("[WARN]", self.lines())
        self.assertNotIn(messages.text("doctor.hook.deadline_stage", stage="pre", seconds="0")[:6], self.lines())

    def test_no_such_row_is_ok_and_no_rows_say_nothing(self) -> None:
        doctor.check_hook_deadline(self.report, self.root, [{"at": stamp(5), "event": "PreToolUse", "via": "local", "why": "absent"}])
        self.assertIn("[OK]", self.lines())
        self.report = doctor.Report()
        doctor.check_hook_deadline(self.report, self.root, [])
        self.assertEqual(self.report.lines, [])

    def test_the_messages_and_the_step_exist_in_both_languages(self) -> None:
        for key in ("deadline", "deadline_stage", "deadline_none", "deadline_refused", "deadline_other", "timeouts_late"):
            for language in ("en", "zh"):
                self.assertTrue(messages.table(language).get(f"doctor.hook.{key}"), (key, language))
        self.assertTrue(messages.table("zh").get("doctor.hookstart.deadline"))
        self.assertIn("hook_deadline", doctor.STEPS)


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


class ConfigTests(unittest.TestCase):
    def test_the_hook_arguments_have_no_isolated_flag(self) -> None:
        self.assertEqual(doctor.HOOK_ARGS, ["-S", doctor.HOOK_ENTRY])
        entries = json.loads((support.REPO / ".github" / "hooks" / "harness.json").read_text(encoding="utf-8"))["hooks"]
        for event, items in entries.items():
            for entry in items:
                self.assertEqual((entry["exec"], entry["args"], entry["cwd"]), ("python", ["-S", ".harness/engine/launch.py"], "."), event)

    def test_every_new_message_has_both_languages(self) -> None:
        for key in ("python_script", "service_ok", "service_local", "service_stale", "service_missing", "service_born", "client_unreadable", "client_foreign", "client_ok", "ran_unreadable", "never_ran", "ran_ok"):
            for language in ("en", "zh"):
                self.assertTrue(messages.table(language).get(f"doctor.hook.{key}"), (key, language))

    def test_the_steps_are_told(self) -> None:
        for name in ("hook_python", "hook_service", "hook_client_trace", "hooks_ran"):
            self.assertIn(name, doctor.STEPS)


if __name__ == "__main__":
    unittest.main()
