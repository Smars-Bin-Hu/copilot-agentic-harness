"""The Test page of a dev or fix task (testmd.py): TEST.md is read once, with a cap and with tolerance; a PASS counts only when its last run is saved, did not fail and is not older than the code."""

from __future__ import annotations

import os
import time
import unittest
from pathlib import Path
from typing import Any, Dict

from taskcase import TASK, TaskCase
from test_tasklife import BASE, LifeCase

from core import tasks
from modules.task import evidence, runrecord, taskreopen, testmd

SAMPLE = """# Tests: job

## The number of rows is the same as in the source
- Expected: 1,204 rows
- Runs: [E1] FAIL, [E2] PASS
- Result: PASS
- Got: First 1,391 rows. After the fix 1,204.
- Fix: The join counted an order once for each line. (DEV/views/v.sql)

## The nightly job runs
- Result: SKIPPED, the user said so
- Why: It takes 47 minutes.

## Fast on a full month
- Result: IST
- Why: DEV holds 3 days.
"""


class ParseTests(unittest.TestCase):
    def test_the_sample_is_read_whole(self) -> None:
        found = testmd.parse(SAMPLE)
        first, skipped, ist = found["checks"]
        self.assertEqual((first["result"], [(one["e"], one["word"]) for one in first["runs"]], first["fix_file"]), ("pass", [("E1", "FAIL"), ("E2", "PASS")], "DEV/views/v.sql"))
        self.assertEqual((skipped["result"], skipped["by_user"], skipped["why"]), ("skip", True, "It takes 47 minutes."))
        self.assertEqual((ist["result"], ist["by_user"]), ("ist", False))
        self.assertEqual(found["notes"], [])

    def test_small_differences_are_read_and_what_is_not_is_said(self) -> None:
        text = "## A\n**Result:** passed\n* runs: e3, [E4]\n  and more words of got\ngot: fine\n## B\n- Result: maybe\n## C\n- Got: x\n"
        a, b, c = testmd.parse(text)["checks"]
        self.assertEqual((a["result"], [one["e"] for one in a["runs"]], a["got"]), ("pass", ["E3", "E4"], "fine"))
        notes = testmd.parse(text)["notes"]
        self.assertEqual([(note["code"], note["name"]) for note in notes], [("result", "B"), ("missing", "C")])
        self.assertEqual((b["result"], c["result"]), ("", ""))

    def test_an_example_in_a_comment_is_no_check_and_a_title_line_is_none(self) -> None:
        self.assertEqual(testmd.parse("# Tests\n<!--\n## <What>\n- Result: PASS\n-->\n")["checks"], [])
        self.assertEqual(testmd.parse("")["checks"], [])

    def test_too_many_checks_are_cut_and_said(self) -> None:
        found = testmd.parse("".join(f"## c{index}\n- Result: IST\n" for index in range(testmd.MAX_CHECKS + 5)))
        self.assertEqual((len(found["checks"]), found["notes"]), (testmd.MAX_CHECKS, [{"code": "many", "n": testmd.MAX_CHECKS}]))

    def test_a_long_name_a_long_field_and_odd_bytes_do_not_break_it(self) -> None:
        found = testmd.parse("## " + "x" * 5000 + "\n- Got: " + "y " * 5000 + "\n- Result: PASS\n")["checks"][0]
        self.assertLessEqual(len(found["name"]), testmd.NAME_CHARS)
        self.assertLessEqual(len(found["got"]), testmd.FIELD_CHARS)


