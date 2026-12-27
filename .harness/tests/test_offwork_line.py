"""1.9.5 step 12b: the line beside the sun and moon buttons (Off work / On work), the Undo that takes back only what Off work put aside, one task that fails, the held-call mark in the state dots,
and the progress lines of the other many-at-once actions (archive, dismiss all)."""
from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from typing import Any, Dict
from unittest import mock

from support import HarnessTestCase, payload

from core import messages
from modules.task import tasklife

WEB = Path(__file__).resolve().parent.parent / "engine" / "modules" / "task" / "web"
CORE = Path(__file__).resolve().parent.parent / "engine" / "core"
S1, S2, S3 = "session-one", "session-two", "session-three"


def source(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


class OnWorkTests(HarnessTestCase):
    def setUp(self) -> None:
        super().setUp()
        for session in (S1, S2, S3):
            self.hook(payload("UserPromptSubmit", session, prompt="hello"))
        patcher = mock.patch.dict(os.environ, {"COPILOT_HOME": self.env["COPILOT_HOME"]})
        patcher.start()
        self.addCleanup(patcher.stop)
        for name, session in (("aaa", S1), ("bbb", S2), ("ccc", S3)):
            self.cli_json("task", "new", name, "--kind", "rca", "--session-id", session)
            self.hook(payload("Stop", session))

    def paused(self, name: str) -> bool:
        path = self.root / ".workspace" / "tasks" / name / ".task" / "task.json"
        if not path.exists():
            found = list(self.root.glob("**/" + name + "/.task/task.json"))
            path = found[0]
        return bool(json.loads(path.read_text(encoding="utf-8")).get("paused"))

    def test_only_takes_back_just_the_named_tasks_and_keeps_the_others_aside(self) -> None:
        tasklife.offwork(self.root, interactive=True)
        back = tasklife.onwork(self.root, interactive=True, only=["aaa"])
        self.assertEqual((back["resumed"], back["still_paused"], back["failed"]), (["aaa"], [], []))  # an earlier Off work's tasks are not "paused by hand"
        self.assertFalse(self.paused("aaa"))
        self.assertTrue(self.paused("bbb") and self.paused("ccc"))

    def test_one_task_that_cannot_be_taken_back_is_named_and_the_others_come_back(self) -> None:
        tasklife.offwork(self.root, interactive=True)
        real, calls = tasklife.resume_in, []

        def flaky(data: Dict[str, Any]) -> bool:
            calls.append(1)
            if len(calls) == 2:
                raise RuntimeError("the chat could not start")
            return real(data)

        with mock.patch.object(tasklife, "resume_in", flaky):
            back = tasklife.onwork(self.root, interactive=True)
        self.assertEqual((len(back["resumed"]), len(back["failed"])), (2, 1))
        self.assertIn("could not start", back["failed"][0]["why"])
        self.assertEqual(sorted(back["resumed"] + [back["failed"][0]["name"]]), ["aaa", "bbb", "ccc"])


class PageTests(unittest.TestCase):
    def test_the_line_is_a_node_of_the_top_bar_and_the_press_shows_at_once(self) -> None:
        board = source("board.js")
        self.assertIn('h("div", {class: "lb-top br-top"}, home, sysMark, h("span", {class: "grow"}), auto && auto.button, superBtn, shiftLine, shift)', board)
        self.assertNotIn('shift-said', board)
        self.assertIn('lineBusy(shiftCount, opts.only);  // at once, unless the board holds the press first', board)  # does not depend on a hold
        self.assertIn("RING_MS = 5000", board)  # the Undo ring: 5 s
        self.assertIn('if (!(shiftLine.matches(":hover") || shiftLine.matches(":focus-within"))) {  // the pointer on the line holds the ring', board)
        self.assertNotIn("setInterval(", board)  # a chained timer: the board contract lists no new interval
        self.assertIn("runShift(\"onwork\", {count: names.length, only: names})", board)  # Undo takes back exactly what this Off work put aside
        self.assertIn("board.shift.retry", board)

    def test_the_line_wraps_under_the_bar_when_narrow(self) -> None:
        css = source("list.css")
        self.assertIn("@media (max-width:600px)", css)
        self.assertIn(".br-top:has(.shift-line:not(:empty))::after", css)

    def test_a_held_call_is_amber_with_a_shield_wherever_a_state_dot_shows(self) -> None:
        self.assertIn("const heldCall = (row) =>", source("common.js"))
        self.assertIn("heldMark(11)", source("common.js"))  # the tag: lobby cards, the search list, the task overlay
        self.assertIn('held ? "held" : ""', source("board.js"))  # the list row
        self.assertIn("heldCall(row) ? h(\"span\", {class: \"tk-st-mark held-mark\"", source("desk.js"))  # the task head
        self.assertIn("heldCall(info.row)", source("wbpanels.js"))  # the Super workbench's tree

    def test_the_other_many_at_once_actions_say_so_at_once(self) -> None:
        self.assertIn('t(busy === 1 ? "board.select.archiving.one" : "board.select.archiving"', source("board.js"))
        self.assertIn('no.textContent = t("board.serve.working")', source("batch.js"))

    def test_every_new_message_is_in_en_and_zh(self) -> None:
        en = json.loads((CORE / "messages.en.json").read_text(encoding="utf-8"))
        zh = json.loads((CORE / "messages.zh.json").read_text(encoding="utf-8"))
        keys = [key for key in en if key.startswith("board.shift.") or key.startswith("board.select.archiving")]
        self.assertGreaterEqual(len(keys), 16)
        for key in keys:
            self.assertIn(key, zh)
            self.assertEqual(sorted(__import__("re").findall(r"\{(\w+)\}", en[key])), sorted(__import__("re").findall(r"\{(\w+)\}", zh[key])), key)


if __name__ == "__main__":
    unittest.main()
