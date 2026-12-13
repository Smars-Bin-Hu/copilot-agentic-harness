"""The Enter screen of the board (1.6.15, B86): the readiness read `/api/ready` (VS Code, Copilot, doctor, pairing, the grey lines), its cache and deadlines, and the pages that carry the screen."""

from __future__ import annotations

import json
import os
import subprocess
import re
import tempfile
import io
import threading
import time
import unittest
import sys
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

import support  # noqa: F401 - HARNESS_VSCODE_CLI=off
from taskcase import TaskCase
from test_ahp import FakeHost, TOKEN
from test_boardserve import ServeCase
from test_vslink import until

from core import ahp, messages
from modules.task import boardserve, ready, taskhtml, vslink

WEB = taskhtml.WEB


class SetupLineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / ".harness" / "policies").mkdir(parents=True)

    def test_a_new_copy_is_not_set_up_and_an_older_one_is_not_asked(self) -> None:
        self.assertFalse(ready.setup_done(self.root))
        (self.root / ".harness" / "policies" / "target.override.json").write_text("{}", encoding="utf-8")
        self.assertTrue(ready.setup_done(self.root))

    def test_finishing_get_ready_is_kept_and_a_broken_file_is_no_answer(self) -> None:
        path = self.root / ".harness" / "policies" / "user.override.json"
        path.write_text("{ broken", encoding="utf-8")
        self.assertFalse(ready.setup_done(self.root))
        path.write_text('{"setup_done": true}', encoding="utf-8")
        self.assertTrue(ready.setup_done(self.root))


SIGNED = {"gh": "/usr/bin/gh", "version": "2.0.0", "signed_in": True, "login": "someone", "why": ""}


def setUpModule() -> None:  # noqa: N802 - gh is signed in unless a test says otherwise (HARNESS_GH=off has no gh at all)
    patcher = mock.patch.object(ready.ghauth, "check", side_effect=lambda root=None, extra=None, known=None: dict(SIGNED))
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


def tearDownModule() -> None:  # noqa: N802 - Python 3.9 runs the module cleanups only for a module that has a tearDownModule (later versions always), and pytest only through it: without it the signed-in gh stayed for every file run after this one in the same process
    unittest.case.doModuleCleanups()


class StubLink:
    """What `Ready` reads of the link (H6: the board's own agent host): VS Code installed, the host, the sign-in, the connection and the models."""

    def __init__(self, status: Dict[str, Any], copilot: Dict[str, Any] = None, installed: bool = True, host: str = "ready") -> None:
        self._status, self._copilot = status, copilot or {"models": 3}
        self._installed, self._host = installed, host

    def status(self) -> Dict[str, Any]:
        return self._status

    def copilot(self) -> Dict[str, Any]:
        return self._copilot

    def installed(self) -> Dict[str, Any]:
        return {"found": self._installed, "version": "1.150.0" if self._installed else "", "off": False}

    def host_state(self) -> Dict[str, Any]:
        return {"state": self._host, "version": "1.150.0", "seconds": 3.0, "starts": 1}

    def login_state(self) -> Dict[str, Any]:
        return {"state": "none"}

    def signin_state(self) -> Dict[str, Any]:
        return {"state": "handed", "login": "", "ago": 1.0}

    def sign_in_again(self) -> None:
        pass


def clean(_root: Path) -> Dict[str, Any]:
    return {"errors": 0, "first": "", "failed": ""}


def line(found: Dict[str, Any], name: str) -> Dict[str, Any]:
    return next(item for item in found["checks"] if item["id"] == name)


def settled(check: ready.Ready, paired: bool = True) -> Dict[str, Any]:
    """The answer once the doctor thread has finished (the first one says `check`)."""
    check.answer(paired)
    until(lambda: not check.running)
    return check.answer(paired)


UP = {"ready": True, "bound": 0, "unbound": 0, "why": "ok"}


def item(found: Dict[str, Any], key: str) -> Dict[str, Any]:
    return next(entry for entry in found["optional"]["items"] if entry["key"] == key)


