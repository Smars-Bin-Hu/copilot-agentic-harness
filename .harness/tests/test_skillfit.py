"""2.0: `skill fit` ranks the skills a task may use by the words of its REQ.md, PLAN.md and TODO.md. It reads only."""

from __future__ import annotations

import json
import time
from typing import Any, Dict

import support  # noqa: F401  (puts the engine on sys.path)
from support import use_packs
from taskcase import TASK, TaskCase

from core import skillcatalog, skillfit, skillrank

SKILL = """---
name: {name}
description: '{description}'
type: unit
specificTo: generic
---

# {name}

## When to Use This Skill

- {body}
"""

STEPS = (
    "# TODO\n\n"
    "## Skills for this task\n\n- <skill name>: <when in this task to use it>\n\n## Steps\n\n"
    "- [ ] Check why the orders load failed and fix the load script\n"
    "- [ ] Write the test notes for the new column\n"
    "- [ ] Rewrite the sql style of the load script\n"
    "- [x] Done step about the orders load\n"
)


class StepsCase(TaskCase):
    def setUp(self) -> None:
        super().setUp()
        self.kb = self.root / "knowledge-base"
        self.skill(self.kb / "company" / "skills", "acme-orders-load", "Find why an orders load failed and fix it. Use when an orders load job fails.", body="LOAD-BODY")
        self.skill(self.kb / "company" / "skills", "acme-test-notes", "Write test notes for a changed column. Use when a change needs test notes.", body="NOTES-BODY")
        self.skill(self.kb / "company" / "skills", "acme-sql-style", "The sql style of the company. Use when sql scripts are written or rewritten.", body="STYLE-BODY")
        self.skill(self.kb / "company" / "skills", "acme-order-check", "检查订单加载失败的原因。订单加载失败时使用。", body="ZH-BODY")
        self.skill(self.repo_b / ".github" / "skills", "shop-style", "The style of this repository: sql scripts of the load. Outside words.", body="OUTSIDE-BODY")
        self.new()

    def skill(self, base: Any, name: str, description: str, body: str = "x") -> Any:
        folder = base / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "SKILL.md").write_text(SKILL.format(name=name, description=description, body=body), encoding="utf-8")
        return folder

    def todo(self, text: str = STEPS) -> None:
        (self.task / "TODO.md").write_text(text, encoding="utf-8")

    def fit(self) -> Dict[str, Any]:
        completed = self.cli("skill", "fit", "--task", "job1")
        self.assertEqual(completed.returncode, 0, completed.stderr + completed.stdout)
        return json.loads(completed.stdout)

    def rows(self) -> Dict[str, Dict[str, Any]]:
        return {row["name"]: row for row in self.fit()["fit"]}


class CommandTests(StepsCase):
    def test_the_skills_are_ranked_by_the_words_of_the_task_and_each_names_its_best_steps(self) -> None:
        self.todo()
        found = self.fit()
        names = [row["name"] for row in found["fit"]]
        self.assertEqual(names[0], "acme-orders-load")
        self.assertIn("acme-test-notes", names)
        first = found["fit"][0]
        self.assertIn("orders load", first["description"])
        self.assertGreater(first["score"], 0)
        self.assertEqual(first["steps"][0]["n"], 1)
        self.assertTrue(first["steps"][0]["text"].startswith("Check why the orders load"))
        self.assertLessEqual(len(first["steps"]), 2)
        self.assertLessEqual(max(len(item["text"]) for row in found["fit"] for item in row["steps"]), 60)
        self.assertEqual({row["name"]: [item["n"] for item in row["steps"]] for row in found["fit"]}["acme-test-notes"][0], 2)
        self.assertEqual(found["skills_in_reach"], 4)

    def test_req_and_plan_count_too(self) -> None:
        self.todo("# TODO\n\n- [ ] Do the work\n")
        self.assertNotIn("acme-sql-style", self.rows())
        self.write_plan("# Plan\n\nRewrite the sql scripts in the company sql style.\n")
        self.assertIn("acme-sql-style", self.rows())

    def test_at_most_twelve_are_listed(self) -> None:
        for number in range(30):
            self.skill(self.kb / "company" / "skills", f"acme-bulk-{number:02d}", "Bulk orders load work. Use when an orders load needs bulk work.")
        self.todo()
        self.assertEqual(len(self.fit()["fit"]), 12)

    def test_chinese_task_text_finds_a_chinese_skill(self) -> None:
        self.todo("# TODO\n\n- [ ] 检查订单加载失败的原因\n")
        self.assertEqual(self.fit()["fit"][0]["name"], "acme-order-check")

    def test_a_skill_of_a_repository_the_task_has_not_fetched_is_not_in_reach_and_one_it_has_is_without_description(self) -> None:
        self.todo("# TODO\n\n- [ ] Rewrite the sql scripts of the load\n")
        self.assertNotIn("shop-style", self.rows())
        self.ready()
        self.fetch("repo_b/src/a.sql")
        rows = self.rows()
        self.assertIn("shop-style", rows)
        self.assertEqual((rows["shop-style"]["taken_in"], rows["shop-style"]["description"]), (False, ""), "text from outside is not shown")
        self.assertTrue(rows["acme-sql-style"]["taken_in"])

    def test_a_task_with_nothing_to_match_lists_nothing(self) -> None:
        self.todo("# TODO\n\n")
        self.assertEqual(self.fit()["fit"], [])

    def test_a_long_plan_is_read_to_its_cap_only(self) -> None:
        self.write_plan("filler " * 30000 + "\nthe orders load\n")
        self.todo("# TODO\n\n")
        self.assertNotIn("acme-orders-load", self.rows())

    def test_it_stays_fast_with_two_hundred_skills(self) -> None:
        for number in range(200):
            self.skill(self.kb / "company" / "skills", f"acme-bulk-{number:03d}", f"Bulk {number} thing. Use when a dev task needs bulk {number} work with tables.")
        self.todo("# TODO\n\n" + "".join(f"- [ ] Step {n} about bulk {n * 7} work with tables\n" for n in range(40)))
        data = self.data()
        best = 1.0
        for _ in range(5):
            began = time.perf_counter()
            found = skillfit.report(self.root, TASK, data)
            best = min(best, time.perf_counter() - began)
        self.assertGreater(found["skills_in_reach"], 200)
        print(f"\nskill fit, 40 steps, 200+ skills, best of 5: {best * 1000:.1f} ms")
        self.assertLess(best, 1.0)


