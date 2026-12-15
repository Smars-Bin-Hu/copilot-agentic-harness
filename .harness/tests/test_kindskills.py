"""Skills for one kind of task are kept in `.harness/skills/`: Copilot does not load them, the harness names them in a task of that kind, and every way to start one still works."""

from __future__ import annotations

import shutil
import unittest

import support
from taskcase import TaskCase

from core import kindskills, skillboard, skillcheck, tasks
from modules.task import chatnew, skillsend

SKILL = """---
name: {name}
description: '{description}'
type: unit
specificTo: generic
{extra}---

# {name}

## When to Use This Skill

- When a step asks for it.

## Gotchas

- None yet.
"""


class KindSkillTests(TaskCase):
    def setUp(self) -> None:
        super().setUp()
        self.skill(kindskills.SKILLS_DIR, "generic-kb-sample", "Learn a sample. Use when a knowledge base task has a sample to learn.", "task-kind: kb\nboard-opens: task\nboard-kind: kb\nboard-group: kb\n")
        self.skill(kindskills.SKILLS_DIR, "generic-fix-sample", "Repair a sample. Use when a fix or a development task has a sample to repair.", "task-kind: fix, dev\n")

    def skill(self, place: str, name: str, description: str, extra: str = "") -> None:
        folder = self.root / place / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "SKILL.md").write_text(SKILL.format(name=name, description=description, extra=extra), encoding="utf-8")

    def test_a_task_of_the_kind_is_told_the_names_on_every_prompt_and_no_other_task_is(self) -> None:
        made = self.new(kind="kb")
        self.assertIn("generic-kb-sample", made["kind_skills"])  # the turn that opens the task is told at once
        self.assertIn(".harness/skills/generic-kb-sample/SKILL.md", made["kind_skills"])  # with its file and what it is for
        self.assertEqual(made["skills"], made["kind_skills"])
        said = self.context(self.prompt("go on"))
        self.assertIn("generic-kb-sample", said)
        self.assertIn("skill show <name>", said)
        self.assertNotIn("Learn a sample", said)  # the chat was told what it is for when the task opened: the names only now
        self.assertNotIn("generic-fix-sample", said)
        self.assertIn("generic-kb-sample", self.context(self.prompt("and again")))  # every prompt, not the first only

    def test_a_task_of_another_kind_hears_only_its_own(self) -> None:
        self.new(kind="dev")
        said = self.context(self.prompt("go on"))
        self.assertIn("generic-fix-sample", said)
        self.assertNotIn("generic-kb-sample", said)

    def test_a_kind_with_no_such_skill_hears_nothing(self) -> None:
        self.assertNotIn("kind_skills", self.new(kind="qa"))
        self.assertNotIn(kindskills.SKILLS_DIR, self.context(self.prompt("go on")))

    def test_list_show_and_budget(self) -> None:
        listed = self.run_cli("skill", "list")
        self.assertEqual(sorted(item["name"] for item in listed["kind_skills"]), ["generic-fix-sample", "generic-kb-sample"])
        self.assertEqual({item["name"]: item["kinds"] for item in listed["kind_skills"]}["generic-fix-sample"], ["fix", "dev"])
        shown = self.run_cli("skill", "show", "generic-kb-sample")
        self.assertEqual(shown["path"], ".harness/skills/generic-kb-sample/SKILL.md")
        self.assertIn("# generic-kb-sample", shown["text"])
        both = self.run_cli("skill", "show", "generic-fix-sample", "nope", "generic-kb-sample", "generic-fix-sample")  # several in one call: asked order, no repeat, an unknown name hides nothing
        self.assertEqual([item["name"] for item in both["skills"]], ["generic-fix-sample", "generic-kb-sample"])
        self.assertEqual(both["skills"][1]["text"], shown["text"])
        self.assertEqual(len(both["errors"]), 1)
        self.assertIn("nope", both["errors"][0])
        for bad in ("../policies", "nope", ".harness/skills/generic-kb-sample"):
            self.assertIsNone(kindskills.page_of(self.root, bad), bad)
        budget = self.run_cli("skill", "budget")
        self.assertEqual(budget["on_demand"]["skills"], 2)
        self.assertGreater(budget["on_demand"]["bytes"], 100)

    def test_skill_check_keeps_the_two_places_apart(self) -> None:
        self.assertEqual([item for item in skillcheck.check_all(self.root) if item["skill"].endswith("-sample") and item["errors"]], [])
        self.skill(kindskills.SKILLS_DIR, "generic-no-kind", "No kind at all. Use when nothing would ever name this skill to an agent.")
        self.skill(kindskills.SKILLS_DIR, "generic-bad-kind", "A kind that is none. Use when the kind is written wrong in the file.", "task-kind: knowledge\n")
        self.skill(skillcheck.SKILLS_DIR, "generic-stayed", "Stayed behind. Use when a skill for one kind is still where Copilot loads it.", "task-kind: kb\n")
        self.skill(skillcheck.SKILLS_DIR, "generic-kb-sample", "A copy an upgrade left. Use when the same name is in both places at once.")
        (self.root / skillcheck.SKILLS_DIR / "generic-left-empty" / "references").mkdir(parents=True)  # what an upgrade leaves of a moved skill: folders, no file
        found = {(item["skill"], tuple(sorted(item["errors"]))) for item in skillcheck.check_all(self.root) if item["errors"]}
        errors = {name: " ".join(texts) for name, texts in found}
        self.assertIn("task-kind", errors["generic-no-kind"])
        self.assertIn("knowledge", errors["generic-bad-kind"])
        self.assertIn(".harness/skills/", errors["generic-stayed"])
        self.assertIn(".github/skills/", errors["generic-kb-sample"])
        self.assertNotIn("generic-left-empty", errors)

    def test_every_kind_a_shipped_skill_names_is_a_kind_and_none_is_left_where_copilot_loads_it(self) -> None:
        kept = kindskills.skills(support.REPO)
        self.assertGreaterEqual(len(kept), 10)
        for item in kept:
            self.assertTrue(item["kinds"] and set(item["kinds"]) <= set(tasks.KINDS), item["name"])
            self.assertFalse((support.REPO / skillcheck.SKILLS_DIR / item["name"]).exists(), item["name"])
        for page in sorted((support.REPO / skillcheck.SKILLS_DIR).glob("*/SKILL.md")):
            self.assertEqual(kindskills.kinds_of(skillcheck.frontmatter(page.read_text(encoding="utf-8"))[0]), [], page.parent.name)

    def test_the_board_still_starts_one(self) -> None:
        names = {item["name"]: item for item in skillboard.skills(self.root)}
        self.assertEqual(names["generic-kb-sample"]["opens"], "task")
        self.assertTrue(skillsend.known(self.root, "generic-kb-sample"))
        said = skillsend.message(self.root, {"skill": "generic-kb-sample", "words": "Domain: sales.", "lang": "en"})
        self.assertEqual(said, "Use the skill generic-kb-sample: read `.harness/skills/generic-kb-sample/SKILL.md` and follow it. Domain: sales.")
        self.assertNotIn("/generic-kb-sample ", " " + said.split(":")[0])  # Copilot has no `/name` for it
        menu = {item["name"]: item for item in skillsend.menu(self.root)}
        self.assertTrue(menu["generic-kb-sample"]["said"].startswith("Use the skill generic-kb-sample: read"))
        shutil.copytree(support.REPO / ".github" / "skills" / "harness-help", self.root / ".github" / "skills" / "harness-help", dirs_exist_ok=True)
        self.assertEqual(skillsend.message(self.root, {"skill": "harness-help", "words": "", "lang": "en"}), "/harness-help")
        self.assertEqual({item["name"]: item for item in skillsend.menu(self.root)}["harness-help"]["said"], "/harness-help")

    def test_a_new_task_made_for_one_names_its_file_in_the_first_message(self) -> None:
        text = chatnew.preview(self.root, {"name": "learn-sales", "kind": "kb", "skill": "generic-kb-sample", "text": "Domain: sales.", "lang": "en"}, [])["text"]
        self.assertIn("Use the skill generic-kb-sample: read `.harness/skills/generic-kb-sample/SKILL.md` and follow it. Domain: sales.", text)