class ReadinessTests(TaskCase):
    def test_everything_in_place_is_ready_and_the_lines_come_in_the_order_of_the_screen(self) -> None:
        found = settled(ready.Ready(self.root, StubLink({"ready": True, "bound": 1, "unbound": 0, "why": "ok"}), clean))
        self.assertTrue(found["ready"])
        self.assertEqual([entry["id"] for entry in found["checks"]], ["setup", "paired", "doctor", "copilot"])  # 1.8.34: four lines
        self.assertEqual(ready.Ready.REQUIRED, ("setup", "paired", "doctor", "copilot"))
        self.assertEqual({entry["blocking"] for entry in found["checks"]}, {True})  # 1.7.38: every line of Harness & Local blocks
        self.assertEqual({entry["group"] for entry in found["checks"]}, {"required"})
        self.assertEqual([entry["key"] for entry in found["optional"]["items"]], ["kb", "instructions", "skills", "standards", "packs", "connections", "repos"])  # From the company, in the order of the screen
        self.assertEqual(found["problems"]["required"], [])
        self.assertNotIn("ver", [entry["id"] for entry in found["checks"]])  # N11: no version line

    def test_a_company_pack_with_the_name_of_a_factory_pack_turns_the_doctor_line_red_at_once(self) -> None:
        """1.7.38 (C11 T2-09): `doctor` says [ERROR] for it; the kept clean answer of the board was older than the file, and the line stayed green."""
        import support

        support.use_packs(self.root, "ado")
        check = ready.Ready(self.root, StubLink(UP), clean)
        self.assertEqual(line(settled(check), "doctor")["state"], "ok")
        folder = self.root / "knowledge-base" / "company" / "tools" / "packs" / "ado"
        folder.mkdir(parents=True)
        found = check.answer(True)
        self.assertEqual((line(found, "doctor")["state"], line(found, "doctor")["n"]), ("fail", 1), "no new doctor run was needed")
        self.assertFalse(found["ready"])
        folder.rmdir()
        self.assertEqual(line(check.answer(True), "doctor")["state"], "ok")

    def test_the_doctor_is_first_unknown_then_run_once_off_the_calling_thread(self) -> None:
        gate, calls = threading.Event(), []

        def slow(_root: Path) -> Dict[str, Any]:
            calls.append(threading.current_thread().name)
            gate.wait(5)
            return {"errors": 0, "first": "", "failed": ""}

        check = ready.Ready(self.root, StubLink({"ready": True, "bound": 0, "unbound": 0, "why": "ok"}), slow)
        begun = time.monotonic()
        first = check.answer(True)
        self.assertLess(time.monotonic() - begun, 1.0)  # the request did not wait for it
        self.assertEqual((line(first, "doctor")["state"], line(first, "doctor")["level"]), ("check", "grey"))
        self.assertFalse(first["ready"])  # a doctor still running is not an ok yet: every required line counts (1.7.38)
        self.assertEqual(first["problems"]["required"], [])  # and it is not a problem either: it is only not known yet
        for _ in range(5):  # polls while it runs start nothing more
            check.answer(True)
        gate.set()
        self.assertTrue(until(lambda: line(check.answer(True), "doctor")["state"] == "ok"))
        self.assertTrue(check.answer(True)["ready"])
        for _ in range(5):  # a clean result is kept: a poll does not run it again
            check.answer(True)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0], "ready-doctor")

    def test_a_doctor_with_errors_blocks_and_says_the_first_one_and_is_run_again_only_after_a_while(self) -> None:
        now, runs = [100.0], []

        def doctor(_root: Path) -> Dict[str, Any]:
            runs.append(1)
            return {"errors": 2, "first": "policy x is broken", "failed": ""}

        check = ready.Ready(self.root, StubLink({"ready": True, "bound": 0, "unbound": 0, "why": "ok"}), doctor, clock=lambda: now[0])
        found = settled(check)
        self.assertEqual((found["ready"], line(found, "doctor")["why"], line(found, "doctor")["n"], line(found, "doctor")["detail"]), (False, "errors", 2, "policy x is broken"))
        self.assertEqual(line(found, "doctor")["level"], "red")
        problem = found["problems"]["required"][0]  # what the red block of the board says
        self.assertEqual((problem["key"], problem["level"], problem["text"], problem["why"], problem["fix"]), ("doctor", "red", messages.text("ready.r.doctor.errors", n=2), "policy x is broken", {"to": "doctor", "label": messages.text("board.enter.doctor.again")}))
        check.answer(True)
        self.assertEqual(len(runs), 1)
        for waited, count in ((ready.RETRY_FAILED[0], 2), (ready.RETRY_FAILED[1], 3), (ready.RETRY_FAILED[2], 4), (ready.RETRY_FAILED[3], 5), (ready.RETRY_FAILED[3], 6)):  # 1.7.45: 1, 2, 5, then 10 minutes
            now[0] += waited - 1
            check.answer(True)
            self.assertEqual(len(runs), count - 1, f"not before {waited} s")
            now[0] += 2
            check.answer(True)
            self.assertTrue(until(lambda: len(runs) == count and not check.running))

    def test_a_timed_out_hook_has_its_own_button_and_once_acknowledged_the_enter_answer_is_ready_with_an_amber_line(self) -> None:
        """(1.8.x, F13) Doctor's error about a call that ran without the gate hands its time to the page; after the person acknowledged it only a warning is left: Enter opens, the line stays amber."""
        stamp = ["s1:h1", "s1:h2"]
        state = {"found": {"errors": 1, "first": "Copilot stopped waiting for hooks", "failed": "", "hooks": stamp}}
        check = ready.Ready(self.root, StubLink(UP), lambda _root: dict(state["found"]))
        found = settled(check)
        self.assertEqual((found["ready"], found["button"]["kind"]), (False, "doctor"))
        self.assertEqual(line(found, "doctor")["hooks"], stamp)
        fix = found["problems"]["required"][0]["fix"]
        self.assertEqual((fix["to"], fix["events"], fix["label"]), ("hookack", stamp, messages.text("board.hooks.button")))
        self.assertNotIn("--accept-hooks", json.dumps(found), "a button on the board, never a command to type")
        state["found"] = {"errors": 0, "first": "", "failed": "", "hooks": [], "hooks_seen": "1 call ran without the gate. Newest at 2026-11-25 03:59:52 UTC. Calls: view 10"}
        check.drop_doctor()
        found = settled(check)
        self.assertEqual((found["ready"], found["button"]["kind"]), (True, "enter"))
        self.assertEqual((line(found, "doctor")["state"], line(found, "doctor")["level"]), ("ok", "yellow"))
        self.assertIn("Calls: view 10", line(found, "doctor")["acked"])
        state["found"] = {"errors": 1, "first": "a newer timeout", "failed": "", "hooks": ["s1:h3"], "hooks_seen": "old"}
        check.drop_doctor()
        found = settled(check)
        self.assertEqual((found["ready"], found["button"]["kind"]), (False, "doctor"), "a newer event blocks again")

    def test_the_doctor_run_of_the_board_reads_the_mark_and_the_acknowledged_warning(self) -> None:
        out = "[MARK]  hook-timeouts [\"s1:h1\",\"s1|2026-11-25T03:59:52.732Z|preToolUse\"]\n[ERROR] Copilot stopped waiting\n[WARN:hooks] Acknowledged by you: 1 calls\n[WARN]  other\n{\"errors\": 1}\n"

        class Done:
            returncode, stdout, stderr = 1, out.encode(), b""

        with mock.patch.object(ready.procrun, "run", return_value=Done()):
            found = ready.run_doctor(self.root, timeout=5)
        self.assertEqual((found["hooks"], found["errors"], found["warned"]), (["s1:h1", "s1|2026-11-25T03:59:52.732Z|preToolUse"], 1, 1))
        for bad in ("2026-11-25T03:59:52.732Z", "[5]", '{"a": 1}', "[" + '"x",' * 300 + '"x"]', "not json"):  # a mark that is not a list of identities is no button
            self.assertEqual(ready.hook_events(bad), [], bad)
        self.assertIn("Acknowledged by you", found["hooks_seen"])

    def test_the_new_words_are_in_both_languages(self) -> None:
        for key in ("board.hooks.button", "board.hooks.tip", "board.enter.cap.hooks", "doctor.hook.timeouts_when", "doctor.hook.timeouts_ack", "doctor.hook.timeouts_ack.board", "doctor.hook.timeouts_acked",
                    "doctor.hook.accepted", "doctor.hook.accept_line", "serve.hookack.events", "doctor.hook.accept_none", "doctor.hook.accept_newer", "doctor.hook.cannot_write"):
            for language in ("en", "zh"):
                self.assertTrue(messages.table(language).get(key), (key, language))
        self.assertNotIn("--accept-hooks", messages.table("en")["doctor.hook.timeouts_ack.board"])
        self.assertNotIn("--accept-hooks", messages.table("en")["board.hooks.tip"])

    def test_the_enter_screen_acknowledges_with_the_button_and_shows_the_amber_line(self) -> None:
        enter, ui = (WEB / "enter.js").read_text(encoding="utf-8"), (WEB / "readyui.js").read_text(encoding="utf-8")
        self.assertIn('READY.link({to: "hookack"', enter)
        self.assertIn('"/api/hook-ack"', ui)
        self.assertIn("{events: fix.events}", ui)
        self.assertIn("events: c.hooks", enter)
        self.assertIn('board.enter.cap.hooks', enter)
        self.assertIn(".en-dot.warn", (WEB / "enter.css").read_text(encoding="utf-8"))

    def test_a_doctor_with_no_answer_says_where_it_stopped_and_waits_ten_minutes(self) -> None:
        now, runs = [100.0], []

        def doctor(_root: Path) -> Dict[str, Any]:
            runs.append(1)
            check.note_step(17, 29, "targets")
            return {"errors": 0, "first": "", "failed": "no answer in 300 s", "timeout": 300.0}

        check = ready.Ready(self.root, StubLink({"ready": True, "bound": 0, "unbound": 0, "why": "ok"}), doctor, clock=lambda: now[0])
        found = settled(check)
        self.assertEqual(line(found, "doctor")["detail"], messages.text("ready.doctor.timeout", seconds="300", step="targets"))
        self.assertFalse(found["ready"])  # still red: Enter waits for a clean doctor
        now[0] += ready.RETRY_FAILED[0] + 1
        check.answer(True)
        self.assertEqual(len(runs), 1)
        now[0] += ready.RETRY_TIMEOUT
        check.answer(True)
        self.assertTrue(until(lambda: len(runs) == 2 and not check.running))

    def test_the_page_gets_the_last_answer_at_once_while_a_slow_one_is_worked_out(self) -> None:
        """1.8.13: one answer took more than the page's 8 s on a work computer; the page called the board down and turned Enter off with every line green."""
        check = ready.Ready(self.root, StubLink({"ready": True, "bound": 0, "unbound": 0, "why": "ok"}), lambda _root: {"errors": 0, "first": "", "failed": ""})
        settled(check)
        pause = mock.patch.object(ready, "KEEP_EVERY", 0.05)  # 1.9.2 (P3): the pause is 10 s now; the second answer, the slow one, must come soon after the first
        pause.start()
        self.addCleanup(pause.stop)
        first = check.latest(True, True)
        self.assertEqual(len(first["checks"]), len(ready.Ready.REQUIRED))
        gate, inside = threading.Event(), threading.Event()
        real = check.answer

        def slow(paired: bool) -> Dict[str, Any]:
            inside.set()
            gate.wait(5)
            return real(paired)

        out = io.StringIO()
        with mock.patch.object(check, "answer", side_effect=slow), mock.patch.object(ready, "SLOW_ANSWER", 0.05), mock.patch.object(ready, "KEEP_EVERY", 0.05), mock.patch("sys.stdout", out):
            self.assertTrue(inside.wait(5))  # the thread is now inside a slow answer
            began = time.monotonic()
            again = check.latest(True, True)
            self.assertLess(time.monotonic() - began, 0.5, "the page is not kept waiting")
            self.assertEqual([line["id"] for line in again["checks"]], [line["id"] for line in first["checks"]])
            unpaired = check.latest(False, True)
            self.assertFalse(unpaired["ready"])
            self.assertEqual(next(line for line in unpaired["checks"] if line["id"] == "paired")["state"], "fail")
            time.sleep(0.2)  # longer than SLOW_ANSWER here
            gate.set()
            self.assertTrue(until(lambda: bool(out.getvalue().strip()), 5), "a slow answer is written to the log with its parts")

    def test_a_board_older_than_the_folder_says_so_before_doctor(self) -> None:
        """1.8.23: the folder was updated while the board ran in the background; doctor then said the guardrail files differ. The line says the board is older."""
        from core import registry

        runs = []
        check = ready.Ready(self.root, StubLink({"ready": True, "bound": 0, "unbound": 0, "why": "ok"}), lambda _root: runs.append(1) or {"errors": 1, "first": "x", "failed": ""})
        with mock.patch.object(registry, "harness_version", return_value="1.8.23"):
            check.started = "1.8.12"
            line = check.doctor_line()
            self.assertEqual((line["state"], line["why"], line["started"], line["now"]), ("fail", "stale", "1.8.12", "1.8.23"))
            self.assertEqual(runs, [], "doctor is not run for it")
            check.started = "1.8.23"
            self.assertIsNone(check.stale())
        check.started = ""
        self.assertIsNone(check.stale(), "a test without a board never says so")

    def test_after_confirm_doctor_runs_again_but_the_line_keeps_its_answer(self) -> None:
        """1.8.34: the first doctor after the wizard runs in the background; the page does not get a grey `check` for seconds (Check again, by the person, still does)."""
        runs: List[int] = []
        now = [1000.0]
        gate = threading.Event()

        def doctor(_root: Path) -> Dict[str, Any]:
            runs.append(1)
            if len(runs) == 2:
                gate.wait(5)
            return {"errors": 0, "first": "", "failed": ""}

        check = ready.Ready(self.root, StubLink({"ready": True, "bound": 0, "unbound": 0, "why": "ok"}), doctor, clock=lambda: now[0])
        settled(check)
        check.doctor_after_setup()
        self.assertTrue(until(lambda: len(runs) == 2))
        self.assertNotEqual(check.doctor_line()["state"], "check")  # the old answer stands while the new run goes
        gate.set()
        self.assertTrue(until(lambda: not check.running))

    def test_after_confirm_a_doctor_that_found_errors_is_not_kept_on_the_line(self) -> None:
        runs: List[int] = []
        gate = threading.Event()

        def doctor(_root: Path) -> Dict[str, Any]:
            runs.append(1)
            if len(runs) == 2:
                gate.wait(5)
            return {"errors": 1, "first": "x", "failed": ""}

        check = ready.Ready(self.root, StubLink({"ready": True, "bound": 0, "unbound": 0, "why": "ok"}), doctor, clock=lambda: 1000.0)
        settled(check)
        check.doctor_after_setup()
        self.assertTrue(until(lambda: len(runs) == 2))
        self.assertEqual(check.doctor_line()["state"], "check")  # the old error is not shown for seconds and then taken back
        gate.set()
        self.assertTrue(until(lambda: not check.running))

    def test_check_again_runs_doctor_now_and_not_twice_at_once(self) -> None:
        now, runs, gate = [100.0], [], threading.Event()

        def doctor(_root: Path) -> Dict[str, Any]:
            runs.append(1)
            if len(runs) == 2:
                gate.wait(5)
            return {"errors": 1, "first": "x", "failed": ""}

        check = ready.Ready(self.root, StubLink({"ready": True, "bound": 0, "unbound": 0, "why": "ok"}), doctor, clock=lambda: now[0])
        settled(check)
        self.assertTrue(check.doctor_again())
        self.assertTrue(until(lambda: len(runs) == 2))
        self.assertFalse(check.doctor_again())  # one runs already
        self.assertEqual(check.doctor_line()["state"], "check", "1.8.13: the line shows the run that Check again started, not the old answer")
        gate.set()
        self.assertTrue(until(lambda: not check.running))
        self.assertEqual(len(runs), 2)
        self.assertEqual(check.doctor_line()["state"], "fail")

    def test_the_board_starts_doctor_below_normal_priority(self) -> None:
        engine = self.root / ".harness" / "engine"
        engine.mkdir(parents=True, exist_ok=True)
        (engine / "cli.py").write_text("print('{\"errors\": 0}')\n", encoding="utf-8")
        with mock.patch.object(ready.procrun, "run", wraps=ready.procrun.run) as run:
            ready.run_doctor(self.root)
        command, flags = run.call_args.args[0], run.call_args.kwargs.get("creationflags", 0)
        if os.name == "nt":
            self.assertTrue(flags & subprocess.BELOW_NORMAL_PRIORITY_CLASS)
        elif ready.shutil.which("nice"):
            self.assertEqual(command[:3], ["nice", "-n", "10"])

    def test_a_doctor_that_cannot_run_is_a_failed_line_with_its_reason_not_an_error_of_the_request(self) -> None:
        def broken(_root: Path) -> Dict[str, Any]:
            raise RuntimeError("no interpreter at C:\\a\\very\\long\\path")

        found = settled(ready.Ready(self.root, StubLink({"ready": True, "bound": 0, "unbound": 0, "why": "ok"}), broken))
        self.assertEqual((line(found, "doctor")["state"], line(found, "doctor")["why"]), ("fail", "failed"))
        self.assertIn("RuntimeError", line(found, "doctor")["detail"])
        self.assertEqual(line(found, "doctor")["level"], "red")
        self.assertFalse(found["ready"])  # red, and a gate like the other four; it is run again after RETRY_FAILED

    def test_the_real_doctor_runner_gives_up_at_its_deadline_and_reads_the_error_lines(self) -> None:
        engine = self.root / ".harness" / "engine"
        engine.mkdir(parents=True, exist_ok=True)
        cli = engine / "cli.py"
        cli.write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
        begun = time.monotonic()
        found = ready.run_doctor(self.root, timeout=0.5)
        self.assertLess(time.monotonic() - begun, 10)
        self.assertEqual(found["errors"], 0)
        self.assertIn("no answer", found["failed"])
        cli.write_text("print('[OK]    fine')\nprint('[ERROR] first problem')\nprint('[ERROR] second')\nprint('{\"errors\": 2}')\nraise SystemExit(1)\n", encoding="utf-8")
        found = ready.run_doctor(self.root)
        self.assertEqual(set(found.pop("parts")), {"setup"})  # (doctor-split) a doctor with no step marks is all setup
        self.assertEqual(found, {"errors": 2, "first": "first problem", "failed": "", "lines": ["first problem", "second"], "warned": 0, "warning": "", "company": [], "company_n": 0})
        cli.write_text("import sys\nsys.stderr.write('Traceback\\nValueError: boom\\n')\nraise SystemExit(1)\n", encoding="utf-8")
        self.assertEqual(ready.run_doctor(self.root)["failed"], "ValueError: boom")
        cli.write_text("print('[OK] fine')\nprint('{\"errors\": 0}')\n", encoding="utf-8")
        found = ready.run_doctor(self.root)
        found.pop("parts")
        self.assertEqual(found, {"errors": 0, "first": "", "failed": "", "lines": [], "warned": 0, "warning": "", "company": [], "company_n": 0})

    def test_the_board_hears_the_steps_of_doctor_while_it_runs(self) -> None:
        """1.7.43: "checking" alone for a minute looked stuck. With a `progress`, doctor is asked for its steps (HARNESS_DOCTOR_PROGRESS) and each is passed on as it comes; its answer is read as before."""
        engine = self.root / ".harness" / "engine"
        engine.mkdir(parents=True, exist_ok=True)
        (engine / "cli.py").write_text("import os, sys\n"
                                       "if os.environ.get('HARNESS_DOCTOR_PROGRESS'):\n"
                                       "    sys.stderr.write('harness-doctor-step 0/3 python\\nharness-doctor-step 1/3 targets\\nnot a step\\nharness-doctor-step 2/3 systems\\n')\n"
                                       "print('[ERROR] one')\nprint('{\"errors\": 1}')\nraise SystemExit(1)\n", encoding="utf-8")
        heard: List[Any] = []
        found = ready.run_doctor(self.root, progress=lambda done, total, step: heard.append((done, total, step)))
        self.assertEqual(heard, [(0, 3, "python"), (1, 3, "targets"), (2, 3, "systems")])
        self.assertEqual((found["errors"], found["first"], found["failed"]), (1, "one", ""))
        self.assertEqual(ready.run_doctor(self.root)["errors"], 1)  # no progress asked: the plain run, nothing on stderr counts

    def test_the_line_of_a_doctor_that_runs_says_how_far_it_is(self) -> None:
        now = [10.0]
        check = ready.Ready(self.root, StubLink({"ready": True, "bound": 0, "unbound": 0, "why": "ok"}), clean, clock=lambda: now[0])
        check.running = True  # the thread is not started: the line is looked at in the middle of a run
        self.assertEqual(check.doctor_line(), {"state": "check", "why": "running"})
        check.steps = {"done": 0, "total": 0, "step": "", "began": now[0]}
        check.note_step(12, 29, "targets")
        now[0] += 41.6
        self.assertEqual(check.doctor_line(), {"state": "check", "why": "running", "progress": {"done": 12, "total": 29, "step": "targets", "seconds": 41}})
        import doctor

        source = (Path(doctor.__file__)).read_text(encoding="utf-8")
        ticks = re.findall(r"tick\('(?:check_)?(\w+)'\)", source)
        self.assertEqual(tuple(ticks), doctor.STEPS)  # every step is told, once, in the order of the list
        self.assertEqual(doctor.PROGRESS_MARK, ready.PROGRESS_MARK)

    def test_the_doctor_of_the_board_marks_the_warnings_about_the_company_and_a_persons_run_does_not(self) -> None:
        """1.7.38: the board asks for `[WARN:company]` (HARNESS_DOCTOR_TOPICS); they go to the optional block, the errors alone to the required one."""
        engine = self.root / ".harness" / "engine"
        engine.mkdir(parents=True, exist_ok=True)
        (engine / "cli.py").write_text("import os\nprint('[WARN]  a note')\nprint('[WARN:company] ' + os.environ.get('HARNESS_DOCTOR_TOPICS', 'unset'))\nprint('{\"errors\": 0}')\n", encoding="utf-8")
        found = ready.run_doctor(self.root)
        self.assertEqual((found["errors"], found["company"], found["company_n"], found["warned"], found["warning"]), (0, ["1"], 1, 2, "a note"))
        (engine / "cli.py").write_text("print('[WARN:copies] Copies differ')\nprint('{\"errors\": 0}')\n", encoding="utf-8")
        found = ready.run_doctor(self.root)  # the copies are counted by the board itself, with a Sync button: not as a note of doctor (1.7.38)
        self.assertEqual((found["company"], found["company_n"], found["warned"], found["warning"]), ([], 0, 1, "Copies differ"))
        from importlib import reload
        import doctor

        self.assertIn("HARNESS_DOCTOR_TOPICS", doctor.TOPICS)
        report = doctor.Report()
        report.topic = "company"
        report.warn("kb")
        with mock.patch.dict("os.environ", {doctor.TOPICS: ""}):
            report.warn("plain")
        with mock.patch.dict("os.environ", {doctor.TOPICS: "1"}):
            report.warn("tagged")
            report.topic = ""
            report.warn("other")
        self.assertEqual(report.lines, ["[WARN]  kb", "[WARN]  plain", "[WARN:company] tagged", "[WARN]  other"])
        del reload

    def test_a_sync_makes_the_board_run_doctor_again_at_its_next_question(self) -> None:
        runs: List[int] = []

        def counting(_root: Path) -> Dict[str, Any]:
            runs.append(1)
            return {"errors": 0, "first": "", "failed": ""}

        check = ready.Ready(self.root, StubLink(UP), counting)
        settled(check)
        check.answer(True)
        self.assertEqual(len(runs), 1)  # a clean doctor is kept for ten minutes
        check.drop_doctor()
        settled(check)
        self.assertEqual(len(runs), 2)

    def test_the_notes_of_the_doctor_about_the_company_join_the_knowledge_base_row(self) -> None:
        def noisy(_root: Path) -> Dict[str, Any]:
            return {"errors": 0, "first": "", "failed": "", "company": ["knowledge-base/ is not a git repository"], "company_n": 1}

        found = settled(ready.Ready(self.root, StubLink(UP), noisy))
        self.assertTrue(found["ready"])  # a note is never a gate
        kb = item(found, "kb")
        self.assertEqual((kb["state"], [problem["key"] for problem in kb["problems"]]), ("yellow", ["kb", "doctor"]))  # no knowledge base in this folder, and the note
        problem = next(entry for entry in found["problems"]["optional"] if entry["key"] == "doctor")
        self.assertEqual((problem["row"], problem["fix"]["to"], problem["fix"]["run"], problem["why"]), ("kb", "term", "harness doctor", "knowledge-base/ is not a git repository"))
        self.assertEqual(found["optional"]["count"], len(found["problems"]["optional"]))

    def test_the_doctor_deadline_is_five_minutes_unless_the_policy_says_otherwise(self) -> None:
        """1.6.104: a work computer took 80 s and more, and 90 s was the limit."""
        self.assertEqual(ready.doctor_seconds(self.root), 300.0)
        for value, wanted in ((600, 600.0), (5, 30.0), (99999, 1800.0), ("x", 300.0), (True, 300.0)):
            with mock.patch.object(ready.config, "policy_or_empty", return_value={"board": {"doctor_seconds": value}}):
                self.assertEqual(ready.doctor_seconds(self.root), wanted, value)

    def test_a_board_from_a_terminal_starts_doctor_before_a_page_asks(self) -> None:
        source = (support.REPO / ".harness" / "engine" / "modules" / "task" / "boardserve.py").read_text(encoding="utf-8")
        self.assertIn("        board.ready.start_doctor()  # the Enter screen waits for it", source)  # only without `ready`: the tests start no doctor of their own

    def test_vscode_and_copilot_lines_follow_the_agent_host(self) -> None:
        """H6: VS Code only has to be installed; Copilot waits while the host starts or the link connects, and is ok once the host lists a model."""
        found = settled(ready.Ready(self.root, StubLink(UP, installed=False), clean))
        self.assertEqual((line(found, "copilot")["state"], line(found, "copilot")["why"]), ("fail", "no-code"))  # 1.8.34: VS Code missing is the Copilot line failing
        self.assertEqual([entry["id"] for entry in found["checks"]], ["setup", "paired", "doctor", "copilot"])
        self.assertEqual([(entry["key"], entry["fix"]["kind"]) for entry in found["problems"]["required"]], [("copilot", "get-vscode")])
        self.assertEqual((found["button"]["kind"], found["button"]["program"], found["button"]["download"]), ("program", "VS Code", ready.PROGRAM_PAGES["vscode"]))
        self.assertFalse(found["ready"])
        for host, why in (("starting", "host-starting"), ("preparing", "host-preparing")):
            found = settled(ready.Ready(self.root, StubLink(UP, host=host), clean))
            self.assertEqual((line(found, "copilot")["state"], line(found, "copilot")["why"]), ("wait", why))
        down = {"ready": False, "bound": 0, "unbound": 0, "why": "lost"}
        found = settled(ready.Ready(self.root, StubLink(down), clean))
        self.assertEqual((line(found, "copilot")["state"], line(found, "copilot")["why"], found["ready"]), ("wait", "connecting", False))
        self.assertEqual(line(found, "copilot")["level"], "yellow")

    def test_pace_grows_the_waits_and_a_slow_code_command_stays_yellow(self) -> None:
        """1.8.15: at a factor of 5 the first wait and the default doctor deadline are 5 times the base (the doctor one stops at 1800)."""
        from core import pace
        with mock.patch.object(pace, "factor", return_value=5.0):
            with mock.patch.object(ready.config, "policy_or_empty", return_value={}):
                self.assertEqual(ready.doctor_seconds(self.root), 1500.0)
            with mock.patch.object(ready.config, "policy_or_empty", return_value={"board": {"doctor_seconds": 300}}):  # the shipped policy sets 300: it is scaled too
                self.assertEqual(ready.doctor_seconds(self.root), 1500.0)
            with mock.patch.object(ready.config, "policy_or_empty", return_value={"board": {"doctor_seconds": 600}}):
                self.assertEqual(ready.doctor_seconds(self.root), 1800.0)  # scaled, then kept under the top bound
            one = ready.Ready(self.root, StubLink({"ready": True, "bound": 0, "unbound": 0, "why": "ok"}), clean)
            one.found = {"errors": 1, "failed": "x", "timeout": 5}
            self.assertEqual(one.next_wait(), ready.RETRY_TIMEOUT * 5)
        with mock.patch.object(pace, "factor", return_value=1.0):
            with mock.patch.object(ready.config, "policy_or_empty", return_value={}):
                self.assertEqual(ready.doctor_seconds(self.root), ready.DOCTOR_TIMEOUT)

    def test_copilot_needs_a_model_from_the_host(self) -> None:
        found = settled(ready.Ready(self.root, StubLink(UP, {"models": 0}), clean))
        self.assertEqual((line(found, "copilot")["state"], line(found, "copilot")["why"], found["ready"]), ("wait", "models", False))
        found = settled(ready.Ready(self.root, StubLink(UP, {"models": 2}), clean))
        self.assertEqual((line(found, "copilot")["state"], line(found, "copilot")["n"]), ("ok", 2))

    def test_every_required_line_blocks_the_way_in(self) -> None:
        def boom(_root: Path) -> Dict[str, Any]:
            return {"errors": 3, "first": "bad", "failed": ""}

        check = ready.Ready(self.root, StubLink(UP, installed=False), boom)
        found = settled(check)
        self.assertFalse(found["ready"])  # VS Code not installed, Copilot waiting, doctor red: all of them stop the way in
        self.assertEqual([entry["id"] for entry in found["checks"] if entry["blocking"]], ["setup", "paired", "doctor", "copilot"])
        self.assertEqual((line(found, "doctor")["level"], line(found, "copilot")["level"]), ("red", "red"))
        self.assertEqual([entry["key"] for entry in found["problems"]["required"]], ["doctor", "copilot"])
        self.assertFalse(settled(check, paired=False)["ready"])  # and so does the pairing
        self.assertEqual(line(settled(check, paired=False), "paired")["level"], "red")
        self.assertTrue(settled(ready.Ready(self.root, StubLink(UP), clean))["ready"])

    def test_the_optional_block_is_in_the_answer_and_never_blocks(self) -> None:
        found = settled(ready.Ready(self.root, StubLink(UP), clean))
        self.assertTrue(found["ready"])  # no knowledge base, no repositories, no connections: it is still ready
        optional = found["optional"]
        self.assertEqual((optional["kb"], optional["count"]), (False, len(found["problems"]["optional"])))
        self.assertEqual(found["problems"]["optional"][0]["key"], "kb")  # no knowledge base is the first problem that belongs here
        self.assertEqual(found["problems"]["optional"][0]["row"], "kb")

    def test_a_pack_whose_program_is_not_found_is_a_yellow_row_with_a_problem_and_no_door(self) -> None:
        import tempfile
        from test_toolpacks import make
        from core import toolpacks

        with tempfile.TemporaryDirectory() as outside:
            toolpacks.add(self.root, str(make(Path(outside) / "tracker", needs={"programs": ["tracker-nowhere"], "trust": []})))
            found = settled(ready.Ready(self.root, StubLink(UP), clean))
        packs = item(found, "packs")
        self.assertEqual((packs["state"], packs["names"][0]["state"], packs["names"][0]["missing"]), ("yellow", "need", "tracker-nowhere"))
        problem = packs["problems"][0]
        self.assertEqual((problem["text"], problem["fix"]["to"], problem["fix"]["tab"], problem["fix"]["part"]), (messages.text("ready.p.program", programs="tracker-nowhere"), "tools", "local", "programs"))
        self.assertTrue(found["ready"], "a missing program is a dot, not a door")

    def test_an_unpaired_browser_blocks(self) -> None:
        found = settled(ready.Ready(self.root, StubLink(UP), clean), paired=False)
        self.assertEqual((line(found, "paired")["state"], line(found, "paired")["why"], found["ready"]), ("fail", "unpaired", False))
        self.assertEqual([(entry["key"], entry["fix"]) for entry in found["problems"]["required"]], [("paired", {})])
        self.assertTrue(settled(ready.Ready(self.root, StubLink(UP), clean))["ready"])

    def test_a_new_copy_says_get_ready(self) -> None:
        found = settled(ready.Ready(self.root, StubLink(UP), clean))
        self.assertEqual(found["problems"]["required"], [])
        with mock.patch.object(ready, "setup_done", return_value=False):
            found = settled(ready.Ready(self.root, StubLink(UP), clean))
        self.assertEqual([(entry["key"], entry["fix"]["to"], entry["fix"]["sec"]) for entry in found["problems"]["required"]], [("setup", "setup", "you")])
        self.assertFalse(found["ready"])

    def test_a_check_that_breaks_is_a_failed_line_and_the_answer_still_comes(self) -> None:
        class Broken(StubLink):
            def installed(self) -> Dict[str, Any]:
                raise OSError("the cache is gone")

        found = settled(ready.Ready(self.root, Broken({}), clean))
        self.assertEqual((line(found, "copilot")["state"], line(found, "copilot")["why"]), ("fail", "error"))  # the VS Code probe runs inside the Copilot line (1.8.34)
        self.assertIn("the cache is gone", line(found, "copilot")["detail"])
        self.assertFalse(found["ready"])

    def test_a_copy_set_up_without_the_wizard_and_without_vscode_is_not_ready_for_enter(self) -> None:
        """1.8.34: the Enter screen has no VS Code line; an older copy (set up by hand) or VS Code removed later is still caught, by the Copilot line."""
        (self.root / ".harness" / "policies").mkdir(parents=True, exist_ok=True)
        (self.root / ".harness" / "policies" / "target.override.json").write_text("{}", encoding="utf-8")  # the older marker of a copy that is set up
        self.assertTrue(ready.setup_done(self.root))
        found = settled(ready.Ready(self.root, StubLink(UP, installed=False), clean))
        self.assertEqual(line(found, "setup")["state"], "ok")
        self.assertEqual((line(found, "copilot")["state"], line(found, "copilot")["why"]), ("fail", "no-code"))
        self.assertFalse(found["ready"])
        self.assertEqual((found["button"]["kind"], found["button"]["program"]), ("program", "VS Code"))
        self.assertTrue(settled(ready.Ready(self.root, StubLink(UP), clean))["ready"])  # the same copy with VS Code is ready

    def test_a_vscode_check_that_errors_gives_the_doctor_button_and_a_real_text_never_a_dead_checking(self) -> None:
        class Broken(StubLink):
            def installed(self) -> Dict[str, Any]:
                raise OSError("the cache is gone")

        found = settled(ready.Ready(self.root, Broken({}), clean))
        self.assertEqual(found["button"]["kind"], "doctor")
        self.assertEqual(found["button"]["label"], messages.text("ready.btn.doctor.one"))
        problem = next(entry for entry in found["problems"]["required"] if entry["key"] == "copilot")
        self.assertEqual(problem["text"], messages.text("ready.r.error", what=messages.text("ready.what.copilot")))
        self.assertIn("the cache is gone", problem["why"])
        self.assertEqual(problem["fix"]["to"], "doctor")

    def test_a_copilot_check_that_errors_gives_the_doctor_button_and_a_generic_text(self) -> None:
        with mock.patch.object(ready.Ready, "copilot", side_effect=RuntimeError("the host table broke")):
            found = settled(ready.Ready(self.root, StubLink(UP), clean))
        self.assertEqual((line(found, "copilot")["state"], line(found, "copilot")["why"]), ("fail", "error"))
        self.assertEqual(found["button"]["kind"], "doctor")
        problem = next(entry for entry in found["problems"]["required"] if entry["key"] == "copilot")
        self.assertEqual(problem["text"], messages.text("ready.r.error", what=messages.text("ready.what.copilot")))
        self.assertIn("the host table broke", problem["why"])
        self.assertNotIn("ready.r.copilot.error", problem["text"] + problem["why"])

    def test_optional_items_that_cannot_be_read_are_one_note_not_a_gear_with_no_dot(self) -> None:
        check = ready.Ready(self.root, StubLink(UP), clean)
        with mock.patch.object(ready.Ready, "optional_made", side_effect=OSError("the folder is locked")):
            found = settled(check)
        self.assertEqual(found["optional"]["items"], [])
        self.assertEqual([(note["key"], note["text"]) for note in found["notes"]], [("read", messages.text("ready.note.read"))])
        self.assertIn("the folder is locked", found["notes"][0]["effect"])
        self.assertEqual([(entry["key"], entry["kind"]) for entry in found["optional"]["problems"]], [("read", "note")])
        self.assertTrue(found["ready"], "a note never blocks")

    def test_the_hover_table_goes_by_kind_then_environment_then_name_like_the_connections_window(self) -> None:
        check = ready.Ready(self.root, StubLink(UP), clean)
        systems = {"z-sql": {"toolpack": "sqlserver"}, "a-sql": {"toolpack": "sqlserver"}, "ado": {"toolpack": "ado"}, "b-sql": {"toolpack": "sqlserver"}}
        raw = [{"system": "z-sql", "env": "dev", "state": "ok"}, {"system": "b-sql", "env": "ist", "state": "ok"}, {"system": "ado", "env": "none", "state": "ok"}, {"system": "a-sql", "env": "ist", "state": "ok"},
               {"system": "b-sql", "env": "dev", "state": "ok"}]
        got = check.table(systems, raw)
        self.assertEqual([(row["system"], row["env"]) for row in got["rows"]], [("ado", ""), ("b-sql", "dev"), ("b-sql", "ist"), ("z-sql", "dev"), ("a-sql", "ist")])
        self.assertEqual([item["name"] for item in got["names"]], ["ado", "b-sql", "z-sql", "a-sql"], "the names of the row go in the same order")

    def test_a_connection_row_says_what_its_probe_found_and_why_a_call_was_refused(self) -> None:
        """1.7.24, kept without the VS Code part (H6): the rows of the connections are what the probes and the calls found."""
        from core import reach
        from modules.gate import external

        policies = self.root / ".harness" / "policies"
        policies.joinpath("tools.json").write_text(json.dumps({"schema_version": 1, "python": {}, "systems": {}}), encoding="utf-8")
        probe = f"{sys.executable} -c \"print('CORP\\\\me')\""
        systems = {"sql": {"reach": {"cli": "sqlcmd"}, "env_from": [{"pattern": "dev", "env": "dev"}, {"pattern": "ist", "env": "ist"}],
                           "needs": {"probes": {"dev": probe, "ist": probe}, "expect": r"^(CORP\\\S+)", "launch": "Save the sign-in in Connections."}}}
        policies.joinpath("tools.company.json").write_text(json.dumps({"systems": systems}), encoding="utf-8")
        board = lambda: settled(ready.Ready(self.root, StubLink(UP), clean))  # noqa: E731
        got = item(board(), "connections")
        self.assertEqual(got["rows"], [{"system": "sql", "env": "dev", "state": "unknown", "reason": "", "at": "", "pack": ""}, {"system": "sql", "env": "ist", "state": "unknown", "reason": "", "at": "", "pack": ""}])
        self.assertNotIn("env_wrong", got)
        self.assertNotIn("launch", got)
        reach.probe_all(self.root, systems, lambda command: external.run_probe(command, self.root))
        got = item(board(), "connections")
        self.assertEqual([(row["env"], row["state"], row["reason"]) for row in got["rows"]], [("dev", "ok", "CORP\\me"), ("ist", "ok", "CORP\\me")])
        reach.note_call(self.root, "sql", dict(systems["sql"], needs=dict(systems["sql"]["needs"], denied="Login failed")), "ist", "Msg 18456, Login failed for user", False)
        got = item(board(), "connections")
        self.assertEqual([row["state"] for row in got["rows"]], ["ok", "down"])
        self.assertIn("Save the sign-in in Connections.", got["rows"][1]["reason"])


