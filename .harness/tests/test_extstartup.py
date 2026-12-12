"""ext-startup: Copilot gives an extension 30 s to start; after that the chat's live session runs without the harness and never starts it again (Mac, 2026-12-01).
The board names that cause; a bound task's card offers Go on in a new chat (a new session starts its own extension), a new task's row offers Try again (made again in a new
session), doctor warns instead of closing the board, and new chats start their extension a few at a time."""

from __future__ import annotations

import json
from pathlib import Path
import threading
import time
import unittest
from datetime import datetime, timezone
from typing import Any, Dict, List
from unittest import mock

import support  # noqa: F401 - HARNESS_VSCODE_CLI=off
from taskcase import TASK
from test_doctor_hooks import HooksRanTests
from test_judgeguard import CONNECTED, NEVER, NOW, GuardLinkTests, call, chat, kinds
from test_vslink import until

from core import ahp, messages
from modules.task import boardserve, judgeguard, vslink
from modules.task import task as task_ops


class LookTests(unittest.TestCase):
    def test_a_call_waiting_in_a_chat_with_no_extension_stops_the_turn_as_did_not_start(self) -> None:
        acts = judgeguard.look(chat([call("c1", command="harness task open x")]), NEVER, NOW)
        self.assertEqual(kinds(acts), ["deny", "cancel"])
        self.assertEqual((acts[1]["why"], acts[1]["reason"], acts[1]["command"]), ("nostart", "absent", "harness task open x"))

    def test_with_the_extension_there_or_not_known_it_stays_a_call_nobody_judged(self) -> None:
        for presence in (CONNECTED, {"state": "unknown"}):
            acts = judgeguard.look(chat([call("c1")]), presence, NOW)
            self.assertEqual(acts[-1]["why"], "unjudged", presence)

    def test_the_reason_says_copilot_gave_up_and_what_try_again_does(self) -> None:
        for lang in ("en", "zh"):
            with mock.patch.dict("os.environ", {"HARNESS_LANGUAGE": lang}):
                text = messages.text("guard.reason.nostart", seconds=30)
            self.assertIn("30", text)
            self.assertIn("Copilot", text)


