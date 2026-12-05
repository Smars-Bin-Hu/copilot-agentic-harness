"""One-click skills (1.6.61): the server makes the message, from a skill of this copy and one line of words."""

from __future__ import annotations

import time
import unittest

import support

from modules.task import kbview, skillsend
from modules.task.common import CommandError


class MessageTests(unittest.TestCase):
    def make(self, **data: object) -> str:
        return skillsend.message(support.REPO, data)

    def test_the_slash_stays_first_and_zh_goes_last(self) -> None:
        self.assertEqual(self.make(skill="harness-rookie-wondering", words="how does the gate work", lang="zh"), "/harness-rookie-wondering how does the gate work [ZH]")
        self.assertEqual(self.make(skill="harness-rookie-quick-start"), "/harness-rookie-quick-start")

    def test_a_tab_or_a_line_break_of_a_paste_is_a_space_so_the_words_stay_one_line(self) -> None:
        self.assertEqual(self.make(skill="harness-rookie-wondering", words="a\tb\r\nc\n"), "/harness-rookie-wondering a b c")

    def test_what_is_refused(self) -> None:
        for data in ({"skill": "no-such-skill"}, {"skill": "../../etc"}, {"skill": "harness-rookie-wondering", "words": "a\x07b"}, {"skill": "harness-rookie-wondering", "words": "x" * 2001}, {"skill": "harness-rookie-wondering", "lang": "fr"}):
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
        on_disk = sorted(path.parent.name for path in (support.REPO / ".github" / "skills").glob("*/SKILL.md"))
        self.assertEqual(sorted(found), on_disk)
        self.assertTrue(found["harness-agent-performance-review"]["person"])  # disable-model-invocation: true
        self.assertFalse(found["harness-my-task"]["person"])
        for item in found.values():
            self.assertLessEqual(len(item["about"]), skillsend.MENU_ABOUT + 3, item["name"])
            self.assertNotIn("\n", item["about"])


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
