"""What a script holds the reviewer to (1.5.31): numbered "Done when" items, no check before the person's run is back,
findings dropped by form, an invalid FAIL given back, a check the person dismisses."""

from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path

from test_taskreview import FAIL, JOB, PASS, ReviewCase

from core import messages, approval, tasks
from unittest import mock

from modules.task import autorun, reviewcheck, taskboard, taskreview
from modules.task.common import CommandError

REQ = """# REQ: job

- **User confirmed**: not yet

## What to do

Move the rules to INBOUND.

## Done when

### Shown by the task files

- [T1] the patch has exactly the ledger cells

### Shown by a run in an environment before the promote

- [R1] DEV: before/after counts match PROD
- [R2] `dev`: PSCM shows INBOUND

### Shown after the promote

- [A1] UAT: the monthly report shows INBOUND

## Source

conversation
"""


class ItemTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name)
        self.task = ".workspace/sandbox/tasks/job"
        self.folder = self.root / self.task
        self.folder.mkdir(parents=True)

    def tearDown(self) -> None:
        self.dir.cleanup()

    def write(self, name: str, text: str) -> None:
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_the_items_are_read_by_group_with_their_environment(self) -> None:
        self.write("REQ.md", REQ)
        found = reviewcheck.done_items(self.root, self.task)
        self.assertEqual((found["T"], found["R"], found["A"]), (["T1"], ["R1", "R2"], ["A1"]))
        self.assertEqual(found["envs"], {"R1": "DEV", "R2": "DEV"})

    def test_items_outside_done_when_and_the_template_lines_do_not_count(self) -> None:
        self.write("REQ.md", "## What to do\n\n- [R9] DEV: not here\n\n## 做完的标准\n\n- [T1] <reviewer 在任务文件里查>\n- [R1] <环境>: <用户跑什么>\n- [T2] 补丁对\n")
        found = reviewcheck.done_items(self.root, self.task)
        self.assertEqual((found["T"], found["R"]), (["T2"], []))

    def test_a_run_is_missing_until_a_file_is_in_its_folder(self) -> None:
        self.write("REQ.md", REQ)
        self.assertEqual(reviewcheck.missing_runs(self.root, self.task), ["RUNS/DEV/"])
        self.write("RUNS/IST/out.txt", "x")
        self.assertEqual(reviewcheck.missing_runs(self.root, self.task), ["RUNS/DEV/"])
        self.write("RUNS/dev/counts.txt", "before 162 after 162")
        self.assertEqual(reviewcheck.missing_runs(self.root, self.task), [])

    def test_none_with_its_reason_is_none_and_an_item_that_starts_with_none_is_an_item(self) -> None:  # walk K5: the agent wrote the reason after "none"
        self.write("REQ.md", "## Done when\n\n- [T1] none of the rows are lost\n- [T2] 无数据丢失\n"
                   "- [R1] none (the user has no DEV access today; they run it later)\n- [R2] none: static checks only\n"
                   "- [R3] none for this task: the user runs the DEV cases later\n- [R4] 无（没有 DEV 权限）\n- [R5] none - later\n"
                   "- [A1] BLOCKED: no access to IST\n")
        found = reviewcheck.done_items(self.root, self.task)
        self.assertEqual((found["T"], found["R"], found["A"]), (["T1", "T2"], [], ["A1"]))
        self.assertEqual(reviewcheck.missing_runs(self.root, self.task), [])

    def test_no_run_items_need_no_run(self) -> None:
        self.write("REQ.md", "## Done when\n\n- the patch is right\n")
        self.assertEqual(reviewcheck.missing_runs(self.root, self.task), [])

    def test_findings_are_the_bullets_with_a_basis(self) -> None:
        answer = ("VERDICT: FAIL\n- PLAN.md:7 and PLAN.md:48-50: the plan says it stays | basis: REQ.md T1\n"
                  "- Checked and consistent, ledger: change-ledger.yaml:6-9 lists 162 rules.\n"
                  "- DEV/a.sql:3 the commit is\n  commented out | 依据：REQ.md R1\n")
        found = reviewcheck.findings(answer)
        self.assertEqual([(item["file"], item["line"]) for item in found], [("PLAN.md", 7), ("DEV/a.sql", 3)])
        self.assertIn("commented out", found[1]["text"])
        self.assertEqual(reviewcheck.findings("- **`RCA.md:4`** x | basis: T1")[0]["line"], 4)

    def test_a_path_with_a_space_is_a_place_and_a_line_with_none_still_has_none(self) -> None:  # W4-25
        line = ("- DEV/shop_dw/Shop/dbo/Stored Procedures/dbo.usp_load_inventory_stock.sql:1 header says `-- Source: dbo.raw_inventory_count`, but the body reads `FROM dbo.raw_inventory_stock` (line 4); "
                "the header must name the raw table the body reads | basis: REQ.md T1 (and \"What to do\": source dbo.raw_inventory_stock)")
        (found,) = reviewcheck.findings("VERDICT: FAIL\n" + line + "\n")
        self.assertEqual((found["file"], found["line"]), ("DEV/shop_dw/Shop/dbo/Stored Procedures/dbo.usp_load_inventory_stock.sql", 1))
        (bare,) = reviewcheck.findings("- the header names the wrong table | basis: REQ.md T1\n")
        self.assertEqual((bare["file"], bare["line"]), ("", 0))

    def test_a_finding_on_after_items_or_a_file_that_is_not_there_is_dropped_and_a_wrong_line_is_kept(self) -> None:
        self.write("REQ.md", REQ)
        self.write("PLAN.md", "one\ntwo\nthree\n")
        self.write("DEV/repo/x/patch.sql", "a\nb\n")
        answer = "\n".join([
            "VERDICT: FAIL",
            "- PLAN.md:3 ok place | basis: REQ.md T1",
            "- patch.sql:2 found by the end of its path | basis: REQ.md T1",
            "- PLAN.md:9 past the end | basis: REQ.md T1",
            "- PLAN.md:0 before the start | basis: REQ.md T1",
            "- nowhere.md:1 no such file | basis: REQ.md T1",
            "- PLAN.md:1 the monthly report | basis: REQ.md A1",
            "- no place at all | basis: REQ.md T1",
        ])
        found = reviewcheck.check(self.root, self.task, answer)
        self.assertEqual(found["kept"], 4)
        self.assertEqual([item["why"] for item in found["dropped"]], ["no_file", "after", "no_place"])
        self.assertEqual([(item["file"], item["line"], item["lines"]) for item in found["wrong_line"]], [("PLAN.md", 9, 3), ("PLAN.md", 0, 3)])
        self.assertFalse(found["invalid"])

    def test_a_fail_with_nothing_left_is_invalid(self) -> None:
        self.write("REQ.md", REQ)
        found = reviewcheck.check(self.root, self.task, "VERDICT: FAIL\n- REQ.md:1 the monthly report is not shown | basis: A1")
        self.assertTrue(found["invalid"])
        self.assertTrue(reviewcheck.check(self.root, self.task, "VERDICT: FAIL\nit is all wrong")["invalid"])


