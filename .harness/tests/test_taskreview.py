"""Independent checks of a task, `[review]=n` (B26, M11-5), and the snapshots at the gates (M11-10)."""

from __future__ import annotations

import io
import hashlib
import json
import os
import re
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional

from support import payload, post_tool, pre_tool, slash, subagent_start, subagent_stop
from taskcase import TASK, TaskCase
from test_tasklife import BASE, S1, S2, LifeCase

from core import approval, tasks
from modules.task import task as task_ops
from modules.task import taskreview, tasksnap

MANIFEST_NAME = tasksnap.MANIFEST
from modules.task.common import CommandError
from support import GIT

JOB = f"{BASE}/job"
AGENT = {"name": "reviewer", "agent_type": "reviewer", "prompt": "检查评审包", "description": "check"}
PASS = "VERDICT: PASS\n- RCA.md:1 根因有日志支撑 | 依据：REQ.md:8"
FAIL = "VERDICT: FAIL\n- RCA.md:1 根因没有证据 | 依据：REQ.md:8"


class MarkerTests(unittest.TestCase):
    def test_the_number_is_read_anywhere_in_the_prompt(self) -> None:
        cases = {"[review]=2 查订单": 2, "查订单 [Review] = 1": 1, "[review]=0": 0, "[review]＝3": 3, "没有标记": None, "[review] 2": None, "[review]=": None}
        for text, expected in cases.items():
            with self.subTest(text):
                self.assertEqual(taskreview.marker(text), expected)

    def test_the_old_markers_mean_nothing(self) -> None:
        for text in ("[verify] x", "x [No-Verify]", "[L2] /l1 x"):
            self.assertIsNone(taskreview.marker(text))

    def test_the_first_line_decides_the_verdict(self) -> None:
        self.assertEqual(taskreview.parse_verdict("**VERDICT: PASS**\n- ok"), "PASS")
        self.assertEqual(taskreview.parse_verdict("\nverdict：fail"), "FAIL")
        self.assertEqual(taskreview.parse_verdict("looks fine"), "unknown")

    def test_a_sentence_before_the_verdict_does_not_lose_it(self) -> None:
        self.assertEqual(taskreview.parse_verdict("我读完了评审包。\n\nVERDICT: FAIL\n- a.sql:1 x | 依据：REQ.md:3"), "FAIL")
        self.assertEqual(taskreview.parse_verdict("one\ntwo\nVERDICT: PASS"), "PASS")
        self.assertEqual(taskreview.parse_verdict("one\ntwo\nthree\nVERDICT: PASS"), "unknown")  # far down it is a quote, not the verdict
        self.assertEqual(taskreview.parse_verdict("上一次的结论是 VERDICT: FAIL，这次看过了"), "unknown")