class StalledCommandTests(TaskCase):
    def test_a_link_whose_code_command_never_answers_does_not_make_the_readiness_hang(self) -> None:
        release = threading.Event()

        def stalled() -> ahp.Connection:  # an agent host that never answers
            release.wait(30)
            raise ahp.NotReady("cli-failed")

        link = vslink.VsLink(self.root, opener=stalled, persist=False, turn=0.05)
        self.addCleanup(lambda: (release.set(), link.stop()))
        link.start()
        check = ready.Ready(self.root, link, clean)
        begun = time.monotonic()
        for _ in range(5):
            found = check.answer(True)
        self.assertLess(time.monotonic() - begun, 2.0)  # five polls, none waited on the command
        self.assertFalse(found["ready"])


class FakeHostReadinessTests(TaskCase):
    """The real link against a fake host: the models it lists, and what it says when Copilot is not signed in."""

    def make(self, models: List[Dict[str, Any]], fail: str = "") -> vslink.VsLink:
        folder = str(self.root).replace("\\", "/")
        folder = folder if folder.startswith("/") else "/" + folder
        item = {"resource": "ahp-session:/abc", "provider": "copilotcli", "title": "c", "status": 33, "modifiedAt": "2026-10-31T10:00:00.000Z", "workingDirectories": ["file://" + folder],
                "project": {"uri": "file://" + folder}, "defaultChat": "ahp-chat:/abc", "chats": [{"resource": "ahp-chat:/abc"}]}
        root_state = {"agents": [{"provider": "copilotcli", "models": models}]}

        def subscribe(params: Dict[str, Any]) -> Dict[str, Any]:
            if params["channel"] == "ahp-root:/":
                return {"snapshot": {"state": root_state}}
            if fail:
                raise ahp.AhpError(fail)
            return {"snapshot": {"state": {}}}

        self.host = FakeHost({"initialize": {"protocolVersion": "1.1.0"}, "listSessions": lambda _p: {"items": [item]}, "subscribe": subscribe, "unsubscribe": None})
        self.addCleanup(self.host.close)

        def opener() -> ahp.Connection:
            link = ahp.Connection(self.host.transport(), TOKEN)
            link.upgrade()
            link.hello()
            return link

        # a task whose session id is in no chat: the board reads the chat of this folder to look for it
        self.new()
        made = vslink.VsLink(self.root, opener=opener, persist=False, turn=0.05, backoff=ahp.Backoff(0.05, 0.2))
        made.installed = lambda: {"found": True, "version": "1.150.0", "off": False}  # type: ignore[method-assign] - no `code` in the tests: the host is the fake one
        made.host_state = lambda: {"state": "ready", "version": "1.150.0"}  # type: ignore[method-assign]
        self.addCleanup(made.stop)
        made.start()
        self.assertTrue(until(lambda: made.status()["ready"]))
        return made

    def test_a_host_that_lists_an_allowed_model_is_ready_for_copilot(self) -> None:
        link = self.make([{"id": "gpt-x", "policyState": "enabled"}, {"id": "off-one", "policyState": "disabled"}])
        found = settled(ready.Ready(self.root, link, clean))
        self.assertEqual((line(found, "copilot")["state"], line(found, "copilot")["n"]), ("ok", 1))
        self.assertTrue(found["ready"])

    def test_a_host_with_no_allowed_model_waits_for_one(self) -> None:
        link = self.make([{"id": "off-one", "policyState": "disabled"}])
        found = settled(ready.Ready(self.root, link, clean))
        self.assertEqual((line(found, "copilot")["state"], line(found, "copilot")["why"]), ("wait", "models"))