class ReadTests(unittest.TestCase):
    def test_only_a_line_that_starts_with_the_result_and_does_not_take_it_back_is_a_pass(self) -> None:
        for text in ("Did not pass", "not passed", "not OK", "No pass yet", "Partly pass, see below", "PASS?", "PASS / FAIL", "PASS, not run", "maybe PASS", "",
                     "PASS | FAIL | SKIPPED, the user said so | IST", "PASS never ran", "PASS pending", "PASS (to be confirmed)", "PASS, 1 failed"):
            self.assertEqual(testmd.result_of(text), "", text)
        for text, want in (("PASS", "pass"), ("**PASS**", "pass"), ("Passed after the fix", "pass"), ("FAIL", "fail"), ("SKIPPED, the user said so", "skip"), ("Left for IST", "ist"), ("IST", "ist"), ("skipped: you can run it later", "skip")):
            self.assertEqual(testmd.result_of(text), want, text)
        for text in ("PASS - 10/10 rows", "PASS on 2026/12/16", "PASS, zero failures", "PASS without errors"):
            self.assertEqual(testmd.result_of(text), "pass", text)

    def test_an_empty_heading_is_a_check_of_its_own_and_two_results_that_disagree_are_not_read(self) -> None:
        found = testmd.parse("## A\n- Result: MAYBE\n## \n- Result: PASS\n## B\n- Result: PASS\n- Result: FAIL\n## C\n- Result: PASS\n- Result: passed\n")
        self.assertEqual([(check["name"], check["result"]) for check in found["checks"]], [("A", ""), ("", "pass"), ("B", ""), ("C", "pass")])
        self.assertEqual([note["code"] for note in found["notes"]], ["result", "twice"])

    def test_a_failed_run_is_read_however_it_is_written(self) -> None:
        for text in ("[E2] FAIL, [E4] PASS", "[E2] (FAIL) \u2192 [E4] **PASS**", "E2 \u2014 FAIL; E4 \u2014 PASS", "[E2] \u274c [E4] \u2705", "[E2] did not pass, [E4] passed", "[E4] PASS (0 failed), [E2] failed 12 rows"):
            runs = testmd.parse(f"## A\n- Runs: {text}\n- Result: PASS\n")["checks"][0]["runs"]
            self.assertEqual([(one["e"], one["word"]) for one in runs], [("E2", "FAIL"), ("E4", "PASS")], text)
        many = testmd.parse("## A\n- Runs: " + " ".join(f"[E{n}]" for n in range(1, 5000)) + "\n")["checks"][0]["runs"]
        self.assertEqual((len(many), many[-1]["e"]), (testmd.MAX_RUNS, "E4999"))

    def test_a_line_that_denies_the_persons_word_is_the_agents_own_skip(self) -> None:
        for text in ("not asked by the user", "the user wanted to see it first", "you said nothing about it", "\u6ca1\u4eba\u8bf4\u8df3\u8fc7", "the user didn't say to skip", "too slow"):
            self.assertFalse(testmd.parse(f"## A\n- Result: SKIPPED, {text}\n")["checks"][0]["by_user"], text)
        for text in ("the user said so", "the user asked to skip it", "skipped by the user", "at the user's request", "\u7528\u6237\u8bf4\u8df3\u8fc7"):
            self.assertTrue(testmd.parse(f"## A\n- Result: SKIPPED, {text}\n")["checks"][0]["by_user"], text)

    def test_notes_under_a_check_are_no_check_and_few_lines_are_said_at_the_top(self) -> None:
        found = testmd.parse("## A\n- Result: \u2705 PASS, 0 failed rows\n### Notes\ntext\n### Deep\n- Result: FAIL\n")["checks"]
        self.assertEqual([(check["name"], check["result"]) for check in found], [("A", "pass"), ("Deep", "fail")])
        self.assertEqual(len(testmd.parse("## A\n- Result: odd\n" * 60)["notes"]), testmd.MAX_NOTES)

    def test_the_person_said_it_only_when_the_line_says_so(self) -> None:
        def by_user(text: str) -> bool:
            return testmd.parse("## A\n- Result: " + text + "\n")["checks"][0]["by_user"]
        for text in ("SKIPPED, the user said so", "SKIPPED, you said so", "SKIPPED, asked by the user"):
            self.assertTrue(by_user(text), text)
        for text in ("SKIPPED: you can run it later", "SKIPPED, a person may run it", "SKIPPED"):
            self.assertFalse(by_user(text), text)


class ViewCase(LifeCase):
    def setUp(self) -> None:
        super().setUp()
        self.new("job", "dev")
        self.job = self.root / BASE / "job"
        (self.job / "RUNS" / "DEV").mkdir(parents=True, exist_ok=True)
        self.given = self.job / "RUNS" / "DEV" / "given.txt"
        self.given.write_text("n\n----\n1204\n\n(1 rows affected)\n", encoding="utf-8")

    def run_it(self) -> str:
        return runrecord.record(self.root, "job", "DEV", str(self.given), run_by="agent")["evidence_id"]

    def view(self) -> Dict[str, Any]:
        return testmd.view(self.root, f"{BASE}/job", self.data(), evidence.listing(self.root, f"{BASE}/job"))

    def write(self, text: str) -> None:  # type: ignore[override]
        (self.job / testmd.FILE).write_text(text, encoding="utf-8")


