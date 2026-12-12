"""The link from the board to VS Code (1.6, B71): binding (`chatlink`), the line under a name (`tasksub`), the thread and its cache (`vslink`) against a fake host, and the board server around it."""

from __future__ import annotations

import json
import time
import unittest
from unittest import mock
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import support  # noqa: F401 - HARNESS_VSCODE_CLI=off
from support import counting_stats
from taskcase import SESSION, TASK, TaskCase
from test_ahp import FakeHost, TOKEN
from test_boardserve import ServeCase

from core import ahp, connections as conn_core, tasks
from modules.task import chatlink, chatstream, task as task_ops, tasklife, tasksub, vslink


def until(check: Callable[[], Any], seconds: float = 10.0) -> Any:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        found = check()
        if found:
            return found
        time.sleep(0.02)
    return check()


def summary(resource: str, chat: str, folder: str, status: int = 33, title: str = "A chat") -> Dict[str, Any]:
    return {"resource": resource, "provider": "copilotcli", "title": title, "status": status, "modifiedAt": ahp.utc_stamp(),  # used just now: the link keeps it (chat-reclaim)
            "workingDirectories": ["file://" + folder], "project": {"uri": "file://" + folder}, "defaultChat": chat, "chats": [{"resource": chat}]}


def chat_state(sdk: str, reply: str = "All done.\nMore text.", model: str = "gpt-6-luna") -> Dict[str, Any]:
    turn = {"id": "t1", "state": "complete", "usage": {"model": model, "_meta": {"vscode.modelCall": {"sdkSessionId": sdk}}},
            "responseParts": [{"kind": "toolCall", "toolCall": {"toolName": "bash", "status": "completed"}}, {"kind": "markdown", "id": "m", "content": reply}]}
    return {"status": 1, "title": "A chat", "modifiedAt": "2026-10-31T10:00:00.000Z", "turns": [turn], "activeTurn": None}


