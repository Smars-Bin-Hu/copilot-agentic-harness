"""1.9.5 step 2: the task head in two layers and the list rows (the prototype batch of 2026-12-05).

What is pinned here: the head's chips (connections, Subagents, tickets with a cross), the red warning in place of the red sentence, no "Nothing waits for you", one green for "on", the copy icons, the menu of
Pause, Rename and Close in the row and in the head, the Close card at the end of Live, the main button that opens the task at the card that needs the person, the context ring of a row and its panel, the
rename in place, and the messages (every new one in en and zh, the retired ones gone)."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

import support  # noqa: F401 - the engine on sys.path
from core import messages
from modules.task import boardserve

WEB = Path(__file__).resolve().parent.parent / "engine" / "modules" / "task" / "web"
CORE = Path(__file__).resolve().parent.parent / "engine" / "core"


def source(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


class HeadTests(unittest.TestCase):
    def test_the_head_is_two_layers_in_one_sticky_block(self) -> None:
        desk = source("desk.js")
        self.assertIn('ui.head = h("header", {class: "tk-head"}, ui.back, ui.nameBox, h("span", {class: "tk-sp"}), h("span", {class: "tk-right"}, ui.state.node, ui.model.node, ui.ctx.node, h("span", {class: "tk-tools"}, ui.report.node, ui.more)), ui.info, ui.tabs);', desk)  # 1.9.5 (layout B): the tabs are the third layer
        self.assertIn('ui.hdr = h("div", {class: "tk-hdr"}, ui.bar, ui.head);', desk)  # the board's top bar and the head are one sticky block
        self.assertIn('ui.info = h("div", {class: "tk-info tk-line2"}, ui.chips.node, ui.infoL.node,', desk)
        self.assertIn('ui.root = h("div", {class: "tk"}, ui.hdr, ui.forks.node,', desk)  # the second layer is no longer a sibling of the head
        css = source("desk.css")
        self.assertIn(".tk-head>.tk-info{flex:1 0 100%", css)
        self.assertNotIn("tk-setbtn", desk + css)  # the sliders button went: the chips open the parts of This task
        self.assertNotIn("function settingsCard()", desk)

    def test_the_chips_say_what_is_on_with_one_green_and_a_cross_unlinks_a_ticket(self) -> None:
        desk = source("desk.js")
        self.assertIn("function connChips()", desk)
        self.assertIn("if (items.length <= 2) return items.map(", desk)  # one or two connections: each by its name and environment
        self.assertIn('open.length ? h("span", null, h("b", {class: "n"}, String(open.length)), "/" + items.length) : String(items.length)', desk)  # 3/6, or the count alone when none is open
        for icon in ('uiIcon("shield", 14)', 'uiIcon("columns", 14)', 'uiIcon("loop", 14)'):  # only the modes that are on are drawn
            self.assertIn(icon, desk)
        self.assertIn('t("desk.chip.sub.off")', desk)
        self.assertIn('{action: "task link", task: desk.name, env: item.ref, runner: "off", step: "act"}', desk)
        css = source("desk.css")
        self.assertIn(".tk-sc.on{border-color:var(--good-line);background:var(--good-bg);color:var(--good)}", css)
        self.assertIn(".br-row .nmw .mk-open{color:var(--good-dot)}", source("list.css"))  # the list row's mark: the same green
        self.assertIn(".tk-switch.warm:checked{background:var(--good-dot)", source("forms.css"))  # the switch of This task

    def test_the_warning_is_a_triangle_by_the_title_and_the_red_sentences_are_not_under_the_head(self) -> None:
        desk = source("desk.js")
        self.assertIn("function warnLines()", desk)
        notes = desk[desk.index("  function waitNotes(without) {"):desk.index("  function jumpButton(")]
        self.assertNotIn("desk.req.unfinished", notes)
        self.assertNotIn("desk.req.changed", notes)
        self.assertNotIn("desk.test.reopen", notes)
        self.assertIn('Status.card(ui.warn.node, warnHover);', desk)
        self.assertNotIn("Nothing waits for you", json.loads((CORE / "messages.en.json").read_text(encoding="utf-8")).get("desk.actions.none", ""))
        self.assertNotIn('"desk.actions.none"', desk)

    def test_the_chat_title_is_a_copy_icon_by_the_name(self) -> None:
        desk, common = source("desk.js"), source("common.js")
        self.assertIn('ui.copyT = copyIcon(() => (view.chat && view.chat.title) || desk.name, t("desk.chat.copy"), "tk-copyt");', desk)
        self.assertIn('t(titled ? "desk.chat.copy" : "desk.chat.copy.name")', desk)  # 1.9.5: a task with no chat (a closed one) has the icon too: it copies the task's name
        self.assertIn("ui.copyT.hidden = Boolean(desk.past || saved);", desk)
        self.assertIn("button.replaceChildren(uiIcon(\"check\", 13)); timer = setTimeout(() => { button.classList.remove(\"done\"); button.replaceChildren(uiIcon(\"copy\", 13)); }, 1500);", common)  # a tick for 1.5 s
        self.assertNotIn("function copyTitleButton(", desk)

    def test_the_menu_holds_pause_rename_and_close_and_close_is_a_card_at_the_end_of_live(self) -> None:
        desk = source("desk.js")
        menu = desk[desk.index("  function menuItems() {"):desk.index("  function paintMenu(force) {")]
        self.assertIn('desk.actions.find((item) => item.action === name)', menu)
        self.assertIn('t("desk.menu.rename")', menu)
        self.assertIn('class: "act item danger"', menu)
        self.assertIn('class: "tk-mi-hr"', menu)  # Close under a line
        for gone in ("copyTitleButton", "compactButton", "newChatButton", "isOptional"):
            self.assertNotIn(gone, menu)
        self.assertIn("function closeCard()", desk)
        self.assertIn('class: "tk-need tk-closecard"', desk)
        self.assertIn('t("desk.close.todo", {left, total})', desk)
        self.assertIn("return close ? [...(cards || []), close] : cards;", desk)  # at the end of what waits, where the agent stopped
        self.assertIn(".tk-closecard{background:var(--track)", source("desk.css"))  # grey all over; the held stamp, seal and edge are grey as every Close (page.css .dz-no)

    def test_the_page_opens_at_the_end_of_live_for_the_main_button_of_a_row(self) -> None:
        desk, board = source("desk.js"), source("board.js")
        self.assertIn('const atEnd = wanted === "live/end";', desk)
        self.assertIn("function scrollToNeed()", desk)
        self.assertIn('if (tab === "live/end") scrollToNeed();', desk)
        self.assertIn('function needButton(row, item) {', board)
        self.assertIn('openTask(row, "end")', board)
        self.assertIn('win.open(row.name, at === "end" ? "live/end" : undefined)', board)
        self.assertIn('href + "#live/end"', board)


class RowTests(unittest.TestCase):
    def test_the_row_menu_is_pause_rename_close_and_a_working_row_has_no_open_button(self) -> None:
        board = source("board.js")
        menu = board[board.index("  function rowMenu(row, got, button, byKey) {"):board.index("  // `at` \"end\"")]
        for gone in ("br.open", "br.tell", "br.copyname", "goOnButton", "got.common"):
            self.assertNotIn(gone, menu)
        self.assertIn('["pause", "resume"].includes(item.action)', menu)
        self.assertIn('t("desk.menu.rename")', menu)
        self.assertIn("got.danger", menu)  # Close, and Archive on a closed row, in red under a line
        self.assertNotIn('t("br.open")', board)  # the generic Open button of a waiting row with no button of its own
        self.assertIn("node.addEventListener(\"click\", (event) => { if (!event.target.closest(\"a,button,input\")) open(); });", board)  # the Just made row: no Open button either

    def test_the_name_has_a_copy_icon_and_the_ring_stands_before_the_menu(self) -> None:
        board, css = source("board.js"), source("list.css")
        self.assertIn('copyIcon(() => row.name, t("br.copyname"), "br-copyi")', board)
        self.assertIn('h("span", {class: "tl"}, ringCell(row), more)', board)
        self.assertIn('if (row.status !== "open" || !chat || !chat.bound) return null;', board)  # no chat, no ring; a paused task is still open: it keeps its ring
        self.assertIn("ctxPanelOf({task: row.name, chat, on: Boolean(think && think.mode === \"harness\"), can: canCompactChat(chat)})", board)
        self.assertIn("ctxRing(meter.percent, 16)", board)  # the Details card shows the ring, not a text line
        self.assertIn("@container brl (max-width:560px){.br-rpct{display:none}}", css)  # narrow: the ring alone; the percent is in its hover

    def test_rename_is_in_the_row_with_the_rules_and_the_route_of_the_task_page(self) -> None:
        board, desk = source("board.js"), source("desk.js")
        rename = board[board.index("  function renameRow(row) {"):board.index("  function line(row) {")]
        self.assertIn('ACTIONS.call("/api/title", {task: row.name, title: input.value.trim()}, {act: "title"})', rename)
        self.assertIn('ACTIONS.call("/api/title", {task: desk.name, title: input.value.trim()}, {act: "title"})', desk)  # the page's own edit: the same call
        self.assertIn("maxlength: 80", rename)
        self.assertIn('event.key === "Escape"', rename)
        self.assertIn('t("desk.waits.name.fail", {why:', rename)  # a refusal is said under the box and the typed text stays
        self.assertIn("if (openMenu || shifting || ringPop || renaming) { later = data; return; }", board)  # the list is not drawn from under the box

    def test_the_pattern_of_an_open_button_that_only_opens_is_gone_from_the_super_feed(self) -> None:
        feed = source("superfeed.js")
        self.assertNotIn('class: "sf-open"', feed)
        self.assertNotIn("sf-open", source("superfeed.css"))


class MessagesTests(unittest.TestCase):
    NEW = ("desk.chip.conn.none", "desk.chip.conn.open", "desk.chip.conn.closed", "desk.chip.conn.click", "desk.chip.conn.aria", "desk.chip.sub.off", "desk.chip.sub.rv1", "desk.chip.sub.wk", "desk.chip.sub.ar",
           "desk.chip.sub.limit", "desk.chip.sub.spent", "desk.chip.sub.click", "desk.chip.ticket.none", "desk.chip.ticket.unlink", "desk.warn.label", "desk.menu.rename", "desk.close.title", "desk.close.todo",
           "br.menu.todo", "br.rename.hint")
    GONE = ("br.open", "br.tell", "desk.actions.none", "desk.actions.none.hint", "desk.conn.head", "desk.conn.tip", "desk.conn.click", "desk.conn.label", "desk.rw.set.checks", "desk.rw.set.host", "super.feed.did.open")

    def test_every_new_message_is_in_english_and_chinese_and_the_retired_ones_are_gone(self) -> None:
        en, zh = messages.table("en"), messages.table("zh")
        for key in self.NEW:
            self.assertTrue(en.get(key), key)
            self.assertTrue(zh.get(key), key)
        for key in self.GONE:
            self.assertNotIn(key, en)
            self.assertNotIn(key, zh)
        self.assertEqual(messages.table("en")["desk.close.todo"].format(left=2, total=5), "2 of 5 TODO steps not ticked")


class ChipDataTests(unittest.TestCase):
    def test_the_subagents_chip_gets_workers_and_the_credits_limit_from_the_task(self) -> None:
        self.assertEqual(boardserve.Board.sub_chip({}), {"workers": 1, "credits": None, "spent": None})
        found = boardserve.Board.sub_chip({"subagents": {"workers": 3, "credits": 30, "at": "", "by": "", "cost": {}, "reached": None}})
        self.assertEqual(found["workers"], 3)
        self.assertEqual(found["credits"], 30)


if __name__ == "__main__":
    unittest.main()
