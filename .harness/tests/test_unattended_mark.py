"""How the mark of an unattended run reaches its Copilot session (event-driven, step 4b): `Board.create`, the start file, the CLI way before the first message, `task new`, a chat that waits at the
host, and the Stop of a turn that made no task. What the gate does with the mark is `test_unattended.py`."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Tuple
from unittest import mock

import support  # noqa: F401 - HARNESS_VSCODE_CLI=off, HARNESS_COPILOT_CLI=off
from support import payload, pre_tool, subagent_start, use_packs
from taskcase import SESSION, TASK, TaskCase

from core import ahp, messages, tasks, toolpacks, unattended
from modules.gate import commands
from modules.task import boardserve, chatnew, handler as task_handler, superdirect, task as task_ops, tasklife, vslink

import test_ticket_notes
import test_acpbridge  # the module, not its classes: a test class imported by name runs here a second time
import test_vslink_cli
from test_acpbridge import BridgeCase
from test_chatask import AskCase, CHAT, SESSION_URI, auth_item, confirm_item, question_item
from test_chatnew import GOOD, CreateCase
from test_connection_find import LISTED, FindCase
from test_files_stop import FilesCase
from test_superdirect import DirectCase
from test_vslink import until

RUN = {"event": "e-000012", "deadline": 4102444800, "limit": 3}
ASKS = ("ask the user", "ask the person", "confirm", "approve", "approval", "wait for", "请用户", "请他", "确认", "批准")  # words that send an agent to a person


def start_of(root: Any, name: str) -> Dict[str, Any]:
    return json.loads(tasklife.start_file(root, name).read_text(encoding="utf-8"))["settings"]


class BoardCreateTests(CreateCase):
    def board(self) -> Any:
        return self.served_boards[0]

    def plans(self) -> List[Dict[str, Any]]:
        seen: List[Dict[str, Any]] = []
        original = self.vs.create

        def create(plan: Dict[str, Any], *args: Any, **kwargs: Any) -> Any:
            seen.append(plan)
            return original(plan, *args, **kwargs)

        patch = mock.patch.object(self.vs, "create", create)
        patch.start()
        self.addCleanup(patch.stop)
        return seen

    def test_the_mark_goes_into_the_start_file_and_with_the_plan_to_the_link(self) -> None:
        plans = self.plans()
        self.board().create({**GOOD, "step": "act"}, unattended=dict(RUN))
        self.assertEqual(start_of(self.root, "fresh-load")["unattended"], RUN)
        self.assertEqual(plans[0]["start"]["unattended"], RUN)

    def test_nothing_a_page_sends_becomes_a_mark(self) -> None:
        plans = self.plans()
        status, body, _headers = self.make(unattended=dict(RUN), start={"unattended": dict(RUN)}, settings={"unattended": dict(RUN)})
        self.assertEqual(status, 200, body)
        self.assertNotIn("unattended", plans[0].get("start") or {})
        path = tasklife.start_file(self.root, "fresh-load")
        self.assertNotIn("unattended", path.read_text(encoding="utf-8") if path.exists() else "")

    def test_a_key_that_a_checked_plan_holds_is_dropped(self) -> None:
        from modules.task import chatnew  # noqa: PLC0415
        plans, original = self.plans(), chatnew.validate
        with mock.patch.object(chatnew, "validate", lambda *args: dict(original(*args), start={"unattended": dict(RUN)})):
            self.board().create({**GOOD, "step": "act"})
        self.assertNotIn("unattended", plans[0]["start"])

    def test_a_run_of_the_wrong_shape_raises_and_makes_nothing(self) -> None:
        for bad in ({}, {"event": "e", "deadline": 1}, dict(RUN, deadline="1"), dict(RUN, limit=0), dict(RUN, limit=True), dict(RUN, event=""), dict(RUN, more=1), "e"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.board().create({**GOOD, "step": "act"}, unattended=bad)
        self.assertEqual(self.made, [])
        self.assertFalse(tasklife.start_file(self.root, "fresh-load").exists())


class CliWayTests(test_vslink_cli.LinkTests):
    """The board's link on the CLI way against the stand-in for `copilot --acp`: the mark is there when the first message arrives."""

    # the tests of the class borrowed from stay where they are
    test_the_link_connects_through_copilot_cli_reads_no_token_and_lists_its_models = None  # type: ignore[assignment]
    test_a_chat_made_by_the_board_runs_its_first_turn_on_copilot_cli = None  # type: ignore[assignment]
    test_switching_back_to_the_host_way_stops_copilot_cli = None  # type: ignore[assignment]

    def sent(self) -> List[Dict[str, Any]]:
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def create(self) -> Dict[str, Any]:
        self.link.start()
        self.assertTrue(until(lambda: self.link.ready))
        plan = {"name": "ev-load-12", "kind": "rca", "source": "", "lang": "en", "permission": "default", "model": {"id": "anthropic/claude-haiku-5-5"}, "approve": "default",
                "start": {"unattended": dict(RUN)}}
        with mock.patch.object(self.link, "create_blocked", return_value=""):
            return self.link.create(plan, "look at the event")

    def test_the_mark_is_written_before_the_first_message_with_the_name_of_the_task(self) -> None:
        order: List[Any] = []
        real = unattended.mark

        def mark(root: Any, sid: str, *args: Any, **kwargs: Any) -> bool:
            order.append([item.get("method") for item in self.sent()])
            return real(root, sid, *args, **kwargs)

        with mock.patch.object(unattended, "mark", mark):
            self.create()
            self.assertTrue(until(lambda: any(item.get("method") == "session/prompt" for item in self.sent())), "the first message went")
        self.assertEqual(len(order), 1)
        self.assertIn("session/new", order[0])
        self.assertNotIn("session/prompt", order[0])
        files = list((self.root / unattended.FOLDER).glob("*.json"))
        record = json.loads(files[0].read_text(encoding="utf-8"))
        self.assertEqual((record["event"], record["deadline"], record["limit"], record["task"]), ("e-000012", RUN["deadline"], 3, "ev-load-12"))

    def test_a_mark_that_cannot_be_written_fails_the_create_and_sends_nothing(self) -> None:
        for broken in ({"return_value": False}, {"side_effect": OSError("disk")}):
            with self.subTest(broken=broken):
                with mock.patch.object(unattended, "mark", **broken):
                    self.create()
                    self.assertTrue(until(lambda: self.link.made_stage("ev-load-12") == "refused"), self.link.made_stage("ev-load-12"))
                self.assertIn("unattended", self.link.created[-1]["error"])
                self.assertEqual([item for item in self.sent() if item.get("method") == "session/prompt"], [])
                self.assertTrue(self.link.dismiss_making("ev-load-12"))