class ViewTests(ViewCase):
    def test_a_task_without_the_file_shows_the_empty_page_and_other_kinds_have_none(self) -> None:
        (self.job / testmd.FILE).unlink()
        found = self.view()
        self.assertEqual((found["there"], found["total"], found["checks"]), (False, 0, []))
        self.new("asking", "qa")
        self.assertIsNone(testmd.view(self.root, f"{BASE}/asking", self.data("asking"), []))

    def test_a_new_dev_task_gets_the_template_and_it_holds_no_check(self) -> None:
        self.assertTrue((self.job / testmd.FILE).is_file())
        self.assertEqual(self.view()["total"], 0)
        self.assertFalse((self.root / BASE / "asking" / testmd.FILE).exists())

    def test_a_pass_with_its_runs_is_proven_and_one_after_a_failure_says_so(self) -> None:
        one, two = self.run_it(), self.run_it()
        self.write(f"## A\n- Runs: [{one}] FAIL, [{two}] PASS\n- Result: PASS\n## B\n- Runs: [{two}] PASS\n- Result: PASS\n## C\n- Runs: [{one}] FAIL\n- Result: FAIL\n")
        found = self.view()
        self.assertEqual([item["state"] for item in found["checks"]], ["again", "good", "bad"])
        self.assertEqual((found["passed"], found["total"]), (2, 3))
        run = found["checks"][1]["runs"][0]
        self.assertEqual((run["found"], run["env"], run["by"], run["tables"][0]["rows"]), (True, "DEV", "agent", [["1204"]]))

    def test_a_pass_that_ran_in_another_environment_is_not_a_pass_on_dev(self) -> None:
        check = {"result": "pass"}
        run = {"found": True, "word": "PASS", "env": "IST"}
        self.assertEqual(testmd.state_of(check, [run], "")["why"], "other_env")
        self.assertEqual(testmd.state_of(check, [run, {**run, "env": "DEV"}], "")["state"], "good")
        other = runrecord.record(self.root, "job", "IST", str(self.given), run_by="agent")["evidence_id"]
        self.write(f"## A\n- Runs: [{other}] PASS\n- Result: PASS\n")
        found = self.view()
        self.assertEqual((found["passed"], found["checks"][0]["why_not"]), (0, "other_env"))

    def test_a_pass_without_a_saved_run_is_not_proven(self) -> None:
        real = self.run_it()
        self.write(f"## none\n- Result: PASS\n## gone\n- Runs: [E99] PASS\n- Result: PASS\n## failed\n- Runs: [{real}] FAIL\n- Result: PASS\n")
        found = self.view()
        self.assertEqual([(item["state"], item["why_not"]) for item in found["checks"]], [("old", "no_run"), ("old", "missing_run"), ("old", "last_failed")])
        self.assertEqual((found["passed"], found["counts"]["old"]), (0, 3))

    def test_a_run_older_than_the_code_is_not_proven_and_a_file_as_fetched_is_not_code(self) -> None:
        run = self.run_it()
        self.write(f"## A\n- Runs: [{run}] PASS\n- Result: PASS\n")
        self.assertEqual(self.view()["checks"][0]["state"], "good")
        code = self.job / "DEV" / "views" / "v.sql"
        code.parent.mkdir(parents=True, exist_ok=True)
        code.write_text("select 1\n", encoding="utf-8")
        later = time.time() + 120
        os.utime(code, (later, later))
        found = self.view()["checks"][0]
        self.assertEqual((found["state"], found["why_not"], found["files"]), ("old", "older", "DEV/views/v.sql"))
        base = tasks.base_dir(self.root, f"{BASE}/job") / "views" / "v.sql"
        base.parent.mkdir(parents=True, exist_ok=True)
        base.write_text("select 1\n", encoding="utf-8")  # the same as fetched: not the task's work
        self.assertEqual(self.view()["checks"][0]["state"], "good")

    def test_newer_code_is_the_one_small_rule_of_the_check_gate(self) -> None:
        code = self.job / "DEV" / "a.sql"
        code.parent.mkdir(parents=True, exist_ok=True)
        code.write_text("x\n", encoding="utf-8")
        self.assertEqual(testmd.newer_code(self.root, f"{BASE}/job", time.time() - 100), ["DEV/a.sql"])
        self.assertEqual(testmd.newer_code(self.root, f"{BASE}/job", time.time() + 100), [])

    def test_skipped_and_left_for_ist_never_count_as_passed(self) -> None:
        self.write(SAMPLE)
        found = self.view()
        self.assertEqual([item["state"] for item in found["checks"]], ["old", "skip", "ist"])  # E1 and E2 are not saved in this task
        self.assertEqual((found["passed"], found["counts"]["skip"], found["counts"]["ist"]), (0, 1, 1))

    def test_a_picture_of_a_run_is_found_and_a_missing_one_is_not(self) -> None:
        run = self.run_it()
        results = self.job / "RUNS" / "DEV" / "results.md"
        (self.job / "RUNS" / "DEV" / "evidence").mkdir(exist_ok=True)
        (self.job / "RUNS" / "DEV" / "evidence" / "p.png").write_bytes(b"\x89PNG")
        results.write_text(results.read_text(encoding="utf-8") + "\n### Screenshots\n\n![a](evidence/p.png)\n![b](evidence/gone.png)\n![c](../../../outside.png)\n", encoding="utf-8")
        self.write(f"## A\n- Runs: [{run}] PASS\n- Result: PASS\n")
        self.assertEqual(self.view()["checks"][0]["runs"][0]["pictures"], ["RUNS/DEV/evidence/p.png"])
        self.assertTrue(self.view()["checks"][0]["picture"])

    def test_a_big_file_is_read_to_the_cap_a_broken_one_and_an_empty_one_do_not_break_it(self) -> None:
        self.write("## A\n- Result: IST\n" + "z" * (6 * 1024 * 1024))
        found = self.view()
        self.assertEqual((found["total"], found["notes"]), (1, [{"code": "cut", "kb": testmd.CAP // 1024}]))
        (self.job / testmd.FILE).write_bytes(b"\xff\xfe\x00## \xc3\x28 broken\n- Result: \xff\n")
        self.assertIsInstance(self.view()["checks"], list)
        self.write("")
        self.assertEqual((self.view()["there"], self.view()["total"]), (True, 0))

    def test_forty_checks_with_long_names(self) -> None:
        self.write("".join(f"## {'n' * 120}{index}\n- Result: IST\n- Why: {'w' * 300}\n" for index in range(40)))
        found = self.view()
        self.assertEqual((found["total"], found["counts"]["ist"]), (40, 40))


class RoundTests(TaskCase):
    def test_a_pass_of_the_last_round_does_not_count_in_the_new_one(self) -> None:
        self.promoted()
        given = self.task / "RUNS" / "DEV" / "given.txt"
        given.parent.mkdir(parents=True, exist_ok=True)
        given.write_text("n\n--\n1\n", encoding="utf-8")
        run = runrecord.record(self.root, TASK, "DEV", str(given), run_by="agent")["evidence_id"]
        (self.task / testmd.FILE).write_text(f"## A\n- Runs: [{run}] PASS\n- Result: PASS\n", encoding="utf-8")
        self.assertEqual(testmd.view(self.root, TASK, self.data(), evidence.listing(self.root, TASK))["checks"][0]["state"], "good")
        self.run_cli("task", "close")
        time.sleep(1.1)
        taskreopen.reopen(self.root, TASK)  # a new round, the real way: DEV and PLAN.md move aside, TEST.md stays
        found = testmd.view(self.root, TASK, self.data(), evidence.listing(self.root, TASK))["checks"][0]
        self.assertEqual((self.data()["round"], found["state"], found["why_not"]), (2, "old", "before_round"))
        run2 = runrecord.record(self.root, TASK, "DEV", str(given), run_by="agent")["evidence_id"]
        (self.task / testmd.FILE).write_text(f"## A\n- Runs: [{run2}] PASS\n- Result: PASS\n", encoding="utf-8")
        self.assertEqual(testmd.view(self.root, TASK, self.data(), evidence.listing(self.root, TASK))["checks"][0]["state"], "good")


if __name__ == "__main__":
    unittest.main()