class RankTests(StepsCase):
    def test_the_shared_scorer_is_the_one_the_take_in_uses(self) -> None:
        from core import skillintake

        pool = skillrank.Pool([item for item in skillcatalog.entries(self.root) if item["taken_in"]])
        text = "orders load failed sql"
        by_pool = [item["name"] for item, score, _shared in pool.scores(pool.seen_in(text)) if score > 0]
        self.assertIn("acme-orders-load", by_pool)
        found, _more = skillintake.rank(self.root, None, "", text)
        self.assertEqual(found[0]["name"], sorted(((i["name"], s) for i, s, _w in pool.scores(pool.seen_in("\n" + text))), key=lambda pair: -pair[1])[0][0])

    def test_words(self) -> None:
        self.assertEqual(skillrank.words("The orders loads, 订单加载", 50), ["order", "loads", "订单", "单加", "加载"])
        self.assertEqual(len(skillrank.words("word " * 100, 10)), 10)


NIGHTLY = "# TODO\n\n- [ ] Run the nightly batch job and check its result\n- [ ] Write the test notes for the new column\n"
LISTED = {"orders-dev": {"type": "sqlserver", "env": "dev", "host": "localhost", "port": "14332", "auth": "sql", "label": "Orders, DEV", "about": "Sales orders, development"}}


class SystemTests(StepsCase):
    """At planning time the task has reached no system: the skills of the registered connections still count for `skill fit`, and for it alone."""

    def connect(self) -> None:
        use_packs(self.root, "sqlserver")
        (self.root / ".harness" / "policies" / "connections.company.json").write_text(json.dumps({"connections": LISTED}), encoding="utf-8")

    def test_a_skill_of_a_registered_connection_is_listed_with_its_system_and_ranked_by_words(self) -> None:
        self.connect()
        self.todo(NIGHTLY)
        rows = self.rows()
        self.assertIn("sqlserver-jobs", rows)
        self.assertEqual(rows["sqlserver-jobs"]["system"], "sqlserver")
        self.assertEqual(rows["sqlserver-jobs"]["steps"][0]["n"], 1)
        self.assertNotIn("system", rows["acme-test-notes"], "a skill with no system has no mark")

    def test_without_a_connection_the_skill_is_not_listed(self) -> None:
        use_packs(self.root, "sqlserver")
        self.todo(NIGHTLY)
        self.assertNotIn("sqlserver-jobs", self.rows())

    def test_a_connection_list_that_cannot_be_read_still_answers(self) -> None:
        self.connect()
        (self.root / ".harness" / "policies" / "connections.company.json").write_text("{ not json", encoding="utf-8")
        self.todo(NIGHTLY)
        self.assertIn("acme-test-notes", self.rows())

    def test_the_facts_every_other_caller_reads_stay_as_they_were(self) -> None:
        self.connect()
        self.todo(NIGHTLY)
        self.assertEqual(skillcatalog.facts(self.root, self.data())["systems"], [])
        self.assertEqual(skillfit.reachable_systems(self.root, self.data()), ["sqlserver"])


class TemplateTests(StepsCase):
    def test_the_pointer_line_of_the_template_is_dropped_from_the_ranking_and_is_no_step(self) -> None:
        from core import autorunfiles

        lines = skillfit.template_lines(self.root)
        pointer = [line for line in lines if "harness skill fit" in line]
        self.assertEqual(len(pointer), 2, "one for each language")
        self.skill(self.kb / "company" / "skills", "acme-pointer", "Run candidates lists. Update changes steps. Use when never.")
        self.write_plan("\n".join(pointer))
        self.todo("# TODO\n\n")
        self.assertNotIn("acme-pointer", self.rows())
        self.write_plan("Run candidates lists. Update changes steps.")
        self.assertIn("acme-pointer", self.rows())
        template = (self.root / ".harness" / "contracts" / "templates" / "task" / "en" / "TODO.md").read_text(encoding="utf-8")
        self.todo(template)
        self.assertEqual(autorunfiles.steps_of(self.root, TASK), [])
