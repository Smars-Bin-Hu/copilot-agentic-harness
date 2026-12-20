"""The report turn of the super agent (`Brain.report`), the briefs of a typed request that names many tasks, the TODO lines of a brief, and the route."""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any, List
from unittest import mock

import support  # noqa: F401 - puts the engine on the path
from modules.task import superbrain, superbrief, superhome, superview
from test_boardserve import ServeCase
from test_superbrain import BrainCase
from test_superview import result, row

SHIPPED = Path(__file__).resolve().parents[2] / ".harness" / "contracts" / "templates" / "super" / "en" / "skills" / "report" / "SKILL.md"
SKILL_MARK = "Most urgent first"


def board(count: int) -> Any:
    """`count` open tasks `t00`, `t01`, ...; the odd ones wait, the later the longer."""
    return result(*[row(f"t{index:02d}", "plan" if index % 2 else "", 60 * index) for index in range(count)])


class ReportCase(BrainCase):
    def setUp(self) -> None:
        super().setUp()
        target = self.root / ".harness" / "contracts" / "templates" / "super" / "en" / "skills" / "report" / "SKILL.md"
        target.parent.mkdir(parents=True)
        target.write_text(SHIPPED.read_text(encoding="utf-8"), encoding="utf-8")

    def briefed(self, text: str) -> List[str]:
        return [line[len("Brief of "):-1] for line in text.splitlines() if line.startswith("Brief of ")]

    def last(self) -> str:
        return self.link.sent[-1]["text"]


class ReportTurnTests(ReportCase):
    def test_a_report_of_five_tasks_has_five_briefs_the_skill_and_the_request_in_one_turn(self) -> None:
        self.rows = board(5)
        self.assertEqual(self.brain.report(), {"ok": True})
        self.assertEqual(len(self.link.sent), 1)
        text = self.last()
        self.assertTrue(text.startswith(superbrain.MARKER + "\n"))
        self.assertEqual(len(self.briefed(text)), 5)
        self.assertIn(superbrain.REPORT_HOW + "\n# Report", text)
        self.assertIn(SKILL_MARK, text)
        self.assertTrue(text.endswith(superbrain.REPORT_ASK + self.brain.lang_line()))  # E1: the same reply-language line as the advice
        self.assertTrue(text.endswith(superbrain.LANG_LINES["zh"]) or text.endswith(superbrain.LANG_LINES["en"]))
        self.assertLess(text.index("Open tasks: 5"), text.index("Brief of "))
        self.assertLess(text.rindex("Brief of "), text.index(superbrain.REPORT_HOW))
        self.assertLess(text.index(superbrain.REPORT_HOW), text.index(superbrain.REPORT_ASK))
        self.assertNotIn("more open task", text)
        exchange = self.brain.load()["exchanges"][0]
        self.assertEqual((exchange["kind"], exchange["you"]), ("report", superbrain.REPORT_SHOWN))

    def test_eleven_tasks_give_eight_briefs_longest_waiting_first_and_the_more_line_and_key(self) -> None:
        self.rows = board(11)
        self.assertEqual(self.brain.report(), {"ok": True})
        text = self.last()
        waiting = [str(item["task"]) for item in superview.build(self.rows)["items"]]
        order = self.briefed(text)
        self.assertEqual(len(order), superbrain.REPORT_BRIEFS)
        self.assertEqual(order[:len(waiting)], waiting)  # the waiting ones, longest first
        self.assertEqual(waiting[0], "t09")
        self.assertEqual(order[len(waiting):], ["t00", "t02", "t04"])  # then the rest in board order
        self.assertIn("3 more open tasks have no brief.", text)
        self.link.finish("Report.")
        agent = [item for item in self.brain.talk()["messages"] if item["role"] == "agent"][0]
        self.assertEqual(agent["more"], 3)

    def test_eight_or_fewer_have_no_line_and_no_key(self) -> None:
        self.rows = board(8)
        self.brain.report()
        self.assertNotIn("more open task", self.last())
        self.link.finish("Report.")
        agent = [item for item in self.brain.talk()["messages"] if item["role"] == "agent"][0]
        self.assertNotIn("more", agent)

    def test_one_task_over_says_it_in_the_singular(self) -> None:
        self.rows = board(9)
        self.brain.report()
        self.assertIn("1 more open task has no brief.", self.last())

    def test_names_give_only_those_in_that_order_and_unknown_or_closed_are_dropped(self) -> None:
        self.rows = result(row("t00"), row("t01", "plan", 5), row("t02"), row("gone", status="closed"))
        self.assertEqual(self.brain.report(["t02", "nope", "gone", "t00"]), {"ok": True})
        text = self.last()
        self.assertEqual(self.briefed(text), ["t02", "t00"])
        self.assertNotIn("more open task", text)
        self.assertEqual(self.brain.load()["exchanges"][0]["you"], superbrain.REPORT_SHOWN + ": t02, nope, gone, t00")

    def test_all_names_unknown_is_empty_and_nothing_is_sent(self) -> None:
        self.rows = board(3)
        self.assertEqual(self.brain.report(["nope", "gone"]), {"ok": False, "why": "empty"})
        self.assertEqual(self.link.sent, [])
        self.assertEqual(self.brain.load()["exchanges"], [])

    def test_the_homes_skill_wins_and_a_change_is_used_by_the_next_report(self) -> None:
        self.rows = board(2)
        self.assertTrue(superhome.write_text(self.root, "skills/report/SKILL.md", "# Mine\nfirst words\n").ok)
        self.brain.report()
        self.assertIn("first words", self.last())
        self.assertNotIn(SKILL_MARK, self.last())
        self.link.finish("Done.")
        self.assertTrue(superhome.write_text(self.root, "skills/report/SKILL.md", "# Mine\nsecond words\n").ok)
        self.brain.report()
        self.assertIn("second words", self.last())
        self.assertNotIn("first words", self.last())

    def test_a_home_file_over_the_limit_gives_the_shipped_text(self) -> None:
        self.rows = board(2)
        target = self.root / ".workspace" / "super" / "skills" / "report" / "SKILL.md"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"x" * (superhome.limit_of("skills/report/SKILL.md") + 1))
        self.brain.report()
        self.assertIn(SKILL_MARK, self.last())

    def test_the_skill_is_cut_to_the_limit(self) -> None:
        self.rows = board(1)
        self.assertTrue(superhome.write_text(self.root, "skills/report/SKILL.md", "y" * 5000).ok)
        self.brain.report()
        text = self.last()
        part = text[text.index(superbrain.REPORT_HOW):text.index(superbrain.REPORT_ASK)]
        self.assertEqual(max(len(run) for run in re.findall("y+", part)), superbrain.REPORT_SKILL_CHARS)  # the skill's own run of y: the stable block between the marks has words with a y in them (step 17)

    def test_a_report_while_a_turn_runs_is_busy_and_is_not_queued(self) -> None:
        self.rows = board(3)
        self.assertEqual(self.brain.ask("hello"), {"ok": True})
        self.assertEqual(self.brain.report(), {"ok": False, "why": "busy"})
        rec = self.brain.load()
        self.assertEqual((len(self.link.sent), rec["queued"], len(rec["exchanges"])), (1, [], 1))

    def test_a_proposal_in_the_answer_of_a_report_is_never_carried_out(self) -> None:
        self.rows = board(3)
        run = mock.Mock(return_value=[])
        brain = superbrain.Brain(self.root, self.link, lambda: self.rows, now=lambda: self.when, run=run, threaded=False)
        self.assertEqual(brain.report(), {"ok": True})
        self.link.finish('Done.\n```harness-do\n{"do": "approve", "task": "t01"}\n```')
        brain.talk()
        self.assertFalse(brain.load()["exchanges"][0].get("act"))
        self.assertFalse(brain.tick())
        run.assert_not_called()


