"""chat-reclaim: the board holds only the chats in use. Every subscription keeps the host's session, and with it one extension process; a chat nobody uses for
CHAT_IDLE_MINUTES is let go (as often as it was subscribed, so the host can evict it), it is taken back when it is used again, and a board start takes back only
the chats used lately, a few at a time."""

from __future__ import annotations

import datetime
import json
import threading
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

import support  # noqa: F401 - HARNESS_VSCODE_CLI=off
from taskcase import TASK
from test_judgeguard import CONNECTED, NOW, GuardLinkCase, call, chat, kinds
from test_vslink import LinkCase, chat_state, summary, until

from core import ahp, tasks
from modules.task import boardserve, judgeguard, vslink

OLD = "2026-01-01T10:00:00.000Z"  # long before any idle window


class CountTests(unittest.TestCase):
    """The connection counts the subscribes of a channel; `let_go` unsubscribes as often."""

    def link(self) -> ahp.Connection:
        link = ahp.Connection(transport=None)
        sent: List[str] = []
        link._ask = lambda method, params, timeout: (sent.append(method + " " + params["channel"]), {"result": {"snapshot": {"state": {}}}})[1]  # type: ignore[assignment]
        link.call = lambda method, params, timeout=-1.0: sent.append(method + " " + params["channel"])  # type: ignore[assignment]
        link.sent = sent  # type: ignore[attr-defined]
        return link

    def test_a_channel_subscribed_three_times_is_unsubscribed_three_times(self) -> None:
        link = self.link()
        for _ in range(3):
            link.subscribe("ahp-chat:/a")
        link.subscribe("ahp-chat:/b")
        link.let_go("ahp-chat:/a")
        self.assertEqual(link.sent.count("unsubscribe ahp-chat:/a"), 3)  # type: ignore[attr-defined]
        self.assertEqual(link.held, {"ahp-chat:/b": 1})

    def test_an_unsubscribe_and_subscribe_to_read_again_keeps_the_count(self) -> None:
        link = self.link()
        link.subscribe("ahp-chat:/a")
        link.unsubscribe("ahp-chat:/a")
        link.subscribe("ahp-chat:/a")
        link.let_go("ahp-chat:/a")
        self.assertEqual(link.sent.count("unsubscribe ahp-chat:/a"), 2)  # type: ignore[attr-defined]
        self.assertEqual(link.held, {})

    def test_a_channel_not_counted_is_still_unsubscribed_once(self) -> None:
        link = self.link()
        link.let_go("ahp-chat:/x")
        self.assertEqual(link.sent, ["unsubscribe ahp-chat:/x"])  # type: ignore[attr-defined]


class NoSpare(LinkCase):
    """The tests of this file that let one chat go: with the spare chats at 0 (`board.chat_spare`), the one idle chat goes as it did before they were kept (`SpareTests` has the spare ones)."""

    def setUp(self) -> None:
        super().setUp()
        patch = mock.patch.object(self.link, "spare_count", return_value=0)
        patch.start()
        self.addCleanup(patch.stop)


