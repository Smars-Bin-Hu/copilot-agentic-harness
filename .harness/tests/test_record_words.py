"""1.9.5 (U-f, second half): every Task Record row is in plain words: no engine word (`offwork`), no command text (`/harness-my-task Go on with ...`), every kind the engine writes has its own label."""

from __future__ import annotations

import os
import re
import unittest
from pathlib import Path
from unittest import mock

import support  # noqa: F401 - puts the engine on the path

from core import messages
from modules.task import common, taskdesk

ENGINE = Path(__file__).resolve().parents[1] / "engine"


class RecordWordsTests(unittest.TestCase):
    def setUp(self) -> None:
        patch = mock.patch.dict(os.environ, {"HARNESS_LANGUAGE": "en"})
        patch.start()
        messages.reset()  # the language is read once per process: without these the first file to ask kept English for every file after it in the same process
        self.addCleanup(messages.reset)
        self.addCleanup(patch.stop)

    def rows(self, events: list) -> list:
        return taskdesk.history({"events": events})

    def test_off_work_says_so_in_words(self) -> None:
        row = self.rows([{"at": "2026-12-04T10:00:00Z", "what": "pause", "detail": "offwork"}])[0]
        self.assertNotIn("offwork", row["label"] + row["detail"])
        self.assertEqual(row["detail"], "")

    def test_a_go_on_is_not_the_command_that_made_it(self) -> None:
        for what, words in (("new-chat", messages.text("event.detail.newchat")), ("send", messages.text("event.detail.goon"))):
            row = self.rows([{"at": "2026-12-04T10:00:00Z", "what": what, "detail": "Chat 1: /harness-my-task Go on with the task alpha. Read its files first."}])[0]
            self.assertNotIn("harness-my-task", row["detail"])
            self.assertIn(words, row["detail"])
        plain = self.rows([{"at": "2026-12-04T10:00:00Z", "what": "send", "detail": "Chat 1: please look at the totals"}])[0]
        self.assertEqual(plain["detail"], "Chat 1: please look at the totals")  # the person's own words stay

    def test_the_boards_pick_of_a_chat_has_a_label(self) -> None:
        row = self.rows([{"at": "2026-12-04T10:00:00Z", "what": "board-compact", "detail": "warm_full: history 90000, reread 20000, lines 80000/150000"}])[0]
        self.assertNotEqual(row["label"], "board-compact")
        self.assertNotIn("_", row["detail"])

    def test_every_kind_written_has_a_label(self) -> None:
        table = messages.table("en")
        zh = messages.table("zh")
        for key in ("event.pause.offwork", "event.board-compact", "event.think-level", "event.subagents-set", "event.review-self", "event.performance", "desk.via.board"):
            self.assertIn(key, table)
            self.assertIn(key, zh, key)
        written = set()
        for path in ENGINE.glob("modules/task/*.py"):
            written.update(re.findall(r'\bnote\(\s*(?:[a-z_]+\s*,\s*)?(?:[a-z_]+\s*,\s*)?"([a-z0-9-]+)"', path.read_text(encoding="utf-8")))
        known = {"allow-env", "link", "test-runner", "board-", "approval", "paused", "held", "failed", "refused", "waiting", "context", "compacted", "intake", "problems", "reread"}  # the last two are the insight notes of taskinsight (a local note(), not an event)
        missing = sorted(what for what in written if f"event.{what}" not in table and what not in known)
        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