class TypedBriefTests(ReportCase):
    def test_five_named_tasks_carry_five_briefs(self) -> None:
        self.rows = board(11)
        self.brain.ask("check t01 t02 t03 t04 t05")
        self.assertEqual(self.briefed(self.last()), ["t01", "t02", "t03", "t04", "t05"])

    def test_the_word_all_adds_no_brief(self) -> None:
        """B3: code does not read "all" from the words. The turn carries the briefs of the named tasks and of the top waiting one; the agent has the digest of every task."""
        self.rows = board(11)
        self.brain.ask("how are all of them?")
        self.assertEqual(self.briefed(self.last()), ["t09"])

    def test_all_with_a_name_carries_the_named_one(self) -> None:
        self.rows = board(11)
        self.brain.ask("all, and t06 first")
        self.assertEqual(self.briefed(self.last()), ["t06", "t09"])

    def test_two_named_carry_what_they_carried_before(self) -> None:
        self.rows = board(11)
        self.brain.ask("check t02 t04")
        self.assertEqual(self.briefed(self.last()), ["t02", "t04", "t09"])  # the named ones, then the top waiting one

    def test_chosen_gives_the_top_waiting_one_the_last_place(self) -> None:
        rows = board(11)["rows"]
        self.assertEqual([one["task"] for one in superbrief.chosen("t01 t02 t03", rows, "t09")], ["t01", "t02", "t09"])  # as before: the top waiting one takes the last place
        self.assertEqual([one["task"] for one in superbrief.chosen("t01 t02", rows, "t09")], ["t01", "t02", "t09"])


