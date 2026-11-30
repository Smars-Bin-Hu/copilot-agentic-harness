"""What an answer cost and who gave it (`modules/task/superaccounts.py`, super agent rework step 20): the three layers, the totals that agree with `spent`, the `turn` line of the journal, the talk, the history, the ask to a task and the `super` topic."""

from __future__ import annotations

import copy
import json
import threading
import time
import unittest
from datetime import timedelta
from typing import Any, Dict, List
from unittest import mock

import support  # noqa: F401 - puts the engine on the path
from support import HarnessTestCase
from test_boardtopics import Clock, fake_board
from test_superbrain import DAY, NANO, BrainCase, FakeLink

from modules.task import boardtopics, superaccounts, superbrain, superhome, superjournal, supernotes

TASK_PATH = "tasks/orders-nightly-load"
TASK_NAME = "orders-nightly-load"


class AskLink(FakeLink):
    """The super chat as `FakeLink` is, and one task's chat that the link holds (what `superroute.chat_state` reads)."""

    def __init__(self) -> None:
        super().__init__()
        self.lock = threading.RLock()
        self.bound: Dict[str, Any] = {TASK_PATH: {"chat": "task-chat"}}
        self.chats: Dict[str, Any] = {"task-chat": {"state": {"turns": [], "activeTurn": None, "queuedMessages": []}}}

    def task_turn_ends(self, turn: str, credits: Any) -> None:
        done: Dict[str, Any] = {"id": turn, "state": "complete", "message": {"text": "x"}, "responseParts": [{"kind": "markdown", "id": "m", "content": "Step 2 waits for the plan."}]}
        done["usage"] = {"_meta": {"copilotUsage": {"totalNanoAiu": int(credits * NANO)}}} if credits is not None else None
        self.chats["task-chat"]["state"]["turns"].append(done)


def journal_turns(root: Any) -> List[Dict[str, Any]]:
    return [line for line in superjournal.read(root, superhome.local_day())["lines"] if line["kind"] == "turn"]


class AccountCase(BrainCase):
    def setUp(self) -> None:
        super().setUp()
        self.link = AskLink()
        self.brain = superbrain.Brain(self.root, self.link, lambda: self.rows, now=lambda: self.when, threaded=False)

    def turn(self, kind: str, credits: Any = 0.24, reply: str = "Ok.") -> None:
        self.assertEqual(self.brain.turn(kind, "request", "shown"), {"ok": True})
        self.link.finish(reply, credits=credits)
        self.brain.talk()

    def accounts(self) -> Dict[str, Any]:
        return self.brain.talk()["accounts"]

    def ask_a_task(self, turn: str = "task-turn-1") -> None:
        rec = self.brain.load()
        rec["asks"].append({"id": "ask-1", "task": TASK_NAME, "path": TASK_PATH, "text": "status?", "at": "t", "state": "sent", "turn": turn, "answer": "", "answer_at": "", "end": "", "sent": "x", "sent_ts": time.time()})
        self.brain.save(rec)


