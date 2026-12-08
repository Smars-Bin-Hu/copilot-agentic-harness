"""1.9.17: a <select> is never taken off the page, or given a new list of options, in its own change event.

On the company PC (Windows) picking the reply language in the Super options menu froze the browser: the menu drew itself again inside the select's
change event, so the select whose list of options was open left the page. The menu now updates its controls where they are; the report's round
picker draws the page after the event; the autorun question picker sets its list again only when the list changed.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

WEB = Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web"


def read(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


class SuperMenuTests(unittest.TestCase):
    def setUp(self) -> None:
        self.src = read("superdirect.js")

    def test_a_redraw_of_the_open_menu_updates_it_in_place(self) -> None:
        self.assertIn("paint(); if (opened) refresh(); };", self.src)
        self.assertNotIn("paint(); if (opened) fill(); };", self.src)

    def test_a_full_draw_from_a_refresh_waits_for_the_event_to_end(self) -> None:
        body = self.src[self.src.index("function refresh()"):self.src.index("const others = ")]
        self.assertIn("built.sync()", body)
        self.assertIn("setTimeout(() => { if (opened) fill(); }, 0)", body)
        self.assertNotRegex(body, r"[^.]\bfill\(\);\s*\}?\s*$")

    def test_no_change_handler_draws_the_menu_again(self) -> None:
        for line in self.src.splitlines():
            if '.addEventListener("change"' in line:
                self.assertNotIn("fill()", line, line.strip())
                self.assertNotIn("fillOwn()", line, line.strip())

    def test_option_lists_are_set_again_only_when_they_changed(self) -> None:
        self.assertIn("if (select.dataset.sig === sig) return;", self.src)
        self.assertNotRegex(self.src, r"(think|room)\.(append|replaceChildren)\(")

    def test_a_hidden_context_row_stays_hidden(self) -> None:
        self.assertIn(".sa-dfield[hidden]{display:none}", read("super.css"))


class OtherPickerTests(unittest.TestCase):
    def test_the_report_round_picker_draws_after_the_event(self) -> None:
        src = read("task.js")
        body = src[src.index("function roundPicker()"):src.index("function footer(")]
        handler = body[body.index('box.addEventListener("change"'):]
        self.assertRegex(handler, r"setTimeout\(\(\) => \{ draw\(\);")
        self.assertNotRegex(handler, r"\n\s+draw\(\);\n")

    def test_the_autorun_question_picker_keeps_its_list_while_it_is_the_same(self) -> None:
        src = read("autorun.js")
        self.assertIn("if (pick.dataset.ids !== ids)", src)
        self.assertEqual(len(re.findall(r"pick\.replaceChildren\(", src)), 1)


if __name__ == "__main__":
    unittest.main()
