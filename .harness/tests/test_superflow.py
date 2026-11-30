"""From the person's words to a pressed button (1.9): a real board, a real task and the real `Board.press`; only the host of the super chat is a fake.

`superbrain` (the turn, `tick`) -> `superrun` (the order, the journal) -> `superexec` (what may be pressed) -> `Board.press` -> the page's own handler -> the `acts` events, and the result back in `talk()`."""

from __future__ import annotations

import json
import unittest
from unittest import mock
from typing import Any, Dict, List

from taskcase import TASK
from test_boardacts import ActsCase
from test_superbrain import DAY, FakeLink

from modules.task import boardserve, superbrain, superhome, superjournal, superrun


def block(*items: Dict[str, Any]) -> str:
    return "\n<harness-proposals>\n" + json.dumps(list(items)) + "\n</harness-proposals>"


class FlowTests(ActsCase):
    def setUp(self) -> None:
        super().setUp()
        self.board = self.boards[0]
        self.name = boardserve.Board.row_name(TASK)
        self.host = FakeLink()
        self.brain = superbrain.Brain(self.root, self.host, self.board.rows, now=lambda: DAY, served=lambda: self.board.served, threaded=False)
        self.brain.run = superrun.Runner(self.root, self.board.press, self.board.rows, lambda: self.board.served).run  # as `Board.__init__` wires its own

    def by_super(self) -> List[Dict[str, Any]]:
        return [line for line in self.told if line.get("by") == "super" or line.get("state") in ("done", "failed", "not-applied")]

    def did(self) -> List[Dict[str, Any]]:
        return [line for line in superjournal.read(self.root, superhome.local_day(superhome.now()))["lines"] if line["kind"] == "did"]

    def paused(self) -> bool:
        return bool(next(row for row in self.board.rows()["rows"] if row["name"] == self.name).get("paused_since"))

    def turn(self, words: str, reply: str, token: Any) -> Dict[str, Any]:
        self.assertTrue(self.brain.ask(words, token=token)["ok"])
        self.host.finish(reply)
        self.brain.tick()
        return self.brain.talk()["messages"][-1]

    def test_the_words_name_the_task_and_the_board_presses_the_button_and_says_so(self) -> None:
        said = self.turn(f"pause {self.name}", "Putting it aside." + block({"kind": "action", "action": "pause", "task": self.name}), self.token())
        self.assertEqual((said["text"], len(said["proposals"])), ("Putting it aside.", 1))
        one = said["proposals"][0]
        self.assertEqual((one["auto"], one["did"]["status"]), ("do", "done"))
        self.assertTrue(self.paused())
        lines = self.by_super()
        self.assertEqual([(line["state"], line.get("by", "")) for line in lines], [("accepted", "super"), ("done", "")])
        self.assertEqual((lines[0]["task"], lines[0]["action"], lines[0]["cid"]), (self.name, "pause", lines[1]["cid"]))
        self.assertEqual([(line["state"], line["act"], line["task"], line["cid"]) for line in self.did()], [("start", "pause", self.name, lines[0]["cid"]), ("done", "pause", self.name, lines[0]["cid"])])
        self.brain.tick()
        self.brain.tick()
        self.assertEqual(len(self.by_super()), 2)  # once

    def test_save_report_writes_the_page_once_and_the_card_tells_the_file(self) -> None:
        self.frozen()
        words = f"save {self.name} as an HTML report"
        reply = "Saving it." + block({"kind": "action", "action": "save report", "task": self.name})
        runs, real = [], self.brain.run
        self.brain.run = lambda *args: runs.append(args) or real(*args)  # the turn's own id and token, to run the same turn again
        made, page_of = [], self.board.saved_report
        self.board.saved_report = lambda name: made.append(page_of(name)) or made[-1]  # the page the board made at the moment it wrote (a second later the page's own clock may say another "waited" time)
        said = self.turn(words, reply, self.token())
        self.board.saved_report = page_of
        one = said["proposals"][0]
        self.assertEqual((one["auto"], one["did"]["status"]), ("do", "done"))
        wanted = self.root / one["did"]["file"]
        self.assertEqual(wanted.parent, self.root / ".workspace" / "reports" / "tasks" / self.name)
        self.assertEqual(len(made), 1)
        self.assertEqual(wanted.read_text(encoding="utf-8"), made[0][1])  # what was written is the page "Save as one file" gives, whole
        self.assertEqual(wanted.name, made[0][0])
        lines = self.by_super()
        self.assertEqual((lines[0]["state"], lines[0]["by"], lines[0]["action"]), ("accepted", "super", "report"))
        before, writes = wanted.stat().st_mtime_ns, []
        original = boardserve.common.replace_text
        with mock.patch.object(boardserve.common, "replace_text", lambda *args: writes.append(args) or original(*args)):
            self.brain.tick()
            self.brain.tick()
            again = superrun.Runner(self.root, self.board.press, self.board.rows, lambda: self.board.served).run(runs[0][0], "ask", words, reply, token=self.token())
        self.assertEqual((len(runs), writes, wanted.stat().st_mtime_ns, len(self.by_super())), (1, [], before, 2))
        self.assertEqual((again[0]["status"], again[0]["verdict"]), ("done", "do"))

    def test_a_question_or_a_task_the_words_do_not_name_is_a_card_and_nothing_is_pressed(self) -> None:
        for words in (f"should I pause {self.name}?", "pause the noisy one"):
            said = self.turn(words, "It could be paused." + block({"kind": "action", "action": "pause", "task": self.name}), self.token())
            self.assertEqual((said["proposals"][0]["auto"], "did" in said["proposals"][0]), ("card", False), words)
        self.assertEqual((self.paused(), self.by_super(), self.did()), (False, [], []))

    def test_without_a_paired_browser_nothing_is_pressed(self) -> None:
        for token in (None, "not-a-token"):
            said = self.turn(f"pause {self.name}", "Putting it aside." + block({"kind": "action", "action": "pause", "task": self.name}), token)
            self.assertEqual((said["proposals"][0]["auto"], said["proposals"][0]["why"]), ("card", "unpaired"))
        self.assertEqual((self.paused(), self.by_super()), (False, []))

    def test_a_send_that_fails_is_told_with_the_boards_reason_and_carries_the_composed_message(self) -> None:
        words = f"tell {self.name} to rerun the load with {{yesterday}}"
        said = self.turn(words, "Asking it." + block({"kind": "send", "task": self.name, "fields": {"goal": "rerun the load", "done": "the load ran"}}), self.token())
        one = said["proposals"][0]
        self.assertEqual((one["auto"], one["did"]["status"]), ("do", "failed"))  # no host for the task's chat in this test: the board's own refusal
        self.assertTrue(one["did"]["said"])
        start = self.did()[0]
        self.assertEqual((start["state"], start["act"]), ("start", "send"))
        text = start["text"]  # the template of the task's kind in the board's language, the fields, then the person's words as typed
        self.assertTrue("rerun the load" in text and "the load ran" in text and "{goal}" not in text and "{scope}" not in text)
        self.assertTrue(text.endswith("\n" + words) and len(text.splitlines()) > 4)
        self.assertEqual(one["text"], start["text"])  # the card shows what the board sent
        self.assertEqual(self.did()[1]["state"], "failed")


if __name__ == "__main__":
    unittest.main()
