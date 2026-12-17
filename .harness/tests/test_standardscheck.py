"""Code standards before the promote (2026-12-17): the dry run gives no plan, and no check opens, without a verdict for every rule of the company in STANDARDS-CHECK.md, not older than the code.

The case it comes from: a task added `.sql` files and did not register them in the database project, a file the task never touched. It was found in the next environment.
"""

from __future__ import annotations

import json
import os
import time
import unittest
from typing import Any

import support  # noqa: F401  (puts the engine on sys.path)
from core import messages, standards
from modules.task import standardscheck, tasksnap
from support import GIT
from taskcase import PLAN, TASK
from test_completion import FAIL_CODE, SKIPPED, DryRunCase
from test_standards import write
from test_taskreview import PASS

RULES = """## SQL

### R1 Lower snake case
- **Applies to**: `*.sql`
- **Rule**: names are lower_snake_case.

### R7 A new .sql file is in the database project
- **Applies to**: `**/*.sql`
- **Rule**: a new or renamed `.sql` file has a `<Build Include>` line in its `.sqlproj`.
- **Check**: read
- **Severity**: must
"""
TITLES = ["R1 Lower snake case", "R7 A new .sql file is in the database project"]
HEAD = "# Code standards check\n\n| Rule | Result | Evidence |\n| --- | --- | --- |\n"
R1 = "| R1 | pass | DEV/repo_b/src/a.sql:1 |\n"
R7 = "| R7 | pass | repo_b/db.sqlproj:12 |\n"


class VerdictTests(unittest.TestCase):
    def found(self, rows: str, titles: Any = None) -> Any:
        return standards.verdicts(HEAD + rows, titles or TITLES)

    def test_a_row_names_its_rule_by_the_id_or_the_whole_title(self) -> None:
        for name in ("R1", "**R1**", "`r1`", "R1 Lower snake case", "R1: lower case", "[R1](x.md)"):
            with self.subTest(name):
                self.assertEqual(self.found(f"| {name} | pass | a.sql:1 |\n"), {TITLES[0]: "pass"})
        self.assertEqual(self.found("| R10 | pass | a.sql:1 |\n"), {})

    def test_the_three_results_in_both_languages(self) -> None:
        for word, result in (("pass", "pass"), ("**Pass**", "pass"), ("通过", "pass"), ("FAIL", "fail"), ("fail (left)", "fail"), ("不通过", "fail"), ("未通过", "fail"),
                             ("not applicable", "n/a"), ("N/A", "n/a"), ("不适用", "n/a")):
            with self.subTest(word):
                self.assertEqual(self.found(f"| R1 | {word} | a.sql:1 |\n"), {TITLES[0]: result})

    def test_what_cannot_be_read_is_no_verdict(self) -> None:
        for row in ("| R1 | | a.sql:1 |\n", "| R1 | looks good | a.sql:1 |\n", "| R1 | pass / fail / not applicable | a.sql:1 |\n", "| R1 | pass | |\n", "| R1 | pass | - |\n", "| R1 | pass |\n", "R1 pass a.sql:1\n",
                    "```\n" + R1 + "```\n", R1 + "| R1 | ? | a.sql:9 |\n"):
            with self.subTest(row):
                self.assertEqual(self.found(row), {})

    def test_one_fail_among_the_rows_of_a_rule_is_a_fail(self) -> None:
        self.assertEqual(self.found(R1 + "| R1 | fail | b.sql:3 |\n" + R1), {TITLES[0]: "fail"})
        self.assertEqual(self.found("| R1 | n/a | no table here |\n" + R1), {TITLES[0]: "pass"})

    def test_an_id_two_rules_share_needs_the_whole_title(self) -> None:
        titles = ["R1 Names", "R1 Tabs", "No trailing space"]
        self.assertEqual(self.found(R1, titles), {})
        self.assertEqual(self.found("| R1 Tabs | pass | a.py:1 |\n| no trailing  space | pass | a.py:2 |\n", titles), {"R1 Tabs": "pass", "No trailing space": "pass"})

    def test_another_table_that_names_the_rules_is_not_read(self) -> None:
        findings = "\n## Findings\n\n| Rule | File:line | What is wrong |\n| --- | --- | --- |\n| R1 | a.sql:3 | a capital letter |\n"
        self.assertEqual(self.found(R1 + R7 + findings), {title: "pass" for title in TITLES})
        self.assertEqual(self.found(findings), {})

    def test_a_bar_inside_a_cell(self) -> None:
        self.assertEqual(self.found("| R1 | pass | `a \\| b` in a.sql:1 |\n"), {TITLES[0]: "pass"})


@unittest.skipUnless(GIT, "git is not installed")
class GateCase(DryRunCase):
    def table(self, rows: str = R1 + R7, shift: float = 5) -> None:
        path = self.task / standardscheck.FILE
        path.write_text(HEAD + rows, encoding="utf-8")
        os.utime(path, (time.time() + shift, time.time() + shift))

    def ready(self, checks: int = 0, **options: Any) -> None:
        self.work(checks=checks, **options)
        write(self.root, RULES)

    def held(self) -> str:
        text = self.dry(ok=False)["stderr"]
        self.assertEqual((self.data()["promote"]["state"], self.rounds()), ("none", 0))
        return text


