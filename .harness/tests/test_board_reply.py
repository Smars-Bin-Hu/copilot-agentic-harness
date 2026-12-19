"""The reply panel as a person uses it (1.6.22): files with a message, the mode and the permissions of a chat, taking back the last message, a mark for each message in the Live tab."""

from __future__ import annotations

import base64
import json
import time
import re
import unittest
from typing import Any, Dict
from unittest import mock

import support  # noqa: F401 - HARNESS_VSCODE_CLI=off
from test_chatnew import CreateCase
from test_chatsend import ROOT_STATE, SendCase
from test_vslink import until

from core import ahp, messages, tasks
from modules.task import boardserve, chatlive, chatsend, taskhtml, tasklife, vslink
from taskcase import TASK

WEB = taskhtml.WEB
OPTIONS = {"mode": {"enum": ["interactive", "plan", "autopilot"], "enumLabels": ["Interactive", "Plan", "Autopilot"]}, "autoApprove": {"enum": ["default", "assisted", "autoApprove"], "enumLabels": ["Manual", "Assisted", "Allow all"]}}


def source(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


def encoded(data: bytes) -> str:
    return base64.b64encode(data).decode()


class AttachmentTests(unittest.TestCase):
    def test_a_file_becomes_what_the_host_takes(self) -> None:
        found = chatsend.attachments([{"name": "shot.png", "type": "image/png", "data": encoded(b"x")}])
        self.assertEqual(found, [{"type": "embeddedResource", "data": encoded(b"x"), "contentType": "image/png", "label": "shot.png"}])

    def test_nothing_attached_is_nothing(self) -> None:
        self.assertEqual(chatsend.attachments(None), [])
        self.assertEqual(chatsend.attachments([]), [])

    def test_a_name_loses_its_folders_and_a_strange_type_is_plain_bytes(self) -> None:
        found = chatsend.attachments([{"name": "..\\\\a/b/note.txt", "type": "not a type", "data": encoded(b"x")}])[0]
        self.assertEqual((found["label"], found["contentType"]), ("note.txt", "application/octet-stream"))

    def test_what_cannot_be_sent_is_refused(self) -> None:
        file = {"name": "a", "type": "", "data": encoded(b"x")}
        for items, why in (([file] * (chatsend.MAX_FILES + 1), "file-count"), ("text", "file-count"), ([{"name": "a", "data": "not base64!"}], "file-bad"), ([{"name": " ", "data": encoded(b"x")}], "file-bad"), (["x"], "file-bad")):
            with self.assertRaises(ValueError) as caught:
                chatsend.attachments(items)
            self.assertEqual(str(caught.exception), why)
        with mock.patch.object(chatsend, "MAX_FILE", 1), self.assertRaises(ValueError) as caught:
            chatsend.attachments([{"name": "a", "data": encoded(b"xy")}])
        self.assertEqual(str(caught.exception), "file-big")
        with mock.patch.object(chatsend, "MAX_FILES_TOTAL", 3), self.assertRaises(ValueError) as caught:
            chatsend.attachments([{"name": "a", "data": encoded(b"xy")}] * 2)
        self.assertEqual(str(caught.exception), "file-big")

    def test_the_record_keeps_the_name_and_not_the_bytes(self) -> None:
        kept = chatsend.listed(chatsend.attachments([{"name": "a.png", "type": "image/png", "data": encoded(b"xyz")}]))
        self.assertEqual(kept, [{"name": "a.png", "type": "image/png", "bytes": 3}])


class StateTests(unittest.TestCase):
    def test_the_session_keeps_the_settings_a_person_may_change(self) -> None:
        state = ahp.trimmed_session({"config": {"schema": {"properties": OPTIONS}, "values": {"mode": "plan", "autoApprove": "default", "branch": "x"}}})
        self.assertEqual(state["config"]["values"], {"mode": "plan", "autoApprove": "default"})
        self.assertEqual(state["config"]["choices"]["mode"][1], {"id": "plan", "label": "Plan"})
        ahp.reduce_session(state, {"type": "session/configChanged", "config": {"mode": "autopilot", "branch": "y"}})
        self.assertEqual(state["config"]["values"], {"mode": "autopilot", "autoApprove": "default"})

    def test_a_chat_keeps_what_was_set_on_it(self) -> None:
        state: Dict[str, Any] = ahp.trimmed({"turns": []})
        ahp.reduce_chat(state, {"type": "chat/configChanged", "config": {"mode": "plan"}})
        ahp.reduce_chat(state, {"type": "chat/configChanged", "config": {"autoApprove": "assisted"}})
        self.assertEqual(ahp.config_values(state), {"mode": "plan", "autoApprove": "assisted"})

    def test_cutting_a_chat_keeps_the_turns_up_to_the_one_named(self) -> None:
        state = {"turns": [{"id": "a"}, {"id": "b"}, {"id": "c"}], "activeTurn": {"id": "d"}}
        ahp.reduce_chat(state, {"type": "chat/truncated", "turnId": "b"})
        self.assertEqual(([turn["id"] for turn in state["turns"]], state["activeTurn"]), (["a", "b"], None))
        ahp.reduce_chat(state, {"type": "chat/truncated", "turnId": "gone"})
        self.assertEqual(len(state["turns"]), 2)  # a turn this cut state does not hold
        ahp.reduce_chat(state, {"type": "chat/truncated"})
        self.assertEqual(state["turns"], [])

    def test_the_queue_of_a_chat_follows_the_host(self) -> None:
        state: Dict[str, Any] = ahp.trimmed({"turns": [], "queuedMessages": [{"id": "s", "kind": "steering", "message": {"text": "now"}}]})
        self.assertEqual(ahp.queued(state), [])  # a steer goes into the turn: not a queued message
        self.assertEqual(ahp.steering(state), [{"id": "s", "text": "now"}])
        bad = {"queuedMessages": [{"id": "x", "kind": "steering"}, "junk", {"id": 5, "kind": "steering", "text": "n"}, {"kind": "steering", "id": "y", "text": "ok"}]}
        self.assertEqual(ahp.steering(bad), [{"id": "y", "text": "ok"}])  # an unknown or malformed entry is one bad item
        gone: Dict[str, Any] = {"queuedMessages": [{"id": "s", "kind": "steering", "text": "now"}, {"id": "q", "kind": "queued", "text": "later"}]}
        ahp.reduce_chat(gone, {"type": "chat/turnStarted", "turnId": "n", "message": {"text": "now"}})
        self.assertEqual((ahp.steering(gone), ahp.queued(gone)), ([], [{"id": "q", "text": "later"}]))
        for ident in ("q1", "q2"):
            ahp.reduce_chat(state, {"type": "chat/pendingMessageSet", "kind": "queued", "id": ident, "message": {"text": "later " + ident, "attachments": [{"data": "big"}]}})
        ahp.reduce_chat(state, {"type": "chat/queuedMessagesReordered", "order": ["q2", "q1"]})
        self.assertEqual(ahp.queued(state), [{"id": "q2", "text": "later q2"}, {"id": "q1", "text": "later q1"}])
        self.assertNotIn("big", json.dumps(state))  # files of a queued message are not kept
        ahp.reduce_chat(state, {"type": "chat/pendingMessageRemoved", "kind": "queued", "id": "q2"})
        self.assertEqual([item["id"] for item in ahp.queued(state)], ["q1"])
        self.assertEqual(len(ahp.trimmed(state)["queuedMessages"]), 2)  # the steer and q1

    def test_only_an_error_the_host_calls_resumable_can_be_tried_again(self) -> None:
        state: Dict[str, Any] = ahp.trimmed({"turns": [], "activeTurn": None})
        ahp.reduce_chat(state, {"type": "chat/turnStarted", "turnId": "t1", "message": {"text": "go"}})
        ahp.reduce_chat(state, {"type": "chat/error", "turnId": "t1", "part": {"kind": "error", "message": "rate limited", "resumable": True}})
        self.assertEqual(ahp.resumable_turn(state), "t1")
        ahp.reduce_chat(state, {"type": "chat/turnResume", "turnId": "t1"})
        self.assertEqual((state["activeTurn"]["id"], state["turns"], ahp.resumable_turn(state)), ("t1", [], ""))
        ahp.reduce_chat(state, {"type": "chat/error", "turnId": "t1", "part": {"kind": "error", "message": "bad request"}})
        self.assertEqual(ahp.resumable_turn(state), "")  # not resumable
        ahp.reduce_chat(state, {"type": "chat/turnStarted", "turnId": "t2", "message": {"text": "again"}})
        ahp.reduce_chat(state, {"type": "chat/turnComplete", "turnId": "t2"})
        self.assertEqual(ahp.resumable_turn(state), "")  # the last turn ended well

    def test_the_model_list_names_its_context_sizes(self) -> None:
        root = json.loads(json.dumps(ROOT_STATE))
        root["agents"][0]["models"][0]["configSchema"] = {"properties": {"contextSize": {"enum": [100000, 936000], "enumLabels": ["100K", "1M"], "default": 100000}}}
        self.assertEqual(ahp.models_of(root)[0]["context"], {"sizes": [{"id": 100000, "label": "100K"}, {"id": 936000, "label": "1M"}], "default": 100000})


class LiveItemTests(unittest.TestCase):
    def turn(self, **more: Any) -> Dict[str, Any]:
        return {"id": "t1", "message": {"text": "Please look.", "origin": {"kind": "user"}, **more}, "responseParts": [{"kind": "markdown", "id": "p", "content": "**Done** and `ok`."}]}

    def test_a_message_of_the_person_is_an_item_before_what_answered_it(self) -> None:
        items = chatlive.build({"turns": [self.turn(attachments=[{"label": "a.png"}])]}, {})["items"]
        self.assertEqual([item["k"] for item in items], ["me", "text"])
        self.assertEqual((items[0]["text"], items[0]["files"]), ("Please look.", ["a.png"]))

    def test_a_turn_no_person_started_has_no_mark(self) -> None:
        turn = self.turn()
        turn["message"]["origin"] = {"kind": "tool"}
        self.assertEqual([item["k"] for item in chatlive.build({"turns": [turn]}, {})["items"]], ["text"])

    def test_a_long_turn_keeps_its_mark_and_all_its_parts(self) -> None:
        # was: a turn of 12 parts was cut at the latest eight and so had no mark. 1.8.x: the whole last turn is shown, the person's message first
        turn = self.turn()
        turn["responseParts"] = [{"kind": "markdown", "id": f"p{at}", "content": "x"} for at in range(12)]
        self.assertEqual([item["k"] for item in chatlive.build({"turns": [turn]}, {})["items"]], ["me"] + ["text"] * 12)

    def test_the_persons_message_shows_as_typed_only_the_home_folder_replaced(self) -> None:
        """2026-12-18: the Live tab stays on this computer and no longer runs the secret rules over its text (a long file name or id read as a key and showed as `***`, also in the
        person's own bubble). Only the home folder name is replaced (`redact.home`)."""
        name = "export_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8s9T0" + ".csv"
        turn = self.turn()
        turn["message"]["text"] = f"sqlcmd -i /Users/someone/Downloads/{name}"
        self.assertEqual(chatlive.build({"turns": [turn]}, {})["items"][0]["text"], f"sqlcmd -i ~/Downloads/{name}")

    def test_the_words_of_the_agent_come_as_blocks(self) -> None:
        item = chatlive.build({"turns": [self.turn()]}, {})["items"][1]
        self.assertEqual(item["blocks"][0]["t"], "p")
        self.assertEqual(item["blocks"][0]["spans"][0]["t"], "b")

    def test_a_code_fence_cut_in_two_is_still_a_block(self) -> None:
        turn = self.turn()
        turn["responseParts"][0]["content"] = "Look:\n\n```bash\nharness task list"
        blocks = chatlive.build({"turns": [turn]}, {})["items"][1]["blocks"]
        self.assertEqual([block["t"] for block in blocks], ["p", "code"])


class ServeTests(SendCase):
    def actions(self) -> list:
        return [message["params"]["action"] for message in self.host.seen if message.get("method") == "dispatchAction"]

    def told(self) -> Dict[str, Any]:
        """The last action the host got, once it has come."""
        before = self.count
        self.assertTrue(until(lambda: len(self.actions()) > before))
        return self.actions()[-1]

    def setUp(self) -> None:
        super().setUp()
        self.count = 0

    def options(self) -> Dict[str, Any]:
        return {"mode": {"value": "interactive", "choices": [{"id": "interactive", "label": "Interactive"}, {"id": "plan", "label": "Plan"}]}, "autoApprove": {"value": "default", "choices": [{"id": "default", "label": "Manual"}]}}

    def test_files_go_on_the_message_and_only_their_names_are_kept(self) -> None:
        status, data, _ = self.post("/api/send", {"kind": "answer", "lang": "en", "note": "", "body": "Look at this", "step": "act", "attachments": [{"name": "a.png", "type": "image/png", "data": encoded(b"png")}]})
        self.assertEqual(status, 200, data)
        message = self.told()["message"]
        self.assertEqual(message["attachments"][0], {"type": "embeddedResource", "data": encoded(b"png"), "contentType": "image/png", "label": "a.png"})
        line = (self.root / ".workspace" / "sandbox" / "tasks" / "job1" / ".task" / "sent.jsonl").read_text(encoding="utf-8")
        self.assertIn('"name": "a.png"', line)
        self.assertNotIn(encoded(b"png"), line)
        self.assertNotIn("attachments", json.dumps(self.vs.chats[self.chat]["state"]))  # the bytes are not kept in the memory of the link

    def test_a_message_that_went_takes_the_waiting_card_away_at_once(self) -> None:
        task = ".workspace/sandbox/tasks/job1"
        answer = {"kind": "answer", "lang": "en", "note": "", "body": "Go on", "step": "act"}
        tasklife.set_waiting(self.root, task, {"since": "2026-11-01T00:00:00+00:00", "why": "stopped"})
        status, data, _ = self.post("/api/send", dict(answer, attachments=[{"name": "a", "data": "!"}]))
        self.assertEqual(status, 409, data)
        self.assertTrue(tasks.read(self.root, task)["waiting"])  # refused: the person is still next
        status, data, _ = self.post("/api/send", answer)
        self.assertEqual(status, 200, data)
        self.assertIsNone(tasks.read(self.root, task)["waiting"])

    def test_a_refused_file_sends_nothing(self) -> None:
        status, data, _ = self.post("/api/send", {"kind": "answer", "lang": "en", "note": "", "body": "Look", "step": "act", "attachments": [{"name": "a", "data": "!"}]})
        self.assertEqual((status, data["error"]), (409, messages.text("send.refused.file-bad")))
        self.assertEqual(self.actions(), [])

    def test_only_a_setting_the_host_offers_is_told_to_it(self) -> None:
        with mock.patch.object(self.vs, "chat_options", return_value=self.options()):
            status, data, _ = self.post("/api/chatconfig", {"autoApprove": "nothing-offered"})
            self.assertEqual((status, data["error"]), (409, messages.text("send.refused.setting")))
            before = len(self.actions())
            status, data, _ = self.post("/api/chatconfig", {"autoApprove": "default"})  # (hook extension) the board never sets the permission of a chat
            self.assertEqual((status, data["error"]), (409, messages.text("send.refused.setting")))
            status, data, _ = self.post("/api/chatconfig", {"mode": "interactive"})
        self.assertEqual(status, 200, data)
        self.assertEqual(self.told(), {"type": "chat/configChanged", "config": {"mode": "interactive"}})
        self.assertEqual(len(self.actions()), before + 1)

    def refused_then_asked_again(self, check: bool) -> None:
        from modules.task import judgeguard

        plain = mock.patch.object(vslink.VsLink, "presence_of", None, create=True)  # the board tests put a descriptor there that ignores what is set (test_boardserve.NoGuard)
        plain.start()
        self.addCleanup(plain.stop)
        self.vs.presence_of = lambda _session: {"state": "connected", "since": 1.0}
        self.vs.auto_on_at = time.monotonic()  # 1.9.2 (F2): the board has just tried to turn the extensions on by itself and the host kept them off: the refusal and its one button are what this tests
        turned = lambda: [item for item in self.actions() if item.get("type") == "root/configChanged"]  # noqa: E731
        fixed = [False]  # Turn on and send: the host takes the setting once told. Check again: the person turned it on in the editor
        with mock.patch.object(judgeguard, "preflight", side_effect=lambda _state, _root: (None if fixed[0] or turned() else "off")):
            status, data, _ = self.post("/api/send", {"kind": "answer", "lang": "en", "note": "", "body": "Look at this", "step": "act"})
            self.assertEqual(status, 409, data)
            self.assertEqual(data["error"], messages.text("send.refused.unguarded"))
            shown = self.vs.chat_of(TASK)
            self.assertEqual((shown["guard"]["state"], shown["guard"]["why"]), ("off", "off"))
            self.assertNotIn("Look at this", repr(shown))  # the kept words never reach the page
            self.assertEqual([item for item in self.actions() if item.get("type") == "chat/turnStarted"], [])
            fixed[0] = check
            status, data, _ = self.post("/api/guardon", {"check": True} if check else {})
            self.assertEqual((status, data["result"]), (200, {"guard": "on", "sent": True}), data)
            self.assertTrue(until(lambda: [item for item in self.actions() if item.get("type") == "chat/turnStarted"]), self.actions())
            self.assertIn("Look at this", [item for item in self.actions() if item.get("type") == "chat/turnStarted"][0]["message"]["text"])
        self.assertEqual(bool(turned()), not check)  # Check again does not touch the host's setting

    def test_a_send_to_a_fresh_host_with_extensions_off_turns_them_on_first_and_goes(self) -> None:
        """1.9.2 (F2): the first task on a fresh agent host was refused ("extensions are switched off"): the board turns the setting on before the send, as the button of the row would have, and the message goes."""
        from modules.task import judgeguard

        plain = mock.patch.object(vslink.VsLink, "presence_of", None, create=True)
        plain.start()
        self.addCleanup(plain.stop)
        self.vs.presence_of = lambda _session: {"state": "connected", "since": 1.0}
        turned = lambda: [item for item in self.actions() if item.get("type") == "root/configChanged"]  # noqa: E731
        with mock.patch.object(judgeguard, "preflight", side_effect=lambda _state, _root: None if turned() else "off"):
            status, data, _ = self.post("/api/send", {"kind": "answer", "lang": "en", "note": "", "body": "Look at this", "step": "act"})
            self.assertEqual(status, 200, data)
            self.assertEqual([item["config"] for item in turned()], [{"canvasesEnabled": True}])
            self.assertTrue(until(lambda: [item for item in self.actions() if item.get("type") == "chat/turnStarted"]), self.actions())
            self.assertNotIn("guard", self.vs.chat_of(TASK))  # nothing was refused: no row says it
            status, data, _ = self.post("/api/send", {"kind": "answer", "lang": "en", "note": "", "body": "Again", "step": "act"})
            self.assertEqual(len(turned()), 1)  # asked once, not at every send

    def test_a_host_that_keeps_extensions_off_is_asked_once_a_minute_and_the_row_says_why(self) -> None:
        from modules.task import judgeguard

        plain = mock.patch.object(vslink.VsLink, "presence_of", None, create=True)
        plain.start()
        self.addCleanup(plain.stop)
        self.vs.presence_of = lambda _session: {"state": "connected", "since": 1.0}
        turned = lambda: [item for item in self.actions() if item.get("type") == "root/configChanged"]  # noqa: E731
        with mock.patch.object(judgeguard, "preflight", return_value="off"):
            for _ in range(2):
                status, data, _ = self.post("/api/send", {"kind": "answer", "lang": "en", "note": "", "body": "Look at this", "step": "act"})
                self.assertEqual((status, data["error"]), (409, messages.text("send.refused.unguarded")))
            self.assertEqual(len(turned()), 1)  # the second send did not ask again
            self.assertEqual(self.vs.chat_of(TASK)["guard"]["why"], "off")

    def test_a_second_press_of_turn_on_and_send_after_the_chat_was_made_is_not_a_refusal(self) -> None:
        """1.9.2 (F2): the double request of the first task: the second press found no refused task of that name (the first had made the chat) and answered "does not offer that setting", a false "Not done"."""
        name = "fresh-load"
        with mock.patch.object(self.vs, "waiting_names", return_value=[name]):
            status, data, _ = self.post("/api/guardon", {"task": name})
        self.assertEqual((status, data["result"]), (200, {"guard": "on", "made": True}), data)
        status, data, _ = self.post("/api/guardon", {"task": "nobody-made-this"})
        self.assertEqual((status, data["error"]), (409, messages.text("send.refused.setting")))

    def test_turn_on_and_send_sends_the_message_the_guard_refused(self) -> None:
        self.refused_then_asked_again(False)

    def test_check_again_sends_the_message_the_guard_refused_without_touching_the_setting(self) -> None:
        self.refused_then_asked_again(True)

    def test_try_again_after_a_stopped_turn_sends_a_short_go_on(self) -> None:
        from modules.task import judgeguard

        plain = mock.patch.object(vslink.VsLink, "presence_of", None, create=True)  # the board tests put a descriptor there that ignores what is set (test_boardserve.NoGuard)
        plain.start()
        self.addCleanup(plain.stop)
        self.vs.presence_of = lambda _session: {"state": "connected", "since": 1.0}
        with mock.patch.object(judgeguard, "preflight", return_value=None):
            status, data, _ = self.post("/api/guardon", {"check": True, "again": True})
        self.assertEqual((status, data["result"]), (200, {"guard": "on", "sent": True}), data)
        self.assertTrue(until(lambda: [item for item in self.actions() if item.get("type") == "chat/turnStarted"]), self.actions())
        self.assertTrue([item["message"]["text"] for item in self.actions() if item.get("type") == "chat/turnStarted"][0].endswith(boardserve.GO_ON))  # with `[ZH]` first when the reply language is Chinese

    def test_turn_on_and_send_for_a_refused_new_task_answers_done_though_it_has_no_folder_yet(self) -> None:
        """The lab copy: the button made the chat, and the page was told it failed (the board's log line looked for the task's folder, which a new task does not have yet)."""
        from modules.task import judgeguard

        plain = mock.patch.object(vslink.VsLink, "presence_of", None, create=True)
        plain.start()
        self.addCleanup(plain.stop)
        self.vs.presence_of = lambda _session: {"state": "connected", "since": 1.0}
        made = {"name": "fresh-one", "kind": "rca", "source": "s", "lang": "en", "permission": "p", "model": {"id": "m1"}, "text": "do it", "session": "ahp-session:/fresh", "stage": "refused",
                "error": "off", "made_at": "x", "stage_at": "x", "stage_clock": 0}
        with self.vs.lock:
            self.vs.created.append(made)
            self.vs.guards["fresh-one"] = {"state": "off", "why": "off", "at": "x", "call": ""}
        with mock.patch.object(judgeguard, "preflight", return_value=None), mock.patch.object(vslink.VsLink, "remake", return_value=True) as remade:
            status, data, _ = self.post("/api/guardon", {"task": "fresh-one", "check": True})
        self.assertEqual((status, data.get("result")), (200, {"guard": "on", "made": True}), data)
        remade.assert_called_once_with("fresh-one")
        self.assertEqual(boardserve.shown_name(self.root, "fresh-one"), "fresh-one")

    def test_turn_on_and_send_needs_a_paired_browser_and_a_task_or_a_refused_new_one(self) -> None:
        status, data, _ = self.request("POST", "/api/guardon", {"task": "job1"})
        self.assertEqual((status, data.get("unpaired")), (403, True))
        status, data, _ = self.post("/api/guardon", {"task": "no-such-task"})
        self.assertEqual((status, data["error"]), (409, messages.text("send.refused.setting")))

    def test_the_mode_only_goes_back_to_interactive(self) -> None:
        with mock.patch.object(self.vs, "chat_options", return_value=self.options()):
            before = len(self.actions())
            for mode in ("plan", "autopilot"):
                status, data, _ = self.post("/api/chatconfig", {"mode": mode})
                self.assertEqual((status, data["error"]), (409, messages.text("send.refused.setting")))
            self.assertEqual(len(self.actions()), before)
            status, data, _ = self.post("/api/chatconfig", {"mode": "interactive"})
        self.assertEqual(status, 200, data)
        self.assertEqual(self.told(), {"type": "chat/configChanged", "config": {"mode": "interactive"}})

    def test_the_panel_offers_no_native_mode_and_shows_one_set_in_vs_code(self) -> None:
        desk = source("desk.js")
        self.assertNotIn('hostSetting("mode"', desk)
        self.assertIn('found.value === "interactive") { leavingMode = false; return null; }', desk)
        self.assertIn('{task: desk.name, mode: "interactive"}', desk)

    def test_the_panel_has_no_permission_select_and_the_guard_uses_the_cards_that_were_there(self) -> None:  # hook extension, stage 2
        desk, common, lobby = source("desk.js"), source("common.js"), source("lobby.js")
        self.assertNotIn("hostSetting", desk)
        self.assertNotIn("desk.set.permission", desk)
        self.assertNotIn("desk.set.permission", messages.table("en"))
        self.assertIn('STAGES = {reopen: ["asking", "sent", "judge", "opening"], newchat: ["asking", "sent", "judge", "opening"], after: ["asking", "sent", "judge"]}', desk)  # A: one step more in the stage line
        self.assertIn('"desk.guard.nostart.title" : "desk.guard.notsent.title"', desk)  # B1, B2: the yellow card of the late start has its own title
        self.assertIn('t("desk.guard.stopped.title")', desk)  # C: the red bar
        self.assertIn('guardCode() === "unjudged") return null', desk)  # D: Copilot's own question about a call nobody judged is not drawn
        self.assertIn('ACTIONS.call("/api/guardon"', desk)
        self.assertIn('t("waits.notsent")', common)  # the List's tag
        self.assertIn('["off", "nostart"].includes(guard.state)) { const node = tag(t("waits.notsent"), "hot")', common)  # B1 and B2 are the yellow tag, as the yellow card; only C is red
        self.assertIn('stage === "judge" ? t("waits.stage.judge")', lobby)  # a new task in the judge step
        self.assertIn('ACTIONS.call("/api/guardon", Object.assign({task: item.name}, turnOn ? {} : {check: true}, again ? {again: true} : {})', lobby)  # B1 for a new task: the refused row has the one button too
        self.assertIn('if (guarded && !ownSlots && typeof ACTIONS !== "undefined") node.append(makingGuard(item));', lobby)  # 1.9.2 (F2): the list row holds its own button; the marks add it only where the row has none

    def test_nothing_changes_without_a_paired_browser(self) -> None:
        for path in ("/api/chatconfig", "/api/undo"):
            status, data, _ = self.request("POST", path, {"task": "job1", "mode": "plan"})
            self.assertEqual((status, data.get("unpaired")), (403, True), path)

    def test_the_last_message_is_taken_back_with_its_words(self) -> None:
        turns = [{"id": "t1", "message": {"text": "first", "origin": {"kind": "user"}}, "responseParts": [], "state": "complete"},
                 {"id": "t2", "message": {"text": "[ZH] second", "origin": {"kind": "user"}, "attachments": [{"label": "a.png"}]}, "responseParts": [], "state": "complete"}]
        self.state = {**self.state, "turns": turns, "activeTurn": None}
        status, data, _ = self.post("/api/undo", {})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["result"], {"text": "second", "lang": "zh", "files": ["a.png"]})
        self.assertEqual(self.told(), {"type": "chat/truncated", "turnId": "t1"})

    def test_the_only_message_takes_the_whole_chat_back(self) -> None:
        self.state = {**self.state, "turns": [{"id": "t1", "message": {"text": "first"}, "responseParts": []}], "activeTurn": None}
        self.assertEqual(self.post("/api/undo", {})[0], 200)
        self.assertEqual(self.told(), {"type": "chat/truncated"})

    def rewound(self, text: str = "plan then") -> Dict[str, Any]:
        """A restore point of job1 with PLAN.md as `text`, then PLAN.md changed and a file added; the chat: one turn before the message, the message, one after it."""
        from modules.task import rewind

        base = self.root / TASK
        (base / "PLAN.md").write_text(text, encoding="utf-8")
        point = rewind.take(self.root, TASK, tasks.read(self.root, TASK)["session_id"])
        (base / "PLAN.md").write_text("plan later", encoding="utf-8")
        (base / "later.md").write_text("came later", encoding="utf-8")
        at = rewind.seconds(point["at"])
        stamp = lambda moment: __import__("datetime").datetime.fromtimestamp(moment, __import__("datetime").timezone.utc).isoformat().replace("+00:00", "Z")  # noqa: E731
        turns = [{"id": "t1", "startedAt": stamp(at - 600), "message": {"text": "first", "origin": {"kind": "user"}}, "responseParts": [], "state": "complete"},
                 {"id": "t2", "startedAt": stamp(at - 2), "message": {"text": "[ZH] redo this", "origin": {"kind": "user"}, "attachments": [{"label": "a.png"}]}, "responseParts": [], "state": "complete"},
                 {"id": "t3", "startedAt": stamp(at + 300), "message": {"text": "then this", "origin": {"kind": "user"}}, "responseParts": [], "state": "complete"}]
        self.state = {**self.state, "turns": turns, "activeTurn": None}
        return point

    def test_a_rewind_shows_what_changes_then_puts_the_files_back_and_cuts_the_chat_before_the_message(self) -> None:
        """1.6.109: back to before a message of the person: its restore point for the files, its turn for the chat."""
        point = self.rewound()
        status, data, _ = self.post("/api/rewind", {"seq": point["seq"], "step": "preview"})
        self.assertEqual(status, 200, data)
        self.assertEqual((data["result"]["turns"], data["result"]["back"], data["result"]["removed"]), (2, ["PLAN.md"], ["later.md"]))
        self.assertEqual(self.actions(), [], "a preview changes nothing")
        status, data, _ = self.post("/api/rewind", {"seq": point["seq"], "step": "act"})
        self.assertEqual(status, 200, data)
        self.assertEqual({key: data["result"][key] for key in ("text", "lang", "files", "back", "removed")}, {"text": "redo this", "lang": "zh", "files": ["a.png"], "back": 1, "removed": 1})
        self.assertEqual((self.root / TASK / "PLAN.md").read_text(encoding="utf-8"), "plan then")
        self.assertFalse((self.root / TASK / "later.md").exists())
        self.assertEqual(self.told(), {"type": "chat/truncated", "turnId": "t1"})  # the message and what came after it leave; the turn before it stays
        last = tasks.read(self.root, TASK)["events"][-1]
        self.assertEqual(last["what"], "rewind")
        self.assertTrue(last["detail"].endswith("[ZH] redo this · 2 turn(s) · 1 back · 1 aside"), last["detail"])  # the message's words, not a UTC time (hand test 2026-11-04)
        self.assertNotEqual(messages.text("event.rewind"), "event.rewind")  # the Task Record names it in words

    def test_a_rewind_whose_message_is_not_in_the_chat_changes_nothing(self) -> None:
        point = self.rewound()
        self.state = {**self.state, "turns": self.state["turns"][:1]}  # the message was taken out in VS Code
        status, data, _ = self.post("/api/rewind", {"seq": point["seq"], "step": "act"})
        self.assertEqual((status, data["error"]), (409, messages.text("send.refused.rewind-turn")))
        self.assertEqual((self.root / TASK / "PLAN.md").read_text(encoding="utf-8"), "plan later")
        self.assertEqual(self.actions(), [])

    def test_a_rewind_past_a_write_back_is_refused_and_the_rounds_say_why(self) -> None:
        from modules.task import chatrounds, rewind, task as task_ops

        point = self.rewound()
        with mock.patch.object(chatrounds, "listing", return_value=[{"n": 0, "at": point["at"], "head": "redo this", "tools": 0, "replies": 0, "seconds": None, "aiu": None}]):
            listed = self.post("/api/rounds", {"op": "list"})[1]["result"]["rounds"]
        self.assertEqual(listed[0]["rewind"], {"seq": point["seq"], "why": ""})
        with task_ops.locked(self.root, TASK) as data:
            task_ops.note(data, "promote", "feature/x")
        status, data, _ = self.post("/api/rewind", {"seq": point["seq"], "step": "preview"})
        self.assertEqual((status, data["error"]), (409, messages.text("desk.rewind.why.promote")))
        self.assertEqual(rewind.why_not(tasks.read(self.root, TASK), point, "another"), "chat")

    def test_the_rounds_have_the_rewind_icon_with_its_reason_as_the_tip(self) -> None:
        rounds, css = source("rounds.js"), source("rounds.css")
        self.assertIn('const back = tipped(h("button", {type: "button", class: "rd-rw"}, lineSvg(ICONS.rewind)), "rd-" + item.n + "-rewind", null);', rounds)  # an icon, the words in its tip (the person's rule, 2026-11-04)
        self.assertIn('const why = mark.why ? t("desk.rewind.why." + mark.why) : chatWhy();', rounds)
        self.assertIn('rec.back.classList.toggle("off", Boolean(why));', rounds)  # not `disabled`: a disabled button shows no tip
        self.assertNotIn("back.disabled", rounds)
        self.assertIn("event.preventDefault();", rounds)  # in the summary: the click must not open the round
        self.assertIn('{task, seq: item.rewind.seq, step: "preview"}', rounds)
        self.assertIn("grid-template-columns:var(--rd-t) var(--rd-r) 20px minmax(0,1fr) auto 24px", css)  # 1.9.2 (U7): a narrow window drops the kind icon; the rewind icon keeps its own column at the end of the row
        self.assertGreater(css.index("@media (max-width:600px)"), css.index(".rd-rw{flex:none;"))  # after the plain rule

    def test_the_rewind_tip_is_the_pages_card_on_hover_and_focus_and_says_what_goes_back_or_why_not(self) -> None:
        """Hand test 2026-11-04: the tip was a `title`, which the keyboard never shows and the browser draws late; it is the page's tip card now, as on the other marks.
        It counts the messages that leave, and says why when the chat is not idle: at work, a question waiting, or VS Code not linked."""
        rounds, status = source("rounds.js"), source("status.js")
        self.assertNotIn(".title = ", rounds)
        self.assertNotIn("title: tip", rounds)  # the time, credits and tools of a round use the card too
        self.assertIn('const tipped = (node, key, tip) => { node._tip = tip; node.setAttribute("data-tip", key); return node; };', rounds)
        self.assertIn('rec.back._tip = () => h("div", null, h("div", {class: "st-head"}, head), h("div", {class: "st-tx"}, body));', rounds)
        self.assertIn('const body = why || t("desk.rewind.tip", {n: after});', rounds)
        self.assertIn("paintBack(rec, item, leave.get(item.n));", rounds)
        self.assertIn('if (!(st.list[i].rewind && st.list[i].rewind.why === "harness")) count++;', rounds)  # the harness's message at the end of a round does not count
        self.assertIn('if (!(LIVE.data() || {}).bound) return t("desk.rewind.away");', rounds)
        self.assertIn('st.state === "busy" ? "desk.rewind.busy" : st.state === "input" ? "desk.rewind.input" : "desk.rewind.wait"', rounds)
        self.assertIn('found.plan === "lost" ? h("p", {class: "rw-plan"}, t("desk.rewind.plan")) : null', rounds)  # said only when it is so
        self.assertIn('found.req === "lost" ? h("p", {class: "rw-plan"}, t("desk.rewind.req")) : null', rounds)
        self.assertIn('node.style.left = "0px";\n    node.style.top = "0px";\n    const at = anchor.getBoundingClientRect()', status)  # measured at the left edge: never a thin column
        self.assertIn(".st-pop{position:fixed;z-index:1250;", source("status.css"))  # over the Terminal window (1200): the tip of a round was under it
        self.assertIn("align-items:center;justify-content:center;z-index:170}", source("page.css"))  # dialogs sit over the dock (160) and the reply pill
        self.assertIn(".tk-foot{padding-bottom:120px}", source("live.css"))  # room for the pill and the dock under the last line
        self.assertIn('.replace(/\\s*(\\.{3}|\\u2026)$/, "")', source("common.js"))  # a dialog title drops the dots of the button label
        self.assertIn('head(actionTitle(action), {tip: t("desk.send.hint"), sub: shownName(row)', source("chat.js"))  # (forms) the task's name is the line under the title
        for key in ("desk.rewind.off", "desk.rewind.input", "desk.rewind.wait", "desk.rewind.away", "desk.rewind.plan", "desk.rewind.req", "desk.rewind.outside", "desk.rewind.why.harness"):
            self.assertTrue(messages.text(key), key)

    def test_a_message_sent_after_a_rewind_gets_its_own_line(self) -> None:
        """Hand test 2026-11-04: after a rewind the next message took the place of the first message cut away, and its line kept the old words and time with the new numbers."""
        rounds = source("rounds.js")
        self.assertIn("if (rec && rec.item.at !== item.at) {", rounds)
        self.assertIn("rec.node.remove();\n        rec = null;", rounds)  # 1.9.2: the rows are placed in order afterwards (a time line), so the old node only goes

    def test_a_chat_with_nothing_to_take_back_says_so(self) -> None:
        self.state = {**self.state, "turns": [], "activeTurn": None}
        status, data, _ = self.post("/api/undo", {})
        self.assertEqual(status, 409, data)

    def busy(self, active: Dict[str, Any]) -> None:
        """The chat of job1 runs a turn, in the host's list and in the memory of the link. The link subscribes the chat a moment after it bound it: a busy machine is slower."""
        self.assertTrue(until(lambda: self.chat in self.vs.chats), "the chat was never subscribed")
        for item in self.items:
            item["status"] = ahp.IN_PROGRESS
        with self.vs.lock:
            for item in self.vs.sessions.values():
                item["status"] = ahp.IN_PROGRESS
            self.vs.chats[self.chat]["state"]["activeTurn"] = active

    def test_withdraw_stops_a_turn_that_runs_then_takes_it_back(self) -> None:
        """A message sent by mistake: one Withdraw stops the agent and takes the message out of its context (1.6.99). Before, the chat had to be idle."""
        first = {"id": "t1", "message": {"text": "first"}, "responseParts": [], "state": "complete"}
        self.busy({"id": "t2", "startedAt": "2026-11-03T10:00:00Z", "message": {"text": "sent by mistake"}, "responseParts": []})
        self.state = {**self.state, "turns": [first, dict(first, id="t2", message={"text": "sent by mistake"}, state="cancelled")], "activeTurn": None}  # what the host holds once stopped
        with mock.patch("modules.task.vslink.UNDO_WAIT", 0.2):
            status, data, _ = self.post("/api/undo", {})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["result"]["text"], "sent by mistake")
        self.assertTrue(until(lambda: "chat/truncated" in [item["type"] for item in self.actions()]))  # the host records what it was sent on its own thread
        cancel, cut = self.actions()[-2:]
        self.assertEqual((cancel["type"], cancel["turnId"], cut), ("chat/turnCancelled", "t2", {"type": "chat/truncated", "turnId": "t1"}))
        self.assertGreater(cancel["duration"], 0)  # without it the host does nothing

    def test_a_turn_that_does_not_stop_is_not_taken_back(self) -> None:
        running = {"id": "t2", "startedAt": "2026-11-03T10:00:00Z", "message": {"text": "x"}, "responseParts": []}
        self.busy(running)
        self.state = {**self.state, "activeTurn": running}
        with mock.patch("modules.task.vslink.UNDO_WAIT", 0.2):
            status, data, _ = self.post("/api/undo", {})
        self.assertEqual((status, data["error"]), (409, messages.text("send.refused.not-stopped")))
        self.assertNotIn("chat/truncated", [item["type"] for item in self.actions()])

    def test_a_message_can_wait_for_the_turn_and_be_taken_back(self) -> None:
        self.busy({"id": "t2", "startedAt": "2026-11-03T10:00:00Z", "message": {"text": "x"}, "responseParts": []})
        status, data, _ = self.post("/api/queue", {"text": "after this, write the test guide", "lang": "en"})
        self.assertEqual(status, 200, data)
        told = self.told()
        self.assertEqual((told["type"], told["kind"]), ("chat/pendingMessageSet", "queued"))
        self.assertIn("after this, write the test guide", told["message"]["text"])
        waiting = self.vs.live(".workspace/sandbox/tasks/job1")["queued"]
        self.assertEqual([item["id"] for item in waiting], [told["id"]])  # on the page at once
        self.count = len(self.actions())
        status, data, _ = self.post("/api/unqueue", {"id": told["id"]})
        self.assertEqual(status, 200, data)
        self.assertEqual(self.told(), {"type": "chat/pendingMessageRemoved", "kind": "queued", "id": told["id"]})
        self.assertIn("write the test guide", data["result"]["text"])
        self.assertEqual(self.vs.live(".workspace/sandbox/tasks/job1")["queued"], [])
        status, data, _ = self.post("/api/unqueue", {"id": told["id"]})
        self.assertEqual((status, data["error"]), (409, messages.text("send.refused.queue-gone")))
        self.assertIn("queue", [item["what"] for item in tasks.read(self.root, ".workspace/sandbox/tasks/job1")["events"]])

    def test_a_steer_is_on_the_page_at_once_and_goes_when_it_is_taken(self) -> None:
        """F5: a message sent into the running turn shows as sent until the agent takes it; the queue panel does not list it."""
        task = ".workspace/sandbox/tasks/job1"
        self.busy({"id": "t2", "startedAt": "2026-11-03T10:00:00Z", "message": {"text": "x"}, "responseParts": []})
        status, data, _ = self.post("/api/steer", {"text": "use the other table", "lang": "en"})
        self.assertEqual(status, 200, data)
        told = self.told()
        self.assertEqual(told["kind"], "steering")
        found = self.vs.live(task)
        self.assertEqual([(item["id"], item["text"]) for item in found["steering"]], [(told["id"], told["message"]["text"])])
        self.assertEqual(found["queued"], [])
        with self.vs.lock:  # the agent took it: the running turn's own message holds the words
            held = self.vs.chats[self.chat]
            held["state"]["activeTurn"] = {"id": "t3", "message": {"text": " " + told["message"]["text"] + " "}, "responseParts": []}
            held["rev"] += 1
        self.assertEqual(self.vs.live(task)["steering"], [])

    def test_a_steer_that_was_not_taken_does_not_linger(self) -> None:
        task = ".workspace/sandbox/tasks/job1"
        self.busy({"id": "t2", "startedAt": "2026-11-03T10:00:00Z", "message": {"text": "x"}, "responseParts": []})
        self.post("/api/steer", {"text": "change of plan", "lang": "en"})
        self.assertEqual(len(self.vs.live(task)["steering"]), 1)
        with self.vs.lock:  # the turn ends without taking it
            ahp.reduce_chat(self.vs.chats[self.chat]["state"], {"type": "chat/turnComplete", "turnId": "t2", "duration": 5})
            self.vs.chats[self.chat]["state"]["activeTurn"] = None
            self.vs.chats[self.chat]["rev"] += 1
        self.assertEqual(ahp.steering(self.vs.chats[self.chat]["state"]), [])
        self.assertEqual(self.vs.live(task)["steering"], [])

    def test_a_queue_needs_a_turn_that_runs(self) -> None:
        """A queue is for a turn that runs; one pressed in the second the turn ended goes as a message instead of being lost (1.9.2, F3)."""
        status, data, _ = self.post("/api/queue", {"text": "later", "lang": "en"})
        self.assertEqual((status, data["result"]["as"]), (200, "message"), data)
        self.assertNotIn("chat/pendingMessageSet", [item["type"] for item in self.actions()])
        self.assertIn("chat/turnStarted", [item["type"] for item in self.actions()])

    def test_try_again_runs_a_turn_that_ended_in_an_error_the_host_can_retry(self) -> None:
        failed = {"id": "t9", "message": {"text": "go"}, "state": "error", "responseParts": [{"kind": "error", "message": "rate limited", "resumable": False}]}
        with self.vs.lock:
            self.vs.chats[self.chat]["state"]["turns"] = [failed]
        status, data, _ = self.post("/api/resume", {})
        self.assertEqual((status, data["error"]), (409, messages.text("send.refused.no-retry")))
        self.assertFalse(self.vs.live(".workspace/sandbox/tasks/job1")["retry"])
        with self.vs.lock:
            failed["responseParts"][0]["resumable"] = True
        self.assertTrue(self.vs.live(".workspace/sandbox/tasks/job1", "")["retry"] if "retry" in self.vs.live(".workspace/sandbox/tasks/job1", "") else False)
        status, data, _ = self.post("/api/resume", {})
        self.assertEqual(status, 200, data)
        self.assertEqual(self.told(), {"type": "chat/turnResume", "turnId": "t9"})

    def test_an_idle_chat_in_vs_code_wins_over_the_hook_log(self) -> None:
        """1.6.105: the hook log said the agent was at work (a subagent whose end was never recorded counts for 30 minutes), while VS Code said the chat waited for the person: every
        button was grey and the server refused, and the person could only wait or use the terminal."""
        self.agent_at_work()
        self.assertTrue(tasklife.at_work(self.root, tasks.read(self.root, TASK)))
        row = next(item for item in self.request("POST", "/api/board", {})[1]["rows"] if item["task"] == TASK)
        self.assertEqual((row["chat"]["state"], row["active"]), ("idle", False))
        self.assertNotEqual(row["state"], "working")
        self.assertEqual(self.request("POST", "/api/act", {"action": "pause", "task": TASK}, cookie=self.cookie)[0], 200)
        self.assertEqual(self.request("POST", "/api/act", {"action": "resume", "task": TASK}, cookie=self.cookie)[0], 200)
        self.busy({"id": "t2", "startedAt": "2026-11-03T10:00:00Z", "message": {"text": "x"}, "responseParts": []})  # now VS Code says it works too
        self.agent_at_work()
        status, data, _ = self.request("POST", "/api/act", {"action": "pause", "task": TASK}, cookie=self.cookie)
        self.assertEqual((status, data["error"]), (409, messages.text("serve.busy")))

    def test_a_row_is_put_right_only_by_a_bound_chat_that_runs_no_turn(self) -> None:
        def row(chat: Dict[str, Any]) -> Dict[str, Any]:
            return {"state": "working", "active": True, "status": "open", "paused_since": "", "waiting_why": "promote", "held": True, "chat": chat}
        fixed = row({"bound": True, "state": "idle"})
        self.assertTrue(boardserve.trust_chat(fixed))
        self.assertEqual((fixed["state"], fixed["active"]), ("waiting", False))
        self.assertEqual(boardserve.trust_chat(row({"bound": True, "state": "error"})), True)
        self.assertEqual(boardserve.trust_chat(row({"bound": True, "state": "input"})), True)  # waiting for the person's answer is not at work (1.7.20)
        for chat in ({"bound": True, "state": "busy"}, {"bound": False, "why": "no-chat"}, {}):
            same = row(chat)
            self.assertFalse(boardserve.trust_chat(same), chat)
            self.assertEqual(same["state"], "working")

    def test_the_new_routes_need_a_paired_browser(self) -> None:
        for path in ("/api/queue", "/api/unqueue", "/api/resume"):
            status, data, _ = self.request("POST", path, {"task": "job1", "text": "x"})
            self.assertEqual((status, data.get("unpaired")), (403, True), path)


