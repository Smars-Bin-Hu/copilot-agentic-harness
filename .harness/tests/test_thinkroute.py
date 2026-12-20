"""Where a message of the board goes (1.9, layer 2 of the long-task cost plan): the lines of `thinkroute.place`, and the board's sends that follow them. A warm, full chat is compacted first; a cold,
long chat whose TASK.md is up to date goes on in a new chat with a head start, on the model and the window the thinking level gives a new chat; anything not known keeps the chat."""

from __future__ import annotations

import os
import threading
import time
from typing import Any, Dict, List, Optional

import unittest

from taskcase import TASK, TaskCase

from modules.task import boardserve, chatsend, superbrief, task as task_ops, thinkfacts, thinkroute, vslink

SONNET, OPUS = "claude-sonnet-5.5", "claude-opus-5.5"


def listed(name: str) -> Dict[str, Any]:
    return {"id": name, "name": name, "thinking": {"levels": ["low", "medium", "high"], "default": "medium", "key": "thinkingLevel", "labels": {}},
            "context": {"sizes": [{"id": 200000, "label": "200K"}, {"id": 1000000, "label": "1M"}], "default": 200000}}


MODELS = [listed(SONNET), listed(OPUS)]


def facts(**over: Any) -> Dict[str, Any]:
    return {"bound": True, "state": "idle", "cache": "cold", "history": 55000 + 70000, "fixed": 55000, "reread": 18000, "handoff": "fresh", "autorun": False, "making": False, **over}


class PlaceTests(unittest.TestCase):
    def at(self, **over: Any) -> Dict[str, Any]:
        return thinkroute.place(facts(**over), {})

    def test_the_lines(self) -> None:
        found = self.at()
        self.assertEqual((found["compact_line"], found["new_line"], found["history"]), (100000.0, 55000.0, 70000.0))  # R 18k, F 55k: compact at 2.5R + F, new chat at max(2R, F) (1.9.6: F, this chat's own start, stands where 55,000 and 60,000 stood)
        self.assertEqual(thinkroute.lines(40000, {})["new"], 80000.0)  # a task that reads much back: the line goes up with it
        self.assertEqual(thinkroute.lines(40000, {})["compact"], 158000.0)  # F not measured: the default of a main chat, 58k

    def test_the_lines_follow_the_fixed_start_of_the_chat_and_a_caller_may_give_its_own(self) -> None:
        for kind, head in (("main", 58000), ("worker", 8000), ("reviewer", 7500)):  # step 0: what each kind of chat holds before its first message
            got = thinkroute.lines(18000, {}, float(head))
            self.assertEqual((got["compact"], got["new"]), (45000.0 + head, max(36000.0, head)), kind)
        self.assertEqual(thinkroute.lines(18000, {"compact_plus": 20000, "new_floor": 90000}, 58000.0), {"compact": 65000.0, "new": 90000.0})  # a caller's own lines (`superspare`); the policy has no such key (`thinkfacts.rules` drops them)

    def test_a_wake_of_autorun_may_go_to_a_new_chat_a_message_of_the_person_may_not(self) -> None:
        self.assertEqual((self.at(autorun=True, wake=True)["chat"], self.at(autorun=True, wake=True)["reason"]), ("new", "cold_long"))
        self.assertEqual(self.at(autorun=True, wake=True, handoff="stale")["reason"], "cold_stale")  # the hand-over is still needed
        self.assertEqual(self.at(autorun=True, wake=True, cache="warm")["chat"], "keep")  # a warm chat is not moved
        self.assertEqual(self.at(autorun=True, wake=True, history=55000 + 20000)["reason"], "small")  # a small message part stays
        self.assertEqual(self.at(autorun=True, wake=True, state="busy")["reason"], "not_idle")

    def test_cold_and_long_goes_to_a_new_chat_when_the_handover_is_fresh(self) -> None:
        self.assertEqual((self.at()["chat"], self.at()["reason"]), ("new", "cold_long"))
        self.assertEqual((self.at(handoff="stale")["chat"], self.at(handoff="stale")["reason"]), ("keep", "cold_stale"))  # memory is never traded for tokens
        self.assertEqual(self.at(handoff=None)["reason"], "cold_stale")
        self.assertEqual(self.at(history=55000 + 55000)["chat"], "keep")  # on the line itself (max(2R, F) = 55k): kept
        self.assertEqual((self.at(autorun=True)["chat"], self.at(autorun=True)["reason"]), ("keep", "autorun"))

    def test_warm_and_full_is_compacted_first(self) -> None:
        self.assertEqual((self.at(cache="warm")["chat"], self.at(cache="warm")["reason"]), ("keep", "warm"))  # 70k of history: under 100k
        found = self.at(cache="warm", history=55000 + 100001)
        self.assertEqual((found["chat"], found["reason"]), ("compact", "warm_full"))
        self.assertEqual(self.at(cache="warm", history=55000 + 100001, autorun=True)["chat"], "compact")  # autorun is never moved, but may be compacted

    def test_what_is_not_known_keeps_the_chat(self) -> None:
        for over, reason in (({"bound": False}, "no_chat"), ({"state": "busy"}, "not_idle"), ({"state": "input"}, "not_idle"), ({"making": True}, "making"),
                             ({"cache": None}, "unknown"), ({"history": None}, "unknown")):
            found = self.at(**over)
            self.assertEqual((found["chat"], found["reason"]), ("keep", reason), over)
            self.assertIn(found["reason"], thinkroute.REASONS)
        self.assertEqual(self.at(history=1000, cache="warm")["reason"], "small")
        self.assertEqual(self.at(reread=None)["reread"], 18000.0)


