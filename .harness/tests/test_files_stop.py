"""The files push at Stop (filesstop.py): the files the agent wrote in a prompt are judged once, at Stop, for what the person would be refused for.

REQ.md with template text (and the `[R1] <ENV>: <...>` line the old pattern missed), an approval that lapsed, a guide with no part for the environment of a hand-over,
DEV/ or COMMIT-MESSAGE.md changed after the promote dry run, an armed autorun that cannot start; the exemptions; once per prompt; a write by a shell command;
the policy switch; and `task handoff tests` refusing a guide with no part for the environment.
"""

from __future__ import annotations

import json
import os
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List

from support import payload

from core import messages, tasks
from core.paths import utc_now
from modules.task import filesstop, reviewcheck, task as task_ops, tasklife
from taskcase import NAME, SESSION, TASK, TaskCase

GUIDE = "TEST-GUIDE.md"


class FilesCase(TaskCase):
    def setUp(self) -> None:
        super().setUp()
        self.base = str(self.root.resolve())

    # --- the agent's calls ----------------------------------------------------------------------

    def wrote(self, relative: str, session: str = SESSION) -> None:
        """The hook call after the agent's edit tool wrote a file of the task (the file itself is written by the test)."""
        data = payload("PostToolUse", session, tool_name="Write", tool_input={"path": f"{self.base}/{TASK}/{relative}", "file_text": "x"},
                       tool_result={"result_type": "success", "text_result_for_llm": "ok"})
        data["cwd"] = self.base
        self.hook(data)

    def stop(self, active: bool = False, session: str = SESSION, task_file: bool = True) -> Dict[str, Any]:
        if task_file:
            self.wrote("TASK.md", session)  # the handover file is updated: the older reminder has nothing to say, and these tests are about the files push
        return self.hook(payload("Stop", session, stop_hook_active=active))

    def next_prompt(self, text: str = "go on") -> None:
        self.hook(payload("UserPromptSubmit", SESSION, prompt=text))
        time.sleep(0.02)  # the files of this prompt are written after its start

    def steps(self, text: str = "- [ ] change a.sql (files: DEV/repo_b/src/a.sql)\n") -> None:
        """TODO.md with the plan's steps, as the plan step asks: the template alone is a problem of its own (`TodoStepsTests`)."""
        (self.task / "TODO.md").write_text("# TODO\n\n" + text, encoding="utf-8")

    def req_text(self) -> str:
        return (self.task / "REQ.md").read_text(encoding="utf-8")

    def fill_req(self, keep_run: bool = False) -> None:
        """REQ.md written the way the agent should: every line of the template answered. `keep_run`: the `[R1] <ENV>: <...>` line is left."""
        lines = []
        for line in self.req_text().splitlines():
            if tasks.PLACEHOLDER.match(line.strip()) and not (keep_run and "[R1]" in line):
                line = "- [T1] none" if "[T1]" in line else "- [A1] none" if "[A1]" in line else "- [R1] none" if "[R1]" in line else "Change a.sql."
            lines.append(line)
        (self.task / "REQ.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def bump(self, path: Path, seconds: float = 10.0) -> None:
        """A time that is certainly after another one, whatever the file system's clock steps are."""
        stamp = time.time() + seconds
        os.utime(str(path), (stamp, stamp))

    def kinds(self) -> List[str]:
        return [row.get("kind") for row in self.session_log(SESSION)]

    def set_data(self, **values: Any) -> None:
        with task_ops.locked(self.root, TASK) as data:
            data.update(values)

    def policy(self, **values: Any) -> None:
        path = self.root / ".harness" / "policies" / "task.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data.update(values)
        path.write_text(json.dumps(data), encoding="utf-8")


class TemplateTextTests(FilesCase):
    def test_req_with_template_text_is_pushed_once_a_prompt(self) -> None:
        self.new(kind="dev")
        self.next_prompt()
        self.wrote("REQ.md")
        first = self.stop()
        self.assertEqual(first["decision"], "block")
        self.assertIn(f"{TASK}/REQ.md", first["reason"])
        self.assertIn("none" if messages.language() == "en" else "无", first["reason"])  # the word the template of that language takes
        self.assertEqual(self.stop(active=True), {}, "the second Stop of a block goes through: no loop")
        self.assertEqual(self.stop(), {}, "said once for this prompt")
        self.assertIn("task_files_problem", self.kinds())
        self.next_prompt()
        self.wrote("REQ.md")
        self.assertEqual(self.stop()["decision"], "block", "the next prompt counts again")

    def test_every_tier_that_has_a_req_file_is_pushed(self) -> None:
        for kind, name in (("design", "medium-one"), ("dev", "full-one")):
            with self.subTest(kind):
                self.new(name=name, kind=kind)
                self.assertTrue((self.root / tasks.TASKS_DIR / name / "REQ.md").is_file())
                self.run_cli("task", "open", name, "--session-id", SESSION)
                self.next_prompt()
                data = payload("PostToolUse", SESSION, tool_name="Write", tool_input={"path": f"{self.base}/{tasks.TASKS_DIR}/{name}/REQ.md", "file_text": "x"},
                               tool_result={"result_type": "success", "text_result_for_llm": "ok"})
                data["cwd"] = self.base
                self.hook(data)
                self.assertEqual(self.stop()["decision"], "block")

    def test_a_requirement_with_every_line_answered_is_left_alone(self) -> None:
        self.new()
        self.next_prompt()
        self.fill_req()
        self.wrote("REQ.md")
        self.assertEqual(self.stop(), {})

    def test_the_run_line_with_a_second_angle_bracket_is_template_text(self) -> None:
        self.new()
        self.fill_req(keep_run=True)
        found = tasks.req_unfilled_sections(self.root, TASK)
        self.assertEqual(len(found), 1, found)
        self.assertEqual(found[0][1], 1)
        self.next_prompt()
        self.wrote("REQ.md")
        pushed = self.stop()
        self.assertEqual(pushed["decision"], "block")
        self.assertIn(found[0][0], pushed["reason"], "the part that still holds the run line is named")

    def test_the_placeholder_takes_the_template_lines_of_both_languages_and_no_real_text(self) -> None:
        for lang in ("en", "zh"):
            template = (Path(__file__).resolve().parents[1] / "contracts" / "templates" / "task" / lang / "REQ.md").read_text(encoding="utf-8")
            for line in template.splitlines():
                stripped = line.strip()
                if stripped.startswith(("<", "- [")):
                    self.assertTrue(tasks.PLACEHOLDER.match(stripped), (lang, stripped))
        for real in ("- [R1] DEV: run the load and show the row count", "- [R1] <ENV>: real words after it", "Use <b>bold</b> text", "- [T1] the file has no <TODO> left"):
            self.assertFalse(tasks.PLACEHOLDER.match(real), real)
        self.assertTrue(tasks.PLACEHOLDER.match("- [R1] <ENV>: <what the user runs; the result is saved in RUNS/<ENV>/>"))
        self.assertTrue(tasks.PLACEHOLDER.match("- [R1] <环境>：<用户跑什么 RUNS/<环境>/>"))

    def test_the_other_checks_of_the_template_agree_with_it(self) -> None:
        from modules.task import superpreview

        line = "- [R1] <ENV>: <what the user runs and what the result must show; the result is saved in RUNS/<ENV>/; write \"none\" if nothing>"
        self.assertTrue(superpreview.UNWRITTEN_RUN.match(line))
        self.assertTrue(reviewcheck._PLACEHOLDER.search(line))

    def test_an_item_answered_with_none_is_no_item(self) -> None:
        self.new()
        self.fill_req()
        items = reviewcheck.done_items(self.root, TASK)
        self.assertEqual((items["T"], items["R"], items["A"]), ([], [], []))

    def test_a_file_written_by_a_shell_command_is_found_by_its_time(self) -> None:
        self.new()
        self.next_prompt()
        self.assertEqual(self.stop(), {}, "the template `task new` made is not the agent's write")
        self.next_prompt()
        path = self.task / "REQ.md"
        path.write_text(self.req_text() + "\nAlso: do the other thing.\n", encoding="utf-8")  # still full of template text, written with no edit tool
        pushed = self.stop()
        self.assertEqual(pushed["decision"], "block")
        self.assertIn(f"{TASK}/REQ.md", pushed["reason"])

    def test_a_file_from_an_earlier_prompt_is_not_judged(self) -> None:
        self.new()
        (self.task / "REQ.md").write_text(self.req_text() + "\nAlso: this.\n", encoding="utf-8")
        old = time.time() - 3600
        os.utime(str(self.task / "REQ.md"), (old, old))
        self.next_prompt()
        self.assertEqual(self.stop(), {})


class ExemptionTests(FilesCase):
    def trouble(self) -> None:
        self.new()
        self.next_prompt()
        self.wrote("REQ.md")

    def test_the_switch_turns_it_off(self) -> None:
        self.policy(files_reminder=False)
        self.trouble()
        self.assertEqual(self.stop(), {})
        self.assertNotIn("task_files_problem", self.kinds())

    def test_a_delivered_task_is_left_alone(self) -> None:
        self.trouble()
        self.set_data(deliver={"at": utc_now(), "summary": "done"})
        self.assertEqual(self.stop(), {})

    def test_a_question_to_the_person_is_left_alone(self) -> None:
        self.trouble()
        self.wrote("TASK.md")
        self.set_data(waiting={"since": utc_now(), "why": "asking"})  # a call after the question would end the wait: the Stop comes right after it
        self.assertEqual(self.stop(task_file=False), {})

    def test_a_run_that_is_on_is_left_alone(self) -> None:
        self.trouble()
        self.set_data(autorun={"state": "on"})
        self.assertNotIn(f"{TASK}/REQ.md", str(self.stop().get("reason", "")))

    def test_nothing_written_nothing_said(self) -> None:
        self.new()
        self.next_prompt()
        self.assertEqual(self.stop(), {})


class LapseTests(FilesCase):
    def approved(self) -> None:
        self.new()
        self.fill_req()
        self.write_plan()
        self.steps()
        self.approve_plan()
        self.next_prompt()

    def test_a_plan_written_after_its_approval_says_the_approval_lapsed(self) -> None:
        self.approved()
        self.write_plan("# plan\n\nOther work.\n\nConnections: none\n")
        self.wrote("PLAN.md")
        pushed = self.stop()
        self.assertEqual(pushed["decision"], "block")
        self.assertIn(f"{TASK}/PLAN.md", pushed["reason"])
        self.assertEqual(messages.text("files.lapsed.plan", plan=f"{TASK}/PLAN.md"), pushed["reason"])

    def test_a_requirement_written_after_its_confirmation_says_so_and_names_the_plan_too(self) -> None:
        self.approved()
        text = self.req_text().replace("Change a.sql.", "Change a.sql and b.sql.")
        (self.task / "REQ.md").write_text(text, encoding="utf-8")
        self.wrote("REQ.md")
        pushed = self.stop()
        self.assertEqual(pushed["decision"], "block")
        self.assertEqual(messages.text("files.lapsed.req", req=f"{TASK}/REQ.md", plan=messages.text("files.lapsed.req.plan")), pushed["reason"])

    def test_a_line_in_the_change_record_does_not_undo_the_confirmation(self) -> None:
        self.approved()
        (self.task / "REQ.md").write_text(self.req_text() + "\n2026-12-08: a word fixed.\n", encoding="utf-8")
        self.wrote("REQ.md")
        self.assertEqual(self.stop(), {})

    def test_a_plan_not_approved_yet_is_no_lapse(self) -> None:
        self.new()
        self.fill_req()
        self.steps()
        self.next_prompt()
        self.write_plan()
        self.wrote("PLAN.md")
        self.assertEqual(self.stop(), {})

    def test_nothing_is_said_after_the_delivery(self) -> None:
        self.approved()
        self.write_plan("# plan\n\nOther work.\n\nConnections: none\n")
        self.wrote("PLAN.md")
        self.set_data(deliver={"at": utc_now(), "summary": "done"})
        self.assertEqual(self.stop(), {})

    def test_the_plan_of_a_test_task_is_not_asked_for(self) -> None:
        self.new(name=NAME, kind="test")
        self.set_data(plan={"approved_sha256": "0" * 64})
        self.next_prompt()
        self.write_plan("# plan\n")
        self.wrote("PLAN.md")
        self.assertEqual(self.stop(), {})


class ConnectionsLineTests(FilesCase):
    """A plan written in this prompt has a readable `Connections:` line, or the Stop hook says to write it with `task conns`."""

    def written(self, text: str) -> Dict[str, Any]:
        self.new()
        self.steps()  # TODO.md has its steps: the missing-steps reminder is not what is looked at here
        self.next_prompt()
        self.write_plan(text)
        self.wrote("PLAN.md")
        return self.stop()

    def test_a_plan_with_no_line_is_pushed_with_the_command(self) -> None:
        from taskcase import PLAN_BARE

        pushed = self.written(PLAN_BARE)
        self.assertEqual(pushed["decision"], "block")
        self.assertIn(messages.text("files.plan.conns", plan=f"{TASK}/PLAN.md", task=TASK, command="harness", bad=""), pushed["reason"])
        self.assertIn(f"task conns {TASK}", pushed["reason"])

    def test_a_line_that_cannot_be_read_is_quoted(self) -> None:
        from taskcase import PLAN_BARE

        pushed = self.written(PLAN_BARE + "\nConnections: nowhere (the note)\n")
        self.assertEqual(pushed["decision"], "block")
        self.assertIn("`nowhere (the note)`", pushed["reason"])

    def test_a_readable_line_or_a_plan_not_written_in_this_prompt_is_not_pushed(self) -> None:
        from taskcase import PLAN, PLAN_BARE

        self.assertEqual(self.written(PLAN), {})

    def test_a_plan_written_before_this_prompt_is_not_pushed(self) -> None:
        from taskcase import PLAN_BARE

        self.new()
        self.steps()
        self.write_plan(PLAN_BARE)
        self.next_prompt()
        self.assertEqual(self.stop(), {})


class GuideTests(FilesCase):
    def test_the_hand_over_of_tests_is_refused_without_a_part_for_the_environment(self) -> None:
        self.new(kind="test")
        said = self.refused("task", "handoff", "tests", "--env", "DEV", "--task", TASK)
        self.assertIn("TEST-GUIDE.md", said)
        self.assertIn("## DEV", said)
        self.assertIsNone(self.data().get("handoff"))
        (self.task / GUIDE).write_text("# guide\n\n## IST\n\nRun the load.\n", encoding="utf-8")
        self.refused("task", "handoff", "tests", "--env", "DEV", "--task", TASK)  # another environment's part is no part for this one
        (self.task / GUIDE).write_text("# guide\n\n## IST\n\nRun the load.\n\n## DEV\n\nRun the load in DEV: it shows 10 rows.\n", encoding="utf-8")
        found = self.run_cli("task", "handoff", "tests", "--env", "dev", "--task", TASK)
        self.assertEqual(found["env"], "dev")
        self.assertEqual(self.data()["handoff"]["env"], "dev")

    def test_a_heading_with_nothing_under_it_is_no_part(self) -> None:
        self.new(kind="test")
        (self.task / GUIDE).write_text("# guide\n\n## DEV\n\n", encoding="utf-8")
        self.refused("task", "handoff", "tests", "--env", "DEV", "--task", TASK)

    def test_a_run_hand_over_needs_no_guide(self) -> None:
        self.new(kind="test")
        self.run_cli("task", "handoff", "run", "--env", "DEV", "--what", "run it", "--task", TASK)

    def test_a_hand_over_that_is_there_without_a_part_is_pushed_as_a_backup(self) -> None:
        self.new(kind="test")
        self.next_prompt()
        self.set_data(handoff={"what": "tests", "env": "DEV", "since": utc_now()})  # a mark made another way: the command itself refuses this
        pushed = self.stop()
        self.assertEqual(pushed["decision"], "block", "the hand-over mark does not hide the push")
        self.assertIn("TEST-GUIDE.md", pushed["reason"])
        self.assertIn("task handoff tests --env DEV", pushed["reason"])
        self.assertEqual(self.stop(), {})

    def test_a_guide_written_this_prompt_with_the_part_is_fine(self) -> None:
        self.new(kind="test")
        (self.task / GUIDE).write_text("# guide\n\n## DEV\n\nRun it.\n", encoding="utf-8")
        self.run_cli("task", "handoff", "tests", "--env", "DEV", "--task", TASK)
        self.next_prompt()
        self.wrote(GUIDE)
        self.assertEqual(self.stop(), {})

    def test_an_old_hand_over_is_not_judged_again_in_a_prompt_that_did_not_touch_the_guide(self) -> None:
        self.new(kind="test")
        self.set_data(handoff={"what": "tests", "env": "DEV", "since": "2026-10-20T00:00:00+00:00"})
        self.next_prompt()
        self.assertEqual(self.stop(), {})


class PromoteStaleTests(FilesCase):
    def dry_run(self) -> None:
        self.ready()
        self.fetch("repo_b/src/a.sql")
        self.dev("repo_b/src/a.sql", "select 1, 2;\n")
        self.run_cli("task", "promote", "--dry-run")
        self.next_prompt()

    def test_dev_changed_after_the_dry_run_says_to_run_it_again(self) -> None:
        self.dry_run()
        path = self.dev("repo_b/src/a.sql", "select 1, 2, 3;\n")
        self.bump(path)
        self.wrote("DEV/repo_b/src/a.sql")
        pushed = self.stop()
        self.assertEqual(pushed["decision"], "block")
        self.assertIn("promote --dry-run", pushed["reason"])
        self.assertIn(TASK, pushed["reason"])

    def test_the_commit_message_changed_after_the_dry_run_too(self) -> None:
        self.dry_run()
        path = self.task / "COMMIT-MESSAGE.md"
        path.write_text("A new subject\n\nAnd its body.\n", encoding="utf-8")
        self.bump(path)
        self.wrote("COMMIT-MESSAGE.md")
        self.assertEqual(self.stop()["decision"], "block")

    def test_a_shell_write_of_dev_is_found_by_its_time(self) -> None:
        self.dry_run()
        self.bump(self.dev("repo_b/src/a.sql", "select 9;\n"))
        self.assertEqual(self.stop()["decision"], "block")

    def test_a_file_touched_without_a_change_makes_the_same_plan(self) -> None:
        self.dry_run()
        path = self.dev("repo_b/src/a.sql")
        self.bump(path)
        self.wrote("DEV/repo_b/src/a.sql")
        self.assertEqual(self.stop(), {}, "newer, but the plan is the same: the sha says so")

    def test_files_older_than_the_dry_run_are_not_even_compared(self) -> None:
        self.dry_run()
        calls: List[int] = []
        original = task_ops.make_plan
        task_ops.make_plan = lambda *args, **kwargs: calls.append(1) or original(*args, **kwargs)  # type: ignore[assignment]
        try:
            self.assertEqual(filesstop.promote_stale(self.root, TASK, self.data(), set(), time.time()), [])
        finally:
            task_ops.make_plan = original
        self.assertEqual(calls, [], "no file is newer than the dry run: git is not asked")

    def test_a_task_that_was_not_dry_run_is_left_alone(self) -> None:
        self.ready()
        self.fetch("repo_b/src/a.sql")
        self.next_prompt()
        self.bump(self.dev("repo_b/src/a.sql", "select 5;\n"))
        self.wrote("DEV/repo_b/src/a.sql")
        self.assertEqual(self.stop(), {})


class AutorunTests(FilesCase):
    def armed(self) -> None:
        self.new()
        self.fill_req()
        self.set_data(**{tasklife.AUTORUN_PLAN_KEY: {"at": utc_now()}})
        self.next_prompt()

    def test_an_armed_autorun_with_no_step_in_todo_is_said_after_the_plan_was_written(self) -> None:
        self.armed()
        self.write_plan()
        self.wrote("PLAN.md")
        pushed = self.stop()
        self.assertEqual(pushed["decision"], "block")
        self.assertIn(f"{TASK}/TODO.md", pushed["reason"])
        self.assertNotIn("PLAN.md is not written", pushed["reason"])

    def test_a_missing_plan_is_named_when_the_steps_were_written(self) -> None:
        self.armed()
        (self.task / "TODO.md").write_text("# TODO\n\n- [ ] first step\n", encoding="utf-8")
        self.wrote("TODO.md")
        pushed = self.stop()
        self.assertEqual(pushed["decision"], "block")
        self.assertEqual(pushed["reason"], messages.text("files.autorun.need", missing=messages.text("files.autorun.plan")))

    def test_what_only_the_person_can_give_is_not_pushed(self) -> None:
        self.armed()
        (self.task / "TODO.md").write_text("# TODO\n\n- [ ] first step\n", encoding="utf-8")
        self.write_plan()
        self.wrote("PLAN.md")
        self.wrote("TODO.md")
        self.assertEqual(self.stop(), {}, "the plan waits for the person's approval, which the agent cannot supply")

    def test_a_task_with_autorun_not_armed_is_left_alone(self) -> None:
        self.new()
        self.fill_req()
        self.steps()
        self.next_prompt()
        self.write_plan()
        self.wrote("PLAN.md")
        self.assertEqual(self.stop(), {})


class TodoStepsTests(FilesCase):
    """The plan is written and TODO.md is still the template: said once at Stop, so the steps are there before the person approves (a task built with an empty TODO.md gives a worker nothing to take)."""

    def planned(self) -> None:
        self.new()
        self.fill_req()
        self.next_prompt()
        self.write_plan()
        self.wrote("PLAN.md")

    def test_a_plan_with_no_step_in_todo_is_said_in_one_line(self) -> None:
        self.planned()
        pushed = self.stop()
        self.assertEqual(pushed["decision"], "block")
        self.assertEqual(pushed["reason"], messages.text("files.todo.empty", plan=f"{TASK}/PLAN.md", todo=f"{TASK}/TODO.md"))
        self.assertIn("(files: ", pushed["reason"])

    def test_nothing_is_said_when_the_steps_are_there_ticked_or_not(self) -> None:
        for steps in ("- [ ] add the column (files: DEV/repo_b/a.sql)\n- [ ] add the view\n", "- [x] add the column\n", "- [?] add the column\n"):
            with self.subTest(steps=steps):
                self.planned()
                self.steps(steps)
                self.assertEqual(self.stop(), {})
                self.tearDown()
                self.setUp()

    def test_an_armed_autorun_says_it_once_in_its_own_line(self) -> None:
        self.new()
        self.fill_req()
        self.set_data(**{tasklife.AUTORUN_PLAN_KEY: {"at": utc_now()}})
        self.next_prompt()
        self.write_plan()
        self.wrote("PLAN.md")
        pushed = self.stop()
        self.assertEqual(pushed["reason"].count("TODO.md"), 1, pushed["reason"])
        self.assertNotIn("\n", pushed["reason"])
        self.assertNotIn(messages.text("files.todo.empty", plan=f"{TASK}/PLAN.md", todo=f"{TASK}/TODO.md"), pushed["reason"])

    def test_a_task_with_no_todo_file_and_a_prompt_that_wrote_no_plan_get_nothing(self) -> None:
        self.new("--tier", "medium")
        self.fill_req()
        self.next_prompt()
        self.write_plan()
        self.wrote("PLAN.md")
        self.assertFalse((self.task / "TODO.md").exists())
        self.assertEqual(self.stop(), {})
        self.tearDown()
        self.setUp()
        self.new()
        self.fill_req()
        self.write_plan()
        self.bump(self.task / "PLAN.md", -60)  # written before this prompt
        self.next_prompt()
        self.assertEqual(self.stop(), {})


class TestRunTests(FilesCase):
    """A test task: what a run gave was saved and `task test record` did not run, so the Test tab shows nothing of it (2026-12-17: a long run lost the rule when its chat was compacted)."""

    STEPS = "## Row count\n\nShows the load wrote rows.\n\n```command\nsqlcmd -Q \"select count(*) from t\"\n```\n\n```output\n2310\n```\n"

    def setUp(self) -> None:
        super().setUp()
        self.new(name=NAME, kind="test")
        (self.task / GUIDE).write_text("# guide\n\n## IST\n\nRunner: agent\n\nRun the load: 2310 rows.\n", encoding="utf-8")
        (self.task / "TEST").mkdir(exist_ok=True)

    def save(self, name: str, text: str) -> Path:
        path = self.task / "TEST" / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_steps_saved_and_not_recorded_are_pushed_with_the_command(self) -> None:
        self.next_prompt()
        self.save("steps-IST.md", self.STEPS)
        pushed = self.stop()
        self.assertEqual(pushed["decision"], "block")
        self.assertIn(f"--env IST --steps-file {TASK}/TEST/steps-IST.md --run-by agent", pushed["reason"])
        self.assertEqual(self.stop(), {}, "said once for this prompt")

    def test_a_recorded_run_is_left_alone_and_a_step_saved_after_it_is_pushed_again(self) -> None:
        from modules.task import testrecord

        testrecord.set_runner(self.root, NAME, "IST", True, interactive=True)
        self.next_prompt()
        steps = self.save("steps-IST.md", self.STEPS)
        testrecord.record(self.root, NAME, "IST", "", ["rows::2310::PASS"], run_by="agent", steps_file=str(steps))
        self.bump(self.task / "TEST" / "results-IST.md")
        self.assertEqual(self.stop(), {})
        self.next_prompt()
        self.save("steps-IST.md", self.STEPS + "\n## Again\n\n```command\nls\n```\n")
        self.bump(steps, 20)
        self.assertEqual(self.stop()["decision"], "block", "a new run was started after the record")

    def test_results_the_person_gave_and_not_recorded_name_the_environment_handed_over(self) -> None:
        self.set_data(handoff={"what": "tests", "env": "IST", "since": utc_now()})
        self.next_prompt()
        self.save("given.txt", "2310 rows\n")
        pushed = self.stop()
        self.assertEqual(pushed["decision"], "block")
        self.assertIn(f"--env IST --given-file {TASK}/TEST/given.txt --row", pushed["reason"], "no ran.txt: no --ran-file the record would refuse")
        self.next_prompt()
        self.save("given.txt", "2310 rows\n")
        self.save("ran.txt", "run the load\n")
        self.assertIn(f"--given-file {TASK}/TEST/given.txt --ran-file {TASK}/TEST/ran.txt --row", self.stop()["reason"])

    def test_files_of_an_earlier_prompt_are_not_judged(self) -> None:
        self.save("steps-IST.md", self.STEPS)
        self.save("given.txt", "2310 rows\n")
        self.next_prompt()
        self.assertEqual(self.stop(), {})

    def test_a_steps_file_of_no_environment_of_the_guide_is_left_alone(self) -> None:
        self.next_prompt()
        self.save("steps-NOTES.md", self.STEPS)
        self.assertEqual(self.stop(), {})

    def test_another_kind_of_task_is_left_alone(self) -> None:
        self.new(name="dev-one", kind="dev")
        self.run_cli("task", "open", "dev-one", "--session-id", SESSION)
        self.next_prompt()
        folder = self.root / tasks.TASKS_DIR / "dev-one" / "TEST"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "steps-IST.md").write_text(self.STEPS, encoding="utf-8")
        self.assertEqual(filesstop.test_unrecorded(self.root, f"{tasks.TASKS_DIR}/dev-one", self.data(f"{tasks.TASKS_DIR}/dev-one"), time.time() - 60), [])


