"""`task board --serve` (M15-4, M15-5): the board on 127.0.0.1 with buttons that act, and the gate around it."""

from __future__ import annotations

import http.client
import io
import re
import hashlib
import json
import os
import socket
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock
from typing import Any, Dict, Optional, Tuple

from support import confirm_requirement, counting_stats, pre_tool
from taskcase import SESSION, TASK, TaskCase

from core import messages, tasks, treewatch
from core.paths import board_serve_file
from modules.task import boardpairs, boardserve, tasklife, task as task_ops, vslink
from modules.task.common import CommandError


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class OldCoreOverrideTests(unittest.TestCase):
    def test_the_core_key_is_not_read_any_more(self) -> None:
        """1.9: the board always runs the state hub. An override with `board.core` (hub or classic) is left alone and changes nothing."""
        from core import config
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            plain = boardserve.settings(root)
            for value in ("hub", "classic", 5):
                override = config.override_path(root, "task")
                override.parent.mkdir(parents=True, exist_ok=True)
                override.write_text(json.dumps({"board": {"core": value}}), encoding="utf-8")
                self.assertEqual(boardserve.settings(root), plain)
            self.assertNotIn("core", plain)


class NoGuard:
    """A data descriptor for `VsLink.presence_of` that always says None and ignores what the board sets: the guard (preflight, `_guard`) stays off in the tests of the board's pages."""

    def __get__(self, instance: Any, owner: Any = None) -> None:
        return None

    def __set__(self, instance: Any, value: Any) -> None:
        pass


class NotGuarding:
    """The same for `VsLink.guarding`: always False, so a board with its service plugged out (above) still sends in these tests."""

    def __get__(self, instance: Any, owner: Any = None) -> bool:
        return False

    def __set__(self, instance: Any, value: Any) -> None:
        pass


class ServeCase(TaskCase):
    rest = False  # 1.9.2 (P3): a board that serves rests the files that rarely change (`treewatch.rest_on`): a test that edits a policy by hand while it serves would not see it for 4 hours. The tests of the rest set this True.

    def setUp(self) -> None:
        super().setUp()
        if not self.rest:
            quiet_rest = mock.patch.object(treewatch, "rest_on", lambda *args, **kwargs: None)
            quiet_rest.start()
            self.addCleanup(quiet_rest.stop)
        self.new()
        self.write_plan()
        self.port = free_port()
        self.links: list = []
        self.served_boards: list = []
        original_start = boardserve.Board.start_hub

        def start_hub(board: Any) -> None:
            self.served_boards.append(board)
            original_start(board)

        patch = mock.patch.object(boardserve.Board, "start_hub", start_hub)
        patch.start()
        self.addCleanup(patch.stop)
        guard = mock.patch.object(vslink.VsLink, "presence_of", NoGuard(), create=True)  # (hook extension) the board gives its link the judging service's presence table when it starts one; these tests are not about the guard (test_judgeguard.py is)
        guard.start()
        self.addCleanup(guard.stop)
        guarding = mock.patch.object(vslink.VsLink, "guarding", NotGuarding(), create=True)
        guarding.start()
        self.addCleanup(guarding.stop)
        started = threading.Event()
        holder: Dict[str, Any] = {}

        def ready(server: Any) -> None:
            holder["server"] = server
            started.set()

        self.thread = threading.Thread(
            target=boardserve.serve, kwargs={"root": self.root, "port": self.port, "interactive": True, "out": open(self.root / "serve.log", "w", encoding="utf-8"), "opener": self.links.append, "ready": ready, "link": self.make_link()},
            daemon=True,
        )
        self.thread.start()
        self.assertTrue(started.wait(10))
        self.server = holder["server"]
        self.addCleanup(self.stop)
        for board in self.served_boards:
            board.brain.power.state = "on"  # 1.10: a board starts with Super closed; these tests are about the routes of an open one (test_superpower has the switch)
        self.agent_stopped()  # a person clicks a button after the agent stopped; a test about the agent at work calls `agent_at_work`

    def make_link(self) -> Any:
        """The link to VS Code the server gets: None means the default one (switched off by HARNESS_VSCODE_CLI=off in the tests); a test of the link gives its own."""
        return None

    def agent_stopped(self) -> None:
        with task_ops.locked(self.root, TASK) as data:
            data["waiting"] = {"since": "2026-10-20T00:00:00+00:00", "why": "stopped"}

    def agent_at_work(self) -> None:
        with task_ops.locked(self.root, TASK) as data:
            data["waiting"] = None

    def stop(self) -> None:
        self.server.shutdown()
        self.thread.join(10)

    def settle(self) -> None:
        """The board answers from the state hub, which builds behind (1.9). A test that changed a file by hand and then reads the rows asks the hub to look again and waits for that build."""
        hub = self.served_boards[0].hub if self.served_boards else None
        thread = getattr(hub, "_thread", None)
        if hub is None or not hasattr(hub, "builds") or thread is None or not thread.is_alive():  # no hub, a fake one, or one a test stopped
            return
        with hub._step_lock:  # a build that is running now began before the change: let it end, and ask for one that begins after it
            before = hub.builds()
            hub.touch()
        def done() -> bool:  # a build after the change, and nothing left for a later one: the hub may build a light part or a slice first (1.9, step 52)
            with hub._mlock:
                pending = bool(hub._pend_all or hub._pend_names or hub._urg_names or hub._pend_new)
            return hub.builds() > before and not hub._dirty and not pending
        end = time.monotonic() + 20
        while not done() and time.monotonic() < end:
            time.sleep(0.01)

    def request(self, method: str, path: str, body: Optional[Dict[str, Any]] = None, cookie: str = "", header: bool = True, host: str = "", origin: str = "", agent: str = "") -> Tuple[int, Dict[str, Any], Dict[str, str]]:
        if path in ("/api/board", "/api/super") and method == "POST":
            self.settle()
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Host": host or f"127.0.0.1:{self.port}", "Content-Type": "application/json"}
        if agent:
            headers["User-Agent"] = agent
        if header:
            headers[boardserve.HEADER] = "1"
        if cookie:
            headers["Cookie"] = cookie
        if origin:
            headers["Origin"] = origin
        connection.request(method, path, body=json.dumps(body or {}) if method == "POST" else None, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        connection.close()
        try:
            data = json.loads(raw.decode("utf-8")) if response.getheader("Content-Type", "").startswith("application/json") else {"text": raw.decode("utf-8")}
        except ValueError:
            data = {}
        return response.status, data, dict(response.getheaders())

    def whole(self, page: str) -> str:
        """A served page with the files it links (`/asset/`) put in: what the browser ends up with."""
        from modules.task import taskhtml
        return page + "".join(taskhtml.asset_of(name)[0].decode("utf-8") for name in re.findall(r'(?:href|src)="/asset/([0-9a-f]{20}\.(?:css|js))"', page))

    def code(self) -> str:
        return self.links[0].split("#pair=", 1)[1]

    def pair(self) -> str:
        status, _data, headers = self.request("POST", "/api/pair", {"code": self.code()})
        self.assertEqual(status, 200)
        return headers["Set-Cookie"].split(";")[0]


class CodeStampTests(unittest.TestCase):
    def test_a_release_changed_again_is_told_from_the_one_a_board_loaded(self) -> None:
        """B66: a board that started before the last commits of the same release showed raw message keys, and nothing said it was old."""
        import os
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as folder:
            engine = Path(folder) / ".harness" / "engine"
            engine.mkdir(parents=True)
            code = engine / "a.py"
            code.write_text("x = 1\n", encoding="utf-8")
            os.utime(code, (1_800_000_000, 1_800_000_000))
            boardserve._STAMP = (0.0, "")
            first = boardserve.code_stamp(Path(folder))
            os.utime(code, (1_800_100_000, 1_800_100_000))
            boardserve._STAMP = (0.0, "")
            self.assertNotEqual(boardserve.code_stamp(Path(folder)), first)
            (engine / "__pycache__").mkdir()
            os.utime(engine / "__pycache__", (1_900_000_000, 1_900_000_000))
            boardserve._STAMP = (0.0, "")
            self.assertEqual(boardserve.code_stamp(Path(folder)), boardserve.code_stamp(Path(folder)))
        boardserve._STAMP = (0.0, "")


class SparingLookTests(unittest.TestCase):
    """1.9.6 (D11): the engine folder is walked once a minute, the user files are looked at once in two seconds."""

    def test_the_engine_folder_is_walked_at_most_once_in_STAMP_EVERY_seconds(self) -> None:
        import os
        import tempfile
        from pathlib import Path
        from unittest import mock

        with tempfile.TemporaryDirectory() as folder:
            engine = Path(folder) / ".harness" / "engine"
            engine.mkdir(parents=True)
            code = engine / "a.py"
            code.write_text("x = 1\n", encoding="utf-8")
            os.utime(code, (1_800_000_000, 1_800_000_000))
            boardserve._STAMP = (0.0, "")
            self.addCleanup(setattr, boardserve, "_STAMP", (0.0, ""))
            start = 5_000_000_000.0
            with mock.patch.object(boardserve.time, "time", return_value=start):
                first = boardserve.code_stamp(Path(folder))
            os.utime(code, (1_800_100_000, 1_800_100_000))
            with mock.patch.object(boardserve.time, "time", return_value=start + boardserve.STAMP_EVERY - 1):
                self.assertEqual(boardserve.code_stamp(Path(folder)), first, "inside the minute: the one kept")
            with mock.patch.object(boardserve.time, "time", return_value=start + boardserve.STAMP_EVERY + 1):
                self.assertNotEqual(boardserve.code_stamp(Path(folder)), first, "after the minute: walked again")

    def test_the_walk_counts_its_looks_as_version(self) -> None:
        import tempfile
        from pathlib import Path

        from core import meter

        with tempfile.TemporaryDirectory() as folder:
            engine = Path(folder) / ".harness" / "engine"
            (engine / "sub").mkdir(parents=True)
            for name in ("a.py", "b.js", "sub/c.json", "skip.txt"):
                (engine / name).write_text("x", encoding="utf-8")
            boardserve._STAMP = (0.0, "")
            self.addCleanup(setattr, boardserve, "_STAMP", (0.0, ""))
            meter.enable(True)
            self.addCleanup(meter.enable, False)
            boardserve.code_stamp(Path(folder))
            self.assertEqual(next(row["n"] for row in meter.snapshot()["rows"] if row["name"] == "fs.version"), 2 + 3)  # two folders, three files that count

    def test_the_user_files_are_looked_at_once_in_two_seconds(self) -> None:
        import shutil
        from typing import List
        from unittest import mock

        board = boardserve.Board.__new__(boardserve.Board)
        board.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(board.root), True)
        board.user_seen = None
        clock = [100.0]
        stats: List[Any] = []
        real = Path.stat

        def counted(self: Path, *args: Any, **kwargs: Any) -> Any:
            if self.name.startswith("user"):
                stats.append(self.name)
            return real(self, *args, **kwargs)

        with mock.patch.object(boardserve.time, "monotonic", side_effect=lambda: clock[0]), mock.patch.object(Path, "stat", counted):
            first = board.user_stamp()
            looked = len(stats)
            self.assertEqual(looked, 2)  # user.json and its override
            clock[0] += 1.9
            self.assertEqual(board.user_stamp(), first)
            self.assertEqual(len(stats), looked, "inside two seconds: nothing asked of the disk")
            clock[0] += 0.2
            board.user_stamp()
            self.assertEqual(len(stats), 2 * looked, "after two seconds: asked again")