def entry(task: str, session: str, held: bool = True, chat: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return {"task": task, "name": task, "session_id": session, "held": held, "chat": chat}


class BindingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.chats = {"ahp-session:/a": summary("ahp-session:/a", "ahp-chat:/a", "/w"), "ahp-session:/b": summary("ahp-session:/b", "ahp-chat:/b", "/w")}

    def test_a_chat_with_the_session_id_of_the_task_is_bound_to_it(self) -> None:
        found = chatlink.decide([entry("t1", "S1")], self.chats, {"ahp-session:/a": {"S1"}, "ahp-session:/b": {"S2"}})
        binding, why = found["t1"]
        self.assertEqual((why, binding["session"], binding["chat"], binding["how"], binding["sdk"]), ("", "ahp-session:/a", "ahp-chat:/a", "sdk", "S1"))

    def test_no_chat_with_the_id_means_unbound_and_a_chat_not_read_yet_is_not_a_guess(self) -> None:
        self.assertEqual(chatlink.decide([entry("t1", "S9")], self.chats, {"ahp-session:/a": {"S1"}})["t1"], (None, "no-chat"))
        self.assertEqual(chatlink.decide([entry("t1", "S1")], self.chats, {})["t1"], (None, "no-chat"))
        self.assertEqual(chatlink.decide([entry("t1", "")], self.chats, {})["t1"], (None, "no-session"))

    def test_two_chats_with_the_same_id_are_ambiguous(self) -> None:
        self.assertEqual(chatlink.decide([entry("t1", "S1")], self.chats, {"ahp-session:/a": {"S1"}, "ahp-session:/b": {"S1"}})["t1"], (None, "ambiguous"))

    def test_a_chat_of_another_folder_is_not_a_candidate(self) -> None:
        self.assertEqual(chatlink.decide([entry("t1", "S1")], {}, {"ahp-session:/z": {"S1"}})["t1"], (None, "no-chat"))

    def test_two_tasks_with_one_session_id_bind_only_the_one_the_session_holds(self) -> None:
        sdk = {"ahp-session:/a": {"S1"}}
        found = chatlink.decide([entry("t1", "S1", held=True), entry("t2", "S1", held=False)], self.chats, sdk)
        self.assertEqual((found["t1"][0] or {}).get("session"), "ahp-session:/a")
        self.assertEqual(found["t2"], (None, "ambiguous"))
        both = chatlink.decide([entry("t1", "S1", held=False), entry("t2", "S1", held=False)], self.chats, sdk)
        self.assertEqual([both["t1"], both["t2"]], [(None, "ambiguous")] * 2)
        two = chatlink.decide([entry("t1", "S1", held=True), entry("t2", "S1", held=True)], self.chats, sdk)
        self.assertEqual([two["t1"][0], two["t2"][0]], [None, None])

    def test_a_board_chat_whose_session_went_on_with_another_task_is_that_task_s_not_this_one_s(self) -> None:
        made = {"session": "ahp-session:/a", "chat": "ahp-chat:/a", "how": "board", "title": "A", "bound_at": "x", "was": "S1"}  # task A's chat; its session then ran `task new B` (1.9.13)
        found = chatlink.decide([entry("A", "S1", held=False, chat=made), entry("B", "S1", held=True)], self.chats, {"ahp-session:/a": {"S1"}})
        self.assertEqual(found["A"], (None, "no-chat"))  # A shows no chat: its Live and its sends do not reach B's chat
        self.assertEqual((found["B"][0] or {}).get("session"), "ahp-session:/a")
        alone = chatlink.decide([entry("A", "S1", held=False, chat=made)], self.chats, {"ahp-session:/a": {"S1"}})
        self.assertEqual(alone["A"][0]["session"], "ahp-session:/a")  # no other task holds the session: the board chat stands

    def test_a_chat_the_board_made_comes_first_and_stands_while_the_chat_exists(self) -> None:
        made = {"session": "ahp-session:/b", "chat": "ahp-chat:/b", "how": "board", "title": "T", "bound_at": "x", "was": "S1"}  # "go on in a new chat": the task was S1's, in chat a
        found = chatlink.decide([entry("t1", "S1", chat=made)], self.chats, {"ahp-session:/a": {"S1"}})
        self.assertEqual(found["t1"][0]["session"], "ahp-session:/b")  # bound at once: the old chat does not pull it back before the new one picks the task up
        self.assertEqual(found["t1"][0]["how"], "board")
        gone = chatlink.decide([entry("t1", "S1", chat=dict(made, session="ahp-session:/gone"))], self.chats, {"ahp-session:/a": {"S1"}})
        self.assertEqual(gone["t1"][0]["how"], "sdk")  # the chat is gone: the id is looked for


    def test_a_board_chat_gives_way_when_another_chat_picks_the_task_up(self) -> None:
        self.chats["ahp-session:/c"] = summary("ahp-session:/c", "ahp-chat:/c", "/w")
        made = {"session": "ahp-session:/b", "chat": "ahp-chat:/b", "how": "board", "title": "T", "bound_at": "x", "was": "S2", "model": {"id": "m"}}
        sdk = {"ahp-session:/a": {"S1"}, "ahp-session:/b": {"S2"}, "ahp-session:/c": {"S3"}}
        moved, why = chatlink.decide([entry("t1", "S3", chat=made)], self.chats, sdk)["t1"]  # the person went on in chat c: harness-my-task gave the task S3
        self.assertEqual((why, moved["session"], moved["how"], moved["sdk"]), ("", "ahp-session:/c", "sdk", "S3"))
        for session, chats in (("S2", sdk), ("S3", {"ahp-session:/b": {"S2", "S3"}, "ahp-session:/c": {"S3"}}), ("S3", {"ahp-session:/b": {"S2"}}), ("S3", dict(sdk, **{"ahp-session:/a": {"S3"}}))):
            with self.subTest(session=session, chats=chats):  # its own id; an id the board chat holds too; a chat not read yet; two other chats: the board chat stands
                self.assertEqual(chatlink.decide([entry("t1", session, chat=made)], self.chats, chats)["t1"][0]["how"], "board")


class KeepTests(TaskCase):
    def test_a_binding_is_written_once_and_does_not_change_updated_at(self) -> None:
        self.new()
        before = self.data()["updated_at"]
        binding = {"session": "ahp-session:/a", "chat": "ahp-chat:/a", "title": "A", "how": "sdk", "bound_at": "2026-10-31T00:00:00+00:00", "sdk": SESSION}
        self.assertTrue(chatlink.keep(self.root, TASK, binding))
        self.assertEqual(self.data()["chat"], binding)
        self.assertEqual(self.data()["updated_at"], before)
        self.assertFalse(chatlink.keep(self.root, TASK, dict(binding, title="New title", bound_at="later")))  # the same chat: no new write
        self.assertEqual(self.data()["chat"]["title"], "A")
        self.assertTrue(chatlink.keep(self.root, TASK, None))
        self.assertNotIn("chat", self.data())
        self.assertFalse(chatlink.keep(self.root, TASK, None))
        self.assertFalse(chatlink.keep(self.root, ".workspace/sandbox/tasks/nope", binding))

    def binding(self, **more: Any) -> Dict[str, Any]:
        return dict({"session": "ahp-session:/a", "chat": "ahp-chat:/a", "title": "A", "how": "sdk", "bound_at": "2026-10-31T00:00:00+00:00", "sdk": SESSION}, **more)

    def test_an_unchanged_binding_never_touches_the_lock(self) -> None:
        self.new()
        self.assertTrue(chatlink.keep(self.root, TASK, self.binding()))
        with mock.patch.object(chatlink, "state_lock", side_effect=AssertionError("locked")) as lock:
            self.assertFalse(chatlink.keep(self.root, TASK, self.binding(title="Other")))
            self.assertFalse(chatlink.keep(self.root, ".workspace/sandbox/tasks/nope", self.binding()))
        lock.assert_not_called()
        self.assertTrue(chatlink.keep(self.root, TASK, None))
        with mock.patch.object(chatlink, "state_lock", side_effect=AssertionError("locked")):
            self.assertFalse(chatlink.keep(self.root, TASK, None))

    def test_a_changed_binding_takes_the_lock_and_writes_with_the_model_kept(self) -> None:
        self.new()
        self.assertTrue(chatlink.keep(self.root, TASK, self.binding(model="gpt-x")))
        locks = []
        real = chatlink.state_lock

        def spy(path: Any) -> Any:
            locks.append(path)
            return real(path)
        with mock.patch.object(chatlink, "state_lock", spy):
            self.assertTrue(chatlink.keep(self.root, TASK, self.binding(chat="ahp-chat:/b")))
        self.assertEqual(len(locks), 1)
        self.assertEqual(self.data()["chat"], self.binding(chat="ahp-chat:/b", model="gpt-x"))

    def other_writer(self, chat: Optional[Dict[str, Any]]) -> Any:
        """A state_lock that, as it is asked for, lets another process write the task first (what the lock is there for)."""
        real = chatlink.state_lock
        root = self.root

        def lock(path: Any) -> Any:
            data = tasks.read(root, TASK)
            if chat is None:
                data.pop("chat", None)
            else:
                data["chat"] = chat
            chatlink.atomic_write(path, data)
            return real(path)
        return lock

    def test_a_binding_changed_by_another_writer_before_the_lock_is_read_again(self) -> None:
        self.new()
        theirs = self.binding(chat="ahp-chat:/b", model="mine")
        with mock.patch.object(chatlink, "state_lock", self.other_writer(theirs)):
            self.assertFalse(chatlink.keep(self.root, TASK, self.binding(chat="ahp-chat:/b")))  # it holds what we wanted: no write
        self.assertEqual(self.data()["chat"], theirs)
        third = self.binding(chat="ahp-chat:/c")
        with mock.patch.object(chatlink, "state_lock", self.other_writer(theirs)):
            self.assertTrue(chatlink.keep(self.root, TASK, third))  # a different one: written, with the model read inside the lock
        self.assertEqual(self.data()["chat"], dict(third, model="mine"))

    def test_a_task_file_gone_before_the_lock_is_false(self) -> None:
        self.new()
        real = chatlink.state_lock
        path = tasks.state_file(self.root, TASK)

        def lock(p: Any) -> Any:
            p.unlink()
            return real(p)
        with mock.patch.object(chatlink, "state_lock", lock):
            self.assertFalse(chatlink.keep(self.root, TASK, self.binding()))
        self.assertFalse(path.exists())


class SubLineTests(TaskCase):
    def test_a_running_tool_shows_its_target_and_never_the_command(self) -> None:
        root = Path("/w/h")
        call = {"toolName": "bash", "toolInput": json.dumps({"command": "rm -rf secret", "description": "x"}), "intention": "Remove the build folder"}
        self.assertEqual(tasksub.target_of(call, root), "Remove the build folder")
        edit = {"toolName": "edit", "toolInput": json.dumps({"path": "/w/h/DEV/a.sql", "command": "x"}), "intention": "Edit a"}
        self.assertEqual(tasksub.target_of(edit, root), "DEV/a.sql")
        self.assertEqual(tasksub.target_of({"toolInput": json.dumps({"paths": ["/other/b.sql"]})}, root), "/other/b.sql")
        self.assertEqual(tasksub.target_of({"toolInput": "not json", "intention": ""}, root), "")
        self.assertLessEqual(len(tasksub.target_of({"intention": "x" * 500}, root)), tasksub.TARGET_CHARS)

    def test_busy_shows_the_tool_idle_the_first_line_of_the_last_reply_and_nothing_when_nothing_was_said(self) -> None:
        state = chat_state("S", reply="# **Plan** is ready\nsecond line")
        idle = tasksub.facts(state)
        self.assertEqual(tasksub.sub_of(idle), {"at": "2026-10-31T10:00:00.000Z", "what": "", "text": "Plan is ready", "kind": "reply"})
        self.assertEqual(idle["model"], "gpt-6-luna")
        state["activeTurn"] = {"id": "t2", "usage": None, "responseParts": [
            {"kind": "toolCall", "toolCall": {"toolName": "view", "status": "completed", "toolInput": "{\"path\": \"/w/h/a.md\"}"}},
            {"kind": "toolCall", "toolCall": {"toolName": "edit", "displayName": "Edit", "status": "running", "toolInput": "{\"path\": \"/w/h/DEV/b.sql\"}"}}]}
        busy = tasksub.facts(state, Path("/w/h"))
        self.assertTrue(busy["busy"])
        self.assertEqual(tasksub.sub_of(busy, "2026-10-31T11:00:00Z"), {"at": "2026-10-31T11:00:00Z", "what": "Edit", "text": "DEV/b.sql", "kind": "tool"})
        state["activeTurn"]["responseParts"][1]["toolCall"]["status"] = "completed"  # no tool runs: the last call stays
        self.assertEqual(tasksub.sub_of(tasksub.facts(state, Path("/w/h")))["what"], "Edit")
        self.assertIsNone(tasksub.sub_of(tasksub.facts({"turns": [], "activeTurn": None})))
        self.assertIsNone(tasksub.sub_of(tasksub.facts({"turns": [], "activeTurn": {"id": "x", "responseParts": []}})))

    def test_the_recent_text_is_cut_at_600_characters_without_blank_lines(self) -> None:
        text = tasksub.recent_text("first\n\n\n" + "word " * 400)
        self.assertLessEqual(len(text), tasksub.RECENT_CHARS)
        self.assertTrue(text.startswith("first\nword"))

    def test_the_hook_log_gives_the_last_tool_call_when_the_chat_gives_nothing(self) -> None:
        self.new()
        data = self.data()
        log = self.root / ".harness" / "runtime" / "logs" / "vscode" / f"{SESSION}.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        rows = [{"event": "PreToolUse", "tool_name": "bash", "at": "2026-10-31T01:00:00+00:00"}, {"event": "Stop", "tool_name": "", "at": "2026-10-31T01:01:00+00:00"}, {"event": "PostToolUse", "tool_name": "edit", "at": "2026-10-31T01:02:00+00:00"}, {"event": "Stop", "at": "x"}]
        log.write_text("\n".join(json.dumps(row) for row in rows) + "\nnot json\n", encoding="utf-8")
        self.assertEqual(tasksub.from_hooklog(self.root, data), {"at": "2026-10-31T01:02:00+00:00", "what": "edit", "text": "", "kind": "hook"})
        self.assertIsNone(tasksub.from_hooklog(self.root, {"session_id": "nobody", "surface": "vscode"}))
        self.assertIsNone(tasksub.from_hooklog(self.root, {}))


class LinkCase(TaskCase):
    """A task whose session is `SESSION`, a fake host with one chat of this folder, and a link that opens it."""

    def setUp(self) -> None:
        super().setUp()
        self.new()
        self.folder = str(self.root).replace("\\", "/")
        if not self.folder.startswith("/"):
            self.folder = "/" + self.folder
        self.resource, self.chat = "ahp-session:/abc", "ahp-chat:/abc"
        self.items = [summary(self.resource, self.chat, self.folder), summary("claude:/zzz", "x", self.folder) | {"provider": "claude"},
                      summary("ahp-session:/elsewhere", "ahp-chat:/e", "/not/here")]
        self.states = {self.chat: chat_state(SESSION)}
        self.host = FakeHost({"initialize": {"protocolVersion": "1.1.0"}, "listSessions": lambda _p: {"items": self.items}, "subscribe": self.subscribe, "unsubscribe": None})
        self.addCleanup(self.host.close)
        self.opened = 0
        self.link = vslink.VsLink(self.root, opener=self.open_host, turn=0.05, backoff=ahp.Backoff(0.05, 0.2))
        self.addCleanup(self.link.stop)
        plain = self.host.push

        def push(message: Dict[str, Any]) -> None:
            """As the real host: the actions of a channel come only once the link subscribed it (1.9.x: the quick lane takes them at once, and an action older than the
            snapshot of its channel is taken as being in it)."""
            channel = str((message.get("params") or {}).get("channel") or "") if message.get("method") == "action" else ""
            if channel:
                until(lambda: channel in self.link.chats or any(held.get("channel") == channel for held in list(self.link.sess.values())), 5)
            plain(message)

        self.host.push = push  # type: ignore[method-assign]

    def subscribe(self, params: Dict[str, Any]) -> Dict[str, Any]:
        return {"snapshot": {"state": self.states.get(params["channel"], {})}}

    def open_host(self) -> ahp.Connection:
        self.opened += 1
        link = ahp.Connection(self.host.transport(), TOKEN)
        link.upgrade()
        link.hello()
        return link

    def row(self) -> Dict[str, Any]:
        rows = [{"task": TASK, "name": "job1", "status": "open"}]
        self.link.overlay(rows)
        return rows[0]


class LinkTests(LinkCase):
    def test_the_chat_with_the_session_id_of_the_task_is_bound_and_the_row_shows_its_state_and_last_reply(self) -> None:
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1), self.link.status())
        self.assertEqual(self.link.status(), {"ready": True, "bound": 1, "unbound": 0, "why": "ok"})
        row = until(lambda: (lambda r: r if r["chat"].get("model") and r.get("sub", {}).get("text") else None)(self.row()))  # bound is set before the chat is subscribed
        self.assertTrue(row, self.row())
        self.assertEqual((row["chat"]["bound"], row["chat"]["state"], row["chat"]["model"], row["chat"]["how"]), (True, "idle", "gpt-6-luna", "sdk"))
        self.assertEqual(row["chat"]["model_name"], "")  # not listed by the host: the page falls back on the id
        with self.link.lock:
            self.link.models = [{"id": "gpt-6-luna", "name": "GPT-6 Luna"}]
        self.assertEqual(self.row()["chat"]["model_name"], "GPT-6 Luna")
        self.assertEqual((row["sub"]["kind"], row["sub"]["text"]), ("reply", "All done."))
        self.assertEqual(self.data()["chat"]["session"], self.resource)  # kept in the task state
        asked = [message["method"] for message in self.host.seen if "method" in message]
        self.assertNotIn("disposeSession", asked)
        want = {self.chat, self.resource, "ahp-root:/"}
        until(lambda: want <= {message["params"]["channel"] for message in list(self.host.seen) if message.get("method") == "subscribe"})  # the session is subscribed a moment after the chat: under load the test was faster
        subscribed = [message["params"]["channel"] for message in self.host.seen if message.get("method") == "subscribe"]
        self.assertEqual(set(subscribed), want)  # only the chat of this folder and its session (for what waits for a person, B75), no other chat; the root once, for the model list (B72), and let go of at once

    def test_old_chats_read_once_are_not_read_again_after_a_board_start(self) -> None:
        """1.9.x, work PC 2026-12-01: a board start read about 15 old chats again, and each read made the host resume that session (11-15 s). What the reads found is kept in the
        runtime folder; a chat that has not changed since is not read again."""
        self.items += [summary("ahp-session:/old%d" % n, "ahp-chat:/old%d" % n, self.folder) for n in range(3)]
        self.new(name="job2")  # a task whose Copilot session no chat holds: the board reads every chat of the folder to find it
        other = next(task for task in tasks.folders(self.root) if task != TASK)
        data = tasks.read(self.root, other)
        data["session_id"] = "sess-lost"
        from core.state import atomic_write
        atomic_write(tasks.state_file(self.root, other), data)
        reads = lambda host: [m["params"]["channel"] for m in list(host.seen) if m.get("method") == "subscribe" and "old" in str(m["params"]["channel"])]  # noqa: E731
        self.link.start()
        self.assertTrue(until(lambda: len(reads(self.host)) == 3 and self.link.status()["bound"] == 1), (reads(self.host), self.link.status()))
        self.link.stop()
        self.assertTrue((self.root / ".harness" / "runtime" / vslink.CHAT_IDS).is_file())
        again = FakeHost({"initialize": {"protocolVersion": "1.1.0"}, "listSessions": lambda _p: {"items": self.items}, "subscribe": self.subscribe, "unsubscribe": None})
        self.addCleanup(again.close)

        def open_again() -> ahp.Connection:
            link = ahp.Connection(again.transport(), TOKEN)
            link.upgrade()
            link.hello()
            return link

        second = vslink.VsLink(self.root, opener=open_again, turn=0.05, backoff=ahp.Backoff(0.05, 0.2))
        self.addCleanup(second.stop)
        second.start()
        self.assertTrue(until(lambda: second.status()["bound"] == 1), second.status())  # bound from what the first board found, with no read
        time.sleep(1.0)
        self.assertEqual(reads(again), [])

    def test_the_scan_for_an_unbound_task_leaves_a_chat_held_here_subscribed(self) -> None:
        """It read each chat of the folder and let go of it, a held one too: the Live tab of a chat the board had just made stopped at the person's message, with no word (found on a real chat, 1.6.37)."""
        calls = []

        class Stub:
            def subscribe(self, channel: str) -> Dict[str, Any]:
                calls.append(("subscribe", channel))
                return {}

            def unsubscribe(self, channel: str) -> None:
                calls.append(("unsubscribe", channel))

        self.link.chats[self.chat] = {"state": {}, "tool_at": ""}
        other = summary("ahp-session:/other", "ahp-chat:/other", self.folder)
        self.link._scan(Stub(), {self.resource: self.items[0], other["resource"]: other})
        self.assertEqual(calls, [("subscribe", "ahp-chat:/other"), ("unsubscribe", "ahp-chat:/other")])

    def test_a_task_whose_board_chat_is_gone_is_bound_again_by_its_session_id(self) -> None:
        """A task still marked with a chat the board made that is gone was never read for again: it stayed unbound while its agent went on in another chat (1.6.97)."""
        chatlink.keep(self.root, TASK, {"session": "ahp-session:/gone", "chat": "ahp-chat:/gone", "title": "t", "how": "board", "bound_at": "x"})
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1), self.link.status())
        self.assertTrue(until(lambda: self.data()["chat"]["session"] == self.resource), self.data()["chat"])  # the task's record is written just after the link counts it bound: a loaded machine read in between
        self.assertEqual((self.row()["chat"]["how"], self.data()["chat"]["session"]), ("sdk", self.resource))

    def sub_setup(self, count: int = 1, parts: Optional[List[Dict[str, Any]]] = None, active: bool = True) -> List[str]:
        """The main chat runs `count` subagent calls (`call-1` ..), each with a chat of its own that holds `parts` (a read of PLAN.md and a text by default). Returns the chats of the subagents."""
        main = chat_state(SESSION)
        main["activeTurn"] = {"id": "t2", "message": {"text": "review it", "origin": {"kind": "user"}}, "usage": main["turns"][0]["usage"],
                              "responseParts": [{"kind": "toolCall", "toolCall": {"toolCallId": f"call-{n}", "toolName": "runSubagent", "displayName": "Run subagent", "status": "running"}} for n in range(1, count + 1)]}
        self.states[self.chat] = main
        chats = [f"{self.chat}/subagent/call-{n}" for n in range(1, count + 1)]
        body = parts if parts is not None else [{"kind": "toolCall", "toolCall": {"toolCallId": "r1", "toolName": "read_file", "status": "completed", "toolInput": json.dumps({"path": "PLAN.md"})}},
                                                {"kind": "markdown", "id": "m1", "content": "The plan " + "is fine. " * 100}]
        for chat in chats:
            turn = {"id": "s1", "startedAt": "2026-10-31T11:00:00.000Z", "message": {"text": "check the plan", "origin": {"kind": "tool"}}, "responseParts": json.loads(json.dumps(body))}
            self.states[chat] = {"status": 8, "turns": [] if active else [dict(turn, state="complete")], "activeTurn": turn if active else None}
        self.states[self.resource] = {"chats": [{"resource": self.chat}] + [{"resource": chat, "title": f"reviewer {n}", "interactivity": "read-only", "origin": {"kind": "tool", "chat": self.chat, "toolCallId": f"call-{n}"}}
                                                                                for n, chat in enumerate(chats, 1)]}
        return chats

    def bound(self) -> None:
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1), self.link.status())

    def push_to(self, chat: str, action: Dict[str, Any]) -> None:
        self.host.push({"jsonrpc": "2.0", "method": "action", "params": {"channel": chat, "action": action}})

    def test_the_summary_of_a_subagent_shows_on_the_tool_call_that_started_it(self) -> None:
        """1.6.105: Live showed only the main chat; a subagent works in a chat of its own the host makes for the tool call (origin kind tool, read only). B4a: the call carries a small summary
        (`{title, st, calls, now | said}`), not its steps (was: `sub.items`, the latest six, and `sub.more`); the whole chat is `VsLink.sub`."""
        sub_chat = self.sub_setup()[0]
        self.bound()
        found = until(lambda: next((item for item in self.link.live(TASK).get("items") or [] if item.get("id") == "call-1" and (item.get("sub") or {}).get("calls")), None))
        self.assertTrue(found, self.link.live(TASK))
        sub = found["sub"]
        self.assertEqual((sub["title"], sub["st"], sub["calls"]), ("reviewer 1", "run", 1))
        self.assertEqual(sub["now"], {"kind": "read", "target": "PLAN.md", "name": "read_file"})
        self.assertNotIn("items", sub)
        self.assertNotIn("said", sub)
        self.assertIn(sub_chat, [message["params"]["channel"] for message in self.host.seen if message.get("method") == "subscribe"])
        before = self.link.live(TASK)["rev"]
        self.push_to(sub_chat, {"type": "chat/turnComplete", "turnId": "s1", "duration": 5})
        self.assertTrue(until(lambda: self.link.live(TASK)["rev"] != before))  # a step of the subagent changes the answer: the page asks again
        self.push_to(self.chat, {"type": "chat/toolCallComplete", "turnId": "t2", "toolCallId": "call-1", "result": {"success": True, "pastTenseMessage": "Ran subagent"}})
        done = until(lambda: next((item for item in self.link.live(TASK)["items"] if item["id"] == "call-1" and item["sub"]["st"] == "done"), None))
        self.assertTrue(done, self.link.live(TASK))
        self.assertEqual(done["sub"]["calls"], 1)
        self.assertNotIn("now", done["sub"])
        self.assertTrue(done["sub"]["said"].startswith("The plan is fine. is fine."))
        self.assertLessEqual(len(done["sub"]["said"]), 160)
        self.assertNotIn("t0", done["sub"])  # the call came with the snapshot: the board did not see it begin, so its item has no times to copy (the unit test in test_chatlive has them)

    def test_a_call_that_failed_and_a_subagent_that_waits_for_a_person(self) -> None:
        chats = self.sub_setup(2, active=True)
        self.states[chats[1]]["activeTurn"]["responseParts"].append({"kind": "toolCall", "toolCall": {"toolCallId": "w1", "toolName": "bash", "status": "pending-confirmation", "toolInput": json.dumps({"command": "git push origin main"})}})
        self.bound()
        self.assertTrue(until(lambda: all(chat in self.link.chats for chat in chats)))
        self.push_to(self.chat, {"type": "chat/toolCallComplete", "turnId": "t2", "toolCallId": "call-1", "result": {"success": False, "error": {"message": "boom"}}})
        self.push_to(chats[0], {"type": "chat/turnComplete", "turnId": "s1", "duration": 5})
        by_id = until(lambda: (lambda items: items if items["call-1"]["sub"]["st"] == "fail" else None)({item["id"]: item for item in self.link.live(TASK)["items"] if item["id"].startswith("call-")}))
        self.assertTrue(by_id, self.link.live(TASK))
        self.assertEqual(by_id["call-2"]["sub"]["st"], "wait")
        self.assertEqual((by_id["call-2"]["sub"]["calls"], by_id["call-2"]["sub"]["now"]["word"]), (2, "git"))
        self.assertEqual(self.link.sub(TASK, "call-1")["st"], "fail")
        self.assertEqual(self.link.sub(TASK, "call-2")["st"], "wait")

    def test_every_subagent_is_followed_up_to_the_safety_cap(self) -> None:
        """B4a: only the newest 3 were followed (`SUB_FOLLOW = 3`); now 16 is a safety cap, and the call of each carries its summary."""
        self.assertEqual(vslink.SUB_FOLLOW, 16)
        chats = self.sub_setup(18, parts=[{"kind": "markdown", "id": "m1", "content": "hi"}])
        self.bound()
        self.assertTrue(until(lambda: sum(1 for chat in chats if chat in self.link.chats) == 16), sorted(self.link.chats))
        shown = until(lambda: (lambda items: items if sum(1 for one in items if "sub" in one) == 16 and all((one.get("sub") or {}).get("title") for one in items if "sub" in one) else None)(self.link.live(TASK)["items"]))
        self.assertTrue(shown)
        self.assertEqual([item["id"] for item in shown if "sub" in item], [f"call-{n}" for n in range(3, 19)])  # the newest 16
        self.assertNotIn("sub", next(item for item in shown if item["id"] == "call-1"))
        self.assertEqual(self.link.sub(TASK, "call-18")["usage"], {"calls": 0})
        self.assertEqual(self.link.sub(TASK, "call-1"), {})  # not followed, not in the file: nothing

    def test_the_whole_chat_of_a_subagent_from_memory_with_stubs_for_what_the_page_holds(self) -> None:
        sub_chat = self.sub_setup()[0]
        self.bound()
        self.assertTrue(until(lambda: sub_chat in self.link.chats))
        found = self.link.sub(TASK, "call-1")
        self.assertEqual((found["call"], found["title"], found["st"], found["turn"], found["usage"]), ("call-1", "reviewer 1", "run", "s1", {"calls": 1}))
        self.assertEqual([(item["k"], item["id"]) for item in found["items"]], [("me", "s1.me"), ("tool", "r1"), ("text", "m1")])
        self.assertEqual(found["items"][0]["text"], "check the plan")  # the prompt the subagent was given
        self.assertEqual(found["items"][1]["target"], "PLAN.md")
        self.assertIn("blocks", found["items"][2])  # drawn as the main chat is: whole text, Markdown tree
        self.assertGreater(len(found["items"][2]["text"]), 400)
        again = self.link.sub(TASK, "call-1", found["n"])
        self.assertEqual([(item["id"], bool(item.get("same"))) for item in again["items"]], [("s1.me", True), ("r1", True), ("m1", True)])
        self.push_to(sub_chat, {"type": "chat/delta", "turnId": "s1", "partId": "m1", "content": " more"})
        grown = until(lambda: (lambda d: d if d["n"] != found["n"] else None)(self.link.sub(TASK, "call-1", found["n"])))
        self.assertTrue(grown)
        self.assertEqual([(item["id"], bool(item.get("same"))) for item in grown["items"]], [("s1.me", True), ("r1", True), ("m1", False)])
        self.assertTrue(grown["items"][2]["text"].endswith("more"))
        self.assertEqual(self.link.sub(TASK, "nope"), {})
        self.assertEqual(self.link.sub("no/such", "call-1"), {})
        for bad in (None, 5, ""):
            self.assertEqual(self.link.sub(TASK, bad), {})  # type: ignore[arg-type]
        self.assertFalse(any(item.get("same") for item in self.link.sub(TASK, "call-1", "x")["items"]))  # a `have` that is not a number is -1

    def test_the_whole_chat_of_a_subagent_comes_from_the_stream_file_when_the_chat_is_gone(self) -> None:
        """The board restarted or the task closed: no binding, no memory. The turns the stream holds with `sub.call` are the chat."""
        sub_chat = self.sub_setup()[0]
        self.bound()
        self.assertTrue(until(lambda: sub_chat in self.link.chats))
        self.push_to(sub_chat, {"type": "chat/turnComplete", "turnId": "s1", "duration": 5000})
        self.assertTrue(until(lambda: "s1" in chatstream.known(self.root, TASK).get(sub_chat, set())), chatstream.read(self.root, TASK))
        memory = self.link.sub(TASK, "call-1")
        late = vslink.VsLink(self.root, enabled=False, persist=False)  # a board that never connected: nothing bound, nothing in memory
        found = late.sub(TASK, "call-1")
        self.assertEqual((found["call"], found["st"], found["turn"], found["n"], found["title"]), ("call-1", "done", "s1", -1, ""))
        self.assertEqual([(item["k"], item["id"]) for item in found["items"]], [("me", "s1.me"), ("tool", "r1"), ("text", "m1")])
        self.assertEqual(found["items"][1]["target"], "PLAN.md")
        self.assertEqual(found["items"][2]["text"], memory["items"][2]["text"])
        self.assertEqual(found["usage"], {"calls": 1, "ms": 5000})
        self.assertEqual(late.sub(TASK, "call-9"), {})
        self.assertEqual(late.sub("no/such", "call-1"), {})
        again = late.sub(TASK, "call-1", 3)
        self.assertFalse(any(item.get("same") for item in again["items"]))  # from the file: always whole
        with mock.patch("pathlib.Path.read_text", side_effect=OSError("gone")), mock.patch("builtins.open", side_effect=OSError("gone")):
            self.assertEqual(late.sub(TASK, "call-1"), {})  # an unreadable file is a miss, not an error

    def test_a_subagent_whose_memory_dropped_parts_is_read_from_the_file_whole_and_a_failed_turn_says_fail(self) -> None:
        body = [{"kind": "toolCall", "toolCall": {"toolCallId": f"r{n}", "toolName": "read_file", "status": "completed", "toolInput": json.dumps({"path": f"f{n}.md"})}} for n in range(30)]
        sub_chat = self.sub_setup(parts=body)[0]
        self.bound()
        self.assertTrue(until(lambda: sub_chat in self.link.chats))
        for n in range(30, 90):  # more than the memory keeps: the oldest parts fall out
            self.push_to(sub_chat, {"type": "chat/responsePart", "turnId": "s1", "part": {"kind": "toolCall", "toolCall": {"toolCallId": f"r{n}", "toolName": "read_file", "status": "completed", "toolInput": json.dumps({"path": f"f{n}.md"})}}})
        self.assertTrue(until(lambda: (self.link.chats[sub_chat]["state"]["activeTurn"].get("dropped") or 0) > 0 or len(self.link.chats[sub_chat]["state"]["activeTurn"]["responseParts"]) >= 90))
        self.push_to(sub_chat, {"type": "chat/turnComplete", "turnId": "s1", "duration": 1})
        self.assertTrue(until(lambda: "s1" in chatstream.known(self.root, TASK).get(sub_chat, set())))
        found = until(lambda: (lambda d: d if len([item for item in d.get("items", []) if item["k"] == "tool"]) == 90 else None)(self.link.sub(TASK, "call-1")))
        self.assertTrue(found, len(self.link.sub(TASK, "call-1").get("items", [])))
        self.assertEqual(found["usage"]["calls"], 90)
        self.assertEqual(found["items"][0]["k"], "me")
        self.assertEqual(found["items"][1]["id"], "r0")  # the file has what the memory dropped

    def test_a_call_inside_a_subagent_opens_from_memory_or_from_the_file(self) -> None:
        sub_chat = self.sub_setup()[0]
        self.bound()
        self.assertTrue(until(lambda: sub_chat in self.link.chats))
        found = self.link.call(TASK, "s1", "r1", sub="call-1")
        self.assertEqual(found.get("kind"), "read")
        self.assertEqual(self.link.call(TASK, "s1", "r1"), {})  # without `sub` a subagent's call is not looked for in the main chat
        self.assertEqual(self.link.call(TASK, "s1", "nope", sub="call-1"), {})
        self.assertEqual(self.link.call(TASK, "s1", "r1", sub="call-9"), {})
        self.assertEqual(self.link.call(TASK, "t2", "call-1"), self.link.call(TASK, "t2", "call-1", sub=""))
        self.push_to(sub_chat, {"type": "chat/turnComplete", "turnId": "s1", "duration": 5})
        self.assertTrue(until(lambda: "s1" in chatstream.known(self.root, TASK).get(sub_chat, set())))
        late = vslink.VsLink(self.root, enabled=False, persist=False)
        self.assertEqual(late.call(TASK, "s1", "r1", sub="call-1").get("kind"), "read")  # from the file, no binding
        self.assertEqual(late.call(TASK, "s1", "r1"), {})
        self.assertEqual(late.call(TASK, "s1", "r1", sub="call-9"), {})
        self.assertEqual(late.call(TASK, "s9", "r1", sub="call-1"), {})
        self.assertEqual(late.call(TASK, "s1", "r1", sub=5), {})  # type: ignore[arg-type]

    def test_a_session_keeps_the_chats_of_its_subagents(self) -> None:
        state = ahp.trimmed_session({"chats": [{"resource": "c0"}, {"resource": "c1", "title": "mapper", "origin": {"kind": "tool", "chat": "c0", "toolCallId": "k1"}}]})
        self.assertEqual(state["subchats"], [{"chat": "c1", "parent": "c0", "call": "k1", "title": "mapper", "status": None}])
        ahp.reduce_session(state, {"type": "session/chatAdded", "summary": {"resource": "c2", "origin": {"kind": "tool", "chat": "c0", "toolCallId": "k2"}}})
        ahp.reduce_session(state, {"type": "session/chatAdded", "summary": {"resource": "c3"}})  # a chat a person made: not a subagent's
        ahp.reduce_session(state, {"type": "session/chatUpdated", "chat": "c2", "changes": {"title": "reviewer", "status": 1}})
        ahp.reduce_session(state, {"type": "session/chatRemoved", "chat": "c1"})
        self.assertEqual(state["subchats"], [{"chat": "c2", "parent": "c0", "call": "k2", "title": "reviewer", "status": 1}])

    def test_a_chat_that_has_a_different_id_leaves_the_task_unbound_and_says_why(self) -> None:
        self.states[self.chat] = chat_state("another-session")
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["unbound"] == 1), self.link.status())
        row = self.row()
        self.assertEqual(row["chat"], {"bound": False, "why": "no-chat"})
        self.assertNotIn("chat", self.data())

    def test_notices_move_the_state_busy_the_tool_and_a_new_reply(self) -> None:
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1))
        self.host.push({"jsonrpc": "2.0", "method": "root/sessionSummaryChanged", "params": {"session": self.resource, "changes": {"status": 9, "title": "New title"}}})
        self.host.push({"jsonrpc": "2.0", "method": "action", "params": {"channel": self.chat, "action": {"type": "chat/turnStarted", "turnId": "t2", "startedAt": "2026-10-31T11:00:00.000Z", "message": {"text": "go"}}}})
        for action in ({"type": "chat/toolCallStart", "turnId": "t2", "toolCallId": "c1", "toolName": "edit", "displayName": "Edit"},
                       {"type": "chat/toolCallReady", "turnId": "t2", "toolCallId": "c1", "confirmed": "not-needed", "toolInput": json.dumps({"path": self.folder + "/DEV/x.sql", "command": "SECRET-COMMAND"})}):
            self.host.push({"jsonrpc": "2.0", "method": "action", "params": {"channel": self.chat, "action": action}})
        row = until(lambda: (lambda r: r if r.get("sub", {}).get("kind") == "tool" and r["sub"].get("text") else None)(self.row()))  # the tool, then its input
        self.assertTrue(row, self.row())
        self.assertEqual((row["chat"]["state"], row["chat"]["title"]), ("busy", "New title"))
        self.assertEqual(row["chat"]["started_at"], "2026-10-31T11:00:00.000Z")  # the page counts the run time of the turn that runs (1.6.14)
        self.assertEqual((row["sub"]["what"], row["sub"]["text"]), ("Edit", "DEV/x.sql"))
        self.assertTrue(row["sub"]["at"])
        self.assertNotIn("SECRET-COMMAND", json.dumps(row))
        for action in ({"type": "chat/toolCallComplete", "turnId": "t2", "toolCallId": "c1", "result": {"success": True}},
                       {"type": "chat/responsePart", "turnId": "t2", "part": {"kind": "markdown", "id": "m2", "content": "Finished the edit."}},
                       {"type": "chat/turnComplete", "turnId": "t2", "duration": 5}):
            self.host.push({"jsonrpc": "2.0", "method": "action", "params": {"channel": self.chat, "action": action}})
        self.host.push({"jsonrpc": "2.0", "method": "root/sessionSummaryChanged", "params": {"session": self.resource, "changes": {"status": 33}}})
        # the reply comes from the chat channel and the state from the root notice, pushed last: wait for both
        row = until(lambda: (lambda r: r if r.get("sub", {}).get("text") == "Finished the edit." and r.get("chat", {}).get("state") == "idle" else None)(self.row()))
        self.assertTrue(row, self.row())
        self.assertEqual((row["chat"]["state"], row["sub"]["kind"]), ("idle", "reply"))
        self.assertNotIn("started_at", row["chat"])  # idle: no run time

    def push_action(self, chat: str, action: Dict[str, Any]) -> None:
        self.host.push({"jsonrpc": "2.0", "method": "action", "params": {"channel": chat, "action": action}})

    def test_the_notices_of_the_chat_of_a_task_make_its_stream_file_and_the_turn_the_board_found_is_filled_in(self) -> None:
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1), self.link.status())
        self.assertTrue(until(lambda: chatstream.known(self.root, TASK).get(self.chat)), "the finished turn of the snapshot is written")
        self.push_action(self.chat, {"type": "chat/turnStarted", "turnId": "t2", "startedAt": "2026-10-31T11:00:00.000Z", "message": {"text": "go on"}})
        self.push_action(self.chat, {"type": "chat/responsePart", "turnId": "t2", "part": {"kind": "markdown", "id": "m2", "content": "Working."}})
        self.push_action(self.chat, {"type": "chat/toolCallStart", "turnId": "t2", "toolCallId": "c1", "toolName": "edit", "displayName": "Edit"})
        self.push_action(self.chat, {"type": "chat/toolCallComplete", "turnId": "t2", "toolCallId": "c1", "result": {"success": True, "content": [{"type": "text", "text": "done"}]}})
        self.push_action(self.chat, {"type": "chat/turnComplete", "turnId": "t2", "duration": 5})
        self.assertTrue(until(lambda: chatstream.known(self.root, TASK).get(self.chat) == {"t1", "t2"}), chatstream.read(self.root, TASK))
        read = chatstream.read(self.root, TASK)
        self.assertEqual([(turn["id"], turn["state"], turn["sub"]) for turn in read["turns"]], [("t1", "complete", None), ("t2", "complete", None)])
        self.assertEqual((read["turns"][1]["text"], read["turns"][1]["duration"]), ("go on", 5))
        self.assertEqual([part.get("content") or part["toolCall"]["toolName"] for part in read["turns"][1]["parts"]], ["Working.", "edit"])
        self.assertEqual(len(read["turns"][0]["parts"]), 2)  # t1 came from the snapshot of the chat
        self.assertEqual(self.link.stream_lost, 0)

    def long_turn(self, calls: int = 120) -> None:
        """A turn of `calls` tool calls and a text through the fake host: the memory keeps the last 60 parts, the stream file every one."""
        self.push_action(self.chat, {"type": "chat/turnStarted", "turnId": "t2", "startedAt": "2026-10-31T11:00:00.000Z", "message": {"text": "check it all", "origin": {"kind": "user"}}})
        for number in range(calls):
            self.push_action(self.chat, {"type": "chat/toolCallStart", "turnId": "t2", "toolCallId": f"k{number}", "toolName": "view", "displayName": "View"})
            self.push_action(self.chat, {"type": "chat/toolCallComplete", "turnId": "t2", "toolCallId": f"k{number}", "result": {"success": True, "pastTenseMessage": f"Read file {number}"}})
        self.push_action(self.chat, {"type": "chat/responsePart", "turnId": "t2", "part": {"kind": "markdown", "id": "mm", "content": "Nothing wrong."}})

    def test_live_gives_n_and_before_and_a_page_that_has_it_gets_stubs(self) -> None:
        self.link.start()
        self.assertTrue(until(lambda: self.link.live(TASK).get("items")))
        self.long_turn()
        found = until(lambda: (lambda d: d if d.get("items") and d["items"][-1]["id"] == "mm" else None)(self.link.live(TASK)))
        self.assertTrue(found, self.link.live(TASK))
        self.assertIsInstance(found["n"], int)
        self.assertEqual(found["before"]["turn"], "t2")
        self.assertGreater(found["before"]["i"], 0)
        self.assertTrue(found["more"])
        self.assertEqual(found["items"][0]["id"], "t2.me")
        self.assertEqual(len(found["items"]), 1 + 121 - found["before"]["i"])  # the person's words and every part the memory holds (121 parts: 120 calls and a text)
        stale = found["rev"].rsplit(":", 1)[0] + ":earlier"  # a rev of this chat, not its newest: the answer is built again
        again = self.link.live(TASK, stale, found["n"])  # a page that holds this state: the finished items are stubs
        self.assertFalse(any(item.get("same") for item in self.link.live(TASK, "ahp-chat:/another:1:idle:", found["n"])["items"]))  # a page that last saw another chat holds no item of this one
        self.assertEqual(sum(1 for item in again["items"] if item.get("same")), len(again["items"]))  # nothing changed since: all stubs (a text that did not change is one too)
        self.assertEqual(self.link.live(TASK, found["rev"]), {"rev": found["rev"], "same": True})  # an unchanged poll is still tiny
        self.assertEqual(self.link.live(TASK)["items"][0], found["items"][0])  # have=-1: whole

    def test_older_gives_the_parts_that_fell_out_of_memory_from_the_stream_with_their_times_and_pages_back(self) -> None:
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1), self.link.status())
        self.long_turn(120)
        self.push_action(self.chat, {"type": "chat/turnComplete", "turnId": "t2", "duration": 5})
        self.assertTrue(until(lambda: "t2" in chatstream.known(self.root, TASK).get(self.chat, set())))
        found = until(lambda: (lambda d: d if d.get("before") else None)(self.link.live(TASK)))
        before = found["before"]
        self.assertEqual(before["turn"], "t2")
        first = self.link.older(TASK, "t2", before["i"], 10)
        self.assertEqual(len(first["items"]), 10)  # the newest ten of the older ones: more is left
        self.assertEqual(first["before"], {"turn": "t2", "i": before["i"] - 10})
        self.assertEqual(first["items"][-1]["id"], f"k{before['i'] - 1}")  # the part just before the first one the live feed has
        self.assertEqual((first["items"][-1]["k"], first["items"][-1]["st"]), ("tool", "done"))
        self.assertTrue(first["items"][-1].get("t0"))  # the board saw the call begin: the time survived the file
        self.assertGreaterEqual(first["items"][-1]["t1"], first["items"][-1]["t0"])
        self.assertTrue(first["before"] is None or first["before"]["i"] < before["i"])
        ids = [item["id"] for item in first["items"]]
        rest, point = [], first["before"]
        while point:
            more = self.link.older(TASK, point["turn"], point["i"], 10)
            rest = more["items"] + rest
            point = more["before"]
        every = [item["id"] for item in rest] + ids
        self.assertEqual(every[0], "t2.me")  # the first part of the turn is among them: the person's words come with it
        self.assertEqual(every[1:], [f"k{n}" for n in range(before["i"])])  # all of them, once, in order

    def test_call_gives_the_detail_of_a_call_from_memory_and_from_the_stream_for_one_that_fell_out(self) -> None:
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1), self.link.status())
        self.long_turn(120)
        self.push_action(self.chat, {"type": "chat/turnComplete", "turnId": "t2", "duration": 5})
        self.assertTrue(until(lambda: "t2" in chatstream.known(self.root, TASK).get(self.chat, set())))
        found = until(lambda: (lambda d: d if d.get("before") else None)(self.link.live(TASK)))
        newest = found["items"][-2]["id"]  # the last call the memory holds
        self.assertEqual(newest, "k119")
        with mock.patch.object(chatstream, "read", side_effect=AssertionError("the file is read for a call the memory holds")):
            held = self.link.call(TASK, "t2", newest)
        self.assertEqual((held["id"], held["kind"], held["st"], held["name"]), ("k119", "read", "done", "View"))
        self.assertEqual(held["parts"], [])
        gone = self.link.call(TASK, "t2", "k0")  # fell out of memory: the stream file has it
        self.assertEqual((gone["id"], gone["kind"], gone["st"]), ("k0", "read", "done"))
        older = self.link.older(TASK, "t2", found["before"]["i"], 10)
        self.assertEqual(self.link.call(TASK, "t2", older["items"][0]["id"])["id"], older["items"][0]["id"])  # an item of the earlier steps can be opened too

    def usage(self, tokens: int, total: Optional[float]) -> Dict[str, Any]:
        meta: Dict[str, Any] = {"vscode.modelCall": {"sdkSessionId": SESSION}}
        if total is not None:
            meta["copilotUsage"] = {"sessionTotalNanoAiu": int(total * 1e9)}
        return {"model": "gpt-6-luna", "inputTokens": tokens - 1000, "outputTokens": 1000, "_meta": meta}

    def test_receipt_of_a_turn_in_memory_counts_its_calls_files_time_context_and_credits(self) -> None:
        self.states[self.chat]["turns"][0]["usage"] = self.usage(40000, 2.0)  # the turn before: 40 % full, 2 credits so far
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1), self.link.status())
        self.link.limits = {"gpt-6-luna": {"window": 100000}}
        self.push_action(self.chat, {"type": "chat/turnStarted", "turnId": "t2", "startedAt": "2026-10-31T11:00:00.000Z", "message": {"text": "fix it"}})
        self.push_action(self.chat, {"type": "chat/toolCallStart", "turnId": "t2", "toolCallId": "e1", "toolName": "edit", "displayName": "Edit"})
        edit = {"type": "fileEdit", "before": {"uri": "file://" + self.folder + "/src/a.py"}, "after": {"uri": "file://" + self.folder + "/src/a.py"}, "diff": {"added": 4, "removed": 1}}
        self.push_action(self.chat, {"type": "chat/toolCallComplete", "turnId": "t2", "toolCallId": "e1", "result": {"success": True, "content": [edit]}})
        self.assertEqual(self.link.receipt(TASK, "t2"), {})  # it still runs: no receipt yet
        self.push_action(self.chat, {"type": "chat/toolCallStart", "turnId": "t2", "toolCallId": "b1", "toolName": "bash", "displayName": "Bash"})
        self.push_action(self.chat, {"type": "chat/toolCallComplete", "turnId": "t2", "toolCallId": "b1", "result": {"success": True, "content": [{"type": "text", "text": "ok"}]}})
        self.push_action(self.chat, {"type": "chat/usage", "turnId": "t2", "usage": self.usage(63000, 3.85)})
        self.push_action(self.chat, {"type": "chat/turnComplete", "turnId": "t2", "duration": 192000})
        self.assertTrue(until(lambda: self.link.receipt(TASK, "t2")))
        found = self.link.receipt(TASK, "t2")
        self.assertEqual((found["turn"], found["at"], found["ms"], found["calls"]), ("t2", "2026-10-31T11:00:00.000Z", 192000, 2))
        self.assertEqual([(one["path"], one["add"], one["del"], one["calls"]) for one in found["files"]], [("src/a.py", 4, 1, ["e1"])])
        self.assertEqual(found["ctx"], {"from": 40.0, "to": 63.0})
        self.assertEqual(found["credits"], 1.85)
        with mock.patch.object(chatstream, "read", side_effect=AssertionError("a turn whole in memory is not read from the file")):
            self.assertEqual(self.link.receipt(TASK, "t2"), found)
        self.link.limits = {}
        self.assertEqual(self.link.receipt(TASK, "t2")["ctx"], {"from": 40.0, "to": 63.0})  # a turn that ended does not change: kept
        self.assertEqual(self.link.receipt(TASK, "no-such-turn"), {})
        self.assertEqual(self.link.receipt(TASK, 5), {})  # type: ignore[arg-type]
        self.assertEqual(self.link.receipt("other/task", "t2"), {})

    def test_receipt_of_a_turn_longer_than_the_memory_reads_every_call_from_the_stream(self) -> None:
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1), self.link.status())
        self.long_turn(120)
        self.push_action(self.chat, {"type": "chat/turnComplete", "turnId": "t2", "duration": 5000})
        self.assertTrue(until(lambda: "t2" in chatstream.known(self.root, TASK).get(self.chat, set())))
        found = until(lambda: self.link.receipt(TASK, "t2"))
        self.assertEqual((found["calls"], found["ms"], found["files"]), (120, 5000, []))  # all 120, though the memory holds the last 60 parts
        self.assertIsNone(found["credits"])  # no session total before and after
        self.assertIsNone(found["ctx"])  # no usage

    def test_find_looks_in_every_part_of_a_turn_also_those_the_memory_let_go_of(self) -> None:
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1), self.link.status())
        self.long_turn(120)  # the turn runs: the memory holds its last 60 parts, the file the ones that ended
        found = until(lambda: (lambda d: d if len({hit["id"] for hit in d["hits"]}) == 11 else None)(self.link.find(TASK, "t2", "FILE 3")))
        self.assertTrue(found, self.link.find(TASK, "t2", "FILE 3"))
        self.assertEqual([hit["id"] for hit in found["hits"]][:1], ["k3"])  # k3 is no longer in memory: read from the file
        self.assertEqual({hit["id"] for hit in found["hits"]}, {"k3"} | {f"k3{n}" for n in range(10)})
        self.assertEqual((found["turn"], found["more"]), ("t2", False))
        self.assertEqual(until(lambda: [hit["id"] for hit in self.link.find(TASK, "t2", "nothing wrong")["hits"]]), ["mm"])  # the newest part, in memory
        self.assertEqual(self.link.find(TASK, "t2", "  ")["hits"], [])
        self.assertEqual(self.link.find(TASK, "no-such-turn", "file")["hits"], [])
        self.assertEqual(self.link.find(TASK, 5, "file")["hits"], [])  # type: ignore[arg-type]
        with mock.patch.object(chatstream, "read", side_effect=OSError("gone")):
            self.assertEqual(self.link.find(TASK, "t2", "file 3")["hits"], [])

    def test_counts_are_of_the_steps_before_a_place_the_page_has_not_loaded(self) -> None:
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1), self.link.status())
        self.long_turn(120)
        self.assertTrue(until(lambda: len([part for turn in chatstream.read(self.root, TASK, self.chat)["turns"] if turn["id"] == "t2" for part in turn["parts"]]) >= 100))
        live = until(lambda: (lambda d: d if d.get("before") else None)(self.link.live(TASK)))
        before = live["before"]["i"]
        counts = self.link.counts(TASK, "t2", before)
        self.assertEqual((counts["turn"], counts["before"], counts["all"], counts["fail"], counts["change"], counts["run"], counts["wait"]), ("t2", before, before, 0, 0, 0, 0))  # reads, one per part
        self.assertEqual(self.link.counts(TASK, "t2", 0)["all"], 0)
        self.assertEqual(self.link.counts(TASK, "no-such-turn", before)["all"], 0)
        with mock.patch.object(chatstream, "read", side_effect=OSError("gone")):
            self.assertEqual(self.link.counts(TASK, "t2", before)["all"], 0)

    def test_call_of_something_not_there_is_nothing_and_never_raises(self) -> None:
        self.assertEqual(self.link.call(TASK, "t1", "c1"), {})  # not connected: no binding
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1), self.link.status())
        self.assertTrue(until(lambda: chatstream.known(self.root, TASK).get(self.chat)))
        self.assertEqual(self.link.call(TASK, "t1", "no-such-call"), {})
        self.assertEqual(self.link.call(TASK, "no-such-turn", "c1"), {})
        self.assertEqual(self.link.call("not-a-task", "t1", "c1"), {})
        self.assertEqual(self.link.call(TASK, 7, "c1"), {})  # type: ignore[arg-type]
        self.assertEqual(self.link.call(TASK, "t1", ""), {})
        with mock.patch.object(chatstream, "read", side_effect=OSError("gone")):
            self.assertEqual(self.link.call(TASK, "t1", "no-such-call"), {})

    def test_older_of_something_the_stream_does_not_hold_is_nothing_and_never_raises(self) -> None:
        nothing = {"items": [], "before": None}
        self.assertEqual(self.link.older(TASK, "t1", 5), nothing)  # not connected: no binding
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1), self.link.status())
        self.assertTrue(until(lambda: chatstream.known(self.root, TASK).get(self.chat)))
        self.assertEqual(self.link.older(TASK, "no-such-turn", 5), nothing)
        self.assertEqual(self.link.older("not-a-task", "t1", 5), nothing)
        self.assertEqual(self.link.older(TASK, "t1", 0), nothing)  # nothing before the first part
        self.assertEqual(self.link.older(TASK, 7, "x"), nothing)  # type: ignore[arg-type]
        with mock.patch.object(chatstream, "read", side_effect=OSError("gone")):
            self.assertEqual(self.link.older(TASK, "t1", 5), nothing)

    def test_the_notices_of_a_chat_of_no_task_write_nothing(self) -> None:
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1), self.link.status())
        self.assertTrue(until(lambda: chatstream.known(self.root, TASK).get(self.chat)))
        other = "ahp-chat:/not-a-task"
        with self.link.lock:
            self.link.chats[other] = {"state": {"turns": [], "activeTurn": None}, "tool_at": ""}
        self.push_action(other, {"type": "chat/turnStarted", "turnId": "o1", "startedAt": "2026-10-31T11:00:00.000Z", "message": {"text": "not ours"}})
        self.push_action(other, {"type": "chat/turnComplete", "turnId": "o1", "duration": 1})
        self.push_action(self.chat, {"type": "chat/turnStarted", "turnId": "t2", "startedAt": "2026-10-31T11:00:00.000Z", "message": {"text": "ours"}})  # pushed after: when it is on disk the others were handled
        self.push_action(self.chat, {"type": "chat/turnComplete", "turnId": "t2", "duration": 1})
        self.assertTrue(until(lambda: "t2" in chatstream.known(self.root, TASK).get(self.chat, set())))
        self.assertEqual({turn["chat"] for turn in chatstream.read(self.root, TASK)["turns"]}, {self.chat})
        self.assertNotIn("not ours", chatstream.stream_file(self.root, TASK).read_text(encoding="utf-8"))

    def test_a_fault_in_the_stream_never_stops_the_chat(self) -> None:
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1), self.link.status())
        with mock.patch.object(chatstream, "take", side_effect=RuntimeError("broken")):
            self.push_action(self.chat, {"type": "chat/turnStarted", "turnId": "t2", "startedAt": "2026-10-31T11:00:00.000Z", "message": {"text": "go on"}})
            self.assertTrue(until(lambda: (((self.link.chats.get(self.chat) or {}).get("state") or {}).get("activeTurn") or {}).get("id") == "t2"), "the chat moved on")
            self.assertTrue(until(lambda: self.link.stream_lost >= 1))

    def test_a_board_that_does_not_persist_writes_no_stream(self) -> None:
        self.link.persist = False
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1), self.link.status())
        self.push_action(self.chat, {"type": "chat/turnStarted", "turnId": "t2", "startedAt": "2026-10-31T11:00:00.000Z", "message": {"text": "go"}})
        self.push_action(self.chat, {"type": "chat/turnComplete", "turnId": "t2", "duration": 1})
        self.assertTrue(until(lambda: not self.row()["chat"].get("started_at") and self.row()["chat"].get("state") == "idle"))
        time.sleep(0.2)
        self.assertFalse(chatstream.stream_file(self.root, TASK).exists())

    def test_a_turn_of_a_subagent_chat_lands_in_the_file_of_the_parent_task_with_its_origin(self) -> None:
        sub_chat = self.chat + "/subagent/call-9"
        main = chat_state(SESSION)
        main["activeTurn"] = {"id": "t2", "message": {"text": "review it", "origin": {"kind": "user"}}, "usage": main["turns"][0]["usage"],
                              "responseParts": [{"kind": "toolCall", "toolCall": {"toolCallId": "call-9", "toolName": "runSubagent", "displayName": "Run subagent", "status": "running"}}]}
        self.states[self.chat] = main
        self.states[sub_chat] = {"status": 8, "turns": [], "activeTurn": {"id": "s1", "startedAt": "2026-10-31T11:00:00.000Z", "message": {"text": "check", "origin": {"kind": "tool"}}, "responseParts": [
            {"kind": "toolCall", "toolCall": {"toolCallId": "r1", "toolName": "read_file", "status": "completed", "toolInput": json.dumps({"path": "PLAN.md"})}},
            {"kind": "markdown", "id": "m1", "content": "The plan is fine."}]}}
        self.states[self.resource] = {"chats": [{"resource": self.chat}, {"resource": sub_chat, "title": "reviewer", "interactivity": "read-only", "origin": {"kind": "tool", "chat": self.chat, "toolCallId": "call-9"}}]}
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1), self.link.status())
        self.assertTrue(until(lambda: sub_chat in self.link.chats))
        self.push_action(sub_chat, {"type": "chat/turnComplete", "turnId": "s1", "duration": 5})
        self.assertTrue(until(lambda: "s1" in chatstream.known(self.root, TASK).get(sub_chat, set())), chatstream.read(self.root, TASK))
        turn = chatstream.read(self.root, TASK, sub_chat)["turns"][0]
        self.assertEqual((turn["id"], turn["text"], turn["state"], turn["sub"]), ("s1", "check", "complete", {"parent": self.chat, "call": "call-9"}))
        self.assertEqual([part.get("content") or part["toolCall"]["toolName"] for part in turn["parts"]], ["read_file", "The plan is fine."])
        self.assertEqual([item["id"] for item in chatstream.read(self.root, TASK, self.chat)["turns"] if item["sub"]], [])  # the main chat's turns carry no `sub`

    def test_every_chat_that_runs_or_waits_is_known_whatever_its_folder_provider_or_task(self) -> None:
        """Retest N2: VS Code asks "a chat is still running, quit anyway?" (`veto.chat`) for any chat of any window, not only the chat of a task. A restart names them first."""
        def change(session: str, status: int) -> None:
            self.host.push({"jsonrpc": "2.0", "method": "root/sessionSummaryChanged", "params": {"session": session, "changes": {"status": status}}})

        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1))
        self.assertEqual(self.link.running_chats(), [])  # all three are idle
        change("ahp-session:/elsewhere", 9)  # another folder, running
        change("claude:/zzz", 56)  # another provider, waits for the person
        change(self.resource, 9)  # the chat of the task, running
        self.assertTrue(until(lambda: len(self.link.running_chats()) == 3), self.link.running_chats())
        found = {chat["title"] + ":" + chat["state"] + ":" + chat["task"] for chat in self.link.running_chats()}
        self.assertEqual(found, {"A chat:busy:", "A chat:input:", f"A chat:busy:{TASK}"})
        change("ahp-session:/elsewhere", 33)  # finished
        self.host.push({"jsonrpc": "2.0", "method": "root/sessionRemoved", "params": {"session": "claude:/zzz"}})
        self.assertTrue(until(lambda: len(self.link.running_chats()) == 1), self.link.running_chats())
        self.assertEqual(self.link.running_chats()[0]["task"], TASK)

    def test_a_link_that_is_not_up_knows_no_running_chat(self) -> None:
        self.link.everywhere = {"ahp-session:/x": {"title": "t", "status": 9}}
        self.assertEqual(self.link.running_chats(), [])  # an old answer is not a word about a VS Code that may be gone

    def test_a_session_added_later_is_found_and_a_removed_one_is_forgotten(self) -> None:
        self.items.clear()
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["unbound"] == 1))
        self.items.append(summary(self.resource, self.chat, self.folder))
        self.host.push({"jsonrpc": "2.0", "method": "root/sessionAdded", "params": {"summary": self.items[0]}})
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1), self.link.status())
        self.host.push({"jsonrpc": "2.0", "method": "root/sessionRemoved", "params": {"session": self.resource}})
        self.assertTrue(until(lambda: self.link.status()["bound"] == 0), self.link.status())

    def test_the_token_is_in_no_output_of_the_link_the_page_or_the_task_state(self) -> None:
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1))
        everything = json.dumps([self.link.status(), self.row(), self.link.chat_of(TASK), self.data()]) + repr(self.link.__dict__.get("_opener", ""))
        for part in (self.root / ".harness" / "runtime").rglob("*"):
            if part.is_file():
                everything += part.read_text(encoding="utf-8", errors="replace")
        self.assertNotIn(TOKEN, everything)
        self.assertNotIn("tkn", everything)

    def test_a_link_made_not_to_write_leaves_the_task_state_alone(self) -> None:
        self.link = vslink.VsLink(self.root, opener=self.open_host, persist=False, turn=0.05)
        self.addCleanup(self.link.stop)
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1))
        self.assertNotIn("chat", self.data())