class ServedReadTests(ServeCase):
    def test_ready_is_a_read_with_the_headers_of_the_other_reads_and_tells_a_browser_that_is_not_paired(self) -> None:
        self.server  # noqa: B018
        status, data, _ = self.request("POST", "/api/ready", {}, header=False)
        self.assertEqual(status, 403)
        status, data, _ = self.request("POST", "/api/ready", {}, origin="http://evil.example")
        self.assertEqual(status, 403)
        status, data, _ = self.request("POST", "/api/ready", {}, host="evil.example:1")
        self.assertEqual(status, 403)
        status, data, _ = self.request("POST", "/api/ready", {})
        self.assertEqual(status, 200)
        self.assertEqual(line(data, "paired")["state"], "fail")
        self.assertEqual(line(data, "copilot")["why"], "off")  # the tests switch the link off
        self.assertFalse(data["ready"])
        self.assertNotIn("token", json.dumps(data).lower())
        status, data, _ = self.request("POST", "/api/ready", {}, cookie=self.pair())
        self.assertEqual(line(data, "paired")["state"], "ok")

    def test_the_pages_carry_the_name_and_the_release_the_screen_shows(self) -> None:
        status, data, _ = self.request("GET", "/")
        self.assertEqual(status, 200)
        page = self.whole(data["text"])  # the data is in the page, the scripts are the files it links
        self.assertIn('"user"', page)
        self.assertIn('"version"', page)
        self.assertIn("const SERVE = (function", page)
        self.assertIn("/api/ready", page)


