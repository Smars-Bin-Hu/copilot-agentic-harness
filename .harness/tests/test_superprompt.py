"""The message to a task (`modules/task/superprompt.py`): the template of the task's kind and the fields; nothing of the person's words (1.10, the person 2026-12-11)."""

from __future__ import annotations

import re
import tempfile
import unittest
from pathlib import Path

import support  # noqa: F401 - puts the engine on the path
from modules.task import superact, superhome, superprompt
from test_superview import row

REPO = support.REPO
SHIPPED = REPO / ".harness" / "contracts" / "templates" / "super"
KINDS = ("qa", "rca", "design", "dev", "test", "kb", "other")
FIELDS = {"goal": "Fix the column names", "scope": "Only DEV/ mapping", "done": "Names match REQ section 3"}
HOLES = ("{goal}", "{scope}", "{done}")


class PromptCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def ship(self, name: str, text: str, language: str = "en") -> None:
        target = self.root / ".harness" / "contracts" / "templates" / "super" / language / "skills" / name / "template.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


class RealTemplateTests(unittest.TestCase):
    def test_every_kind_in_both_languages(self) -> None:
        for language in ("en", "zh"):
            for kind in KINDS:
                found = superprompt.compose(REPO, row("t", kind=kind), FIELDS, language)
                self.assertEqual((found["source"], found["note"]), ("factory", ""), (language, kind))
                self.assertIn(FIELDS["goal"], found["text"])
                for gone in ("The user's own words", "\u7528\u6237\u7684\u539f\u8bdd", "{words}"):  # the person's sentence is never pasted (1.10)
                    self.assertNotIn(gone, found["text"], (language, kind))

    def test_every_shipped_template(self) -> None:
        limit = superhome.limit_of("skills/send-dev/template.md")
        for language in ("en", "zh"):
            for kind in KINDS:
                path = SHIPPED / language / "skills" / f"send-{kind}" / "template.md"
                text = path.read_text(encoding="utf-8")
                for hole in HOLES:
                    self.assertEqual(text.count(hole), 1, (path, hole))
                self.assertNotIn("{words}", text, path)
                self.assertLess(len(text.encode("utf-8")), limit, path)
                self.assertLessEqual(len(text.splitlines()), 12, path)
                self.assertEqual(len(re.findall(r"\{[a-z]+\}", text)), 3, path)
            self.assertLess((SHIPPED / language / "skills" / "report" / "SKILL.md").stat().st_size, superhome.limit_of("skills/report/SKILL.md"))
            self.assertLessEqual(len((SHIPPED / language / "skills" / "report" / "SKILL.md").read_text(encoding="utf-8").splitlines()), 15 + 2)

    def test_chinese_templates_are_chinese(self) -> None:
        text = (SHIPPED / "zh" / "skills" / "send-dev" / "template.md").read_text(encoding="utf-8")
        self.assertTrue(any(ord(char) > 0x2E80 for char in text))
        self.assertFalse(any(ord(char) > 0x2E80 for char in (SHIPPED / "en" / "skills" / "send-dev" / "template.md").read_text(encoding="utf-8")))

    def test_unknown_kind_uses_other(self) -> None:
        other = superprompt.compose(REPO, row("t", kind="other"), FIELDS, "en")
        for kind in ("work", "", None, 5, "DEV"):
            self.assertEqual(superprompt.compose(REPO, row("t", kind=kind), FIELDS, "en"), other, kind)
        self.assertEqual(superprompt.compose(REPO, None, FIELDS, "en"), other)

    def test_a_kind_has_its_own_text(self) -> None:
        texts = {kind: superprompt.compose(REPO, row("t", kind=kind), FIELDS, "en")["text"] for kind in KINDS}
        self.assertEqual(len(set(texts.values())), len(KINDS))


