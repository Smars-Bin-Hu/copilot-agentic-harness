"""What skills show on the board (1.6.62): from their own frontmatter."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import support

from core import skillboard


class BoardTests(unittest.TestCase):
    def test_shipped_skills_are_listed_and_the_private_ones_are_not(self) -> None:
        names = {item["name"]: item for item in skillboard.skills(support.REPO)}
        self.assertEqual(names["generic-kb-refresh"]["opens"], "task")
        self.assertEqual(names["generic-kb-refresh"]["kind"], "kb")
        self.assertTrue(names["generic-kb-learn-batch"]["costly"])
        self.assertFalse(names["generic-kb-refresh"]["costly"])
        for name in ("harness-admin",):
            self.assertNotIn(name, names)

    def test_the_knowledge_base_part_goes_in_the_order_of_the_road(self) -> None:
        items = [item for item in skillboard.skills(support.REPO) if item["group"] == "kb"]
        self.assertEqual(items[0]["name"], "harness-rookie-new-knowledgebase")
        steps = [item["step"] for item in items]
        self.assertEqual(sorted(steps, key=skillboard.STEPS.index), steps)
        orders = [item["order"] for item in items]
        self.assertEqual(sorted(set(orders)), orders)  # each its own place; 1.9.12: a number may be free (a skill only for agents is not on the board)

    def test_every_shipped_skill_on_the_board_has_a_part_and_a_place(self) -> None:
        for item in skillboard.skills(support.REPO):
            self.assertLess(item["order"], skillboard.LAST, item["name"])

    def test_a_skill_with_no_group_or_order_goes_last_in_the_task_part(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            for name, lines in (("acme-a", "board-opens: chat\n"), ("acme-b", "board-opens: chat\nboard-order: 1\n")):
                path = Path(folder) / ".github" / "skills" / name
                path.mkdir(parents=True)
                (path / "SKILL.md").write_text(f"---\nname: {name}\ndescription: 'About.'\n{lines}---\n", encoding="utf-8")
            found = skillboard.skills(Path(folder))
        self.assertEqual([item["name"] for item in found], ["acme-b", "acme-a"])
        self.assertEqual({item["group"] for item in found}, {"task"})

    def test_a_copy_edited_by_hand_with_a_wrong_value_stays_on_the_board(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".github" / "skills" / "acme-a"
            path.mkdir(parents=True)
            (path / "SKILL.md").write_text("---\nname: acme-a\ndescription: 'About.'\nboard-opens: task\nboard-group: moon\nboard-step: moon\nboard-kind: moon\n---\n", encoding="utf-8")
            item = skillboard.skills(Path(folder))[0]
        self.assertEqual((item["group"], item["step"], item["kind"]), ("task", "", ""))

    def test_a_tool_pack_skill_with_no_board_opens_is_listed_under_its_pack(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, lines in (("acme-ado-triage", ""), ("acme-ado-start", "board-opens: chat\n"), ("acme-month-end", "")):
                path = root / ".github" / "skills" / name
                path.mkdir(parents=True)
                (path / "SKILL.md").write_text(f"---\nname: {name}\ndescription: 'About {name}.'\n{lines}---\n", encoding="utf-8")
            with mock.patch.object(skillboard.skillcheck, "company_prefix", return_value="acme"), mock.patch.object(skillboard.skillgroups, "active_packs", return_value={"ado": {}}):
                found = {item["name"]: item for item in skillboard.skills(root)}
        self.assertEqual(sorted(found), ["acme-ado-start", "acme-ado-triage"], "a company skill with no board-opens stays off the board")
        self.assertEqual((found["acme-ado-triage"]["opens"], found["acme-ado-triage"]["pack"], found["acme-ado-triage"]["place"]), ("", "ado", []))
        self.assertEqual(found["acme-ado-start"]["opens"], "chat")
        self.assertFalse(found["acme-ado-start"]["gone"], "a pack's skill comes from the pack, not from company/skills: it is not 'gone' from the knowledge base")

    def test_a_skill_only_for_agents_has_no_start_on_the_board(self) -> None:  # 1.9.12
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".github" / "skills" / "acme-a"
            path.mkdir(parents=True)
            (path / "SKILL.md").write_text("---\nname: acme-a\ndescription: 'About.'\nuser-invocable: false\nboard-opens: chat\n---\n", encoding="utf-8")
            self.assertEqual(skillboard.skills(Path(folder)), [])

    def test_a_long_description_is_cut_at_a_word_and_says_so(self) -> None:
        about = skillboard.first_sentence("word " * 100)
        self.assertLessEqual(len(about), skillboard.ABOUT + 3)
        self.assertTrue(about.endswith("word..."))
        self.assertEqual(skillboard.first_sentence("Short one. And more"), "Short one")

    def test_a_company_skill_taken_out_of_the_knowledge_base_is_marked(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "knowledge-base" / "company" / "skills" / "acme-kept").mkdir(parents=True)
            for name in ("acme-kept", "acme-out", "other-mine"):
                path = root / ".github" / "skills" / name
                path.mkdir(parents=True)
                (path / "SKILL.md").write_text(f"---\nname: {name}\ndescription: 'About.'\nboard-opens: chat\n---\n", encoding="utf-8")
            with mock.patch.object(skillboard.skillcheck, "company_prefix", return_value="acme"):
                found = {item["name"]: item["gone"] for item in skillboard.skills(root)}
        self.assertEqual(found, {"acme-kept": False, "acme-out": True, "other-mine": False})

    def test_a_text_from_a_skill_is_made_safe_to_show(self) -> None:  # 2.0: the Skills tab shows what a file says; Python cleans and cuts it
        self.assertEqual(skillboard.clean("a\n\tb\x00c  d"), "a b c d")
        self.assertEqual(skillboard.clean("<img onerror=x> ok"), "<img onerror=x> ok")  # no change of the words: the page writes text, never HTML
        cut = skillboard.clean("word " * 100, 20)
        self.assertTrue(cut.endswith("...") and len(cut) <= 23)
        self.assertEqual(skillboard.clean("x" * 50, 10), "x" * 10 + "...")  # no word to cut at
        self.assertEqual((skillboard.clean(None), skillboard.clean(5)), ("", "5"))

    def test_a_bidi_switch_and_a_zero_width_mark_are_taken_out_as_the_prompt_text_does(self) -> None:
        text = "safe\u202e gnp.exe \u200b\u2066x\ufeff"
        self.assertEqual(skillboard.clean(text), "safe gnp.exe x")
        from modules.task import tasklife

        self.assertEqual(skillboard.clean(text), tasklife.clean(text, 500))

    def test_the_take_in_module_is_looked_for_when_needed(self) -> None:
        try:
            module = skillboard.intake()
        except ImportError:
            return  # step 7 has not put core/skillintake.py in place in this copy: the board then shows no take-in
        self.assertTrue(callable(getattr(module, "records", None)))

    def test_a_wrong_value_is_a_problem(self) -> None:
        self.assertEqual(skillboard.problems({"board-opens": "chat", "board-place": "kb, all"}), [])
        self.assertEqual(skillboard.problems({"board-opens": "fly"}), ["board-opens"])
        self.assertEqual(skillboard.problems({"board-place": "moon"}), ["board-place"])
        self.assertEqual(skillboard.problems({"board-color": "red"}), ["board-color"])
        self.assertEqual(skillboard.problems({"board-group": "x", "board-order": "first", "board-step": "x"}), ["board-group", "board-order", "board-step"])
        self.assertEqual(skillboard.problems({"board-kind": "qa"}), [])
        self.assertEqual(skillboard.problems({"board-kind": "moon"}), ["board-kind"])


if __name__ == "__main__":
    unittest.main()
