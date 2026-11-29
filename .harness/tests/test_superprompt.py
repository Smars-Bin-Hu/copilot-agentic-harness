"""The message to a task (`modules/task/superprompt.py`): the template of the task's kind, the fields, and the person's own words pasted at the end."""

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
HOLES = ("{goal}", "{scope}", "{done}", "{words}")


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
                found = superprompt.compose(REPO, row("t", kind=kind), FIELDS, "my words", language)
                self.assertEqual((found["source"], found["note"]), ("factory", ""), (language, kind))
                self.assertIn(FIELDS["goal"], found["text"])
                self.assertTrue(found["text"].endswith("my words"), (language, kind))

    def test_every_shipped_template(self) -> None:
        limit = superhome.limit_of("skills/send-dev/template.md")
        for language in ("en", "zh"):
            for kind in KINDS:
                path = SHIPPED / language / "skills" / f"send-{kind}" / "template.md"
                text = path.read_text(encoding="utf-8")
                for hole in HOLES:
                    self.assertEqual(text.count(hole), 1, (path, hole))
                self.assertLess(len(text.encode("utf-8")), limit, path)
                self.assertLessEqual(len(text.splitlines()), 12, path)
                self.assertEqual(len(re.findall(r"\{[a-z]+\}", text)), 4, path)
            self.assertLess((SHIPPED / language / "skills" / "report" / "SKILL.md").stat().st_size, superhome.limit_of("skills/report/SKILL.md"))
            self.assertLessEqual(len((SHIPPED / language / "skills" / "report" / "SKILL.md").read_text(encoding="utf-8").splitlines()), 15 + 2)

    def test_chinese_templates_are_chinese(self) -> None:
        text = (SHIPPED / "zh" / "skills" / "send-dev" / "template.md").read_text(encoding="utf-8")
        self.assertTrue(any(ord(char) > 0x2E80 for char in text))
        self.assertFalse(any(ord(char) > 0x2E80 for char in (SHIPPED / "en" / "skills" / "send-dev" / "template.md").read_text(encoding="utf-8")))

    def test_unknown_kind_uses_other(self) -> None:
        other = superprompt.compose(REPO, row("t", kind="other"), FIELDS, "w", "en")
        for kind in ("work", "", None, 5, "DEV"):
            self.assertEqual(superprompt.compose(REPO, row("t", kind=kind), FIELDS, "w", "en"), other, kind)
        self.assertEqual(superprompt.compose(REPO, None, FIELDS, "w", "en"), other)

    def test_a_kind_has_its_own_text(self) -> None:
        texts = {kind: superprompt.compose(REPO, row("t", kind=kind), FIELDS, "w", "en")["text"] for kind in KINDS}
        self.assertEqual(len(set(texts.values())), len(KINDS))


