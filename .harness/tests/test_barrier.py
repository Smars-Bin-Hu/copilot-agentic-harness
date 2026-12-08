"""1.9.6 step 1: `/compact` is a barrier, and a turn is followed by its own end, not by a clock.

  the reducer      the host starts a queued message as a turn and says so in `queuedMessageId` (it sends no `pendingMessageRemoved`): the message is not waiting any more (raw actions of step 0)
  the barrier      a steer sent while a `/compact` runs is queued, for the host to run it as the next turn
  the parked queue a `/compact` that ended cancelled or in error leaves the host's queue parked: the board starts the first message itself, once
  the Start order  waits for a busy chat with no limit and says so on the run card; follows the `/compact` turn; a failed compaction is noted in the run
"""

from __future__ import annotations

import copy
import unittest
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

import support  # noqa: F401  (puts the engine on sys.path)
from taskcase import SESSION, TASK
from test_autorun import AutorunCase
from test_vslink import LinkCase, chat_state, until

from core import ahp
from modules.task import autorun, autorun_start, chatctx, vslink

# The raw actions of step 0 (item 2, scenario S2/S3: a message queued behind a `/compact`; the host runs it as a turn the moment the compaction ends)
RAW_QUEUED = {"type": "chat/pendingMessageSet", "kind": "queued", "id": "da27c642", "message": {"text": "Do not use any tool. Reply only with the word QUEUED.", "origin": {"kind": "user"}, "model": {"id": "claude-haiku-5.5"}}}
RAW_STARTED = {"type": "chat/turnStarted", "turnId": "4185ddb0", "startedAt": "2026-12-05T07:54:45.503Z", "message": {"text": "Do not use any tool. Reply only with the word QUEUED.", "origin": {"kind": "user"}, "model": {"id": "claude-haiku-5.5"}}, "queuedMessageId": "da27c642"}
GONE = "ahp-chat:/abc"


def compact_turn(result: str = "complete", after: int = 20, out: int = 0, ident: str = "c1") -> Dict[str, Any]:
    return {"id": ident, "state": result, "message": {"text": "/compact"}, "responseParts": [], "usage": {"model": "gpt-6-luna", "inputTokens": after, "outputTokens": out}}


class ReducerTests(unittest.TestCase):
    def test_a_queued_message_the_host_started_is_not_waiting_any_more_and_another_one_still_is(self) -> None:
        state: Dict[str, Any] = {"turns": [], "activeTurn": None, "queuedMessages": []}
        ahp.reduce_chat(state, RAW_QUEUED)
        ahp.reduce_chat(state, dict(RAW_QUEUED, id="second"))
        self.assertEqual([item["id"] for item in state["queuedMessages"]], ["da27c642", "second"])
        ahp.reduce_chat(state, RAW_STARTED)
        self.assertEqual([item["id"] for item in state["queuedMessages"]], ["second"])
        self.assertEqual(state["activeTurn"]["id"], "4185ddb0")

    def test_a_turn_with_no_queued_message_id_leaves_the_queue_alone(self) -> None:
        state: Dict[str, Any] = {"turns": [], "activeTurn": None, "queuedMessages": []}
        ahp.reduce_chat(state, RAW_QUEUED)
        ahp.reduce_chat(state, {key: value for key, value in RAW_STARTED.items() if key != "queuedMessageId"})
        self.assertEqual([item["id"] for item in state["queuedMessages"]], ["da27c642"])