class PageTests(unittest.TestCase):
    def pages(self) -> Dict[str, str]:
        row = {"task": "a", "name": "a", "status": "open", "kind": "dev", "tier": "full", "state": "waiting", "waiting": "x", "waiting_why": "plan", "waited_s": 5, "brief": None, "report": "", "actions": []}
        return {
            "board": taskhtml.board_page([row], "2026-10-31T00:00:00+00:00"),
            "served": taskhtml.board_page([row], "2026-10-31T00:00:00+00:00", serve={"actions": [], "refresh": 3, "user": "Ann", "version": "1.6.15"}),
            "desk": taskhtml.desk_page({"name": "a"}),
            "desk served": taskhtml.desk_page({"name": "a"}, {"actions": [], "refresh": 10, "user": "Ann", "version": "1.6.15"}),
        }

    def test_only_a_served_page_has_the_enter_screen(self) -> None:
        for name, page in self.pages().items():
            if "served" in name:
                self.assertIn("#enter{position:fixed", page, name)
                self.assertIn("/api/ready", page, name)
                self.assertLess(page.index("const SHELL = (function"), page.index("/api/ready"), name)  # after the shell: it uses SHELL.isOpen
                self.assertLess(page.index("/api/ready"), page.index("SHELL.provide(() =>"), name)  # before the page that draws the board
            else:
                self.assertNotIn("#enter{", page, name)
                self.assertNotIn("/api/ready", page, name)

    def test_the_screen_has_no_bypass_and_no_data_of_tasks(self) -> None:
        code = (WEB / "enter.js").read_text(encoding="utf-8")
        self.assertIn("chk0.ready", code)
        self.assertNotIn("DATA.rows", code)  # status only, no task data
        self.assertNotIn("localStorage.getItem(SEEN", code)  # nothing that lets a person skip it: the only memory is the tab's own session
        self.assertEqual(set(re.findall(r"localStorage\.\w+\((\w+)", code)), {"HINT_KEY"})  # (1.8.32) the one thing kept in the browser is that it has seen the screen, for the hint
        for call in re.findall(r'ask\("(/api/[a-z]+)"', code):
            self.assertIn(call, ("/api/ready", "/api/gh", "/api/host", "/api/reopen", "/api/update"))  # the one read, gh's web sign-in, the agent host's restart and the pair button (1.8.x), the paired browser only

    def test_every_text_of_the_screen_is_in_both_languages(self) -> None:
        code = (WEB / "enter.js").read_text(encoding="utf-8")
        en, zh = messages.table("en"), messages.table("zh")
        used = set(re.findall(r'"(board\.enter\.[a-z0-9.\-]*[a-z0-9])"', code))
        for key in used:
            self.assertIn(key, en, key)
        names = {key for key in en if key.startswith(("board.enter.", "board.ready.", "ready."))}
        self.assertEqual(names, {key for key in zh if key.startswith(("board.enter.", "board.ready.", "ready."))})

    def test_no_motion_under_lite_and_reduced_motion_and_the_colours_are_tokens(self) -> None:
        css = (WEB / "enter.css").read_text(encoding="utf-8")
        self.assertIn("html.lite #enter", css)
        self.assertIn("prefers-reduced-motion:reduce", css)
        self.assertNotRegex(css, r"#[0-9a-fA-F]{3,6}\b")  # no hex colour: every colour is a token
        code = (WEB / "enter.js").read_text(encoding="utf-8")
        self.assertIn("still()", code)
        self.assertIn("prefers-reduced-motion: reduce", code)