class ServeTests(ServeCase):
    def test_pack_for_colleagues_checks_first_lists_what_is_not_committed_and_commits_on_a_click(self) -> None:
        """1.7.38: the board checks the knowledge base before it asks for a folder, lists the changed files, and commits them for the person."""
        from pathlib import Path

        self.assertEqual(self.request("POST", "/api/company", {"op": "packcheck"})[0], 403)
        self.assertEqual(self.request("POST", "/api/company", {"op": "commit"})[0], 403)
        cookie = self.pair()
        dirty = boardserve.company.DirtyError(Path("/kb"), [f" M file{n}.md" for n in range(15)])
        with mock.patch.object(boardserve.company, "pack_check", side_effect=dirty):
            status, data, _ = self.request("POST", "/api/company", {"op": "packcheck"}, cookie=cookie)
        self.assertEqual((status, data["dirty"], len(data["files"]), data["more"]), (409, "/kb", 12, 3))
        with mock.patch.object(boardserve.company, "commit_changes", return_value={"committed": True, "lines": [" M a.md"]}) as commit:
            status, data, _ = self.request("POST", "/api/company", {"op": "commit"}, cookie=cookie)
        self.assertEqual((status, data["result"]["committed"]), (200, True))
        commit.assert_called_once()
        with mock.patch.object(boardserve.company, "pack_check", return_value={"ok": True, "word": "acme"}):
            self.assertEqual(self.request("POST", "/api/company", {"op": "packcheck"}, cookie=cookie)[1]["result"]["word"], "acme")

    def test_restart_is_for_the_paired_browser_and_gives_the_next_code(self) -> None:
        self.assertEqual(self.request("POST", "/api/reboard", {})[0], 403)
        cookie = self.pair()
        with mock.patch.object(boardserve.Board, "restart", return_value={"code": "next"}) as restart:  # 1.8.23: the request reaches the board's restart, not the VS Code one
            status, data, _ = self.request("POST", "/api/reboard", {}, cookie=cookie)
        self.assertEqual((status, data["result"]), (200, {"code": "next"}))
        restart.assert_called_once()
        board = types.SimpleNamespace(server=mock.Mock(), next_code="")
        with mock.patch.object(boardserve.threading, "Timer") as timer:
            code = boardserve.Board.restart(board)["code"]
        self.assertEqual(code, board.next_code)
        timer.assert_called_once()

    def test_the_page_comes_only_to_this_address(self) -> None:
        status, data, _ = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn('"serve"', data["text"])
        self.assertEqual(self.request("GET", "/", host="evil.example:80")[0], 403)
        self.assertEqual(self.request("GET", "/../../.harness/policies/gate.json")[0], 404)
        self.assertEqual(json.loads(board_serve_file(self.root).read_text(encoding="utf-8"))["port"], self.port)

    def test_reopen_is_the_paired_persons_and_says_what_it_will_be_first(self) -> None:  # 1.8.21: Reopen only, no chat
        task_ops.close(self.root, TASK)
        self.assertEqual(self.request("POST", "/api/act", {"action": "reopen", "task": TASK, "step": "act"})[0], 403)  # a page that is not paired: no agent's request gets here
        self.assertEqual(self.data()["status"], "closed")
        cookie = self.pair()
        status, plan, _ = self.request("POST", "/api/act", {"action": "reopen", "task": TASK, "step": "preview"}, cookie=cookie)
        self.assertEqual(status, 200, plan)
        self.assertEqual(json.dumps(plan).count('"mode": "same"'), 1, plan)
        self.assertEqual(self.data()["status"], "closed")  # a look changes nothing
        status, done, _ = self.request("POST", "/api/act", {"action": "reopen", "task": TASK, "step": "act"}, cookie=cookie)
        self.assertEqual(status, 200, done)
        self.assertEqual(self.data()["status"], "open")
        self.assertEqual(self.request("POST", "/api/act", {"action": "reopen", "task": TASK, "step": "act"}, cookie=cookie)[0], 409)  # open now: nothing to reopen

    def test_a_post_needs_the_header_and_this_origin(self) -> None:
        self.assertEqual(self.request("POST", "/api/act", {"action": "pause", "task": TASK}, header=False)[0], 403)
        self.assertEqual(self.request("POST", "/api/act", {"action": "pause", "task": TASK}, origin="https://evil.example")[0], 403)
        self.assertFalse(self.data().get("paused"))

    def test_every_button_waits_while_the_agent_is_at_work(self) -> None:
        """The page may be ten seconds old: the server looks again, and a button on a stale page does not change the task under the agent."""
        self.agent_at_work()
        rows = self.request("POST", "/api/board", {})[1]["rows"]
        self.assertEqual(next(row for row in rows if row["name"] == "job1")["state"], "working")
        status, data, _ = self.request("POST", "/api/act", {"action": "pause", "task": TASK})
        self.assertEqual(status, 409)
        self.assertIn(messages.text("serve.busy"), json.dumps(data, ensure_ascii=False))
        self.assertFalse(self.data().get("paused"))
        cookie = self.pair()
        self.assertEqual(self.request("POST", "/api/close", {"task": "job1"}, cookie=cookie)[0], 409)
        self.assertEqual(self.data()["status"], "open")
        self.assertEqual(self.request("POST", "/api/act", {"action": "autorun on", "task": TASK, "step": "preview"}, cookie=cookie)[0], 409)
        # the approvals too: a question about the result is a doubt, and the person decides when the answer is in
        self.assertEqual(self.request("POST", "/api/act", {"action": "approve-plan", "task": TASK, "step": "preview"}, cookie=cookie)[0], 409)
        self.assertFalse((self.data().get("plan") or {}).get("approved_sha256"))
        self.agent_stopped()  # the agent stopped: the same buttons work
        self.assertEqual(self.request("POST", "/api/act", {"action": "pause", "task": TASK})[0], 200)

    def test_an_agent_that_waits_for_the_answer_to_its_question_is_not_at_work(self) -> None:
        """1.7.20: the agent sits in the ask-the-person tool, makes no call and has not stopped. The page said "working" and refused a held call's Approve and Dismiss."""
        from support import payload

        self.agent_at_work()
        ask = payload("PreToolUse", "sess-main", tool_name="ask_user", tool_input={"question": "Which one?", "choices": ["a", "b"]})
        ask["cwd"] = str(self.root)
        self.hook(ask)
        self.assertEqual(self.data()["waiting"]["why"], "asking")
        row = next(row for row in self.request("POST", "/api/board", {})[1]["rows"] if row["name"] == "job1")
        self.assertEqual((row["state"], row["waiting_why"]), ("waiting", "asking"))  # one state
        self.assertEqual(row["waiting"], messages.text("task.waiting.asking"))
        cookie = self.pair()
        refused = self.request("POST", "/api/act", {"action": "dismiss action", "task": TASK, "code": "ZZZZZZ"}, cookie=cookie)[1]
        self.assertNotIn(messages.text("serve.busy"), json.dumps(refused, ensure_ascii=False))  # no longer "busy": it gets as far as the code, which is unknown
        done = payload("PostToolUse", "sess-main", tool_name="ask_user", tool_input={}, tool_response="a")
        done["cwd"] = str(self.root)
        self.hook(done)
        self.assertFalse(self.data().get("waiting"), "answered: at work again")
        still = self.request("POST", "/api/act", {"action": "dismiss action", "task": TASK, "code": "ZZZZZZ"}, cookie=cookie)[1]
        self.assertNotIn(messages.text("serve.busy"), json.dumps(still, ensure_ascii=False))  # 1.8.31: a decision on a held call goes through while the agent works too
        paused = self.request("POST", "/api/act", {"action": "pause", "task": TASK})[1]
        self.assertIn(messages.text("serve.busy"), json.dumps(paused, ensure_ascii=False))  # what changes the course of the task still waits

    def test_a_chat_that_waits_for_input_is_not_at_work_by_the_word_of_vs_code(self) -> None:
        self.assertIn("input", boardserve.CHAT_STILL)

    def test_the_reason_typed_in_the_close_dialog_is_the_reason_of_the_close(self) -> None:
        cookie = self.pair()
        self.assertEqual(self.request("POST", "/api/close", {"task": "job1", "reason": "  merged upstream  "}, cookie=cookie)[0], 200)
        self.assertEqual(self.data()["status"], "closed")
        self.assertEqual([event["detail"] for event in self.data()["events"] if event["what"] == "close"], ["merged upstream"])

    def test_the_words_of_a_close_with_open_steps_stay_in_todo_and_the_page_lists_the_steps(self) -> None:
        todo = self.root / ".workspace" / "sandbox" / "tasks" / "job1" / "TODO.md"
        todo.write_text("- [x] done\n- [ ] open one\n", encoding="utf-8")
        cookie = self.pair()
        self.assertEqual(self.request("POST", "/api/close", {"task": "job1", "step": "steps"}, cookie=cookie)[1]["result"]["left"], ["open one"])
        self.assertEqual(self.data()["status"], "open")
        self.assertEqual(self.request("POST", "/api/close", {"task": "job1", "reason": "not needed"}, cookie=cookie)[0], 200)
        self.assertIn("not needed", todo.read_text(encoding="utf-8").splitlines()[-1])
        self.assertIn("- [ ] open one", todo.read_text(encoding="utf-8"))

    def test_a_second_start_opens_the_browser_with_a_new_code_and_never_hands_it_out(self) -> None:
        before = len(self.links)
        status, data, _ = self.request("POST", "/api/reopen", {})
        self.assertEqual(status, 200)
        self.assertEqual(len(self.links), before + 1)
        code = self.links[-1].split("#pair=")[1]
        self.assertNotIn(code, json.dumps(data))
        self.assertEqual(self.request("POST", "/api/pair", {"code": code})[0], 200)
        self.request("POST", "/api/reopen", {})  # not twice in a moment
        self.assertEqual(len(self.links), before + 1)

    def test_one_board_for_a_copy_a_start_on_any_other_port_tells_the_running_port_and_opens_it(self) -> None:
        """Q19: before, only a start on the same port found the board that runs; a start on another port made a second board for the same copy."""
        other = free_port()
        out = io.StringIO()
        again: list = []
        before = len(self.links)
        found = boardserve.serve(self.root, port=other, interactive=True, out=out, opener=again.append)
        self.assertEqual((found["already"], found["port"], found["stopped"]), (True, self.port, False))
        self.assertEqual(out.getvalue().strip(), messages.text("serve.already", port=self.port, url=f"http://127.0.0.1:{self.port}/"))  # the port and the address of the board that runs
        self.assertIn(str(self.port), out.getvalue())
        self.assertEqual(len(self.links), before + 1, "the running board opened the browser with a new code")
        with socket.socket() as probe:  # no second board listens on the other port
            self.assertNotEqual(probe.connect_ex(("127.0.0.1", other)), 0)
        self.assertEqual(json.loads(board_serve_file(self.root).read_text(encoding="utf-8"))["port"], self.port)
        found = boardserve.serve(self.root, port=self.port, interactive=True, out=io.StringIO(), opener=again.append)  # the same port too
        self.assertEqual((found["already"], found["port"]), (True, self.port))
        self.assertEqual(again[-1], f"http://127.0.0.1:{self.port}/", "the new code was refused once in a moment: the plain address opens")  # (the test's opener returns nothing, which the second start reads as "not opened")

    def test_the_status_names_the_folder_the_board_serves(self) -> None:
        self.assertEqual(self.request("POST", "/api/status", {})[1]["root"], str(self.root))

    def test_running_board_ignores_a_stale_file_and_a_board_of_another_copy(self) -> None:
        self.assertEqual(boardserve.running_board(self.root), self.port)
        other = self.root / "other-copy"
        (other / ".harness" / "runtime").mkdir(parents=True)
        (other / ".harness" / "runtime" / "board-serve.json").write_text(json.dumps({"port": self.port, "pid": 1}), encoding="utf-8")
        self.assertEqual(boardserve.running_board(other), 0, "the port answers, but with the folder of another copy")
        (other / ".harness" / "runtime" / "board-serve.json").write_text(json.dumps({"port": free_port(), "pid": 1}), encoding="utf-8")
        self.assertEqual(boardserve.running_board(other), 0, "nothing answers there: a file of a board that crashed")
        self.assertEqual(boardserve.running_board(self.root / "no-folder"), 0)

    def test_a_close_with_no_reason_keeps_the_pages_own_words(self) -> None:
        cookie = self.pair()
        self.assertEqual(self.request("POST", "/api/close", {"task": "job1"}, cookie=cookie)[0], 200)
        self.assertEqual([event["detail"] for event in self.data()["events"] if event["what"] == "close"], [messages.text("serve.close.reason")])

    def test_the_pairing_cookie_is_this_boards_own(self) -> None:
        """Cookies do not tell ports apart: with one name, opening a second board in the same browser took the pairing of the first."""
        self.assertTrue(self.pair().startswith(f"harness_board_{self.port}="))

    def test_pause_and_resume_need_no_pairing(self) -> None:
        status, data, _ = self.request("POST", "/api/act", {"action": "pause", "task": TASK})
        self.assertEqual(status, 200, data)
        self.assertTrue(self.data()["paused"])
        self.assertEqual(self.request("POST", "/api/act", {"action": "resume", "task": TASK})[0], 200)
        self.assertFalse(self.data()["paused"])
        self.assertIn("board", [event["what"] for event in self.data()["events"]])

    def test_off_work_and_back_need_no_pairing(self) -> None:
        self.agent_stopped()
        status, data, _ = self.request("POST", "/api/act", {"action": "offwork", "task": ""})
        self.assertEqual(status, 200, data)
        self.assertEqual(self.data()["paused"]["by"], "offwork")
        self.assertEqual(self.request("POST", "/api/act", {"action": "onwork", "task": ""})[0], 200)
        self.assertFalse(self.data()["paused"])

    def test_off_work_passes_the_rows_the_board_shows_as_waiting_and_answers_with_no_command(self) -> None:
        """1.8.25: the agent is at work by the hook log, the chat asks "Allow this command?" (the link says so): Off work pauses it, and the answer has no command."""
        self.agent_at_work()
        row = {"task": TASK, "name": "x", "status": "open", "paused_since": "", "state": "waiting", "waiting_why": "confirm"}
        board = boardserve.Board(self.root, False, self.port, ["pause", "resume"])
        with mock.patch.object(boardserve.Board, "rows", return_value={"rows": [row, dict(row, task="other", state="working", waiting_why=""), dict(row, task="paused", paused_since="2026-11-20T00:00:00+00:00")]}), \
                mock.patch.object(tasklife, "at_work", return_value=True):
            self.assertEqual(board.waiting_names(), [TASK])
            result = board.act("offwork", "", "act")
        self.assertEqual(self.data()["paused"]["by"], "offwork")
        self.assertNotIn("harness ", result["board"]["text"])
        self.assertIn("1", result["board"]["text"])
        self.assertEqual(board.act("onwork", "", "act")["resumed"], result["paused"])

    def test_an_unconfirmed_requirement_refuses_the_plan_until_it_is_confirmed(self) -> None:
        """1.5.30, 1.8.49: the server refuses the plan while REQ.md is not confirmed (no code for both; `with_req` is gone); confirmed first, the plan goes with its own code."""
        cookie = self.pair()
        req = self.root / TASK / "REQ.md"
        req.write_text(req.read_text(encoding="utf-8").replace("<一两段", "给 a.sql 加一列。 ").replace("<One or two paragraphs", "Add a column. "), encoding="utf-8")
        body = {"action": "approve-plan", "task": TASK}
        for extra in ({}, {"with_req": True}):
            status, data, _ = self.request("POST", "/api/act", {**body, **extra, "step": "preview"}, cookie=cookie)
            self.assertEqual(status, 409)
            self.assertNotIn("--with-req", data["error"])
        self.assertFalse((self.data().get("plan") or {}).get("approved_sha256"))
        code = hashlib.sha256(req.read_text(encoding="utf-8").encode("utf-8")).hexdigest()[:6]
        status, data, _ = self.request("POST", "/api/act", {"action": "confirm-req", "task": TASK, "step": "act", "code": code}, cookie=cookie)
        self.assertEqual(status, 200, data)
        status, data, _ = self.request("POST", "/api/act", {**body, "step": "act", "code": tasks.plan_digest(self.root, TASK)[:6]}, cookie=cookie)
        self.assertEqual(status, 200, data)
        self.assertTrue(self.data()["plan"]["approved_sha256"])
        self.assertTrue(self.data()["req"]["confirmed_sha256"])

    def test_an_unpaired_refusal_says_so_for_the_page(self) -> None:
        status, data, _ = self.request("POST", "/api/close", {"task": TASK})
        self.assertEqual((status, data.get("unpaired")), (403, True))

    def test_a_language_set_while_the_board_runs_is_served_without_a_restart(self) -> None:
        policy = self.root / ".harness" / "policies" / "user.json"
        written = json.loads(policy.read_text(encoding="utf-8"))
        patch = mock.patch.dict(os.environ)  # the tests force a language by the environment: here the file speaks
        patch.start()
        os.environ.pop(messages.ENVIRONMENT, None)
        os.environ["HARNESS_ROOT"] = str(self.root)
        self.addCleanup(patch.stop)
        self.addCleanup(messages.reset)
        self.assertEqual(boardserve.Board.USER_EVERY, 2.0)  # 1.9.6 (D11): the files are looked at once in two seconds, so a switch is served at most that late
        patch_every = mock.patch.object(boardserve.Board, "USER_EVERY", 0.3)
        patch_every.start()
        self.addCleanup(patch_every.stop)
        for step, wanted in enumerate(("zh", "en"), 1):
            policy.write_text(json.dumps({**written, "language": wanted}), encoding="utf-8")
            stamp = time.time_ns() + step * 10**9  # a different time even when two writes fall in one tick
            os.utime(policy, ns=(stamp, stamp))
            time.sleep(0.35)  # the window of the look at the files
            self.assertEqual(self.request("POST", "/api/status", {})[1]["language"], wanted)
            self.assertIn(f'<html lang="{wanted}">', self.request("GET", "/")[1]["text"])

    def test_a_browser_inside_vs_code_is_never_paired(self) -> None:
        """1.7.14: the agent can drive VS Code's own browser; the board refuses to pair there, keeps the code, and a cookie carried into it counts for nothing."""
        inside = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Code/1.145.0 Chrome/138.0.0.0 Electron/37.2.3 Safari/537.36"
        status, data, _ = self.request("POST", "/api/pair", {"code": self.code()}, agent=inside)
        self.assertEqual(status, 403)
        self.assertIn("VS Code", data["error"])
        cookie = self.pair()  # the code was not used up
        self.assertTrue(self.request("POST", "/api/status", {}, cookie=cookie)[1]["paired"])
        self.assertFalse(self.request("POST", "/api/status", {}, cookie=cookie, agent=inside)[1]["paired"])

    def test_an_approval_needs_the_paired_browser_and_the_typed_code(self) -> None:
        confirm_requirement(self.root, TASK)
        body = {"action": "approve-plan", "task": TASK}
        status, data, _ = self.request("POST", "/api/act", {**body, "step": "preview"})
        self.assertEqual(status, 403)
        self.assertEqual(self.request("POST", "/api/pair", {"code": "wrong"})[0], 403)
        cookie = self.pair()
        self.assertEqual(self.request("POST", "/api/pair", {"code": self.code()})[0], 403)  # the code works once
        status_now = self.request("POST", "/api/status", {}, cookie=cookie)[1]
        self.assertTrue(status_now["paired"])
        self.assertEqual(status_now["started"], status_now["now"], "the board says when it runs an older release than the files (B63)")
        status, data, _ = self.request("POST", "/api/act", {**body, "step": "preview"}, cookie=cookie)
        self.assertEqual(status, 200, data)
        code = tasks.plan_digest(self.root, TASK)[:6]
        self.assertIn(code[:6].upper(), data["result"]["ask"])  # six capitals, as the code of a held call (C12 N13)
        self.assertTrue(data["result"]["screen"])
        self.assertFalse(tasks.plan_approved(self.root, TASK, self.data()))  # a preview approves nothing
        self.assertEqual(self.request("POST", "/api/act", {**body, "code": "00000000"}, cookie=cookie)[0], 409)
        status, data, _ = self.request("POST", "/api/act", {**body, "code": code}, cookie=cookie)
        self.assertEqual(status, 200, data)
        self.assertTrue(tasks.plan_approved(self.root, TASK, self.data()))

    def test_an_action_that_is_not_switched_on_is_refused(self) -> None:
        board = boardserve.Board(self.root, False, self.port, ["pause", "resume"])  # as task.json `board.actions` can narrow it
        with self.assertRaises(CommandError) as caught:
            board.act("review waive", TASK, "preview")
        self.assertIn("review waive", str(caught.exception))



