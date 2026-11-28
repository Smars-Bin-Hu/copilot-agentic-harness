"""The hook answers before Copilot stops waiting for it (hook concurrency). Copilot waits `LIMIT` seconds (`timeoutSec` of `.github/hooks/harness.json`) and then runs the call without the harness; `launch.py` loads `hookdeadline.py`, which answers `MARGIN` seconds before that,
counted from the `timestamp` of the payload: a refusal for a tool call, the words as context for a prompt or a session start, `{}` for any other event, and one line in the log of the session. See
`.claude/loops/2026-11-25-hook-concurrency/DESIGN.md` section 2.

The constants are not settings: a test runs `launch.py` with a copy of `hookdeadline.py` with its constants line replaced (the shipped file has no switch an agent could set), in a folder with a stub `hook.py` (and `hookclient.py`) that is stuck where the case says;
one test runs the real engine with the session lock held. The race of the two threads is tested in this process with both orders forced."""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest import mock

from support import ENGINE, REPO, HarnessTestCase, post_tool, pre_tool

import hookclient
import hookdeadline as deadline
from core import logs
from core import state as state_module

LIMIT, MARGIN, START, RECORD = 12, 8, 3, 2  # the copy's constants: the answer is due 4 s after the stamp
CONSTANTS = re.compile(r"^LIMIT, MARGIN, START, RECORD = .*$", re.M)
SESSION = "hd-1"

STUCK = "import time\n\n\ndef main():\n    time.sleep(120)\n"
LOADING = "import time\n\ntime.sleep(120)\n\n\ndef main():\n    return 0\n"
FAST = "import sys\n\n\ndef main():\n    sys.stdin.read()\n    sys.stdout.write('{\"fast\": true}\\n')\n    return 0\n"
LOCK = "import os, time\n\n\ndef main():\n    while os.path.exists(os.path.join(os.path.dirname(__file__), 'lockfile')):  # the session lock of the stub: held by the test\n        time.sleep(0.05)\n    time.sleep(120)\n"
READING = "import os, time\n\n\ndef main():\n    with open(os.path.join(os.path.dirname(__file__), 'slow-file'), 'rb') as handle:  # a pipe that nobody writes: a read that does not come back\n        handle.read()\n"
MARKER = "import os, sys\n\n\ndef main():\n    sys.stdin.read()\n    open(os.path.join(os.path.dirname(__file__), 'judged'), 'a').write('x\\n')  # a judgment in this process\n    sys.stdout.write('{\"local\": true}\\n')\n    return 0\n"
SERVICE = "import time\n\n\ndef ask(raw, root, began=None, sink=None, due=None):\n    time.sleep(120)\n"


def iso(offset: float = 0.0) -> str:
    """The `timestamp` Copilot writes: UTC, milliseconds, a trailing `Z`."""
    moment = time.time() + offset
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(moment)) + ".%03dZ" % int((moment % 1) * 1000)


def due_in(seconds: float) -> str:
    """A timestamp that makes the answer due `seconds` from now."""
    return iso(seconds - (LIMIT - MARGIN))


