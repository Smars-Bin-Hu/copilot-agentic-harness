"""The upgrade button of the Enter screen (self-update, step 5): text checks of enter.js, enter.css and the message files. The live behaviour is a browser's; these keep the parts from drifting apart."""

from __future__ import annotations

import re
import unittest

import support  # noqa: F401 - HARNESS_VSCODE_CLI=off

from core import messages
from modules.task import taskhtml

WEB = taskhtml.WEB
PREFIX = "board.enter.update."


def used_keys(source: str) -> set:
    return set(re.findall(r'"(board\.enter\.update\.[a-z.]+)"', source))


class EnterUpdateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.js = (WEB / "enter.js").read_text(encoding="utf-8")
        self.css = (WEB / "enter.css").read_text(encoding="utf-8")

    def test_every_key_the_script_uses_is_in_both_languages(self) -> None:
        keys = used_keys(self.js)
        self.assertGreaterEqual(len(keys), 15)
        for language in ("en", "zh"):
            table = messages.table(language)
            for key in keys:
                self.assertTrue(table.get(key), (key, language))

    def test_both_languages_have_the_same_update_keys_and_the_script_uses_them_all(self) -> None:
        sets = {language: {key for key in messages.table(language) if key.startswith(PREFIX)} for language in ("en", "zh")}
        self.assertEqual(sets["en"], sets["zh"])
        self.assertEqual(sets["en"], used_keys(self.js))
        for key in sets["en"]:
            self.assertEqual(sorted(re.findall(r"\{\w+\}", messages.table("en")[key])), sorted(re.findall(r"\{\w+\}", messages.table("zh")[key])), key)

    def test_the_script_starts_and_dismisses_and_waits_for_the_new_board(self) -> None:
        self.assertIn('"/api/update", {op: "start"}', self.js)
        self.assertIn('"/api/update", {op: "dismiss"}', self.js)
        self.assertIn('location.hash = "pair=" + code', self.js)  # the same pairing as Restart board (shell.js)
        self.assertIn('"/api/status"', self.js)
        self.assertIn('stage === "install" && u.code', self.js)

    def test_the_pill_is_a_real_button_with_a_label_and_the_keys_leave_it_alone(self) -> None:
        self.assertIn('h("button", {type: "button", class: "en-up"', self.js)
        self.assertIn('"aria-label", t("board.enter.update.aria"', self.js)
        self.assertIn(".en-card,.en-link,.en-up", self.js)  # a key on the pill is the pill's, not Enter's

    def test_a_running_upgrade_wins_over_the_other_cards_and_the_failed_card_gives_way(self) -> None:
        self.assertIn('upgrading() ? "upgrade" : base || (failure() ? "failed" : "")', self.js)
        self.assertIn('b.kind !== "signing" && b.kind !== "doctor"', self.js)  # no pill beside the sign-in code or doctor

    def test_the_style_sheet_has_the_pill_the_panel_and_the_segments(self) -> None:
        for selector in (".en-row", ".en-upw", ".en-up{", ".en-up.off", ".en-uptip", ".en-uptip-w", ".en-steps", ".en-seg.done", ".en-seg.cur", ".en-stepn", ".en-upwhy"):
            self.assertIn(selector, self.css)
        self.assertIn("@media (max-width:860px)", self.css)  # narrow: the pill sits under the button
        self.assertIn("prefers-reduced-motion", self.css)


if __name__ == "__main__":
    unittest.main()