class TotalsTests(AccountCase):
    def test_one_turn_of_each_layer_is_counted_in_its_own_and_the_sum_is_what_the_chat_spent(self) -> None:
        notes = supernotes.Notes(self.root, threaded=False)
        self.assertEqual(len(notes.update({"items": [{"task": TASK_NAME, "why": "plan", "since": "2026-11-29T10:00:00Z", "title": "Plan waits"}], "mates": [{"task": TASK_NAME, "state": "you"}]})), 1)
        self.assertEqual(self.brain.ask("what first?"), {"ok": True})
        self.link.finish("This one.", credits=0.24)
        self.ask_a_task()
        self.link.task_turn_ends("task-turn-1", 0.5)
        talk = self.brain.talk()
        found = superaccounts.totals(self.brain.load(), notes.today())
        self.assertEqual(found["code"], {"n": 1})
        self.assertEqual((found["super"]["n"], found["super"]["credits"], found["super"]["by"]), (1, 0.24, {"ask": {"n": 1, "credits": 0.24}}))
        self.assertEqual((found["asked"]["n"], found["asked"]["credits"]), (1, 0.5))
        self.assertEqual(round(found["super"]["credits"] + found["super"]["other"], 3), talk["spent"])
        self.assertEqual(talk["accounts"]["code"], {"n": 0})  # the chat does not know the notes

    def test_a_message_that_carried_five_briefs_is_one_call(self) -> None:
        blocks = "\n\n".join(f"Brief of task-{index}:\nstatus: idle" for index in range(5))
        with mock.patch.object(superbrain.Brain, "briefs", return_value=blocks):
            self.assertEqual(self.brain.ask("look at them all"), {"ok": True})
        self.assertEqual(self.link.sent[0]["text"].count("Brief of "), 5)
        self.link.finish("Seen.", credits=0.2)
        found = self.accounts()
        self.assertEqual((found["super"]["n"], found["super"]["credits"]), (1, 0.2))

    def test_two_kinds_are_counted_apart(self) -> None:
        self.turn("ask", 0.24)
        self.turn("summary", 0.1)
        self.turn("ask", 0.06)
        found = self.accounts()["super"]
        self.assertEqual(found["n"], 3)
        self.assertEqual(found["by"], {"ask": {"n": 2, "credits": 0.3}, "summary": {"n": 1, "credits": 0.1}})
        self.assertEqual(found["credits"], 0.4)

    def test_a_kind_the_module_does_not_know_is_counted_under_its_own_name(self) -> None:
        for kind in ("report", "stop", "zzz"):
            self.turn(kind, 0.1)
        found = self.accounts()["super"]
        self.assertEqual(found["n"], 3)
        self.assertEqual({kind: slot["n"] for kind, slot in found["by"].items()}, {"report": 1, "stop": 1, "zzz": 1})
        self.assertEqual(superaccounts.totals({"exchanges": [{"turn": "t", "end": "complete", "kind": 7}, {"turn": "u", "end": "complete"}], "turn_nano": {}}, 0)["super"]["by"], {"ask": {"n": 2, "credits": 0.0}})

    def test_a_turn_with_no_known_cost_counts_and_adds_nothing(self) -> None:
        self.turn("ask", 0.24)
        self.turn("ask", None, "Answer with no cost.")
        talk = self.brain.talk()
        agents = [message for message in talk["messages"] if message["role"] == "agent"]
        self.assertEqual([message["credits"] for message in agents], [0.24, None])
        self.assertEqual((talk["accounts"]["super"]["n"], talk["accounts"]["super"]["credits"]), (2, 0.24))
        self.assertEqual(superaccounts.of_turn({"kind": "ask"}, None), {"layer": "super", "what": "ask", "credits": None})
        self.assertEqual(superaccounts.of_turn({"kind": "ask"}, 240_000_000), {"layer": "super", "what": "ask", "credits": 0.24})

    def test_the_events_file_may_say_more_and_the_difference_is_other_never_negative(self) -> None:
        self.turn("ask", 0.24)
        self.events("sdk-1", 0.24, 0.5)
        talk = self.brain.talk()
        self.assertEqual(talk["spent"], 0.74)
        self.assertEqual((talk["accounts"]["super"]["credits"], talk["accounts"]["super"]["other"]), (0.24, 0.5))
        self.assertEqual(round(talk["accounts"]["super"]["credits"] + talk["accounts"]["super"]["other"], 3), talk["spent"])
        self.assertEqual(superaccounts.totals({"exchanges": [], "turn_nano": {"a": 2 * NANO}, "cost": {"nano": NANO}}, 0)["super"]["other"], 0.0)  # the file says less: nothing is left over

    def test_the_numbers_of_the_module_and_of_the_chat_are_the_same_reading(self) -> None:
        turn = {"usage": {"_meta": {"copilotUsage": {"totalNanoAiu": 123_456_789}}}}
        self.assertEqual(superaccounts.turn_nano(turn), superbrain.turn_nano(turn))
        self.assertEqual((superaccounts.turn_nano({}), superaccounts.turn_nano(None)), (None, None))


