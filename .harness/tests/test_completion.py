"""Work moves on at a completion point, never because the agent stopped (2026-12-16).

The person saw two replies for one question: the agent answered and stopped, the Stop hook sent it on ("independent checks are on ...", "deliver again ..."), and it answered again, or started a paid check
the person had said no to. The completion point of a task that writes back is `task promote --dry-run`; of every other task it is `task deliver`. There the harness opens the check itself.
The seven rows of the design are the seven classes below; each started as a script that reproduced the fault.
"""

from __future__ import annotations

import os
import time
import unittest
from typing import Any, Dict

from support import GIT, payload, post_tool, pre_tool
from taskcase import PLAN, TASK, TaskCase
from test_taskreview import AGENT, FAIL, JOB, PASS, ReviewCase

from core import messages
from modules.task import completion, tasklife, taskreview

TODO_OPEN = "# TODO\n\n- [x] read the note\n- [x] find the cause\n- [ ] write it down\n- [ ] tell the team\n"
SELF_TEST = "\nSelf-test on DEV: run a.sql and count the rows\n"
SKIPPED = "\n- **Self-test on DEV:** skipped, because nothing runs there\n"
FAIL_CODE = "VERDICT: FAIL\n- DEV/repo_b/src/a.sql:1 the new column has no name | basis: PLAN.md:3"  # names a file of the task: else the answer is given back as unusable
ANSWER = "what does the second finding mean?"


class CompletionCase(ReviewCase):
    def todo(self, text: str) -> None:
        (self.folder() / "TODO.md").write_text(text, encoding="utf-8")

    def deliver(self, *extra: str) -> Dict[str, Any]:
        return self.cli_json("task", "deliver", "--summary", "done: the note is in RCA.md", *extra)

    def why(self) -> str:
        return tasklife.waiting(self.root, JOB, self.data())["why"]

    def rounds(self) -> int:
        return len((self.data().get("review") or {}).get("rounds") or [])


class StopDoesNotAskForACheckTests(CompletionCase):
    """Rows 1 and 2: the agent answered; a stop is a stop."""

    def test_an_answer_is_followed_by_no_second_reply(self) -> None:
        self.job(1)
        self.todo(TODO_OPEN)
        for _ in range(2):
            self.say(ANSWER)
            self.assertEqual(self.stop(), {})
        self.assertEqual((self.rounds(), self.why()), (0, "stopped"))

    def test_the_person_said_no_check_and_none_is_asked_for(self) -> None:
        self.job(1)
        self.check(FAIL)
        self.say("leave it, do not check again")
        self.assertEqual(self.stop(), {})
        self.assertEqual(self.rounds(), 1)

    def test_changed_work_with_no_check_stops_too(self) -> None:
        self.job(1)
        self.check(PASS)
        self.say("one more line")
        self.result("v2")
        self.handover()
        self.assertEqual(self.stop(), {})

    def test_the_prompt_says_where_the_check_comes_from(self) -> None:
        self.job(1)
        text = self.say(ANSWER).get("additionalContext", "")
        self.assertIn("task deliver", text)
        self.assertIn("promote --dry-run", text)
        self.assertNotIn("task review start", text)