class FirstRunPolishTests(unittest.TestCase):
    """1.8.32 (A2, A5, #38): a new copy lands on the wizard, the hint of hold to charge waits, a page loaded again has no opening."""

    def test_a_new_copy_is_opened_at_the_wizard_and_a_set_up_one_at_the_board(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".harness" / "policies").mkdir(parents=True)
            fake = mock.Mock(root=root)
            fake.is_fresh = lambda: boardserve.Board.is_fresh(fake)
            self.assertEqual(boardserve.Board.page_address(fake, "http://127.0.0.1:1/", "abc"), "http://127.0.0.1:1/setup#pair=abc")
            (root / ".harness" / "policies" / "user.override.json").write_text('{"setup_done": true}', encoding="utf-8")
            self.assertEqual(boardserve.Board.page_address(fake, "http://127.0.0.1:1/", "abc"), "http://127.0.0.1:1/#pair=abc")

    def test_the_wizard_page_counts_for_the_launcher_and_the_page_tells_the_screen_it_is_new(self) -> None:
        for text in ('board.look_at_page(True)  # (1.8.32) a new copy', '"fresh": self.is_fresh()'):
            self.assertIn(text, (Path(boardserve.__file__)).read_text(encoding="utf-8"))
        code, css = (WEB / "enter.js").read_text(encoding="utf-8"), (WEB / "enter.css").read_text(encoding="utf-8")
        self.assertIn('DATA.serve.fresh ? " fresh"', code)
        self.assertIn("#enter.fresh .en-foot{display:none}", css)

    def test_the_hint_is_not_for_the_first_visit_and_comes_after_three_seconds_on_the_wordmark(self) -> None:
        code, css = (WEB / "enter.js").read_text(encoding="utf-8"), (WEB / "enter.css").read_text(encoding="utf-8")
        self.assertIn("HINT_AFTER = 3000", code)
        self.assertIn("if (!visited) return;", code)  # the first visit binds nothing: no hint
        self.assertIn('svg.addEventListener("pointerenter"', code)
        self.assertIn('hint.classList.add("on")', code)
        self.assertRegex(css, r"\.en-hint\{[^}]*opacity:0;visibility:hidden")
        self.assertIn(".en-hint.on{opacity:1;visibility:visible", css)

    def test_a_page_loaded_again_has_no_opening(self) -> None:
        code = (WEB / "enter.js").read_text(encoding="utf-8")
        self.assertIn('nav.type === "reload"', code)
        self.assertIn("if (play && !reloaded)", code)  # (1.8.34) the guard of the opening: a reload has none (the opening itself is still under MOTION)

    def test_the_label_of_a_kept_answer_is_made_again_in_the_language_of_now(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".harness" / "policies").mkdir(parents=True)
            check = ready.Ready(root, mock.Mock())
            checks = [{"id": name, "state": "ok", "why": "ok", "blocking": True, "group": "required"} for name in ready.Ready.REQUIRED]
            check.kept = {"ready": True, "checks": checks, "button": {"kind": "enter", "label": "old words"}, "problems": {"required": []}}
            check.asked_at = check.clock()
            check.worker = mock.Mock(is_alive=lambda: True)
            try:
                with mock.patch.dict(os.environ, {"HARNESS_LANGUAGE": "zh"}):
                    messages.reset()
                    zh = check.latest(True)["button"]["label"]
                with mock.patch.dict(os.environ, {"HARNESS_LANGUAGE": "en"}):
                    messages.reset()
                    en = check.latest(True)["button"]["label"]
            finally:
                messages.reset()
        self.assertEqual((zh, en), (messages.table("zh")["ready.btn.enter"], messages.table("en")["ready.btn.enter"]))


class BlockPageTests(unittest.TestCase):
    """1.7.38, block B: the blocks at the top of the board after Enter, and the VS Code button."""

    def pages(self) -> Dict[str, str]:
        return PageTests().pages()

    def test_the_served_pages_carry_the_shared_part_before_the_screen_and_only_the_board_the_blocks(self) -> None:
        pages = self.pages()
        for name in ("served", "desk served"):
            self.assertLess(pages[name].index("const READY = (function"), pages[name].index("/api/ready"), name)  # readyui.js before enter.js: the screen uses it
        self.assertIn("const READYBAR = (function", pages["served"])
        self.assertLess(pages["served"].index("const READYBAR = (function"), pages["served"].index("[READYBAR.node()]"))  # the board puts it under its header
        self.assertIn(".rd-wrap{", pages["served"])
        for name in ("board", "desk", "desk served"):
            self.assertNotIn("const READYBAR", pages[name], name)
        for name in ("board", "desk"):
            self.assertNotIn("const READY =", pages[name], name)  # a page on disk calls nothing out

    def test_the_board_block_is_the_red_one_alone_and_it_cannot_be_hidden(self) -> None:
        """O5: the yellow block (optional problems, with its hide and fingerprint) is the dot on the gear now; the red block stays."""
        code = (WEB / "readybar.js").read_text(encoding="utf-8")
        for gone in ("harness.ready.hidden", "localStorage", "fingerprint", "function yellow(", "board.ready.hide", "board.ready.show", "board.ready.yellow"):
            self.assertNotIn(gone, code, gone)
        red = code[code.index("function red("):code.index("function paint(")]
        self.assertIn('role: "alert"', red)
        self.assertIn("READY.notes(data.notes)", code)  # the optional things are the dot on the gear
        css = (WEB / "readybar.css").read_text(encoding="utf-8")
        self.assertNotIn("rd-yellow", css)
        self.assertIn("html.rd-red .vs-banner{display:none}", css)

    def test_the_board_asks_the_same_answer_as_the_screen_and_not_while_the_screen_is_up(self) -> None:
        code = (WEB / "readybar.js").read_text(encoding="utf-8")
        self.assertIn("READY.fetch(false, 8)", code)  # 1.9.x: the same read as the screen's, from the stream's topic when it carries it (readyui.js asks `/api/ready` otherwise)
        self.assertIn('root.classList.contains("en-open")', code)
        self.assertNotRegex(code, r"SERVE\.post\(")

    def test_every_fix_the_server_gives_leads_somewhere_the_page_knows(self) -> None:
        import tempfile
        from core import readyitems

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".harness" / "policies").mkdir(parents=True)
            listed = readyitems.items(root)
        fixes = [problem["fix"] for entry in listed for problem in entry["problems"]] + [entry["fix"] for entry in listed]
        ui = (WEB / "readyui.js").read_text(encoding="utf-8")
        for fix in [item for item in fixes if item]:
            self.assertIn(f'fix.to === "{fix["to"]}"', ui, fix)
            self.assertIn(fix["tab"] if fix["to"] in ("tools", "kb") else fix["sec"], ("packs", "connections", "local", "company", "repos"), fix)
        self.assertIn('fix.to === "identities"', ui)  # H6: the main Windows account of the agent host
        self.assertIn("TOOLS.open(fix.tab, given.done, fix.part || undefined)", ui)

class DockOnEnterTests(unittest.TestCase):
    """1.7.34: the Enter screen has no gear; the dock comes down; a key counts after a window closed and not while the ? panel is open."""

    def test_the_gear_stays_on_the_screen_under_the_dock_column(self) -> None:
        """The gear is the board's own panel (theme, wallpaper, language): the Enter screen keeps it, as every page does (1.7.35; 1.7.34 had hidden it by mistake)."""
        css = (taskhtml.WEB / "dock.css").read_text(encoding="utf-8")
        self.assertNotIn(".sh-gear{display:none}", css)

    def test_a_key_counts_after_a_window_closed_but_not_in_the_panel_and_not_enter_on_a_button(self) -> None:
        code = (taskhtml.WEB / "enter.js").read_text(encoding="utf-8")
        self.assertIn('document.querySelector(".dock-panel:not([hidden])")', code)
        self.assertIn('target.closest(".dock-btn") && (event.key === "Enter" || event.key === " ")', code)
        self.assertNotIn("[data-identities],.dock-btn,.dock-panel", code, "a dock button no longer keeps every key from the screen")


class CornerTests(unittest.TestCase):
    def test_the_greeting_has_the_corner_and_the_search_pill_stands_to_its_left(self) -> None:
        css, script = (taskhtml.WEB / "enter.css").read_text(encoding="utf-8"), (taskhtml.WEB / "enter.js").read_text(encoding="utf-8")
        self.assertIn("html.en-open .sh-pill{right:var(--en-hi,16px)}", css)
        self.assertNotIn("margin-right:176px", css)
        self.assertIn('root.style.setProperty("--en-hi"', script)


class PaceInCallTests(unittest.TestCase):
    def test_serve_call_scales_its_seconds_by_the_pace_in_one_place(self) -> None:
        serve = (WEB / "serve.js").read_text(encoding="utf-8")
        body = serve[serve.index("function callNow("):]
        body = body[: body.index("function speak(")]  # the next function after the call (1.9.5: `file`, the wallpaper's, is gone)
        self.assertIn("DATA.pace", serve)
        self.assertIn("(base || 8) * PACE", body)
        self.assertIn("seconds * 1000", body)