class CompactionTests(unittest.TestCase):
    def test_a_compaction_worked_when_its_turn_is_complete_wrote_nothing_and_the_size_dropped(self) -> None:
        self.assertTrue(chatctx.compaction_ok(compact_turn(after=56937), 85978))  # step 0, S1: 85,978 -> 56,937
        self.assertFalse(chatctx.compaction_ok(compact_turn(after=39746), 39111), "S4: nothing to compact: complete, but larger")
        self.assertFalse(chatctx.compaction_ok(compact_turn(after=1000, out=50), 5000), "it wrote: not a compaction")
        self.assertFalse(chatctx.compaction_ok(compact_turn("cancelled", after=1000), 5000), "S3: a cancelled turn tells nothing")
        self.assertFalse(chatctx.compaction_ok(compact_turn("error"), 5000))
        self.assertFalse(chatctx.compaction_ok(dict(compact_turn(), usage=None), 5000), "no usage: not known, not done")
        self.assertTrue(chatctx.compaction_ok(compact_turn(after=1000), None), "the size before is not known: the first two tests only")

    def test_the_ring_says_so_when_the_newest_turn_is_a_compaction_that_did_not_work(self) -> None:
        before = {"id": "t1", "state": "complete", "message": {"text": "go"}, "usage": {"inputTokens": 5000, "outputTokens": 100}}
        self.assertTrue(chatctx.compact_failed({"turns": [before, compact_turn(after=5100)], "activeTurn": None}))
        self.assertFalse(chatctx.compact_failed({"turns": [before, compact_turn(after=900)], "activeTurn": None}))
        self.assertFalse(chatctx.compact_failed({"turns": [compact_turn(after=900), before], "activeTurn": None}), "an older compaction is not the newest turn")
        self.assertFalse(chatctx.compact_failed({"turns": [before, compact_turn(after=5100)], "activeTurn": {"id": "t3", "message": {"text": "go"}}}), "a turn runs: nothing to say yet")


class LinkBarrierTests(LinkCase):
    def compacting(self) -> None:
        state = chat_state(SESSION)
        state["status"] = ahp.IN_PROGRESS
        state["activeTurn"] = {"id": "c1", "startedAt": "2026-10-31T11:00:00.000Z", "message": {"text": "/compact"}, "responseParts": [], "usage": None}
        self.states[self.chat] = state
        self.items[0]["status"] = ahp.IN_PROGRESS

    def actions(self) -> List[Dict[str, Any]]:
        return [message["params"]["action"] for message in self.host.seen if message.get("method") == "dispatchAction"]

    def test_a_steer_while_a_compaction_runs_is_a_queued_message(self) -> None:
        self.compacting()
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1), self.link.status())
        self.assertTrue(until(lambda: self.link.chats.get(self.chat)))
        self.link.dispatch("steer", TASK, "and this too")
        self.assertTrue(until(lambda: [item for item in self.actions() if item["type"] == "chat/pendingMessageSet"]), self.actions())  # the fake host records it a moment after the call returns
        sent = [item for item in self.actions() if item["type"] == "chat/pendingMessageSet"]
        self.assertEqual([(item["kind"], item["message"]["text"]) for item in sent], [("queued", "and this too")])
        with self.link.lock:
            kept = copy.deepcopy(self.link.chats[self.chat]["state"]["queuedMessages"])
        self.assertEqual([(item["kind"], item["text"]) for item in kept], [("queued", "and this too")], "the board shows it as queued, not as sent into the turn")

    def test_a_steer_in_any_other_turn_is_still_a_steer(self) -> None:
        state = chat_state(SESSION)
        state["status"] = ahp.IN_PROGRESS
        state["activeTurn"] = {"id": "w1", "startedAt": "2026-10-31T11:00:00.000Z", "message": {"text": "work"}, "responseParts": [], "usage": None}
        self.states[self.chat] = state
        self.items[0]["status"] = ahp.IN_PROGRESS
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1), self.link.status())
        self.assertTrue(until(lambda: self.link.chats.get(self.chat)))
        self.link.dispatch("steer", TASK, "turn left")
        self.assertTrue(until(lambda: [item for item in self.actions() if item["type"] == "chat/pendingMessageSet"]), self.actions())
        self.assertEqual([item["kind"] for item in self.actions() if item["type"] == "chat/pendingMessageSet"], ["steering"])

    def test_the_board_starts_the_queue_a_cancelled_compaction_left_parked_once(self) -> None:
        """Step 0, S3: the host did not run the queued message after a cancelled `/compact`; it waited for some other turn."""
        state = chat_state(SESSION)
        state["turns"].append(compact_turn("cancelled"))
        state["queuedMessages"] = [{"id": "q1", "kind": "queued", "message": {"text": "my words"}}, {"id": "q2", "kind": "queued", "message": {"text": "second"}}]
        self.states[self.chat] = state
        self.link.start()
        self.assertTrue(until(lambda: [item for item in self.actions() if item["type"] == "chat/turnStarted"]), self.actions())
        sent = self.actions()
        self.assertEqual([(item["type"], item.get("id")) for item in sent if item["type"] == "chat/pendingMessageRemoved"], [("chat/pendingMessageRemoved", "q1")])
        self.assertEqual([item["message"]["text"] for item in sent if item["type"] == "chat/turnStarted"], ["my words"])
        self.assertFalse(until(lambda: len([item for item in self.actions() if item["type"] == "chat/turnStarted"]) > 1, 1.5), "once: the second waits for the first, as the host does it")

    def test_a_queue_behind_a_compaction_that_worked_is_left_to_the_host(self) -> None:
        state = chat_state(SESSION)
        state["turns"].append(compact_turn("complete"))
        state["queuedMessages"] = [{"id": "q1", "kind": "queued", "message": {"text": "mine"}}]
        self.states[self.chat] = state
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1), self.link.status())
        self.assertFalse(until(lambda: self.actions(), 1.5))