class ReviewCase(LifeCase):
    def say(self, text: str, session: str = S1) -> Dict[str, Any]:
        return self.hook(payload("UserPromptSubmit", session, prompt=text))

    def job(self, number: int = 1, kind: str = "rca", result: bool = True) -> None:
        """A task with `[review]=number` and, unless told otherwise, a result to check."""
        self.say(f"[review]={number} 查订单延迟")
        self.new("job", kind)
        if result:
            self.result("v1")

    def result(self, text: str, name: str = "RCA.md") -> None:
        path = self.folder() / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n", encoding="utf-8")

    def handover(self) -> None:
        """TASK.md brought up to date, as the agent does before it stops: else Stop asks for that."""
        path = self.folder() / "TASK.md"
        path.write_text(re.sub(r"(?m)^(- \*\*[^*]+\*\*\s*[:\uff1a]\s*)<[^>]+>\s*$", r"\1written", path.read_text(encoding="utf-8")), encoding="utf-8")

    def start(self, checkpoint: Optional[int] = None) -> Dict[str, Any]:
        return self.cli_json("task", "review", "start", *(["--checkpoint", str(checkpoint)] if checkpoint is not None else []))

    def call(self, session: str = S1, agent: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        return self.hook(pre_tool(session, "Agent", agent or AGENT))

    def answer(self, text: str, session: str = S1) -> None:
        self.hook(post_tool(session, "Agent", AGENT, text))

    def check(self, text: str = PASS, checkpoint: Optional[int] = None) -> Dict[str, Any]:
        """One whole check: start, call, answer. `checkpoint`: a plan with steps still open (1.9.6) is checked at a checkpoint."""
        started = self.start(checkpoint)
        self.assertEqual(self.call(), {})
        self.answer(text)
        return started

    def status(self) -> Dict[str, Any]:
        return self.cli_json("task", "review", "status")

    def stop(self, session: str = S1, active: bool = False) -> Dict[str, Any]:
        return self.hook(payload("Stop", session, stop_hook_active=active))

    def review_state(self) -> Dict[str, Any]:
        return self.data()["review"]

    def person(self, action: Any, *arguments: Any) -> Dict[str, Any]:
        digest = tasksnap.results_digest(self.root, JOB)
        return action(self.root, JOB, *arguments, reader=lambda _prompt: approval.code_of(digest), interactive=True, out=io.StringIO())


class SwitchTests(ReviewCase):
    def test_a_marker_in_the_prompt_that_makes_the_task_sets_n(self) -> None:
        self.job(2)
        self.assertEqual(self.review_state()["n"], 2)
        self.assertIn("review", [item["what"] for item in self.data()["events"]])

    def test_a_marker_in_a_later_prompt_changes_n_and_it_holds_without_one(self) -> None:
        self.new()
        self.assertNotIn("review", self.data())
        self.say("[review]=1 继续")
        self.assertEqual(self.review_state()["n"], 1)
        self.say("继续")
        self.assertEqual(self.review_state()["n"], 1)
        self.say("[review]=0 不查了")
        self.assertEqual(self.review_state()["n"], 0)

    def test_n_is_capped_by_the_policy(self) -> None:
        self.job(9)
        self.assertEqual(self.review_state()["n"], 5)
        self.say("[review]=8")
        self.assertEqual(self.review_state()["n"], 5)

    def test_only_the_user_sets_it(self) -> None:
        self.job(0)
        self.hook(subagent_start(S1, "reviewer"))
        self.say("[review]=3 model text", session="child")
        self.assertEqual(self.review_state()["n"], 0)

    def test_the_example_in_a_skill_does_not_switch_checks_on(self) -> None:
        """Hand test 2026-11-04: the board's Go on in a new chat sends `/harness-my-task …`; the hook got the skill's text with its `[review]=1` and the task picked it up as n=1."""
        example = 'End your reply with: "For an independent check, write `[review]=1` in your next message."'
        self.new()
        self.say(slash("harness-my-task", "Go on with the task job.", example), session=S2)
        self.open(session=S2)
        self.say(slash("harness-my-task", "", example), session=S2)
        self.assertNotIn("review", self.data())
        self.assertNotIn("review", [item["what"] for item in self.data()["events"]])

    def test_a_marker_the_person_writes_after_a_slash_command_counts(self) -> None:
        self.say(slash("harness-my-task", "[review]=2 a new task to check orders", "Write `[review]=1`."))
        self.new()
        self.assertEqual(self.review_state()["n"], 2)
        self.say(slash("harness-my-task", "go on [review]=0", "Write `[review]=1`."))
        self.assertEqual(self.review_state()["n"], 0)

    def test_every_prompt_of_the_task_says_where_the_checks_stand(self) -> None:
        self.job(2)
        context = self.say("继续")["additionalContext"]
        self.assertIn("要连续通过 2 次", context)
        self.assertIn("现在 0 次，已查 0 次，上限 4 次", context)
        self.assertNotIn("没有接着任务时不能调用子 agent", context)

    def test_without_checks_the_prompt_says_nothing_about_them(self) -> None:
        self.new()
        self.assertNotIn("要连续通过", self.say("继续")["additionalContext"])


class OffTests(ReviewCase):
    def test_nothing_is_checked_and_nothing_is_asked(self) -> None:
        self.new()
        self.result("v1")
        self.assertIn("没有开启独立检查", self.refused("task", "review", "start"))
        denied = self.call()
        self.assertEqual(denied["permissionDecision"], "deny")
        self.assertNotIn("[review]=", denied["permissionDecisionReason"])
        self.assertIn("Subagents", denied["permissionDecisionReason"])
        self.assertEqual(self.stop(), {})
        self.assertEqual(self.status()["n"], 0)


class CheckTests(ReviewCase):
    def test_start_makes_the_package_and_the_snapshot_and_opens_the_round(self) -> None:
        self.job()
        result = self.start()
        self.assertEqual((result["round"], result["n"], result["passes"], result["checks_used"], result["checks_limit"]), (1, 1, 0, 0, 3))
        self.assertEqual(result["package"], f"{JOB}/REVIEW/round-001/package.md")
        self.assertIn("reviewer", result["next"])
        self.assertIn("不要写你的思路", result["next"])
        package = (self.root / result["package"]).read_text(encoding="utf-8")
        self.assertIn("第 1 次检查。做完整的检查", package)
        self.assertIn(f"{JOB}/REQ.md", package)
        self.assertIn(f"| {JOB}/RCA.md |", package)
        self.assertNotIn("TASK.md |", package)
        self.assertNotIn("LOG.md |", package)
        listed = json.loads((self.root / result["snapshot"] / MANIFEST_NAME).read_text(encoding="utf-8"))["files"]  # the snapshot lists the work by sha256, it does not copy it (1.8.9)
        self.assertEqual({item["path"]: item["sha256"] for item in listed}["RCA.md"], hashlib.sha256(b"v1\n").hexdigest())
        self.assertFalse((self.root / result["snapshot"] / "files" / "RCA.md").exists())
        self.assertEqual(self.status()["pending_round"], 1)

    def test_the_package_of_a_test_task_names_its_guide_as_the_requirement(self) -> None:
        """2026-12-21: a test task has no REQ.md and no plan: the cases of its guide are what is judged."""
        self.job(1, kind="test", result=False)
        (self.folder() / "TEST-GUIDE.md").write_text("# Guide\n\n## IST\n\n### Cases\n\n- one\n", encoding="utf-8")
        self.result("**Verdict for IST: PASS**", "TEST/results-IST.md")
        package = (self.root / self.start()["package"]).read_text(encoding="utf-8")
        self.assertIn(f"- {JOB}/TEST-GUIDE.md", package)
        self.assertNotIn(f"{JOB}/REQ.md", package)
        self.assertNotIn(f"{JOB}/PLAN.md", package)

    def test_the_package_says_an_unconfirmed_requirement_is_not_a_problem(self) -> None:
        """Windows round, W7: the reviewer failed two checks over the "用户确认" line, which only the person can fill in."""
        self.job()
        req = self.folder() / "REQ.md"
        self.assertIn("还没确认 / yyyy-mm-dd 已确认", req.read_text(encoding="utf-8"))  # the template, as `task new` leaves it
        self.assertIs(taskreview.req_confirmed(self.root, JOB), False)
        package = (self.root / self.start()["package"]).read_text(encoding="utf-8")
        self.assertIn(f"{JOB}/REQ.md 的“用户确认”一行还没填", package)
        self.assertIn("不要因此判 FAIL", package)
        self.answer(FAIL)
        req.write_text(req.read_text(encoding="utf-8").replace("<还没确认 / yyyy-mm-dd 已确认>", "2026-10-12 已确认"), encoding="utf-8")
        self.assertIs(taskreview.req_confirmed(self.root, JOB), True)
        self.assertNotIn("用户确认", (self.root / self.start()["package"]).read_text(encoding="utf-8"))  # confirmed: nothing to say
        req.unlink()
        self.assertIsNone(taskreview.req_confirmed(self.root, JOB))

    def test_nothing_to_check_is_refused(self) -> None:
        self.job(result=False)
        self.assertIn("还没有可以检查的成果", self.refused("task", "review", "start"))

    def test_a_task_that_changes_a_repository_has_nothing_to_check_before_dev_holds_a_file(self) -> None:
        self.job(kind="dev", result=False)
        self.result("# plan\n\nConnections: none", "PLAN.md")
        self.result("# TODO\n\n- [ ] 改 a.sql", "TODO.md")  # the plan's steps: a plan with none is told at Stop (test_files_stop), which is not what this test is about
        self.assertIn("还没有可以检查的成果", self.refused("task", "review", "start"))
        self.assertEqual(self.stop(), {})

    def test_the_reviewer_cannot_be_called_before_a_check_is_open(self) -> None:
        self.job()
        denied = self.call()
        self.assertEqual(denied["permissionDecision"], "deny")
        self.assertIn("task review start", denied["permissionDecisionReason"])
        self.start()
        self.assertEqual(self.call(), {})

    def test_no_other_subagent_may_be_called_in_a_task(self) -> None:
        self.job()
        self.start()
        for name in ("builder", "explore", ""):
            with self.subTest(name):
                denied = self.call(agent={**AGENT, "name": name, "agent_type": name})
                self.assertEqual(denied["permissionDecision"], "deny")
                self.assertIn("只能调用子 agent `reviewer`", denied["permissionDecisionReason"])

    def test_the_reviewer_is_told_where_its_package_is(self) -> None:
        self.job()
        self.assertEqual(self.hook(subagent_start(S1, "reviewer")), {})  # no check open: nothing to say
        self.start()
        context = self.hook(subagent_start(S1, "reviewer"))["additionalContext"]
        self.assertIn(f"{JOB}/REVIEW/round-001/package.md", context)

    def test_a_pass_is_stored_as_it_was_said_and_counts(self) -> None:
        self.job()
        self.check(PASS)
        self.assertEqual((self.root / JOB / "REVIEW" / "round-001" / "verdict.md").read_text(encoding="utf-8"), PASS + "\n")
        info = self.status()
        self.assertEqual((info["passes"], info["checks_used"], info["last_verdict"], info["pending_round"]), (1, 1, "PASS", None))
        self.assertIn("已经连续通过 1 次", info["next"])
        self.assertIn("已经连续通过", self.refused("task", "review", "start"))
        row = [item for item in self.session_log(S1) if item.get("kind") == "task-review"][0]
        self.assertEqual((row["judge"], row["verdict"]), ("reviewer", "PASS"))

    def test_a_fail_is_fixed_and_checked_again_with_the_old_problems_attached(self) -> None:
        self.job()
        self.check(FAIL)
        info = self.status()
        self.assertEqual((info["passes"], info["checks_used"]), (0, 1))
        self.assertIn(f"{JOB}/REVIEW/round-001/verdict.md", info["next"])
        self.result("v2")
        second = self.check(PASS)
        package = (self.root / second["package"]).read_text(encoding="utf-8")
        self.assertIn("第 2 次检查（第 2 次及以后）", package)
        self.assertIn("只报影响正确性的问题", package)
        self.assertIn("上一次的问题", package)
        self.assertIn("> - RCA.md:1 根因没有证据", package)
        self.assertEqual(self.status()["passes"], 1)

    def test_an_answer_without_a_verdict_is_a_check_but_not_a_pass(self) -> None:
        self.job()
        self.check("看起来没问题")
        info = self.status()
        self.assertEqual((info["passes"], info["checks_used"], info["last_verdict"]), (0, 1, "unknown"))

    def test_starting_twice_keeps_one_round_and_takes_the_result_as_it_is_now(self) -> None:
        self.job()
        self.start()
        self.result("v2")
        again = self.start()
        self.assertEqual(again["round"], 1)
        self.assertEqual(len(self.review_state()["rounds"]), 1)
        self.assertEqual(self.review_state()["rounds"][0]["digest"], tasksnap.results_digest(self.root, JOB))

    def test_an_answer_with_no_check_open_changes_nothing(self) -> None:
        self.job()
        self.answer(PASS)
        self.assertEqual(self.status()["checks_used"], 0)
        self.assertFalse((self.root / JOB / "REVIEW").exists())

    def test_the_agent_cannot_write_the_verdict_or_a_snapshot(self) -> None:
        self.job()
        self.check(FAIL)
        for name in ("REVIEW/round-001/verdict.md", "REVIEW/round-002/verdict.md", "SNAPSHOT/x/manifest.json"):
            self.assertEqual(self.write(f"{JOB}/{name}")["permissionDecision"], "deny", name)


class CountTests(ReviewCase):
    def test_two_passes_in_a_row_are_needed_for_n_two(self) -> None:
        self.job(2)
        self.check(PASS)
        self.assertEqual(self.status()["passes"], 1)
        self.assertIn("还差 1 次通过", self.status()["next"])
        second = self.check(PASS)
        self.assertEqual(self.status()["passes"], 2)
        self.assertIn("第 2 次检查", (self.root / second["package"]).read_text(encoding="utf-8"))
        self.assertNotIn("上一次的问题", (self.root / second["package"]).read_text(encoding="utf-8"))

    def test_a_change_after_a_pass_starts_the_count_again(self) -> None:
        self.job(2)
        self.check(PASS)
        self.result("v2")
        self.assertEqual(self.status()["passes"], 0)
        self.check(PASS)
        self.assertEqual(self.status()["passes"], 1)

    def test_a_fail_between_two_passes_breaks_the_row(self) -> None:
        self.job(2)
        for answer in (PASS, FAIL):
            self.check(answer)
        self.result("v2")
        self.check(PASS)
        self.assertEqual(self.status()["passes"], 1)

    def test_the_requirement_and_the_plan_are_part_of_what_was_checked(self) -> None:
        self.job()
        self.check(PASS)
        self.result("新的条件", "REQ.md")
        self.assertEqual(self.status()["passes"], 0)

    def test_the_progress_files_are_not(self) -> None:
        self.job()
        self.check(PASS)
        for name in ("TASK.md", "LOG.md", "TODO.md"):
            self.result("progress", name)
        self.assertEqual(self.status()["passes"], 1)

    def test_at_the_limit_the_agent_is_told_to_stop_and_the_person_may_allow_more(self) -> None:
        self.job()
        for _ in range(3):
            self.check(FAIL)
            self.result(str(time.time()))
        text = self.refused("task", "review", "start")
        self.assertIn("已经查了 3 次，上限是 3 次", text)
        self.assertNotIn("增加检查次数", text)  # no button name: the board shows the decision
        self.assertIn("由用户决定", text)
        self.assertIn("你都做不了", text)
        self.handover()
        self.assertEqual(self.stop(), {})  # nothing more to ask of the agent: the person decides
        result = self.person(taskreview.extend, 2)
        self.assertEqual(result["checks_limit"], 5)
        self.check(PASS)
        self.assertEqual(self.status()["passes"], 1)

    def test_extend_and_waive_are_the_persons(self) -> None:
        self.job()
        self.check(FAIL)
        self.assertIn("不由 agent 运行", self.refused("task", "review", "extend"))
        self.assertIn("不由 agent 运行", self.refused("task", "review", "waive"))
        with self.assertRaises(CommandError):
            taskreview.waive(self.root, JOB, reader=lambda _prompt: "wrong", interactive=True, out=io.StringIO())
        self.assertFalse(self.status()["waived"])

    def test_a_new_round_of_the_task_starts_the_count_again(self) -> None:
        self.job()
        self.check(PASS)
        with task_ops.locked(self.root, JOB) as data:
            data["round"] = 2
        info = self.status()
        self.assertEqual((info["passes"], info["checks_used"]), (0, 0))


class StopTests(ReviewCase):
    """A Stop asks for no check (2026-12-16): the harness opens it at the completion point, `test_completion.py`."""

    def test_with_or_without_the_passes_it_may_stop(self) -> None:
        self.job()
        self.assertEqual(self.stop(), {})
        self.say("继续")
        self.check(PASS)
        self.hook(post_tool(S1, "Write", {"path": f"{self.base}/{JOB}/TASK.md", "file_text": "x"}))
        self.assertEqual(self.stop(), {})

    def test_the_task_file_reminder_says_nothing_of_the_check(self) -> None:
        self.job()
        self.hook(post_tool(S1, "Write", {"path": f"{self.base}/{JOB}/RCA.md", "file_text": "x"}))
        reason = self.stop()["reason"]
        self.assertNotIn("task review start", reason)
        self.assertIn("TASK.md", reason)


class AfterTests(ReviewCase):
    """Checks of a closed task, after the close (1.8.18): the task stays closed, no new round, a FAIL is only recorded."""

    def closed(self) -> None:
        self.job(0)
        self.cli_json("task", "close", "--task", "job")

    def after(self, session: str = S1) -> Dict[str, Any]:
        return self.cli_json("task", "review", "after", "job", "--session-id", session)

    def after_check(self, text: str = PASS) -> Dict[str, Any]:
        started = self.cli_json("task", "review", "start", "--task", "job")
        self.assertEqual(self.call(), {})
        self.answer(text)
        return started

    def test_a_closed_task_is_checked_twice_and_stays_closed(self) -> None:
        self.closed()
        before = self.data()
        prompt = self.say("[review]=2 给已关闭的 job 做独立检查")
        self.assertIn("task review after", json.dumps(prompt, ensure_ascii=False))  # the rule leads to the check after the close, not to `task open`
        bound = self.after()
        self.assertEqual((bound["n"], bound["passes"], bound["after"]), (2, 0, True))
        started = self.after_check()
        self.assertTrue(started["after"])
        self.assertIn("--task job", started["next"])
        self.assertIn("这次是关闭以后的检查", (self.root / started["package"]).read_text(encoding="utf-8"))
        self.after_check()
        data = self.data()
        self.assertEqual((data["status"], data["round"], data["review"]["n"]), ("closed", before["round"], 0))  # the task's own checks are untouched
        self.assertEqual([(item["verdict"], item.get("after")) for item in data["review"]["rounds"]], [("PASS", True), ("PASS", True)])
        self.assertEqual(data["review"]["after"]["n"], 2)
        self.assertTrue((self.folder() / "REVIEW" / "round-002" / "verdict.md").is_file())
        info = self.cli_json("task", "review", "status", "--task", "job")
        self.assertEqual((info["n"], info["passes"], info["checks_used"]), (2, 2, 2))
        self.assertIn("通过了用户要求的 2 次检查", info["next"])
        self.assertEqual(taskreview.dots(data)["total"], 0)  # the board's dots of the work do not count them
        self.assertIn("2 次事后检查", self.refused("task", "review", "start", "--task", "job"))

    def test_the_page_and_the_report_keep_them_apart_from_the_task_s_own_checks(self) -> None:
        from modules.task import task_report, taskdesk, taskstages

        self.closed()
        self.say("[review]=2 查 job")
        self.after()
        self.after_check()
        data = self.data()
        page = taskdesk.reviews(self.root, JOB, data)
        self.assertEqual((page["n"], page["rounds"]), (0, []))
        self.assertEqual((page["after"]["n"], page["after"]["passes"], page["after"]["used"], [item["number"] for item in page["after"]["rounds"]]), (2, 1, 1, [1]))
        self.assertIsNone(taskstages.reviewer(self.root, JOB, data))  # the stage ribbon of the work has no checks
        text = task_report.render(self.root, JOB, data)
        self.assertIn("这一轮没有做过独立检查", text)
        self.assertIn("## 事后检查", text)
        self.assertIn(f"{JOB}/REVIEW/round-001/verdict.md", text.split("## 事后检查")[1])
        from modules.task import taskinsight

        self.assertEqual(taskinsight.review_rounds(data), [])

    def test_without_the_persons_n_nothing_starts_and_the_reviewer_is_refused(self) -> None:
        self.closed()
        self.say("给 job 做独立检查")
        self.assertIn("用户没有要求", self.refused("task", "review", "after", "job", "--session-id", S1))
        self.assertIn("用户没有要求", self.refused("task", "review", "start", "--task", "job"))
        self.assertEqual(self.call()["permissionDecision"], "deny")
        self.assertNotIn("after", self.data().get("review", {}))

    def test_the_marker_holds_for_the_turn_it_was_written_in_only(self) -> None:
        self.closed()
        self.say("[review]=1 查 job")
        self.say("好的，开始")  # a later prompt without the marker: the agent cannot use the earlier one
        self.assertIn("用户没有要求", self.refused("task", "review", "after", "job", "--session-id", S1))

    def test_the_reviewer_needs_an_open_round(self) -> None:
        self.closed()
        self.say("[review]=1 查 job")
        self.after()
        self.assertEqual(self.call()["permissionDecision"], "deny")

    def test_a_fail_is_only_recorded_and_the_person_is_pointed_at_a_fork(self) -> None:
        self.closed()
        self.say("[review]=1 查 job")
        self.after()
        self.after_check(FAIL)
        data = self.data()
        self.assertEqual((data["status"], data["round"]), ("closed", 1))
        self.assertEqual(data["review"]["rounds"][-1]["verdict"], "FAIL")
        info = self.cli_json("task", "review", "status", "--task", "job")
        self.assertIn("task fork", info["next"])
        self.assertIn("round-001/verdict.md", info["next"])

    def test_the_person_sets_n_of_a_closed_task_on_its_page(self) -> None:
        self.closed()
        found = taskreview.set_by_person(self.root, JOB, 3, interactive=True)
        self.assertEqual((found["n"], found["after"]), (3, True))
        data = self.data()
        self.assertEqual((data["review"]["n"], data["review"]["after"]["n"], data["review"]["after"]["set"]["by"]), (0, 3, "person"))
        self.say("查一下已关闭的 job")
        self.assertEqual(self.after()["n"], 3)  # no marker needed: the person set it

    def test_an_open_task_is_not_checked_this_way(self) -> None:
        self.job(0)
        self.say("[review]=1")
        self.assertIn("是打开的", self.refused("task", "review", "after", "job", "--session-id", S1))

    def test_picking_up_a_task_ends_the_check_after_the_close(self) -> None:
        self.closed()
        self.say("[review]=1 查 job")
        self.after()
        self.new("other")
        self.cli_json("task", "close", "--task", "other")
        self.cli_json("task", "review", "start", "--task", "job")
        self.assertEqual(self.call()["permissionDecision"], "deny")  # the session holds no check after the close any more


class SnapshotTests(ReviewCase):
    def test_what_is_a_result_and_what_is_not(self) -> None:
        yes = ("RCA.md", "REQ.md", "PLAN.md", "DEV/repo/a.sql", "TEST/case.md", "notes/x.md")
        no = ("TASK.md", "TODO.md", "LOG.md", ".task/task.json", "REQ/brd.md", "REF/log.txt", "REVIEW/round-001/verdict.md", "SNAPSHOT/a/manifest.json",
              "CHANGES.diff", "PROMOTE-PLAN.diff", "DEV_r1/repo/a.sql", "PLAN_r1.md", "_deleted/x", "READ/repo/a.sql", "OUT/ado/300105/20261116-211655-comment.md")
        self.assertEqual([name for name in yes if not tasksnap.is_result(name)], [])
        self.assertEqual([name for name in no if tasksnap.is_result(name)], [])

    def test_the_digest_follows_the_content_and_the_set_of_files(self) -> None:
        self.job()
        first = tasksnap.results_digest(self.root, JOB)
        self.result("v1")
        self.assertEqual(tasksnap.results_digest(self.root, JOB), first)
        self.result("v2")
        second = tasksnap.results_digest(self.root, JOB)
        self.assertNotEqual(second, first)
        self.result("more", "DESIGN.md")
        self.assertNotEqual(tasksnap.results_digest(self.root, JOB), second)

    def test_questions_md_is_not_a_result_but_dev_is(self) -> None:
        self.job()
        self.check(PASS)
        digest = tasksnap.results_digest(self.root, JOB)
        (self.folder() / "QUESTIONS.md").write_text("# Open questions\n\n- [x] Q1 (step 1) ok? | took: none | answer: yes\n", encoding="utf-8")
        self.assertEqual(tasksnap.results_digest(self.root, JOB), digest)
        self.assertFalse(tasksnap.is_result("QUESTIONS.md"))
        self.result("changed", "DEV/a.sql")
        self.assertNotEqual(tasksnap.results_digest(self.root, JOB), digest)

    def test_an_earlier_version_can_be_found_again(self) -> None:
        self.job()
        self.check(FAIL)
        self.result("v2")
        self.check(PASS)
        listed = self.cli_json("task", "snapshot", "list")["snapshots"]
        self.assertEqual([item["gate"] for item in listed], ["review-001", "review-002"])
        # A snapshot keeps the hash list, not copies of the work (1.8.9): each version is told by its sha256.
        hashes = [{item["path"]: item["sha256"] for item in json.loads((self.root / entry["snapshot"] / "manifest.json").read_text(encoding="utf-8"))["files"]}["RCA.md"] for entry in listed]
        self.assertEqual(hashes, [hashlib.sha256(b"v1\n").hexdigest(), hashlib.sha256(b"v2\n").hexdigest()])
        self.assertFalse((self.root / listed[0]["snapshot"] / "files" / "RCA.md").exists())

    def test_a_file_over_the_limit_is_listed_but_not_copied(self) -> None:
        path = self.root / ".harness" / "policies" / "task.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["snapshots"]["max_file_mb"] = 0.001
        path.write_text(json.dumps(data), encoding="utf-8")
        self.job()
        self.result("x" * 5000, "big.sql")
        taken = tasksnap.take(self.root, JOB, "plan")
        big = [item for item in taken["files"] if item["path"] == "big.sql"][0]
        self.assertFalse(big["copied"])
        self.assertTrue(big["sha256"])
        self.assertFalse((self.root / taken["snapshot"] / "files" / "big.sql").exists())
        self.assertFalse((self.root / taken["snapshot"] / "files" / "RCA.md").exists())  # only REQ.md and PLAN.md are copied (1.8.9)

    def test_a_snapshot_copies_req_and_plan_only_and_keeps_the_digest(self) -> None:
        self.job(result=False)
        for name, text in (("DEV/repo/a.py", "print(1)"), ("RUNS/DEV/results.md", "ok"), ("TEST/x.sql", "select 1;"), ("REQ.md", "# req"), ("PLAN.md", "# plan")):
            self.result(text, name)
        taken = tasksnap.take(self.root, JOB, "plan")
        target = self.root / taken["snapshot"]
        held = sorted(path.relative_to(target / "files").as_posix() for path in (target / "files").rglob("*") if path.is_file())
        self.assertEqual(held, ["PLAN.md", "REQ.md"])
        by_path = {item["path"]: item for item in taken["files"]}
        self.assertEqual(sorted(by_path), ["DEV/repo/a.py", "PLAN.md", "REQ.md", "RUNS/DEV/results.md", "TEST/x.sql"])
        self.assertTrue(all(len(item["sha256"]) == 64 for item in by_path.values()))
        self.assertEqual({path for path, item in by_path.items() if item["copied"]}, {"PLAN.md", "REQ.md"})
        old_way = hashlib.sha256("\n".join(f"{path}\t{by_path[path]['sha256']}" for path in sorted(by_path)).encode("utf-8")).hexdigest()
        self.assertEqual(taken["digest"], old_way)
        self.assertEqual(taken["digest"], tasksnap.results_digest(self.root, JOB))
        self.assertEqual(json.loads((target / "manifest.json").read_text(encoding="utf-8"))["digest"], old_way)

    def test_old_snapshots_go_and_the_newest_always_stays(self) -> None:
        self.job()
        old = self.root / tasksnap.take(self.root, JOB, "plan")["snapshot"]
        newest = self.root / tasksnap.take(self.root, JOB, "promote")["snapshot"]
        long_ago = time.time() - 30 * 86400
        os.utime(old, (long_ago - 60, long_ago - 60))
        os.utime(newest, (long_ago, long_ago))
        self.assertEqual(self.cli_json("task", "snapshot", "prune", "--dry-run")["removed"], [f"{JOB}/SNAPSHOT/{old.name}"])
        self.assertTrue(old.exists())
        self.cli_json("task", "snapshot", "prune")
        self.assertFalse(old.exists())
        self.assertTrue(newest.exists())

    def test_a_broken_policy_gives_the_defaults(self) -> None:
        (self.root / ".harness" / "policies" / "task.json").write_text("{ broken", encoding="utf-8")
        self.assertEqual(tasksnap.settings(self.root), tasksnap.DEFAULTS)
        self.assertEqual(taskreview.settings(self.root), taskreview.DEFAULTS)


class UndoneTests(ReviewCase):
    """A pass the work changed after counts no more (1.8.59). A task on the work PC ran a DEV job after its last pass: the run went into RUNS/, the
    pass was gone, the checks were used up, and every message said only "0 passes", sending the agent to a verdict that had passed."""

    def run_record(self, text: str = "count\n2310\n") -> Dict[str, Any]:
        given = self.folder() / "INBOX" / "given.txt"
        given.parent.mkdir(parents=True, exist_ok=True)
        given.write_text(text, encoding="utf-8")
        return self.cli_json("task", "run", "record", "--env", "DEV", "--given-file", str(given), "--run-by", "agent")

    def used_up(self) -> None:
        """n=1: FAIL, PASS, a change, PASS: three checks of three, the last one passed."""
        self.job()
        self.check(FAIL)
        self.result("v2")
        self.check(PASS)
        self.result("v3")
        self.check(PASS)
        self.assertEqual((self.status()["passes"], self.status()["checks_used"], self.status()["checks_limit"]), (1, 3, 3))

    def test_a_run_after_the_last_pass_is_named_with_its_round_and_files(self) -> None:
        self.used_up()
        found = self.run_record()
        self.assertIn("第 3 轮", found["review"])
        self.assertIn("`RUNS/DEV/results.md`", found["review"])
        self.assertIn("检查次数用完了", found["review"])
        self.assertIn("由用户决定", found["review"])
        self.assertTrue(found["next"].endswith(found["review"]))  # the step the agent follows ends with it: cite the run first, then the person decides
        self.assertIn("先把还要改的都改完", found["review"])
        self.assertIn("[E1]", found["next"])
        changed = taskreview.outdated(self.root, JOB, self.data())
        self.assertEqual((changed["round"], changed["files"], changed["more"]), (3, ["RUNS/DEV/results.md"], 0))  # INBOX/ is the person's, not a result

    def test_at_the_limit_the_agent_is_not_sent_to_a_verdict_that_passed(self) -> None:
        self.used_up()
        self.run_record()
        text = self.status()["next"]
        self.assertIn("最后一次检查（第 3 轮）通过了", text)
        self.assertNotIn("verdict.md", text)
        self.assertIn("你都做不了", text)
        self.assertIn("RUNS/DEV/results.md", self.refused("task", "review", "start"))  # the refusal names it too

    def test_with_checks_left_it_says_to_check_again(self) -> None:
        self.job()
        self.check(PASS)
        self.result("v2")
        text = self.status()["next"]
        self.assertIn("第 1 轮", text)
        self.assertIn("`RCA.md`", text)
        self.assertIn("再运行一次", text)
        self.assertEqual(self.run_record()["review"].count("第 1 轮"), 1)
        self.assertIn("现在 0 次", self.say("继续")["additionalContext"])
        self.assertIn("最后一次检查（第 1 轮）通过了", self.say("继续")["additionalContext"])  # every prompt says why the count is 0

    def test_nothing_is_said_when_the_pass_still_counts_or_the_last_check_failed(self) -> None:
        self.job()
        self.assertEqual(self.run_record()["review"], "")  # no check yet
        self.check(PASS)
        self.assertIsNone(taskreview.outdated(self.root, JOB, self.data()))
        self.result("progress", "TASK.md")  # not a result
        self.assertIsNone(taskreview.outdated(self.root, JOB, self.data()))
        self.result("v2")
        self.check(FAIL)
        self.assertIsNone(taskreview.outdated(self.root, JOB, self.data()))
        self.assertEqual(self.run_record()["review"], "")

    def test_a_settled_task_or_a_waived_version_says_nothing(self) -> None:
        self.job()
        self.check(PASS)
        self.result("v2")
        data = self.data()
        data["promote"] = {"state": "done"}
        self.assertIsNone(taskreview.outdated(self.root, JOB, data))
        self.person(taskreview.waive)
        self.assertIsNone(self.status()["changed"])

    def test_files_added_removed_and_many_and_a_pruned_snapshot(self) -> None:
        self.job()
        self.result("x", "notes/a.md")
        self.check(PASS)
        (self.folder() / "notes" / "a.md").unlink()
        for number in range(7):
            self.result("new", f"TEST/q{number}.sql")
        found = taskreview.outdated(self.root, JOB, self.data())
        self.assertEqual(found["files"], ["TEST/q0.sql", "TEST/q1.sql", "TEST/q2.sql", "TEST/q3.sql", "TEST/q4.sql"])
        self.assertEqual(found["more"], 3)  # q5, q6 and the removed notes/a.md
        self.assertIn("另 3 个", taskreview.changed_text(found))
        entry = self.review_state()["rounds"][-1]
        manifest = self.root / entry["snapshot"] / tasksnap.MANIFEST
        manifest.unlink()  # pruned: the package keeps 16 characters of each sha256
        again = taskreview.outdated(self.root, JOB, self.data())
        self.assertEqual((again["files"], again["more"]), (found["files"], found["more"]))
        (self.root / taskreview.round_dir(JOB, entry["number"]) / taskreview.PACKAGE).unlink()
        unknown = taskreview.outdated(self.root, JOB, self.data())
        self.assertEqual((unknown["round"], unknown["files"]), (1, []))
        self.assertIn("读不到是哪些", taskreview.changed_text(unknown))

    def test_the_board_counts_the_dots_on_the_files_as_they_are_now(self) -> None:
        self.job(2)
        self.check(PASS)
        self.check(PASS)
        dots = taskreview.dots(self.data(), self.root, JOB)
        self.assertEqual((dots["passes"], dots["old"]), (2, 0))
        self.result("v2")
        self.assertEqual(taskreview.dots(self.data())["passes"], 2)  # the records alone, as before
        dots = taskreview.dots(self.data(), self.root, JOB)
        self.assertEqual((dots["passes"], dots["old"], dots["old_round"], dots["last"]), (0, 2, 2, "PASS"))
        from modules.task import tasklife

        row = tasklife.task_row(self.root, JOB, self.data())
        self.assertEqual((row["checks"]["passes"], row["checks"]["old"]), (0, 2))

    def test_the_task_page_names_the_round_and_the_files(self) -> None:
        from modules.task import taskdesk

        self.job()
        self.check(PASS)
        self.assertIsNone(taskdesk.reviews(self.root, JOB, self.data())["changed"])
        self.result("v2")
        found = taskdesk.reviews(self.root, JOB, self.data())
        self.assertEqual((found["passes"], found["changed"]["round"], found["changed"]["files"]), (0, 1, ["RCA.md"]))


@unittest.skipUnless(GIT, "git is not installed")
class PromoteGateTests(TaskCase):
    """With target repositories: the plan approval snapshots, and a promote waits for the passes."""

    def changed(self) -> None:
        self.ready()
        self.run_cli("task", "fetch", "repo_b/src/a.sql")
        self.dev("repo_b/src/a.sql", "select 1, 2;\n")

    def want(self, number: int) -> None:
        self.prompt(f"[review]={number} 继续")

    def check(self, answer: str) -> Dict[str, Any]:
        started = self.run_cli("task", "review", "start")
        agent = {"name": "reviewer", "agent_type": "reviewer", "prompt": "检查评审包"}
        self.assertEqual(self.hook(pre_tool("sess-main", "Agent", agent)), {})
        self.hook(post_tool("sess-main", "Agent", agent, answer))
        return started

    def test_approving_the_plan_keeps_a_copy_of_it(self) -> None:
        self.new()
        self.write_plan()
        result = self.approve_plan()
        copy = self.root / result["snapshot"] / "files" / "PLAN.md"
        self.assertTrue(copy.read_text(encoding="utf-8").startswith("# 计划"))
        self.write_plan("# 另一份计划\n")
        self.assertTrue(copy.read_text(encoding="utf-8").startswith("# 计划"))  # the approved version can be found again

    def test_without_checks_a_promote_is_not_held(self) -> None:
        self.changed()
        result = self.run_cli("task", "promote", "--dry-run")
        self.assertTrue(result["dry_run"])
        self.assertIn("/SNAPSHOT/promote-", result["snapshot"])

    def test_a_dry_run_is_refused_until_the_passes_are_there(self) -> None:
        self.changed()
        self.want(1)
        refused = self.run_cli("task", "promote", "--dry-run", ok=False)["stderr"]
        self.assertIn("要连续通过 1 次独立检查，现在是 0 次", refused)
        self.assertIn("RUNS/DEV", refused)  # the self-test comes first; the checks the dry run opens itself: test_completion.py
        started = self.check(FAIL)
        package = (self.root / started["package"]).read_text(encoding="utf-8")
        self.assertIn(f"{TASK}/CHANGES.diff", package)
        self.assertIn(f"| {TASK}/DEV/repo_b/src/a.sql |", package)
        self.assertIn("select 1, 2;", (self.root / TASK / "CHANGES.diff").read_text(encoding="utf-8"))
        self.assertIn("现在是 0 次", self.run_cli("task", "promote", "--dry-run", ok=False)["stderr"])
        self.dev("repo_b/src/a.sql", "select 1, 2, 3;\n")
        self.check(PASS)
        self.assertTrue(self.run_cli("task", "promote", "--dry-run")["dry_run"])

    def test_a_change_after_the_pass_holds_the_promote_again(self) -> None:
        self.changed()
        self.want(1)
        self.check(PASS)
        self.dev("repo_b/src/a.sql", "select 9;\n")
        self.assertIn("现在是 0 次", self.run_cli("task", "promote", "--dry-run", ok=False)["stderr"])
        self.assertIn("最后一次检查（第 1 轮）通过了，但之后这些成果文件改了：`DEV/repo_b/src/a.sql`", self.run_cli("task", "review", "status")["next"])  # why, not only the count (1.8.59)

    def test_the_person_may_waive_this_version_and_only_this_version(self) -> None:
        self.changed()
        self.want(2)
        self.check(FAIL)
        digest = tasksnap.results_digest(self.root, TASK)
        out = io.StringIO()
        result = taskreview.waive(self.root, TASK, reader=lambda _prompt: approval.code_of(digest), interactive=True, out=out)
        self.assertTrue(result["waived"])
        self.assertIn("要连续通过 2 次，现在通过了 0 次", out.getvalue())
        self.assertTrue(self.run_cli("task", "promote", "--dry-run")["dry_run"])
        self.dev("repo_b/src/a.sql", "select 7;\n")
        self.assertIn("现在是 0 次", self.run_cli("task", "promote", "--dry-run", ok=False)["stderr"])

    def test_the_report_names_the_checks(self) -> None:
        self.changed()
        self.want(1)
        self.check(FAIL)
        text = (self.root / self.run_cli("task", "report")["report"]).read_text(encoding="utf-8")
        self.assertIn("独立检查", text)
        self.assertIn("round-001", text)
        self.assertIn("FAIL", text)


class CheckpointTests(ReviewCase):
    """Checkpoints (autorun-one-go, step 4): a `[check]` step has one after it, the last step always has one; each is counted on its own rounds; the checks off make a checkpoint a self-check."""

    PLAN = "# TODO\n\n- [x] load the rows [check]\n- [x] clean them\n- [ ] write the note (files: RCA.md)\n"  # checkpoints after step 1 and after step 3 (the last)

    def plan(self, text: Optional[str] = None) -> None:
        (self.folder() / "TODO.md").write_text(self.PLAN if text is None else text, encoding="utf-8")

    def rows(self) -> list:
        return [(item["after"], item["kind"], item["n"], item["used"], item["checks_max"], item["passes"], item["verdict"]) for item in taskreview.checkpoints(self.root, JOB, task_ops.read(self.root, JOB))]

    def marks(self) -> list:
        return [item.get("checkpoint") for item in self.review_state()["rounds"]]

    def test_an_old_plan_has_one_checkpoint_at_the_end_and_a_check_mark_adds_one(self) -> None:
        self.job(1)
        self.assertEqual(self.rows(), [], "no TODO.md: no steps, no checkpoint")
        self.plan("# TODO\n\n- [ ] one\n- [ ] two\n- [ ] three\n")
        self.assertEqual(self.rows(), [(3, "review", 1, 0, 3, 0, "todo")])
        self.plan()
        self.assertEqual([item[0] for item in self.rows()], [1, 3])
        self.assertEqual([item[6] for item in self.rows()], ["open", "todo"], "step 1 is done: the first checkpoint is checked now")

    def test_each_checkpoint_counts_its_own_passes_and_checks(self) -> None:
        self.job(2)
        self.plan()
        self.check(PASS, 1)
        self.assertEqual(self.rows(), [(1, "review", 2, 1, 4, 1, "open"), (3, "review", 2, 0, 4, 0, "todo")])
        self.check(FAIL, 1)
        self.result("v2")
        self.check(PASS, 1)
        self.check(PASS, 1)
        self.assertEqual(self.rows()[0], (1, "review", 2, 4, 4, 2, "pass"), "n + 2 = 4 checks, 2 passes in a row at the end")
        self.assertEqual(self.rows()[1][3:], (0, 4, 0, "todo"), "the other checkpoint has used nothing (its last step is not done yet)")
        self.assertEqual(self.marks(), [1, 1, 1, 1])
        started = self.start(3)
        self.assertEqual((started["checkpoint"], started["passes"], started["checks_used"], started["checks_limit"]), (3, 0, 0, 4), "the next check is the current one: the last checkpoint, counted from zero")
        self.assertEqual(self.marks()[-1], 3)

    def test_a_checkpoint_stays_passed_when_the_work_changes_after_it_and_the_last_one_does_not(self) -> None:
        self.job(1)
        self.plan()
        self.check(PASS, 1)
        self.result("v2")
        self.check(PASS, 3)
        self.assertEqual([item[6] for item in self.rows()], ["pass", "pass"])
        self.result("v3")
        self.assertEqual([item[6] for item in self.rows()], ["pass", "open"], "the first stays passed; the last is counted on the result as it is now")
        self.assertEqual(taskreview.summary(self.root, JOB, task_ops.read(self.root, JOB))["passes"], 0)

    def test_checks_up_to_the_limit_of_one_checkpoint_do_not_use_the_other_ones(self) -> None:
        self.job(1)
        self.plan()
        for number in range(3):
            self.result(f"fix {number}")
            self.check(FAIL, 1)
        self.assertEqual(self.rows()[0], (1, "review", 1, 3, 3, 0, "open"))
        refused = self.refused("task", "review", "start", "--checkpoint", "1")
        self.assertIn("第 1 步后的检查点", refused)
        started = self.cli_json("task", "review", "start", "--checkpoint", "3")
        self.assertEqual((started["checkpoint"], started["checks_used"], started["checks_limit"]), (3, 0, 3), "a check opened is not used until it is finished")
        self.assertIn("没有检查点", self.refused("task", "review", "start", "--checkpoint", "2"))

    def test_the_person_extends_the_checkpoint_that_is_checked_now(self) -> None:
        self.job(1)
        self.plan()
        for number in range(3):
            self.result(f"fix {number}")
            self.check(FAIL, 1)
        self.person(taskreview.extend, 2)
        self.result("the fix after the person allowed more")
        self.assertEqual(self.review_state()["extras"], {"1": 2})
        self.assertEqual([(item[0], item[4]) for item in self.rows()], [(1, 5), (3, 3)])
        self.check(PASS, 1)
        self.assertEqual(self.rows()[0][6], "pass")
        self.person(taskreview.extend, 1)
        self.assertEqual([(item[0], item[4]) for item in self.rows()], [(1, 5), (3, 4)])

    def test_the_old_single_extra_counts_for_the_last_checkpoint(self) -> None:
        self.job(1)
        self.plan()
        self.review_state()  # the state exists
        with task_ops.locked(self.root, JOB) as data:
            data["review"]["extra"] = 2
        self.assertEqual([(item[0], item[4]) for item in self.rows()], [(1, 3), (3, 5)])
        self.assertEqual(taskreview.summary(self.root, JOB, task_ops.read(self.root, JOB))["checks_limit"], 5)

    def test_a_round_with_no_checkpoint_field_belongs_to_the_last_checkpoint(self) -> None:
        self.job(1)
        self.plan()
        self.check(PASS, 1)
        with task_ops.locked(self.root, JOB) as data:  # an old record: the round was written before rounds carried a checkpoint
            data["review"]["rounds"][0].pop("checkpoint")
        rows = self.rows()
        self.assertEqual((rows[0][3], rows[0][6]), (0, "open"))
        self.assertEqual((rows[1][3], rows[1][5], rows[1][6]), (1, 1, "pass"))
        info = taskreview.summary(self.root, JOB, task_ops.read(self.root, JOB))
        self.assertEqual((info["passes"], info["checks_used"]), (1, 1))
        self.assertTrue(taskreview.satisfied(self.root, JOB, task_ops.read(self.root, JOB)))

    def test_a_plan_with_no_steps_counts_every_round_together_as_before(self) -> None:
        self.job(2)
        self.check(PASS)
        self.check(PASS)
        self.assertEqual(self.marks(), [None, None])
        self.assertEqual(taskreview.summary(self.root, JOB, task_ops.read(self.root, JOB))["passes"], 2)
        self.assertTrue(taskreview.satisfied(self.root, JOB, task_ops.read(self.root, JOB)))

    def test_the_promote_gate_reads_the_last_checkpoint_alone(self) -> None:
        self.job(1)
        self.plan()
        self.check(PASS, 1)  # the first checkpoint
        self.assertFalse(taskreview.satisfied(self.root, JOB, task_ops.read(self.root, JOB)))
        self.check(PASS, 3)
        self.assertTrue(taskreview.satisfied(self.root, JOB, task_ops.read(self.root, JOB)))

    FINISHED = "# TODO\n\n- [x] a [check]\n- [x] b\n- [x] c [check]\n- [x] d [check]\n- [x] e\n"  # checkpoints after 1, 3, 4 and 5 (the last)

    def test_finished_work_is_checked_once_as_a_whole_without_a_run(self) -> None:
        """2026-12-22, a real task: 5 finished steps with 3 `[check]` called 4 reviewers, and only the last one counted for the promote."""
        self.job(1)
        self.plan(self.FINISHED)
        started = taskreview.start(self.root, JOB, whole=True)
        self.assertEqual(started["checkpoint"], 5)
        self.assertEqual(self.call(), {})
        self.answer(PASS)
        data = task_ops.read(self.root, JOB)
        self.assertEqual(self.marks(), [5])
        self.assertTrue(taskreview.satisfied(self.root, JOB, data))
        self.assertFalse(taskreview.needs_check(self.root, JOB, data))
        self.assertNotIn("--checkpoint", taskreview.next_text(self.root, JOB, data), "no stage is asked for afterwards")

    def test_a_stage_that_failed_is_followed_by_the_whole_check(self) -> None:
        """A task that was in the middle of its stages at the upgrade, or a stage checked by name."""
        self.job(1)
        self.plan(self.FINISHED)
        self.check(FAIL, 4)
        said = taskreview.next_text(self.root, JOB, task_ops.read(self.root, JOB))
        self.assertIn("verdict.md", said, "fix what it found")
        self.assertNotIn("--checkpoint", said)
        self.result("the fix")
        self.assertEqual(self.start()["checkpoint"], 5)

    def test_a_run_of_autorun_still_checks_stage_by_stage(self) -> None:
        self.job(1)
        self.plan(self.FINISHED)
        with task_ops.locked(self.root, JOB) as data:
            data["autorun"] = {"state": "on"}
        data = task_ops.read(self.root, JOB)
        self.assertIn("--checkpoint 1", taskreview.next_text(self.root, JOB, data))
        self.assertEqual(taskreview.due(data, taskreview.checkpoints(self.root, JOB, data))["after"], 1)

    def test_parked_checkpoints_are_read_from_parked_at(self) -> None:
        self.job(1)
        self.plan()
        with task_ops.locked(self.root, JOB) as data:
            data["review"]["parked_at"] = [1]
        self.assertEqual([item[6] for item in self.rows()], ["parked", "todo"])
        self.assertEqual(taskreview.current(taskreview.checkpoints(self.root, JOB, task_ops.read(self.root, JOB)))["after"], 3)


class ScopeTests(ReviewCase):
    """1.9.6 (Q17): the package of a middle checkpoint says which steps it judges; problems of the whole task go in `Later:` (not a FAIL) and reach the last checkpoint's package;
    with steps open, a check with no `--checkpoint` is refused."""

    PLAN3 = (
        "# TODO\n\n- [x] load the rows (files: RCA.md) [check]\n- [x] clean them (files: CLEAN.md) [check]\n- [ ] write the note (files: NOTE.md)\n- [ ] sum it up (files: SUM.md)\n"
    )  # checkpoints after step 1, step 2 and step 4 (the last)

    def plan(self, text: Optional[str] = None) -> None:
        (self.folder() / "TODO.md").write_text(self.PLAN3 if text is None else text, encoding="utf-8")

    def package(self, started: Dict[str, Any]) -> str:
        return (self.root / started["package"]).read_text(encoding="utf-8")

    def tick_all(self) -> None:
        self.plan(self.PLAN3.replace("[ ]", "[x]"))

    def test_the_package_of_a_middle_checkpoint_names_its_steps(self) -> None:
        self.job(1)
        self.plan()
        started = self.start(1)
        text = self.package(started)
        self.assertIn("第 1 个检查点（共 3 个）", text)
        self.assertIn("只评第 1–1 步", text)
        self.assertIn("step 1: load the rows", text)
        self.assertNotIn("write the note", text, "a step of a later segment is not listed")
        self.assertIn("`RCA.md`", text)
        self.assertIn("`Later:`", text)
        self.assertNotIn(taskreview.say("review.package.parked"), text, "no parked step: no such block")

    def test_the_package_says_a_parked_step_is_no_finding(self) -> None:  # (autorun fence) a check that judged a parked step failed it for what only the person can give
        self.job(1)
        self.plan(self.PLAN3.replace("- [x] clean them", "- [?] clean them").replace("[ ]", "[x]").replace("- [x] sum it up", "- [?] sum it up"))
        self.check(PASS, 1)
        text = self.package(self.start(2))  # a stage check: the parked step is named and left out
        self.assertIn(taskreview.say("review.package.parked"), text)
        self.assertIn("- 2. clean them", text)
        self.assertNotIn("- 4. sum it up", text)

    def checkpoints_now(self) -> List[Dict[str, Any]]:
        return taskreview.checkpoints(self.root, JOB, task_ops.read(self.root, JOB))

    def test_the_last_checkpoint_is_not_current_while_a_step_is_parked(self) -> None:
        self.job(1)
        self.plan()
        self.check(PASS, 1)
        self.result("v2")
        self.check(PASS, 2)
        self.plan(self.PLAN3.replace("[ ]", "[x]").replace("- [x] sum it up (files: SUM.md)", "- [?] sum it up (files: SUM.md)"))
        self.assertTrue(self.checkpoints_now()[-1].get("waiting"))
        self.assertIsNone(taskreview.current(self.checkpoints_now()), "a `[?]` step: no checkpoint is due")
        refused = self.cli("task", "review", "start")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn(taskreview.say("review.whole.parked", steps="4"), refused.stderr + refused.stdout)

    def test_the_whole_check_opens_when_every_step_is_done_or_dropped(self) -> None:
        self.job(1)
        self.plan()
        self.check(PASS, 1)
        self.result("v2")
        self.check(PASS, 2)
        self.plan(self.PLAN3.replace("[ ]", "[x]").replace("- [x] sum it up (files: SUM.md)", "- [-] sum it up (dropped: the person said it is not needed)"))
        self.assertEqual(taskreview.current(self.checkpoints_now())["after"], 4)
        text = self.package(self.start())
        self.assertIn(taskreview.say("review.package.dropped_steps"), text)
        self.assertIn("- 4. sum it up (dropped: the person said it is not needed)", text)
        self.assertNotIn(taskreview.say("review.package.open_steps"), text)

    def test_a_done_step_with_a_needs_note_holds_the_whole_check_and_the_harness_leaves_the_note(self) -> None:
        self.job(1)
        self.plan()
        self.check(PASS, 1)
        self.result("v2")
        self.check(PASS, 2)
        plan = self.PLAN3.replace("[ ]", "[x]").replace("- [x] sum it up (files: SUM.md)", "- [x] sum it up (files: SUM.md) (needs: 3)")
        self.plan(plan)
        self.assertTrue(self.checkpoints_now()[-1].get("waiting"))
        self.assertIsNone(taskreview.current(self.checkpoints_now()))
        refused = self.cli("task", "review", "start")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn(taskreview.say("review.whole.needs", steps="4"), refused.stderr + refused.stdout)
        self.assertEqual((self.folder() / "TODO.md").read_text(encoding="utf-8"), plan, "the harness does not remove the note")
        self.plan(plan.replace(" (needs: 3)", ""))
        self.assertEqual(taskreview.current(self.checkpoints_now())["after"], 4)

    def test_the_second_checkpoint_lists_the_steps_after_the_first(self) -> None:
        self.job(1)
        self.plan()
        self.check(PASS, 1)
        self.result("v2")
        started = self.start(2)
        text = self.package(started)
        self.assertIn("第 2 个检查点（共 3 个）", text)
        self.assertIn("只评第 2–2 步", text)
        self.assertNotIn("step 1: load the rows", text)
        self.assertIn("自第 1 步后面的检查点通过以来改动的文件：`RCA.md`", text)

    def test_the_last_checkpoint_is_a_full_check_and_carries_the_later_items(self) -> None:
        self.job(1)
        self.plan()
        answer = PASS + "\n\nLater:\n- the note does not say where the rows came from | basis: REQ.md T1, step 4\n- the sum is not there yet | step 4"
        self.check(answer, 1)
        self.assertEqual(self.review_state()["rounds"][0]["verdict"], "PASS", "Later is not a FAIL")
        self.assertEqual(len(self.review_state()["rounds"][0]["later"]), 2)
        self.check(PASS, 2)
        self.tick_all()
        started = self.start(4)
        text = self.package(started)
        self.assertIn("这是最后一个检查点（第 3 个，共 3 个，第 4 步后面）", text)
        self.assertIn("前面检查点留下的", text)
        self.assertIn("the note does not say where the rows came from", text)
        self.assertIn("the sum is not there yet", text)

    def test_a_later_item_that_names_no_item_or_step_keeps_the_pass_and_is_carried(self) -> None:
        """1.9.7 (the person, walk C2): "REQ.md still holds template placeholders" or "… for the last checkpoint" turned a PASS into a FAIL and cost a check round; now every item is carried."""
        self.job(1)
        self.plan()
        items = ["REQ.md still holds template placeholders", "a stray trailing '.' for the last checkpoint", "the rows are loaded twice | step 1"]
        self.check(PASS + "\n\nLater:\n" + "\n".join("- " + item for item in items), 1)
        row = self.review_state()["rounds"][0]
        self.assertEqual(row["verdict"], "PASS")
        self.assertEqual(row["later"], items)
        self.assertNotIn("later_rejected", row)
        self.assertNotIn("[脚本]", (self.folder() / "REVIEW" / "round-001" / "verdict.md").read_text(encoding="utf-8"))
        self.check(PASS, 2)
        self.tick_all()
        text = self.package(self.start(4))
        for item in items:
            self.assertIn(item, text, "the last checkpoint is given every item")

    def test_a_later_item_that_names_a_requirement_item_the_steps_do_not_name_is_kept(self) -> None:
        self.job(1)
        self.plan()
        (self.folder() / "REQ.md").write_text("# REQ\n\n## Done when\n\n- [T1] the rows are loaded\n- [T2] the note is written\n", encoding="utf-8")
        self.check(PASS + "\n\nLater:\n- nothing writes the note | T2", 1)
        self.assertEqual(self.review_state()["rounds"][0]["later"], ["nothing writes the note | T2"])
        self.assertEqual(self.review_state()["rounds"][0]["verdict"], "PASS")

    def test_the_later_block_is_not_read_as_findings_of_a_fail(self) -> None:
        self.job(1)
        self.plan()
        self.check("VERDICT: FAIL\n- RCA.md:1 the rows are cut | basis: REQ.md T1\n\nLater:\n- nothing.md:9 whole task | basis: REQ.md, step 4", 1)
        row = self.review_state()["rounds"][0]
        self.assertEqual(len(row["dropped"]), 0, "the Later bullet with a missing file is not looked at as a finding")
        self.assertFalse(row.get("invalid"))

    def test_a_later_block_of_the_last_checkpoint_is_not_a_free_pass(self) -> None:
        self.job(1)
        self.plan()
        self.tick_all()
        self.check("VERDICT: FAIL\n\nLater:\n- the whole thing is wrong | basis: REQ.md T1", 4)
        row = self.review_state()["rounds"][0]
        self.assertTrue(row["invalid"], "at the last checkpoint nothing goes to Later: the answer has no finding")
        self.assertNotIn("later", row)

    def test_with_steps_open_a_check_with_no_checkpoint_is_refused_and_says_why(self) -> None:
        self.job(1)
        self.plan()
        refused = self.refused("task", "review", "start")
        self.assertIn("没做完的步骤（3, 4）", refused)
        self.assertIn("--checkpoint N", refused)
        self.assertEqual(self.review_state()["rounds"], [], "no round was opened: no check is used")

    def test_the_refusal_is_in_chinese_too(self) -> None:
        self.job(1)
        self.plan()
        from core import messages as words

        self.assertIn("没做完", words.table("zh")["review.open_steps"])
        for key in ("review.package.scope.middle", "review.package.scope.last", "review.package.carried", "review.package.output.later", "review.package.scope.since"):
            self.assertIn(key, words.table("zh"))
            self.assertNotEqual(words.table("zh")[key], words.table("en")[key])

    def test_parked_steps_hold_the_whole_check_and_a_stage_can_be_checked_by_name(self) -> None:
        """The rule of the skill `harness-my-task`: a `[?]` step holds the check of the finished work. Until 2026-12-22 the first stage was checked in its place."""
        self.job(1)
        self.plan(self.PLAN3.replace("[ ]", "[?]"))
        self.assertIn("[?]", self.refused("task", "review", "start"))
        self.assertEqual(self.review_state()["rounds"], [], "no check is used")
        self.assertEqual(self.start(1)["checkpoint"], 1)

    def test_a_plan_with_no_steps_checks_as_before(self) -> None:
        self.job(1)
        started = self.start()
        self.assertNotIn("这次检查管什么", self.package(started))


class SelfCheckTests(ReviewCase):
    """With the checks off a checkpoint is a self-check: `task review self`, a round with `kind: self`, n 1, the limit 1 + extra_checks; it never gates the promote."""

    PLAN = CheckpointTests.PLAN

    def setUp(self) -> None:
        super().setUp()
        self.job(0)
        (self.folder() / "TODO.md").write_text(self.PLAN, encoding="utf-8")

    def own(self, verdict: str = "PASS", note: str = "read the rows against REQ.md", *extra: str) -> Dict[str, Any]:
        return self.cli_json("task", "review", "self", "--verdict", verdict, "--note", note, *extra)

    def rows(self) -> list:
        return [(item["after"], item["kind"], item["n"], item["used"], item["checks_max"], item["passes"], item["verdict"]) for item in taskreview.checkpoints(self.root, JOB, task_ops.read(self.root, JOB))]

    def test_a_self_check_is_a_round_with_no_reviewer_and_no_package(self) -> None:
        self.assertEqual(self.rows(), [(1, "self", 1, 0, 3, 0, "open"), (3, "self", 1, 0, 3, 0, "todo")])
        done = self.own()
        self.assertEqual((done["checkpoint"], done["verdict"], done["kind"], done["checks_used"], done["checks_limit"]), (1, "PASS", "self", 1, 3))
        entry = self.review_state()["rounds"][0]
        self.assertEqual((entry["kind"], entry["checkpoint"], entry["verdict"], entry["note"]), ("self", 1, "PASS", "read the rows against REQ.md"))
        self.assertNotIn("REVIEW", self.names(), "no package, no snapshot")
        self.assertEqual(self.rows(), [(1, "self", 1, 1, 3, 1, "pass"), (3, "self", 1, 0, 3, 0, "todo")])
        self.assertEqual(taskreview.done_now(task_ops.read(self.root, JOB)), [], "a self-check is no check of a reviewer")

    def test_a_fail_is_one_used_check_of_three_and_the_fourth_is_refused(self) -> None:
        for _ in range(3):
            self.assertEqual(self.own("FAIL", "the totals are off")["verdict"], "FAIL")
        self.assertEqual(self.rows()[0], (1, "self", 1, 3, 3, 0, "open"))
        self.assertIn("第 1 步后的检查点", self.refused("task", "review", "self", "--verdict", "PASS", "--note", "x"))
        self.assertEqual(self.own("PASS", "last checkpoint", "--checkpoint", "3")["checkpoint"], 3)

    def test_what_is_refused(self) -> None:
        self.assertIn("PASS 或 FAIL", self.refused("task", "review", "self", "--verdict", "MAYBE", "--note", "x"))
        self.assertIn("一行", self.refused("task", "review", "self", "--verdict", "PASS", "--note", "  "))
        self.assertIn("没有检查点", self.refused("task", "review", "self", "--verdict", "PASS", "--note", "x", "--checkpoint", "2"))
        self.own()
        self.assertIn("已经通过", self.refused("task", "review", "self", "--verdict", "PASS", "--note", "x", "--checkpoint", "1"))
        self.say("[review]=1 查一下")
        self.assertIn("独立检查是开着的", self.refused("task", "review", "self", "--verdict", "PASS", "--note", "x"))

    def test_a_plan_with_no_steps_has_nothing_to_check(self) -> None:
        (self.folder() / "TODO.md").write_text("# TODO\n", encoding="utf-8")
        self.assertIn("没有步骤", self.refused("task", "review", "self", "--verdict", "PASS", "--note", "x"))

    def test_the_self_check_never_gates_the_promote(self) -> None:
        for _ in range(3):
            self.own("FAIL", "bad")
        self.assertTrue(taskreview.satisfied(self.root, JOB, task_ops.read(self.root, JOB)))
        self.assertEqual(taskreview.summary(self.root, JOB, task_ops.read(self.root, JOB))["checks_used"], 0)
        self.assertIn("没有开启独立检查", self.refused("task", "review", "start"))


if __name__ == "__main__":
    unittest.main()