class ReclaimTests(NoSpare):
    def unsubscribed(self, channel: str) -> int:
        return sum(1 for message in list(self.host.seen) if message.get("method") == "unsubscribe" and (message.get("params") or {}).get("channel") == channel)

    def idle_since(self, stamp: str) -> None:
        with self.link.lock:
            for item in self.items:
                item["modifiedAt"] = stamp
            for item in self.link.sessions.values():
                item["modifiedAt"] = stamp
            self.link.used_at.clear()
        self.link.dirty = True
        self.link.slow_kick.set()

    def test_a_chat_idle_past_the_window_is_let_go_and_its_row_still_shows_it(self) -> None:
        self.link.start()
        self.assertTrue(until(lambda: self.chat in self.link.chats))
        self.assertTrue(until(lambda: self.row()["chat"].get("model")))
        self.idle_since(OLD)
        self.assertTrue(until(lambda: self.chat not in self.link.chats), self.link.chats.keys())
        self.assertGreaterEqual(self.unsubscribed(self.chat), 1)
        self.assertEqual(self.link.sess, {})  # its session channel too
        row = self.row()["chat"]
        self.assertEqual((row["bound"], row["model"]), (True, "gpt-6-luna"))  # the row shows what it was

    def test_a_chat_read_again_meanwhile_is_unsubscribed_as_often_as_it_was_subscribed(self) -> None:
        """A re-read (`_reread_waiting`, a send that read the chat) subscribes again on the same connection; the host evicts the session only when every one is undone."""
        conns: List[ahp.Connection] = []
        plain = self.open_host
        self.link._opener = lambda: (lambda conn: (conns.append(conn), conn)[1])(plain())
        self.link.start()
        self.assertTrue(until(lambda: self.chat in self.link.chats and conns))
        conns[-1].subscribe(self.chat)  # as a re-read does
        self.idle_since(OLD)
        self.assertTrue(until(lambda: self.chat not in self.link.chats))
        subscribed = lambda: sum(1 for message in list(self.host.seen) if message.get("method") == "subscribe" and (message.get("params") or {}).get("channel") == self.chat)  # noqa: E731
        self.assertTrue(until(lambda: self.unsubscribed(self.chat) == subscribed()), (subscribed(), self.unsubscribed(self.chat)))  # the re-read too: nothing left for the host to count
        self.assertNotIn(self.chat, conns[-1].held)

    def test_a_let_go_chat_that_runs_a_turn_again_is_taken_back(self) -> None:
        self.link.start()
        self.assertTrue(until(lambda: self.chat in self.link.chats))
        self.idle_since(OLD)
        self.assertTrue(until(lambda: self.chat not in self.link.chats))
        self.host.push({"jsonrpc": "2.0", "method": "root/sessionSummaryChanged", "params": {"session": self.resource, "changes": {"status": 8}}})  # busy: someone sent in VS Code
        self.assertTrue(until(lambda: self.chat in self.link.chats), self.link.chats.keys())
        self.assertNotIn(self.chat, self.link.rested)

    def test_an_open_task_page_is_not_use(self) -> None:
        """1.9.2 (P2), the person's correction: a page reads the rested copy and the files; only real activity keeps a chat. The rows, the desk and the Live tab ask the link for the chat of
        the task all the time, and none of that holds or takes back a chat."""
        self.assertFalse(hasattr(self.link, "seen") or hasattr(boardserve, "seen_by_page") or hasattr(self.link, "viewed_at"))
        self.link.start()
        self.assertTrue(until(lambda: self.chat in self.link.chats))
        self.idle_since(OLD)
        self.assertTrue(until(lambda: self.chat not in self.link.chats))
        for _ in range(5):  # the page asks again and again
            self.link.chat_of(TASK, "job1")
            self.link.live(TASK)
            self.row()
            time.sleep(0.1)
        self.assertNotIn(self.chat, self.link.chats)

    def test_the_live_tab_of_a_let_go_chat_shows_its_kept_copy_or_says_it_rests_never_reading_for_ever(self) -> None:
        """1.9.8 (the person): a task page of a chat the board let go showed "Reading the chat..." for good (lab 2026-12-06, after a board restart)."""
        self.link.start()
        self.assertTrue(until(lambda: self.chat in self.link.chats))
        shown = self.link.live(TASK)
        self.idle_since(OLD)
        self.assertTrue(until(lambda: self.chat not in self.link.chats))
        kept = self.link.live(TASK)
        self.assertTrue(kept["resting"])
        self.assertNotIn("loading", kept)
        self.assertEqual([item["id"] for item in kept["items"]], [item["id"] for item in shown["items"]])  # the copy kept at the let-go
        with self.link.lock:
            self.link.rested.clear()  # a board that started since: no copy
        bare = self.link.live(TASK)
        self.assertTrue(bare["resting"])
        self.assertNotIn("loading", bare)
        self.assertEqual(bare["items"], [])
        self.assertNotIn(self.chat, self.link.chats)  # asking does not take it back (P2)

    def test_a_chat_that_waits_for_the_person_is_let_go_like_any_other_but_its_session_stays_for_the_question(self) -> None:
        self.link.start()
        self.assertTrue(until(lambda: self.chat in self.link.chats and self.resource in self.link.sess))
        with self.link.lock:
            self.items[0]["status"] = 24  # waits for the person (input)
            self.link.sessions[self.resource]["status"] = 24
        self.idle_since(OLD)
        self.assertTrue(until(lambda: self.chat not in self.link.chats), self.link.chats.keys())
        self.assertGreaterEqual(self.unsubscribed(self.chat), 1)
        time.sleep(0.4)
        self.assertIn(self.resource, self.link.sess)  # the question is still shown, and the host cannot release a session whose turn is open anyway

    def subscribed_to(self, channel: str) -> int:
        return sum(1 for message in list(self.host.seen) if message.get("method") == "subscribe" and (message.get("params") or {}).get("channel") == channel)

    def test_a_let_go_chat_that_waits_is_not_taken_back_by_the_board_on_its_own(self) -> None:
        """1.9.3 (D10): a board start, a host that lists the idle chat's session as waiting for the person (`input`). The board subscribes no session of a chat it let go: the host would resume it (an
        extension starts) for a read the person did not ask for. The row still shows the chat as it was; no look in the next seconds changes that."""
        for item in self.items:
            item["modifiedAt"] = OLD
        self.items[0]["status"] = 24
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1), self.link.status())
        for _ in range(4):
            self.link.dirty = True
            self.link.slow_kick.set()
            time.sleep(0.3)
        self.assertEqual(self.subscribed_to(self.resource), 0)
        self.assertNotIn(self.resource, self.link.sess)
        self.assertNotIn(self.chat, self.link.chats)
        self.assertEqual(self.subscribed_to(self.chat), self.unsubscribed(self.chat))  # read once for its Copilot id at most, and let go again

    def test_the_person_can_take_back_a_waiting_chat_the_board_did_not_take_on_its_own(self) -> None:
        """1.9.3: the other half of D10. After a board start the waiting chat is not held, so its question is not shown. The person's own act (`retake`, the row's Answer button) holds the chat and its session, and the
        next look keeps them (the session waits for the person)."""
        for item in self.items:
            item["modifiedAt"] = OLD
        self.items[0]["status"] = 24
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1), self.link.status())
        time.sleep(0.5)
        self.assertNotIn(self.resource, self.link.sess)
        self.assertIsNone(self.link.ask_of(TASK))
        done = self.link.dispatch("retake", TASK)
        self.assertEqual(done["chat"], self.chat)
        self.assertIn(self.chat, self.link.chats)
        self.assertIn(self.resource, self.link.sess)
        for _ in range(3):  # the looks after it keep what the person took back
            self.link.dirty = True
            self.link.slow_kick.set()
            time.sleep(0.3)
        self.assertIn(self.chat, self.link.chats)
        self.assertIn(self.resource, self.link.sess)

    def test_a_retake_of_a_chat_that_does_not_wait_is_refused(self) -> None:
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1), self.link.status())
        with self.assertRaises(vslink.Refused):
            self.link.dispatch("retake", TASK)  # the session says idle: nothing to take back for

    def test_a_let_go_chat_that_waits_keeps_the_session_it_held(self) -> None:
        self.link.start()
        self.assertTrue(until(lambda: self.chat in self.link.chats and self.resource in self.link.sess))
        with self.link.lock:
            self.items[0]["status"] = 24
            self.link.sessions[self.resource]["status"] = 24
        self.idle_since(OLD)
        self.assertTrue(until(lambda: self.chat not in self.link.chats), self.link.chats.keys())
        for _ in range(4):
            self.link.dirty = True
            self.link.slow_kick.set()
            time.sleep(0.3)
        self.assertIn(self.resource, self.link.sess)
        self.assertEqual(self.unsubscribed(self.resource), 0)  # the one it holds stays (a read of a held channel cannot resume a session: it is attached); `_reread_waiting` reads only what is held
        self.assertNotIn(self.chat, self.link.chats)

    def test_a_chat_at_work_is_kept_past_the_window_and_the_waiting_one_gets_no_new_time(self) -> None:
        now = time.monotonic()
        binding = {"session": self.resource, "chat": self.chat}
        with self.link.lock:
            self.link.sessions[self.resource] = {"resource": self.resource, "status": 8, "modifiedAt": OLD}
            self.assertTrue(self.link._in_use(TASK, binding, now, time.time(), 60.0))  # busy
            self.link.used_at[TASK] = now - 3600
            self.link.sessions[self.resource]["status"] = 24
            self.assertFalse(self.link._in_use(TASK, binding, now + 100, time.time(), 60.0))  # waiting: not use, as long ago as its last work
            self.assertLess(self.link.used_at[TASK], now)


    def test_the_window_comes_from_the_policy_and_0_keeps_every_chat(self) -> None:
        for board, want in (({}, 30 * 60.0), ({"chat_idle_minutes": 5}, 300.0), ({"chat_idle_minutes": 0}, 0.0), ({"chat_idle_minutes": "x"}, 30 * 60.0)):
            with mock.patch.object(vslink.config, "policy_or_empty", return_value={"board": board}):
                self.assertEqual(self.link.idle_after(), want, board)
        with mock.patch.object(self.link, "idle_after", return_value=0.0):
            self.link.start()
            self.assertTrue(until(lambda: self.chat in self.link.chats))
            self.idle_since(OLD)
            time.sleep(0.5)
            self.assertIn(self.chat, self.link.chats)

    def test_a_board_start_does_not_take_back_a_chat_idle_for_long(self) -> None:
        for item in self.items:
            item["modifiedAt"] = OLD
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1), self.link.status())
        time.sleep(0.5)
        self.assertNotIn(self.chat, self.link.chats)
        subscribed = [message["params"]["channel"] for message in list(self.host.seen) if message.get("method") == "subscribe"]
        self.assertEqual(subscribed.count(self.chat), self.unsubscribed(self.chat))  # read once for its Copilot id (a first start) and let go: nothing holds its session