class ModelsPaceTests(LinkCase):
    """1.9.x: the models are read every MODELS_EVERY only while a reader asked lately, else every MODELS_IDLE (the loop's clock is driven here)."""

    def run_loop(self, seconds: float, readers: Dict[float, str] = {}) -> List[float]:
        now = [1000.0]
        reads: List[float] = []
        fired = set()
        link = self.link
        link.models_wanted_at = -1e9

        class Fake:
            def next_notice(self, wait: float) -> None:
                now[0] += 1.0
                if now[0] - 1000.0 >= seconds:
                    link.stop_flag.set()
                for at, name in readers.items():
                    if at not in fired and now[0] - 1000.0 >= at:
                        fired.add(at)
                        getattr(link, name)()
                return None

            def reading(self) -> bool:
                return True

        link.listed_at = now[0]  # the first list and read were just made
        with mock.patch.object(vslink.time, "monotonic", lambda: now[0]), \
                mock.patch.object(link, "_models", lambda _l: reads.append(now[0] - 1000.0)), \
                mock.patch.object(link, "_list"), mock.patch.object(link, "_look"), mock.patch.object(link, "_autorun"), \
                mock.patch.object(link, "_starts"), mock.patch.object(link, "_follow"), mock.patch.object(link, "_login_done"):
            link.stop_flag.clear()
            link._background(Fake(), False)  # 1.9.x: with a reader the loop waits on the quick lane, not on `next_notice`; the clock of this test is driven by `next_notice`
        return reads

    def test_with_no_reader_there_is_no_read_for_a_minute_after_the_first(self) -> None:
        reads = self.run_loop(60.0)
        self.assertEqual(reads, [])  # the first read is made by `_serve`, not by the loop

    def test_with_no_reader_the_next_read_comes_after_the_idle_time(self) -> None:
        reads = self.run_loop(250.0)
        self.assertEqual(int(reads[0]), int(vslink.MODELS_IDLE))  # (a later one at 180 s is the whole new list, as before)

    def test_a_reader_called_brings_the_reads_back_every_fifteen_seconds(self) -> None:
        for name in ("model_list", "model_table", "copilot"):
            reads = self.run_loop(60.0, {1.0: name})
            self.assertEqual(reads, [15.0, 30.0, 45.0, 60.0], name)

    def test_the_status_reader_the_page_polls_does_not_count(self) -> None:
        self.assertEqual(self.run_loop(60.0, {1.0: "status"}), [])

    def test_the_quick_reads_after_a_token_are_unchanged(self) -> None:
        self.link.models_quick_until = 1000.0 + 10.0
        reads = self.run_loop(20.0)
        self.assertEqual(reads[:4], [2.0, 4.0, 6.0, 8.0])  # until the quick time is over (10 s)


    def test_no_page_looking_the_models_are_not_read_again_but_the_first_read_is_always_made(self) -> None:
        """1.9.x (the hub core): the list serves what a page shows, so it is read again only while a page looks; `looking` is set by the board."""
        asked: List[str] = []

        class Host:
            def subscribe(self, resource: str) -> Any:
                asked.append(resource)
                raise ahp.AhpError("no")

        link = self.link
        link.looking = lambda: False
        self.assertIs(link._models(Host()), True)  # nothing was read yet: it is read, whoever looks
        self.assertEqual(asked, ["ahp-root:/"])
        link.models_read = True
        self.assertIs(link._models(Host()), False)
        self.assertEqual(asked, ["ahp-root:/"])  # not asked again
        link.looking = lambda: True
        self.assertIs(link._models(Host()), True)
        self.assertEqual(len(asked), 2)

    def test_a_read_that_was_not_made_is_tried_at_the_next_turn_not_after_the_idle_time(self) -> None:
        link = self.link
        tries: List[float] = []
        link.models_wanted_at = 1000.0
        now = [1000.0]
        front = [False]

        class Fake:
            def next_notice(self, wait: float) -> None:
                now[0] += 1.0
                if now[0] - 1000.0 >= 40:
                    link.stop_flag.set()
                if now[0] - 1000.0 >= 30:
                    front[0] = True
                return None

            def reading(self) -> bool:
                return True

        def models(_link: Any) -> bool:
            tries.append(now[0] - 1000.0)
            return front[0]

        link.listed_at = now[0]
        with mock.patch.object(vslink.time, "monotonic", lambda: now[0]), mock.patch.object(link, "_models", models), \
                mock.patch.object(link, "_list"), mock.patch.object(link, "_look"), mock.patch.object(link, "_autorun"), \
                mock.patch.object(link, "_starts"), mock.patch.object(link, "_follow"), mock.patch.object(link, "_login_done"):
            link.stop_flag.clear()
            link._background(Fake(), False)  # 1.9.x: with a reader the loop waits on the quick lane, not on `next_notice`; the clock of this test is driven by `next_notice`
        self.assertEqual(tries[0], 15.0)  # due after the wanted pace
        self.assertEqual(tries[1:3], [16.0, 17.0])  # not read: the next turn asks again
        self.assertEqual(tries[-1], 30.0)  # a page looks again: read at once (and not again before the next 15 s)


