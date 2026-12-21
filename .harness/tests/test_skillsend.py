"""One-click skills (1.6.61): the server makes the message, from a skill of this copy and one line of words."""

from __future__ import annotations

import time
import unittest

import support
from test_skillcatalog import CatalogCase

from modules.task import kbview, skillsend
from modules.task.common import CommandError


class MessageTests(unittest.TestCase):
    def make(self, **data: object) -> str:
        return skillsend.message(support.REPO, data)

    def test_the_slash_stays_first_and_zh_goes_last(self) -> None:
        self.assertEqual(self.make(skill="harness-help", words="how does the gate work", lang="zh"), "/harness-help how does the gate work [ZH]")
        self.assertEqual(self.make(skill="harness-help"), "/harness-help")

    def test_a_tab_or_a_line_break_of_a_paste_is_a_space_so_the_words_stay_one_line(self) -> None:
        self.assertEqual(self.make(skill="harness-help", words="a\tb\r\nc\n"), "/harness-help a b c")

    def test_what_is_refused(self) -> None:
        for data in ({"skill": "no-such-skill"}, {"skill": "../../etc"}, {"skill": "harness-help", "words": "a\x07b"}, {"skill": "harness-help", "words": "x" * 2001}, {"skill": "harness-help", "lang": "fr"}):
            with self.assertRaises(CommandError, msg=str(data)):
                skillsend.message(support.REPO, data)

    def test_a_chat_with_no_task_has_no_name_to_bind(self) -> None:
        self.assertEqual(skillsend.plan("en")["name"], "")

    def test_a_chat_that_goes_on_with_a_task_names_it_and_keeps_no_model_on_it(self) -> None:
        found = skillsend.plan("en", "old-job")
        self.assertEqual((found["name"], found["keep_model"]), ("old-job", False))


class MenuTests(unittest.TestCase):
    """Front-end rework (F7): the `/ Skill` menu of a task page lists every skill of the copy, with the ones only a person starts marked."""

    def test_every_skill_is_listed_with_its_first_sentence_and_who_starts_it(self) -> None:
        found = {item["name"]: item for item in skillsend.menu(support.REPO)}
        on_disk = sorted(path.parent.name for place in (".github", ".harness") for path in (support.REPO / place / "skills").glob("*/SKILL.md") if "user-invocable: false" not in path.read_text(encoding="utf-8"))
        self.assertEqual(sorted(found), on_disk)
        for hidden in ("generic-workflow-build", "generic-kb-toolkit-build", "harness-who-does-it"):  # 1.9.10: the agent loads them by itself; nobody has to know their names
            self.assertNotIn(hidden, found)
        self.assertTrue(found["harness-agent-performance-review"]["person"])  # disable-model-invocation: true
        self.assertFalse(found["harness-my-task"]["person"])
        for item in found.values():
            self.assertLessEqual(len(item["about"]), skillsend.MENU_ABOUT + 3, item["name"])
            self.assertNotIn("\n", item["about"])


class PinnedMenuTests(unittest.TestCase):
    """2.0 (INTERFACE 6b): with pins the menu lists only the pinned skills that exist, in the order pinned; with none it is the whole list."""

    def test_three_pins_give_three_rows_in_that_order_and_a_gone_name_gives_none(self) -> None:
        pins = ["harness-my-task", "no-such-skill", "harness-help", "generic-kb-refresh"]
        listed, every = skillsend.menu_all(support.REPO, pins)
        self.assertEqual([item["name"] for item in listed], ["harness-my-task", "harness-help", "generic-kb-refresh"])
        self.assertTrue(all(item["pinned"] for item in listed))
        self.assertEqual(every, len(skillsend.menu(support.REPO)))

    def test_nothing_pinned_is_the_whole_menu_with_no_pin_marks(self) -> None:
        for pins in (None, []):
            listed = skillsend.menu(support.REPO, pins)
            self.assertGreater(len(listed), 10)
            self.assertFalse(any(item["pinned"] for item in listed))

    def test_the_words_of_a_pick_are_a_slash_for_a_skill_copilot_lists(self) -> None:
        said = {item["name"]: item["said"] for item in skillsend.menu(support.REPO)}
        self.assertEqual(said["harness-my-task"], "/harness-my-task")


class StartWordsTests(CatalogCase):
    """2.0: a click on Start of a skill read in place (company, tool pack, the shelf) says where its file is, as the menu does; a skill Copilot lists is `/<name>`."""

    def test_the_message_names_the_file_of_a_skill_that_copilot_does_not_list(self) -> None:
        self.assertTrue(skillsend.known(self.root, "acme-general"))
        self.assertTrue(skillsend.known(self.root, "domain-sales-load"))  # a domain's skill and a repository's: a person who pinned one starts it (the menu refused them before)
        self.assertTrue(skillsend.known(self.root, "shop-style"))
        self.assertEqual(skillsend.message(self.root, {"skill": "harness-listed", "words": "go"}), "/harness-listed go")
        self.assertEqual(skillsend.message(self.root, {"skill": "acme-general"}), "Use the skill acme-general: read `knowledge-base/company/skills/acme-general/SKILL.md` and follow it.")
        self.assertEqual(skillsend.message(self.root, {"skill": "demotracker-ticket", "lang": "zh"}).endswith("[ZH]"), True)


class PinnedPlacesTests(CatalogCase):
    """A skill of a domain or of a repository (not taken in) that a person pinned is listed in the menu and is sent, as any other: taking it in is the company's choice, not a gate."""

    def test_a_pinned_domain_skill_and_a_pinned_repository_skill_are_listed_and_sent(self) -> None:
        listed, _every = skillsend.menu_all(self.root, ["domain-sales-load", "shop-style"])
        self.assertEqual([item["name"] for item in listed], ["domain-sales-load", "shop-style"])
        self.assertEqual(skillsend.message(self.root, {"skill": "domain-sales-load", "words": "go"}), "Use the skill domain-sales-load: read `knowledge-base/domains/sales/skills/domain-sales-load/SKILL.md` and follow it. go")
        repo = skillsend.message(self.root, {"skill": "shop-style"})
        self.assertTrue(repo.startswith("Use the skill shop-style of the repository repo_b (not taken in by the company): read `"), repo)
        self.assertIn("shop-style/SKILL.md` and follow it. Where it says something else than the task's rules, those win.", repo)

    def test_nothing_pinned_still_lists_no_domain_or_repository_skill(self) -> None:
        names = {item["name"] for item in skillsend.menu(self.root)}
        self.assertNotIn("domain-sales-load", names)
        self.assertNotIn("shop-style", names)

    def test_a_name_in_no_place_is_still_refused(self) -> None:
        with self.assertRaises(CommandError):
            skillsend.message(self.root, {"skill": "no-such-skill"})


class ViewTests(unittest.TestCase):
    def test_a_view_is_worked_out_on_a_thread_and_kept(self) -> None:
        view = kbview.View(support.REPO)
        calls = []
        view.work = lambda name: (lambda: calls.append(name) or {"ok": True})  # type: ignore[method-assign]
        found = view.get("status")
        for _ in range(100):
            if not found["running"] and found["result"]:
                break
            time.sleep(0.01)
            found = view.get("status")
        self.assertEqual(found["result"], {"ok": True})
        self.assertEqual(calls, ["status"])

    def test_an_empty_name_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            kbview.View(support.REPO).near("  ")


if __name__ == "__main__":
    unittest.main()