class TodoLinesTests(ReportCase):
    def task(self, name: str, todo: Any = None) -> Any:
        folder = self.root / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "TASK.md").write_text("- **Status**: in progress\n", encoding="utf-8")
        if todo is not None:
            (folder / "TODO.md").write_text(todo, encoding="utf-8")
        return row(name)

    def test_the_count_and_the_next_step(self) -> None:
        todo = "# TODO: x\n\n- [x] one\n- [x] two\n- [X] three\n- [ ] load the orders table <- now\n- [?] pick the schema\n"
        text = superbrief.brief(self.root, self.task("orders-nightly-load", todo))
        self.assertIn("todo: 3/5 steps done", text)
        self.assertIn("todo next: load the orders table <- now", text)

    def test_a_question_step_is_not_done_and_is_said(self) -> None:
        text = superbrief.brief(self.root, self.task("orders-nightly-load", "- [x] a\n- [?] which schema\n- [ ] later\n"))
        self.assertIn("todo: 1/3 steps done", text)
        self.assertIn("todo next (open question): which schema", text)

    def test_all_done_has_the_count_only(self) -> None:
        text = superbrief.brief(self.root, self.task("orders-nightly-load", "- [x] a\n- [x] b\n"))
        self.assertIn("todo: 2/2 steps done", text)
        self.assertNotIn("todo next", text)

    def test_no_file_or_no_checkbox_has_neither_line(self) -> None:
        self.assertNotIn("todo", superbrief.brief(self.root, self.task("no-todo")))
        self.assertNotIn("todo", superbrief.brief(self.root, self.task("no-boxes", "# TODO\n\njust words\n- [ ] <step 1>\n")))

    def test_the_next_step_is_cut(self) -> None:
        text = superbrief.brief(self.root, self.task("orders-nightly-load", "- [ ] " + "w" * 400 + "\n"))
        line = [one for one in text.splitlines() if one.startswith("todo next")][0]
        self.assertLessEqual(len(line), len("todo next: ") + superbrief.NEXT_CHARS)

    def test_a_big_todo_is_bounded_in_size_and_time(self) -> None:
        todo = "".join(f"- [{'x' if index % 2 else ' '}] step {index} " + "z" * 60 + "\n" for index in range(3000))
        self.assertGreater(len(todo), 200_000)
        row_ = self.task("orders-nightly-load", todo)
        (self.root / "orders-nightly-load" / "LOG.md").write_text("<!-- New entries go here -->\n## entry\n" + "long " * 200, encoding="utf-8")
        begun = time.time()
        text = superbrief.brief(self.root, row_)
        self.assertLess(time.time() - begun, 2.0)
        self.assertLessEqual(len(text), superbrief.BRIEF_CHARS)
        self.assertIn("todo: ", text)
        self.assertIn("todo next: ", text)  # the TODO lines stay when the older parts are cut

    def test_the_brief_with_a_long_log_keeps_the_todo_lines(self) -> None:
        row_ = self.task("orders-nightly-load", "- [ ] go\n")
        (self.root / "orders-nightly-load" / "LOG.md").write_text("<!-- New entries go here -->\n## e\n" + "x " * 600, encoding="utf-8")
        text = superbrief.brief(self.root, row_)
        self.assertLessEqual(len(text), superbrief.BRIEF_CHARS)
        self.assertTrue(text.endswith("todo: 0/1 steps done\ntodo next: go"))


class RouteTests(ServeCase):
    def test_report_reaches_the_brain_with_its_names(self) -> None:
        cookie = self.pair()
        with mock.patch.object(superbrain.Brain, "report", return_value={"ok": True}) as spy:
            self.assertEqual(self.request("POST", "/api/super/ask", {"kind": "report", "tasks": ["a", "b"]}, cookie=cookie)[1]["ok"], True)
            self.assertEqual(self.request("POST", "/api/super/ask", {"kind": "report"}, cookie=cookie)[1]["ok"], True)
            self.assertEqual(self.request("POST", "/api/super/ask", {"kind": "report", "tasks": [1, "b"]}, cookie=cookie)[1]["ok"], True)
            self.assertEqual(self.request("POST", "/api/super/ask", {"kind": "report", "tasks": "a"}, cookie=cookie)[1]["ok"], True)
            self.assertEqual(self.request("POST", "/api/super/ask", {"kind": "report", "tasks": ["x"] * 9}, cookie=cookie)[1]["ok"], True)
            self.assertEqual(self.request("POST", "/api/super/ask", {"kind": "report"})[0], 403)  # no cookie
        self.assertEqual([call[0] for call in spy.call_args_list], [(["a", "b"],), (None,), (None,), (None,), (None,)])


if __name__ == "__main__":
    import unittest

    unittest.main()