class NotReadyTests(LinkCase):
    def test_no_endpoint_means_not_ready_with_a_reason_and_a_try_again_that_then_works(self) -> None:
        state = {"fail": True}
        real = self.open_host

        def opener() -> ahp.Connection:
            if state["fail"]:
                raise ahp.NotReady("none")
            return real()

        self.link = vslink.VsLink(self.root, opener=opener, turn=0.05, backoff=ahp.Backoff(0.05, 0.1))
        self.addCleanup(self.link.stop)
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["why"] == "none"))
        self.assertEqual(self.link.status(), {"ready": False, "bound": 0, "unbound": 0, "why": "none"})
        self.assertEqual(self.row()["chat"], {"bound": False, "why": "none"})  # the row says why; nothing raised
        state["fail"] = False
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1), self.link.status())

    def test_a_host_that_hangs_up_is_ready_again_after_the_wait(self) -> None:
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1))
        self.host.server.close()
        self.assertTrue(until(lambda: not self.link.status()["ready"]))
        self.assertEqual(self.link.status()["why"] in ("lost", "error", "starting", "none"), True)

    def test_a_link_that_is_switched_off_has_no_thread_and_says_so(self) -> None:
        link = vslink.VsLink(self.root, enabled=False)
        link.start()
        self.assertIsNone(link.thread)
        self.assertEqual(link.status(), {"ready": False, "bound": 0, "unbound": 0, "why": "off"})

    def test_with_the_command_missing_the_link_waits_long_and_asks_nothing(self) -> None:
        def opener() -> ahp.Connection:
            raise ahp.NotReady("no-cli")

        link = vslink.VsLink(self.root, opener=opener, turn=0.05)
        self.addCleanup(link.stop)
        link.start()
        self.assertTrue(until(lambda: link.status()["why"] == "no-cli"))