class OneBlockTests(FilesCase):
    def test_several_problems_are_one_block_with_a_line_each(self) -> None:
        self.new()
        self.next_prompt()
        self.set_data(**{tasklife.AUTORUN_PLAN_KEY: {"at": utc_now()}})
        self.write_plan()
        self.wrote("REQ.md")
        self.wrote("PLAN.md")
        pushed = self.stop()
        lines = pushed["reason"].split("\n")
        self.assertEqual(len(lines), 2, lines)
        self.assertIn("REQ.md", lines[0])
        self.assertIn("TODO.md", lines[1])

    def test_the_docs_of_a_write_are_told_apart(self) -> None:
        name = f"{tasks.TASKS_DIR}/job1".lower()
        for relative, doc in (("REQ.md", "req"), ("PLAN.md", "plan"), ("TEST-GUIDE.md", "guide"), ("COMMIT-MESSAGE.md", "commit"), ("TODO.md", "todo"),
                              ("DEV/repo_b/src/a.sql", "dev"), ("DEV/x", "dev"), ("TASK.md", ""), ("REQ/brd.md", ""), ("sub/REQ.md", ""), ("DEVELOP.md", "")):
            self.assertEqual(filesstop.doc_of(name, f"{name}/{relative}".lower()), doc, relative)
        self.assertEqual(filesstop.doc_of(name, "other/REQ.md"), "")

    def test_the_new_texts_are_in_both_languages_with_the_same_places(self) -> None:
        import re

        keys = [key for key in messages.table("en") if key.startswith("files.") or key == "task.handoff.no_part"]
        self.assertGreaterEqual(len(keys), 9)
        for key in keys:
            names = lambda lang: sorted(re.findall(r"\{(\w+)\}", messages.table(lang)[key]))  # noqa: E731
            self.assertEqual(names("en"), names("zh"), key)


if __name__ == "__main__":
    unittest.main()
