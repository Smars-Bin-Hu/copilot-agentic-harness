"""1.9.5: the fixes from the combined area check: a held call of any kind is amber with a shield and is the row's main button, one model name everywhere, the head of a closed task handed to an agent, the copy icon of a closed task."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

import support  # noqa: F401 - the engine on sys.path
from modules.task import taskboard

WEB = Path(__file__).resolve().parent.parent / "engine" / "modules" / "task" / "web"
CORE = Path(__file__).resolve().parent.parent / "engine" / "core"


def source(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


class HeldCallTests(unittest.TestCase):
    def row(self, why: str) -> dict:
        return {"task": "t", "name": "t", "status": "open", "paused_since": "", "waiting_why": why, "actions": [{"action": "confirm-req", "command": ""}, {"action": "pause", "command": ""}]}

    def test_a_held_call_comes_first_whatever_the_task_waits_for_before_it(self) -> None:
        for why in ("req", "plan", "promote", "recover", "review"):
            row = dict(self.row(why), held_calls=2)  # 1.9.32: counted once, by `tasklife.task_row` (`held_waits`)
            taskboard.with_held_call(Path("."), row, ("approve-action",))
            self.assertEqual([item["action"] for item in row["actions"]][:2], ["approve-action", "confirm-req"], why)
            self.assertEqual(row["held_calls"], 2)

    def test_nothing_changes_without_a_held_call_or_when_the_call_is_the_reason_already(self) -> None:
        row = self.row("req")
        taskboard.with_held_call(Path("."), row, ("approve-action",))
        self.assertNotIn("held_calls", row)
        self.assertEqual(row["actions"][0]["action"], "confirm-req")
        for why in ("outbox", "asking", "stopped", ""):
            row = dict(self.row(why), held_calls=1)
            taskboard.with_held_call(Path("."), row, ("approve-action",))
            self.assertNotIn("approve-action", [item["action"] for item in row["actions"]], why)  # the count stays (the shield); the button is the wait's own
            self.assertEqual(row["held_calls"], 1)
        row = dict(self.row("req"), held_calls=1)
        taskboard.with_held_call(Path("."), row, ())  # the board does not serve the approval: no button
        self.assertEqual(row["actions"][0]["action"], "confirm-req")

    def test_the_shield_and_the_rail_cover_every_kind_of_held_call(self) -> None:
        common, win = source("common.js"), source("taskwin.js")
        self.assertIn('const HELD_WHYS = ["confirm", "outbox"];', common)
        self.assertIn("(HELD_WHYS.includes(row.waiting_why) || row.held_calls > 0) && !row.promoted_wait", common)
        self.assertIn('heldCall(row) ? "held" : "wait"', win)

    def test_the_requirement_card_says_in_one_line_why_it_has_no_confirm(self) -> None:
        desk = source("desk.js")
        self.assertIn('t("desk.req.unfinished.line", {sections: desk.req_sections.join(", ")})', desk[desk.index("function unfinishedLine()"):desk.index("function otherCard(")])
        self.assertIn("const notes = [...waitNotes(), unfinishedLine()].filter(Boolean);", desk)  # on the first card, a held call's or the requirement's own


class ModelNameTests(unittest.TestCase):
    def test_the_new_task_window_writes_the_model_as_the_head_does(self) -> None:
        chat = source("chat.js")
        self.assertNotIn("h(\"option\", {value: item.id}, item.name)", chat)
        self.assertIn('h("option", {value: item.id}, label ? label(item) : modelLabel(item.id, item.name, true))', chat)  # one function writes the list for both pickers (grouped by source on the CLI way)
        self.assertEqual(chat.count("...modelOptions(state.models))"), 2)
        self.assertIn("[modelLabel(found.id, found.name, true), level.value", chat)
        self.assertIn("const named = (one) => (one && (one.id || one.name) ? modelLabel(one.id, one.name, true) : \"\");", chat)

    def test_no_call_passes_true_in_the_place_of_the_host_name(self) -> None:
        self.assertNotIn("modelLabel(main, true)", source("task.js"))
        self.assertNotIn("modelLabel(entry.model, true)", source("task.js"))


class ClosedHeadTests(unittest.TestCase):
    def test_a_closed_task_handed_to_an_agent_says_it_starts(self) -> None:
        desk = source("desk.js")
        mark = desk[desk.index("  function stateMark(row, live) {"):desk.index("  // The brain level")]
        self.assertIn("const handed = handedOff(row);", mark)
        self.assertIn('let kind = handed ? "starting" :', mark)

    def test_the_copy_name_message_is_in_both_languages(self) -> None:
        for lang in ("en", "zh"):
            found = json.loads((CORE / f"messages.{lang}.json").read_text(encoding="utf-8"))
            self.assertTrue(found.get("desk.chat.copy.name"), lang)


if __name__ == "__main__":
    unittest.main()
