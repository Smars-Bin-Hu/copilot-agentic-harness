"""chat-reclaim: the board holds only the chats in use. Every subscription keeps the host's session, and with it one extension process; a chat nobody uses for
CHAT_IDLE_MINUTES is let go (as often as it was subscribed, so the host can evict it), it is taken back when it is used again, and a board start takes back only
the chats used lately, a few at a time."""

from __future__ import annotations

import datetime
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
            self.link.viewed_at.clear()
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

    def test_the_task_page_keeps_the_chat_and_takes_it_back(self) -> None:
        self.link.start()
        self.assertTrue(until(lambda: self.chat in self.link.chats))
        self.idle_since(OLD)
        self.assertTrue(until(lambda: self.chat not in self.link.chats))
        boardserve.seen_by_page(self.link, TASK)  # the person opens the task page
        self.assertTrue(until(lambda: self.chat in self.link.chats))
        with self.link.lock:
            self.link.viewed_at[TASK] = time.monotonic() - 31 * 60  # left 31 minutes ago
        self.link.dirty = True
        self.assertTrue(until(lambda: self.chat not in self.link.chats))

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
    for case in (CountTests, ReclaimTests, StartSlotTests, RefreshTests, WallTests):
        for name in sorted(vars(case)):
            if name.startswith("test_"):
                suite.addTest(case(name))
    return suite


if __name__ == "__main__":
    unittest.main()