class RestServeTests(ServeCase):
    """1.9.2 (P3): the board's process rests the files that rarely change while it serves, and not after."""

    rest = True

    def test_a_serving_board_rests_and_a_stopped_one_does_not(self) -> None:
        end = time.monotonic() + 10
        while not treewatch.resting() and time.monotonic() < end:  # `serve` turns it on a moment after it says it listens
            time.sleep(0.02)
        self.assertTrue(treewatch.resting())
        self.stop()
        end = time.monotonic() + 10
        while treewatch.resting() and time.monotonic() < end:
            time.sleep(0.02)
        self.assertFalse(treewatch.resting())

    def tearDown(self) -> None:
        treewatch.rest_off()
        super().tearDown()


class IntegrityAcceptTests(ServeCase):
    """1.7.39 (Windows): the board accepts the guardrail files after it lists them (`/api/integrity`), so a new zip of the same version needs no terminal. The paired browser only; the agent has no cookie."""

    def test_the_paired_board_lists_then_accepts(self) -> None:
        import integrity

        home = self.root / "integrity-home"
        patch = mock.patch.dict(os.environ, {"HARNESS_INTEGRITY_DIR": str(home)})
        patch.start()
        self.addCleanup(patch.stop)
        integrity.accept(self.root)
        watched = sorted(integrity.walk(self.root))[0]
        target = self.root / watched
        target.write_bytes(target.read_bytes() + b"\n")
        self.assertEqual(self.request("POST", "/api/integrity", {"step": "preview"})[0], 403, "not paired: refused")
        cookie = self.pair()
        status, data, _ = self.request("POST", "/api/integrity", {"step": "preview"}, cookie=cookie)
        self.assertEqual(status, 200)
        self.assertIn(watched + " (changed)", data["result"]["changed"])
        self.assertEqual(integrity.changes(self.root), data["result"]["changed"], "a preview changes nothing")
        self.assertEqual(self.request("POST", "/api/integrity", {"step": "accept"}, cookie=cookie)[0], 200)
        self.assertEqual(integrity.changes(self.root), [])