class ComposeTests(PromptCase):
    TEMPLATE = "Goal: {goal}\nScope: {scope}\nDone: {done}\n\nRules.\n\nWords:\n{words}\n"

    def test_words_are_verbatim_at_the_end(self) -> None:
        self.ship("send-dev", self.TEMPLATE)
        for words in ("plain", "has {goal} and {words} in it", "braces {} { } {{x}}", "back\\slash \\n \\g<0> \\1", "two\nlines\n\n  and spaces  ", "%s %(x)s {0}"):
            found = superprompt.compose(self.root, row("t", kind="dev"), FIELDS, words, "en")
            self.assertTrue(found["text"].endswith(words), words)
            self.assertEqual(found["text"].count(words), 1)
            self.assertEqual(found["text"].split("Words:\n", 1)[1], words)

    def test_a_field_with_a_hole_expands_nothing(self) -> None:
        self.ship("send-dev", self.TEMPLATE)
        fields = {"goal": "see {words} and {scope}", "scope": "{done}", "done": "x{goal}"}
        found = superprompt.compose(self.root, row("t", kind="dev"), fields, "WORDS", "en")
        self.assertEqual(found["text"], "Goal: see {words} and {scope}\nScope: {done}\nDone: x{goal}\n\nRules.\n\nWords:\nWORDS")

    def test_empty_scope_drops_its_line(self) -> None:
        self.ship("send-dev", self.TEMPLATE)
        found = superprompt.compose(self.root, row("t", kind="dev"), dict(FIELDS, scope=""), "w", "en")
        self.assertNotIn("Scope", found["text"])
        self.assertIn("Goal:", found["text"])
        self.assertIn("Done:", found["text"])

    def test_empty_words_drop_the_label_too(self) -> None:
        self.ship("send-dev", self.TEMPLATE)
        found = superprompt.compose(self.root, row("t", kind="dev"), FIELDS, "  ", "en")
        self.assertNotIn("Words", found["text"])
        self.assertTrue(found["text"].endswith("Rules."))

    def test_missing_fields(self) -> None:
        self.ship("send-dev", self.TEMPLATE)
        for fields in (None, {}, "x", {"goal": 5}):
            found = superprompt.compose(self.root, row("t", kind="dev"), fields, "w", "en")
            self.assertEqual(found["text"], "Rules.\n\nWords:\nw")

    def test_template_without_words_gets_the_label_from_code(self) -> None:
        self.ship("send-dev", "Goal: {goal}\n")
        found = superprompt.compose(self.root, row("t", kind="dev"), FIELDS, "mine", "en")
        self.assertEqual(found["text"], "Goal: Fix the column names\n\nThe user's own words:\nmine")
        zh = superprompt.compose(self.root, row("t", kind="dev"), FIELDS, "mine", "zh")
        self.assertTrue(zh["text"].endswith("用户的原话：\nmine"))

    def test_kind_without_a_template_uses_other(self) -> None:
        self.ship("send-other", "OTHER {goal}\n{words}")
        found = superprompt.compose(self.root, row("t", kind="rca"), FIELDS, "w", "en")
        self.assertEqual(found["text"], "OTHER Fix the column names\nw")
        self.assertEqual(found["source"], "factory")

    def test_the_home_template_wins_and_is_read_fresh(self) -> None:
        self.ship("send-dev", self.TEMPLATE)
        target = self.root / ".workspace" / "super" / "skills" / "send-dev" / "template.md"
        target.parent.mkdir(parents=True)
        target.write_text("HOME {goal}\n{words}", encoding="utf-8")
        self.assertEqual(superprompt.compose(self.root, row("t", kind="dev"), FIELDS, "w", "en")["text"], "HOME Fix the column names\nw")
        target.write_text("HOME2 {goal}\n{words}", encoding="utf-8")
        found = superprompt.compose(self.root, row("t", kind="dev"), FIELDS, "w", "en")
        self.assertEqual((found["text"], found["source"]), ("HOME2 Fix the column names\nw", "home"))

    def test_a_home_file_that_cannot_be_used_gives_a_note(self) -> None:
        self.ship("send-dev", self.TEMPLATE)
        target = self.root / ".workspace" / "super" / "skills" / "send-dev" / "template.md"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"\xff\xfe")
        found = superprompt.compose(self.root, row("t", kind="dev"), FIELDS, "w", "en")
        self.assertEqual((found["source"], found["note"]), ("factory", "bad"))

    def test_no_template_anywhere_is_plain(self) -> None:
        found = superprompt.compose(self.root, row("t", kind="dev"), FIELDS, "my words", "en")
        self.assertEqual((found["source"], found["note"]), ("plain", "plain"))
        self.assertEqual(found["text"], superact.fields_text(FIELDS) + "\n\nThe user's own words:\nmy words")

    def test_plain_with_braces_in_the_words(self) -> None:
        found = superprompt.compose(self.root, row("t", kind="dev"), FIELDS, "{goal} {words}", "en")
        self.assertTrue(found["text"].endswith("{goal} {words}"))
        self.assertEqual(found["text"].count("Fix the column names"), 1)

    def test_empty_template_is_plain(self) -> None:
        self.ship("send-dev", "  \n")
        self.assertEqual(superprompt.compose(self.root, row("t", kind="dev"), FIELDS, "w", "en")["note"], "plain")


class LengthTests(PromptCase):
    TEMPLATE = "Goal: {goal}\nScope: {scope}\nDone: {done}\n\nWords:\n{words}\n"

    def test_fields_are_cut_before_words(self) -> None:
        self.ship("send-dev", self.TEMPLATE)
        words = "w" * 9000
        fields = {"goal": "g" * 600, "scope": "s" * 600, "done": "d" * 600}
        found = superprompt.compose(self.root, row("t", kind="dev"), fields, words, "en")
        self.assertLessEqual(len(found["text"]), superact.MAX_SEND)
        self.assertTrue(found["text"].endswith(words))
        self.assertEqual(found["note"], "short")
        self.assertIn("…", found["text"])

    def test_exactly_at_the_limit_is_not_cut(self) -> None:
        self.ship("send-dev", "{goal}\n{words}")
        words = "w" * (superact.MAX_SEND - 4)
        found = superprompt.compose(self.root, row("t", kind="dev"), {"goal": "abc", "scope": "", "done": ""}, words, "en")
        self.assertEqual((len(found["text"]), found["note"]), (superact.MAX_SEND, ""))

    def test_words_alone_too_long_are_cut_at_the_end(self) -> None:
        self.ship("send-dev", self.TEMPLATE)
        words = "w" * 30000
        found = superprompt.compose(self.root, row("t", kind="dev"), FIELDS, words, "en")
        self.assertLessEqual(len(found["text"]), superact.MAX_SEND)
        self.assertEqual(found["note"], "cut")
        self.assertTrue(found["text"].endswith("w…"))
        self.assertNotIn("Goal:", found["text"])  # the fields went first, the words are what is left

    def test_never_raises(self) -> None:
        for args in ((None, None, None, None), (self.root, 5, [], 7), (self.root, {"kind": ["x"]}, {"goal": None}, b"x")):
            self.assertIsInstance(superprompt.compose(*args)["text"], str)


if __name__ == "__main__":
    unittest.main()
