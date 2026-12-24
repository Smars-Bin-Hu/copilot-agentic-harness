"""How the mark of an unattended run reaches its Copilot session (event-driven, step 4b): `Board.create`, the start file, the CLI way before the first message, `task new`, a chat that waits at the
host, and the Stop of a turn that made no task. What the gate does with the mark is `test_unattended.py`."""

from __future__ import annotations

import json
import os
import sys
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

import support  # noqa: F401 - HARNESS_VSCODE_CLI=off, HARNESS_COPILOT_CLI=off
from support import payload
from taskcase import SESSION, TASK, TaskCase

from core import messages, tasks, unattended
from modules.task import task as task_ops, tasklife, vslink

import test_acpbridge  # the module, not its classes: a test class imported by name runs here a second time
import test_vslink_cli
from test_acpbridge import BridgeCase
from test_chatask import AskCase, CHAT, SESSION_URI, auth_item, confirm_item, question_item
from test_chatnew import GOOD, CreateCase
from test_vslink import until

RUN = {"event": "e-000012", "deadline": 4102444800, "limit": 3}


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

    def test_a_value_that_is_no_run_keeps_the_file(self) -> None:
        self.assertTrue(self.adopt(SESSION, stored="yes"))
        self.assertNotIn("unattended", self.data())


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

    def test_a_question_is_skipped(self) -> None:
        actions = self.answered(question_item())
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