class EnterMotionTests(unittest.TestCase):
    """1.8.34 (E1-E6, W10): the opening, the robot's place, the button's label, the way to the board, the entrance from the wizard. Everything goes through MOTION and ROBOT.act."""

    def setUp(self) -> None:
        self.code = (WEB / "enter.js").read_text(encoding="utf-8")
        self.css = (WEB / "enter.css").read_text(encoding="utf-8")

    def test_the_wordmark_appears_whole_not_letter_by_letter(self) -> None:
        self.assertNotIn("enrise", self.css)  # (E1) the letters no longer rise one by one as SVG on the main thread
        self.assertNotIn("calc(var(--i)*70ms", self.css)
        self.assertNotIn("#enter.intro", self.css)
        body = self.code[self.code.index("function begin()"):self.code.index("function finish(")]
        self.assertIn("MOTION.play(pair[0]", body)  # one move for the wordmark's whole picture and its reflection
        self.assertIn("ms: 300", body)
        self.assertNotIn("wm.gs", body)  # no letter of its own
        self.assertIn("delay: fromWizard ? 450 : 300", body)  # the button last

    def test_the_robot_rests_eight_pixels_over_the_letters_and_the_opening_does_not_move_it(self) -> None:
        self.assertIn("CLEAR = 8", self.code)
        self.assertIn("new DOMMatrixReadOnly(tr).m42", self.code)  # placed for where the wordmark rests, not where the opening has lifted it
        self.assertIn("FEET_3D = .026", self.code)  # measured on the silhouette (a magenta backdrop), flat and 3D, at 1440, 1280 and 820
        self.assertNotIn("FLOAT", self.code)

    def test_the_label_is_swapped_when_the_kind_changes_and_written_in_place_inside_a_kind(self) -> None:
        body = self.code[self.code.index("function paintLabel("):self.code.index("function render()")]
        self.assertIn("MOTION.swap(label", body)
        self.assertIn("kind !== before", body)  # a new percent of `preparing` is no swap
        self.assertIn("opening", body)  # the first label comes with the opening
        self.assertIn("MOTION.play(go, [{width:", body)  # glides only when it is longer than the minimum width
        self.assertIn("min + 1", body)
        self.assertIn('kind === "enter" && before !== "check"', body)
        self.assertIn('ROBOT.act(bot, "glow")', self.code)
        self.assertIn(".en-bot.glowing .r-eye{animation:none}", self.css)  # no blink in that second

    def test_the_way_to_the_board_is_two_moves_in_turn(self) -> None:
        body = self.code[self.code.index("function finish("):self.code.index("// What the button does")]
        self.assertIn("scale(1.02)", body)
        self.assertIn("ms: 120", body)
        self.assertLess(body.index("MOTION.play(enter"), body.index("MOTION.play(app"))
        self.assertIn("done.then(() => { gone(); MOTION.play(app", body)  # the board comes in only when Enter is gone
        self.assertIn("html.en-open main{visibility:hidden}", self.css)  # the board stays held back while Enter leaves
        self.assertNotIn("transition:opacity .38s", self.css)

    def test_a_page_loaded_again_fades_in_and_the_wizard_hand_over_plays_the_entrance(self) -> None:
        self.assertIn('MOTION.taken("from-wizard")', self.code)
        self.assertIn("!reloaded && typeof MOTION", self.code)
        self.assertIn("MOTION.play(enter, [{opacity: 0}, {opacity: 1}], {ms: 160})", self.code)  # E6
        body = self.code[self.code.index("function begin()"):self.code.index("function finish(")]
        self.assertIn("ms: 500", body)  # the robot flies in from the top centre
        self.assertIn("scale: k", body)  # small: its head is the wizard's head box (FLY)
        self.assertIn("m-veil enter-bg", body)  # the background is the Enter background first
        self.assertIn("delay: at", body)  # the wordmark when the robot is halfway

    def test_after_the_wizard_the_button_waits_for_the_first_answer_and_the_robot_starts_at_the_wizards_head(self) -> None:
        self.assertIn("const FLY = {x: .5, y: 35.5, head: 30};", self.code)  # the one constant: the wizard's head, a 30 px box centred at the middle of the top, 35.5 px down
        self.assertIn('enter.classList.add("waiting")', self.code)
        self.assertIn("#enter.waiting .en-cta{visibility:hidden}", self.css)  # no grey Checking button before the first answer
        self.assertIn('view().kind !== "check") || chk0.error) releaseButton()', self.code)
        self.assertIn("}, 1000);", self.code[self.code.index("function holdButton"):self.code.index("function releaseButton")])  # the dots after a second
        self.assertIn("setTimeout(releaseButton, 6000)", self.code)
        self.assertIn('enter.classList.contains("waiting")', self.code[self.code.index("function paintLabel("):self.code.index("function render()")])  # the label is written, not swapped, while it waits

    def test_under_still_the_robot_is_simply_awake(self) -> None:
        self.assertIn("if (still()) wake();", self.code)  # no head turning up at 1.5 s under reduced motion or Lite

    def test_no_move_is_longer_than_300_ms_but_the_robots_and_nothing_per_frame(self) -> None:
        body = self.code[self.code.index("function begin()"):self.code.index("function finish(")]
        for ms in re.findall(r"ms: (\d+)", body):
            if ms != "500":  # the robot's flight (W10) is the one longer move, allowed for the robot
                self.assertLessEqual(int(ms), 300)
        self.assertNotIn("requestAnimationFrame", body)


class QuietSpeedTests(TaskCase):
    """1.8.x (F6, F11): a page that does not watch the checks gets the kept answer; only a live page keeps the worker going, and gh is kept long while signed in."""

    def make(self):
        now = [1000.0]
        check = ready.Ready(self.root, StubLink(UP), clean, clock=lambda: now[0])
        calls: List[bool] = []
        real = check.answer

        def counted(paired: bool) -> Dict[str, Any]:
            calls.append(getattr(check.mode, "live", True))
            return real(paired)

        check.answer = counted  # type: ignore[method-assign]
        return check, now, calls

    def idle(self, check: ready.Ready) -> None:
        for thread in (check.once, check.worker):
            if thread is not None:
                thread.join(5)

    def test_quiet_asks_work_out_one_answer_a_quarter_hour_not_one_per_pause(self) -> None:
        check, now, calls = self.make()
        with mock.patch.object(ready, "KEEP_EVERY", 0):
            check.latest(True)  # the first answer: one pass
            self.idle(check)
            self.assertEqual(len(calls), 1)
            for _ in range(360):  # half an hour of a board page asking every 5 s... and the worker never starts
                now[0] += 5
                check.latest(True)
                self.idle(check)
            self.assertEqual(len(calls), 1 + 2)  # QUIET_EVERY is 15 min: the first answer, then one at 15 and one at 30 min
            self.assertFalse(check.worker is not None and check.worker.is_alive())
            self.assertEqual(calls[1:], [False] * (len(calls) - 1))  # quiet passes are not live

    def test_a_quiet_ask_inside_the_quiet_time_does_not_work_anything_out(self) -> None:
        check, now, calls = self.make()
        check.latest(True)
        self.idle(check)
        now[0] += ready.QUIET_EVERY - 1
        check.latest(True)
        self.idle(check)
        self.assertEqual(len(calls), 1)
        now[0] += 2
        check.latest(True)
        self.idle(check)
        self.assertEqual(len(calls), 2)

    def test_a_kept_host_starting_is_worked_out_again_after_the_short_gap_and_an_ok_answer_waits_the_quarter_hour(self) -> None:
        """H12: the red block said "The agent host is starting" for up to 15 min after the host was linked: a quiet pass made while the host started was kept QUIET_EVERY s."""
        check, now, calls = self.make()
        check.link._host = "starting"
        check.latest(True)
        self.idle(check)
        self.assertEqual((line(check.kept, "copilot")["state"], line(check.kept, "copilot")["why"]), ("wait", "host-starting"))
        check.link._host = "ready"  # the link comes up: nothing marks the kept answer stale
        now[0] += ready.WAIT_EVERY - 1
        check.latest(True)
        self.idle(check)
        self.assertEqual(len(calls), 1, "inside the short gap: the kept answer")
        now[0] += 2
        check.latest(True)
        self.idle(check)
        self.assertEqual(len(calls), 2)
        self.assertEqual(line(check.latest(True), "copilot")["state"], "ok")
        now[0] += ready.WAIT_EVERY + 1  # a kept ok answer still waits QUIET_EVERY
        check.latest(True)
        self.idle(check)
        self.assertEqual(len(calls), 2)
        check.link._host = "failed"  # a host that is really down is a fail: its normal schedule
        now[0] += ready.QUIET_EVERY
        check.latest(True)
        self.idle(check)
        self.assertEqual(line(check.latest(True), "copilot")["why"], "host-failed")
        now[0] += ready.WAIT_EVERY + 1
        check.latest(True)
        self.idle(check)
        self.assertEqual(len(calls), 3)

    def test_a_live_ask_starts_the_worker_and_keeps_today_s_pace(self) -> None:
        check, now, calls = self.make()
        with mock.patch.object(ready, "KEEP_EVERY", 0.01):
            check.latest(True)
            self.idle(check)
            check.latest(True, True)
            self.assertTrue(until(lambda: len(calls) >= 4))
            check.asked_at = -1e9
            self.idle(check)
        self.assertTrue(calls[-1])  # live passes

    def test_the_live_pause_is_ten_seconds_and_a_change_the_board_makes_ends_it(self) -> None:
        """1.9.2 (P3): the Enter screen's loop worked an answer out every 2 s (20,000 file looks a minute); now every 10 s, and at once when the board itself changes something (`dirty`: Check again, a sign-in, a setting)."""
        self.assertEqual(ready.KEEP_EVERY, 10.0)
        check, now, calls = self.make()
        check.latest(True, True)
        self.assertTrue(until(lambda: len(calls) >= 1))
        time.sleep(1.3)
        self.assertEqual(len(calls), 1, "the pause has not run out")
        with check.lock:
            check.dirty = True
        self.assertTrue(until(lambda: len(calls) >= 2))
        check.asked_at = -1e9  # nobody asks any more: the worker stops at its next look
        self.idle(check)

    def test_the_live_worker_stops_when_no_page_looks_and_the_next_live_ask_starts_it_again(self) -> None:
        """1.9.x (the hub core): the checks are kept fresh only while a page is connected and in front (`looking`, set by the board)."""
        check, now, calls = self.make()
        front = [True]
        check.looking = lambda: front[0]
        with mock.patch.object(ready, "KEEP_EVERY", 0.01):
            check.latest(True, True)
            self.assertTrue(until(lambda: len(calls) >= 3))
            front[0] = False
            self.assertTrue(until(lambda: check.worker is None or not check.worker.is_alive()))
            self.idle(check)
            count = len(calls)
            time.sleep(0.2)
            self.assertEqual(len(calls), count, "nothing is worked out while no page looks")
            front[0] = True
            check.latest(True, True)
            self.assertTrue(until(lambda: len(calls) > count))
            front[0] = False
            self.idle(check)

    def test_a_reader_that_does_not_block_never_waits_for_the_first_answer(self) -> None:
        check, now, calls = self.make()
        gate = threading.Event()
        real = check.answer
        check.answer = lambda paired: (gate.wait(5), real(paired))[1]  # type: ignore[method-assign]
        began = time.monotonic()
        first = check.latest(True, False, block=False)
        self.assertLess(time.monotonic() - began, 0.5)
        self.assertEqual({line["state"] for line in first["checks"]}, {"check"})
        gate.set()
        self.idle(check)

    def test_a_change_the_board_knows_is_worked_out_at_once(self) -> None:
        check, now, calls = self.make()
        check.latest(True)
        self.idle(check)
        for change in (check.forget_gh, check.drop_doctor, check.drop_optional):
            before = len(calls)
            now[0] += 1
            check.latest(True)
            self.idle(check)
            self.assertEqual(len(calls), before, "nothing changed: nothing is worked out")
            change()
            check.latest(True)
            self.idle(check)
            self.assertEqual(len(calls), before + 1, change.__name__)

    def test_an_answer_that_could_not_be_worked_out_again_is_not_shown_as_ok(self) -> None:
        check, now, calls = self.make()
        check.latest(True)
        self.idle(check)
        self.assertTrue(check.kept["ready"] is True or check.kept["checks"])
        check.kept["ready"] = True
        now[0] += ready.QUIET_LIMIT + 1
        with mock.patch.object(check, "pass_once"):  # the pass hangs or fails to start
            found = check.latest(True)
        self.assertFalse(found["ready"])
        self.assertTrue(all(one["state"] == "check" for one in found["checks"]))

    def test_gh_is_asked_once_in_five_minutes_when_signed_in_and_quiet(self) -> None:
        check, now, _calls = self.make()
        counted = []
        with mock.patch.object(ready.ghauth, "check", side_effect=lambda root=None, extra=None, known=None: counted.append(known) or dict(SIGNED)):
            check.mode.live = False
            try:
                for _ in range(10):
                    check.gh_state({"state": "none"})
                    now[0] += 20
                self.assertEqual(len(counted), 1)  # 200 s
                now[0] += 120
                check.gh_state({"state": "none"})
                self.assertEqual(len(counted), 2)
                self.assertEqual(counted[1], {"/usr/bin/gh": "2.0.0"})  # `gh --version` is not run again
                check.forget_gh()
                check.gh_state({"state": "none"})
                self.assertEqual((len(counted), counted[2]), (3, None))  # forgotten: the version is asked again too
                check.mode.live = True  # a live asker: every 20 s as before
                now[0] += 21
                check.gh_state({"state": "none"})
                self.assertEqual(len(counted), 4)
            finally:
                check.mode.live = True

    def test_gh_not_signed_in_is_asked_again_after_twenty_seconds(self) -> None:
        check, now, _calls = self.make()
        counted = []
        out = dict(SIGNED, signed_in=False, why="not-signed-in", login="")
        with mock.patch.object(ready.ghauth, "check", side_effect=lambda root=None, extra=None, known=None: counted.append(1) or dict(out)):
            check.mode.live = False
            try:
                check.gh_state({"state": "none"})
                now[0] += 21
                check.gh_state({"state": "none"})
            finally:
                check.mode.live = True
        self.assertEqual(len(counted), 2)

    def test_the_pages_that_watch_the_checks_say_so(self) -> None:
        for name in ("enter.js", "wizard.js"):  # (front-end rework) the account left the foot of Settings: its Copilot place is the wizard's page, which watches the checks
            self.assertRegex((WEB / name).read_text(encoding="utf-8"), r"live: true|READY\.fetch\(true", name)  # 1.9.x: through `READY.fetch(true)`, which asks `/api/ready {live: true}` or reads the `ready:live` topic
        for name in ("readybar.js", "topmenu.js"):
            text = (WEB / name).read_text(encoding="utf-8")
            self.assertNotIn("live: true", text)
            self.assertNotIn("READY.fetch(true", text)
        ui = (WEB / "readyui.js").read_text(encoding="utf-8")
        self.assertIn('live ? {live: true} : {}', ui)  # the fallback asks as before
        self.assertIn('live ? "ready:live" : "ready"', ui)

    def test_no_page_asks_the_ready_endpoint_by_itself_any_more(self) -> None:
        """1.9.x: every reader goes through `READY.fetch` (the topic when the stream carries it); `readyui.js` and the wizard's fallback are the only places that name the path."""
        for path in sorted(WEB.glob("*.js")):
            text = path.read_text(encoding="utf-8")
            if path.name in ("readyui.js", "wizard.js", "topmenu.js"):  # the wizard and the menu keep a fallback when READY is not there
                continue
            self.assertNotIn('"/api/ready"', text.replace('`/api/ready`', ''), path.name)


