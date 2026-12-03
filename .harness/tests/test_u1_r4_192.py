"""1.9.2, step 6.2: U1 (New task with Harness cost optimization off: Model, Thinking effort and Context window are required and start filled), R4 (the facts card of the task page tells its times in
the shared words). What reaches the task at Create is in test_chatnew (`test_the_three_model_fields_of_new_task_reach_the_first_message_and_the_task`).
No browser here: the page files are read. What the browser does with them was checked on a lab copy with Playwright (screenshots in the goal's test/6.2/)."""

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


def create_part() -> str:
    return source("chat.js").split("function create(preset)")[1].split("// \"Allow . deny\"")[0]


class RequiredModelFieldsTests(unittest.TestCase):
    def test_the_three_labels_carry_a_star_and_the_row_still_shows_only_when_optimization_is_off(self) -> None:
        create = create_part()
        row = create.split("const modelRow = ", 1)[1].split("const slider", 1)[0]
        self.assertEqual(row.count("req: true"), 3)  # Model, Thinking effort, Context window
        self.assertIn('class: "fm-req"', create)
        self.assertIn('slider.loaded.then(() => { brainRow.hidden = !harness(); modelRow.hidden = harness();', create)  # on: the Brain slider, the fields stay hidden
        self.assertIn(".fm-req{", source("forms.css"))

    def test_an_empty_field_is_marked_with_its_sentence_and_create_stays_dim(self) -> None:
        create = create_part()
        empty = create.split("function empty() {", 1)[1].split("function empties()", 1)[0]
        self.assertIn("modelRow.hidden", empty)  # nothing is required while the Brain slider is there
        self.assertIn('out.push("model")', empty)
        self.assertIn('out.push("thinking")', empty)
        self.assertIn('out.push("context")', empty)
        self.assertIn("empty().length > 0", create.split("const sync = ", 1)[1].split("\n", 1)[0])
        self.assertIn('t("ui.form.new.miss." + key)', create)  # the dim button's hover names what is missing
        self.assertIn("if (empty().length) { empties(); return; }", create)  # and a press that gets through is stopped
        self.assertIn('showErr(key, words)', create.split("function empties() {", 1)[1])

    def test_the_fields_start_filled_the_last_pick_else_fusion_else_the_first_model(self) -> None:
        create = create_part()
        fill = create.split("function fill(found)", 1)[1].split("function again()", 1)[0]
        self.assertIn("...(state.models.length ? [] : [h(\"option\", {value: \"\"}, t(\"board.new.model.chat\"))])", fill)  # no "host's own choice" entry once the host lists models
        self.assertIn("else if (last && listed(last.id)) model.value = last.id;", fill)
        self.assertIn("listed(FUSION) ? FUSION : state.models[0].id", fill)
        self.assertIn('const FUSION = "auto";', source("chat.js"))
        levels = create.split("function levels() {", 1)[1].split("function rooms(", 1)[0]
        self.assertNotIn('h("option", {value: ""}, t("board.new.thinking.default")), ...list', levels)  # no empty "default" entry beside real levels
        self.assertIn("found.thinking.default", levels)
        self.assertIn("list[0]", levels)

    def test_the_words_are_in_both_languages_and_the_old_ones_are_gone(self) -> None:
        for lang in ("en", "zh"):
            words = table(lang)
            for key in ("ui.form.required", "ui.form.new.miss.model", "ui.form.new.miss.thinking", "ui.form.new.miss.context", "ui.form.new.req.model", "ui.form.new.req.thinking", "ui.form.new.req.context"):
                self.assertTrue(words.get(key), (lang, key))
            self.assertNotIn("VS Code picks it", words["ui.form.model.tip"])  # the host's own choice is no entry of the list any more
        self.assertNotIn("host's own choice", table("en")["ui.form.model.tip"])


class FactsCardTimeTests(unittest.TestCase):
    def test_opened_and_last_change_use_the_shared_time_words_with_the_full_stamp_in_the_hover(self) -> None:
        desk = source("desk.js")
        card = desk.split("function factsCard() {", 1)[1].split("// --- the marks of the head", 1)[0]
        self.assertIn('stampFact(t("desk.fact.opened"), desk.created_at)', card)
        self.assertIn('stampFact(t("desk.fact.changed"), desk.updated_at)', card)
        self.assertNotIn("when(desk.created_at", card)
        self.assertNotIn("when(desk.updated_at", card)
        stamp = desk.split("const stampFact = ", 1)[1].split("\n  };", 1)[0]
        self.assertIn("FACES.stampWords(ms, now), FACES.stampFull(ms, now)", stamp)
        self.assertIn("saved && ", stamp)  # a saved copy counts from the moment it was saved, not from the day it is read

    def test_the_old_n_h_ago_helper_and_its_words_are_gone(self) -> None:
        self.assertNotIn("agoText", source("desk.js"))
        for lang in ("en", "zh"):
            self.assertFalse([key for key in table(lang) if key.startswith("desk.ago.")])

    def test_no_raw_iso_stamp_is_left_on_the_card(self) -> None:
        card = source("desk.js").split("function factsCard() {", 1)[1].split("// --- the marks of the head", 1)[0]
        self.assertIsNone(re.search(r"when\(desk\.", card))


if __name__ == "__main__":
    unittest.main()