class BoardCase(ServeCase):
    """The board server with a link to a fake host."""

    def make_link(self) -> Any:
        self.items = [summary("ahp-session:/abc", "ahp-chat:/abc", str(self.root).replace("\\", "/"))]
        self.host = FakeHost({"initialize": {}, "listSessions": lambda _p: {"items": self.items}, "subscribe": lambda p: {"snapshot": {"state": chat_state(SESSION)}}, "unsubscribe": None})
        self.addCleanup(self.host.close)

        def opener() -> ahp.Connection:
            link = ahp.Connection(self.host.transport(), TOKEN)
            link.upgrade()
            link.hello()
            return link

        self.vs = vslink.VsLink(self.root, opener=opener, turn=0.05)
        return self.vs


class BoardLinkTests(BoardCase):
    def test_status_and_the_rows_say_whether_vscode_is_linked(self) -> None:
        self.assertTrue(until(lambda: self.request("POST", "/api/status", {})[1]["vscode"]["bound"] == 1))
        status = self.request("POST", "/api/status", {})[1]
        self.assertEqual(status["vscode"], {"ready": True, "bound": 1, "unbound": 0, "why": "ok"})
        data = self.request("POST", "/api/board", {})[1]
        row = next(item for item in data["rows"] if item["name"] == "job1")
        self.assertEqual((row["chat"]["bound"], row["sub"]["text"]), (True, "All done."))
        self.assertEqual(data["vscode"]["ready"], True)
        self.assertIn('"vscode"', self.request("GET", "/")[1]["text"])
        self.assertNotIn(TOKEN, json.dumps(data) + json.dumps(status) + self.request("GET", "/")[1]["text"])

    def test_the_task_page_gets_the_chat_the_recent_reply_and_the_state(self) -> None:
        self.assertTrue(until(lambda: self.request("POST", "/api/status", {})[1]["vscode"]["bound"] == 1))
        desk = until(lambda: (lambda d: d if d["chat"].get("model") else None)(self.request("POST", "/api/desk", {"task": "job1"})[1]["desk"]))  # the model list is read just after the first look
        self.assertTrue(desk)
        self.assertEqual((desk["chat"]["bound"], desk["chat"]["state"], desk["chat"]["model"]), (True, "idle", "gpt-6-luna"))
        self.assertEqual(desk["sub"]["text"], "All done.")
        self.assertEqual(desk["recent"], "All done.\nMore text.")