class Copy(unittest.TestCase):
    """A root with `launch.py` and a `hookdeadline.py` with the constants of this file and the stubs a case needs."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.engine = self.root / ".harness" / "engine"
        self.engine.mkdir(parents=True)
        self.env = {key: value for key, value in os.environ.items() if key != "HARNESS_ROOT"}

    def install(self, hook: Optional[str] = None, client: Optional[str] = None, engine: Optional[Path] = None, guard: Optional[str] = None) -> None:
        """`launch.py` as shipped, and `hookdeadline.py` with the constants line of this file (or the text `guard`: a file that cannot be loaded)."""
        text = (ENGINE / "hookdeadline.py").read_text(encoding="utf-8")
        text, found = CONSTANTS.subn("LIMIT, MARGIN, START, RECORD = %d, %d, %d, %d" % (LIMIT, MARGIN, START, RECORD), text)
        self.assertEqual(found, 1)
        (engine or self.engine).joinpath("launch.py").write_text((ENGINE / "launch.py").read_text(encoding="utf-8"), encoding="utf-8")
        if guard is not None:
            text = guard
        if text is not None:
            (engine or self.engine).joinpath("hookdeadline.py").write_text(text, encoding="utf-8")
        if hook is not None:
            (engine or self.engine).joinpath("hook.py").write_text(hook, encoding="utf-8")
        if client is not None:
            (engine or self.engine).joinpath("hookclient.py").write_text(client, encoding="utf-8")

    def start(self, data: Any, env: Optional[Dict[str, str]] = None) -> Tuple[subprocess.CompletedProcess, float]:
        began = time.time()
        text = data if isinstance(data, str) else json.dumps(data)
        done = subprocess.run([sys.executable, "-S", str(self.engine / "launch.py")], input=text, text=True, encoding="utf-8", capture_output=True, check=False, env=env or self.env, timeout=60)
        return done, time.time() - began

    def rows(self, session: str = SESSION) -> List[Dict[str, Any]]:
        path = self.root / ".harness" / "runtime" / "logs" / "vscode" / (logs.safe_name(session) + ".jsonl")
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()] if path.exists() else []

    def one_line(self, done: subprocess.CompletedProcess) -> Any:
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(done.stdout.endswith("\n"), repr(done.stdout))
        self.assertEqual(len(done.stdout.splitlines()), 1, repr(done.stdout))
        return json.loads(done.stdout)

    def expect_refusal(self, data: Dict[str, Any], why: str = "deadline", stamp: Optional[float] = None, **options: Any) -> Dict[str, Any]:
        done, _ = self.start(data, **options)
        output = self.one_line(done)
        self.assertEqual(output.get("permissionDecision"), "deny", output)
        self.assertIn("Run it again", output["permissionDecisionReason"])
        self.assertIn("too slow", output["permissionDecisionReason"])
        rows = self.rows(data["session_id"] if "session_id" in data else data["sessionId"])
        self.assertEqual([row["why"] for row in rows], [why], rows)
        self.assertEqual((rows[0]["decision"], rows[0]["kind"], rows[0]["via"]), ("deny", "engine", "local"))
        if stamp is not None:
            self.assertLess(time.time() - stamp, LIMIT, "the process ended before Copilot stops waiting")
        return rows[0]


class WhereItIsStuck(Copy):
    """DESIGN 2.5: the main thread cannot answer; the timer does, the process ends, the line is in the log."""

    def stuck(self, hook: str, client: Optional[str] = None, extra: Optional[str] = None) -> Dict[str, Any]:
        self.install(hook, client)
        if extra == "lock":
            (self.engine / "lockfile").write_text("held", encoding="utf-8")
        if extra == "pipe":
            os.mkfifo(str(self.engine / "slow-file"))
        stamp = time.time() - 2
        data = pre_tool(SESSION, "create_file", {"filePath": "a.txt"})
        data["timestamp"] = iso(-2)
        return self.expect_refusal(data, stamp=stamp)

    def test_a_judgment_that_does_not_come_back(self) -> None:
        row = self.stuck(STUCK)
        self.assertGreater(row["ms"], 1500)
        self.assertEqual(set(row["t"]), {"pre", "since"})
        self.assertGreater(row["t"]["since"], 3500, "counted from the timestamp of the payload")
        self.assertLess(row["t"]["since"], LIMIT * 1000)

    def test_a_judgment_waiting_for_the_session_lock(self) -> None:
        self.stuck(LOCK, extra="lock")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "a pipe that blocks a read: POSIX")
    def test_a_judgment_stuck_reading_a_file(self) -> None:
        self.stuck(READING, extra="pipe")

    def test_a_hook_process_waiting_for_the_service(self) -> None:
        self.stuck(FAST, client=SERVICE)  # the engine would answer at once: it is never reached

    def test_an_engine_stuck_while_it_loads(self) -> None:
        self.stuck(LOADING)


class TheEngineRunsWithTheRealLock(HarnessTestCase, Copy):
    """The whole engine, as Copilot starts it, waiting for a session lock that is held (the engine itself gives up on a lock after 20 s: the deadline comes first)."""

    def setUp(self) -> None:
        HarnessTestCase.setUp(self)
        self.engine = self.root / ".harness" / "engine"
        shutil.copytree(ENGINE, self.engine, ignore=shutil.ignore_patterns("__pycache__"))
        self.install()

    def test_the_engine_stuck_on_the_session_lock_is_answered_with_a_refusal_and_a_line(self) -> None:
        path = state_module.state_path(self.root, "vscode", SESSION)
        data = pre_tool(SESSION, "Read", {"path": "a.txt"})  # a read: refused too, it is the deadline's answer, not the engine's
        data["timestamp"] = iso(-2)
        with state_module.state_lock(path):
            row = self.expect_refusal(data, stamp=time.time() - 2, env=self.env)
        self.assertEqual(row["tool_name"], "Read")

    def test_a_call_that_is_judged_in_time_is_not_changed(self) -> None:
        data = pre_tool(SESSION, "Bash", {"command": "rm -rf /"})
        data["timestamp"] = iso()
        done, _ = self.start(data, env=self.env)
        output = self.one_line(done)
        self.assertEqual(output.get("permissionDecision"), "deny")
        self.assertNotIn("too slow", output["permissionDecisionReason"])
        self.assertNotIn("deadline", [row.get("why") for row in self.rows()])


class TheServiceHasBegun(Copy):
    """C2: once the service has said `start`, the hook process does not judge the call itself while the service may still answer: the timer answers at `due`, the process ends, and the engine of this process was never run. A connection that ends after `start` is judged here."""

    KEY = "k" * 64

    def setUp(self) -> None:
        super().setUp()
        self.shut = False
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.addCleanup(self.sock.close)
        info = {"v": 2, "port": self.sock.getsockname()[1], "pid": os.getpid(), "born": hookclient.born(os.getpid()), "key": self.KEY, "started": "", "wait": 1.0}
        path = self.root / ".harness" / "runtime" / "hookserve.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(info), encoding="utf-8")
        self.install(MARKER, (ENGINE / "hookclient.py").read_text(encoding="utf-8"))

    def serve(self, then: Any) -> None:
        def run() -> None:
            conn, _ = self.sock.accept()
            with conn:
                reader = conn.makefile("rb")
                nonce = json.loads(reader.readline())["nonce"]
                conn.sendall((json.dumps({"hello": hookclient.sign(self.KEY, nonce, "hello")}) + "\n").encode("utf-8"))
                reader.readline()
                conn.sendall((json.dumps({"queued": True, "mac": hookclient.sign(self.KEY, nonce, "queued")}) + "\n").encode("utf-8"))
                conn.sendall((json.dumps({"start": True, "mac": hookclient.sign(self.KEY, nonce, "start")}) + "\n").encode("utf-8"))
                then()

        threading.Thread(target=run, daemon=True).start()

    def test_a_service_that_began_and_does_not_answer_is_refused_at_due_and_the_call_is_not_judged_again(self) -> None:
        self.serve(lambda: time.sleep(30))
        data = pre_tool(SESSION, "create_file", {"filePath": "a.txt"})
        data["timestamp"] = iso(-2)
        stamp = time.time() - 2
        done, took = self.start(data)
        output = self.one_line(done)
        self.assertEqual(output.get("permissionDecision"), "deny")
        self.assertIn("too slow", output["permissionDecisionReason"])
        self.assertEqual([row["why"] for row in self.rows()], ["deadline"])
        self.assertFalse((self.engine / "judged").exists(), "the call was judged here as well")
        self.assertLess(time.time() - stamp, LIMIT, "the process ended before Copilot stops waiting")
        self.assertGreater(took, 1.5, "it waited for the service until `due`, not for the window of the start line")

    def test_a_connection_that_ends_after_start_is_judged_here(self) -> None:
        self.serve(lambda: None)
        data = pre_tool(SESSION, "create_file", {"filePath": "a.txt"})
        data["timestamp"] = iso(-2)
        done, _ = self.start(data)
        self.assertEqual(self.one_line(done), {"local": True})
        self.assertEqual((self.engine / "judged").read_text(encoding="utf-8"), "x\n")
        self.assertEqual(self.rows(), [])

    def test_the_due_time_is_the_one_the_timer_answers_at(self) -> None:
        timer = mock.Mock()
        with mock.patch.object(deadline, "CALL", {}), mock.patch.object(deadline, "BEGAN", deadline.BEGAN), mock.patch.object(deadline.threading, "Timer", timer):
            sent = time.time() - 2
            deadline.arm(json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Read", "timestamp": iso(-2)}).encode("utf-8"), time.time())
            self.assertAlmostEqual(deadline.CALL["due"], sent + deadline.LIMIT - deadline.MARGIN, delta=0.01)
            self.assertAlmostEqual(timer.call_args[0][0], deadline.CALL["due"] - time.time(), delta=0.5)
            deadline.arm(b"{}", time.time())  # no stamp: counted from the start of this process
            self.assertAlmostEqual(deadline.CALL["due"], time.time() + deadline.LIMIT - deadline.MARGIN - deadline.START, delta=1)


class TheTimestamp(Copy):
    """DESIGN 2.1: believed when it can be read and is not from the future; else the process counts from its own start, with `START` seconds less."""

    def run_with(self, stamp: Any, expect: str, hook: str = STUCK) -> float:
        self.install(hook)
        data = pre_tool(SESSION, "create_file", {"filePath": "a.txt"})
        if stamp is not None:
            data["timestamp"] = stamp
        else:
            data.pop("timestamp", None)
        began = time.time()
        row = self.expect_refusal(data, why=expect)
        self.assertLess(time.time() - began, LIMIT - MARGIN - START + 6, "counted from the start of the process, not from the stamp")
        return row["t"]["since"] if "t" in row else -1

    def test_a_missing_one(self) -> None:
        self.assertEqual(self.run_with(None, "deadline"), -1, "no timestamp: no `pre` and no `since`")

    def test_one_that_cannot_be_read(self) -> None:
        for text in ("not a time", "", "2026-13-45T99:00:00Z", True, [1], {"a": 1}, float("nan")):
            self.setUp()
            with self.subTest(stamp=text):
                self.assertEqual(self.run_with(text, "deadline"), -1)

    def test_one_from_the_future_is_not_believed(self) -> None:
        self.assertEqual(self.run_with(iso(3600), "deadline"), -1, "an hour ahead: the clock is wrong; due at the start of the process plus MARGIN minus START less")

    def test_a_number_is_read_as_milliseconds_or_seconds(self) -> None:
        for make in (lambda: int((time.time() - 2) * 1000), lambda: time.time() - 2):
            self.setUp()
            value = make()
            with self.subTest(stamp=value):
                since = self.run_with(value, "deadline")
                self.assertGreater(since, 3500)

    def test_one_older_than_the_limit_is_not_believed_and_the_call_is_judged_as_usual(self) -> None:
        for age in (LIMIT + 5, 3600, 10 ** 8):
            self.setUp()
            with self.subTest(age=age):
                self.assertEqual(self.run_with(iso(-age), "deadline"), -1, "counted from the start of the process: no `pre`, no `since`")
        self.setUp()
        self.install(FAST)
        data = pre_tool(SESSION, "create_file", {"filePath": "a.txt"})
        data["timestamp"] = iso(-3600)  # the fixtures of the tests, a replay: judged, not refused
        self.assertEqual(self.one_line(self.start(data)[0]), {"fast": True})

    def test_one_between_the_deadline_and_the_limit_is_answered_at_once_and_nothing_is_asked_or_loaded(self) -> None:
        self.install("open(__file__ + '.loaded', 'w').write('x')\n\n\ndef main():\n    return 0\n", "open(__file__ + '.asked', 'w').write('x')\n\n\ndef ask(raw, root, began=None, sink=None, due=None):\n    return None, 'x'\n")
        data = pre_tool(SESSION, "Read", {"path": "a.txt"})
        data["timestamp"] = iso(-(LIMIT - MARGIN + 3))  # 7 s old: the answer was due 3 s ago, Copilot waits 5 s more
        row = self.expect_refusal(data, why="deadline-start")
        done = list(self.engine.glob("*.loaded")) + list(self.engine.glob("*.asked"))
        self.assertEqual(done, [], "no service asked, no engine loaded")
        self.assertGreater(row["t"]["pre"], 6000)

    def test_a_stamp_just_inside_the_time_is_judged_and_not_answered_by_the_timer(self) -> None:
        self.install(FAST)
        data = pre_tool(SESSION, "create_file", {"filePath": "a.txt"})
        data["timestamp"] = due_in(30)
        done, _ = self.start(data)
        self.assertEqual(self.one_line(done), {"fast": True})
        self.assertEqual(self.rows(), [], "the stub engine writes none, and the timer none")


class EveryEvent(Copy):
    """DESIGN 2.3: what each kind of call gets, with the judgment stuck."""

    def answered(self, data: Any, why: str = "deadline") -> Tuple[Any, List[Dict[str, Any]]]:
        self.install(STUCK)
        done, took = self.start(data)
        self.assertLess(took, LIMIT)
        output = self.one_line(done)
        session = data.get("session_id") or data.get("sessionId") if isinstance(data, dict) else None
        return output, self.rows(session) if session else []

    def at(self, data: Dict[str, Any]) -> Dict[str, Any]:
        return dict(data, timestamp=due_in(2))

    def test_a_tool_that_writes(self) -> None:
        output, rows = self.answered(self.at(pre_tool(SESSION, "create_file", {"filePath": "a.txt"})))
        self.assertEqual(output["permissionDecision"], "deny")
        self.assertEqual([(row["event"], row["decision"], row["why"]) for row in rows], [("PreToolUse", "deny", "deadline")])
        self.assertEqual(rows[0]["target"], {"paths": [], "command": ""}, "no tool input is recorded here")

    def test_a_tool_that_reads_is_refused_too(self) -> None:
        output, rows = self.answered(self.at(pre_tool(SESSION, "read_file", {"filePath": ".harness/secret.json"})))
        self.assertEqual(output["permissionDecision"], "deny")
        self.assertEqual(rows[0]["tool_name"], "read_file")

    def test_a_terminal_tool(self) -> None:
        output, rows = self.answered(self.at(pre_tool(SESSION, "run_in_terminal", {"command": "ls"})))
        self.assertEqual(output["permissionDecision"], "deny")
        self.assertEqual(rows[0]["tool_name"], "run_in_terminal")

    def test_a_call_in_the_camel_case_shape_with_no_event_name(self) -> None:
        output, rows = self.answered({"sessionId": SESSION, "toolName": "view", "toolArgs": "{}", "timestamp": due_in(2)})
        self.assertEqual(output["permissionDecision"], "deny")
        self.assertEqual([row["event"] for row in rows], ["PreToolUse"])

    def test_a_prompt_gets_the_words_as_context(self) -> None:
        output, rows = self.answered(self.at({"hook_event_name": "UserPromptSubmit", "session_id": SESSION, "prompt": "hi"}))
        self.assertEqual(set(output), {"additionalContext"})
        self.assertIn("too slow", output["additionalContext"])
        self.assertEqual([(row["event"], row["decision"]) for row in rows], [("UserPromptSubmit", "context")])

    def test_a_session_start_gets_the_words_as_context(self) -> None:
        output, rows = self.answered(self.at({"hook_event_name": "SessionStart", "session_id": SESSION}))
        self.assertEqual(set(output), {"additionalContext"})
        self.assertEqual([(row["event"], row["decision"]) for row in rows], [("SessionStart", "context")])

    def test_a_finished_call_and_a_stop_get_nothing_to_decide(self) -> None:
        for data in (post_tool(SESSION, "create_file", {"filePath": "a.txt"}, "done"), {"hook_event_name": "Stop", "session_id": SESSION}):
            self.setUp()
            with self.subTest(event=data["hook_event_name"]):
                output, rows = self.answered(self.at(data))
                self.assertEqual(output, {})
                self.assertEqual([(row["event"], row["decision"], row["why"]) for row in rows], [(data["hook_event_name"], "none", "deadline")], "the line is there: the table of stages counts every kind")

    def test_a_payload_that_is_not_an_object_gets_nothing_and_leaves_no_line(self) -> None:
        for text in ("[1, 2]", '"text"', "7", "null", "not json at all", ""):
            self.setUp()
            with self.subTest(payload=text):
                self.install(STUCK)
                done, took = self.start(text)
                self.assertEqual(self.one_line(done), {}, "the timer counts from the start of the process: the hook answered by the shortest way")
                self.assertFalse((self.root / ".harness" / "runtime").exists())

    def test_a_call_with_no_session_is_answered_and_not_logged(self) -> None:
        self.install(STUCK)
        data = self.at(pre_tool(SESSION, "create_file", {"filePath": "a.txt"}))
        data.pop("session_id")
        done, _ = self.start(data)
        self.assertEqual(self.one_line(done)["permissionDecision"], "deny")
        self.assertFalse((self.root / ".harness" / "runtime").exists())


class NotDue(Copy):
    """When the hook is not late, nothing differs from before, except that the output goes through `say`."""

    def test_the_output_of_the_engine_is_the_output_once(self) -> None:
        self.install(FAST)
        data = pre_tool(SESSION, "Read", {"path": "a.txt"})
        data["timestamp"] = iso()
        done, _ = self.start(data)
        self.assertEqual(done.stdout, '{"fast": true}\n')
        self.assertEqual(self.rows(), [])

    def test_an_engine_that_cannot_be_loaded_is_answered_as_before(self) -> None:
        self.install("def main(:\n")
        data = pre_tool(SESSION, "Bash", {"command": "ls"})
        data["timestamp"] = iso()
        output = self.one_line(self.start(data)[0])
        self.assertEqual(output["permissionDecision"], "deny")
        self.assertIn("hook cannot start", output["permissionDecisionReason"])

    def test_a_missing_engine_file_is_answered_as_before(self) -> None:
        self.install()
        data = {"hook_event_name": "UserPromptSubmit", "session_id": SESSION, "timestamp": iso()}
        output = self.one_line(self.start(data)[0])
        self.assertIn("hook cannot start", output["additionalContext"])


class TheGuardCannotBeLoaded(Copy):
    """`hookdeadline.py` missing or broken: a hook that cannot start. It answers as `launch.py` does when `hook.py` cannot be loaded, and judges nothing with no deadline."""

    def refused(self, guard: Optional[str]) -> None:
        self.install("open(__file__ + '.loaded', 'w').write('x')\n\n\ndef main():\n    return 0\n", "open(__file__ + '.asked', 'w').write('x')\n\n\ndef ask(raw, root, began=None, sink=None, due=None):\n    return None, 'x'\n", guard=guard)
        if guard is None:
            (self.engine / "hookdeadline.py").unlink()
        for data, key in ((pre_tool(SESSION, "create_file", {"filePath": "a.txt"}), "permissionDecision"), (pre_tool(SESSION, "Bash", {"command": "ls"}), "permissionDecision"), (pre_tool(SESSION, "Read", {"path": "a.txt"}), None),
                          ({"hook_event_name": "UserPromptSubmit", "session_id": SESSION}, "additionalContext"), ({"hook_event_name": "Stop", "session_id": SESSION}, None)):
            data["timestamp"] = iso()
            output = self.one_line(self.start(data)[0])
            if key:
                self.assertIn("hook cannot start", str(output.get("permissionDecisionReason") or output.get("additionalContext")))
                self.assertIn("hookdeadline.py", str(output), "the file and the fault")
                self.assertTrue(key in output, output)
                self.assertEqual(output.get("permissionDecision", "deny"), "deny")
            else:
                self.assertEqual(output, {})
        self.assertEqual(list(self.engine.glob("*.loaded")) + list(self.engine.glob("*.asked")), [], "nothing is judged, nothing is asked")

    def test_a_missing_file(self) -> None:
        self.refused(None)

    def test_a_file_with_a_syntax_error(self) -> None:
        self.refused("def broken(:\n")


class BothWantToAnswer(unittest.TestCase):
    """DESIGN 2.2: one lock and one mark; whoever has the lock first counts, the other writes nothing. Run in this process with both orders forced."""

    def setUp(self) -> None:
        self.out = __import__("io").StringIO()
        for patch in (mock.patch.object(deadline, "STDOUT", self.out), mock.patch.object(deadline, "SAID", []), mock.patch.object(deadline, "CALL", {}), mock.patch.object(deadline, "record"), mock.patch.object(deadline, "leave")):
            patch.start()
            self.addCleanup(patch.stop)
        deadline.CALL.update(event="PreToolUse", tool="Read", session=SESSION)
        self.left = deadline.leave

    def lines(self) -> List[Any]:
        return [json.loads(line) for line in self.out.getvalue().splitlines()]

    def test_the_engine_first_and_then_the_timer(self) -> None:
        self.assertTrue(deadline.say('{"main": 1}'))
        deadline.expire("deadline")
        self.assertEqual(self.lines(), [{"main": 1}])
        self.left.assert_not_called()  # the timer lost: the process goes on and ends by itself
        deadline.record.assert_not_called()

    def test_the_timer_first_and_then_the_engine(self) -> None:
        deadline.expire("deadline")
        self.assertFalse(deadline.say('{"main": 1}'))
        [only] = self.lines()
        self.assertEqual(only["permissionDecision"], "deny")
        self.left.assert_called_once_with(0)
        deadline.record.assert_called_once()

    def test_two_threads_at_the_same_moment_make_one_line(self) -> None:
        for round_ in range(100):
            self.out.seek(0)
            self.out.truncate()
            del deadline.SAID[:]
            gate = threading.Barrier(2)

            def timer() -> None:
                gate.wait()
                deadline.expire("deadline")

            thread = threading.Thread(target=timer)
            thread.start()
            gate.wait()
            deadline.say('{"main": 1}')
            thread.join()
            self.assertEqual(len(self.lines()), 1, round_)

    def test_a_timer_that_cannot_be_started_is_a_refusal(self) -> None:
        raw = json.dumps(dict(pre_tool(SESSION, "Read", {"path": "a.txt"}), timestamp=iso())).encode("utf-8")
        with mock.patch.object(deadline.threading, "Timer", side_effect=RuntimeError("can't start new thread")):
            self.assertTrue(deadline.arm(raw, time.time()), "the call is not judged with no limit")
        [only] = self.lines()
        self.assertEqual(only["permissionDecision"], "deny")
        self.assertEqual(deadline.record.call_args[0][0], "deadline-arm")
        self.left.assert_called_once_with(0)

    def test_a_payload_that_cannot_be_read_is_timed_from_the_start_of_the_process(self) -> None:
        timer = mock.MagicMock()
        with mock.patch.object(deadline, "read", side_effect=RuntimeError("x")), mock.patch.object(deadline.threading, "Timer", return_value=timer) as made:
            self.assertFalse(deadline.arm(b"{}", time.time()))
        wait = made.call_args[0][0]
        self.assertAlmostEqual(wait, deadline.LIMIT - deadline.MARGIN - deadline.START - (time.time() - deadline.BEGAN), delta=2)
        timer.start.assert_called_once()
        self.assertEqual(self.lines(), [])

    def test_the_words_say_how_long_it_took(self) -> None:
        deadline.CALL["sent"] = time.time() - (deadline.LIMIT - deadline.MARGIN)
        deadline.expire("deadline")
        self.assertRegex(self.lines()[0]["permissionDecisionReason"], r"\b%d of the %d seconds" % (deadline.LIMIT - deadline.MARGIN, deadline.LIMIT))

    def test_an_empty_output_is_nothing_and_still_the_answer(self) -> None:
        self.assertTrue(deadline.say(""))
        self.assertFalse(deadline.say("{}"))
        self.assertEqual(self.out.getvalue(), "")


class TheLine(HarnessTestCase):
    """The line is the one `hook.refusal_record(raw, output, "engine")` and `core.logs.log_call` would make, as far as it can be said without the engine."""

    def test_the_file_name_is_the_one_log_call_makes(self) -> None:
        for session in ("0a1b2c3d-1111-2222-3333-444455556666", "a b/c\\d:e", "..", "...x..y", "é日本", "", "." * 5, "x" * 500, "-.-", "con?*"):
            with self.subTest(session=session[:20]):
                self.assertEqual(deadline.safe(session), logs.safe_name(session))
        for session in ("0a1b2c3d-1111-2222-3333-444455556666", "a b/c\\d:e", "x" * 500, "..hidden"):
            with self.subTest(session=session[:20]), mock.patch.dict(os.environ, {"HARNESS_ROOT": str(self.root)}), mock.patch.object(deadline, "CALL", {"event": "PreToolUse", "tool": "Read", "session": session}):
                deadline.record("deadline", {"permissionDecision": "deny", "permissionDecisionReason": "x"})
                logs.log_call(self.root, {"surface": "vscode", "session_id": session, "event": "Stop"})
                path = logs.session_log_path(self.root, "vscode", session)
                self.assertEqual([row["event"] for row in logs.read_lines(path)], ["PreToolUse", "Stop"], "one file for both")

    def test_the_fields_are_those_of_a_refusal_of_the_engine(self) -> None:
        import hook

        cases = (
            (pre_tool(SESSION, "create_file", {"filePath": "/x/a.txt", "content": "x"}), {"permissionDecision": "deny", "permissionDecisionReason": "busy"}),
            (pre_tool(SESSION, "Read", {"path": "a.txt"}), {"permissionDecision": "deny", "permissionDecisionReason": "busy"}),
            ({"hook_event_name": "UserPromptSubmit", "session_id": SESSION, "prompt": "hi"}, {"additionalContext": "busy"}),
            ({"hook_event_name": "SessionStart", "session_id": SESSION}, {"additionalContext": "busy"}),
            ({"hook_event_name": "Stop", "session_id": SESSION}, {}),
        )
        for data, output in cases:
            with self.subTest(event=data["hook_event_name"], tool=data.get("tool_name")), mock.patch.dict(os.environ, {"HARNESS_ROOT": str(self.root)}):
                deadline.CALL.clear()
                deadline.read(json.dumps(data).encode("utf-8"))
                deadline.record("deadline", output)
                mine = logs.read_lines(logs.session_log_path(self.root, "vscode", SESSION))[-1]
                theirs = hook.refusal_record(json.dumps(data), output, "engine")
                for key, value in theirs.items():
                    if key in ("tool_kind", "transcript", "engine"):
                        continue  # the table of tools and the engines' markers are the engine's; a transcript is not about a refusal
                    if key == "target":
                        self.assertEqual(set(mine[key]), set(value), key)
                        continue
                    self.assertEqual(mine.get(key), value, key)
                self.assertEqual((mine["via"], mine["why"], mine["pid"] == os.getpid()), ("local", "deadline", True))
                self.assertLessEqual(set(mine) - set(theirs), {"at", "via", "why", "pid", "ms", "t"})
        deadline.CALL.clear()

    def test_the_pages_read_it_as_a_refusal(self) -> None:
        """`kind` engine and `judge` rule are what `callrecord.build` gives a refusal of the engine; the reason is the words the agent was told."""
        with mock.patch.dict(os.environ, {"HARNESS_ROOT": str(self.root)}), mock.patch.object(deadline, "CALL", {"event": "PreToolUse", "tool": "Bash", "session": SESSION}):
            deadline.record("deadline", {"permissionDecision": "deny", "permissionDecisionReason": deadline.TOO_SLOW % (deadline.LIMIT - deadline.MARGIN, deadline.LIMIT)})
        row = logs.read_lines(logs.session_log_path(self.root, "vscode", SESSION))[0]
        self.assertEqual((row["decision"], row["judge"], row["kind"], row["surface"]), ("deny", "rule", "engine", "vscode"))
        self.assertIn("Run it again", row["reason"])


    def test_the_readers_of_the_log_list_it_as_a_refusal_with_its_reason(self) -> None:
        from modules.task import common, gatereview, taskagents, tasktrace

        with mock.patch.dict(os.environ, {"HARNESS_ROOT": str(self.root)}), mock.patch.object(deadline, "CALL", {"event": "PreToolUse", "tool": "run_in_terminal", "session": SESSION}):
            deadline.record("deadline", {"permissionDecision": "deny", "permissionDecisionReason": deadline.TOO_SLOW % (deadline.LIMIT - deadline.MARGIN, deadline.LIMIT)})
        data = {"session_id": SESSION, "surface": "vscode", "created_at": "2000-01-01T00:00:00"}
        [block] = gatereview.denies(self.root, data)  # the Gate blocks of the report page
        self.assertIn("Run it again", block["reason"])
        self.assertEqual((block["tool"], block["rule"], block["held"]), ("run_in_terminal", "engine", False))
        entries = [entry for entry in tasktrace.build(common.read_session(self.root, "vscode", SESSION))["entries"] if entry["kind"] == "gate"]  # the Trace of the task page
        self.assertEqual([(entry["decision"], entry["rule"]) for entry in entries], [("deny", "engine")])
        self.assertIn("Run it again", entries[0]["reason"])
        self.assertEqual(taskagents.gate_of(self.root, data)["n"], 1)  # the count of the board
        text = "\n".join(common.log_section(self.root, data))  # the log section of the report
        self.assertIn("could not finish checking this call", text)  # the report clips a reason to its first words
        self.assertIn("run_in_terminal", text)


class TheLimit(unittest.TestCase):
    def test_the_limit_is_every_timeout_of_the_hook_configuration(self) -> None:
        configured = json.loads((REPO / ".github" / "hooks" / "harness.json").read_text(encoding="utf-8"))["hooks"]
        seen = [(event, key, entry[key]) for event, entries in configured.items() for entry in entries for key in ("timeout", "timeoutSec") if key in entry]
        self.assertTrue(seen)
        self.assertEqual({value for _, _, value in seen}, {deadline.LIMIT}, sorted(seen))
        self.assertEqual(sum(1 for entries in configured.values() for _ in entries) * 2, len(seen), "each entry has both keys")
        self.assertEqual(deadline.LIMIT, 600, "the owner's decision: Copilot waits 600 s, the hook answers by itself at second 540")
        self.assertEqual({value for _, _, value in seen}, {600})

    def test_the_client_waits_are_fitted_to_the_deadline(self) -> None:
        self.assertEqual(hookclient.ENDS, deadline.LIMIT - deadline.MARGIN)
        self.assertEqual(hookclient.ENDS, 540.0)
        self.assertLess(hookclient.QUEUE + hookclient.LOCAL, hookclient.ENDS, "a call that waits the whole queue still has the time for a local judgment well before the deadline")
        self.assertEqual((hookclient.QUEUE, hookclient.LOCAL), (180.0, 120.0))

    def test_the_constants_are_what_the_design_says_and_nothing_reads_them_from_outside(self) -> None:
        self.assertEqual((deadline.LIMIT, deadline.MARGIN, deadline.START, deadline.RECORD), (600, 60, 30, 10))
        text = (ENGINE / "hookdeadline.py").read_text(encoding="utf-8")
        self.assertEqual(len(CONSTANTS.findall(text)), 1)
        for name in ("LIMIT", "MARGIN", "START", "RECORD"):
            self.assertNotRegex(text, r"(os\.environ|getenv)[^\n]*\b%s\b|\b%s\b[^\n]*(os\.environ|getenv)" % (name, name), "an agent can set an environment variable")


if __name__ == "__main__":
    unittest.main()
