"""1.9.7, the task page fixes of the 1.9.6 walk: A1 (the window of the held calls), A2 (Approve and Do not approve look), A4 (no stale "loads again every 3 s"), A6 (the rail shows the display name),
B2 (the hover card closes on a click), B3 (Prev and Next follow the list), B9 (the figures of the Subagents window), B11 (the gap above the run card), B12 (Sending until the Undo ring is over),
and the copyright line that the board's frame does not show twice. The page code is read as text where it has no behaviour of its own to run."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

import support  # noqa: F401 - puts the engine on the path

from core import messages

WEB = Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web"


def source(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


class PageFixes197(unittest.TestCase):
    def test_a2_do_not_approve_is_never_the_solid_button(self) -> None:
        desk = source("callview.js")  # the row of a held call, shared by the task page and the Super view
        line = [row for row in desk.splitlines() if 'const no = h("button"' in row and "desk.outbox.dismiss" in row][0]
        self.assertIn('class: "act"', line)
        self.assertNotIn("hot big", line)
        self.assertIn('class: "act hot big", disabled: "disabled", "data-act": "approve-action", title: t("desk.outbox.view_first")', desk)  # Approve keeps its look in every state

    def test_a4_the_board_subtitle_does_not_say_the_page_loads_again(self) -> None:
        for language in ("en", "zh"):
            text = messages.table(language)["board.subtitle.served"]
            self.assertNotIn("{seconds}", text)
        self.assertNotIn("loads again", messages.table("en")["board.subtitle.served"])

    def test_a6_the_rail_shows_the_display_name_and_follows_a_rename(self) -> None:
        win = source("taskwin.js")
        paint = win.split("function paintTab(node) {", 1)[1].split("const MARK", 1)[0] if "function paintTab(node) {" in win else win.split("function paintTab", 1)[1][:900]
        self.assertIn("shownName(row)", paint)
        self.assertIn('".tw-tab-t"', paint)
        self.assertIn("shownName(rowOf(tab.name))", win)  # the first drawing too

    def test_b2_a_click_closes_the_hover_card_and_it_stays_away_under_the_pointer(self) -> None:
        common = source("common.js")
        self.assertIn("{ close(); pos = {x: event.clientX, y: event.clientY}; hush(); }", common)  # one hush for B2 and B5 (merged 1.9.7): a click hushes like a window that opens
        self.assertIn("if (hushed) { if (movedFrom(hushed, event)) hushed = null; else return; }", common)
        self.assertIn("hv-through", common)
        self.assertIn(".hover-card.hv-through{pointer-events:none}", source("ui.css"))

    def test_b9_the_figure_labels_stay_inside_and_the_figure_is_not_tiny(self) -> None:
        js, css = source("subagents.js"), source("subagents.css")
        self.assertIn('text(4, 98, t("desk.sa.fig.wk.out"), "start")', js)
        self.assertIn('text(236, 98, t("desk.sa.fig.wk.back"), "end")', js)
        self.assertNotIn("112px minmax", css)
        self.assertIn("clamp(150px,38%,220px)", css)
        self.assertIn("@media (max-width:480px){.sgd-card{grid-template-columns:1fr}", css)

    def test_b11_the_run_card_has_a_gap_under_the_head(self) -> None:
        self.assertRegex(source("autorun.css"), r"\.tk-surface>\.ar-card\{margin-top:\d+px\}")

    def test_b12_a_send_of_answers_says_sending_while_the_undo_ring_runs(self) -> None:
        for language in ("en", "zh"):
            table = messages.table(language)
            self.assertIn("waits.decide.word.autorun-answers.held", table)
            self.assertNotEqual(table["waits.decide.word.autorun-answers.held"], table["waits.decide.word.autorun-answers"])
        self.assertIn('known(key + ".held")', source("intent.js"))

    def test_a1_held_calls_have_a_window_shared_with_the_answers_and_a_line_on_the_other_tabs(self) -> None:
        autorun, desk = source("autorun.js"), source("desk.js")
        self.assertIn("const PAGEWIN = (function", autorun)
        self.assertIn("PAGEWIN.open({title: t(\"desk.aq.title\")", autorun)  # the Answers window is drawn with it
        self.assertIn('PAGEWIN.open({title: t("desk.calls.held.title")', desk)  # and so is the window of the calls
        self.assertIn("const noCards = current !== \"live\"" if "const noCards = current !== \"live\"" in desk else "noCards = current !== \"live\"", desk)
        for language in ("en", "zh"):
            table = messages.table(language)
            for key in ("desk.calls.held.title", "desk.calls.held.line", "desk.calls.held.line.one", "desk.calls.held.handle", "desk.calls.held.of"):
                self.assertIn(key, table)
            self.assertEqual(set(re.findall(r"\{(\w+)\}", table["desk.calls.held.line"])), {"n"})
            self.assertEqual(set(re.findall(r"\{(\w+)\}", table["desk.calls.held.of"])), {"i", "n"})

    def test_the_board_frame_does_not_show_the_copyright_line_twice(self) -> None:
        self.assertIn("html.embed .copyright{display:none}", source("ui.css"))


if __name__ == "__main__":
    unittest.main()


class SmallFixes197(unittest.TestCase):
    """1.9.7, the last small items of the walk."""

    def test_a5_the_seal_takes_the_place_of_the_state_word(self) -> None:
        self.assertIn(".br-row.dz-box:not(.dz-narrow)>.st{visibility:hidden}", source("page.css"))

    def test_the_ring_says_no_chat_only_when_there_is_none(self) -> None:
        self.assertIn('const ctxNone = (chat) => t(chat && chat.bound ? "desk.ctx.unused" : "desk.ctx.none");', source("common.js"))
        for name in ("board.js", "desk.js"):
            self.assertNotIn('t("desk.ctx.none")', source(name), name)

    def test_today_in_the_frame_opens_the_board_super(self) -> None:
        self.assertIn("window.parent.TASKWIN ? window.parent : null", source("intent.js"))
        self.assertIn("window.TASKWIN = TASKWIN;", source("taskwin.js"))
        self.assertIn("window.SUPERDAY = SUPERDAY;", source("superday.js"))
