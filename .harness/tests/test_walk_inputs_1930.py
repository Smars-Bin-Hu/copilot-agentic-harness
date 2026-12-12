"""The night walk of 1.10 (2026-12-11), fixed on 1.9.30: page parts that took a click or a typed value and did something else with it.
W14-04 (an error line that appeared on leaving a box moved the buttons, the first click was lost), W3-14 (a click outside a menu also acted on what was under it), W5-08 (the server was asked about another
name than the one the page said it would use). The page code is run in node where it has behaviour; the rest is pinned in the source. Nothing here was seen in a real browser."""

from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from pathlib import Path

import support  # noqa: F401 - puts the engine on the path

from modules.task import tasklife
from modules.task.common import CommandError

WEB = Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web"
NODE = shutil.which("node")


def source(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


def between(text: str, start: str, end: str) -> str:
    return text[text.index(start):text.index(end, text.index(start))]


class ErrorLineTests(unittest.TestCase):
    def test_the_archive_window_says_nothing_on_leaving_the_folder_box(self) -> None:
        # W14-04: the line appeared above the buttons as the box lost focus to the press, the buttons moved about 20 px, the press landed on nothing
        archive = between(source("serve.js"), "  function archive(names, keptFolder) {", "    go.addEventListener(\"click\"")
        self.assertNotIn('to.addEventListener("blur"', archive)
        self.assertIn('check.title = check.disabled ? t("board.archive.need") : ""', archive, "the grey button says why on hover")
        self.assertIn('if (!to.value.trim()) { said.replaceChildren(h("p", null, t("board.archive.need"))); return; }', archive, "a press with no folder still says it")

    def test_the_wrong_code_line_keeps_its_place_while_hidden(self) -> None:
        serve, forms = source("serve.js"), source("forms.css")
        self.assertIn('const wrong = h("p", {class: "fm-ferr fm-keep", hidden: ""}, t("ui.form.code.wrong"));', serve)
        self.assertIn(".dialog .fm-ferr.fm-keep[hidden]{display:block!important;visibility:hidden}", forms, "`.dialog [hidden]` would take the place away")
        self.assertIn(".dialog [hidden]{display:none!important}", source("dock.css"), "the rule the line above has to win against")


class MenuClickTests(unittest.TestCase):
    @unittest.skipUnless(NODE, "node is not installed")
    def test_a_click_outside_an_open_menu_only_closes_it(self) -> None:
        # W3-14: the click closed the row menu and also opened the task under it. The board's one closer (the row menus and the filter menu) takes the click first and stops it
        board = source("board.js")
        line = next(one for one in board.splitlines() if one.strip().startswith('document.addEventListener("click", (event) => { if (openMenu &&'))
        script = r"""
const added = [];
const document = {addEventListener(type, fn, capture) { added.push({type, fn, capture}); }};
let openMenu = {contains: (node) => node === "menu-item"}, menuButton = {contains: (node) => node === "menu-button"}, closed = 0;
const closeMenu = () => { closed++; openMenu = null; };
""" + line + r"""
const listener = added[0];
const event = (target) => ({target, stopped: false, prevented: false, stopPropagation() { this.stopped = true; }, preventDefault() { this.prevented = true; }});
const outside = event("a-row"); listener.fn(outside);
openMenu = {contains: (node) => node === "menu-item"};
const inside = event("menu-item"); listener.fn(inside);
console.log(JSON.stringify({capture: listener.capture, closed, outside: [outside.stopped, outside.prevented], inside: [inside.stopped, inside.prevented]}));
"""
        found = json.loads(subprocess.run([NODE, "-e", script], capture_output=True, text=True, check=True).stdout)
        self.assertEqual(found, {"capture": True, "closed": 1, "outside": [True, True], "inside": [False, False]})


class SearchTests(unittest.TestCase):
    @unittest.skipUnless(NODE, "node is not installed")
    def test_spaces_hyphens_and_underscores_are_alike_and_every_word_must_be_found(self) -> None:
        # W14-07: "returns restock" found nothing while returns-restock-load-rca was there
        board = source("board.js")
        piece = "\n".join(line for line in board.splitlines() if line.strip().startswith(("const searchWords =", "const searchHit =")))
        self.assertIn("return making.filter((item) => searchHit(view.query, item.name));", board, "the rows being made are searched the same way")
        long = "reconcile-revenue-finance-vs-sales-mart-q3-all-" + "x" * 200
        cases = [("returns restock", "returns-restock-load-rca", True), ("restock returns", "returns-restock-load-rca", True), ("RETURNS_Restock", "returns-restock-load-rca", True),
                 ("returns   restock  ", "returns-restock-load-rca", True), ("", "returns-restock-load-rca", True), ("   ", "anything", True), ("returns refund", "returns-restock-load-rca", False),
                 ("sales q3", long, True), ("q3 sales xxxx", long, True), ("q4", long, False), ("rca", "orders_late rca Dev", True), ("late-rca", "orders late rca", True), ("returnsrestock", "returns-restock", False)]
        script = piece + "\nconsole.log(JSON.stringify(" + json.dumps([[query, text] for query, text, _ in cases]) + ".map(([q, x]) => searchHit(q, x))));"
        found = json.loads(subprocess.run([NODE, "-e", script], capture_output=True, text=True, check=True).stdout)
        self.assertEqual(found, [want for _, _, want in cases])


class NameTests(unittest.TestCase):
    @unittest.skipUnless(NODE, "node is not installed")
    def test_the_server_is_asked_about_the_name_the_page_says_it_will_use(self) -> None:
        # W5-08: "Will use: walk-w5" stood beside "walk-w5- cannot be used": the page sent the box as typed, the line under it showed the name fixed
        chat = source("chat.js")
        self.assertIn("const body = (step) => ({step, name: usedName(name.value), kind", chat)
        self.assertIn("const form = {files: files.refList(), name: usedName(name.value), display", chat)
        piece = chat[chat.index("const NAME_MIN = 3"):chat.index("// R4 (the times of the board)")]
        samples = ["walk-w5-", "Walk W5 ", "-orders-dup-", "x" * 60, "  ", "ab-", "q3.Revenue_recon"]
        script = "const t = (key) => key;\n" + piece + "\nconsole.log(JSON.stringify(" + json.dumps(samples) + ".map((raw) => [usedName(raw), nameWhy(usedName(raw))])));"
        for raw, (used, why) in zip(samples, json.loads(subprocess.run([NODE, "-e", script], capture_output=True, text=True, check=True).stdout)):
            try:
                tasklife.clean_name(used)
                server_takes = True
            except CommandError:
                server_takes = False
            self.assertEqual(server_takes, used != "" and why == "", (raw, used, why))  # the line under the box and the server say the same of every name


class OtherMenuClickTests(unittest.TestCase):
    """W3-14, same kind: the other menus of the page. A menu closes on a press or click outside it and that click does not act on what is under it."""

    @unittest.skipUnless(NODE, "node is not installed")
    def test_the_task_page_menu_only_closes_on_a_click_outside(self) -> None:
        desk = source("desk.js")
        line = next(one for one in desk.splitlines() if one.strip().startswith('document.addEventListener("click", (event) => { if (menuOpen && !ui.more.contains'))
        script = r"""
const added = [];
const document = {addEventListener(type, fn, capture) { added.push({type, fn, capture}); }};
let menuOpen = true, closed = 0;
const ui = {more: {contains: (node) => node === "more"}};
const closeMenu = () => { closed++; menuOpen = false; };
""" + line + r"""
const event = (target) => ({target, stopped: false, prevented: false, stopPropagation() { this.stopped = true; }, preventDefault() { this.prevented = true; }});
const outside = event("a-row"); added[0].fn(outside);
menuOpen = true;
const inside = event("more"); added[0].fn(inside);
console.log(JSON.stringify({capture: added[0].capture, closed, outside: [outside.stopped, outside.prevented], inside: [inside.stopped, inside.prevented]}));
"""
        found = json.loads(subprocess.run([NODE, "-e", script], capture_output=True, text=True, check=True).stdout)
        self.assertEqual(found, {"capture": True, "closed": 1, "outside": [True, True], "inside": [False, False]})

    @unittest.skipUnless(NODE, "node is not installed")
    def test_eat_next_click_drops_one_click_and_then_stops(self) -> None:
        piece = between(source("common.js"), "function eatNextClick() {", "// A message by name")
        script = r"""
const listeners = [], document = {addEventListener(type, fn, capture) { listeners.push({type, fn, capture}); }, removeEventListener(type, fn) { const at = listeners.findIndex((one) => one.fn === fn); if (at >= 0) listeners.splice(at, 1); }};
const timers = []; const setTimeout = (fn) => timers.push(fn);
""" + piece + r"""
eatNextClick();
const click = () => ({stopped: false, prevented: false, stopPropagation() { this.stopped = true; }, preventDefault() { this.prevented = true; }});
const first = click(); listeners.slice().forEach((one) => one.fn(first));
const left = listeners.length;
eatNextClick(); timers.forEach((fn) => fn());
console.log(JSON.stringify({first: [first.stopped, first.prevented], leftAfterClick: left, leftAfterTimer: listeners.length}));
"""
        found = json.loads(subprocess.run([NODE, "-e", script], capture_output=True, text=True, check=True).stdout)
        self.assertEqual(found, {"first": [True, True], "leftAfterClick": 0, "leftAfterTimer": 0})

    def test_menus_that_close_on_pointerdown_eat_the_click_that_follows(self) -> None:
        self.assertIn("{ closeSkills(false); eatNextClick(); } }, true);", source("reply.js"))
        self.assertIn("{ closeMenu(); eatNextClick(); } };", source("pet.js"))
        self.assertIn("{ closeMenu(false); eatNextClick(); } };", source("workbench.js"))

    def test_the_connection_name_is_checked_on_a_press_of_an_off_button_never_on_blur(self) -> None:
        servers = source("servers.js")
        self.assertNotIn('alias.addEventListener("blur"', servers)
        self.assertIn('else checkName(); });', servers, "Test, pressed while off, says what is wrong with the name")
        self.assertIn('{ checkName(); return; }', servers, "Save, pressed while off, says what is wrong with the name")


if __name__ == "__main__":
    unittest.main()
