"""1.9.6 step 2 (Q3, Q4): a chat whose gate is down never makes the run stop, and no call goes on a chat with no gate.

  the relay    a turn the board's guard stopped (`nostart`, `lost`, `unjudged`) is not a person's stop: the task moves to a new chat that has a gate (once), else the run waits, "waiting for the gate", and tries again on a timer
  a refusal    the board may not send at all now (`unguarded`): the relay and the Start order keep the run on, the card says it waits for the gate, and they try again; a send that goes takes the line away
  the words    a run that stopped says why in the refusal of a worker call, as the card does
"""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from unittest import mock

import support  # noqa: F401  (puts the engine on sys.path)
from taskcase import TASK
from test_autorun import AutorunCase
from test_autorun_relay import RelayCase, chat, squeezed
from test_vslink import LinkCase, until

from core import ahp
from modules.task import autorun, autorun_relay, autorun_start, vslink

NOSTART = {"state": "nostart", "why": "never", "at": "2026-12-05T00:00:00Z", "call": ""}


class GateRelayCase(RelayCase):
    def setUp(self) -> None:
        super().setUp()
        self.moves: List[str] = []
        self.moved: Optional[str] = None  # what `move` answers: None = a new chat is being made

    def move(self, why: str) -> Optional[str]:
        self.moves.append(why)
        return self.moved

    def look(self, state: Dict[str, Any], status: str = "idle", after: float = 0, windows: Optional[Dict[str, Any]] = None, guard: Optional[Dict[str, Any]] = None) -> str:  # type: ignore[override]
        return autorun_relay.step(self.root, TASK, state, status, windows or {}, self.send, self.t0 + timedelta(seconds=after), guard=guard, move=self.move)