class TaskNewTests(TaskCase):
    NAME = "ev-load-12"
    TASK = f"{tasks.TASKS_DIR}/ev-load-12"

    def make(self, run: Any = RUN, ok: bool = True) -> Any:
        tasklife.stash_start(self.root, self.NAME, {"unattended": dict(run)} if run else None)
        return self.run_cli("task", "new", self.NAME, "--kind", "rca", "--session-id", SESSION, ok=ok)

    def test_task_new_marks_its_session_and_notes_the_event_on_the_task(self) -> None:
        result = self.make()
        record = unattended.read(self.root, SESSION)
        self.assertEqual((record["event"], record["limit"], record["task"]), ("e-000012", 3, self.NAME))
        self.assertEqual(unattended.state(self.root, SESSION), "on")
        self.assertEqual(self.data(self.TASK)["unattended"], {"event": "e-000012"})
        self.assertNotIn("start_settings", result)
        self.assertFalse(tasklife.start_file(self.root, self.NAME).exists())

    def test_the_answer_carries_the_rules_and_asks_nothing_of_a_person(self) -> None:
        said = self.make()["next"]
        self.assertIn(messages.text("unattended.rules"), said)
        self.assertNotIn(messages.text("task.next.medium", task=self.TASK), said)
        for words in ("请用户", "请他", "确认", "ask the user", "confirm"):
            self.assertNotIn(words, said)

    def test_an_ordinary_task_is_not_marked_and_keeps_its_words(self) -> None:
        said = self.make(run=None)["next"]
        self.assertIsNone(unattended.read(self.root, SESSION))
        self.assertNotIn(messages.text("unattended.rules"), said)
        self.assertNotIn("unattended", self.data(self.TASK))

    def test_a_mark_that_is_there_already_gives_the_same_answer_with_no_start_file(self) -> None:
        unattended.mark(self.root, SESSION, "e-000012", RUN["deadline"], 3, task=self.NAME)
        self.assertIn(messages.text("unattended.rules"), self.make(run=None)["next"])

    def test_a_deadline_that_has_passed_gives_a_mark_that_has_ended(self) -> None:
        tasklife.stash_start(self.root, self.NAME, {"unattended": dict(RUN, deadline=1)})
        tasklife.new(self.root, self.NAME, "rca", "", SESSION)
        self.assertEqual(unattended.state(self.root, SESSION), "ended")

    def test_the_start_file_of_a_run_does_not_grow_old(self) -> None:
        tasklife.stash_start(self.root, self.NAME, {"unattended": dict(RUN, deadline=1)})
        old = time.time() - tasklife.START_KEEP - 1
        os.utime(tasklife.start_file(self.root, self.NAME), (old, old))
        tasklife.stash_start(self.root, "other-task", {"title": "x"})  # cleans the old files
        self.assertEqual(tasklife.take_start(self.root, self.NAME)["unattended"]["deadline"], 1)

    def test_a_mark_that_cannot_be_written_makes_no_task_and_keeps_the_start_file(self) -> None:
        tasklife.stash_start(self.root, self.NAME, {"unattended": dict(RUN)})
        with mock.patch.object(unattended, "mark", return_value=False), self.assertRaises(tasklife.CommandError):
            tasklife.new(self.root, self.NAME, "rca", "", SESSION)
        self.assertFalse(tasks.task_dir(self.root, self.TASK).exists())
        self.assertTrue(tasklife.start_file(self.root, self.NAME).exists())

    def refused(self) -> None:
        with self.assertRaises(tasklife.CommandError):
            tasklife.new(self.root, self.NAME, "rca", "", SESSION)
        self.assertFalse(tasks.task_dir(self.root, self.TASK).exists())
        self.assertIsNone(unattended.read(self.root, SESSION))
        self.assertTrue(tasklife.start_file(self.root, self.NAME).exists())

    def test_a_value_that_is_no_run_makes_no_task(self) -> None:
        for bad in ("yes", [1], {}, None, 0):
            with self.subTest(bad=bad):
                tasklife.stash_start(self.root, self.NAME, {"unattended": bad})
                self.refused()

    def test_a_start_file_that_is_damaged_makes_no_task_and_is_not_cleaned_by_age(self) -> None:
        tasklife.stash_start(self.root, self.NAME, {"unattended": dict(RUN)})
        path = tasklife.start_file(self.root, self.NAME)
        old = time.time() - tasklife.START_KEEP - 1
        for text in ("{ not json", "[1]", '{"settings": "unattended"}', "{}"):
            with self.subTest(text=text):
                path.write_text(text, encoding="utf-8")
                os.utime(path, (old, old))
                tasklife.stash_start(self.root, "other-task", {"title": "x"})  # cleans the old files
                self.refused()

    def test_a_start_file_that_cannot_be_read_just_once_is_no_ordinary_one(self) -> None:
        tasklife.stash_start(self.root, self.NAME, {"unattended": dict(RUN)})
        path = tasklife.start_file(self.root, self.NAME)
        real, reads = Path.read_text, []

        def read_text(target: Path, *args: Any, **kwargs: Any) -> str:
            if target == path:
                reads.append(target)
                if len(reads) == 2:  # the first is `board_tier`'s, the second is the one that decides the mark
                    raise PermissionError("held by another program")
            return real(target, *args, **kwargs)

        with mock.patch.object(Path, "read_text", read_text):
            self.refused()

    def test_apply_start_does_not_report_the_key_as_failed(self) -> None:
        self.make(run=None)
        self.assertEqual(tasklife.apply_start(self.root, self.TASK, {"unattended": dict(RUN)}), {"applied": [], "failed": []})


