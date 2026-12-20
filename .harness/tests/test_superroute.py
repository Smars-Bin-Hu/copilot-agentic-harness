"""What a task's chat said in the super agent view (`superroute.said_of`, `blocks_of`), and the `asks` of old records in the talk and the history. The 1.8.2 call that made them (`/api/super/route`) is gone."""

from __future__ import annotations

import json
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict
from unittest import mock

import support  # noqa: F401 - puts the engine on the path
from taskcase import TASK
from test_boardserve import ServeCase
from test_superview import result, row

from core import ahp
from modules.task import boardserve, superbrain, superroute, task as task_ops, vslink

CHAT, SESSION = "ahp-chat:/job", "ahp-session:/job"


class RouteLink(vslink.VsLink):
    """A link that is ready and knows one task's chat, with no host."""

    def __init__(self, root: Any) -> None:
        super().__init__(root, enabled=False)
        self.ready = True
        self.why = "ok"
        self.bound[TASK] = {"session": SESSION, "chat": CHAT, "how": "test", "title": "job"}
        self.sessions[SESSION] = {"status": ahp.IDLE, "title": "job"}
        self.chats[CHAT] = {"state": {"status": 1, "turns": [], "activeTurn": None, "queuedMessages": []}, "tool_at": ""}


class RouteCase(ServeCase):
    def make_link(self) -> Any:
        self.vs = RouteLink(self.root)
        return self.vs

    def talk(self) -> Dict[str, Any]:
        return self.request("POST", "/api/super/talk", {})[1]

    def setUp(self) -> None:
        super().setUp()
        self.cookie = self.pair()


