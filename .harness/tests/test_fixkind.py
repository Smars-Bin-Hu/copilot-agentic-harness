"""2026-12-14: the task kind `fix`, a small defect of something that exists (from an RCA, a test or the person's words).

It writes back like `dev` (plan, DEV/, diff, promote, Accept) but has no REQ.md and no requirement to confirm: its plan names the defect, and the plan approval is the person's look.
After its promote no test card is asked for: the retest is in the task that found the defect. A failed test puts a fix card with `--from`, and no second one while that card waits."""
from __future__ import annotations

import json
import re
import shlex
import unittest

import support  # noqa: F401 - the engine on sys.path
from core import messages, tasks
from modules.task import accept, intake, superact, taskboard, taskdesk, taskhtml, tasklife, taskparts, taskpropose, taskreopen, taskreview, taskstages, testrecord
from modules.task import task as task_ops
from taskcase import NAME, SESSION, TASK
from test_accept import AcceptCase
from test_tasklife import BASE, S1, S2, LifeCase

WEB = taskhtml.WEB


def web(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


def command_in(text: str, session: str) -> list:
    """The `task propose ...` command a text gives, as words, with the session id put in (the agent does just that)."""
    found = re.search(r"`[^`]*?(task propose [^`]+)`", text)
    assert found, text
    return shlex.split(found.group(1).replace("<session id>", session))


class KindListsTests(unittest.TestCase):
    def test_every_kind_list_knows_fix(self) -> None:
        from modules.task import commands

        self.assertIn("fix", tasks.KINDS)
        self.assertEqual(tasks.DEFAULT_TIER["fix"], "full")
        for found in (taskpropose.KINDS, commands.PROPOSE_KINDS, superact.TASK_KINDS, accept.DELIVER_KINDS, tasks.WRITES_BACK, taskstages.WRITES_BACK, taskparts.WRITES_BACK, taskreview.DEV_KINDS):
            self.assertIn("fix", found)
        self.assertIn('const WRITES_BACK = ["dev", "fix", "kb"];', web("desk.js"))
        self.assertEqual(re.findall(r'"([a-z]+)"', re.search(r"const WRITES_BACK = \[([^\]]*)\];", web("desk.js")).group(1)), list(tasks.WRITES_BACK))
        self.assertIn('fix: "dev"', web("wbpanels.js"), "a fix is in the development lane")
        self.assertIn('kind === "fix"', web("lobby.js"), "its own drawing in the lobby")

    def test_both_languages_name_the_kind(self) -> None:
        for lang in ("en", "zh"):
            table = messages.table(lang)
            for key in ("task.kind.fix", "ui.form.kind.fix", "intake.type.fix", "task.next.fix", "task.finish.fix", "task.test.next.fail.carded"):
                self.assertTrue(table.get(key), (lang, key))
            self.assertNotIn("desk.test.reopen", table, "the board's reopen line for a failed test is gone")
        self.assertEqual(intake.type_name("fix"), messages.text("intake.type.fix"))

    def test_the_requirement_rule(self) -> None:
        self.assertFalse(tasks.needs_req({"kind": "fix", "tier": "full"}))
        self.assertTrue(tasks.needs_req({"kind": "dev", "tier": "full"}))
        self.assertTrue(tasks.needs_req({"kind": "other", "tier": "medium"}))


class ByHandTests(LifeCase):
    def test_a_fix_made_by_hand_has_dev_and_no_requirement(self) -> None:
        made = self.new("fix-null-dates", "fix")
        self.assertEqual((made["kind"], made["tier"]), ("fix", "full"))
        names = self.names("fix-null-dates")
        self.assertIn("DEV", names)
        self.assertIn("TODO.md", names)
        self.assertIn("REQ", names, "the person's own documents still have a place")
        self.assertNotIn("REQ.md", names)
        self.assertIn(messages.text("task.next.fix", task=f"{BASE}/fix-null-dates"), made["next"])
        self.assertNotIn("ask the user to look at it", made["next"], "nothing asks for a requirement")
        task = f"{BASE}/fix-null-dates"
        data = self.data("fix-null-dates")
        self.assertEqual(tasks.req_unclear(self.root, task, data), "", "a plan may be written at once")
        self.assertEqual(task_ops.step_of(self.root, task, data), "plan")
        (self.folder("fix-null-dates") / "PLAN.md").write_text("# Plan\n\nDefect: the load writes NULL dates.\n", encoding="utf-8")
        self.assertEqual(task_ops.step_of(self.root, task, self.data("fix-null-dates")), "approve", "the plan, never the requirement first")
        self.assertNotEqual(tasklife.waiting(self.root, task, self.data("fix-null-dates"))["why"], "req")
        desk = taskdesk.desk(self.root, "fix-null-dates")
        self.assertEqual((desk["needs_req"], desk["req_unconfirmed"], desk["req_changed"]), (False, False, False))
        self.assertNotIn("confirm-req", [item["action"] for item in desk["actions"]])
        row = taskboard.board_rows(self.root, False, 0, [], rewrite=False, hold=False)[0]["tasks"][0]
        self.assertFalse(row["req_unconfirmed"])

    def test_the_ribbon_starts_at_the_plan(self) -> None:
        self.new("fix-null-dates", "fix")
        found = taskstages.of(self.root, f"{BASE}/fix-null-dates")
        self.assertEqual([step["id"] for step in found["steps"]], ["plan", "developing", "writeback", "done"])
        self.assertEqual(found["steps"][0]["state"], "now")
        self.new("dev-job", "dev")
        self.assertEqual(taskstages.of(self.root, f"{BASE}/dev-job")["steps"][0]["id"], "requirement", "a development task keeps its five steps")

    def test_a_question_task_may_turn_into_a_fix(self) -> None:
        self.new("look", "qa")
        done = self.cli_json("task", "upgrade", "--kind", "fix", "--task", "look")
        self.assertEqual((done["kind"], done["tier"]), ("fix", "full"))
        self.assertNotIn("REQ.md", self.names("look"))


class FromACardTests(LifeCase):
    def test_a_fix_is_proposed_with_and_without_from_and_the_fork_has_no_requirement(self) -> None:
        self.new("rca-dates", "rca")
        text = "Fix the NULL dates the loader writes."
        self.cli_json("task", "propose", "fix-dates", "--kind", "fix", "--text", text, "--session-id", S1)
        self.cli_json("task", "propose", "fix-dates-two", "--kind", "fix", "--from", "--text", text, "--session-id", S1)
        kept = {item["name"]: item for item in self.data("rca-dates")["proposals"]}
        self.assertEqual((kept["fix-dates"]["kind"], kept["fix-dates"]["from"]), ("fix", ""))
        self.assertEqual((kept["fix-dates-two"]["kind"], kept["fix-dates-two"]["from"]), ("fix", "rca-dates"))
        (self.folder("rca-dates") / "RCA.md").write_text("# RCA\n\nThe date column is read as text.\n", encoding="utf-8")
        made = self.cli_json("task", "fork", "fix-dates-two", "--from", "rca-dates", "--kind", "fix", "--session-id", S2)
        folder = self.folder("fix-dates-two")
        self.assertTrue((folder / "REF" / "from-rca-dates" / "RCA.md").is_file())
        self.assertFalse((folder / "REQ.md").exists())
        self.assertEqual(self.data("fix-dates-two")["kind"], "fix")
        self.assertIn(messages.text("task.next.fix", task=f"{BASE}/fix-dates-two"), made["next"])


class WriteBackTests(AcceptCase):
    def test_plan_dev_promote_accept_with_no_requirement_and_no_test_card(self) -> None:
        self.new(kind="fix")
        self.assertFalse((self.task / "REQ.md").exists())
        self.write_plan("# Plan\n\nDefect: a.sql lacks a column. Only repo_b/src/a.sql changes.\n\nSelf-test on DEV: skipped, because the test has no DEV.\n")
        self.approve_plan(with_req=False)
        self.assertTrue(tasks.plan_approved(self.root, TASK, self.data()))
        self.assertIn(messages.text("task.finish.dev"), self.run_cli("task", "status")["next"])
        self.commit_message()
        self.fetch("repo_b/src/a.sql")
        self.dev("repo_b/src/a.sql", "select 1, 2;\n")
        self.run_cli("task", "promote", "--dry-run")
        self.approve_promote()
        done = self.run_cli("task", "promote")
        self.assertIn(messages.text("promote.done.accept"), done["next"])
        self.assertNotIn("task propose", done["next"], "a fix asks for no test card: the retest is where the defect was found")
        self.assertNotIn("proposals", self.data())
        self.stop()
        self.assertEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "accept")
        self.assertEqual(self.board().act("accept", NAME, "act")["status"], "closed")
        self.assertEqual(taskreopen.plan_of(self.root, NAME)["again"], ["plan"], "a new round asks for a new plan, never a requirement")

    def test_a_fix_that_has_a_requirement_file_still_confirms_none(self) -> None:
        """A REQ.md can come with a fix (a Q&A task raised to a fix, a file somebody wrote): nothing waits for it, nothing offers to confirm it, and the plan is approved without it."""
        self.new(kind="fix")
        template = (support.REPO / ".harness" / "contracts" / "templates" / "task" / "en" / "REQ.md").read_text(encoding="utf-8")
        (self.task / "REQ.md").write_text(template, encoding="utf-8")
        self.assertTrue(tasks.req_unfilled_sections(self.root, TASK), "the template's text is still there")
        self.assertNotIn(TASK + "/REQ.md", task_ops.next_step(self.root, TASK, self.data()), "and the agent is not told to finish it")
        from modules.task import filesstop

        self.assertEqual(filesstop.req_template(self.root, TASK), [])
        self.write_req()  # written, with the confirmation line not filled in: any other kind would wait here
        self.assertEqual(taskreview.req_confirmed(self.root, TASK), False, "the file has the confirmation line, not filled in")
        self.write_plan("# Plan\n\nDefect: a.sql lacks a column.\n\nSelf-test on DEV: skipped, because the test has no DEV.\n")
        self.assertEqual(task_ops.req_state(self.root, TASK), "none")
        self.assertEqual(task_ops.step_of(self.root, TASK, self.data()), "approve", "the plan, never the requirement first")
        self.assertNotEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "req")
        desk = taskdesk.desk(self.root, NAME)
        self.assertEqual((desk["needs_req"], desk["req_unconfirmed"]), (False, False))
        self.assertNotIn("confirm-req", [item["action"] for item in desk["actions"]])
        self.assertEqual(taskstages.of(self.root, TASK)["steps"][0]["id"], "plan")
        self.approve_plan(with_req=False)
        self.assertTrue(tasks.plan_approved(self.root, TASK, self.data()))

    def test_the_fixed_rule_names_req_md_only_in_a_task_that_has_one(self) -> None:
        """Every prompt says where files go. A fix has no REQ.md, so the rule names none: the step text says "there is no REQ.md", and two voices in one prompt would have the agent write one."""
        clause = messages.text("task.inject.where.req")
        self.assertTrue(clause.strip())
        self.new(kind="fix")
        told = self.context(self.prompt("go on"))
        self.assertIn(messages.text("task.inject.where", task=TASK, req=""), told)
        self.assertNotIn(clause, told)
        self.assertNotIn("{req}", told)

    def test_a_fix_with_no_target_is_delivered_on_its_fixed_standard(self) -> None:
        text = task_ops.finish_text(f"{tasks.TASKS_DIR}/fix-alone", {"kind": "fix", "target_mode": False})
        self.assertEqual(text, task_ops.say("task.finish.fix", name="fix-alone"))
        for lang in ("en", "zh"):
            self.assertNotIn("REQ.md", messages.table(lang)["task.finish.fix"])