class UnchangedAfterAFailTests(CompletionCase):
    """Row 3: the same work is not checked twice."""

    def test_the_same_work_is_not_checked_again_after_a_fail(self) -> None:
        self.job(1)
        self.check(FAIL)
        text = self.refused("task", "review", "start")
        self.assertIn("verdict.md", text)
        self.assertEqual((self.rounds(), self.status()["checks_used"]), (1, 1))
        self.result("v2")
        self.assertEqual(self.start()["round"], 2)

    def test_a_fix_in_the_steps_alone_can_be_checked(self) -> None:
        self.job(1)
        (self.folder() / "TODO.md").write_text("# TODO\n\n- [x] one\n- [ ] two\n", encoding="utf-8")
        self.deliver("--todo-open", "two is done, not ticked")
        self.answer(FAIL)
        self.assertIn("verdict.md", self.refused("task", "review", "start"))
        (self.folder() / "LOG.md").write_text("a line\n", encoding="utf-8")
        self.assertIn("verdict.md", self.refused("task", "review", "start"), "the log is no fix")
        (self.folder() / "TODO.md").write_text("# TODO\n\n- [x] one\n- [x] two\n", encoding="utf-8")
        self.start()
        self.assertEqual(self.rounds(), 2)

    def test_a_check_the_person_dismissed_or_one_with_no_usable_answer_does_not_hold_the_next(self) -> None:
        self.job(1)
        self.check(FAIL)
        self.person(taskreview.dismiss)
        self.assertEqual(self.start()["round"], 2)
        self.answer("no verdict line at all")
        self.assertNotEqual(self.review_state()["rounds"][1]["verdict"], "PASS")
        self.assertEqual(self.start()["round"], 3, "an answer that names no problem leaves nothing to fix")


class SkippedRunTests(CompletionCase):
    """K2 (walk of 2026-12-21, runs2/RW): the user will not run the DEV cases today. The agent delivers with `--skipped "DEV: <why>"`: the open run hand-off goes, nothing is recorded as a run, the check
    starts, and the package, the card and the report say the run was not done, on the user's word. Before, the only way out was to record "Not run" as a DEV run (E1)."""

    WHY = "no DEV access today; the user runs the 10 data cases later"

    def handed(self) -> None:
        self.job(1)
        (self.folder() / "REQ.md").write_text("# Requirement\n\n## Done when\n\n- [T1] the check script covers the 33 procedures\n- [R1] DEV SQL Server: the user runs the 10 data cases\n", encoding="utf-8")
        self.cli_json("task", "handoff", "run", "--env", "DEV", "--what", "Run the 10 data cases in TEST/dev-cases.md")

    def test_without_the_skip_the_open_hand_off_holds_the_check_and_a_plain_label_changes_nothing(self) -> None:
        self.handed()
        done = self.deliver("--skipped", "UAT: not in scope", "--skipped", "no environment named here")
        self.assertEqual(self.rounds(), 0)
        self.assertEqual(self.data()["handoff"]["env"], "DEV")
        self.assertIn("--skipped", done["next"], "the refusal says how to record the user's word")
        self.assertNotIn("not_run", self.data())

    def test_the_skip_clears_the_hand_off_records_no_run_and_the_check_starts(self) -> None:
        self.handed()
        evidence = self.data().get("evidence_n")
        done = self.deliver("--skipped", "DEV: " + self.WHY)
        data = self.data()
        self.assertNotIn("handoff", data)
        self.assertEqual((data["not_run"]["DEV"]["why"], data["not_run"]["DEV"]["what"]), (self.WHY, "Run the 10 data cases in TEST/dev-cases.md"))
        self.assertEqual(data.get("evidence_n"), evidence, "no E<n>")
        self.assertFalse((self.folder() / "RUNS").exists() and any((self.folder() / "RUNS").rglob("*")), "nothing under RUNS/")
        self.assertIn("round-001/package.md", done["next"])
        package = (self.root / taskreview.round_dir(JOB, 1) / "package.md").read_text(encoding="utf-8")
        self.assertIn(taskreview.say("review.package.not_run").splitlines()[0], package)
        self.assertIn("- DEV: " + self.WHY, package)
        self.assertEqual(data["deliver"]["skipped"], [messages.text("accept.skipped.run", env="DEV", why=self.WHY)])
        self.assertIn("run-skipped", [event["what"] for event in data["events"]])
        self.call()
        self.answer(PASS)
        self.stop()
        self.assertEqual(self.why(), "accept")
        from modules.task import task_report

        self.assertIn(messages.text("mdreport.result.not_run", env="DEV", at=data["not_run"]["DEV"]["at"][:16], why=self.WHY), task_report.render(self.root, JOB, self.data()))

    def test_a_run_recorded_later_or_a_new_hand_off_takes_the_skip_back(self) -> None:
        self.handed()
        self.deliver("--skipped", "DEV: " + self.WHY)
        self.cli_json("task", "handoff", "run", "--env", "DEV", "--what", "Run them after all")
        self.assertNotIn("DEV", self.data().get("not_run") or {})
        from modules.task import reviewcheck

        self.assertEqual(reviewcheck.missing_runs(self.root, JOB), ["RUNS/"], "the R item of the walk names no environment of its own (`DEV SQL Server:`): any result will do")

    def test_handoff_clear_still_needs_a_result(self) -> None:
        self.handed()
        self.assertIn("--skipped", self.refused("task", "handoff", "clear"))
        self.assertEqual(self.data()["handoff"]["env"], "DEV")