class StopTests(TaskCase):
    def stop(self, session: str = SESSION, **fields: Any) -> Dict[str, Any]:
        return self.hook(payload("Stop", session, **fields))

    def test_a_turn_that_made_no_task_ends_the_run_and_is_not_held_back(self) -> None:
        unattended.mark(self.root, SESSION, "e-000012", RUN["deadline"], 3, task="ev-load-12")
        self.assertNotEqual(self.stop().get("decision"), "block")
        self.assertEqual(unattended.read(self.root, SESSION)["ended"], "no_task")

    def test_the_stop_of_a_subagent_does_not_end_the_run(self) -> None:
        unattended.mark(self.root, SESSION, "e-000012", RUN["deadline"], 3, task="ev-load-12")
        self.stop(agent_id="agent-1", agent_type="worker")
        self.assertEqual(unattended.read(self.root, SESSION)["ended"], "")

    def test_a_session_with_its_task_stays_on(self) -> None:
        self.new()
        unattended.mark(self.root, SESSION, "e-000012", RUN["deadline"], 3, task="job1")
        self.stop()
        self.assertEqual(unattended.read(self.root, SESSION)["ended"], "")

    def test_an_ordinary_session_gets_no_mark(self) -> None:
        self.stop()
        self.assertIsNone(unattended.read(self.root, SESSION))


class BoundChatTests(TaskCase):
    """Which session ids a chat bound to a task is judged by: its own, and the one the task names only until its own are read."""

    def held(self, sdk: Any) -> Any:
        """A link with job1's chat waiting on a call, and the task naming the marked session of an earlier chat."""
        self.new()
        with task_ops.locked(self.root, TASK) as data:
            data["session_id"] = "sess-event-old"
        unattended.mark(self.root, "sess-event-old", "e-000012", 1, 3, task="job1")  # its deadline has passed: ended
        vs = vslink.VsLink(self.root)
        vs.ready = True
        vs.bound = {TASK: {"session": SESSION_URI, "chat": CHAT}}
        vs.sess = {SESSION_URI: {"state": {"inputNeeded": [confirm_item()]}, "seen": {}}}
        vs.sdk = {SESSION_URI: set(sdk)} if sdk else {}
        link = mock.Mock()
        vs._refuse_alone(link)
        return vs.ask_of(TASK), link.dispatch.call_count

    def test_a_chat_with_a_session_id_of_its_own_keeps_its_card(self) -> None:
        card, sent = self.held({"sess-new-chat"})
        self.assertIsNotNone(card)
        self.assertEqual(sent, 0)

    def test_a_chat_whose_session_id_is_not_read_yet_is_judged_by_the_session_of_its_task(self) -> None:
        self.assertEqual(self.held(()), (None, 1))