class StartOrderTests(AutorunCase):
    """The Start order against `autorun_start.step` with made chats and a made clock."""

    def setUp(self) -> None:
        super().setUp()
        self.prepare()
        self.on(options={"compact_percent": 70})
        self.now = datetime.now(timezone.utc)
        self.sent: List[Any] = []

    def do(self, kind: str, text: str, model: Any, plan: Any) -> None:
        self.sent.append(text)
        return None

    def order(self, **more: Any) -> Dict[str, Any]:
        return dict(autorun_start.new_order({"id": "claude-haiku-5.5"}, self.now), **more)

    def look(self, order: Dict[str, Any], state: Dict[str, Any], status: str, after: float = 0) -> str:
        return autorun_start.step(self.root, TASK, order, state, status, self.do, self.now + timedelta(seconds=after))

    def warnings(self) -> List[str]:
        return list(self.data()["autorun"]["warnings"])

    def test_a_busy_chat_at_start_is_waited_for_with_no_limit_and_the_card_says_so(self) -> None:
        order = self.order(stage="compact")
        state = {"turns": [{"id": "t1", "state": "complete", "message": {"text": "go"}, "usage": {"inputTokens": 100, "outputTokens": 0}}], "activeTurn": None}
        for after in (1, 400, 3600, 86400):
            self.assertEqual(self.look(order, state, "busy", after), "wait")
        self.assertEqual((self.sent, self.data()["autorun"]["state"], self.warnings()), ([], "on", ["waiting-chat"]))
        self.assertEqual(self.look(order, state, "idle", 86401), "compact")  # free: it goes on, and the line is gone
        self.assertEqual((self.sent, self.warnings()), (["/compact"], []))

    def test_a_run_switched_off_while_it_waited_for_the_chat_does_not_say_it_waits(self) -> None:
        """1.9.16 (work PC, 2026-12-08): the card said "Autorun stopped" and, under it, "Waiting for the chat to be free ... The run starts when it is"."""
        order = self.order(stage="compact")
        state = {"turns": [{"id": "t1", "state": "complete", "message": {"text": "go"}, "usage": {"inputTokens": 100, "outputTokens": 0}}], "activeTurn": None}
        self.assertEqual(self.look(order, state, "busy", 1), "wait")
        autorun.turn_off(self.root, TASK, interactive=True)
        self.assertEqual((self.data()["autorun"]["state"], self.warnings(), autorun.status(self.root, TASK)["warnings"]), ("off", [], []))
        with autorun.task_ops.locked(self.root, TASK) as data:  # a record written before 1.9.16 keeps the line: the card does not show it
            data["autorun"]["warnings"] = ["waiting-chat", "model-not-switched"]
        self.assertEqual(autorun.status(self.root, TASK)["warnings"], ["model-not-switched"])

    def test_a_message_queued_behind_the_compaction_does_not_stop_the_run_whatever_the_clock_says(self) -> None:
        """D2: the host runs the queued message the moment `/compact` ends, so the chat is never seen idle in between; 300 s later the run used to end."""
        order = self.order(stage="compact")
        before = {"id": "t1", "state": "complete", "message": {"text": "go"}, "usage": {"inputTokens": 62000, "outputTokens": 0}}
        self.look(order, {"turns": [before], "activeTurn": None}, "idle")
        self.assertEqual(self.sent, ["/compact"])
        running = {"turns": [before], "activeTurn": {"id": "c1", "message": {"text": "/compact"}}}
        self.assertEqual(self.look(order, running, "busy", 2), "compacting")
        queued = {"turns": [before, compact_turn(after=59000)], "activeTurn": {"id": "q1", "message": {"text": "the person's message"}}}  # the queued turn runs a 330 s command
        self.assertEqual(self.look(order, queued, "busy", 3), "compacted")
        self.assertEqual(order["stage"], "send")
        for after in (4, 305, 900):
            self.assertEqual(self.look(order, queued, "busy", after), "wait")
        self.assertEqual((self.data()["autorun"]["state"], self.data()["autorun"]["stopped"]), ("on", None), "no autorun-off")
        self.assertEqual(self.look(order, {"turns": [before, compact_turn(after=59000), {"id": "q1", "state": "complete", "message": {"text": "x"}}], "activeTurn": None}, "idle", 1000), "sent")
        self.assertEqual(self.sent, ["/compact", "/harness-autorun"])

    def test_a_compaction_that_did_not_work_is_noted_in_the_run_and_the_order_goes_on(self) -> None:
        order = self.order(stage="compact", sent=self.now.isoformat(), compact_before=["t1"], compact_size=5000)
        state = {"turns": [{"id": "t1", "state": "complete", "message": {"text": "go"}}, compact_turn(after=5100)], "activeTurn": None}
        self.assertEqual(self.look(order, state, "idle", 1), "compacted")
        self.assertEqual(self.data()["autorun"]["compact_try"], {"failed": 1})
        self.assertEqual(self.look(order, state, "idle", 2), "sent")