class DeliverOpensTheCheckTests(CompletionCase):
    """Row 4 for a task that writes nothing back: `task deliver` is the completion point."""

    def test_deliver_goes_through_and_the_check_is_open(self) -> None:
        self.job(1)
        done = self.deliver()
        self.assertTrue(done["delivered"])
        self.assertIn("round-001/package.md", done["next"])
        self.assertIn(taskreview.AGENT, done["next"])
        self.assertEqual((self.rounds(), self.status()["checks_used"]), (1, 0), "an open check costs nothing until it is answered")

    def test_a_parked_step_or_a_needs_note_holds_the_whole_check_and_the_refusal_names_the_steps(self) -> None:
        self.job(1)
        self.todo("# TODO\n\n- [x] read the note\n- [?] find the cause\n- [x] write it down (needs: 2)\n")
        done = self.deliver("--todo-open", "step 2 waits for the person")
        self.assertTrue(done["delivered"], "a delivery is never refused for its checks")
        self.assertEqual(self.rounds(), 0)
        self.assertIn(taskreview.say("review.whole.parked", steps="2"), done["next"])
        self.assertIn(taskreview.say("review.whole.needs", steps="3"), done["next"])
        self.assertEqual((self.folder() / "TODO.md").read_text(encoding="utf-8").count("(needs: 2)"), 1, "the harness leaves the note")

    def test_dropped_steps_do_not_hold_the_whole_check(self) -> None:
        self.job(1)
        self.todo("# TODO\n\n- [x] read the note\n- [-] find the cause (dropped: the person said it is not needed)\n- [x] write it down\n")
        done = self.deliver()
        self.assertIn("round-001/package.md", done["next"])
        self.assertIn("- 2. find the cause (dropped: the person said it is not needed)", (self.root / taskreview.round_dir(JOB, 1) / "package.md").read_text(encoding="utf-8"))

    def test_after_the_pass_the_task_waits_for_the_accept_with_no_second_delivery(self) -> None:
        self.job(1)
        self.deliver()
        self.assertEqual(self.call(), {})
        self.answer(PASS)
        self.assertNotIn("task review start", self.status()["next"])
        self.assertEqual(self.stop(), {})
        self.assertEqual(self.why(), "accept")

    def test_delivered_and_not_checked_is_not_to_accept(self) -> None:
        self.job(1)
        self.deliver()
        self.assertEqual(self.stop(), {})
        self.assertEqual(self.why(), "stopped")
        self.say("go on with the check")
        self.call()
        self.answer(PASS)
        self.stop()
        self.assertEqual(self.why(), "accept", "the pass came a turn later: the delivery was only waiting for it")

    def test_a_check_left_open_is_named_by_the_next_prompt_not_by_a_stop(self) -> None:
        self.job(1)
        self.assertIn(messages.text("review.inject.finish", command="harness", agent="reviewer"), self.say(ANSWER).get("additionalContext", ""))
        self.deliver()
        self.assertEqual(self.stop(), {})
        text = self.say("go on").get("additionalContext", "")
        self.assertIn("round-001/package.md", text)
        self.assertNotIn(messages.text("review.inject.finish", command="harness", agent="reviewer"), text, "the check is open: the agent may go on with it")

    def test_a_fail_is_fixed_and_checked_and_the_delivery_holds(self) -> None:
        self.job(1)
        self.deliver()
        self.answer(FAIL)
        self.result("v2")
        self.check(PASS)
        self.stop()
        self.assertEqual(self.why(), "accept")

    def test_steps_left_open_on_purpose_do_not_stop_the_check_and_the_reviewer_is_told(self) -> None:
        self.job(1)
        self.todo(TODO_OPEN)
        self.assertIn("3", self.refused("task", "review", "start"), "before the completion point a check of the whole result waits for the steps")
        self.deliver("--todo-open", "the person tells the team")
        package = (self.folder() / "REVIEW" / "round-001" / "package.md").read_text(encoding="utf-8")
        self.assertIn("tell the team", package)
        self.assertNotIn("read the note", package)

    def test_the_second_pass_of_two_can_be_asked_for_with_the_steps_still_open(self) -> None:
        self.job(2)
        self.todo(TODO_OPEN)
        self.deliver("--todo-open", "the person tells the team")
        self.answer(PASS)
        self.check(PASS)
        self.stop()
        self.assertEqual(self.why(), "accept")

    def test_work_that_passed_or_needs_no_check_is_delivered_as_before(self) -> None:
        self.job(1)
        self.check(PASS)
        self.deliver()
        self.assertEqual(self.rounds(), 1)
        self.stop()
        self.assertEqual(self.why(), "accept")

    def test_a_delivery_of_failed_work_says_so_and_opens_nothing(self) -> None:
        self.job(1)
        self.check(FAIL)
        done = self.deliver()
        self.assertTrue(done["delivered"])
        self.assertIn("verdict.md", done["next"])
        self.assertEqual(self.rounds(), 1)

    def test_checks_used_up_do_not_stop_a_delivery(self) -> None:
        self.job(1)
        for number in range(3):
            self.result(f"v{number}")
            self.check(FAIL)
        self.result("last")
        self.assertTrue(self.deliver()["delivered"])
        self.assertEqual(self.rounds(), 3)
        self.stop()
        self.assertEqual(self.why(), "review", "the person decides: more checks or none")