class LaterTests(ItemTests):
    """1.9.6 (Q17): the `Later:` block of a middle checkpoint's answer."""

    def test_the_block_is_cut_from_the_answer_and_its_bullets_are_the_items(self) -> None:
        main, items = reviewcheck.split_later("VERDICT: PASS\n- a.md:1 ok\n\nLater:\n- one | step 4\n  runs on\n- T2 not met\n")
        self.assertEqual(main, "VERDICT: PASS\n- a.md:1 ok\n")
        self.assertEqual(items, ["one | step 4 runs on", "T2 not met"])
        self.assertEqual(reviewcheck.split_later("VERDICT: PASS\n- a:1 x"), ("VERDICT: PASS\n- a:1 x", []))
        self.assertEqual(reviewcheck.split_later("VERDICT: PASS\n**Later:** step 5 is missing")[1], ["step 5 is missing"])

    def test_the_findings_of_a_fail_do_not_include_the_later_block_when_asked(self) -> None:
        self.write("REQ.md", REQ)
        self.write("a.md", "1\n")
        answer = "VERDICT: FAIL\n- a.md:1 wrong | basis: T1\n\nLater:\n- nowhere.md:9 whole | basis: T1"
        self.assertEqual(reviewcheck.check(self.root, self.task, answer, later=True)["kept"], 1)
        self.assertEqual(len(reviewcheck.check(self.root, self.task, answer, later=True)["dropped"]), 0)
        self.assertEqual(len(reviewcheck.check(self.root, self.task, answer)["dropped"]), 1)