class GateTests(GateRelayCase):
    def test_a_turn_the_board_stopped_for_a_gate_that_is_down_moves_the_task_and_does_not_stop_the_run(self) -> None:
        for why in ("nostart", "lost", "unjudged"):
            self.setUp()
            self.assertEqual(self.look(chat("cancelled"), guard=dict(NOSTART, state=why)), "moved")
            run = self.run_state()
            self.assertEqual((self.moves, run["state"], run["stopped"], run["gate"], "moved-chat" in run["warnings"]), ([why], "on", None, {"moves": 1}, True), why)
            self.assertEqual(self.sent, [])  # nothing is sent to the chat with no gate
            self.assertTrue([item for item in self.data()["events"] if item.get("action") == "autorun-moved" or "moved" in str(item)], "a line of the task's history says it")

    def test_a_cancelled_turn_with_no_guard_mark_is_still_the_persons_stop(self) -> None:
        self.assertEqual(self.look(chat("cancelled"), guard={}), "person")
        self.assertEqual(self.look(chat("cancelled"), after=1, guard={"state": "off", "why": "policy"}), "off")
        self.assertEqual((self.moves, self.run_state()["stopped"]["why"]), ([], "person"))

    def test_a_gate_stop_is_known_from_the_line_on_the_task_after_a_board_restart(self) -> None:
        """Review round 1 (1.9.6): the guard's record is in the board's memory; after a restart the line the guard wrote on the task (made here by the guard's own writer) tells the stop apart."""
        import types
        vslink.VsLink._guard_note(types.SimpleNamespace(root=self.root), TASK, "send", "stopped", guard="nostart", turn="t9")  # another turn: no help for t1
        self.assertEqual(self.look(chat("cancelled"), guard={}), "person")
        self.setUp()
        vslink.VsLink._guard_note(types.SimpleNamespace(root=self.root), TASK, "send", "stopped", guard="lost", turn="t1")
        self.assertEqual(self.look(chat("cancelled"), guard={}), "moved")
        self.assertEqual((self.moves, self.run_state()["state"]), (["lost"], "on"))

    def test_a_move_that_cannot_be_made_waits_for_the_gate_and_is_tried_again_on_a_timer(self) -> None:
        self.moved = "unguarded"
        self.assertEqual(self.look(chat("cancelled"), guard=NOSTART), "gate-wait")
        run = self.run_state()
        self.assertEqual((run["state"], run["gate"]["moves"], run["gate"]["state"], "waiting-gate" in run["warnings"], "moved-chat" in run["warnings"]), ("on", 0, "waiting", True, False))
        wait = autorun_relay.GATE_BACKOFF[0]
        self.assertEqual(self.look(chat("cancelled"), after=wait - 1, guard=NOSTART), "gate-wait")
        self.assertEqual(len(self.moves), 1, "not before its time")
        self.moved = None
        self.assertEqual(self.look(chat("cancelled"), after=wait + 1, guard=NOSTART), "moved")
        run = self.run_state()
        self.assertEqual((len(self.moves), "waiting-gate" in run["warnings"], "moved-chat" in run["warnings"], run["state"]), (2, False, True, "on"))
        self.assertEqual(self.sent, [])

    def test_when_the_new_chat_has_no_gate_either_the_run_waits_and_wakes_the_chat_once_after_each_wait(self) -> None:
        self.set_run(gate={"moves": 1})  # the task was moved once already
        first = autorun_relay.GATE_BACKOFF[0]
        self.assertEqual(self.look(chat("cancelled", turn="g1"), guard=NOSTART), "gate-wait")
        self.assertEqual(self.moves, [], "moved once: no second new chat")
        self.assertIn("waiting-gate", self.run_state()["warnings"])
        self.assertEqual(self.look(chat("cancelled", turn="g1"), after=first - 1, guard=NOSTART), "gate-wait")
        self.assertEqual(self.sent, [])  # no call while the gate is down
        grace = autorun.settings(self.root)["relay"]["grace_seconds"]
        self.look(chat("cancelled", turn="g1"), after=first + 1, guard=NOSTART)  # the wait is over: one wake on the chat as it is (after the usual grace)
        self.assertEqual(self.run_state()["gate"]["state"], "probed")
        self.assertEqual(self.look(chat("cancelled", turn="g1"), after=first + 2 + grace, guard=NOSTART), "relayed")
        self.assertEqual([text for text, _ in self.sent], [autorun.relay_text(self.root, TASK)])
        later = first + 3 + grace
        self.assertEqual(self.look(chat("cancelled", turn="g2"), after=later, guard=NOSTART), "gate-wait")  # the wake was stopped again: a longer wait
        gate = self.run_state()["gate"]
        self.assertEqual((gate["state"], gate["tries"]), ("waiting", 2))
        self.assertEqual(self.look(chat("cancelled", turn="g2"), after=later + autorun_relay.GATE_BACKOFF[1] - 1, guard=NOSTART), "gate-wait")
        self.assertEqual(self.run_state()["state"], "on")

    def test_a_turn_that_ends_well_after_the_wait_brings_the_line_and_the_gate_state_away(self) -> None:
        self.set_run(gate={"moves": 1, "state": "probed", "tries": 1, "next_at": self.t0.isoformat()}, warnings=["waiting-gate", "moved-chat"])
        self.assertEqual(self.look(chat("complete", turn="ok1"), after=5, guard={}), "wait")
        run = self.run_state()
        self.assertEqual((run["gate"], run["warnings"]), (None, ["moved-chat"]))

    def test_a_pit_is_not_left_set_when_the_gate_is_down(self) -> None:
        self.set_run(pit={"why": "compact", "at": self.t0.isoformat()})
        self.look(chat("cancelled"), guard=NOSTART)
        self.assertIsNone(self.run_state()["pit"])