class NoVsCodeTests(ServeCase):
    """The default link in the tests has no `code`: the board is what it was."""

    def test_the_board_answers_with_no_error_and_says_vscode_is_off(self) -> None:
        status = self.request("POST", "/api/status", {})[1]
        self.assertEqual(status["vscode"], {"ready": False, "bound": 0, "unbound": 0, "why": "off"})
        data = self.request("POST", "/api/board", {})[1]
        row = next(item for item in data["rows"] if item["name"] == "job1")
        self.assertEqual(row["chat"], {"bound": False, "why": "off"})

    def test_a_task_with_a_hook_log_shows_its_last_tool_call_under_its_name(self) -> None:
        log = self.root / ".harness" / "runtime" / "logs" / "vscode" / f"{SESSION}.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(json.dumps({"event": "PostToolUse", "tool_name": "edit", "at": "2026-10-31T01:02:00+00:00"}) + "\n", encoding="utf-8")
        row = next(item for item in self.request("POST", "/api/board", {})[1]["rows"] if item["name"] == "job1")
        self.assertEqual(row["sub"], {"at": "2026-10-31T01:02:00+00:00", "what": "edit", "text": "", "kind": "hook"})


class PaceTests(unittest.TestCase):
    """1.8.15: the waits of the link are the base times the pace factor, read when used."""

    def test_job_wait_follows_the_factor(self) -> None:
        from core import pace
        link = vslink.VsLink.__new__(vslink.VsLink) if hasattr(vslink, "VsLink") else None
        if link is None:
            self.skipTest("no link class")
        waits: List[float] = []

        class Done:
            def wait(self, timeout: float) -> bool:
                waits.append(timeout)
                return True

        class StubJob:
            def __init__(self, *args: Any) -> None:
                self.done = Done()
                self.error = None
                self.result = {}

        link.check = lambda task, kind: ""  # type: ignore[method-assign]
        link.jobs = mock.Mock()
        link.wake = mock.Mock()
        for factor in (1.0, 5.0):
            with mock.patch.object(pace, "factor", return_value=factor), mock.patch.object(vslink, "Job", StubJob):
                link.dispatch("send", "t", "x")
        self.assertEqual(waits, [vslink.JOB_WAIT, vslink.JOB_WAIT * 5])

    def test_scaled_values_are_made_at_use_not_at_import(self) -> None:
        from core import pace
        with mock.patch.object(pace, "factor", return_value=5.0):
            self.assertEqual(pace.scaled(vslink.GATE_WAIT), vslink.GATE_WAIT * 5)
            self.assertEqual(pace.scaled(vslink.UNDO_WAIT), vslink.UNDO_WAIT * 5)