class ShownTests(unittest.TestCase):
    def test_the_words_that_start_a_kept_skill_are_not_shown_as_the_persons(self) -> None:
        from modules.task import common, promptsource

        said = "Use the skill generic-kb-sample: read `.harness/skills/generic-kb-sample/SKILL.md` and follow it. the returns area"
        self.assertEqual(promptsource._SKILL.sub("", said, count=1), "the returns area")
        self.assertEqual(promptsource._SKILL.sub("", "/harness-help why", count=1), "why")
        self.assertTrue(common.SKILL_TEXT.match("Use the skill harness-rookie-new-knowledgebase: read `.harness/skills/harness-rookie-new-knowledgebase/SKILL.md` and follow it."))


class WhenTests(unittest.TestCase):
    def test_the_sentence_that_says_when_without_the_keywords(self) -> None:
        self.assertEqual(kindskills.when("Learn a sample: a, b. Use when a task has a sample, or the user asks. Keywords: sample, learn."), "Learn a sample: a, b. Use when a task has a sample, or the user asks")
        self.assertEqual(kindskills.when("Learn a sample. More words."), "Learn a sample. More words")
        self.assertEqual(kindskills.when(""), "")
        long = kindskills.when("X. Use when " + "word " * 500 + ".")
        self.assertLessEqual(len(long), kindskills.WHEN_MAX + 4)
        self.assertTrue(long.endswith(" ..."))


class ReasonsTests(KindSkillTests):
    def test_a_line_per_skill_with_when_it_is_used(self) -> None:
        text = kindskills.hint(self.root, "kb", reasons=True)
        self.assertIn("- generic-kb-sample: Learn a sample. Use when a knowledge base task has a sample to learn", text)
        self.assertIn(kindskills.SKILLS_DIR, text)
        self.assertNotIn("generic-fix-sample", text)
        self.assertEqual(kindskills.hint(self.root, "qa", reasons=True), "")