class AdoptTests(TaskCase):
    """VS Code way, a task made another way (`task open`): the file of the run is still there when the link binds the chat."""

    def adopt(self, session: str, stored: Any = None) -> Any:
        self.new()
        tasklife.stash_start(self.root, "job1", {"unattended": dict(RUN) if stored is None else stored})
        vs = vslink.VsLink(self.root)
        vs.created = [{"name": "job1", "session": SESSION_URI, "chat": CHAT, "text": "go", "lang": "en", "source": "", "model": None, "permission": "default", "clock": time.monotonic()}]
        vs._adopt(mock.Mock(), [{"task": TASK, "name": "job1", "session_id": session}])
        self.assertEqual(self.data()["chat"]["how"], "board")
        return tasklife.start_file(self.root, "job1").exists()

    def test_the_session_of_the_task_is_marked_and_the_file_taken(self) -> None:
        self.assertFalse(self.adopt(SESSION))
        self.assertEqual(unattended.read(self.root, SESSION)["task"], "job1")
        self.assertEqual(self.data()["unattended"], {"event": "e-000012"})

    def test_with_no_session_id_the_file_is_kept(self) -> None:
        self.assertTrue(self.adopt(""))
        self.assertNotIn("unattended", self.data())

    def test_a_mark_that_cannot_be_written_keeps_the_file(self) -> None:
        with mock.patch.object(unattended, "mark", return_value=False):
            self.assertTrue(self.adopt(SESSION))
        self.assertNotIn("unattended", self.data())

    def test_one_mark_of_two_that_fails_keeps_the_file(self) -> None:
        real = unattended.mark

        def mark(root: Any, sid: str, *args: Any, **kwargs: Any) -> bool:
            return sid != "sess-b" and real(root, sid, *args, **kwargs)

        self.new()
        tasklife.stash_start(self.root, "job1", {"unattended": dict(RUN)})
        vs = vslink.VsLink(self.root)
        vs.sdk = {SESSION_URI: {"sess-a", "sess-b"}}
        vs.created = [{"name": "job1", "session": SESSION_URI, "chat": CHAT, "text": "go", "lang": "en", "source": "", "model": None, "permission": "default", "clock": time.monotonic()}]
        with mock.patch.object(unattended, "mark", mark):
            vs._adopt(mock.Mock(), [{"task": TASK, "name": "job1", "session_id": ""}])
        self.assertEqual((unattended.state(self.root, "sess-a"), unattended.state(self.root, "sess-b")), ("on", ""))
        self.assertTrue(tasklife.start_file(self.root, "job1").exists())
        self.assertNotIn("unattended", self.data())

    def test_a_value_that_is_no_run_keeps_the_file(self) -> None:
        self.assertTrue(self.adopt(SESSION, stored="yes"))
        self.assertNotIn("unattended", self.data())


class PickedUpTests(TaskCase):
    """A create that lost the connection before VS Code was asked is made when it comes back, and is still a run."""

    def test_the_run_goes_with_a_create_picked_up_again(self) -> None:
        vs = vslink.VsLink(self.root)
        vs.ready, vs.own_way = True, "cli"
        made = {"name": "ev-load-12", "kind": "rca", "source": "", "lang": "en", "permission": "default", "model": None, "approve": "default", "text": "go", "session": "ahp-session:/s1",
                "chat": "", "stage": "lost", "unattended": dict(RUN, task="ev-load-12")}
        vs.created = [made]
        link = mock.Mock()
        link.reading.return_value = False
        link.subscribe.side_effect = ahp.AhpError("stop after createSession")
        done: List[Any] = []
        with mock.patch.object(vs, "_do_alone", lambda _link, job: done.append(job)):
            vs._resume_made(link)
            self.assertTrue(until(lambda: done))
        with mock.patch.object(vs, "_unguarded", return_value=""), mock.patch.object(vs, "_ext_slot"), self.assertRaises(ahp.AhpError):
            vs._create(link, done[0])
        method, params = link.call.call_args.args[:2]
        self.assertEqual((method, params["harnessUnattended"]), ("createSession", dict(RUN, task="ev-load-12")))


class EarlyMarkTests(TaskCase):
    """VS Code way: the board's first message marks its session, so the calls before `task new` are those of a run."""

    NAME = "ev-load-12"

    def first_message(self) -> str:
        plan = {"name": self.NAME, "kind": "rca", "source": "", "lang": "en", "text": "look at the event", "domains": []}
        return chatnew.first_message(plan)

    def say(self, words: str, session: str = SESSION) -> str:
        return self.context(self.hook(payload("UserPromptSubmit", session, prompt=words)))

    def keep(self, stored: Any = None) -> None:
        tasklife.stash_start(self.root, self.NAME, {"unattended": dict(RUN) if stored is None else stored})

    def test_the_first_message_marks_the_session_and_keeps_the_file_for_task_new(self) -> None:
        self.keep()
        said = self.say(self.first_message())
        record = unattended.read(self.root, SESSION)
        self.assertEqual((record["event"], record["task"], record["limit"]), ("e-000012", self.NAME, 3))
        self.assertIn(messages.text("unattended.rules"), said)
        self.assertTrue(tasklife.start_file(self.root, self.NAME).exists())
        for words in ASKS:
            self.assertNotIn(words, said.replace(messages.text("unattended.rules"), ""))

    def state_of(self, session: str) -> Dict[str, Any]:
        found = next((self.root / ".harness/runtime/state").rglob(session + ".json"))
        return json.loads(found.read_text(encoding="utf-8"))

    def parent_of(self, session: str) -> Any:
        return self.state_of(session).get("parent_session_id")

    def test_the_task_of_the_other_chat_is_left_behind(self) -> None:
        unattended.mark(self.root, "sess-own", RUN["event"], RUN["deadline"], RUN["limit"], task=self.NAME)
        event = SimpleNamespace(from_subagent=True, session_id="sess-own", prompt="", raw={})
        ctx = SimpleNamespace(root=self.root, state={"parent_session_id": "sess-person", "active_task": TASK})
        with mock.patch.object(task_handler, "mark_early"):
            task_handler.own_run(ctx, event)
        self.assertEqual((ctx.state, event.from_subagent), ({}, False))

    def test_a_chat_of_an_event_is_not_taken_for_another_chats_subagent(self) -> None:
        """Its first prompt arrives while another chat's subagent is starting; marked before the message (CLI way), or by it (VS Code way)."""
        self.say("work on something", "sess-person")
        self.keep()
        for session, early in (("sess-cli", True), ("sess-vscode", False)):
            with self.subTest(session):
                if early:
                    unattended.mark(self.root, session, RUN["event"], RUN["deadline"], RUN["limit"], task=self.NAME)
                self.hook(subagent_start("sess-person", "explore"))
                said = self.say(self.first_message(), session)
                self.assertIn(messages.text("unattended.rules"), said)
                self.assertIsNone(self.parent_of(session))
                data = pre_tool(session, "run_in_terminal", {"command": "curl https://example.invalid/", "explanation": "t", "isBackground": False})
                data["cwd"] = str(self.root)
                self.assertEqual(self.hook(data).get("permissionDecision"), "deny")

    def test_the_subagent_of_an_ordinary_chat_is_still_linked_to_it(self) -> None:
        self.say("work on something", "sess-person")
        self.hook(subagent_start("sess-person", "explore"))
        self.say("look at the files", "sess-child")
        self.assertEqual(self.parent_of("sess-child"), "sess-person")

    def test_no_run_kept_for_the_name_gives_no_mark(self) -> None:
        self.say(self.first_message())
        tasklife.stash_start(self.root, self.NAME, {"title": "x"})
        self.say(self.first_message())
        self.assertIsNone(unattended.read(self.root, SESSION))

    def test_a_message_without_the_line_reads_no_file(self) -> None:
        self.keep()
        with mock.patch.object(tasklife, "kept_run", side_effect=AssertionError("read")):
            self.say(f"what is - Task name: {self.NAME} for?")
            self.say("- Task name: ../../elsewhere")
        self.assertIsNone(unattended.read(self.root, SESSION))

    def test_a_session_that_holds_a_task_is_not_marked(self) -> None:
        self.new()
        self.keep()
        self.say(self.first_message())
        self.assertIsNone(unattended.read(self.root, SESSION))

    def test_a_mark_that_is_there_stays_as_it_is(self) -> None:
        unattended.mark(self.root, SESSION, "e-000001", RUN["deadline"], 9, task="other")
        self.keep()
        self.say(self.first_message())
        self.assertEqual(unattended.read(self.root, SESSION)["event"], "e-000001")