class FailedTestTests(LifeCase):
    GUIDE = "# Guide\n\n## IST\n\nrun\n"

    def setUp(self) -> None:
        super().setUp()
        self.new("test-orders", "test")
        (self.folder("test-orders") / "TEST-GUIDE.md").write_text(self.GUIDE, encoding="utf-8")
        self.given = self.folder("test-orders") / "TEST" / "given.txt"
        self.given.write_text("2 rows missing\n", encoding="utf-8")

    def failed_run(self) -> str:
        return testrecord.record(self.root, "test-orders", "IST", str(self.given), ["rows::2 rows missing::FAIL"])["next"]

    def proposals(self) -> list:
        return self.data("test-orders").get("proposals") or []

    def test_a_failed_test_gives_the_fix_card_and_its_command_runs_as_written(self) -> None:
        text = self.failed_run()
        self.assertIn("task propose fix-orders --kind fix --from", text)
        self.assertIn("task defects sync", text)
        self.assertNotIn("new round of the development task", text)
        self.cli_json(*command_in(text, S1))
        one = self.proposals()[-1]
        self.assertEqual((one["name"], one["kind"], one["from"], one["state"]), ("fix-orders", "fix", "test-orders", "open"))

    def test_no_second_card_while_the_first_waits_and_a_new_one_after_it_was_decided(self) -> None:
        self.cli_json(*command_in(self.failed_run(), S1))
        again = self.failed_run()
        self.assertNotIn("task propose", again)
        self.assertEqual(again, testrecord.say("task.test.next.fail.carded", env="IST", fix="fix-orders"))
        with task_ops.locked(self.root, f"{BASE}/test-orders") as data:
            data["proposals"][-1]["state"] = "dismissed"
        self.assertIn("task propose fix-orders --kind fix --from", self.failed_run(), "the test may fail again later: a decided card does not stop a new one")

    def test_the_name_is_free_and_fits_the_rule(self) -> None:
        self.new("fix-orders", "fix", session=S2)
        self.assertIn("task propose fix-orders-2 --kind fix", self.failed_run(), "a task has the name: the next free one")
        self.assertEqual(testrecord.fix_name(self.root, "a" * 48), "fix-" + "a" * 44)
        self.assertEqual(testrecord.fix_name(self.root, "test"), "fix-test")

    def test_the_test_tab_points_back_nowhere(self) -> None:
        self.new("dev-orders", "dev", session=S2)
        with task_ops.locked(self.root, f"{BASE}/test-orders") as data:
            data["forked_from"] = f"{BASE}/dev-orders"  # an old test task forked from a development task
        self.failed_run()
        found = taskdesk.desk(self.root, "test-orders")["test"]
        self.assertNotIn("reopen", found)
        self.assertEqual(found["failed"], ["IST"])
        self.assertNotIn("desk.test.reopen", web("desk.js"))


if __name__ == "__main__":
    unittest.main()