def board_out(part: str, errors: Dict[str, List[str]]) -> str:
    """What the board's doctor prints for `part` ("all", "setup", "records"): a step of each part, with the errors given for it."""
    steps = {"setup": ["python", "overrides"], "records": ["hook_timeouts"]}
    order = [("setup", "python"), ("records", "hook_timeouts"), ("setup", "overrides")]  # as STEPS runs them: the parts interleave
    out = []
    for place, (name, step) in enumerate(order):
        if part in ("all", name) and step in steps[name]:
            out.append(f"[MARK]  step {name}:{step}:{place * 5}")
            out += [f"[ERROR] {text}" for text in errors.get(step, [])]
    total = sum(len(errors.get(step, [])) for name, step in order if part in ("all", name))
    return "\n".join(out + [json.dumps({"errors": total})]) + "\n"


class DoctorPartsTests(TaskCase):
    """(doctor-split) The board runs the whole doctor at its start and on Check again; then the records part by its own clock and the setup part when a marked file changed or SETUP_EVERY is over."""

    def make(self, errors: Dict[str, List[str]]) -> Any:
        now, runs = [1000.0], []

        def doctor(_root: Path) -> Dict[str, Any]:
            part = check.running_part
            runs.append(part)
            text = board_out(part, errors)
            parts = ready.read_doctor(text, 1 if any(errors.values()) else 0, part)
            if part in ready.PARTS:
                parts = {part: parts.get(part) or {"items": [], "hooks": [], "seen": "", "steps": 0, "code": 0}}
            return {**ready.summary(list(parts.values())), "parts": parts}

        check = ready.Ready(self.root, StubLink(UP), doctor, clock=lambda: now[0])
        return check, now, runs

    def walk(self, check: Any, now: List[float], minutes: int) -> None:
        for _ in range(minutes * 2):  # a page that asks every 30 s
            now[0] += 30
            check.answer(True)
            until(lambda: not check.running)

    def test_25_quiet_minutes_run_the_whole_once_and_the_records_twice(self) -> None:
        check, now, runs = self.make({})
        settled(check)
        self.walk(check, now, 25)
        self.assertEqual(runs, ["all", "records", "records"])

    def test_a_changed_file_runs_the_setup_part_within_the_mark_s_time(self) -> None:
        check, now, runs = self.make({})
        settled(check)
        self.walk(check, now, 1)
        policy = self.root / ".harness" / "policies" / "task.override.json"
        policy.parent.mkdir(parents=True, exist_ok=True)
        policy.write_text("{}", encoding="utf-8")
        for _ in range(int(ready.MARK_EVERY / 30) + 1):
            now[0] += 30
            check.answer(True)
            until(lambda: not check.running)
        self.assertEqual(runs, ["all", "setup"])

    def test_check_again_runs_the_whole(self) -> None:
        check, now, runs = self.make({})
        settled(check)
        now[0] += 60
        check.doctor_again()
        until(lambda: not check.running)
        self.assertEqual(runs, ["all", "all"])

    def test_the_parts_together_say_what_the_whole_says_in_the_same_order(self) -> None:
        errors = {"python": ["setup one"], "hook_timeouts": ["a timeout"], "overrides": ["setup two"]}
        whole = ready.summary(list(ready.read_doctor(board_out("all", errors), 1).values()))
        check, now, runs = self.make(errors)
        found = settled(check)
        self.assertEqual(line(found, "doctor")["detail"], "setup one")
        self.assertEqual(check.found, whole)
        self.assertEqual(whole["lines"], ["setup one", "a timeout", "setup two"])
        self.walk(check, now, 3)  # both parts have errors: they come back together, as one whole run
        self.assertEqual(check.found, whole, runs)
        self.assertEqual(set(runs), {"all"})
        policy = self.root / ".harness" / "policies" / "task.override.json"
        policy.parent.mkdir(parents=True, exist_ok=True)
        policy.write_text("{}", encoding="utf-8")  # the setup part runs alone: its lines go back in their place among the records' kept ones
        check.mark_kept = None
        now[0] += 1
        check.answer(True)
        until(lambda: not check.running)
        self.assertEqual(runs[-1], "setup")
        self.assertEqual(check.found, whole)

    def test_a_fixed_error_goes_when_its_part_runs_again(self) -> None:
        """Review round 1: the whole run's exit code went with both parts, so a records part kept an error the setup part had fixed."""
        errors = {"overrides": ["a broken policy"]}
        check, now, runs = self.make(errors)
        self.assertEqual(settled(check)["ready"], False)
        errors.clear()
        policy = self.root / ".harness" / "policies" / "task.override.json"
        policy.parent.mkdir(parents=True, exist_ok=True)
        policy.write_text("{}", encoding="utf-8")
        check.mark_kept = None
        now[0] += 1
        check.answer(True)
        until(lambda: not check.running)
        self.assertEqual(runs[-1], "setup")
        self.assertEqual((check.found["errors"], check.found["first"]), (0, ""))

    def test_a_line_before_any_step_belongs_to_the_part_that_ran(self) -> None:
        text = "[ERROR] registry.json cannot be read\n{\"errors\": 1}\n"
        parts = ready.read_doctor(text, 1, "records")
        self.assertEqual([item[2] for item in parts["records"]["items"]], ["registry.json cannot be read"])

    def test_a_part_with_errors_comes_back_sooner_and_a_clean_one_waits(self) -> None:
        check, now, runs = self.make({"hook_timeouts": ["a timeout"]})
        settled(check)
        self.walk(check, now, 4)
        self.assertEqual(runs.count("setup"), 0)  # clean: it waits for SETUP_EVERY
        self.assertGreaterEqual(runs.count("records"), 2)  # 1 and 2 minutes, as RETRY_FAILED


if __name__ == "__main__":
    unittest.main()