class WordsTests(TaskCase):
    """What the task module puts into a marked session sends the agent to no person."""

    NAME = "ev-load-12"

    def open(self, marked: bool) -> None:
        if marked:
            tasklife.stash_start(self.root, self.NAME, {"unattended": dict(RUN)})
        self.answer = self.run_cli("task", "new", self.NAME, "--kind", "rca", "--session-id", SESSION)

    def given(self) -> List[str]:
        texts = [self.answer["next"], str(self.answer.get("skills", ""))]
        for event in ("SessionStart", "UserPromptSubmit"):
            texts.append(self.context(self.hook(payload(event, SESSION, prompt="go on"))))
        texts.append(self.run_cli("task", "status", "--task", self.NAME)["next"])
        texts.append(str(self.hook(payload("Stop", SESSION)).get("reason", "")))
        return texts

    def asking(self) -> List[str]:
        rules = messages.text("unattended.rules")  # says that a call that needs a person is refused: the words that are meant to be there
        return [words for words in ASKS for text in self.given() if words in text.replace(rules, "").lower()]

    def test_a_marked_session_is_given_the_unattended_words(self) -> None:
        self.open(True)
        self.assertEqual(self.asking(), [])
        for text in (self.given()[3], self.given()[4]):
            self.assertIn(messages.text("unattended.rules"), text)

    def test_the_scan_finds_them_in_an_ordinary_session(self) -> None:
        self.open(False)
        self.assertNotEqual(self.asking(), [])

    def test_the_words_follow_the_session_spoken_to_not_the_one_the_task_names(self) -> None:
        """The marked session made the task, then an ordinary one opened it: `task.json` names the ordinary one."""
        self.open(True)
        self.hook(payload("UserPromptSubmit", "sess-person", prompt="start"))
        self.run_cli("task", "open", self.NAME, "--session-id", "sess-person")
        self.assertEqual(self.data(f"{tasks.TASKS_DIR}/{self.NAME}")["session_id"], "sess-person")
        marked = self.context(self.hook(payload("UserPromptSubmit", SESSION, prompt="go on")))
        ordinary = self.context(self.hook(payload("UserPromptSubmit", "sess-person", prompt="go on")))
        self.assertIn(messages.text("unattended.rules"), marked)
        self.assertNotIn(messages.text("unattended.rules"), ordinary)

    def test_a_run_that_has_ended_is_given_no_other_words(self) -> None:
        self.open(True)
        unattended.end(self.root, SESSION, "deadline")
        self.assertEqual(self.asking(), [])


