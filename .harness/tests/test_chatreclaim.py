"""chat-reclaim: the board holds only the chats in use. Every subscription keeps the host's session, and with it one extension process; a chat nobody uses for
CHAT_IDLE_MINUTES is let go (as often as it was subscribed, so the host can evict it), it is taken back when it is used again, and a board start takes back only
the chats used lately, a few at a time."""

from __future__ import annotations

import datetime
import json
import threading
import time
import unittest
from typing import Any, Dict, List
from unittest import mock

import support  # noqa: F401 - HARNESS_VSCODE_CLI=off
from taskcase import TASK
from test_judgeguard import CONNECTED, NOW, GuardLinkTests, call, chat, kinds
from test_vslink import LinkCase, until

from core import ahp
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


class ReclaimTests(LinkCase):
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


class LetGoCase(LinkCase):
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
        self.assertEqual(len(calls), vslink.TAKE_TRIES)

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
        from core.paths import runtime_dir
        self.assertFalse((runtime_dir(self.root) / vslink.RECLAIM_FILE).exists())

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


class StartSlotTests(GuardLinkTests):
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


def load_tests(loader: unittest.TestLoader, tests: Any, pattern: Any) -> unittest.TestSuite:
    """Only the tests written here: the classes reuse set-ups whose own tests run in their files."""
    suite = unittest.TestSuite()
    for case in (CountTests, ReclaimTests, TakeBackTests, ReclaimLookTests, StartSlotTests, RefreshTests, WallTests):
        for name in sorted(vars(case)):
            if name.startswith("test_"):
                suite.addTest(case(name))
    return suite


if __name__ == "__main__":
    unittest.main()