class SaidTests(RouteCase):
    def test_the_last_ended_turns_words_are_found_and_cut(self) -> None:
        self.assertEqual(superroute.said_of(self.vs, TASK), "")  # no turn yet
        self.vs.chats[CHAT]["state"]["turns"] = [{"id": "t1", "state": "complete", "responseParts": [{"kind": "toolCall"}, {"kind": "markdown", "content": "Which table: a or b?"}]}]
        self.assertEqual(superroute.said_of(self.vs, TASK), "Which table: a or b?")
        self.vs.chats[CHAT]["state"]["turns"].append({"id": "t2", "state": "complete", "responseParts": [{"kind": "markdown", "content": "x" * 3000}]})
        said = superroute.said_of(self.vs, TASK)
        self.assertEqual(len(said), superroute.MAX_SAID)
        self.assertTrue(said.endswith("…"))
        self.assertEqual(len(superroute.said_of(self.vs, TASK, superroute.MAX_SAY)), 3000)  # the thread keeps the whole words

    def test_only_the_final_message_not_the_progress_lines(self) -> None:
        parts = [{"kind": "markdown", "content": "The gate holds this read."}, {"kind": "toolCall"}, {"kind": "markdown", "content": "I'll run it again."}, {"kind": "reasoning", "content": "hm"},
                 {"kind": "markdown", "content": "Now update LOG.md."}, {"kind": "toolCall"}, {"kind": "markdown", "content": "The new fields are not there."}, {"kind": "systemNotification"}, {"kind": "markdown", "content": "Do you know where?"}]
        self.vs.chats[CHAT]["state"]["turns"] = [{"id": "t1", "state": "complete", "responseParts": parts}]
        self.assertEqual(superroute.said_of(self.vs, TASK), "The new fields are not there.\nDo you know where?")
        self.vs.chats[CHAT]["state"]["turns"][0]["responseParts"] = [{"kind": "markdown", "content": "Last words."}, {"kind": "toolCall"}]  # ended on a tool call: its last text block
        self.assertEqual(superroute.said_of(self.vs, TASK), "Last words.")

    def test_nothing_while_a_turn_runs(self) -> None:
        # 1.8.47 (work PC): the Stop hook marks the wait before the host ends the turn; the last ended turn is then the one before, and its words were shown as the new reply
        self.vs.chats[CHAT]["state"]["turns"] = [{"id": "t1", "state": "complete", "responseParts": [{"kind": "markdown", "content": "Old reply."}]}]
        self.vs.chats[CHAT]["state"]["activeTurn"] = {"id": "t2", "responseParts": [{"kind": "markdown", "content": "New reply."}]}
        self.assertEqual(superroute.said_of(self.vs, TASK), "")
        self.vs.chats[CHAT]["state"]["turns"].append(self.vs.chats[CHAT]["state"].pop("activeTurn"))
        self.assertEqual(superroute.said_of(self.vs, TASK), "New reply.")

    def test_the_pulse_moves_when_a_turn_starts_or_ends_not_on_each_word(self) -> None:
        state = self.vs.chats[CHAT]["state"]
        state["turns"] = [{"id": "t1", "state": "complete", "responseParts": []}]
        first = self.vs.pulse()
        state["activeTurn"] = {"id": "t2", "responseParts": [{"kind": "markdown", "content": "a"}]}
        running = self.vs.pulse()
        self.assertNotEqual(first, running)
        state["activeTurn"]["responseParts"].append({"kind": "markdown", "content": "b"})
        self.assertEqual(self.vs.pulse(), running)  # more words: no full poll
        state["turns"].append(state.pop("activeTurn"))
        self.assertNotIn(self.vs.pulse(), (first, running))
        self.vs.ready = False
        self.assertTrue(self.vs.pulse().startswith("x:"))
        self.vs.ready = True

    def test_a_chat_the_link_does_not_know_says_nothing(self) -> None:
        self.assertEqual(superroute.said_of(self.vs, ".workspace/sandbox/tasks/other"), "")
        self.vs.ready = False
        self.assertEqual(superroute.said_of(self.vs, TASK), "")

    def test_a_stopped_item_carries_said_in_api_super(self) -> None:
        self.vs.chats[CHAT]["state"]["turns"] = [{"id": "t1", "state": "complete", "responseParts": [{"kind": "markdown", "content": "Shall I go on?"}]}]
        rows = result(row(TASK, "stopped", name=task_ops.name_of(TASK)), row(TASK + "x", "plan", name="other"))
        with mock.patch.object(boardserve.Board, "rows", return_value=rows):
            items = self.request("POST", "/api/super", {})[1]["items"]
            self.assertEqual([(item["task"], item["why"], item.get("said")) for item in items], [("other", "plan", None), ("job1", "stopped", "Shall I go on?")])  # only a stopped, accepted or cancelled wait has the words
            self.request("POST", "/api/super", {})  # polled again: the words stay one line of the task's thread
            says = self.talk()["says"]
            self.assertEqual([(one["id"], one["task"], one["why"], one["text"]) for one in says], [(items[1]["id"], "job1", "stopped", "Shall I go on?")])
            self.vs.chats.clear()  # the link does not know the chat now
            item = self.request("POST", "/api/super", {})[1]["items"][1]
        self.assertEqual(item["why"], "stopped")
        self.assertNotIn("said", item)


def old_ask(**more: Any) -> Dict[str, Any]:
    """An ask as 1.8.2 kept it in a day's record."""
    return dict({"id": "ask-1", "task": task_ops.name_of(TASK), "path": TASK, "text": "status?", "at": "2026-11-17T09:30:00+00:00", "state": "answered", "turn": "turn-1", "answer": "All good.",
                 "answer_at": "2026-11-17T09:31:00+00:00", "end": "complete", "sent": "/harness-ask\nstatus?", "sent_ts": 1.0}, **more)