class JournalTests(AccountCase):
    def test_one_line_per_ended_turn_with_layer_what_and_cost_and_never_a_second(self) -> None:
        self.assertEqual(self.brain.ask("what first?"), {"ok": True})
        self.assertEqual(journal_turns(self.root), [])  # the turn runs: nothing yet
        self.link.finish("This one.", credits=0.24)
        for _ in range(6):
            self.brain.talk()
        again = superbrain.Brain(self.root, self.link, lambda: self.rows, now=lambda: self.when, threaded=False)
        again.talk()
        lines = journal_turns(self.root)
        self.assertEqual(len(lines), 1)
        self.assertEqual((lines[0]["turn"], lines[0]["layer"], lines[0]["what"], lines[0]["cost"]), ("turn-1", "super", "ask", 0.24))

    def test_a_turn_with_no_cost_has_a_line_with_cost_null_and_each_kind_its_name(self) -> None:
        self.turn("summary", None)
        self.turn("report", 0.1)
        lines = journal_turns(self.root)
        self.assertEqual([(line["what"], line["cost"]) for line in lines], [("summary", None), ("report", 0.1)])

    def test_a_journal_that_cannot_be_written_breaks_nothing_and_the_turn_is_not_tried_again(self) -> None:
        with mock.patch.object(superjournal, "append", return_value=False) as append:
            self.turn("ask", 0.24)
            for _ in range(4):
                talk = self.brain.talk()
        self.assertEqual(append.call_count, 1)
        self.assertEqual((talk["accounts"]["super"]["n"], talk["messages"][-1]["text"]), (1, "Ok."))
        with mock.patch.object(superjournal, "append", side_effect=OSError("blocked")):
            self.turn("ask", 0.1)
        self.assertEqual(self.brain.talk()["accounts"]["super"]["n"], 2)


class TalkTests(AccountCase):
    def test_the_agents_message_has_its_layer_and_its_cost_and_the_answer_has_accounts(self) -> None:
        self.assertEqual(self.brain.ask("what first?"), {"ok": True})
        self.link.finish("This one.", credits=0.24)
        talk = self.brain.talk()
        by_role = {message["role"]: message for message in talk["messages"]}
        self.assertEqual((by_role["agent"]["layer"], by_role["agent"]["credits"]), ("super", 0.24))
        self.assertNotIn("layer", by_role["you"])
        self.assertEqual(set(talk["accounts"]), {"code", "super", "asked"})
        self.assertEqual(talk["accounts"]["super"], {"n": 1, "credits": 0.24, "other": 0.0, "by": {"ask": {"n": 1, "credits": 0.24}}})
        self.assertEqual(talk["accounts"]["asked"], {"n": 0, "credits": 0.0})

    def test_a_turn_that_still_runs_has_no_cost_yet(self) -> None:
        self.assertEqual(self.brain.ask("what first?"), {"ok": True})
        self.link.state["activeTurn"]["responseParts"] = [{"kind": "markdown", "id": "m", "content": "Looking"}]
        agent = [message for message in self.brain.talk()["messages"] if message["role"] == "agent"][0]
        self.assertEqual((agent["layer"], agent["credits"]), ("super", None))


class HistoryTests(AccountCase):
    def test_a_day_that_ended_keeps_its_accounts_with_the_notes_of_that_day(self) -> None:
        superjournal.append(self.root, "note", id="n1", task=TASK_NAME, why="plan", since="s", said="x", moment=DAY.astimezone())
        self.turn("ask", 0.24)
        self.turn("summary", 0.1)
        self.when = DAY + timedelta(days=1)
        self.assertEqual([day["day"] for day in self.brain.history()["days"]], [DAY.date().isoformat()])
        found = self.brain.history_day(DAY.date().isoformat())
        self.assertEqual(found["accounts"]["super"]["n"], 2)
        self.assertEqual(found["accounts"]["super"]["credits"], 0.34)
        self.assertEqual(found["accounts"]["super"]["by"]["summary"], {"n": 1, "credits": 0.1})
        self.assertEqual(found["accounts"]["code"]["n"], 1)

    def test_a_day_written_before_this_change_reads_back_without_accounts(self) -> None:
        folder = superbrain.history_dir(self.root)
        folder.mkdir(parents=True)
        (folder / "2026-11-10.json").write_text(json.dumps({"day": "2026-11-10", "spent": 0.3, "exchanges": [{"turn": "t1", "kind": "ask", "you": "hi", "you_at": "a", "agent": "yo", "agent_at": "b", "end": "complete"}], "asks": [], "says": []}), encoding="utf-8")
        found = self.brain.history_day("2026-11-10")
        self.assertTrue(found["ok"])
        self.assertNotIn("accounts", found)
        self.assertEqual(len(found["messages"]), 2)