class HookAckTests(ServeCase):
    """(1.8.x, F13) The board writes down that the person has seen the hooks Copilot stopped waiting for (`/api/hook-ack`): the paired browser only, and only the events its page showed."""

    def record(self, *stamps: str) -> None:
        logs = self.root / ".harness" / "runtime" / "logs" / "vscode"
        logs.mkdir(parents=True, exist_ok=True)
        (logs / "s1.jsonl").write_text(json.dumps({"at": "2026-11-24T17:00:00+00:00", "event": "PreToolUse", "engine": "cli", "ms": 20, "session_id": "s1", "surface": "vscode"}) + "\n", encoding="utf-8")
        folder = Path(self.home) / "session-state" / "s1"
        folder.mkdir(parents=True, exist_ok=True)
        rows = [{"type": "hook.end", "timestamp": stamp, "data": {"hookInvocationId": f"h{number}", "hookType": "preToolUse", "success": False,
                                                              "error": {"message": "HookTimeoutError: Hook command timed out after 600 seconds: x"}}} for number, stamp in enumerate(stamps)]
        (folder / "events.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    def test_only_the_paired_browser_acknowledges_and_never_beyond_what_it_showed(self) -> None:
        from core import hookack

        self.home = str(self.root / "copilot-home")
        patch = mock.patch.dict(os.environ, {"COPILOT_HOME": self.home, "HARNESS_INTEGRITY_DIR": str(self.root / "integrity-home")})
        patch.start()
        self.addCleanup(patch.stop)
        self.record("2026-11-24T17:00:00.000Z", "2026-11-24T17:05:00.000Z")
        body = {"events": ["s1:h0", "s1:h1"]}
        self.assertEqual(self.request("POST", "/api/hook-ack", body)[0], 403, "not paired: refused")
        self.assertIsNone(hookack.read(self.root))
        cookie = self.pair()
        for bad in ({}, {"until": "2026-11-24T17:05:00.000Z"}, {"events": []}, {"events": "s1:h0"}, {"events": [5]}, {"events": [""]}, {"events": ["x"] * 201}):
            self.assertEqual(self.request("POST", "/api/hook-ack", bad, cookie=cookie)[0], 400, bad)  # never "whatever is there"
        self.assertIsNone(hookack.read(self.root))
        status, data, _ = self.request("POST", "/api/hook-ack", {"events": ["s1:h0"]}, cookie=cookie)
        self.assertEqual(status, 409, "an event than the page did not show")
        self.assertIsNone(hookack.read(self.root))
        status, data, _ = self.request("POST", "/api/hook-ack", body, cookie=cookie)
        self.assertEqual((status, data["result"]["until"], data["result"]["n"]), (200, "2026-11-24T17:05:00.000Z", 2))
        self.assertEqual(hookack.read(self.root)["via"], "board")
        self.assertEqual(hookack.acked_ids(self.root), {"s1:h0", "s1:h1"})
        self.record()  # nothing left to acknowledge
        self.assertEqual(self.request("POST", "/api/hook-ack", body, cookie=cookie)[0], 409)


class ServeLifeTests(TaskCase):
    def test_only_a_person_starts_it(self) -> None:
        with self.assertRaises(CommandError):
            boardserve.serve(self.root, port=free_port(), interactive=False, opener=lambda _link: True)
        self.assertFalse(board_serve_file(self.root).exists())

    def test_the_port_file_goes_when_it_stops(self) -> None:
        started = threading.Event()
        holder: Dict[str, Any] = {}

        def ready(server: Any) -> None:
            holder["server"] = server
            started.set()

        thread = threading.Thread(target=boardserve.serve, kwargs={"root": self.root, "port": free_port(), "interactive": True, "out": open(self.root / "serve.log", "w", encoding="utf-8"), "opener": lambda _link: True, "ready": ready}, daemon=True)
        thread.start()
        self.assertTrue(started.wait(10))
        self.assertTrue(board_serve_file(self.root).exists())
        holder["server"].shutdown()
        thread.join(10)
        self.assertFalse(board_serve_file(self.root).exists())

    def test_the_terminal_speaks_and_the_page_answers_before_the_browser_is_opened(self) -> None:
        """1.7.43: the browser opened first and waited, while the terminal said nothing yet: it looked stuck. Now the board serves, says where, and only then opens the browser."""
        out = io.StringIO()
        seen: Dict[str, Any] = {}
        started = threading.Event()
        holder: Dict[str, Any] = {}
        port = free_port()

        def opener(link: str) -> bool:
            seen["said"] = out.getvalue()
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            connection.request("GET", "/")
            response = connection.getresponse()
            seen["status"] = response.status
            response.read()
            connection.close()
            return True

        def ready(server: Any) -> None:
            holder["server"] = server
            started.set()

        thread = threading.Thread(target=boardserve.serve, kwargs={"root": self.root, "port": port, "interactive": True, "out": out, "opener": opener, "ready": ready}, daemon=True)
        thread.start()
        self.assertTrue(started.wait(10))
        holder["server"].shutdown()
        thread.join(10)
        self.assertIn(f"http://127.0.0.1:{port}/", seen["said"])
        self.assertLess(seen["status"], 500)  # answered while the browser was being opened
        self.assertFalse(thread.is_alive())


class StopWatchTests(unittest.TestCase):
    """1.9.3: a board whose main thread is stuck ignored SIGTERM and the stop button (only SIGKILL ended it). A stop now has a deadline after which the process ends."""

    def test_it_fires_once_when_the_time_is_up_and_not_after_a_cancel(self) -> None:
        fired = threading.Event()
        watch = boardserve.StopWatch(0.2, fired.set)
        watch.arm()
        watch.arm()  # a second ask does not start a second timer
        self.assertTrue(fired.wait(5))
        calls: list = []
        quiet = boardserve.StopWatch(0.3, lambda: calls.append(1))
        quiet.arm()
        quiet.cancel()
        time.sleep(0.6)
        self.assertEqual(calls, [], "a stop that finished cancels the deadline")

    def test_a_signal_inside_arm_or_cancel_does_not_deadlock(self) -> None:
        """The handler runs on the thread that holds the lock (the `finally` of `serve`): the same thread asks again."""
        watch = boardserve.StopWatch(30.0, lambda: None)
        done = threading.Event()

        def run() -> None:
            with watch.lock:  # as if the signal came inside `cancel`
                watch.arm()
            watch.cancel()
            done.set()
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        self.assertTrue(done.wait(5), "arm inside the lock of the same thread did not wait for itself")
        watch.cancel()

    def test_a_forced_exit_relaunches_when_a_restart_was_asked(self) -> None:
        board = boardserve.Board.__new__(boardserve.Board)
        board.serve_path = None
        board.next_code = "abc"
        with mock.patch.object(boardserve, "relaunch") as launched, mock.patch.object(boardserve.os, "_exit") as ended:
            board.hard_exit()
        launched.assert_called_once_with("abc", detach=True)
        ended.assert_called_once_with(0)
        board.next_code = ""
        with mock.patch.object(boardserve, "relaunch") as launched, mock.patch.object(boardserve.os, "_exit") as ended:
            board.hard_exit()  # a plain stop starts nothing
        launched.assert_not_called()
        ended.assert_called_once_with(0)
        board.next_code = "abc"
        with mock.patch.object(boardserve, "relaunch", side_effect=SystemExit(0)), mock.patch.object(boardserve.os, "_exit") as ended:
            board.hard_exit()  # a relaunch that raises still ends the process
        ended.assert_called_once_with(0)

    def test_sigterm_ends_a_process_whose_main_thread_is_stuck(self) -> None:
        """A real process: the main thread waits on a lock nobody releases (the stuck `serve`); SIGTERM goes through `stop_on_signal` and the deadline ends the process with the code the watch gives."""
        import signal
        import subprocess
        import sys

        if not hasattr(signal, "SIGTERM") or os.name == "nt":
            self.skipTest("no SIGTERM")
        code = (
            "import os, sys, threading\n"
            f"sys.path.insert(0, {str(Path(boardserve.__file__).resolve().parents[2])!r})\n"
            "from modules.task import boardserve\n"
            "class B:\n"
            "    def __init__(self):\n"
            "        self.stop_asked = threading.Event()\n"
            "        self.stop_watch = boardserve.StopWatch(1.0, lambda: os._exit(7))\n"
            "    def ask_stop(self):\n"
            "        self.stop_asked.set()\n"
            "        self.stop_watch.arm()\n"
            "boardserve.stop_on_signal(B())\n"
            "print('ready', flush=True)\n"
            "stuck = threading.Lock()\n"
            "stuck.acquire()\n"
            "stuck.acquire()\n"
        )
        process = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(process.stdout.readline().strip(), "ready")  # type: ignore[union-attr]
            began = time.monotonic()
            process.send_signal(signal.SIGTERM)
            self.assertEqual(process.wait(15), 7)
            self.assertLess(time.monotonic() - began, 8)
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()
            process.stdout.close()  # type: ignore[union-attr]


class RetakeTests(unittest.TestCase):
    """1.9.3: `POST /api/retake`, the person's own act on a waiting chat the board does not hold."""

    def board(self, link: Any) -> Any:
        board = boardserve.Board.__new__(boardserve.Board)
        board.link = link
        board.target = lambda data: ("t", {})  # type: ignore[method-assign]
        return board

    def test_it_asks_the_link_to_take_the_chat_back_and_says_whether_a_question_shows(self) -> None:
        link = mock.Mock()
        link.dispatch.return_value = {"chat": "ahp-chat:/a"}
        link.ask_of.return_value = {"kind": "question"}
        self.assertEqual(self.board(link).retake({"task": "x"}), {"taken": True, "asked": True, "chat": "ahp-chat:/a"})
        link.dispatch.assert_called_once_with("retake", "t")

    def test_a_refusal_is_said_in_words(self) -> None:
        link = mock.Mock()
        link.dispatch.side_effect = boardserve.vslink.Refused("not-input")
        board = self.board(link)
        board.refusal = lambda why: "refused " + why  # type: ignore[method-assign]
        with self.assertRaises(boardserve.CommandError):
            board.retake({"task": "x"})

    def test_the_path_is_a_known_post_and_needs_the_pairing(self) -> None:
        self.assertIn("/api/retake", boardserve.KNOWN_POST)
        source = Path(boardserve.__file__).read_text(encoding="utf-8")
        self.assertIn('"/api/guardon", "/api/retake", "/api/subagents"):', source)  # the group of the paired browser's calls


class StopDeadlineServeTests(ServeCase):
    def test_a_stop_that_sticks_in_the_clean_up_ends_the_board_at_the_deadline(self) -> None:
        board = self.served_boards[0]
        fired = threading.Event()
        release = threading.Event()
        board.stop_watch.seconds = 0.3
        board.stop_watch.exit = fired.set
        with mock.patch.object(board.link, "stop", lambda: release.wait(30)):  # the clean-up sticks in the link, as a main thread stuck in a call does
            board.ask_stop()  # what SIGTERM and POST /api/shutdown do
            self.assertTrue(fired.wait(10), "the deadline ended the stop")
            release.set()
            self.thread.join(10)
        self.assertFalse(self.thread.is_alive())

    def test_a_clean_stop_cancels_the_deadline(self) -> None:
        board = self.served_boards[0]
        fired = threading.Event()
        board.stop_watch.seconds = 5.0
        board.stop_watch.exit = fired.set
        board.ask_stop()
        self.thread.join(15)
        self.assertFalse(self.thread.is_alive())
        self.assertFalse(board.stop_watch.armed, "serve cancelled it when the clean-up was done")
        self.assertFalse(fired.is_set())

    def test_the_stop_button_asks_the_same_way(self) -> None:
        board = self.served_boards[0]
        board.stop_watch.seconds = 60.0
        with mock.patch.object(board, "ask_stop", wraps=board.ask_stop) as asked:
            status, _data, _headers = self.request("POST", "/api/shutdown", {}, cookie=self.pair())
            self.assertEqual(status, 200)
            self.thread.join(15)
        asked.assert_called_once()
        self.assertFalse(self.thread.is_alive())


class StopFileTickTests(TaskCase):
    """1.9.x (step 36): the main loop works the path of the stop file out once; a tick is one look at that file."""

    def test_a_tick_asks_the_file_system_once_and_a_stop_file_is_seen_at_the_next_tick(self) -> None:
        home = self.root / "integrity-home"
        with mock.patch.dict(os.environ, {"HARNESS_INTEGRITY_DIR": str(home)}):
            path = boardserve.stop_file(self.root)
            with counting_stats() as seen:
                for _tick in range(20):
                    self.assertEqual(boardserve.stop_wanted(self.root, path), "")
            self.assertLessEqual(len(seen), 20, "one look at one file per tick")
            home.mkdir(parents=True)
            path.write_text("update\n", encoding="utf-8")
            self.assertEqual(boardserve.stop_wanted(self.root, path), "update")
            self.assertFalse(path.exists(), "taken away: it asks once")
            self.assertEqual(boardserve.stop_wanted(self.root, path), "")

    def test_no_folder_for_the_file_is_no_stop_and_no_look(self) -> None:
        with counting_stats() as seen:
            self.assertEqual(boardserve.stop_wanted(self.root, None), "")
        self.assertEqual(seen, [])


class GateTests(TaskCase):
    def terminal(self, command: str) -> Dict[str, Any]:
        data = pre_tool(SESSION, "run_in_terminal", {"command": command})
        data["cwd"] = str(self.root)
        return self.hook(data)

    def test_an_agent_cannot_start_the_server(self) -> None:
        self.assertEqual(self.decision(self.terminal("harness task board --serve")), "deny")
        self.assertEqual(self.decision(self.terminal("harness task board --all --serve --port 9001")), "deny")
        self.assertNotEqual(self.decision(self.terminal("harness task board --once")), "deny")
        self.assertNotEqual(self.decision(self.terminal("harness task board --all --once")), "deny")
        # a person's terminal serves it by default: from an agent, plain `task board` is refused too
        self.assertEqual(self.decision(self.terminal("harness task board")), "deny")
        self.assertEqual(self.decision(self.terminal("harness task board --all && echo done")), "deny")

    def test_an_agent_cannot_call_the_running_server(self) -> None:
        board_serve_file(self.root).parent.mkdir(parents=True, exist_ok=True)
        board_serve_file(self.root).write_text(json.dumps({"port": 8799}), encoding="utf-8")
        for command in ("curl -X POST http://127.0.0.1:8799/api/act", "Invoke-WebRequest -Uri http://localhost:8799/api/pair -Method Post"):
            output = self.terminal(command)
            self.assertEqual(self.decision(output), "deny", command)
            self.assertIn("8799", self.reason(output))
        self.assertNotEqual(self.decision(self.terminal("curl http://127.0.0.1:3000/health")), "deny")
        web = pre_tool(SESSION, "fetch_webpage", {"urls": ["http://127.0.0.1:8799/"]})
        web["cwd"] = str(self.root)
        self.assertEqual(self.decision(self.hook(web)), "deny")
        board_serve_file(self.root).unlink()
        self.assertNotEqual(self.decision(self.terminal("curl -X POST http://127.0.0.1:8799/api/act")), "deny")


class PairingKeyTests(unittest.TestCase):
    """The Enter that asks for a new pairing code is the person's: one that arrives at the start is not."""

    class Board:
        def __init__(self) -> None:
            self.code, self.made = "first", 0

        def new_code(self) -> str:
            self.made += 1
            self.code = f"code{self.made}"
            return self.code

    def run_with(self, lines: str, early: float) -> tuple:
        board, out = self.Board(), io.StringIO()
        with mock.patch("sys.stdin", io.StringIO(lines)):
            boardserve.wait_for_enter(board, "http://127.0.0.1:1/", out, early=early)
        return board, out.getvalue()

    def test_a_line_left_in_the_input_at_the_start_does_not_take_the_code_away(self) -> None:
        board, said = self.run_with("\n", early=60)
        self.assertEqual((board.code, board.made, said), ("first", 0, ""))

    def test_a_later_enter_gives_a_new_code_and_the_link(self) -> None:
        board, said = self.run_with("\n\n", early=0)
        self.assertEqual((board.made, board.code), (2, "code2"))
        self.assertIn("code2", said)


class WaitForBrowserTests(unittest.TestCase):
    """1.7.45: a wheel turns in the terminal until the browser has opened the board and paired; after a limit it says how to open the page by hand."""

    class Board(PairingKeyTests.Board):
        def __init__(self) -> None:
            super().__init__()
            self.first_pair = threading.Event()

    def run_with(self, board, limit: float) -> tuple:
        out = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO("")):
            paired = boardserve.wait_for_browser(board, "http://127.0.0.1:1/", out, limit=limit, every=0.01)
        return paired, out.getvalue()

    def test_the_wheel_stops_when_the_page_pairs_and_says_it_opened(self) -> None:
        board = self.Board()
        threading.Timer(0.2, board.first_pair.set).start()
        paired, said = self.run_with(board, limit=30)
        self.assertTrue(paired)
        self.assertIn("\r| ", said)
        self.assertIn(boardserve.say("serve.waiting", seconds=0), said)
        last = said.rsplit("\r", 1)[-1]
        self.assertTrue(last.startswith(boardserve.say("serve.opened")), last)

    def test_after_the_limit_it_says_how_to_open_the_page(self) -> None:
        paired, said = self.run_with(self.Board(), limit=0.1)
        self.assertFalse(paired)
        self.assertIn("http://127.0.0.1:1/", said.rsplit("\r", 1)[-1])
        self.assertIn(boardserve.say("serve.not_seen", address="http://127.0.0.1:1/", seconds=0), said)

    def test_a_pairing_sets_the_event(self) -> None:
        board = boardserve.Board.__new__(boardserve.Board)
        board.lock, board.live_codes, board.spent, board.pairs, board.first_pair = threading.Lock(), {"abc": time.time() + 60}, {}, boardpairs.Pairs(Path(tempfile.mkdtemp())), threading.Event()
        with mock.patch("integrity.home_dir", return_value=None):
            self.assertEqual(board.pair("wrong"), (None, "wrong"))
            self.assertFalse(board.first_pair.is_set())
            self.assertTrue(board.pair("abc")[0])
        self.assertTrue(board.first_pair.is_set())