if __name__ == "__main__":
    unittest.main()


class BusyHostTests(LinkCase):
    """1.7.45: on a busy computer one answer of VS Code that does not come is not a lost VS Code, and a row keeps its chat while the connection comes back."""

    def test_a_list_the_host_did_not_answer_keeps_the_connection_until_three_in_a_row(self) -> None:
        fails = {"left": 0}

        def listing(_params: Dict[str, Any]) -> Dict[str, Any]:
            if fails["left"]:
                fails["left"] -= 1
                raise ahp.AhpError("listSessions: no answer in 20 s")
            return {"items": self.items}

        self.host.answers["listSessions"] = listing
        with mock.patch.object(vslink, "RELIST_EVERY", 0.2), mock.patch.object(vslink, "SLOW_RETRY", 0.1):
            self.link.start()
            self.assertTrue(until(lambda: self.link.status()["bound"] == 1), self.link.status())
            fails["left"] = vslink.SLOW_LIMIT - 1
            self.assertTrue(until(lambda: fails["left"] == 0))
            self.assertTrue(until(lambda: self.link.slow == 0))  # the next list was answered
            self.assertEqual((self.link.drops(), self.opened), (0, 1))  # two slow answers: the same connection
            fails["left"] = vslink.SLOW_LIMIT
            self.assertTrue(until(lambda: self.link.drops() == 1), self.link.drops())  # three in a row: given up, and opened again

    def test_a_row_keeps_its_chat_for_a_while_after_the_connection_went_away(self) -> None:
        self.link.start()
        self.assertTrue(until(lambda: self.row()["chat"].get("state") == "idle"), self.row())
        self.host.close()
        self.assertTrue(until(lambda: not self.link.status()["ready"]))
        kept = self.row()["chat"]
        self.assertEqual((kept["bound"], kept["state"], kept.get("kept")), (True, "idle", True))
        self.assertEqual(self.link.live(TASK, "rev-1"), {"rev": "rev-1", "same": True})  # the Live tab keeps what it shows
        with mock.patch.object(vslink, "KEEP_SHOWN", 0.0):
            self.assertFalse(self.row()["chat"]["bound"])  # and after a while it says the link is lost, as before


