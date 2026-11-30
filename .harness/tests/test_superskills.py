"""One way to find a skill file of the super agent (`modules/task/superskills.py`): the home's over the shipped."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import support  # noqa: F401 - puts the engine on the path
from modules.task import superhome, superskills

SHIPPED = ".harness/contracts/templates/super"


class SkillCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def ship(self, language: str, name: str, file: str, text: str) -> None:
        target = self.root / SHIPPED / language / "skills" / name / file
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def home(self, name: str, file: str, data: bytes) -> Path:
        target = self.root / ".workspace" / "super" / "skills" / name / file
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return target


class FindTests(SkillCase):
    def test_the_home_wins(self) -> None:
        self.ship("en", "send-dev", "template.md", "factory\n")
        self.home("send-dev", "template.md", b"mine\n")
        self.assertEqual(superskills.find(self.root, "send-dev", "template.md"), {"text": "mine\n", "source": "home", "note": ""})

    def test_edited_between_two_calls(self) -> None:
        self.ship("en", "send-dev", "template.md", "factory\n")
        target = self.home("send-dev", "template.md", b"first\n")
        self.assertEqual(superskills.find(self.root, "send-dev", "template.md")["text"], "first\n")
        target.write_bytes(b"second\n")
        self.assertEqual(superskills.find(self.root, "send-dev", "template.md")["text"], "second\n")

    def test_missing_home_file_is_normal(self) -> None:
        self.ship("en", "report", "SKILL.md", "factory\n")
        self.assertEqual(superskills.find(self.root, "report", "SKILL.md"), {"text": "factory\n", "source": "factory", "note": ""})

    def test_home_file_over_the_limit(self) -> None:
        self.ship("en", "send-dev", "template.md", "factory\n")
        self.home("send-dev", "template.md", b"x" * (superhome.limit_of("skills/send-dev/template.md") + 1))
        found = superskills.find(self.root, "send-dev", "template.md")
        self.assertEqual((found["text"], found["source"], found["note"]), ("factory\n", "factory", "big"))

    def test_home_file_not_utf8(self) -> None:
        self.ship("en", "send-dev", "template.md", "factory\n")
        self.home("send-dev", "template.md", b"\xff\xfe\x00bad")
        found = superskills.find(self.root, "send-dev", "template.md")
        self.assertEqual((found["source"], found["note"]), ("factory", "bad"))

    def test_empty_home_file(self) -> None:
        self.ship("en", "send-dev", "template.md", "factory\n")
        self.home("send-dev", "template.md", b"  \n")
        found = superskills.find(self.root, "send-dev", "template.md")
        self.assertEqual((found["source"], found["note"]), ("factory", "empty"))

    def test_home_file_that_is_a_link(self) -> None:
        self.ship("en", "send-dev", "template.md", "factory\n")
        outside = self.root / "outside.md"
        outside.write_text("secret", encoding="utf-8")
        target = self.root / ".workspace" / "super" / "skills" / "send-dev" / "template.md"
        target.parent.mkdir(parents=True)
        try:
            target.symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("no symbolic links here")
        found = superskills.find(self.root, "send-dev", "template.md")
        self.assertEqual((found["text"], found["source"], found["note"]), ("factory\n", "factory", "link"))

    def test_board_language_then_english(self) -> None:
        self.ship("en", "send-dev", "template.md", "english\n")
        self.ship("zh", "send-dev", "template.md", "chinese\n")
        self.assertEqual(superskills.find(self.root, "send-dev", "template.md", "zh")["text"], "chinese\n")
        self.assertEqual(superskills.find(self.root, "send-dev", "template.md", "en")["text"], "english\n")

    def test_missing_language_uses_english(self) -> None:
        self.ship("en", "report", "SKILL.md", "english\n")
        self.assertEqual(superskills.find(self.root, "report", "SKILL.md", "zh")["text"], "english\n")

    def test_nothing_anywhere(self) -> None:
        self.assertEqual(superskills.find(self.root, "report", "SKILL.md"), {"text": "", "source": "", "note": ""})

    def test_bad_names_find_nothing(self) -> None:
        self.ship("en", "report", "SKILL.md", "factory\n")
        self.home("x", "SKILL.md", b"home\n")
        for name in ("../x", "..", "Report", "", "a/b", "a\\b", "-x", "x-", "x" * 70, "report\n", None, 5):
            self.assertEqual(superskills.find(self.root, name, "SKILL.md")["text"], "", name)
        for file in ("steps.json", "../SKILL.md", "skill.md", "", None):
            self.assertEqual(superskills.find(self.root, "report", file)["text"], "", file)


class ListingTests(SkillCase):
    def test_merges_home_and_shipped(self) -> None:
        self.ship("en", "report", "SKILL.md", "r")
        self.ship("en", "send-dev", "template.md", "d")
        self.ship("zh", "send-dev", "template.md", "d")
        self.home("send-dev", "template.md", b"mine")
        self.home("my-own", "SKILL.md", b"x")
        self.home("Bad Name", "SKILL.md", b"x")
        self.assertEqual(superskills.listing(self.root), [
            {"name": "my-own", "source": "home", "files": ["SKILL.md"]},
            {"name": "report", "source": "factory", "files": ["SKILL.md"]},
            {"name": "send-dev", "source": "home", "files": ["template.md"]},
        ])

    def test_nothing(self) -> None:
        self.assertEqual(superskills.listing(self.root), [])

    def test_a_skill_folder_without_a_known_file_is_not_listed(self) -> None:
        self.home("odd", "steps.json", b"{}")
        self.assertEqual(superskills.listing(self.root), [])


if __name__ == "__main__":
    unittest.main()