class StartWorthTests(StartOrderTests):  # noqa: the parent's tests run again here: cheap
    """1.9.6 (Q1, Q7): the Start order compacts only when the routing line says it is worth it; a cold, long chat goes to a new chat; the rest is left as it is."""

    HISTORY = {"turns": [{"id": "t1", "state": "complete", "message": {"text": "go"}, "usage": {"inputTokens": 62000, "outputTokens": 0}}], "activeTurn": None}

    def config(self, place: Any, move: Any = None, expect: str = "config") -> Any:
        order = self.order()
        self.assertEqual(autorun_start.step(self.root, TASK, order, self.HISTORY, "idle", self.do, self.now, place=place, move=move), expect)
        return order

    def test_a_small_or_cold_or_unknown_chat_is_not_compacted(self) -> None:
        for decided in ({"chat": "keep", "reason": "small"}, {"chat": "keep", "reason": "cold"}, {"chat": "keep", "reason": "unknown"}, {}):
            self.assertEqual(self.config(lambda decided=decided: decided)["stage"], "send", decided)
        self.assertEqual(self.config(None)["stage"], "send", "no way to ask: not compacted")

        def broken() -> Dict[str, Any]:
            raise OSError("no file")

        self.assertEqual(self.config(broken)["stage"], "send", "a helper that fails does not compact")

    def test_a_warm_chat_over_the_line_is_compacted_first(self) -> None:
        self.assertEqual(self.config(lambda: {"chat": "compact", "reason": "warm_full"})["stage"], "compact")

    def test_a_chat_with_no_history_is_never_asked(self) -> None:
        asked: List[Any] = []
        order = self.order()
        autorun_start.step(self.root, TASK, order, {"turns": []}, "idle", self.do, self.now, place=lambda: asked.append(1) or {"chat": "compact"})
        self.assertEqual((order["stage"], asked), ("send", []))

    def test_a_cold_long_chat_goes_to_a_new_chat_and_the_order_is_over_for_the_old_one(self) -> None:
        moved: List[str] = []
        order = self.config(lambda: {"chat": "new", "reason": "cold_long"}, lambda why: moved.append(why), "moved")  # a move that works returns None
        self.assertEqual((moved, order["stage"]), (["cold"], "over"))
        self.assertEqual(self.sent, [], "nothing goes to the old chat")
        run = self.data()["autorun"]
        self.assertEqual((run["state"], "moved-cold" in run["warnings"]), ("on", True))

    def test_when_the_new_chat_cannot_be_made_the_chat_is_left_as_it_is_not_compacted(self) -> None:
        order = self.config(lambda: {"chat": "new", "reason": "cold_long"}, lambda why: "unguarded")
        self.assertEqual(order["stage"], "send")


if __name__ == "__main__":
    unittest.main()