class LetGoCase(NoSpare):
    """A link whose chat was let go (`let_go_chat`), and a host that can be told to cancel or slow the next subscribes of it (`counting`)."""

    def counting(self, cancel_first: int = 0, delay: float = 0.0) -> List[float]:
        """From now on, a subscribe of the chat (it is not held) is counted; the first `cancel_first` are answered the way the host answers a cancelled one; each takes `delay` seconds."""
        calls: List[float] = []
        plain = self.subscribe

        def subscribe(params: Dict[str, Any]) -> Dict[str, Any]:
            if params["channel"] == self.chat:
                calls.append(time.monotonic())
                if len(calls) <= cancel_first:
                    raise ahp.AhpError("Subscription cancelled: " + self.chat)
                time.sleep(delay)
            return plain(params)

        self.host.answers["subscribe"] = subscribe
        return calls

    def let_go_chat(self) -> None:
        self.link.start()
        self.assertTrue(until(lambda: self.chat in self.link.chats))
        with self.link.lock:
            for item in self.items:
                item["modifiedAt"] = OLD
            for item in self.link.sessions.values():
                item["modifiedAt"] = OLD
            self.link.used_at.clear()
        self.link.dirty = True
        self.link.slow_kick.set()
        self.assertTrue(until(lambda: self.chat not in self.link.chats))