class DeliveryFollowsTheWorkTests(CompletionCase):
    """Row 6: a question takes no delivery away for good; changed work does."""

    def delivered(self, number: int = 0) -> None:
        self.job(number)
        self.deliver()
        if number:
            self.answer(PASS)
        self.stop()
        self.assertEqual(self.why(), "accept")

    def test_after_a_question_the_task_waits_for_the_accept_again(self) -> None:
        for number in (0, 1):
            with self.subTest(checks=number):
                self.setUp() if number else None
                self.delivered(number)
                for _ in range(2):
                    self.say(ANSWER)
                    self.assertNotEqual(self.why(), "accept", "while the agent answers nothing can be accepted")
                    self.assertEqual(self.stop(), {})
                    self.assertEqual(self.why(), "accept")
                self.assertIn("RCA.md", self.data()["deliver"]["summary"])

    def test_changed_work_needs_a_new_delivery_and_the_prompt_said_so(self) -> None:
        self.delivered()
        text = self.say("not yet: the second part is thin").get("additionalContext", "")
        self.assertIn(messages.text("task.delivered.before", command="harness"), text)
        self.result("v2")
        self.handover()
        self.assertEqual(self.stop(), {})
        self.assertEqual(self.why(), "stopped")
        text = self.say(ANSWER).get("additionalContext", "")
        self.assertIn(messages.text("task.delivered.changed", command="harness"), text, "the delivery no longer stands: it is told to deliver again")
        self.stop()
        self.assertEqual(self.why(), "stopped", "the old delivery does not come back over changed work")
        self.deliver()
        self.stop()
        self.assertEqual(self.why(), "accept")

    def test_a_second_message_in_the_same_turn_does_not_bless_the_change(self) -> None:
        self.delivered()
        self.say("not yet")
        self.result("v2")
        self.assertIn(messages.text("task.delivered.changed", command="harness"), self.say("and one more thing").get("additionalContext", ""))
        self.stop()
        self.assertEqual(self.why(), "stopped")

    def test_the_files_that_are_no_result_do_not_count_as_a_change(self) -> None:
        self.delivered()
        self.say(ANSWER)
        (self.folder() / "LOG.md").write_text("a line\n", encoding="utf-8")
        self.handover()
        self.stop()
        self.assertEqual(self.why(), "accept")

    def test_the_delivery_does_not_outlive_the_round(self) -> None:
        self.delivered()
        self.say(ANSWER)
        self.cli_json("task", "close", "--task", "job")
        self.assertNotIn("deliver_taken", self.data())

    def test_a_run_the_person_owes_comes_first(self) -> None:
        self.delivered()
        self.say("I will run it on DEV")
        self.cli_json("task", "handoff", "run", "--env", "DEV", "--what", "run the query")
        self.stop()
        self.assertEqual(self.why(), "run")