class QuietLookTests(LinkCase):
    """1.9.x (step 36): the board's own loops ask the file system for nothing while nothing changed."""

    def ready_host(self) -> Any:
        """The board's own host as `ready`, started with the settings of now."""
        host = self.link.own_host()
        host.state = "ready"
        host.given = host._mark(dict(host.extra() or {}), host._held())
        return host

    def test_a_second_look_at_the_host_settings_asks_the_files_a_few_times_not_hundreds(self) -> None:
        host = self.ready_host()
        with counting_stats() as first:
            self.assertFalse(self.link.host_stale())
        with counting_stats() as second:
            self.assertFalse(self.link.host_stale())
        self.assertFalse(host.stale())  # the answer with nothing kept is the same
        self.assertLessEqual(len(second), 25, second)  # a fixed number of looks (the signature), whatever the settings hold; the first look worked the mark out as before
        self.assertLess(len(second), len(first))

    def test_a_changed_settings_file_is_seen_at_the_next_look(self) -> None:
        self.ready_host()
        self.assertFalse(self.link.host_stale())
        self.assertFalse(self.link.host_stale())
        tools = self.root / "tools-here"
        tools.mkdir()
        conn_core.write_env(self.root, {"HARNESS_TOOL_PATH": str(tools)})  # a tool folder in Local: the host holds the PATH it started with
        self.assertTrue(self.link.host_stale())
        host = self.link.own_host()
        host.given = host._mark(dict(host.extra() or {}), host._held())  # the host started again with it
        self.assertFalse(self.link.host_stale())
        conn_core.write_env(self.root, {"HARNESS_TOOL_PATH": None})
        self.assertTrue(self.link.host_stale())

    def test_a_policy_file_that_comes_into_being_is_seen(self) -> None:
        from modules.task import hostmemo

        memo = hostmemo.Memo(self.root)
        calls: List[int] = []
        self.assertEqual(memo.get(lambda: calls.append(1) or "a"), "a")
        self.assertEqual(memo.get(lambda: calls.append(1) or "b"), "a", "nothing moved: the kept mark")
        (self.root / ".harness" / "policies" / "target.override.json").write_text("{}", encoding="utf-8")
        self.assertEqual(memo.get(lambda: calls.append(1) or "c"), "c")
        self.assertEqual(len(calls), 2)

    def test_a_kept_mark_ends_with_its_age_and_a_signature_that_cannot_be_read_keeps_nothing(self) -> None:
        from modules.task import hostmemo

        now = [0.0]
        memo = hostmemo.Memo(self.root, clock=lambda: now[0], max_age=60.0)
        answers = iter("abcdef")
        self.assertEqual(memo.get(lambda: next(answers)), "a")
        now[0] = 59.0
        self.assertEqual(memo.get(lambda: next(answers)), "a")
        now[0] = 61.0
        self.assertEqual(memo.get(lambda: next(answers)), "b", "old: worked out again")
        with mock.patch.object(hostmemo, "stamp", side_effect=PermissionError("no")):
            self.assertEqual(memo.get(lambda: next(answers)), "c")
            self.assertEqual(memo.get(lambda: next(answers)), "d", "no signature: nothing is kept")

    def test_a_yes_of_the_kept_mark_is_checked_against_the_files(self) -> None:
        host = self.ready_host()
        self.assertFalse(self.link.host_stale())
        with mock.patch.object(host, "stale", side_effect=[True, False]):
            self.assertFalse(self.link.host_stale(), "the kept mark said stale, the files as they are say the host is current")

    def test_the_full_check_of_a_stale_host_is_made_once_a_minute(self) -> None:
        """1.9.6 (D11): the first check says stale at every look of the sweep; the one that reads the files of Local's settings is kept for STALE_RECHECK seconds."""
        host = self.ready_host()
        host.given = "an older mark"  # stale for the kept mark, and for the files
        calls: List[int] = []
        real = host.stale

        def counted(kept: Any = None) -> bool:
            if kept is None:
                calls.append(1)
            return real(kept)

        clock = [1000.0]
        with mock.patch.object(host, "stale", side_effect=counted), mock.patch.object(vslink.time, "monotonic", side_effect=lambda: clock[0]):
            self.assertTrue(self.link.host_stale())
            for _ in range(10):
                clock[0] += 5.0
                self.assertTrue(self.link.host_stale())
            self.assertEqual(len(calls), 1, "ten looks in 50 seconds: one full check")
            clock[0] += 20.0
            self.assertTrue(self.link.host_stale())
            self.assertEqual(len(calls), 2, "a minute later: again")
            self.link.host_outdate()
            self.assertIsNone(self.link.stale_checked, "a host that was told it is out of date is checked at once")
            self.link.restart_host()
            self.assertIsNone(self.link.stale_checked)

    def test_the_look_at_the_tasks_reads_only_the_open_ones_the_board_names(self) -> None:
        self.link.open_hint = lambda: []
        with counting_stats() as seen:
            self.assertEqual(self.link._entries(hinted=True), [])
        self.assertEqual(seen, [], "no open task in the snapshot: no file is looked at")
        self.link.open_hint = lambda: [TASK]
        self.assertEqual([item["task"] for item in self.link._entries(hinted=True)], [TASK], "a change in the snapshot is seen at the next look")
        self.link.open_hint = lambda: None  # no hub yet
        self.assertEqual([item["task"] for item in self.link._entries(hinted=True)], [TASK], "listed as before")
        self.link.open_hint = lambda: 1 / 0
        self.assertEqual([item["task"] for item in self.link._entries(hinted=True)], [TASK], "a hint that fails is no hint")
        self.link.open_hint = lambda: []
        self.assertEqual([item["task"] for item in self.link._entries()], [TASK], "a question about one task lists the folders: a task the snapshot does not hold yet is there")

    def view(self, mark: Any = 1, session: str = SESSION, name: str = "job1") -> Callable[[], List[Dict[str, Any]]]:
        return lambda: [{"task": TASK, "name": name, "session_id": session, "mark": mark}]

    def test_with_the_hubs_rows_a_task_file_is_read_only_when_its_mark_moved(self) -> None:
        marks = [1]
        self.link.open_view = lambda: [{"task": TASK, "name": "job1", "session_id": SESSION, "mark": marks[0]}]
        with mock.patch.object(tasks, "read", wraps=tasks.read) as first:
            found = self.link._entries(hinted=True)
        self.assertEqual([(item["task"], item["name"], item["session_id"]) for item in found], [(TASK, "job1", SESSION)])
        self.assertEqual(len(first.call_args_list), 1, "the first look reads the file")
        with mock.patch.object(tasks, "read", wraps=tasks.read) as second:
            again = self.link._entries(hinted=True)
        self.assertEqual(second.call_args_list, [], "the mark did not move: no file is looked at")
        self.assertEqual(again, found)
        again[0]["chat"] = {"session": "changed"}  # a caller (`_adopt`) changes its entry: the memory is not touched
        self.assertNotEqual(self.link._entries(hinted=True)[0].get("chat"), {"session": "changed"})
        marks[0] = 2
        with mock.patch.object(tasks, "read", wraps=tasks.read) as third:
            self.link._entries(hinted=True)
        self.assertEqual(len(third.call_args_list), 1, "the mark moved: the file is read again")

    def test_the_autorun_step_reads_no_file_of_a_task_that_is_not_in_autorun(self) -> None:
        """The patrol of 2026-12-07: 193 of 403 file looks a minute were this step asking each bound task whether its autorun is on. The switch is told: the mark moves, the entry is read again."""
        marks = [1]
        self.link.open_view = lambda: [{"task": TASK, "name": "job1", "session_id": SESSION, "mark": marks[0]}]
        self.link.bound = {TASK: {"chat": "c", "session": "s"}}

        def step() -> int:
            self.link.relay_at = -1e9
            with mock.patch.object(tasks, "read", wraps=tasks.read) as read:
                self.link._autorun(None)
            return len(read.call_args_list)

        with mock.patch.object(self.link, "_subscribe"), mock.patch.object(self.link, "_scan"), mock.patch.object(chatlink, "decide", side_effect=lambda entries, *more: {e["task"]: ({"chat": "c", "session": "s"}, "") for e in entries}):
            self.link._look(None)
            self.assertEqual((self.link.running, step()), (frozenset(), 0))
            with task_ops.locked(self.root, TASK) as data:
                data["autorun"] = {"state": "on"}
            marks[0] = 2  # what the notice of that write does in the hub
            self.link._look(None)
            self.assertEqual((self.link.running, step()), (frozenset({TASK}), 1))
            with task_ops.locked(self.root, TASK) as data:
                data["autorun"] = {"state": "off"}
            marks[0] = 3
            self.link._look(None)
            self.assertEqual((self.link.running, step()), (frozenset(), 0))

    def test_a_change_of_the_file_is_seen_when_the_mark_moves_and_a_closed_task_goes(self) -> None:
        marks = [1]
        self.link.open_view = lambda: [{"task": TASK, "name": "job1", "session_id": SESSION, "mark": marks[0]}]
        self.assertEqual(self.link._entries(hinted=True)[0]["chat"], None)
        with task_ops.locked(self.root, TASK) as data:
            data["chat"] = {"session": "ahp-session:/abc", "chat": "ahp-chat:/abc", "how": "board"}
        self.assertEqual(self.link._entries(hinted=True)[0]["chat"], None, "no signal yet: the last read stands (the hub's slow look is the net)")
        marks[0] = 2
        self.assertEqual(self.link._entries(hinted=True)[0]["chat"]["how"], "board")
        with task_ops.locked(self.root, TASK) as data:
            data["status"] = "done"
        marks[0] = 3
        self.assertEqual(self.link._entries(hinted=True), [])

    def test_a_session_id_that_is_not_the_one_of_the_read_makes_it_read_again(self) -> None:
        self.link.open_view = self.view(1, SESSION)
        self.link._entries(hinted=True)
        self.link.open_view = self.view(1, "another-session")
        self.assertEqual(self.link._entries(hinted=True)[0]["session_id"], SESSION, "the file says what it says; the row's id only decides whether the read is used")

    def test_held_is_asked_only_of_tasks_that_share_a_session(self) -> None:
        self.link.open_view = self.view(1)
        with mock.patch.object(tasklife, "held", return_value=True) as asked:
            self.assertFalse(self.link._entries(hinted=True)[0]["held"])
            asked.assert_not_called()
            self.link.open_view = lambda: [{"task": TASK, "name": "job1", "session_id": SESSION, "mark": 1}, {"task": TASK + "-b", "name": "b", "session_id": SESSION, "mark": 1}]
            self.link._entries(hinted=True)  # the second task has no file: it is left out; the first still shares the id with a row
            asked.assert_called()

    def test_no_view_or_a_view_that_fails_reads_the_files_as_before(self) -> None:
        self.link.open_view = lambda: None
        self.assertEqual([item["task"] for item in self.link._entries(hinted=True)], [TASK])
        self.link.open_view = lambda: 1 / 0
        self.assertEqual([item["task"] for item in self.link._entries(hinted=True)], [TASK])

    def test_a_binding_the_look_wrote_is_told_to_the_board_and_the_read_is_forgotten(self) -> None:
        told: List[str] = []
        self.link.on_written = told.append
        self.link.open_view = self.view(1)
        self.link._entries(hinted=True)
        with mock.patch.object(chatlink, "keep", return_value=True):
            self.link.forget_entry(TASK)
            self.link._written(TASK)
        self.assertEqual(told, [TASK])
        with mock.patch.object(tasks, "read", wraps=tasks.read) as seen:
            self.link._entries(hinted=True)
        self.assertEqual(len(seen.call_args_list), 1, "read again after the write")
        self.link.on_written = lambda _task: 1 / 0
        self.link._written(TASK)  # never raises into the look