class DryRunTests(GateCase):
    def test_no_rules_nothing_changes(self) -> None:
        self.work(checks=0)
        self.assertTrue(self.dry()["dry_run"])

    def test_no_table_no_plan_and_the_refusal_names_the_skill(self) -> None:
        self.ready()
        text = self.held()
        self.assertIn("skill show generic-code-standards", text)
        self.assertIn(standardscheck.FILE, text)
        self.table()
        self.assertTrue(self.dry()["dry_run"])

    def test_a_rule_with_no_verdict_holds_it_and_is_named(self) -> None:
        self.ready()
        self.table(R1)
        text = self.held()
        self.assertIn(TITLES[1], text)
        self.assertNotIn(TITLES[0], text)

    def test_a_rule_added_later_is_missing_too(self) -> None:
        self.ready()
        self.table()
        write(self.root, RULES + "\n### R8 No tabs\n- **Applies to**: `*`\n- **Rule**: spaces only.\n")
        self.assertIn("R8 No tabs", self.held())

    def test_a_table_older_than_the_code_does_not_count(self) -> None:
        self.ready()
        self.table(shift=-600)
        self.assertIn("DEV/repo_b/src/a.sql", self.held())

    def test_a_file_only_fetched_does_not_make_it_old(self) -> None:
        self.ready()
        self.table()
        self.fetch("repo_b/src/b.sql")
        later = time.time() + 60
        os.utime(self.task / "DEV" / "repo_b" / "src" / "b.sql", (later, later))
        self.assertTrue(self.dry()["dry_run"])

    def test_a_file_deleted_after_the_table_makes_it_old(self) -> None:
        self.ready()
        self.fetch("repo_b/src/b.sql")
        self.table(shift=-1)
        os.utime(self.task / "DEV" / "repo_b" / "src" / "a.sql", (time.time() - 600, time.time() - 600))
        self.run_cli("task", "delete", "repo_b/src/b.sql")
        self.assertIn("repo_b/src/b.sql", self.held())

    def test_a_rule_that_fails_goes_on_and_the_person_is_told(self) -> None:
        self.ready()
        self.table(R1 + "| R7 | fail | repo_b/db.sqlproj:1 has no line for a.sql |\n")
        found = self.dry()
        self.assertTrue(found["dry_run"])
        self.assertIn(TITLES[1], found["next"])
        self.assertNotIn(TITLES[0], found["next"])

    def test_a_very_big_file_is_read_up_to_a_limit(self) -> None:
        self.ready()
        self.table("x" * standards.READ_LIMIT + "\n" + R1 + R7)
        self.held()

    def test_a_running_autorun_is_held_too_and_told_to_use_a_worker(self) -> None:
        self.ready()
        path = self.task / ".task" / "task.json"
        data = self.data()
        data["autorun"] = {"state": "on"}
        path.write_text(json.dumps(data), encoding="utf-8")
        text = self.held()
        self.assertIn("TODO.md", text)
        self.table()
        self.assertTrue(self.dry()["dry_run"])


class WithChecksTests(GateCase):
    def test_the_standards_come_before_the_self_test_and_the_check(self) -> None:
        self.ready(checks=1, record=False)
        self.assertIn(standardscheck.FILE, self.held())
        self.table()
        self.assertIn("RUNS/DEV", self.held())
        self.self_test()
        self.assertEqual(self.dry()["round"], 1)

    def test_the_package_gives_the_reviewer_the_rules_and_the_table_as_a_claim(self) -> None:
        self.ready(checks=1)
        self.table()
        package = (self.root / self.dry()["package"]).read_text(encoding="utf-8")
        self.assertIn(messages.text("review.package.standards", file=standards.shown(self.root), count=2), package)
        self.assertIn(messages.text("review.package.standards.table", table=f"{TASK}/{standardscheck.FILE}"), package)

    def test_the_package_says_when_there_is_no_table_and_nothing_with_no_rules(self) -> None:
        self.work(PLAN + SKIPPED, checks=1)
        package = (self.root / self.dry()["package"]).read_text(encoding="utf-8")
        self.assertNotIn(standards.STANDARDS_FILE, package)
        self.answer(FAIL_CODE)
        write(self.root, RULES)
        self.dev("repo_b/src/a.sql", "select 1, 2, 3;\n")
        package = (self.root / self.run_cli("task", "review", "start")["package"]).read_text(encoding="utf-8")
        self.assertIn(messages.text("review.package.standards.none"), package)

    def test_a_table_written_again_does_not_undo_a_pass(self) -> None:
        self.ready(checks=1)
        self.table()
        self.dry()
        self.answer(PASS)
        self.table(R1 + R7 + "\nOne more line.\n")
        self.assertTrue(self.dry()["dry_run"])
        self.assertFalse(tasksnap.is_result(standardscheck.FILE))

    def test_a_delivery_before_the_promote_opens_no_check_without_the_table(self) -> None:
        self.ready(checks=1)
        words = ("task", "deliver", "--summary", "the column is added", "--todo-open", "the promote is next")
        found = self.run_cli(*words)
        self.assertTrue(found["delivered"])
        self.assertIn(standardscheck.FILE, found["next"])
        self.assertEqual(self.rounds(), 0)


if __name__ == "__main__":
    unittest.main()