@unittest.skipUnless(GIT, "git is not installed")
class DryRunCase(TaskCase):
    """A development task with one changed file of a target repository."""

    def work(self, plan: str = PLAN + SELF_TEST, checks: int = 1, record: bool = True) -> None:
        self.new()
        self.write_plan(plan)
        self.approve_plan()
        self.commit_message()
        self.fetch("repo_b/src/a.sql")
        self.dev("repo_b/src/a.sql", "select 1, 2;\n")
        if record:
            self.self_test()
        (self.task / "TODO.md").write_text("# TODO\n\n- [x] write the code\n- [x] self-test on DEV\n- [ ] promote\n", encoding="utf-8")
        self.prompt(f"[review]={checks} go on")

    def self_test(self, shift: float = 5) -> None:
        path = self.task / "RUNS" / "DEV" / "results.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("2 rows\n", encoding="utf-8")
        os.utime(path, (time.time() + shift, time.time() + shift))

    def dry(self, ok: bool = True) -> Any:
        return self.run_cli("task", "promote", "--dry-run", ok=ok)

    def answer(self, text: str) -> None:
        self.assertEqual(self.hook(pre_tool("sess-main", "Agent", AGENT)), {})
        self.hook(post_tool("sess-main", "Agent", AGENT, text))

    def rounds(self) -> int:
        return len((self.data().get("review") or {}).get("rounds") or [])


class DryRunOpensTheCheckTests(DryRunCase):
    """Rows 4 and 5: the last step of the plan is the promote itself; the check comes before it."""

    def test_the_dry_run_opens_the_check_with_the_promote_step_still_open(self) -> None:
        self.work()
        found = self.dry()
        self.assertFalse(found["dry_run"], "no promote plan yet")
        self.assertIn("round-001/package.md", found["next"])
        self.assertEqual(self.data()["promote"]["state"], "none")
        package = (self.root / found["package"]).read_text(encoding="utf-8")
        self.assertIn(messages.text("review.package.open_steps").split("\n")[0], package)
        self.answer(PASS)
        self.assertIn("promote --dry-run", self.run_cli("task", "review", "status")["next"])
        made = self.dry()
        self.assertTrue(made["dry_run"])
        self.assertEqual((self.data()["promote"]["state"], self.rounds()), ("dry_run", 1))

    def test_after_a_fail_the_fix_is_checked_with_the_step_still_open(self) -> None:
        self.work()
        self.dry()
        self.answer(FAIL_CODE)
        self.assertIn("verdict.md", self.dry(ok=False)["stderr"], "nothing changed: no new check")
        self.assertEqual(self.rounds(), 1)
        self.dev("repo_b/src/a.sql", "select 1, 2, 3;\n")
        started = self.run_cli("task", "review", "start")
        self.assertEqual(started["round"], 2)
        self.answer(PASS)
        self.assertTrue(self.dry()["dry_run"])

    def test_a_dry_run_while_the_check_is_open_names_the_same_check(self) -> None:
        self.work()
        self.dry()
        self.assertEqual(self.dry()["round"], 1)
        self.assertEqual(self.rounds(), 1)

    def test_a_change_after_the_plan_was_made_is_checked_and_the_dry_run_is_named_again(self) -> None:
        self.work()
        self.dry()
        self.answer(PASS)
        self.assertTrue(self.dry()["dry_run"])
        self.dev("repo_b/src/a.sql", "select 1, 2, 3;\n")
        self.self_test(10)
        self.assertEqual(self.dry()["round"], 2)
        self.answer(PASS)
        self.assertIn("promote --dry-run", self.run_cli("task", "review", "status")["next"])

    def test_the_stop_before_the_dry_run_asks_for_nothing(self) -> None:
        self.work()
        self.assertNotIn("review start", str(self.hook(payload("Stop", "sess-main"))))
        self.assertEqual(self.rounds(), 0)