class RefusedSendTests(GateRelayCase):
    def test_a_relay_the_board_may_not_send_keeps_the_run_on_says_it_waits_for_the_gate_and_the_next_send_takes_the_line_away(self) -> None:
        grace = autorun.settings(self.root)["relay"]["grace_seconds"]
        self.look(chat())
        self.answer = vslink.Refused("unguarded")
        self.assertEqual(self.look(chat(), after=grace + 1), "refused")
        run = self.run_state()
        self.assertEqual((run["state"], run["warnings"], run["steps"]), ("on", ["waiting-gate"], 0))
        self.assertEqual(self.look(chat(), after=grace + 2), "refused")  # the thread holds it back for RELAY_HOLD; here the step is called again: still on, one line
        self.assertEqual(self.run_state()["warnings"], ["waiting-gate"])
        self.answer = None
        self.assertEqual(self.look(chat(), after=grace + 3), "relayed")
        self.assertEqual(self.run_state()["warnings"], [])

    def test_a_refusal_that_is_not_about_the_gate_adds_no_line(self) -> None:
        grace = autorun.settings(self.root)["relay"]["grace_seconds"]
        self.look(chat())
        self.answer = vslink.Refused("not-idle")
        self.assertEqual(self.look(chat(), after=grace + 1), "refused")
        self.assertEqual(self.run_state()["warnings"], [])


class StartGateTests(AutorunCase):
    def setUp(self) -> None:
        super().setUp()
        self.prepare()
        self.on(options={"compact_percent": 70})
        self.now = datetime.now(timezone.utc)
        self.sent: List[str] = []
        self.answer: Optional[BaseException] = vslink.Refused("unguarded")

    def do(self, kind: str, text: str, model: Any, plan: Any) -> Optional[BaseException]:
        self.sent.append(text)
        return self.answer

    def look(self, order: Dict[str, Any], state: Dict[str, Any], after: float = 0) -> str:
        return autorun_start.step(self.root, TASK, order, state, "idle", self.do, self.now + timedelta(seconds=after))

    def test_a_start_the_board_may_not_send_does_not_end_the_run_it_waits_for_the_gate_and_tries_again(self) -> None:
        order = dict(autorun_start.new_order({"id": "claude-haiku-5.5"}, self.now), stage="send")
        state: Dict[str, Any] = {"turns": []}
        self.assertEqual(self.look(order, state), "wait-gate")
        data = self.data()["autorun"]
        self.assertEqual((data["state"], data["warnings"], data["stopped"]), ("on", ["waiting-gate"], None))
        self.assertEqual(self.look(order, state, autorun_start.GATE_RETRY - 1), "wait-gate")
        self.assertEqual(len(self.sent), 1, "not before its time")
        self.assertEqual(self.look(order, state, autorun_start.GATE_RETRY + 1), "wait-gate")
        self.assertEqual(len(self.sent), 2)
        self.answer = None
        self.assertEqual(self.look(order, state, 2 * autorun_start.GATE_RETRY + 5), "sent")
        self.assertEqual((self.data()["autorun"]["warnings"], order["stage"]), ([], "verify"))

    def test_the_compact_of_the_start_order_waits_for_the_gate_too(self) -> None:
        order = dict(autorun_start.new_order({"id": "claude-haiku-5.5"}, self.now), stage="compact")
        self.assertEqual(self.look(order, {"turns": [{"id": "t1", "state": "complete", "message": {"text": "go"}}]}), "wait-gate")
        self.assertEqual((self.sent, self.data()["autorun"]["state"]), (["/compact"], "on"))


class StopWordsTests(AutorunCase):
    def test_a_refused_worker_call_says_why_the_run_stopped_in_the_words_of_the_card(self) -> None:
        self.prepare()
        self.on()
        self.assertEqual(autorun.deny_off(self.data()), autorun.say("subagents.deny.off") if not self.data().get("autorun", {}).get("stopped") else autorun.deny_off(self.data()))
        with __import__("modules.task.task", fromlist=["x"]).locked(self.root, TASK) as data:
            autorun.stop_in(data, "error", "the board could not send")
        found = autorun.deny_off(self.data())
        card_words = autorun.say("autorun.why.error")
        self.assertIn(card_words, found)
        self.assertIn("the board could not send", found)
        self.assertEqual(found, autorun.say("subagents.deny.stopped", why=autorun.say("note.detail", what=card_words, detail="the board could not send")))

    def test_a_task_that_never_ran_autorun_has_the_plain_words(self) -> None:
        self.assertEqual(autorun.deny_off(None), autorun.say("subagents.deny.off"))
        self.assertEqual(autorun.deny_off({"autorun": {"state": "off"}}), autorun.say("subagents.deny.off"))