class NewTaskFileTests(CreateCase):
    def fields(self, **more: Any) -> Dict[str, Any]:
        return {"step": "act", "name": "with-files", "kind": "qa", "source": "", "text": "Look at this", "model": "", "thinking": "", "lang": "en", "permission": "allow-all", "domains": [], **more}

    def test_files_go_with_the_first_message_and_only_their_names_are_kept(self) -> None:
        status, data, _ = self.request("POST", "/api/create", self.fields(attachments=[{"name": "shot.png", "type": "image/png", "data": encoded(b"png")}]), cookie=self.cookie)
        self.assertEqual(status, 200, data)
        self.assertTrue(until(lambda: any(message.get("method") == "dispatchAction" for message in self.host.seen)))
        sent = [message["params"]["action"] for message in self.host.seen if message.get("method") == "dispatchAction"][-1]
        self.assertEqual(sent["message"]["attachments"][0]["label"], "shot.png")
        self.assertEqual(self.vs.created[-1]["files"], [{"name": "shot.png", "type": "image/png", "bytes": 3}])
        self.assertNotIn(encoded(b"png"), json.dumps(self.vs.created))
        self.assertNotIn(encoded(b"png"), json.dumps(list(self.vs.chats.values())))

    def test_a_refused_file_makes_no_chat(self) -> None:
        status, data, _ = self.request("POST", "/api/create", self.fields(attachments=[{"name": "a", "data": "!"}]), cookie=self.cookie)
        self.assertEqual((status, data["error"]), (409, messages.text("send.refused.file-bad")))
        self.assertNotIn("createSession", [message.get("method") for message in self.host.seen])