class GateTests(ReviewCase):
    def job_with_runs(self) -> None:
        self.job()
        self.result(REQ, "REQ.md")
        self.result("line one\nline two", "RCA.md")

    def test_no_check_starts_while_a_run_is_handed_to_the_person(self) -> None:
        self.job()
        found = self.cli_json("task", "handoff", "run", "--env", "DEV", "--what", "run the sync job and send the counts")
        self.assertEqual((found["handoff"], found["detail"]), ("run", "run the sync job and send the counts"))
        self.assertIn("RUNS/DEV/", found["next"])
        self.assertIn("task run record", self.refused("task", "review", "start"))
        self.assertEqual(self.review_state()["rounds"], [])  # nothing was used
        row = next(row for row in self.cli_json("task", "list")["tasks"] if row["task"] == JOB)
        self.assertEqual(row["waiting_why"], "run")
        self.assertEqual(self.stop(), {})  # the Stop hook does not ask for a check that cannot start
        self.assertIn("task run record", self.status()["next"])  # what comes next is the person's result, not a check
        self.assertIn("task run record", self.cli_json("task", "status")["next"])
        self.assertIn("RUNS/DEV/", self.refused("task", "handoff", "clear"))  # the result is saved before the mark goes
        self.assertEqual(self.data()["handoff"]["what"], "run")
        self.result("counts 162", "RUNS/dev/counts.txt")  # the folder in any case
        self.cli_json("task", "handoff", "clear")
        self.check(PASS)
        self.assertEqual(self.status()["passes"], 1)

    def test_autorun_does_not_stop_while_a_run_is_handed_to_the_person(self) -> None:
        """A handoff parks the step it belongs to and asks (`autorun.park_handoff`, tested in test_autorun); it is no stop reason any more."""
        data = {"autorun": {"state": "on"}, "handoff": {"what": "run", "env": "DEV"}}
        info = {"passes": 0, "n": 0, "waived": False, "pending_round": None, "checks_used": 0, "checks_limit": 0}
        with mock.patch.object(autorun.tasks, "plan_approved", return_value=True):
            self.assertEqual(autorun.stop_reason(self.root, JOB, data, info), "")

    def test_a_run_needs_what_to_run(self) -> None:
        self.job()
        self.assertIn("--what", self.refused("task", "handoff", "run", "--env", "DEV", "--what", " "))

    def test_the_whole_check_waits_for_the_run_items_and_the_agent_judges_who_runs(self) -> None:
        self.job_with_runs()
        text = self.refused("task", "review", "start")
        self.assertIn("RUNS/DEV/", text)
        self.assertIn("--run-by agent", text)  # it may run the environment itself
        self.assertIn("task handoff run", text)  # or hand the run to the person: its judgment, the harness marks nothing by itself
        self.assertEqual(self.review_state()["rounds"], [])
        self.assertFalse(self.data().get("handoff"))
        row = next(row for row in self.cli_json("task", "list")["tasks"] if row["task"] == JOB)
        self.assertNotEqual(row.get("waiting_why"), "run")
        self.result("before 162 after 162", "RUNS/DEV/counts.txt")
        self.check(PASS)
        package = (self.folder() / "REVIEW/round-001/package.md").read_text(encoding="utf-8")
        self.assertIn("A1", package)
        self.assertIn("RUNS/", package)

    def test_a_checkpoint_before_the_last_does_not_wait_for_the_run_items(self) -> None:
        """Walk 2 (2026-12-19): the check after step 3 was refused for a DEV run that the plan had as step 9, and the task was handed to the person."""
        self.job_with_runs()
        todo = self.folder() / "TODO.md"
        todo.write_text("# TODO\n\n- [x] write the patch (files: RCA.md) [check]\n- [ ] run it on DEV\n- [ ] write the note\n", encoding="utf-8")
        self.check(PASS, 1)  # no result in RUNS/DEV/ yet: the step that runs it is still open
        self.assertFalse(self.data().get("handoff"))
        todo.write_text(todo.read_text(encoding="utf-8").replace("- [ ]", "- [x]"), encoding="utf-8")
        self.assertIn("RUNS/DEV/", self.refused("task", "review", "start", "--checkpoint", "3"))  # the last checkpoint is the whole result: it waits for the run
        self.result("before 162 after 162", "RUNS/DEV/counts.txt")
        self.check(PASS, 3)

    def test_an_invalid_fail_is_given_back_up_to_the_limit(self) -> None:
        self.job_with_runs()
        self.result("x", "RUNS/DEV/counts.txt")
        after_only = "VERDICT: FAIL\n- RCA.md:1 the monthly report | basis: REQ.md A1"
        for _ in range(2):
            self.check(after_only)
        info = self.status()
        self.assertEqual(info["checks_used"], 0)
        rounds = self.review_state()["rounds"]
        self.assertTrue(all(item["invalid"] and item["refunded"] for item in rounds))
        package = (self.folder() / "REVIEW/round-002/package.md").read_text(encoding="utf-8")
        self.assertIn("round-001", package)
        self.assertIn("A1", package)
        self.check(after_only)  # the free ones are used: this one counts
        self.assertEqual(self.status()["checks_used"], 1)
        self.assertFalse(self.review_state()["rounds"][-1]["refunded"])

    def test_a_wrong_line_is_kept_marked_and_shown(self) -> None:
        from modules.task import task_report, taskdesk

        self.job_with_runs()
        self.result("x", "RUNS/DEV/counts.txt")
        self.result("\n".join(str(number) for number in range(10)), "OUT/note.md")
        self.check("VERDICT: FAIL\n- OUT/note.md:12 the total is wrong | basis: REQ.md T1")
        entry = self.review_state()["rounds"][-1]
        self.assertEqual((entry["verdict"], bool(entry.get("invalid")), entry["dropped"]), ("FAIL", False, []))
        self.assertEqual(self.status()["checks_used"], 1)
        note = messages.text("review.dropped.wrong_line", file="OUT/note.md", lines=10, line=12)
        self.assertIn(note, self.status()["next"])
        self.assertIn(note, task_report.render(self.root, JOB, self.data()))
        self.assertEqual([found["why"] for found in taskdesk.reviews(self.root, JOB, self.data())["rounds"][0]["wrong"]], [note], "the task page")
        self.result("y", "RCA.md")
        self.check(PASS)
        self.assertIn(note, (self.folder() / "REVIEW/round-002/package.md").read_text(encoding="utf-8"))
        self.assertNotIn(note, self.status()["next"])

    def test_a_round_stored_with_a_dropped_wrong_line_still_renders(self) -> None:
        old = {"why": "no_line", "file": "RCA.md", "line": 40, "lines": 2, "text": "RCA.md:40 past the end"}
        self.assertEqual(taskreview.why_text(old), messages.text("review.dropped.no_line", file="RCA.md", lines=2, line=40))

    def test_a_fail_with_a_real_finding_counts_and_the_dropped_ones_are_kept(self) -> None:
        self.job_with_runs()
        self.result("x", "RUNS/DEV/counts.txt")
        self.check("VERDICT: FAIL\n- RCA.md:2 no evidence | basis: REQ.md T1\n- RCA.md:40 past the end | basis: REQ.md T1\n- gone.md:1 no such file | basis: REQ.md T1")
        entry = self.review_state()["rounds"][-1]
        self.assertFalse(entry.get("invalid"))
        self.assertEqual([item["why"] for item in entry["dropped"]], ["no_file"])
        self.assertEqual([item["line"] for item in entry["wrong_line"]], [40])
        self.assertEqual(self.status()["checks_used"], 1)

    def test_a_pass_after_a_given_back_fail_still_counts_in_the_row(self) -> None:
        self.job(2)
        self.check(PASS)
        self.check("VERDICT: FAIL\n- gone.md:1 nothing there | basis: REQ.md:8")
        self.check(PASS)
        self.assertEqual(self.status()["passes"], 2)