def state_of(model: str, tokens: int, ago: float) -> Dict[str, Any]:
    """A chat whose last turn began `ago` seconds ago and holds `tokens` tokens."""
    return {"turns": [{"id": "t1", "state": "complete", "startedAt": int((time.time() - ago) * 1000), "duration": 5000, "message": {"text": "go", "model": {"id": model}},
                       "usage": {"model": model, "inputTokens": tokens, "outputTokens": 0}}], "activeTurn": None}


class FakeLink:
    """What the board asks of the link. `cache` is told through `view` (busy is warm) and the record (none here: an idle chat's cache is then not known unless the test says)."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.chats: Dict[str, Any] = {}
        self.bound: Dict[str, Any] = {}
        self.making = ""
        self.sent: List[Dict[str, Any]] = []
        self.made: List[Dict[str, Any]] = []
        self.refuse_kind: Dict[str, BaseException] = {}

    def hold(self, state: Dict[str, Any]) -> None:
        self.chats, self.bound = {"c1": {"state": state}}, {TASK: {"chat": "c1", "session": "s1"}}

    def chat_of(self, task: str, name: str = "") -> Dict[str, Any]:
        state = self.chats["c1"]["state"]
        usage = state["turns"][-1]["usage"]
        return {"bound": True, "state": "idle", "model": usage["model"], "context": {"used": usage["inputTokens"] + usage["outputTokens"]}}

    def model_list(self) -> List[Dict[str, Any]]:
        return [dict(item) for item in MODELS]

    def check(self, task: str, kind: str) -> str:
        return ""

    def turn_mark(self, task: str) -> Any:
        return ("", "", "")

    def made_stage(self, name: str) -> str:
        return self.making

    def dispatch(self, kind: str, task: str, text: str = "", model: Any = None, attachments: Any = None, plan: Any = None) -> Dict[str, Any]:
        if kind in self.refuse_kind:
            raise self.refuse_kind[kind]
        self.sent.append({"kind": kind, "text": text, "model": model})
        return {"chat": "c1", "title": "job1", "turn": "t2"}

    def create(self, plan: Dict[str, Any], text: str, attachments: Any = None, cid: str = "") -> Dict[str, Any]:
        self.made.append({"plan": plan, "text": text})
        return {"session": "s2", "chat": "c2", "title": "new one"}


class BoardCase(TaskCase):
    def setUp(self) -> None:
        super().setUp()
        self.new()
        self.link = FakeLink()
        self.board = boardserve.Board(self.root, False, 8797, [])
        self.board.link = self.link
        with task_ops.locked(self.root, TASK) as data:
            data["waiting"] = {"since": "2026-10-20T00:00:00+00:00", "why": "go-plan"}

    def chat(self, tokens: int, ago: float, cache: Optional[str], task_md_fresh: bool = True) -> None:
        self.link.hold(state_of(SONNET, tokens, ago))
        path = self.root / TASK / "TASK.md"
        path.write_text("# task\n\n- **Status**: developing\n- **Doing now**: step 2\n- **Next step**: step 3\n", encoding="utf-8")
        when = time.time() - (1 if task_md_fresh else ago + 1000)
        os.utime(str(path), (when, when))
        self.cache = cache

    def go(self) -> str:
        from unittest import mock

        with mock.patch.object(thinkfacts, "cache_of", lambda *args, **kw: self.cache):
            return self.board.wake_go(TASK)

    def history(self) -> List[str]:
        return [item["what"] for item in (task_ops.read(self.root, TASK) or {}).get("events", [])]

    def rows(self) -> List[Dict[str, Any]]:
        import json

        return [json.loads(line) for line in chatsend.sent_file(self.root, TASK).read_text(encoding="utf-8").splitlines()]


class BoardTests(BoardCase):
    def test_a_cold_long_chat_goes_on_in_a_new_chat_with_a_head_start(self) -> None:
        self.chat(55000 + 150000, 3600, "cold")
        self.assertEqual(self.go(), "message")
        self.assertEqual(self.link.sent, [])
        made = self.link.made[0]
        self.assertTrue(made["text"].startswith("/harness-my-task "))
        self.assertIn(chatsend.TEMPLATES["go-plan"], made["text"])  # the go-on words of the board go with it
        self.assertIn(superbrief.HANDOVER_HEAD, made["text"])
        self.assertIn("doing now: step 2", made["text"])
        self.assertEqual(made["plan"]["name"], "job1")  # bound to the task when it is made
        self.assertEqual(made["plan"]["model"]["id"], SONNET)  # level 0: the default model of a new chat
        self.assertIn("board-new", self.history())
        row = self.rows()[-1]
        self.assertEqual((row["kind"], row["place"]["chat"], row["place"]["reason"]), ("new-chat", "new", "cold_long"))

    def test_a_new_chat_of_a_task_that_reads_much_back_opens_large(self) -> None:
        self.chat(55000 + 150000, 3600, "cold")
        with open(self.root / TASK / "TODO.md", "a", encoding="utf-8") as handle:
            handle.write("x" * 4 * 60000)  # 60k tokens of steps: a new chat reads back more than 100k
        self.assertEqual(self.go(), "message")
        self.assertEqual(self.link.made[0]["plan"]["model"]["config"]["contextSize"], 1000000)

    def test_a_cold_chat_whose_task_file_is_old_is_kept(self) -> None:
        self.chat(55000 + 150000, 3600, "cold", task_md_fresh=False)
        self.assertEqual(self.go(), "message")
        self.assertEqual((self.link.made, [item["kind"] for item in self.link.sent]), ([], ["send"]))
        self.assertEqual(self.rows()[-1]["place"]["reason"], "cold_stale")

    def test_a_warm_full_chat_is_compacted_then_the_message_queued(self) -> None:
        self.chat(55000 + 120000, 60, "warm")
        self.assertEqual(self.go(), "message")
        self.assertEqual([(item["kind"], item["text"] == chatsend.COMPACT_TEXT) for item in self.link.sent], [("send", True), ("queue", False)])
        self.assertIn("board-compact", self.history())

    def test_a_compaction_that_ended_first_sends_the_message_plainly(self) -> None:
        self.chat(55000 + 120000, 60, "warm")
        self.link.refuse_kind["queue"] = vslink.Refused("not-busy")
        self.assertEqual(self.go(), "message")
        self.assertEqual([item["kind"] for item in self.link.sent], ["send", "send"])

    def test_a_small_chat_is_kept(self) -> None:
        self.chat(55000 + 30000, 3600, "cold")
        self.assertEqual(self.go(), "message")
        self.assertEqual(([item["kind"] for item in self.link.sent], self.link.made), (["send"], []))

    def test_no_second_chat_while_one_is_being_made(self) -> None:
        self.chat(55000 + 150000, 3600, "cold")
        self.link.making = "sent"
        self.assertEqual(self.go(), "message")
        self.assertEqual((self.link.made, self.rows()[-1]["place"]["reason"]), ([], "making"))

    def test_a_wake_after_an_approval_is_placed_too(self) -> None:
        self.chat(55000 + 150000, 3600, "cold")
        from unittest import mock

        with mock.patch.object(thinkfacts, "cache_of", lambda *args, **kw: "cold"):
            self.assertEqual(self.board.wake_why(TASK, "approved: go on"), "")
        self.assertIn("approved: go on", self.link.made[0]["text"])

    def test_a_placing_that_fails_sends_as_before(self) -> None:
        self.chat(55000 + 150000, 3600, "cold")
        from unittest import mock

        with mock.patch.object(thinkfacts, "place_of", side_effect=RuntimeError("broken")):
            self.assertEqual(self.board.wake_go(TASK), "message")
        self.assertEqual(([item["kind"] for item in self.link.sent], self.link.made), (["send"], []))


if __name__ == "__main__":
    unittest.main()