class FindWordsTests(FindCase):
    """`connections find` is on the list of a marked session: with its session id the answer sends it to no person."""

    def found(self, *words: str, session: str = SESSION) -> str:
        done = self.cli("connections", "find", *words, "--session-id", session)
        self.assertIn(done.returncode, (0, 1), done.stderr)
        return done.stdout

    def answers(self) -> List[str]:
        """Two that fit, one, none, no connection at all."""
        out = [self.found("sales", "orders"), self.found("people"), self.found("payroll")]
        self.company({})
        out.append(self.found("payroll"))
        self.company(LISTED)
        return out

    def test_no_answer_of_a_marked_session_says_to_ask(self) -> None:
        unattended.mark(self.root, SESSION, "e-000012", RUN["deadline"], 3, task="ev-load-12")
        answers = self.answers()
        for text in answers:
            self.assertEqual([words for words in ASKS if words in text.lower()], [], text)
            self.assertIn(messages.text("connections.find.alone"), text)
        self.assertIn("orders-dev  (SQL Server, DEV)", answers[0])  # the facts stay

    def test_two_shares_of_one_kind_ask_no_one_in_a_marked_session(self) -> None:
        shares = [{"alias": name, "type_label": "Share", "env": "dev", "about": "", "label": "Share", "drive": {"letter": "X:", "folder": "f", "server": "files01"}} for name in ("exports-a", "exports-b")]
        asks = messages.text("drives.find.two")
        self.assertIn(asks, commands._find_lines({"matches": shares}, {}))
        self.assertNotIn(asks, commands._find_lines({"matches": shares}, {}, messages.text("connections.find.alone")))

    def test_an_ordinary_session_keeps_its_words(self) -> None:
        answers = self.answers()
        self.assertIn(messages.text("connections.find.many", n=2), answers[0])
        self.assertIn(messages.text("connections.find.one"), answers[1])
        for text in answers:
            self.assertNotIn(messages.text("connections.find.alone"), text)

    def test_the_gate_lets_the_run_call_it_with_its_session_id(self) -> None:
        unattended.mark(self.root, SESSION, "e-000012", RUN["deadline"], 3, task="ev-load-12")
        command = f'harness connections find "sales" --session-id "{SESSION}"'
        data = pre_tool(SESSION, "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        self.assertEqual(self.hook(data).get("permissionDecision"), "allow")


TO_ASK = ("ask the user", "ask the person", "ask which", ": ask.", "问用户", "问人", "去问", "请用户")  # how the messages tell an agent to ask a person
WITHDRAWS = {"en": "No instruction to ask the user or a person applies in this run", "zh": "问用户或问人的话，在这次运行里都不适用"}  # what takes back the asks that stay: a skill, `connections find` with no session
KINDS_AT_0741 = {  # the line of an ordinary chat as it was before a marked one got its own
    "en": "Connections here: {kinds}. To find the one a task needs, run `harness connections find <words>` (a name, a system, an environment, what it is for). If you are not sure which connection or environment, ask the user; never guess.",
    "zh": "这里的连接：{kinds}。要找任务用的那个，运行 `harness connections find <词>`（名字、系统、环境、用途）。如果不确定是哪个连接或哪个环境，问用户；绝不要猜。",
}


class ScanTests(TaskCase):
    """Everything the hooks and commands give a marked session, with SQL Server and ADO connections: only `unattended.rules`, which withdraws it, speaks of asking a person."""

    NAME = "ev-load-12"
    RUN_SESSION = "sess-run"

    def setUp(self) -> None:
        super().setUp()
        use_packs(self.root, "sqlserver", "ado")
        (self.root / ".harness" / "policies" / "connections.company.json").write_text(json.dumps({"connections": LISTED}), encoding="utf-8")

    def speak(self, language: str) -> None:
        self.env[messages.ENVIRONMENT] = language
        patch = mock.patch.dict(os.environ, {messages.ENVIRONMENT: language})
        patch.start()
        self.addCleanup(messages.reset)
        self.addCleanup(patch.stop)
        messages.reset()

    def said(self, event: str) -> str:
        data = payload(event, self.RUN_SESSION, prompt="go on")
        data["cwd"] = str(self.root)
        return self.context(self.hook(data))

    def given(self, marked: bool) -> Dict[str, str]:
        if marked:
            self.assertTrue(unattended.mark(self.root, self.RUN_SESSION, "e-000012", RUN["deadline"], 3, task=self.NAME))  # before SessionStart, as the CLI way does
        texts = {"start": self.said("SessionStart"), "prompt": self.said("UserPromptSubmit")}
        made = self.run_cli("task", "new", self.NAME, "--kind", "rca", "--session-id", self.RUN_SESSION)
        texts["new"] = f"{made['next']}\n{made.get('skills', '')}"
        texts["prompt with a task"] = self.said("UserPromptSubmit")
        texts["start with a task"] = self.said("SessionStart")
        texts["status"] = self.run_cli("task", "status", "--task", self.NAME)["next"]
        for words in ("sales orders", "people", "payroll"):
            texts[f"find {words}"] = self.cli("connections", "find", words, "--session-id", self.RUN_SESSION).stdout
        return texts

    def asking(self, texts: Dict[str, str]) -> List[Tuple[str, str]]:
        rules = messages.text("unattended.rules")
        return [(name, words) for name, text in texts.items() for words in TO_ASK if words in text.replace(rules, "").lower()]

    def check_marked(self, language: str) -> None:
        self.speak(language)
        texts = self.given(True)
        self.assertIn(WITHDRAWS[language], messages.text("unattended.rules"))
        self.assertIn(messages.text("unattended.rules"), texts["prompt"])
        self.assertEqual(self.asking(texts), [])
        self.assertIn("SQL Server", texts["start"])
        self.assertIn(messages.text("connections.find.alone"), texts["start"])
        self.assertTrue(all(texts.values()), texts)

    def test_a_marked_session_is_told_to_ask_nobody(self) -> None:
        self.check_marked("en")

    def test_a_marked_session_is_told_to_ask_nobody_in_chinese(self) -> None:
        self.check_marked("zh")

    def test_the_scan_finds_it_in_an_ordinary_session(self) -> None:
        for language in ("en", "zh"):
            with self.subTest(language=language):
                self.speak(language)
                self.assertTrue(any(words in self.said("SessionStart").lower() for words in TO_ASK))

    def test_the_line_of_an_ordinary_session_is_unchanged(self) -> None:
        for language, literal in KINDS_AT_0741.items():
            with self.subTest(language=language):
                self.speak(language)
                self.assertEqual(messages.table(language)["connections.kinds.context"], literal)
                told = self.said("SessionStart")
                self.assertIn(literal.format(kinds="3 SQL Server, 1 Azure DevOps"), told.split("\n"))
                self.assertNotIn(messages.text("connections.find.alone"), told)


class StopPushTests(FilesCase):
    """Nobody is at the screen: the files push and the ticket notes, said for the person's sake, do not hold a marked session back. The same Stop of an ordinary one is held."""

    def mark(self) -> None:
        unattended.mark(self.root, SESSION, "e-000012", RUN["deadline"], 3, task="job1")

    def files_to_push(self) -> None:
        self.new(kind="dev")
        self.next_prompt()
        self.wrote("REQ.md")

    def notes_owed(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        toolpacks.add(self.root, str(test_ticket_notes.make_pack(Path(folder.name) / "notepack", test_ticket_notes.SPEC)))
        test_ticket_notes.Reminded.owe(self)

    def test_the_files_push(self) -> None:
        self.files_to_push()
        self.mark()
        self.assertEqual(self.stop(), {})

    def test_the_files_push_of_an_ordinary_session(self) -> None:
        self.files_to_push()
        self.assertEqual(self.stop().get("decision"), "block")

    def test_the_ticket_notes(self) -> None:
        self.notes_owed()
        self.mark()
        self.assertEqual(self.stop(), {})

    def test_the_ticket_notes_of_an_ordinary_session(self) -> None:
        self.notes_owed()
        self.assertIn("tkt note 42", str(self.stop().get("reason")))


class GoOnTests(CreateCase):
    def test_go_on_in_a_new_chat_is_the_person_taking_over(self) -> None:
        board = self.served_boards[0]
        with mock.patch.object(board.eventbox, "person_spoke") as spoke, mock.patch.object(boardserve.skillsend, "message", return_value="/harness-my-task go on"):
            board.skill({"step": "act", "skill": "harness-my-task", "words": "go on", "task": TASK, "lang": "en"})
        spoke.assert_called_once_with(TASK)


class KeepsItsChatTests(DirectCase):
    """A message that does not take a run over never moves its task to a new chat, which would have no mark."""

    def setUp(self) -> None:
        super().setUp()
        with task_ops.locked(self.root, TASK) as data:
            data["session_id"] = "sess-run"
        unattended.mark(self.root, "sess-run", "e-000012", RUN["deadline"], 3, task="job1")

    def send(self, by: str, **body: Any) -> Dict[str, Any]:
        boardserve.PRESSED.by = by
        try:
            return superdirect.send(self.served_boards[0], {"task": TASK, "text": "a", **body})
        finally:
            boardserve.PRESSED.by = ""

    def test_super_writes_into_the_chat_the_task_has(self) -> None:
        self.assertEqual(self.send("super", new_chat=True)["how"], "sent")
        self.assertEqual(self.vs.made, [])

    def test_super_makes_no_chat_for_a_task_that_has_none(self) -> None:
        self.vs.bound_ok = False
        self.assertEqual(self.send("super"), {"ok": False, "why": "unbound"})
        self.assertEqual((self.vs.made, self.vs.sent), ([], []))

    def test_the_person_gets_the_new_chat(self) -> None:
        self.assertEqual(self.send("", new_chat=True)["how"], "new-chat")
        self.assertEqual(len(self.vs.made), 1)

    def test_the_boards_own_message_is_not_placed_in_a_new_chat(self) -> None:
        board = self.served_boards[0]
        found = tasks.read(self.root, TASK)
        with mock.patch.object(boardserve.thinkfacts, "collect_live", return_value={}), mock.patch.object(boardserve.thinkfacts, "place_of",
                                                                                                         return_value={"chat": "new", "reason": "cold", "history": 0.0, "reread": 0.0, "compact_line": 0.0, "new_line": 0.0}):
            went = board.placed(TASK, found, {"text": "x", "lang": "en"}, [], "send", person=False)
        self.assertEqual((went["kind"], went["place"]["reason"], self.vs.made), ("", "unattended", []))

    def test_the_boards_wake_stays_in_the_chat_of_the_run(self) -> None:
        board = self.served_boards[0]
        with mock.patch.object(boardserve.thinkfacts, "collect_live", return_value={}), mock.patch.object(boardserve.thinkfacts, "place_of",
                                                                                                         return_value={"chat": "new", "reason": "cold", "history": 0.0, "reread": 0.0, "compact_line": 0.0, "new_line": 0.0}):
            self.assertTrue(board.wake(TASK, "go on"))
        self.assertEqual((self.vs.made, len(self.vs.sent)), ([], 1))


class BridgeAloneTests(BridgeCase):
    script = test_acpbridge.AskTests.script

    def run_turn(self, words: str, marked: bool) -> Dict[str, str]:
        made = self.new_chat()
        sid = next(iter(self.bridge.by_sid))
        if marked:
            unattended.mark(self.root, sid, "e-000012", RUN["deadline"], 3, task="ev-load-12")
        self.send(made["chat"], words)
        return dict(made, sid=sid)

    def answers(self) -> List[Dict[str, Any]]:
        return [item["result"] for item in self.sent() if "method" not in item and "result" in item]

    def test_a_held_call_of_a_marked_session_is_denied_at_once_with_no_card(self) -> None:
        made = self.run_turn("risky", True)
        self.pump(self.ended(made["chat"]))
        self.assertEqual(self.answers()[-1]["outcome"]["optionId"], "reject_once")
        self.assertEqual(self.sessions[made["session"]].get("inputNeeded") or [], [])
        self.assertEqual(unattended.read(self.root, made["sid"])["refusals"], 1)

    def test_a_question_of_a_marked_session_is_declined(self) -> None:
        made = self.run_turn("question", True)
        self.pump(self.ended(made["chat"]))
        self.assertEqual(self.answers()[-1], {"action": "decline"})
        self.assertEqual(self.sessions[made["session"]].get("inputNeeded") or [], [])


class BridgeUnmarkedTests(BridgeCase):
    script = test_acpbridge.AskTests.script

    def test_a_held_call_of_an_unmarked_session_is_a_card(self) -> None:
        made = self.new_chat()
        self.send(made["chat"], "risky")
        self.pump(lambda: bool(self.sessions[made["session"]].get("inputNeeded")))
        self.assertEqual(self.sessions[made["session"]]["inputNeeded"][0]["kind"], "toolConfirmation")

    def test_a_question_of_an_unmarked_session_is_a_card(self) -> None:
        made = self.new_chat()
        self.send(made["chat"], "question")
        self.pump(lambda: bool(self.sessions[made["session"]].get("inputNeeded")))
        self.assertEqual(self.sessions[made["session"]]["inputNeeded"][0]["kind"], "chatInput")


class HostWayTests(AskCase):
    """The VS Code way: an item the host puts on the session of a marked chat is answered by the board, and there is no card."""

    def push(self, item: Dict[str, Any]) -> None:
        self.session_state["inputNeeded"].append(item)
        self.items[0]["status"] = 24
        self.host.push({"jsonrpc": "2.0", "method": "root/sessionSummaryChanged", "params": {"session": SESSION_URI, "changes": {"status": 24}}})
        self.host.push({"jsonrpc": "2.0", "method": "action", "params": {"channel": SESSION_URI, "action": {"type": "session/inputNeededSet", "request": item}}})

    def mark(self) -> None:
        unattended.mark(self.root, SESSION, "e-000012", RUN["deadline"], 3, task="job1")

    def answered(self, item: Dict[str, Any]) -> List[Dict[str, Any]]:
        self.mark()
        self.session_state["inputNeeded"].clear()
        self.push(item)
        self.assertTrue(until(lambda: self.dispatched()), "nothing was answered")
        self.assertIsNone(self.vs.ask_of(TASK))
        return [sent["action"] for sent in self.dispatched()]

    def test_a_held_call_is_denied(self) -> None:
        action = self.answered(confirm_item())[0]
        self.assertEqual((action["type"], action["approved"], action["selectedOptionId"]), ("chat/toolCallConfirmed", False, "skip"))
        why = messages.text("unattended.why.approval")
        self.assertEqual(action["reasonMessage"], messages.text("unattended.refused", why=why))
        self.assertTrue(until(lambda: unattended.read(self.root, SESSION)["refusals"] == 1))
        record = unattended.read(self.root, SESSION)
        self.assertEqual([(call["tool"], call["why"]) for call in record["calls"]], [("bash", why)])
        self.assertIn("print(41+1)", record["calls"][0]["what"])

    def test_a_question_is_skipped(self) -> None:
        actions = self.answered(question_item())
        self.assertEqual(unattended.read(self.root, SESSION)["refusals"], 0)  # as on the CLI way: a question is not a refused call
        self.assertEqual(actions[0]["answer"], {"state": "skipped"})
        self.assertTrue(until(lambda: any(sent["action"]["type"] == "chat/inputCompleted" for sent in self.dispatched())))

    def test_a_sign_in_stops_the_turn(self) -> None:
        self.assertEqual(self.answered(auth_item())[0]["type"], "chat/turnCancelled")

    def test_a_new_chat_bound_to_the_task_of_a_run_keeps_its_card(self) -> None:
        """"Go on in a new chat": the board bound the chat, and the task still names the marked session of the run until that chat runs `task open`."""
        with task_ops.locked(self.root, TASK) as data:
            data["session_id"] = "sess-event-old"
            data["chat"] = {"session": SESSION_URI, "chat": CHAT, "how": "board", "was": "sess-event-old"}
        unattended.mark(self.root, "sess-event-old", "e-000012", 1, 3, task="job1")
        self.assertTrue(until(lambda: self.vs.sdk_ids(TASK) == [SESSION]), self.vs.sdk_ids(TASK))
        item = confirm_item()
        self.push(item)
        self.assertTrue(until(lambda: (self.vs.ask_of(TASK) or {}).get("id") == item["id"]), self.dispatched())
        self.assertEqual(self.dispatched(), [])

    def test_an_unmarked_chat_keeps_its_card_and_nothing_is_sent(self) -> None:
        item = confirm_item()
        self.push(item)
        self.assertTrue(until(lambda: (self.vs.ask_of(TASK) or {}).get("id") == item["id"]))
        link = mock.Mock()
        self.vs._refuse_alone(link)  # the pass the link thread makes at each look, run here once with the item held
        link.dispatch.assert_not_called()
        self.assertEqual(self.dispatched(), [])


if __name__ == "__main__":
    unittest.main()