class PageGoneTests(unittest.TestCase):
    """1.7.45: a page that closed its connection before the answer (WinError 10053 on Windows) prints no traceback in the board's terminal."""

    class Gone:
        def write(self, data: bytes) -> None:
            raise ConnectionAbortedError(10053, "An established connection was aborted by the software in your host machine")

    def handler(self) -> Any:
        kind = boardserve.handler_for(types.SimpleNamespace(port=1, root=Path(".")))
        found = kind.__new__(kind)
        found.request_version, found.requestline, found.command, found.close_connection = "HTTP/1.1", "POST /api/board HTTP/1.1", "POST", False
        found.wfile = self.Gone()
        return found

    def test_an_answer_to_a_page_that_went_away_is_dropped_quietly(self) -> None:
        found = self.handler()
        found.send(200, b"{}", "application/json")
        self.assertTrue(found.close_connection)

    def test_the_server_prints_nothing_for_a_closed_connection_and_the_rest_as_before(self) -> None:
        server = boardserve.Server.__new__(boardserve.Server)
        printed = io.StringIO()
        with mock.patch("sys.stderr", printed):
            for error in (ConnectionAbortedError(10053, "aborted"), BrokenPipeError(), ConnectionResetError()):
                try:
                    raise error
                except OSError:
                    server.handle_error(None, ("127.0.0.1", 1))
            self.assertEqual(printed.getvalue(), "")
            try:
                raise ValueError("a real fault")
            except ValueError:
                server.handle_error(None, ("127.0.0.1", 1))
        self.assertIn("a real fault", printed.getvalue())