class HistoryTests(RouteCase):
    def keep(self, brain: Any, *asks: Dict[str, Any]) -> None:
        with brain.lock:
            rec = brain.load()
            rec["asks"] = list(asks)
            brain.save(rec)

    def test_the_asks_of_an_old_record_are_kept_with_the_day_and_the_history_returns_them(self) -> None:
        day = datetime(2026, 11, 17, 9, 30)
        clock = {"now": day}
        brain = superbrain.Brain(self.root, self.vs, lambda: result(), now=lambda: clock["now"])
        self.keep(brain, old_ask())
        self.assertEqual(brain.talk()["asks"][0]["state"], "answered")
        clock["now"] = day + timedelta(days=1)
        self.assertEqual(brain.talk()["asks"], [])  # a new day starts empty
        self.assertEqual(brain.history(), {"days": [{"day": "2026-11-17", "turns": 1, "spent": 0.0, "archived": False}]})
        found = brain.history_day("2026-11-17")
        self.assertTrue(found["ok"])
        self.assertEqual(found["messages"], [])
        self.assertEqual([(item["id"], item["task"], item["text"], item["state"], item["answer"], item["end"]) for item in found["asks"]], [("ask-1", task_ops.name_of(TASK), "status?", "answered", "All good.", "complete")])
        self.assertNotIn("sent", found["asks"][0])  # what was sent and when stay in the record only
        self.assertNotIn("path", found["asks"][0])

    def test_an_ask_that_was_never_answered_stays_as_it_was(self) -> None:
        """The answers are no longer read back: an open ask of an old record is shown as kept, and a record with the folder path in `task` reads as the short name."""
        brain = superbrain.Brain(self.root, self.vs, lambda: result())
        open_one = old_ask(task=TASK, state="sent", answer="", answer_at="", end="")
        del open_one["path"]
        self.keep(brain, open_one)
        self.vs.chats[CHAT]["state"]["turns"] = [{"id": "turn-1", "state": "complete", "message": {"text": "/harness-ask\nstatus?"}, "responseParts": [{"kind": "markdown", "content": "late"}]}]
        ask = brain.talk()["asks"][0]
        self.assertEqual((ask["task"], ask["state"], ask["answer"]), (task_ops.name_of(TASK), "sent", ""))

    def test_an_old_record_with_no_asks_and_a_bad_entry_are_read_as_nothing(self) -> None:
        path = superbrain.file_of(self.root)
        brain = superbrain.Brain(self.root, self.vs, lambda: result())
        record = brain.fresh()
        del record["asks"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record), encoding="utf-8")
        self.assertEqual(brain.talk()["asks"], [])
        record["asks"] = [{"nope": 1}, "text", {"id": "a", "task": TASK, "text": "q", "state": "sent", "at": "", "turn": "", "answer": "", "answer_at": "", "end": ""}]
        path.write_text(json.dumps(record), encoding="utf-8")
        self.assertEqual([item["id"] for item in brain.talk()["asks"]], ["a"])


class BlocksTests(RouteCase):
    """The words a task or the super agent said carry their markdown tree, so the Super view draws them as the Live tab does (one parser: mdtree)."""

    def test_words_get_the_tree_and_no_words_get_none(self) -> None:
        found = superroute.blocks_of("## Result\n\n- one\n- **two**\n\n| a | b |\n| --- | --- |\n| 1 | 2 |\n\n```sql\nSELECT 1;\n```")
        self.assertEqual([block["t"] for block in found], ["h", "ul", "table", "code"])
        for nothing in ("", "   ", None, 7, ["x"]):
            self.assertEqual(superroute.blocks_of(nothing), [])

    def test_an_empty_fence_left_at_the_end_is_dropped(self) -> None:
        self.assertEqual([block["t"] for block in superroute.blocks_of("Done.\n\n```\n```")], ["p"])

    def test_drawn_copies_the_entry_and_leaves_one_without_words_alone(self) -> None:
        entry = {"text": "**hi**"}
        out = superroute.drawn(entry)
        self.assertEqual(out["blocks"][0]["t"], "p")
        self.assertNotIn("blocks", entry)  # the stored record never takes the tree
        bare = {"answer": ""}
        self.assertIs(superroute.drawn(bare, "answer", "answer_blocks"), bare)

    def test_the_talk_sends_an_answer_with_its_tree_and_stores_none(self) -> None:
        clock = {"now": datetime(2026, 11, 17, 9, 30)}
        brain = superbrain.Brain(self.root, self.vs, lambda: result(), now=lambda: clock["now"])
        with brain.lock:
            rec = brain.load()
            rec["asks"] = [old_ask(answer="## Status\n\n- all good")]
            brain.save(rec)
        ask = brain.talk()["asks"][0]
        self.assertEqual([block["t"] for block in ask["answer_blocks"]], ["h", "ul"])
        self.assertNotIn("answer_blocks", superbrain.file_of(self.root).read_text(encoding="utf-8"))
        clock["now"] += timedelta(days=1)
        self.assertNotIn("answer_blocks", brain.history_day("2026-11-17")["asks"][0])  # the history page draws no asks: no tree is sent for them


if __name__ == "__main__":
    unittest.main()