class SelfTestFirstTests(DryRunCase):
    """Row 7: the line `Self-test on DEV:` of the plan is read."""

    def test_no_record_no_check(self) -> None:
        for plan in (PLAN + SELF_TEST, PLAN):
            with self.subTest(plan[-30:]):
                self.setUp() if plan is PLAN else None
                self.work(plan, record=False)
                text = self.dry(ok=False)["stderr"]
                self.assertIn("RUNS/DEV", text)
                self.assertIn("task handoff run", text)
                self.assertEqual(self.rounds(), 0)
                self.self_test()
                self.assertEqual(self.dry()["round"], 1)

    def test_a_delivery_before_the_promote_asks_for_the_same_self_test(self) -> None:
        self.work(record=False)
        words = ("task", "deliver", "--summary", "the column is added", "--todo-open", "the promote is next")
        found = self.run_cli(*words)
        self.assertTrue(found["delivered"])
        self.assertIn("RUNS/DEV", found["next"])
        self.assertEqual(self.rounds(), 0)
        self.self_test(-600)
        self.assertIn("DEV/repo_b/src/a.sql", self.run_cli(*words)["next"])
        self.assertEqual(self.rounds(), 0)
        self.self_test()
        self.assertIn("round-001/package.md", self.run_cli(*words)["next"])
        self.assertEqual(self.rounds(), 1)

    def test_every_check_of_test_md_skipped_opens_the_check_too(self) -> None:
        self.work(record=False)
        self.dry(ok=False)
        (self.task / "TEST.md").write_text("# Tests\n\n## Row count\n- Expected: 2 rows\n- Result: SKIPPED, the user said so\n", encoding="utf-8")
        self.assertEqual(self.dry()["round"], 1)

    def test_a_self_test_the_user_said_not_to_run_opens_the_check_and_the_package_says_so(self) -> None:  # the plan stays as approved: no second approval
        self.work(record=False)
        self.assertIn("--skipped", self.dry(ok=False)["stderr"])
        found = self.run_cli("task", "deliver", "--summary", "the column is added", "--todo-open", "the promote is next", "--skipped", "DEV: no access today")
        self.assertIn("round-001/package.md", found["next"])
        self.assertEqual(self.data()["not_run"]["DEV"]["why"], "no access today")
        self.assertFalse((self.task / "RUNS").exists() and any((self.task / "RUNS").rglob("*")), "nothing is recorded as a run")
        self.assertIn("- DEV: no access today", (self.root / self.dry()["package"]).read_text(encoding="utf-8"))
        self.answer(PASS)
        self.assertTrue(self.dry()["dry_run"])

    def test_the_skip_of_a_self_test_older_than_the_code_counts_and_a_skip_of_another_environment_does_not(self) -> None:
        self.work(record=False)
        self.self_test(shift=-600)
        words = ("task", "deliver", "--summary", "the column is added", "--todo-open", "the promote is next", "--skipped")
        self.run_cli(*words, "IST: later")
        self.assertEqual((self.rounds(), self.data().get("not_run")), (0, None))
        self.run_cli(*words, "DEV: the change after it is a comment")
        self.assertEqual(self.rounds(), 1)

    def test_a_record_older_than_the_code_is_no_record_of_this_code(self) -> None:
        self.work(record=False)
        self.self_test(shift=-600)
        self.assertIn("DEV/repo_b/src/a.sql", self.dry(ok=False)["stderr"])
        self.assertEqual(self.rounds(), 0)
        self.self_test()
        self.assertEqual(self.dry()["round"], 1)

    def test_a_plan_that_says_skipped_needs_no_record(self) -> None:
        self.work(PLAN + SKIPPED, record=False)
        self.assertEqual(self.dry()["round"], 1)

    def test_every_check_the_person_skipped_in_test_md_needs_no_record(self) -> None:
        self.work(record=False)
        check = "## Row count\n\nExpected: 2\nResult: {}\n\n## Load on IST\n\nResult: IST, the job runs there only\n"
        for result in ("SKIPPED, no time", "PASS"):  # the agent's own skip, or a pass with no run behind it
            (self.task / "TEST.md").write_text(check.format(result), encoding="utf-8")
            self.assertIn("RUNS/DEV", self.dry(ok=False)["stderr"], result)
        (self.task / "TEST.md").write_text("## Load on IST\n\nResult: IST, the job runs there only\n", encoding="utf-8")
        self.assertIn("RUNS/DEV", self.dry(ok=False)["stderr"], "left for IST by the agent alone")
        (self.task / "TEST.md").write_text(check.format("SKIPPED, the user said so"), encoding="utf-8")
        self.assertEqual(self.dry()["round"], 1)

    def test_a_fix_after_a_fail_is_the_reviewers_to_judge_and_the_package_says_the_record_is_older(self) -> None:
        self.work()
        self.dry()
        self.answer(FAIL_CODE)
        later = time.time() + 60
        os.utime(self.dev("repo_b/src/a.sql", "select 1, 2; -- one more word\n"), (later, later))
        self.assertIn("DEV/repo_b/src/a.sql", self.dry(ok=False)["stderr"], "the dry run says the work is finished and tested: that needs a run of this code")
        self.assertEqual(self.rounds(), 1)
        started = self.run_cli("task", "review", "start")
        package = (self.root / started["package"]).read_text(encoding="utf-8")
        self.assertIn(messages.text("review.package.selftest_old", files="`DEV/repo_b/src/a.sql`"), package)

    def test_the_ways_a_plan_writes_the_line(self) -> None:
        self.work(record=False)
        for line in ("Self-test on DEV: skipped, because x", "- **Self-test on DEV:** skipped, because x", "- [ ] Self-test on DEV: skipped", "1. Self-test on DEV: Skipped: x", "## Self-test on DEV: (skipped, x)",
                     "Self-test on DEV\uff1a`skipped`", "- Self-test on DEV: \u8df3\u8fc7\uff0c x"):
            with self.subTest(line):
                (self.task / "PLAN.md").write_text(f"# Plan\n\n{line}\n", encoding="utf-8")
                self.assertTrue(completion.skipped(self.root, TASK))
        for line in ("Self-test on DEV: run load.sql, skipped rows are fine", "Self-test on DEV:\nskipped", "the self-test on DEV: skipped"):
            with self.subTest(line):
                (self.task / "PLAN.md").write_text(f"# Plan\n\n{line}\n", encoding="utf-8")
                self.assertFalse(completion.skipped(self.root, TASK))

    def test_with_the_checks_off_the_dry_run_goes_on_and_says_there_is_no_record(self) -> None:
        self.work(checks=0, record=False)
        found = self.dry()
        self.assertTrue(found["dry_run"])
        self.assertIn("RUNS/DEV", found["next"])


if __name__ == "__main__":
    unittest.main()