class TakeBackTests(LetGoCase):
    """1.9.2 (P2b): a chat that was let go takes a message on the first try. The host keeps ONE subscription per chat and cancels an older subscribe of the same chat when a newer one arrives."""

    def test_the_first_send_to_a_let_go_chat_works_when_the_host_cancels_the_first_subscribe(self) -> None:
        self.let_go_chat()
        calls = self.counting(cancel_first=1)
        answer = self.link.dispatch("send", TASK, "hello")
        self.assertEqual(answer["chat"], self.chat)
        self.assertEqual(len(calls), 2)  # one cancelled, one that took it
        self.assertIn(self.chat, self.link.chats)
        self.assertTrue(until(lambda: len([m for m in list(self.host.seen) if m.get("method") == "dispatchAction"]) == 1))

    def test_a_host_that_cancels_twice_is_an_error_not_a_loop(self) -> None:
        self.let_go_chat()
        calls = self.counting(cancel_first=5)
        with self.assertRaises(Exception) as caught:
            self.link.dispatch("send", TASK, "hello")
        self.assertIn("cancelled", str(caught.exception).lower())
        # the send tries TAKE_TRIES times and stops; the board's own loop may try the chat once more meanwhile (the send marked it in use), but never to the end of the 5 cancels
        self.assertGreaterEqual(len(calls), vslink.TAKE_TRIES)
        self.assertLess(len(calls), 5)

    def test_two_threads_taking_the_same_chat_subscribe_it_once(self) -> None:
        conns: List[ahp.Connection] = []
        plain = self.open_host
        self.link._opener = lambda: (lambda conn: (conns.append(conn), conn)[1])(plain())
        self.let_go_chat()
        calls = self.counting(delay=0.4)
        link = conns[-1]
        found: List[bool] = []
        threads = [threading.Thread(target=lambda: found.append(self.link._take_chat(link, self.chat)[1] is not None)) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(len(calls), 1, calls)  # the second finds it held: the host would have cancelled the older subscribe
        self.assertEqual(sorted(found), [False, True])


class ReclaimLookTests(LetGoCase):
    """1.9.2 (P2): the board compares the extension processes the host holds with the chats it wants, logs one that stays for over RECLAIM_OVER, and tells `harness doctor` through a file. The doctor reads
    what the link wrote (the writer makes the file here, not a hand-typed copy)."""

    def present(self, state: str = "connected") -> Any:
        return lambda ident: {"state": state, "pid": 777, "since": 1.0}

    def look(self, **patches: Any) -> None:
        self.link.reclaim_at = -1e9
        self.link.reclaim_kept = None
        with mock.patch.object(vslink, "RECLAIM_OVER", 0.0):
            self.link._reclaim_look()

    def written(self) -> Dict[str, Any]:
        import json
        from core.paths import runtime_dir
        return json.loads((runtime_dir(self.root) / vslink.RECLAIM_FILE).read_text(encoding="utf-8"))

    def log_lines(self) -> List[str]:
        from core.paths import logs_dir
        path = logs_dir(self.root) / vslink.RECLAIM_LOG
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

    def test_an_extension_that_stays_up_for_a_let_go_chat_is_found_logged_once_and_counted_by_doctor(self) -> None:
        import doctor
        from core import messages
        self.let_go_chat()
        self.link.presence_of = self.present()
        self.look()
        found = self.written()
        self.assertEqual((found["unwanted"], [(row["task"], row["name"], row["pid"]) for row in found["over"]]), (1, [(TASK, "job1", "777")]))
        self.assertEqual(len(self.log_lines()), 1)
        self.look()
        self.assertEqual(len(self.log_lines()), 1, "logged once")
        report = doctor.Report()
        doctor.check_extension_held(report, self.root)
        self.assertEqual(report.lines, ["[WARN]  " + messages.text("doctor.extension.held", n=1, minutes=10, chats="job1")])
        self.link.presence_of = self.present("gone")  # the host released it
        self.look()
        self.assertEqual(self.written()["unwanted"], 0)
        report = doctor.Report()
        doctor.check_extension_held(report, self.root)
        self.assertEqual(report.lines, [])

    def test_a_chat_the_board_holds_or_whose_turn_is_open_is_not_unwanted(self) -> None:
        self.link.start()
        self.assertTrue(until(lambda: self.chat in self.link.chats))
        self.link.presence_of = self.present()
        self.look()
        self.assertEqual(self.written()["unwanted"], 0)  # held
        with self.link.lock:
            self.link.sessions[self.resource]["status"] = 8
            del self.link.chats[self.chat]
        self.look()
        self.assertEqual(self.written()["unwanted"], 0)  # busy: the host cannot release it
        self.link.presence_of = None

    def test_a_young_one_is_counted_but_not_yet_over(self) -> None:
        self.let_go_chat()
        self.link.presence_of = self.present()
        self.link.reclaim_at = -1e9
        self.link._reclaim_look()  # RECLAIM_OVER is ten minutes
        found = self.written()
        self.assertEqual((found["unwanted"], found["over"]), (1, []))
        self.assertEqual(self.log_lines(), [])

    def test_with_no_judging_service_nothing_is_looked_at(self) -> None:
        self.let_go_chat()
        self.link.presence_of = None
        self.look()
        found = self.written()  # 1.9.2 (final): the let-go itself writes the file (its `let_go` part); the look found nothing
        self.assertEqual((found["unwanted"], found["over"], len(found["let_go"])), (0, [], 1))
        self.assertEqual(self.log_lines(), [])

    def test_doctor_says_nothing_for_an_old_file_a_dead_board_or_no_file(self) -> None:
        import json
        import doctor
        from core.paths import runtime_dir
        report = doctor.Report()
        doctor.check_extension_held(report, self.root)
        target = runtime_dir(self.root) / vslink.RECLAIM_FILE
        target.parent.mkdir(parents=True, exist_ok=True)
        row = {"task": "t", "chat": "c", "pid": "1", "minutes": 20}
        target.write_text(json.dumps({"pid": 1, "at": time.time() - 99999, "unwanted": 1, "over": [row]}), encoding="utf-8")
        doctor.check_extension_held(report, self.root)
        target.write_text(json.dumps({"pid": 2 ** 22 - 3, "at": time.time(), "unwanted": 1, "over": [row]}), encoding="utf-8")
        with mock.patch("hookclient.lookup", return_value=(None, "dead")):
            doctor.check_extension_held(report, self.root)
        target.write_text("{not json", encoding="utf-8")
        doctor.check_extension_held(report, self.root)
        self.assertEqual(report.lines, [])

    def test_it_is_a_records_step_and_the_messages_exist_in_both_languages(self) -> None:
        import doctor
        self.assertIn("extension_held", doctor.RECORD_STEPS)
        self.assertIn("extension_held", doctor.STEPS)
        for language in ("en", "zh"):
            data = json.loads((support.REPO / ".harness" / "engine" / "core" / f"messages.{language}.json").read_text(encoding="utf-8"))
            self.assertIn("doctor.extension.held", data)


class StartSlotTests(GuardLinkCase):
    def test_a_board_start_takes_back_recent_chats_a_few_at_a_time(self) -> None:
        now = time.monotonic()
        self.link.ext_starting = {"ahp-session:/s%d" % n: (now, "") for n in range(2)}  # two extensions are starting
        sessions = {"ahp-session:/r%d" % n for n in range(4)}
        with self.link.lock:
            for n, session in enumerate(sorted(sessions)):
                self.link.sessions[session] = {"resource": session, "status": 1, "modifiedAt": "2026-12-01T10:00:0%d.000Z" % n}
            self.link.sessions["ahp-session:/r0"]["status"] = 8  # this one runs a turn: VS Code resumed it already
        room = self.link._resume_room(set(sessions))
        self.assertIn("ahp-session:/r0", room)
        self.assertEqual(len(room), 2, room)  # r0, and the one free slot: the newest of the rest
        self.assertIn("ahp-session:/r3", room)
        self.assertEqual(len(self.link.ext_starting), 3)

    def test_no_guard_or_no_limit_takes_back_all(self) -> None:
        sessions = {"ahp-session:/r%d" % n for n in range(6)}
        with mock.patch.object(self.link, "ext_slots", return_value=0):
            self.assertEqual(self.link._resume_room(sessions), sessions)
        self.link.presence_of = None
        self.assertEqual(self.link._resume_room(sessions), sessions)


class RefreshTests(unittest.TestCase):
    """Lab rc-e, 2026-12-01: the first message to a restored chat makes the host refresh the session, which stops its extension and starts a new one; the guard stopped the turn
    as `lost` 0.5 s after the send, and the message was gone. Now a turn with no tool call yet waits ARM_S for the new extension."""

    def state(self, parts: List[Dict[str, Any]], began: float) -> Dict[str, Any]:
        return chat(parts, started=datetime.datetime.fromtimestamp(began, datetime.timezone.utc).isoformat().replace("+00:00", "Z"))

    def test_an_extension_that_went_right_after_the_turn_began_is_given_time(self) -> None:
        began = NOW - 5
        gone = {"state": "gone", "since": began + 0.4, "why": "exit"}
        self.assertEqual(kinds(judgeguard.look(self.state([], began), gone, NOW)), [])
        self.assertEqual(judgeguard.look(self.state([], began), gone, began + 0.4 + judgeguard.ARM_S + 1)[-1]["why"], "lost")  # no new one came

    def test_with_a_tool_call_it_is_lost_at_once(self) -> None:
        began = NOW - 5
        gone = {"state": "gone", "since": began + 2, "why": "exit"}
        done = call("c1", command="cat x", status="completed")
        self.assertEqual(judgeguard.look(self.state([done], began), gone, NOW)[-1]["why"], "lost")


class WallTests(unittest.TestCase):
    def test_host_stamps(self) -> None:
        want = datetime.datetime(2026, 12, 1, 10, 0, tzinfo=datetime.timezone.utc).timestamp()
        self.assertEqual(vslink._wall_of("2026-12-01T10:00:00.000Z"), want)
        for bad in ("", None, "soon", 5):
            self.assertIsNone(vslink._wall_of(bad))


class SpareSettingTests(unittest.TestCase):
    """1.9.2 (final): `board.chat_spare`, read like `chat_idle_minutes`: 3 by default, 0 to 20, anything else is the default."""

    def test_the_default_the_bounds_and_what_is_not_a_number(self) -> None:
        link = vslink.VsLink(support.REPO, enabled=False)
        for board, want in (({}, 3), ({"chat_spare": 0}, 0), ({"chat_spare": 1}, 1), ({"chat_spare": 20}, 20), ({"chat_spare": 21}, 3), ({"chat_spare": -1}, 3), ({"chat_spare": "5"}, 5),
                            ({"chat_spare": "x"}, 3), ({"chat_spare": 2.5}, 3), ({"chat_spare": True}, 3), ({"chat_spare": None}, 3)):
            with mock.patch.object(vslink.config, "policy_or_empty", return_value={"board": board}):
                self.assertEqual(link.spare_count(), want, board)
        with mock.patch.object(vslink.config, "policy_or_empty", side_effect=OSError("no policy")):
            self.assertEqual(link.spare_count(), vslink.CHAT_SPARE)


class SpareCase(LinkCase):
    """Six tasks (`job1` .. `job6`, the first is the one of `LinkCase`), each with its own session and chat in the fake host. Job N was last used on the N-th of January 2026: all are long idle, job 6 is the newest."""

    def setUp(self) -> None:
        super().setUp()
        for number in range(2, 7):
            self.prompt("start", session="sess-%d" % number)  # a session that has had a hook call has a state: a task can be made for it
            self.new(name="job%d" % number, session="sess-%d" % number)
        folders = {str(tasks.read(self.root, folder).get("session_id")): folder for folder in tasks.folders(self.root)}
        self.of: Dict[int, Dict[str, str]] = {1: {"session": self.resource, "chat": self.chat, "folder": TASK, "sdk": "sess-1"}}
        self.of[1]["sdk"] = tasks.read(self.root, TASK)["session_id"]
        for number in range(2, 7):
            session, chat = "ahp-session:/s%d" % number, "ahp-chat:/s%d" % number
            self.items.append(summary(session, chat, self.folder))
            self.states[chat] = chat_state("sess-%d" % number)
            self.of[number] = {"session": session, "chat": chat, "folder": folders["sess-%d" % number], "sdk": "sess-%d" % number}
        self.states[self.chat] = chat_state(self.of[1]["sdk"])

    def held(self) -> set:
        with self.link.lock:
            return {number for number, one in self.of.items() if one["chat"] in self.link.chats}

    def start_all(self) -> None:
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 6 and self.held() == {1, 2, 3, 4, 5, 6}, 20), (self.link.status(), self.held()))

    def age(self, **status: int) -> None:
        """Every job is idle since its own day of January 2026; `status` (job3=24) sets the host's status of a job."""
        with self.link.lock:
            for item in list(self.items) + list(self.link.sessions.values()):
                for number, one in self.of.items():
                    if item["resource"] == one["session"]:
                        item["modifiedAt"] = "2026-01-0%dT10:00:00.000Z" % number
                        if "job%d" % number in status:
                            item["status"] = status["job%d" % number]
            self.link.used_at.clear()
        self.link.dirty = True
        self.link.slow_kick.set()

    def subscribed(self, chat: str) -> int:
        return sum(1 for message in list(self.host.seen) if message.get("method") == "subscribe" and (message.get("params") or {}).get("channel") == chat)

    def settle(self, want: set) -> None:
        self.assertTrue(until(lambda: self.held() == want, 15), (self.held(), want))
        time.sleep(0.3)
        self.assertEqual(self.held(), want)