class PageTests(unittest.TestCase):
    def test_a_redraw_gives_a_text_box_back_its_place_its_focus_and_its_caret(self) -> None:
        """1.6.107: a picture pasted into the results redrew the page, and the box started again at its top, with no focus: a long text had to be scrolled down again each time."""
        desk = source("desk.js")
        for key in ('"data-keep": "inbox.text"', '"data-keep": "inbox.ran"', '"data-keep": "inbox.env"', '"data-keep": "file-edit." + item.path', '"data-keep": "intake.edit." + edit.path'):
            self.assertIn(key, desk)
        self.assertIn('{key: (field.dataset && field.dataset.keep) || "", place: fieldPlace(field), value: field.value, start: field.selectionStart, end: field.selectionEnd', desk)
        self.assertIn("again.setSelectionRange(typing.start, typing.end, typing.way)", desk)
        self.assertLess(desk.index("again.setSelectionRange(typing.start"), desk.index("for (const node of app.querySelectorAll(\"[data-keep]\")) if (kept.has"))  # the caret first: the box's own scroll is put back after it

    def test_see_what_moves_shows_a_wait_and_holds_its_buttons(self) -> None:
        """1.6.109: an old copy of many files took a while to read, and the click showed nothing. The window is in Settings, Advanced (O5)."""
        settings = source("settings.js")
        self.assertIn('const end = busy("setup.older.looking");', settings)
        self.assertIn('const end = busy("setup.older.carrying");', settings)
        self.assertIn("path.disabled = look.disabled = apply.disabled = true;", settings)
        self.assertEqual(settings.count("(error) => { end(); put(out, errorText(error)); }"), 2)  # an error gives the buttons back
        # what came over: the numbers, the groups, the lists folded
        self.assertIn('folded("setup.older.failed.n", found.failed)', settings)
        self.assertNotIn("setup.older.failed\"", settings)  # no red line for each failed file

    def test_earlier_rounds_show_the_last_five_and_fold_the_rest(self) -> None:
        """1.6.108: every earlier round was drawn, and scrolling up drew more, so the Live tab grew with the chat. One button opens the folded ones and folds them again."""
        rounds = source("rounds.js")
        self.assertIn("const SHOWN = 5;", rounds)
        self.assertIn("const list = st.open ? st.list : st.list.slice(-SHOWN);", rounds)
        self.assertIn('more.addEventListener("click", () => { st.open = !st.open; paint(); });', rounds)
        self.assertNotIn("IntersectionObserver", rounds)  # scrolling to the button no longer opens more
        self.assertIn("if (!keep.has(node)) node.remove();", rounds)  # a folded round leaves the page (and its day tag and gap with it); its node is kept for later
        self.assertIn('t(st.open ? "desk.rounds.fold" : "desk.rounds.more", {n: older})', rounds)
        # the browser keeps the reading place itself; moving the page too sent it twice as far
        self.assertIn("if (above && !ANCHORS) window.scrollBy(", rounds)

    def test_a_row_draws_steer_once(self) -> None:
        """1.6.104: a task that waited for something with no button of its own while its agent worked had Steer as its first button and again among the words to the agent."""
        board = source("board.js")
        self.assertIn("const hot = items.find((item) => isHot(row, item) && !TALK.includes(item.action) && !needsChat(row, item.action));", board)  # (front-end rework) steer and stop are in the row's menu, once
        self.assertEqual(board.count("TALK.includes"), 1)

    def test_the_panel_is_moved_by_its_header_and_sized_by_its_edges_and_the_place_is_kept(self) -> None:
        """1.6.103: the panel covered the messages it answers, so it had to be shut and opened again and again."""
        reply, css = source("reply.js"), source("live.css")
        self.assertIn('["n", "s", "e", "w", "ne", "nw", "se", "sw"].map((edge) => h("div", {class: "rp-edge rp-" + edge', reply)
        self.assertIn('head.addEventListener("pointerdown", (event) => follow(event, ""));', reply)
        self.assertIn('const left = !edge ? start.left + dx : edge.includes("w") ? start.right - width : start.left;', reply)  # the side not dragged stays
        self.assertIn("localStorage.setItem(PLACE, JSON.stringify(place))", reply)
        self.assertIn('head.addEventListener("dblclick"', reply)  # put back
        self.assertIn(".rp.placed{transform:none;bottom:auto;max-height:none}", css)
        self.assertIn("display:flex;flex-direction:column;overflow:visible;", css)  # a clip would take the rounded corners away from the grips
        self.assertIn("@media (max-width:600px){.rp-edge{display:none}", css)

    def test_every_dialog_that_sends_to_an_agent_offers_the_model(self) -> None:
        """1.6.101: a task's chat (go on, New task, Learn) has no Copilot Fusion by default, and the results, Ask agent, an approval and the close message can change the model too."""
        chat = source("chat.js")
        self.assertIn("function modelPick(task, opts)", chat)
        self.assertIn('const pick = (task ? (state.current.id ? state.current : remembered()) : found.small) || {};', chat)  # a task: its own model, else the last one picked; a one-off: the server's default
        self.assertIn('return ask("/api/setting", {task, id: model.value, thinking: level.value, context}, {act: "setting"})', chat)  # a pick for a task is kept on the task
        self.assertIn("const last = remembered();", chat)  # New task starts on the model last picked for a task
        for name, used in (("chat.js", "const pick = modelPick(row.name, {button: true, think: row.think});"), ("dock.js", 'CHAT.modelPick(task || "")'), ("run.js", "CHAT.modelPick(task)"), ("serve.js", "CHAT.modelPick(row.name, {button: true"), ("desk.js", "CHAT.modelPick(desk.name)")):  # round 3: the row's `think` says whether the brain slider stands there instead (test_brain_front)
            text = source(name)
            self.assertIn(used, text, name)
            self.assertIn("pick.apply()", text, name)  # the pick is kept before the message goes

    def test_every_model_pick_offers_the_context_sizes_of_the_model(self) -> None:
        """1.6.109: New task and every dialog with a model pick have Context, shown only for a model with more than one size; a one-off chat names it, a task keeps it."""
        chat = source("chat.js")
        self.assertIn("function sizePick(select, holder)", chat)
        self.assertIn("holder.hidden = list.length < 2;", chat)
        self.assertIn("if (!task) return {model: model.value, thinking: level.value, ...(context ? {context} : {})};", chat)
        self.assertIn("sizes.same(of(model.value), state.current.context)) return {};", chat)  # a task is written to only when the pick changed
        self.assertIn("{model: model.value, thinking: thinking.value, context: sizes.chosen()}), lang: state.lang", chat)  # New task: the three picks go when the person picks (Harness cost optimization off), the level when the harness does
        self.assertIn('field(t("board.new.context"), room, errs.context', chat)  # (forms) the three fields stay in their row: one size is a dimmed field, not a hidden one
        self.assertIn(".new-field[hidden],.model-pick select[hidden]{display:none}", source("page.css"))

    def test_the_persons_words_have_one_place(self) -> None:
        serve = source("serve.js")
        self.assertIn('if (item.action === "answer" || item.action === "steer") return speak(row);', serve)
        self.assertIn('sessionStorage.setItem("harness.reply", row.name)', serve)
        self.assertNotIn("function steer(", source("chat.js"))

    def test_stop_withdraw_and_try_again_are_beside_the_pill_on_every_tab(self) -> None:
        reply = source("reply.js")
        self.assertIn('const bar = h("div", {class: "rp-bar"}, pill, halt, back, again);', reply)
        self.assertIn("document.body.append(h(\"div\", {class: \"rp-fade\", \"aria-hidden\": \"true\"}), bar, panel, skillMenu);", reply)
        self.assertIn('halt.hidden = state !== "busy"', reply)
        self.assertIn('back.hidden = !info.show || !live || !["busy", "idle", "input", "error"].includes(state)', reply)  # a message sent by mistake is taken back while the agent works too
        self.assertIn("again.hidden = !info.show || !live || !live.retry;", reply)
        self.assertIn('later.hidden = now.kind !== "steer";', reply)  # Queue only while the agent works

    def test_a_file_comes_by_the_button_a_paste_or_a_drop(self) -> None:
        chat = source("chat.js")
        for way in ('picker.addEventListener("change"', 'box.addEventListener("paste"', 'node.addEventListener("drop"'):
            self.assertIn(way, chat)
        self.assertIn('data.getData("text/plain")', chat)  # words are pasted as words
        self.assertIn("CHAT.fileTray(box, said,", source("reply.js"))
        self.assertIn("const files = fileTray(text, said,", chat)  # New task has the same part
        self.assertIn("attachments: files.list()", chat)
        limits = re.search(r"MAX_FILES = (\d+), MAX_FILE = 10 \* 1024 \* 1024, MAX_TOTAL = 20 \* 1024 \* 1024", chat)
        self.assertEqual(int(limits.group(1)), chatsend.MAX_FILES)
        self.assertEqual((chatsend.MAX_FILE, chatsend.MAX_FILES_TOTAL), (10 * 1024 * 1024, 20 * 1024 * 1024))

    def test_a_task_that_waits_is_not_called_idle(self) -> None:
        self.assertIn('waits = asked || state === "input" || (state === "idle" && st.needs.length > 0);', source("live.js"))

    def test_the_stream_is_drawn_by_the_drawing_of_the_documents(self) -> None:
        self.assertIn('LIVE.drawing(withPlaces)', source("desk.js"))  # 1.9.8: the documents' drawing, with the task's files as links
        self.assertIn('try { return blocks(list); }', source("desk.js"))
        self.assertIn('st.draw(item.blocks)', source("live.js"))

    def test_the_header_says_the_link_and_the_pairing_and_the_line_only_what_needs_the_person(self) -> None:
        board, serve, desk = source("board.js"), source("serve.js"), source("desk.js")
        self.assertIn('list.push({n: t("br.sys.host")', board)  # (front-end rework) the link and the pairing are lines of the systems plug's card
        self.assertIn('list.push({n: t("br.sys.pair")', board)
        self.assertIn("SERVE.banner(true)", board)
        self.assertIn("SERVE.pairMark(true)", desk)
        self.assertIn("kpis.after(banner(true));", serve)
        self.assertIn("(paired && node.dataset.quiet)", serve)  # paired, nothing wrong: the line is empty
        self.assertIn("node.hidden = !node.textContent;", serve)
        self.assertIn("stale ?", serve)  # old code still says so in the line

    def test_the_line_under_the_name_is_short_and_a_card_says_the_rest(self) -> None:
        desk = source("desk.js")
        self.assertNotIn("desk.subtitle", desk)
        # front-end rework (F2): the line is the stages, the TODO, the time and the credits; the kind, tier, round and last change are the card of the name
        self.assertIn('Status.card(h("span", {class: "tk-num"}, icon(CLOCK, 13), h("b", null, known ? clock(brief.active_s) : "-")), card, t("desk.rw.time.title"))', desk)
        self.assertIn('stampFact(t("desk.fact.changed"), desk.updated_at)', desk)
        self.assertIn(".tk-num svg{width:13px;height:13px", source("desk.css"))  # an icon with no size in the style fills its box

    def test_the_costs_are_said_where_they_are_chosen(self) -> None:
        desk = source("desk.js")
        self.assertIn('t("desk.sa.rv.n.tip") + "\\n\\n" + t("desk.rv.cost")', source("subagents.js"))  # (Subagents window) the cost is in the hover of "Passes in a row", where the number is chosen
        self.assertIn('t("desk.rv.cost")', desk[desk.index("function openTaskSettings()"):])  # and in the hover of the Subagents line of This task
        self.assertIn("switching.hidden = !(from && to && from !== to);", desk)  # only a model other than the one the chat runs on
        self.assertIn('save(pick.value, "", 0); warnSwitch();', desk)
        self.assertIn('title: t("desk.set.thinking.hint")', desk)  # (forms F34) the hint is the hover card of Thinking and of the model button
        self.assertIn('level === "medium" ? t("desk.set.thinking.recommended", {level}) : level', source("common.js"))
        for page in (desk, source("chat.js")):
            self.assertIn("thinkingLabel(", page)

    def test_the_context_warns_in_two_steps(self) -> None:
        desk = source("desk.js")
        self.assertIn('(percentNow > 70 ? "hot" : percentNow >= 50 ? "warm" : "")', (WEB / "common.js").read_text(encoding="utf-8"))  # 1.9.5: one ring for the head and the list rows (common.js)  # 1.9.2 (U1): grey under 50 %, amber from 50 %, red over 70 %
        self.assertIn('t("desk.ctx.level." + level)', (WEB / "common.js").read_text(encoding="utf-8"))  # 1.9.5: the panel is common.js's
        self.assertIn('(over ? " bad" : finite(meter.notice) && meter.percent > meter.notice ? " warn" : "")', source("status.js"))

    def test_a_long_chat_can_go_on_in_a_new_chat_beside_compact(self) -> None:
        """1.6.109: the context card offers both ways out, and only while the chat is idle; the new chat is the one Go on makes, bound to the task at once."""
        desk = source("desk.js")
        self.assertIn('box.append(h("div", {class: "tk-cx-go"}, first, second));', (WEB / "common.js").read_text(encoding="utf-8"))  # 1.9.5: the panel is common.js's (the list rows open it too)  # 1.9.2 (N6): in the panel of the ring, always
        common = (WEB / "common.js").read_text(encoding="utf-8")
        start = common.index("function newChatButtonFor(task, chat, extra)")
        button = common[start:common.index("\n}\n", start)]
        self.assertIn('"aria-disabled": idle ? null : "true"', button)  # two agents must not work on one task at once (1.9.2: greyed, with its reason as a hover)
        self.assertIn("chatGoOn(task)", button)
        for language in ("en", "zh"):
            table = messages.table(language)
            for level in ("warm", "hot"):
                self.assertIn(table["desk.newchat.go"].lower(), table["desk.ctx.level." + level].lower(), language)  # the warning names both ways out

    def test_independent_review_is_set_on_the_task_page_and_not_with_a_message(self) -> None:
        desk = source("desk.js")
        self.assertNotIn("set-checks", desk)  # the reply panel has no 0 to 5
        self.assertIn("openTaskSettings()", desk)  # front-end rework (F8): the This task window, whose Subagents line opens the Subagents window
        self.assertIn('ACTIONS.call("/api/act", {action: "review set", task: ctx.task, n: S.rv, step: "act"}, {act: "review set"})', source("subagents.js"))  # the command of a terminal, not text in a prompt
        self.assertNotIn("[review]", messages.text("desk.rv.hint"))

    def test_independent_review_stays_at_the_head_of_an_earlier_round(self) -> None:
        desk = source("desk.js")
        start = desk.index("function openSubagents(preset)")
        button = desk[start:desk.index("\n  }\n", start)]
        self.assertIn('can: live && Boolean(info) && SERVE.runs("review set") && (full.status === "open" || (closed && !desk.past))', button)  # the task's setting: an earlier round is no reason to hide it (1.8.18: a closed task sets its checks after the close, not in an earlier round)
        self.assertIn("const info = full.settings", button)  # an earlier round is drawn as closed; the task is not
        self.assertIn('desk.past ? t("desk.rv.current", {round: full.round})', desk)  # the section's hover says it sets the current round
        self.assertIn('ui.chips = slot("div", "tk-hchips");', desk)  # the window opens from the head, on an earlier round too
        self.assertIn("{round: number, review: found.marks || null, steps:", desk)  # the pill beside the ribbon: the checks of that round, as it ended
        self.assertIn('review.stamp ? t("desk.checks.done", {passes, n: review.n})', source("status.js"))  # passed often enough: the hover says done
        for language in ("en", "zh"):
            self.assertIn("{round}", messages.table(language)["desk.rv.current"], language)

    def test_a_new_model_fills_thinking_and_context_at_once(self) -> None:
        desk = source("desk.js")
        self.assertIn('fillFor(pick.value, "", 0); save(pick.value, "", 0);', desk)  # the row is not drawn again while its control has the focus
        self.assertIn("sizes.some((item) => item.id === size) ? size :", desk)  # a size of another model never stays

    def test_working_is_written_on_the_key_that_was_pressed(self) -> None:
        """1.9.x (walk 3b, item 5): Save draft and Queue used to write "Working…" on Send/Steer while the pressed key only went grey."""
        page = source("reply.js")
        self.assertIn('mine.busy && mine.by === "go" ? t("board.serve.working") : text', page)
        self.assertIn('mine.busy && mine.by === "save" ? t("board.serve.working") : t("desk.reply.draft")', page)
        self.assertIn('mine.busy && mine.by === "later" ? t("board.serve.working") : t("desk.reply.queue")', page)
        self.assertIn('mine.busy = true; mine.by = "save";', page)
        self.assertIn('mine.busy = true; mine.by = queue ? "later" : "go";', page)

    def test_a_new_call_clears_the_reason_of_the_one_before(self) -> None:
        """Item 7: Approve (the card's, the connection buttons', the batch box's) wipes the old red reason when the new call starts."""
        desk, batch = source("desk.js"), source("batch.js")
        self.assertIn('yes.disabled = true; yes.textContent = t("board.serve.working");\n      said.replaceChildren();', source("callview.js"))  # the card's row is callview.js's (the task page and the Super view)
        self.assertIn('opens.forEach((one) => { one.disabled = true; }); yes.disabled = true;\n      said.replaceChildren();', source("callview.js"))
        self.assertIn('st.said = ""; said.replaceChildren();  // the reason of the call before', batch)

    def test_not_yet_is_off_while_accept_runs_and_on_again_when_it_ends(self) -> None:
        """Item 6: the card's Not yet follows the accept call (`SERVE.running`), with no "Working…" word on it."""
        desk = source("desk.js")
        self.assertIn('disabled: notOpen() && !SERVE.running(desk.name, "accept") ? null : "disabled"', desk)
        self.assertIn('not.disabled = !notOpen() || busy; if (busy && not.isConnected) setTimeout(guard, 200);', desk)
        self.assertIn('if (yes) yes.addEventListener("click", () => setTimeout(guard, 0));', desk)

    def test_every_icon_of_the_panel_has_a_size_in_the_style(self) -> None:
        css = source("live.css") + source("ui.css")
        for rule in (".rp-attach svg{flex:none;width:15px", ".rp-stop svg{flex:none;width:13px", ".rp-file>svg{flex:none;width:14px", ".rp-file-x svg{width:12px"):
            self.assertIn(rule, css)


if __name__ == "__main__":
    unittest.main()