class AskedTests(AccountCase):
    def test_an_ask_to_a_task_keeps_the_cost_of_the_tasks_turn_and_writes_one_asked_line(self) -> None:
        self.ask_a_task()
        self.link.task_turn_ends("task-turn-1", 0.5)
        talk = self.brain.talk()
        self.assertEqual((talk["asks"][0]["state"], talk["asks"][0]["credits"]), ("answered", 0.5))
        self.assertEqual(superaccounts.of_ask(talk["asks"][0]), {"layer": "asked", "task": TASK_NAME, "credits": 0.5})
        self.brain.talk()
        lines = journal_turns(self.root)
        self.assertEqual([(line["layer"], line["task"], line["cost"], line["turn"]) for line in lines], [("asked", TASK_NAME, 0.5, "task-turn-1")])
        self.assertEqual(talk["accounts"]["asked"], {"n": 1, "credits": 0.5})

    def test_a_turn_whose_usage_the_link_does_not_hold_has_none(self) -> None:
        self.ask_a_task()
        self.link.task_turn_ends("task-turn-1", None)
        talk = self.brain.talk()
        self.assertEqual((talk["asks"][0]["state"], talk["asks"][0]["credits"]), ("answered", None))
        self.assertEqual(talk["accounts"]["asked"], {"n": 1, "credits": None})
        self.assertEqual([(line["layer"], line["cost"]) for line in journal_turns(self.root)], [("asked", None)])

    def test_an_ask_that_is_still_open_has_no_account_yet(self) -> None:
        self.ask_a_task()
        talk = self.brain.talk()
        self.assertNotIn("credits", talk["asks"][0])
        self.assertEqual(talk["accounts"]["asked"], {"n": 0, "credits": 0.0})
        self.assertEqual(journal_turns(self.root), [])


class TopicTests(HarnessTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.board, self.clock = fake_board(), Clock()
        self.board.root = self.root
        self.board.queue = {"status": {}, "mates": [{"task": TASK_NAME, "state": "you"}], "items": []}
        self.board.talk = {"state": "idle", "messages": [], "accounts": superaccounts.totals({}, 0)}
        patch = mock.patch.object(boardtopics, "super_view", lambda board: copy.deepcopy(board.queue))
        patch.start()
        self.addCleanup(patch.stop)
        self.side = boardtopics.Side(self.board, self.clock)
        self.addCleanup(lambda: self.side.notes.flush())

    def wait(self) -> None:
        self.board.queue["items"] = [{"id": "x", "task": TASK_NAME, "why": "plan", "since": "2026-11-29T10:00:00Z", "title": "Plan waits for you", "detail": "", "waited_s": 5}]
        self.board.hub.seq += 1
        self.clock.now += boardtopics.MIN_GAP

    def test_the_super_topic_carries_the_accounts_with_the_notes_of_today_and_only_moves_when_something_new_happened(self) -> None:
        _, first, _, talk = self.side.current()
        self.assertEqual(talk["accounts"]["code"], {"n": 0})
        self.wait()
        _, second, _, talk = self.side.current()
        self.assertEqual((second, talk["accounts"]["code"]), (first + 1, {"n": 1}))
        self.assertEqual(talk["accounts"]["super"], self.board.talk["accounts"]["super"])
        for _ in range(3):  # two looks and more with nothing new: the same revision, also when the hub moved
            self.board.hub.seq += 1
            self.clock.now += boardtopics.MIN_GAP
            self.assertEqual(self.side.current()[1], second)
        self.assertEqual(self.board.talk["accounts"]["code"], {"n": 0})  # the chat's own value is not touched

    def test_a_finished_turn_changes_the_revision_once(self) -> None:
        _, first, _, _ = self.side.current()
        self.board.talk = {"state": "idle", "messages": [], "accounts": superaccounts.totals({"exchanges": [{"turn": "t", "kind": "ask", "end": "complete"}], "turn_nano": {"t": 240_000_000}}, 0)}
        self.board.hub.seq += 1
        self.clock.now += boardtopics.MIN_GAP
        self.assertEqual(self.side.current()[1], first + 1)
        self.assertEqual(self.side.current()[1], first + 1)

    def test_a_talk_with_no_accounts_is_left_as_it_is(self) -> None:
        self.board.talk = {"state": "idle", "messages": []}
        self.assertNotIn("accounts", self.side.current()[3])


if __name__ == "__main__":
    unittest.main()