class SpareTests(SpareCase):
    def test_the_idle_chats_past_the_spare_ones_are_let_go_the_least_recently_used_first(self) -> None:
        self.start_all()
        self.age()
        self.settle({4, 5, 6})
        self.assertEqual(self.link.spare_held, 3)
        self.assertEqual(sorted(self.link.rested), sorted(self.of[n]["chat"] for n in (1, 2, 3)))  # their rows still show what they were

    def test_the_spare_count_is_the_setting_and_0_keeps_no_idle_chat(self) -> None:
        self.start_all()
        with mock.patch.object(self.link, "spare_count", return_value=1):
            self.age()
            self.settle({6})
        with mock.patch.object(self.link, "spare_count", return_value=0):
            self.link.dirty = True
            self.link.slow_kick.set()
            self.settle(set())

    def test_a_chat_in_use_does_not_take_a_place_from_the_spare_ones(self) -> None:
        self.start_all()
        self.age(job1=8)  # job 1 runs a turn
        self.settle({1, 4, 5, 6})
        self.assertEqual(self.link.spare_held, 3)

    def test_a_chat_that_waits_for_the_person_is_kept_before_the_others(self) -> None:
        self.start_all()
        self.age(job2=24)  # a question: the host says input
        self.settle({2, 5, 6})

    def test_a_task_the_board_says_waits_for_the_person_is_kept_before_the_others(self) -> None:
        self.start_all()
        self.link.waits_of = lambda: {self.of[1]["folder"], "no-such-task"}
        self.age()
        self.settle({1, 5, 6})

    def test_an_open_question_comes_before_a_task_the_rows_say_waits_and_both_before_the_rest(self) -> None:
        self.start_all()
        self.link.waits_of = lambda: {self.of[1]["folder"], self.of[3]["folder"]}
        self.age(job2=24)
        self.settle({2, 1, 3})  # job 2 asks, jobs 1 and 3 wait (the newest of them first), no room for 6

    def test_a_hub_that_cannot_say_which_tasks_wait_leaves_the_order_to_the_use(self) -> None:
        self.start_all()
        self.link.waits_of = lambda: (_ for _ in ()).throw(RuntimeError("hub"))
        self.age()
        self.settle({4, 5, 6})

    def test_waiting_ones_past_the_spare_count_are_let_go_oldest_first(self) -> None:
        self.start_all()
        self.age(job1=24, job2=24, job3=24, job4=24)
        self.settle({2, 3, 4})  # four wait, three places: the oldest waiting one goes, and no chat that does not wait stays

    def test_a_chat_that_was_let_go_is_not_taken_for_a_place_and_its_id_is_not_read_again(self) -> None:
        """1.9.2 (final), work PC 2026-12-03: every read of an old chat resumed its session and started an extension. A chat the board let go has its Copilot id (it was in the cache that went), so nothing reads it."""
        self.start_all()
        self.age()
        self.settle({4, 5, 6})
        first = self.of[1]
        self.assertIn(first["sdk"], self.link.sdk[first["session"]])
        before = {number: self.subscribed(self.of[number]["chat"]) for number in (1, 2, 3)}
        with self.link.lock:
            self.link.scanned.clear()  # as after a start with no file of what was read
        for _ in range(4):
            self.link.dirty = True
            self.link.slow_kick.set()
            time.sleep(0.4)
        self.assertEqual({number: self.subscribed(self.of[number]["chat"]) for number in (1, 2, 3)}, before)
        self.assertEqual(self.held(), {4, 5, 6})

    def test_the_stamp_the_host_puts_on_a_session_it_evicts_is_no_use_but_a_later_turn_is(self) -> None:
        """Lab 2026-12-04: the host stamps `modifiedAt` when it evicts a session; the next list showed it, the chat counted as used just now, was taken back and its session resumed (an extension started) for nothing."""
        self.start_all()
        self.age()
        self.settle({4, 5, 6})
        at = self.link.let_go_log[self.of[1]["chat"]]["at"]
        stamp = lambda wall: datetime.datetime.fromtimestamp(wall, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")  # noqa: E731
        def host_says(wall: float) -> None:
            with self.link.lock:
                for item in list(self.items) + list(self.link.sessions.values()):
                    if item["resource"] == self.of[1]["session"]:
                        item["modifiedAt"] = stamp(wall)
            self.link.dirty = True
            self.link.slow_kick.set()
        host_says(at + 3)  # its own eviction
        time.sleep(1.0)
        self.assertEqual(self.held(), {4, 5, 6})
        host_says(at + 120)  # a turn ended in it two minutes later
        self.assertTrue(until(lambda: 1 in self.held(), 15), self.held())

    def test_a_let_go_is_noted_for_the_guard_and_the_doctor_and_a_send_takes_the_chat_back_first_try(self) -> None:
        self.start_all()
        self.age()
        self.settle({4, 5, 6})
        with self.link.lock:
            noted = {chat: dict(item) for chat, item in self.link.let_go_log.items()}
        self.assertTrue({self.of[n]["chat"] for n in (1, 2, 3)} <= set(noted), sorted(noted))  # the first read of each chat (the start) is noted too: it resumed and released the session
        one = noted[self.of[2]["chat"]]
        self.assertEqual((one["back"], "sess-2" in one["ids"], "s2" in one["ids"]), (0.0, True, True))
        from core.paths import runtime_dir
        written = json.loads((runtime_dir(self.root) / vslink.RECLAIM_FILE).read_text(encoding="utf-8"))
        self.assertEqual((len(written["let_go"]), written["spare"]), (len(noted), 3))
        for text in ("hello", "/harness-my-task Open it again."):
            number = 2 if text == "hello" else 3
            answer = self.link.dispatch("send", self.of[number]["folder"], text)
            self.assertEqual(answer["chat"], self.of[number]["chat"])
            self.assertIn(self.of[number]["chat"], self.link.chats)
            self.assertGreater(self.link.let_go_log[self.of[number]["chat"]]["back"], one["at"])


class ScanTests(unittest.TestCase):
    """1.9.2 (final): `_scan` reads a chat only to learn its Copilot id; the read is a subscribe, and the host resumes the whole session for it."""

    def test_a_chat_with_a_known_id_is_never_subscribed_and_one_without_is(self) -> None:
        link = vslink.VsLink(support.REPO, enabled=False, persist=False)
        asked: List[str] = []

        class Host:
            def subscribe(self, channel: str) -> Dict[str, Any]:
                asked.append(channel)
                return {"turns": []}

            def unsubscribe(self, channel: str) -> None:
                asked.append("-" + channel)

        sessions = {name: {"resource": name, "defaultChat": "ahp-chat:/" + name[-1], "modifiedAt": "2026-01-01T10:00:00.000Z", "status": 1} for name in ("ahp-session:/a", "ahp-session:/b")}
        link.sdk["ahp-session:/a"] = {"S1"}
        link._scan(Host(), sessions)  # type: ignore[arg-type]
        self.assertEqual(asked, ["ahp-chat:/b", "-ahp-chat:/b"])
        self.assertEqual(link.scanned["ahp-session:/a"], "2026-01-01T10:00:00.000Z")
        self.assertEqual(link.sdk["ahp-session:/a"], {"S1"})
        self.assertEqual(sorted(link.let_go_log), ["ahp-chat:/b"])  # the read resumed that session and released it: the exit of its extension is the board's doing
        self.assertEqual((link.let_go_log["ahp-chat:/b"]["ids"], link.let_go_log["ahp-chat:/b"]["back"]), (["b"], 0.0))


class StampTests(unittest.TestCase):
    """The host stamps a session's `modifiedAt` when it evicts it. Right after a let-go or a read of the chat the stamp is no use: the one it had before counts."""

    def test_the_stamp_of_an_eviction_gives_the_stamp_before_it_back(self) -> None:
        link = vslink.VsLink(support.REPO, enabled=False, persist=False)
        stamp = lambda wall: datetime.datetime.fromtimestamp(wall, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")  # noqa: E731
        at = time.time() - 30
        binding = {"session": "ahp-session:/a", "chat": "ahp-chat:/a"}
        for before, want in ((at - 60, True), (at - 7200, False), (0.0, False)):  # used a minute before the read: in use; used two hours before, or never known: not
            link.sessions["ahp-session:/a"] = {"resource": "ahp-session:/a", "status": 1, "modifiedAt": stamp(at + 0.4)}
            link.let_go_log["ahp-chat:/a"] = {"ids": [], "at": at, "back": 0.0, "before": before}
            self.assertEqual(link._in_use("t", binding, time.monotonic(), time.time(), 1800.0), want, before)
        link.sessions["ahp-session:/a"]["modifiedAt"] = stamp(at + 25)  # a turn that ended well after: use
        self.assertTrue(link._in_use("t", binding, time.monotonic(), time.time(), 1800.0))


class LetGoGuardTests(GuardLinkCase):
    """1.9.2 (final): the extension of a chat ends because the board let the chat go (the host releases the session): no loss. The same exit of a chat the board holds is."""

    def setUp(self) -> None:
        super().setUp()
        patch = mock.patch.object(self.link, "spare_count", return_value=0)
        patch.start()
        self.addCleanup(patch.stop)
        self.conns: List[ahp.Connection] = []
        plain = self.open_host
        self.link._opener = lambda: (lambda conn: (self.conns.append(conn), conn)[1])(plain())  # the link's own connection, for a take back the test makes itself

    def let_go(self) -> Dict[str, Any]:
        self.bound()
        with self.link.lock:
            for item in self.items:
                item["modifiedAt"] = OLD
            for item in self.link.sessions.values():
                item["modifiedAt"] = OLD
            self.link.used_at.clear()
        self.link.dirty = True
        self.link.slow_kick.set()
        self.assertTrue(until(lambda: self.chat not in self.link.chats and self.chat in self.link.let_go_log))
        return dict(self.link.let_go_log[self.chat])

    def cancelled(self) -> List[Dict[str, Any]]:
        return [action for action in self.told() if action["type"] == "chat/turnCancelled"]

    def test_the_exit_after_the_let_go_is_no_error_when_the_person_answers_but_one_after_the_take_back_is(self) -> None:
        entry = self.let_go()
        started = datetime.datetime.fromtimestamp(time.time() - 3600, datetime.timezone.utc).isoformat().replace("+00:00", "Z")
        self.states[self.chat] = chat([call("c0", status="completed")], started=started)  # a turn that has been open an hour: it waits for the person
        self.present = {"state": "gone", "since": entry["at"] + 0.01, "why": "timeout"}  # the host released the session, its extension ended
        binding = dict(self.link.bound[TASK])
        self.link._retake(self.conns[-1], TASK, binding)  # the person answers: the chat is taken back
        self.assertIn(self.chat, self.link.chats)
        self.assertGreater(self.link.let_go_log[self.chat]["back"], entry["at"])
        self.link.guard_poke = True
        self.link.wake.set()
        time.sleep(1.5)
        self.assertEqual(self.cancelled(), [])
        self.assertNotIn(TASK, self.link.guards)
        self.assertNotIn("guard", self.link.chat_of(TASK))  # the row says nothing
        self.present = {"state": "gone", "since": time.time(), "why": "timeout"}  # now it dies while the board holds the chat
        self.link.guard_poke = True
        self.link.wake.set()
        self.assertTrue(until(lambda: self.link.guards.get(TASK, {}).get("state") == "lost"), self.link.guards)
        self.assertTrue(until(self.cancelled), self.told())  # a dispatch has no answer: it is on the wire a moment later
        self.assertEqual(len(self.cancelled()), 1)


class DoctorLetGoTests(LetGoCase):
    """`harness doctor` reads the table of the extensions (`presence.json`) and what the link wrote of its let-gos (`chat-reclaim.json`, made here by the link)."""

    def put_presence(self, session: str, since: float) -> None:
        import os
        path = self.root / ".harness" / "runtime" / "presence.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"at": 1.0, "pid": os.getpid(), "sessions": {session: {"state": "gone", "since": since, "pid": 5, "why": "end"}}}), encoding="utf-8")

    def lines(self) -> List[str]:
        import doctor
        report = doctor.Report()
        doctor.check_extension_chats(report, self.root)
        return [line for line in report.lines if line.startswith("[WARN]")]

    def test_a_gone_extension_of_a_chat_the_board_let_go_is_no_warning_and_any_other_is(self) -> None:
        self.let_go_chat()
        entry = dict(self.link.let_go_log[self.chat])
        sdk = next(one for one in entry["ids"] if one != "abc")
        self.put_presence(sdk, entry["at"] + 12)
        self.assertEqual(self.lines(), [])
        self.put_presence(sdk, entry["at"] - 600)  # it ended while the board held the chat
        self.assertEqual(len(self.lines()), 1)
        self.put_presence("a-chat-nobody-let-go", entry["at"] + 12)
        self.assertEqual(len(self.lines()), 1)
        with self.link.lock:
            self.link.let_go_log[self.chat]["back"] = entry["at"] + 20  # taken back at +20
        self.link._reclaim_save()
        self.put_presence(sdk, entry["at"] + 12)
        self.assertEqual(self.lines(), [])
        self.put_presence(sdk, entry["at"] + 40)  # ended after the take back
        self.assertEqual(len(self.lines()), 1)

    def test_no_file_or_a_bad_one_says_nothing_and_the_window_runs_from_the_let_go_to_the_take_back(self) -> None:
        import doctor
        self.assertEqual(doctor.let_go_chats(self.root), [])
        from core.paths import runtime_dir
        target = runtime_dir(self.root) / vslink.RECLAIM_FILE
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("{not json", encoding="utf-8")
        self.assertEqual(doctor.let_go_chats(self.root), [])
        target.write_text(json.dumps({"let_go": [1, {"ids": "x"}, {"ids": ["a"], "at": 500.0, "back": 0.0}]}), encoding="utf-8")
        self.assertEqual([row["ids"] for row in doctor.let_go_chats(self.root)], [["a"]])
        rows = doctor.let_go_chats(self.root)
        self.assertTrue(doctor.let_go_exit(rows, "a", 600.0))
        self.assertFalse(doctor.let_go_exit(rows, "a", 100.0))
        self.assertFalse(doctor.let_go_exit(rows, "b", 600.0))
        self.assertFalse(doctor.let_go_exit(rows, "a", "later"))


class RestartLoopTests(unittest.TestCase):
    """1.9.3 (D2): after a restart of the board and the host the board resumed and let go the same chats again and again (lab 2026-12-04: 47 resumes in 5 minutes, 0.5 minute idle window). The host puts its own stamp on a session at its start, when it resumes it and
    when it evicts it; none of those is a use. The run here is the board's own looks, second by second, with a host that stamps like the real one (`stamp`); the take back and the let-go are the link's own (`_in_use`, `_note_let_go`)."""

    CHAT, SESSION = "ahp-chat:/249a924f", "ahp-session:/118a3426"
    IDLE = 30.0

    @staticmethod
    def stamp(wall: float) -> str:
        return datetime.datetime.fromtimestamp(wall, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % int(wall % 1 * 1000)

    def link(self, root: Any = None, persist: bool = False) -> vslink.VsLink:
        link = vslink.VsLink(root or support.REPO, enabled=False, persist=persist)
        link.bound = {"t": {"session": self.SESSION, "chat": self.CHAT}}
        link.sessions[self.SESSION] = {"resource": self.SESSION, "status": 1}
        return link

    def run_looks(self, link: vslink.VsLink, start: float, seconds: int, held: bool = False) -> int:
        """The looks of a link second by second from `start`: a chat in use is taken (the host stamps the session when it resumes it), one that is not is let go (it stamps it when it evicts it). The number of take backs."""
        takes, now = 0, start
        with mock.patch.object(vslink.time, "time", side_effect=lambda: now):
            if held:
                link.chats[self.CHAT] = {"state": {}}
            for second in range(seconds):
                now = start + second
                with link.lock:
                    use = link._in_use("t", link.bound["t"], time.monotonic(), now, self.IDLE)
                    kept = link.chats.get(self.CHAT)
                    if use and kept is None:
                        takes += 1
                        link.chats[self.CHAT] = {"state": {}}
                        gone = link.let_go_log.get(self.CHAT)
                        if gone is not None and not gone["back"]:
                            gone["back"] = now  # what `_take_chat` does
                        link.sessions[self.SESSION]["modifiedAt"] = self.stamp(now + 0.5)
                    elif not use and kept is not None:
                        link._note_let_go(self.CHAT, link.chats.pop(self.CHAT))
                        link.sessions[self.SESSION]["modifiedAt"] = self.stamp(now + 0.5)
        return takes

    def test_a_let_go_whose_before_is_young_does_not_take_the_chat_back_again_and_again(self) -> None:
        """The state the lab's file showed (`chat-reclaim-after-restart.json`: `at` 1796409885.347, `before` 1796409868.61, 17 s before): the take back's own stamp was written as the last use, the next let-go wrote the stamp of that take back, and so on."""
        link = self.link()
        start = 1796409885.4
        link.let_go_log[self.CHAT] = {"ids": [], "at": 1796409885.347122, "back": 0.0, "before": 1796409868.61, "chat": self.CHAT}
        link.sessions[self.SESSION]["modifiedAt"] = self.stamp(start - 0.05)  # the host's stamp of that eviction
        self.assertLessEqual(self.run_looks(link, start, 300), 1)  # one take back at most: the young `before` is a use for the rest of its window
        self.assertEqual(self.run_looks(link, start + 300, 300), 0)

    def test_the_stamp_of_a_take_back_is_no_use_either(self) -> None:
        link = self.link()
        link.let_go_log[self.CHAT] = {"ids": [], "at": 1000.0, "back": 1100.0, "before": 100.0, "chat": self.CHAT}
        link.sessions[self.SESSION]["modifiedAt"] = self.stamp(1100.6)
        self.assertEqual(link._stamp_of(self.CHAT, link.sessions[self.SESSION]), 100.0)
        link.sessions[self.SESSION]["modifiedAt"] = self.stamp(1100 + vslink.LETGO_QUIET + 5)  # a turn that ended later is one
        self.assertEqual(link._stamp_of(self.CHAT, link.sessions[self.SESSION]), 1100 + vslink.LETGO_QUIET + 5)

    def test_a_let_go_chat_stays_out_after_a_restart_of_the_board_and_the_host(self) -> None:
        """The lab: two chats let go, the board and the host restarted. The host's start stamps their sessions (the list says `idle`), the board's log of the let-go comes back from its file."""
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".harness" / "runtime").mkdir(parents=True)
            first = self.link(root, persist=True)
            first.sdk[self.SESSION] = {"db90ec3a-c3bc-4add-a4d5-8c846da22cec"}  # the Copilot id the board knows the chat's extension by
            start = 1796409000.0
            first.sessions[self.SESSION]["modifiedAt"] = self.stamp(start - 100)
            self.assertEqual(self.run_looks(first, start, 60, held=True), 0)  # idle for good: let go at once
            first._reclaim_save()
            self.assertEqual(json.loads((root / ".harness" / "runtime" / vslink.RECLAIM_FILE).read_text(encoding="utf-8"))["let_go"][0]["chat"], self.CHAT)
            second = self.link(root, persist=True)  # the board starts again, with the host just restarted
            second._load_let_go()
            self.assertEqual(second.let_go_log[self.CHAT]["before"], first.let_go_log[self.CHAT]["before"])
            self.assertEqual(second.sdk[self.SESSION], {"db90ec3a-c3bc-4add-a4d5-8c846da22cec"})  # no read of the chat for its id (that is a resume of its session)
            self.assertEqual(second.let_go_log[self.CHAT]["session"], self.SESSION)
            restart = start + 600
            second.host_born = restart - 1.0
            second.sessions[self.SESSION]["modifiedAt"] = self.stamp(restart - 1.5)  # the host's restore stamp
            self.assertEqual(self.run_looks(second, restart, 300), 0)

    def test_the_stamp_of_the_hosts_start_is_no_use_without_the_file_too_and_a_turn_after_it_is(self) -> None:
        link = self.link()
        link.host_born = 5000.0
        link.sessions[self.SESSION]["modifiedAt"] = self.stamp(4990.0)
        self.assertEqual(self.run_looks(link, 5002.0, 300), 0)  # no log of a let-go (an older board let it go): the restore stamp is not a use
        link.sessions[self.SESSION]["modifiedAt"] = self.stamp(5000.0 + vslink.HOST_BORN_AFTER + 60)  # a turn ended after the start
        with link.lock:
            self.assertTrue(link._in_use("t", link.bound["t"], time.monotonic(), 5000.0 + vslink.HOST_BORN_AFTER + 70, self.IDLE))

    def test_a_reconnect_20_minutes_after_the_hosts_start_keeps_its_start_time(self) -> None:
        """1.9.3: the host record (written by the host's own writer) is read at the first link (young: its start is known) and again at a reconnect 20 minutes later (older than 600 s): the restore stamps stay no use."""
        import tempfile
        from core import agenthost
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".harness" / "runtime").mkdir(parents=True)
            agenthost.folder(root).mkdir(parents=True)
            born = 1796409000.0
            host = agenthost.Host.__new__(agenthost.Host)
            host.root, host.pid, host.port, host.version, host.given = root, 1, 2, "x", ""
            with mock.patch.object(agenthost.paths, "utc_now", return_value=self.stamp(born)):
                host._write_record()
            link = self.link(root, persist=True)
            with mock.patch.object(vslink.time, "time", return_value=born + 60):
                link._load_host_born()
            self.assertEqual(link.host_born, born)
            link.chats.clear()  # the link was lost and comes back: its holds are cleared, the time is read again
            link.let_go_log[self.CHAT] = {"ids": [], "at": born + 100, "back": 0.0, "before": 0.0, "chat": self.CHAT}
            with mock.patch.object(vslink.time, "time", return_value=born + 1200):
                link._load_host_born()
            self.assertEqual(link.host_born, born)
            link.let_go_log.clear()
            link.sessions[self.SESSION]["modifiedAt"] = self.stamp(born - 1.0)  # the host's restore stamp
            self.assertEqual(self.run_looks(link, born + 1200, 120), 0)
            other = self.link(root, persist=True)  # a board started 20 minutes after the host start never saw it young: 0
            with mock.patch.object(vslink.time, "time", return_value=born + 1200):
                other._load_host_born()
            self.assertEqual(other.host_born, 0.0)

    def test_a_log_of_let_go_chats_with_wrong_rows_is_read_as_far_as_it_is_right(self) -> None:
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            target = root / ".harness" / "runtime" / vslink.RECLAIM_FILE
            target.parent.mkdir(parents=True)
            good = {"chat": "ahp-chat:/a", "ids": ["a"], "at": 5.0, "back": 0.0, "before": 1.0}
            target.write_text(json.dumps({"let_go": [1, {"ids": ["x"], "at": 1.0}, dict(good, chat=7), dict(good, before="x"), dict(good, at=True), good]}), encoding="utf-8")
            link = self.link(root, persist=True)
            link._load_let_go()
            self.assertEqual(link.let_go_log, {"ahp-chat:/a": good})
            target.write_text("{no", encoding="utf-8")
            self.link(root, persist=True)._load_let_go()  # says nothing


def load_tests(loader: unittest.TestLoader, tests: Any, pattern: Any) -> unittest.TestSuite:
    """Only the tests written here: the classes reuse set-ups whose own tests run in their files."""
    suite = unittest.TestSuite()
    for case in (CountTests, ReclaimTests, TakeBackTests, ReclaimLookTests, StartSlotTests, RefreshTests, WallTests, SpareSettingTests, SpareTests, ScanTests, StampTests, RestartLoopTests, LetGoGuardTests, DoctorLetGoTests):
        for name in sorted(vars(case)):
            if name.startswith("test_"):
                suite.addTest(case(name))
    return suite


if __name__ == "__main__":
    unittest.main()