class MoveChatTests(LinkCase):
    """`VsLink._move_chat`: the task goes on in a new chat of the board, with the hand-over, and the Start order waits for that chat."""

    def bound(self) -> str:
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1), self.link.status())
        with self.link.lock:
            return self.link.bound[TASK]["chat"]

    def test_the_new_chat_is_made_for_the_task_with_the_handover_and_the_order_leaves_the_old_chat_alone(self) -> None:
        old = self.bound()
        with mock.patch.object(self.link, "create") as create, mock.patch.object(self.link, "_unguarded", return_value=None):
            self.assertIsNone(self.link._move_chat(mock.Mock(), TASK, "nostart"))
        plan, first = create.call_args.args[0], create.call_args.args[1]
        self.assertEqual(plan["name"], tasks_name(self.root))  # the chat goes on with this task: bound to it at once, as "Go on in a new chat" does
        self.assertTrue(first.startswith("/harness-my-task "), first[:80])
        self.assertIn(TASK.split("/")[-1], first)
        self.assertEqual(self.link.starts[TASK]["leave"], old)
        self.assertEqual(self.link.starts[TASK]["stage"], "config")

    def test_nothing_is_made_when_a_chat_is_being_made_or_the_board_may_not_send(self) -> None:
        self.bound()
        with mock.patch.object(self.link, "create") as create, mock.patch.object(self.link, "_unguarded", return_value="missing"):
            self.assertEqual(self.link._move_chat(mock.Mock(), TASK, "nostart"), "unguarded")  # no chat can be guarded: none is made, the run waits for the gate
            with mock.patch.object(self.link, "made_stage", return_value="asking"):
                self.assertEqual(self.link._move_chat(mock.Mock(), TASK, "nostart"), "making")
            with mock.patch.object(self.link, "create_blocked", return_value="off"):
                self.assertEqual(self.link._move_chat(mock.Mock(), TASK, "nostart"), "off")
        create.assert_not_called()
        self.assertNotIn(TASK, self.link.starts)

    def test_a_host_that_refuses_is_a_reason_not_a_crash(self) -> None:
        self.bound()
        with mock.patch.object(self.link, "create", side_effect=vslink.Refused("not-ready")), mock.patch.object(self.link, "_unguarded", return_value=None):
            self.assertEqual(self.link._move_chat(mock.Mock(), TASK, "nostart"), "not-ready")

    def test_the_start_order_of_a_moved_task_sends_nothing_to_the_old_chat_and_goes_when_that_chat_could_not_be_made(self) -> None:
        old = self.bound()
        sent: List[str] = []
        order = dict(autorun_start.new_order({"id": "claude-haiku-5.5"}, datetime.now(timezone.utc)), leave=old)
        with self.link.lock:
            self.link.starts[TASK] = order
        with mock.patch.object(autorun_start, "step", side_effect=lambda *a, **k: sent.append("step") or "wait"), mock.patch.object(self.link, "made_stage", return_value="asking"), \
                mock.patch.object(vslink, "RELAY_EVERY", 0.05):
            self.link.start_at = 0.0
            self.link._starts(mock.Mock())
            self.assertEqual((sent, TASK in self.link.starts), ([], True), "the new chat is being made: the order waits, nothing goes to the old chat")
            with mock.patch.object(self.link, "made_stage", return_value=""):
                self.link.start_at = 0.0
                self.link._starts(mock.Mock())
        self.assertEqual((sent, TASK in self.link.starts), ([], False), "the new chat was not made: the order is dropped, the run goes on as it was")


def tasks_name(root: Any) -> str:
    from modules.task import task as task_ops
    from core import tasks
    return str((tasks.read(root, TASK) or {}).get("name") or task_ops.name_of(TASK))


if __name__ == "__main__":
    unittest.main()