class ComposeTests(PromptCase):
    TEMPLATE = "Goal: {goal}\nScope: {scope}\nDone: {done}\n\nRules.\n"
    OLD_HOME = "Goal: {goal}\nScope: {scope}\nDone: {done}\n\nRules.\n\nWords:\n{words}\n"  # a home copy made before 1.10

    def test_the_message_is_the_template_and_the_fields_only(self) -> None:
        self.ship("send-dev", self.TEMPLATE)
        found = superprompt.compose(self.root, row("t", kind="dev"), FIELDS, "en")
        self.assertEqual(found["text"], "Goal: Fix the column names\nScope: Only DEV/ mapping\nDone: Names match REQ section 3\n\nRules.")

    def test_an_old_template_with_words_gets_none_and_loses_its_label(self) -> None:  # 1.10: the person's sentence is never pasted, also from a home copy made before
        self.ship("send-dev", self.OLD_HOME)
        found = superprompt.compose(self.root, row("t", kind="dev"), FIELDS, "en")
        self.assertNotIn("Words", found["text"])
        self.assertTrue(found["text"].endswith("Rules."))
        self.ship("send-dev", "Goal: {goal}\n\n\u7528\u6237\u7684\u539f\u8bdd\uff1a\n{words}\n", "zh")
        self.assertEqual(superprompt.compose(self.root, row("t", kind="dev"), FIELDS, "zh")["text"], "Goal: Fix the column names")

    def test_a_field_with_a_hole_expands_nothing(self) -> None:
        self.ship("send-dev", self.OLD_HOME)
        fields = {"goal": "see {words} and {scope}", "scope": "{done}", "done": "x{goal}"}
        found = superprompt.compose(self.root, row("t", kind="dev"), fields, "en")
        self.assertEqual(found["text"], "Goal: see {words} and {scope}\nScope: {done}\nDone: x{goal}\n\nRules.")

    def test_empty_scope_drops_its_line(self) -> None:
        self.ship("send-dev", self.TEMPLATE)
        found = superprompt.compose(self.root, row("t", kind="dev"), dict(FIELDS, scope=""), "en")
        self.assertNotIn("Scope", found["text"])
        self.assertIn("Goal:", found["text"])
        self.assertIn("Done:", found["text"])

    def test_missing_fields(self) -> None:
        self.ship("send-dev", self.TEMPLATE)
        for fields in (None, {}, "x", {"goal": 5}):
            found = superprompt.compose(self.root, row("t", kind="dev"), fields, "en")
            self.assertEqual(found["text"], "Rules.")

    def test_kind_without_a_template_uses_other(self) -> None:
        self.ship("send-other", "OTHER {goal}")
        found = superprompt.compose(self.root, row("t", kind="rca"), FIELDS, "en")
        self.assertEqual(found["text"], "OTHER Fix the column names")
        self.assertEqual(found["source"], "factory")

    def test_the_home_template_wins_and_is_read_fresh(self) -> None:
        self.ship("send-dev", self.TEMPLATE)
        target = self.root / ".workspace" / "super" / "skills" / "send-dev" / "template.md"
        target.parent.mkdir(parents=True)
        target.write_text("HOME {goal}", encoding="utf-8")
        self.assertEqual(superprompt.compose(self.root, row("t", kind="dev"), FIELDS, "en")["text"], "HOME Fix the column names")
        target.write_text("HOME2 {goal}", encoding="utf-8")
        found = superprompt.compose(self.root, row("t", kind="dev"), FIELDS, "en")
        self.assertEqual((found["text"], found["source"]), ("HOME2 Fix the column names", "home"))

    def test_a_home_file_that_cannot_be_used_gives_a_note(self) -> None:
        self.ship("send-dev", self.TEMPLATE)
        target = self.root / ".workspace" / "super" / "skills" / "send-dev" / "template.md"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"\xff\xfe")
        found = superprompt.compose(self.root, row("t", kind="dev"), FIELDS, "en")
        self.assertEqual((found["source"], found["note"]), ("factory", "bad"))

    def test_no_template_anywhere_is_plain(self) -> None:
        found = superprompt.compose(self.root, row("t", kind="dev"), FIELDS, "en")
        self.assertEqual((found["source"], found["note"]), ("plain", "plain"))
        self.assertEqual(found["text"], superact.fields_text(FIELDS))

    def test_empty_template_is_plain(self) -> None:
        self.ship("send-dev", "  \n")
        self.assertEqual(superprompt.compose(self.root, row("t", kind="dev"), FIELDS, "en")["note"], "plain")


class LengthTests(PromptCase):
    TEMPLATE = "Goal: {goal}\nScope: {scope}\nDone: {done}\n"

    def test_long_fields_are_cut_the_longest_first(self) -> None:
        self.ship("send-dev", self.TEMPLATE)
        fields = {"goal": "g" * 9000, "scope": "s" * 600, "done": "d" * 600}
        found = superprompt.compose(self.root, row("t", kind="dev"), fields, "en")
        self.assertLessEqual(len(found["text"]), superact.MAX_SEND)
        self.assertEqual(found["note"], "short")
        self.assertIn("\u2026", found["text"])
        self.assertIn("s" * 600, found["text"])

    def test_exactly_at_the_limit_is_not_cut(self) -> None:
        self.ship("send-dev", "{goal}")
        found = superprompt.compose(self.root, row("t", kind="dev"), {"goal": "g" * superact.MAX_SEND, "scope": "", "done": ""}, "en")
        self.assertEqual((len(found["text"]), found["note"]), (superact.MAX_SEND, ""))

    def test_never_raises(self) -> None:
        for args in ((None, None, None, None), (self.root, 5, [], 7), (self.root, {"kind": ["x"]}, {"goal": None}, b"x")):
            self.assertIsInstance(superprompt.compose(*args)["text"], str)


if __name__ == "__main__":
    unittest.main()