class RejoinTests(GuardLinkTests):
    def setUp(self) -> None:
        super().setUp()
        self.states[ahp.ROOT_CHANNEL]["config"]["values"]["canvasesEnabled"] = True

    def channels(self, method: str) -> List[str]:
        return [str(message["params"].get("channel")) for message in list(self.host.seen) if message.get("method") == method]

    def test_a_bound_chat_stopped_because_its_extension_is_absent_says_so(self) -> None:
        self.present = NEVER
        self.states[self.chat] = chat([call("c1", command="harness task open x")], started=ahp.utc_stamp())
        self.bound()
        self.assertTrue(until(lambda: self.link.chat_of(TASK).get("guard")), self.told())
        guard = self.link.chat_of(TASK)["guard"]
        self.assertEqual((guard["state"], guard["why"]), ("nostart", "absent"))
        self.assertIn("Copilot", guard["reason"])

    def stopped(self) -> None:
        """A bound chat whose first turn the board stopped as `nostart` (made by the guard itself, as above)."""
        self.present = NEVER
        self.states[self.chat] = chat([call("c1", command="harness task open x")], started=ahp.utc_stamp())
        self.bound()
        self.assertTrue(until(lambda: self.link.chat_of(TASK).get("guard")), self.told())
        self.assertEqual(self.link.chat_of(TASK)["guard"]["state"], "nostart")

    def test_the_stop_stays_while_nothing_newer_happened(self) -> None:
        self.stopped()
        time.sleep(0.3)
        self.assertEqual(self.link.chat_of(TASK)["guard"]["state"], "nostart")
        self.assertIn(":gnostart", self.link.pulses()[task_ops.name_of(TASK)])
        self.assertEqual(self.row()["chat"]["guard"]["state"], "nostart")  # the row (board.js: Needs you) still has its reason

    def test_a_turn_the_board_did_not_send_ends_the_stop_on_the_page_the_row_and_the_pulse(self) -> None:
        """Work PC, 2026-12-04: the person went on in VS Code and the chat worked, 42 minutes after, the card still said the harness could not start."""
        self.stopped()
        self.states[ahp.ROOT_CHANNEL]["config"]["values"]["canvasesEnabled"] = False
        with self.assertRaises(vslink.Refused):  # a real refused send: the board keeps its message for Turn on and send
            self.link.dispatch("send", TASK, "old words")
        self.assertIn(TASK, self.link.refused_send)
        before = self.link.pulse()
        time.sleep(0.05)
        self.push_to(self.chat, {"type": "chat/turnStarted", "turnId": "t77", "startedAt": ahp.utc_stamp(), "message": {"text": "/harness-my-task Go on with the task"}})
        self.assertTrue(until(lambda: "guard" not in self.link.chat_of(TASK)), self.link.chat_of(TASK))
        self.assertNotIn("guard", self.row()["chat"])
        self.assertNotIn(":g", self.link.pulses()[task_ops.name_of(TASK)])
        self.assertNotEqual(self.link.pulse(), before)
        self.assertEqual(self.link.guard_of(TASK), {})
        self.assertNotIn(TASK, self.link.guards)
        self.assertNotIn(TASK, self.link.refused_send)  # a stale Turn on and send or Check again has nothing old to send
        self.assertIsNone(self.link.take_refused(TASK))

    def test_a_new_chat_bound_to_the_task_ends_the_stop(self) -> None:
        self.stopped()
        with self.link.lock:
            self.link.bound[TASK] = dict(self.link.bound[TASK], chat="ahp-chat:/other")
        self.assertNotIn("guard", self.link.chat_of(TASK))
        self.assertEqual(self.link.guard_of(TASK), {})

    def test_the_card_of_a_bound_chat_goes_on_in_a_new_chat(self) -> None:
        desk = (Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web" / "desk.js").read_text(encoding="utf-8")
        self.assertIn('if (code === "nostart" && guardNewChat(desk)) {', desk)  # 1.9.31: the same answer as the list row (common.js)
        self.assertIn('row.chat && row.chat.bound && row.chat.guard && row.chat.guard.state === "nostart") && SERVE.runs("send");', (Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web" / "common.js").read_text(encoding="utf-8"))
        self.assertIn('button.addEventListener("click", () => chatGoOn(desk.name));', desk)
        self.assertIn("new chat", messages.table("en")["guard.reason.nostart"])  # the English table, not the process language: test_judgeguard leaves zh behind when it runs first (also on e4d5a904)


class NewTaskStoppedTests(GuardLinkTests):
    def setUp(self) -> None:
        super().setUp()
        self.states[ahp.ROOT_CHANNEL]["config"]["values"]["canvasesEnabled"] = True

    def test_a_new_task_whose_first_turn_was_stopped_is_refused_and_made_again_in_a_new_session(self) -> None:
        resource, chat_id = "ahp-session:/zzz", "ahp-chat:/zzz"
        made = {"name": "new", "kind": "task", "source": "s", "lang": "en", "permission": "p", "model": {"id": "m1"}, "text": "do it", "session": resource, "chat": chat_id,
                "stage": "sent", "error": "", "made_at": "x", "stage_at": "x", "stage_clock": 0, "clock": time.monotonic(), "approve": judgeguard.DEFAULT}
        self.link.created.append(made)
        self.present = NEVER
        state = chat([call("c1", command="harness task new x")], started=ahp.utc_stamp())
        self.states[chat_id] = state
        self.bound()
        self.assertTrue(until(lambda: made["stage"] == "refused"), (made, self.told()))
        self.assertEqual(made["error"], "nostart")
        self.assertEqual(self.link.guard_of("new")["state"], "nostart")
        row = dict(self.link.making()[0])
        self.assertTrue(boardserve.guarded_making(row, self.link.guard_of("new")))
        self.assertEqual(row["guard"], "nostart")
        self.assertIn("Copilot", row["error"])
        self.assertTrue(self.link.remake("new"))
        self.assertNotEqual(made["session"], resource)  # a new session: Copilot starts the extension for it
        self.assertTrue(made["session"].startswith("ahp-session:/"))
        self.assertEqual((made["chat"], made["stage"], made["error"]), ("", "asking", ""))


class SlotTests(GuardLinkTests):
    def test_a_new_chat_waits_while_the_slots_are_taken_and_the_row_says_how_many(self) -> None:
        now = time.monotonic()
        self.present = NEVER
        self.link.ext_starting = {"ahp-session:/s%d" % n: (now, "") for n in range(3)}
        made: Dict[str, Any] = {"name": "fourth", "session": "ahp-session:/s4", "stage": "asking"}
        self.link.created.append(made)
        done = threading.Event()
        threading.Thread(target=lambda: (self.link._ext_slot(made, "ahp-session:/s4"), done.set()), daemon=True).start()
        self.assertTrue(until(lambda: made.get("queued") == 3))
        self.assertEqual(self.link.making()[0]["queued"], 3)
        self.assertFalse(done.is_set())
        with self.link.lock:
            self.link.ext_starting.pop("ahp-session:/s0")
        self.assertTrue(done.wait(5))
        self.assertNotIn("queued", made)
        self.assertIn("ahp-session:/s4", self.link.ext_starting)

    def test_a_connected_chat_frees_its_slot_and_an_old_one_times_out(self) -> None:
        now = time.monotonic()
        self.present = dict(CONNECTED)  # SESSION and "sess-new" answer connected
        self.link.ext_starting = {"sess-new": (now, ""), "ahp-session:/old": (now - vslink.EXT_START_MAX - 1, ""), "ahp-session:/a": (now, ""), "ahp-session:/b": (now, "")}
        with mock.patch.object(self.link, "_ids_of", side_effect=lambda session, chat: {session}):
            self.link._ext_slot(None, "ahp-session:/c")
        self.assertEqual(set(self.link.ext_starting), {"ahp-session:/a", "ahp-session:/b", "ahp-session:/c"})

    def test_no_limit_and_no_guard_mean_no_wait(self) -> None:
        self.link.ext_starting = {"ahp-session:/s%d" % n: (time.monotonic(), "") for n in range(9)}
        with mock.patch.object(self.link, "ext_slots", return_value=0):
            self.link._ext_slot(None, "ahp-session:/x")
        self.link.presence_of = None
        self.link._ext_slot(None, "ahp-session:/y")
        self.assertNotIn("ahp-session:/x", self.link.ext_starting)
        self.assertNotIn("ahp-session:/y", self.link.ext_starting)

    def test_the_limit_comes_from_the_policy_and_a_bad_value_is_the_default(self) -> None:
        for board, want in (({"extension_slots": 1}, 1), ({"extension_slots": 0}, 0), ({"extension_slots": "x"}, vslink.EXT_SLOTS), ({}, vslink.EXT_SLOTS)):
            with mock.patch.object(vslink.config, "policy_or_empty", return_value={"board": board}):
                self.assertEqual(self.link.ext_slots(), want, board)


class DoctorStoppedTests(HooksRanTests):
    def record_stopped(self, session: str) -> None:
        self.record(session)
        path = self.home / "session-state" / session / "events.jsonl"
        stat = path.stat()
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"type": "abort", "data": {"reason": "user_initiated"}}) + "\n")
        import os
        os.utime(path, (stat.st_atime, stat.st_mtime))

    def test_a_session_whose_turn_the_board_stopped_is_a_warning_not_an_error(self) -> None:
        self.record_stopped("66666666-aaaa")
        text = self.check()
        self.assertEqual(self.report.errors, 0)
        self.assertIn("[WARN]", text)
        self.assertIn("66666666", text)

    def test_a_silent_session_that_was_not_stopped_is_still_an_error_beside_it(self) -> None:
        self.record_stopped("77777777-aaaa")
        self.record("88888888-aaaa", minutes_ago=30)
        text = self.check()
        self.assertEqual(self.report.errors, 1)
        self.assertIn("88888888", text)
        self.assertIn("77777777", text)


def load_tests(loader: unittest.TestLoader, tests: Any, pattern: Any) -> unittest.TestSuite:
    """Only the tests written here: the classes reuse the set-ups of test_judgeguard and test_doctor_hooks, whose own tests run there."""
    suite = unittest.TestSuite()
    for case in (LookTests, RejoinTests, NewTaskStoppedTests, SlotTests, DoctorStoppedTests):
        for name in sorted(vars(case)):
            if name.startswith("test_"):
                suite.addTest(case(name))
    return suite


if __name__ == "__main__":
    unittest.main()