class CommitMessageTests(ReviewCase):
    def test_a_commit_message_written_after_the_check_keeps_the_pass(self) -> None:
        self.job()
        self.check(PASS)
        self.result("Change the owner line\n\nOnly the header comment.", "COMMIT-MESSAGE.md")
        self.assertEqual(self.status()["passes"], 1)  # B62: it was counted as a result and the pass was lost


class DismissTests(ReviewCase):
    def dismiss(self, number: int = 0) -> dict:
        digest = next(item["digest"] for item in reversed(self.review_state()["rounds"]) if not number or item["number"] == number)
        return taskreview.dismiss(self.root, JOB, number, reader=lambda _prompt: approval.code_of(digest), interactive=True, out=io.StringIO())

    def test_the_report_marks_a_check_that_does_not_count(self) -> None:
        from modules.task import task_report

        self.job()
        self.check(FAIL)
        self.dismiss()
        self.check(PASS)
        text = task_report.render(self.root, JOB, self.data())
        row = lambda number: next(line for line in text.splitlines() if line.startswith(f"| round-{number:03d} "))
        self.assertIn(messages.text("mdreport.checks.dismissed"), row(1))
        self.assertNotIn(messages.text("mdreport.checks.dismissed"), row(2))

    def test_the_person_dismisses_a_fail_and_it_no_longer_counts(self) -> None:
        self.job()
        self.check(FAIL)
        self.assertEqual(self.status()["checks_used"], 1)
        found = self.dismiss()
        self.assertEqual((found["dismissed"], found["checks_used"]), ("round-001", 0))
        self.assertIn("round-001", (self.folder() / tasks.LOG_FILE).read_text(encoding="utf-8"))
        self.assertIn("review-dismiss", [event["what"] for event in self.data()["events"]])
        self.check(PASS)
        package = (self.folder() / "REVIEW/round-002/package.md").read_text(encoding="utf-8")
        self.assertNotIn("RCA.md:1 根因没有证据", package)  # the person said it was wrong: it is not handed on
        self.assertEqual(self.status()["passes"], 1)

    def test_a_fail_with_a_pass_after_it_is_not_offered(self) -> None:
        data = {"round": 1, "review": {"n": 2, "rounds": [{"number": 1, "task_round": 1, "verdict": "FAIL", "finished_at": "x"}, {"number": 2, "task_round": 1, "verdict": "PASS", "finished_at": "y"}]}}
        with mock.patch.object(taskreview, "done_now", side_effect=lambda found: found["review"]["rounds"]):
            self.assertIsNone(taskreview.dismissable(data))
            self.assertEqual(taskreview.dismissable({"review": {"rounds": data["review"]["rounds"][:1]}})["number"], 1)

    def test_only_a_check_that_did_not_pass_can_be_dismissed_and_only_once(self) -> None:
        self.job(2)
        self.check(PASS)
        with self.assertRaises(CommandError):
            self.dismiss()
        self.check(FAIL)
        self.dismiss()
        with self.assertRaises(CommandError):
            self.dismiss(2)

    def test_it_is_the_persons(self) -> None:
        self.job()
        self.check(FAIL)
        refused = self.refused("task", "review", "dismiss")
        self.assertIn("看板", refused)  # 1.9.4: the person decides on the board, never in a terminal
        self.assertNotIn("终端", refused)
        with self.assertRaises(CommandError):
            taskreview.dismiss(self.root, JOB, reader=lambda _prompt: "wrong", interactive=True, out=io.StringIO())
        self.assertEqual(self.status()["checks_used"], 1)

    def test_the_board_offers_it_when_the_agent_stopped_after_a_fail(self) -> None:
        self.job()
        self.check(FAIL)
        self.stop()  # asked once to get its check passed
        self.stop()
        row = next(row for row in self.cli_json("task", "list")["tasks"] if row["task"] == JOB)
        self.assertEqual(row["dismiss"], "round-001")
        self.assertIn("review dismiss", [item["action"] for item in taskboard.actions(row, ("review dismiss",))])
        row["waiting_why"] = ""
        self.assertNotIn("review dismiss", [item["action"] for item in taskboard.actions(row, ("review dismiss",))])


if __name__ == "__main__":
    unittest.main()
