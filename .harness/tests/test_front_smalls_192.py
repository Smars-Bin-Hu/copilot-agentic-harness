"""1.9.2, step 1.3, the front-end smalls: P1 (the Super chat stays in the task window after a reload), U17 (Esc closes Settings, Back folds the task window), F8 (a wrong approval code says so), U13 (a tall window keeps
its button row), U4 (a hint lives on a small ?, not on the box), U5 (a long name in a list row is cut inside its cell). U15 (the diary's words) is checked in test_superpage2.
No browser here: the page files are read. What the browser does with them was checked on a lab copy with Playwright (screenshots in the goal's test/1.3/)."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

import support  # noqa: F401 - puts the engine on the path

WEB = Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web"
CORE = Path(__file__).resolve().parents[1] / "engine" / "core"


def source(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


def table(lang: str) -> dict:
    return json.loads((CORE / f"messages.{lang}.json").read_text(encoding="utf-8"))


class SuperChatPlaceTests(unittest.TestCase):
    def test_the_board_does_not_place_the_super_node_when_a_workbench_owns_it(self) -> None:
        board = source("board.js")
        self.assertIn("...(superView && !workbench ? [superView.node] : [])", board)
        self.assertNotIn("...(superView ? [superView.node] : [])", board)

    def test_the_workbench_brings_the_chat_back_whenever_it_is_somewhere_else(self) -> None:
        adopt = source("workbench.js").split("function adopt() {", 1)[1].split("function onShow()", 1)[0]
        self.assertIn("sv.parentNode !== pane", adopt)
        self.assertIn("pane.insertBefore(sv,", adopt)
        self.assertNotIn("if (moved) return;", adopt)  # the one-time flag kept only the first show
        self.assertEqual(adopt.count("moved = true"), 1)  # the loop, grow and head parts are still moved once


class EscAndBackTests(unittest.TestCase):
    def test_esc_closes_settings_also_with_a_field_filled_in(self) -> None:
        settings = source("settings.js")
        self.assertIn("view.holds = () => false;", settings)
        # SERVE.dialog asks `holds` first, so a filled field no longer keeps the window open
        serve = source("serve.js")
        self.assertIn("view.holds ? view.holds() :", serve)

    def test_the_task_window_is_one_step_of_the_history(self) -> None:
        win = source("taskwin.js")
        self.assertIn('history.pushState({tw: 1}, "")', win)
        self.assertIn("window.addEventListener(\"popstate\"", win)
        show = win.split("  function show() {", 1)[1].split("  function minimize() {", 1)[0]
        self.assertIn("stepIn();", show)
        mini = win.split("  function minimize() {", 1)[1].split("  function closeAll() {", 1)[0]
        self.assertIn("stepOut();", mini)
        close = win.split("  function closeAll() {", 1)[1].split("  function open(", 1)[0]
        self.assertIn("stepOut();", close)
        # a Back that folds the window does not go back a second time, and the back we make ourselves is not read as the person's
        pop = win.split('window.addEventListener("popstate"', 1)[1].split("});", 1)[0]
        self.assertIn("if (swallow) { swallow = false; return; }", pop)
        self.assertIn("pushed = false;", pop)
        self.assertIn("minimize();", pop)

    def test_a_board_that_is_the_first_page_keeps_one_entry_under_itself(self) -> None:
        board = source("board.js")
        self.assertIn("!document.referrer && history.length === 2", board)
        self.assertIn('history.replaceState({hb: "base"}, "")', board)
        self.assertIn('history.pushState({hb: "list"}, "")', board)
        self.assertIn('event.state.hb === "base"', board)


class WrongCodeTests(unittest.TestCase):
    def test_a_wrong_approval_code_says_the_code_was_wrong_in_both_languages(self) -> None:
        en, zh = table("en"), table("zh")
        self.assertEqual(en["gate.action.refused"], "Wrong code. Nothing was run. Check the code in View.")
        self.assertFalse(en["gate.action.refused"].startswith("Not approved"))  # it read like a denial
        self.assertIn("View", zh["gate.action.refused"])  # the English term stays
        self.assertNotIn("没有批准", zh["gate.action.refused"])


class TallWindowTests(unittest.TestCase):
    def test_the_connection_form_keeps_its_button_row_and_the_test_result_in_sight(self) -> None:
        css = source("settings.css")
        self.assertRegex(css, r"\.dialog\.sv-formwin>\.sv-ffoot\{position:sticky;bottom:-18px;")
        self.assertRegex(css, r"\.dialog\.sv-formwin \.sv-outcome\{position:sticky;bottom:var\(--sv-foot\);")
        self.assertIn("max-height:34vh;overflow:auto", css)  # a long result scrolls in its own box

    def test_the_shared_card_windows_that_end_in_a_button_row_keep_it_at_the_bottom(self) -> None:
        css = source("forms.css")
        self.assertRegex(css, r">\.row:last-child,[^{]*>\.win-foot:last-child\{position:sticky;bottom:-18px;")
        self.assertIn(".dialog.fm .fm-foot{position:sticky;", css)  # the form windows had it before

    def test_a_sticky_button_row_reaches_the_window_edge_and_not_past_it(self) -> None:
        # The row's negative margins must equal the window's padding: 2 px more and the window scrolls both ways, and Windows draws two scroll bars (the Restart board? window, 1.9.2 to the fix).
        def rule(css: str, selector: str) -> str:
            found = re.search(re.escape(selector) + r"\{([^}]*)\}", css)
            self.assertIsNotNone(found, selector)
            return found.group(1)

        def px(body: str, prop: str) -> list:
            found = re.search(r"(?:^|;)" + prop + r":([^;]+)", body)
            self.assertIsNotNone(found, prop)
            return [int(v) for v in re.findall(r"(-?\d+)(?:px)?(?:\s|$)", found.group(1).strip())]

        def box(values: list) -> tuple:  # (top, right, bottom, left) of a 1 to 4 value shorthand
            top = values[0]
            right = values[1] if len(values) > 1 else top
            bottom = values[2] if len(values) > 2 else top
            left = values[3] if len(values) > 3 else right
            return top, right, bottom, left

        card = box(px(rule(source("ui.css"), "\n.card"), "padding"))  # the last .card rule wins: ui.css comes after page.css
        shared = rule(source("forms.css"), ">.win-foot:last-child")
        self.assertEqual(px(shared, "bottom"), [-card[2]])
        self.assertEqual(px(shared, "margin-bottom"), [-card[2]])
        self.assertEqual(px(shared, "margin-left") + px(shared, "margin-right"), [-card[3], -card[1]])
        page = source("page.css")
        actions = rule(page, ".dialog .new-actions")
        self.assertEqual(box(px(actions, "margin"))[1:], (-card[1], -card[2], -card[3]))
        fm = box(px(rule(source("forms.css"), ".dialog.fm"), "padding"))
        foot = rule(source("forms.css"), ".dialog.fm .fm-foot")
        self.assertEqual(box(px(foot, "margin"))[1:], (-fm[1], -fm[2], -fm[3]))
        self.assertEqual(px(foot, "bottom"), [-fm[2]])
        form = box(px(rule(source("settings.css"), ".dialog.sv-formwin"), "padding"))
        ffoot = rule(source("settings.css"), ".dialog.sv-formwin>.sv-ffoot")
        self.assertEqual(box(px(ffoot, "margin"))[1:], (-form[1], -form[2], -form[3]))
        self.assertEqual(px(ffoot, "bottom"), [-form[2]])


class HintTests(unittest.TestCase):
    def test_the_new_task_box_has_no_hint_on_it_and_a_question_mark_beside_its_label(self) -> None:
        chat = source("chat.js")
        box = re.search(r'const text = h\("textarea", \{[^}]*\}\);', chat)
        self.assertIsNotNone(box)
        self.assertNotIn("title:", box.group(0))  # a card on the box covered the kind chips while typing
        self.assertIn('h("span", {class: "fm-help", tabindex: "0", role: "img", "aria-label": t("ui.form.new.text.tip"), title: t("ui.form.new.text.tip")}, "?")', chat)
        self.assertIn('h("div", {class: "fm-hl"}, h("span", {class: "fm-label"}, t("board.new.text")), textHelp)', chat)

    def test_the_super_input_hint_is_the_placeholder_alone(self) -> None:  # 1.9.30 (the person): the "?" mark beside the box is gone, it said the placeholder a second time
        sup = source("super.js")
        self.assertNotIn("field.title =", sup)  # still not on the box: its card covered the quick buttons above
        self.assertNotIn("sa-help", sup)
        self.assertNotIn("help.title = field.placeholder", sup)
        self.assertIn("h(\"div\", {class: \"sa-box\"}, grip, field, newTask,", sup)
        css = source("forms.css")
        self.assertIn(".fm-help{", css)
        self.assertIn("cursor:help", css.split(".fm-help{", 1)[1].split("}", 1)[0])


class ListNameTests(unittest.TestCase):
    def test_the_name_cell_of_a_row_is_a_column_that_can_shrink(self) -> None:
        css = source("list.css")
        rule = re.search(r"\.br-row \.main\{([^}]*)\}", css)
        self.assertIsNotNone(rule)
        self.assertIn("grid-template-columns:minmax(0,1fr)", rule.group(1))  # an implicit column is as wide as the name and pushed it over the hourglass and the button
        self.assertIn("text-overflow:ellipsis", re.search(r"\.br-row \.nm\{([^}]*)\}", css).group(1))
        board = source("board.js")
        self.assertIn('title: tip, "data-copy": row.name}, name)', board)  # the whole name is in the hover


if __name__ == "__main__":
    unittest.main()
