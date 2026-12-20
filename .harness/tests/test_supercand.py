"""Who the person means (`modules/task/supercand.py`): the names, a valid pick, and the weak clues that only make candidates."""

from __future__ import annotations

import time
import unittest
from typing import Any, Dict, List

import support  # noqa: F401 - puts the engine on the path
from modules.task import supercand
from test_superview import row


def rows() -> List[Dict[str, Any]]:
    return [
        row("orders-nightly-load", title="Nightly load of the orders tables", kind="dev", links=[{"ref": "ado:48213", "type": "ado", "id": "48213"}]),
        row("billing-export-fix", title="Billing export drops a column", kind="rca", links=[{"ref": "ado:50111", "type": "ado", "id": "50111"}]),
        row("billing-report-design", title="Report layout", kind="design"),
        row("old-closed-one", status="closed", title="Closed work"),
    ]


class NamedTests(unittest.TestCase):
    def test_full_name_is_named_without_candidates(self) -> None:
        found = supercand.find("how is orders-nightly-load doing", rows())
        self.assertEqual(found["named"], ["orders-nightly-load"])
        self.assertEqual(found["candidates"], [])
        self.assertFalse(found["ask"])
        self.assertEqual(supercand.line(found), "")

    def test_closed_task_is_named_after_open_ones(self) -> None:
        found = supercand.find("archive old-closed-one and check orders-nightly-load", rows())
        self.assertEqual(found["named"], ["orders-nightly-load", "old-closed-one"])

    def test_the_word_all_is_not_read(self) -> None:
        """Code does not read "all" from the words (B3): the agent writes one item per task, and a question with "everything" in it is a plain question."""
        found = supercand.find("pause all of them", rows())
        self.assertNotIn("all", found)
        self.assertEqual(found["named"], [])
        self.assertEqual(supercand.find("is everything fine with orders-nightly-load?", rows())["named"], ["orders-nightly-load"])

    def test_the_ref_of_a_pick_names_no_other_task(self) -> None:
        """1.10 (walk W7-04), now decided here for the briefs too (B12): the words of the pressed candidate's `ref` name only the picked task."""
        found = supercand.find("how is billing-export-fix", rows(), {"ref": "billing-export-fix", "task": "orders-nightly-load"})
        self.assertEqual(found["named"], ["orders-nightly-load"])

    def test_not_a_dict_row_is_skipped(self) -> None:
        found = supercand.find("orders-nightly-load", [None, "x", 3] + rows())
        self.assertEqual(found["named"], ["orders-nightly-load"])

    def test_bad_words_and_rows(self) -> None:
        for words, given in ((None, None), (5, "x"), ("", [])):
            found = supercand.find(words, given)
            self.assertEqual((found["named"], found["candidates"], found["ask"]), ([], [], False))


class CandidateTests(unittest.TestCase):
    def test_ticket_number_alone(self) -> None:
        found = supercand.find("what about 48213", rows())
        self.assertEqual(found["named"], [])
        self.assertEqual([item["task"] for item in found["candidates"]], ["orders-nightly-load"])
        self.assertEqual(found["candidates"][0]["clue"], "ticket")
        self.assertTrue(found["ask"])
        self.assertEqual(supercand.line(found), "Candidates: orders-nightly-load")

    def test_whole_reference_scores_higher_than_the_id(self) -> None:
        whole = supercand.find("see ado:48213", rows())["candidates"][0]["score"]
        only = supercand.find("see 48213", rows())["candidates"][0]["score"]
        self.assertGreater(whole, only)
        self.assertTrue(0 < only < whole <= 1)

    def test_title_word_alone(self) -> None:
        found = supercand.find("is the nightly thing finished", rows())
        self.assertEqual(found["named"], [])
        self.assertEqual(found["candidates"][0]["task"], "orders-nightly-load")
        self.assertIn("title", found["candidates"][0]["clue"])
        self.assertTrue(found["ask"])

    def test_part_of_a_name(self) -> None:
        found = supercand.find("the export job", rows())
        self.assertEqual(found["candidates"][0]["task"], "billing-export-fix")
        self.assertIn("part", found["candidates"][0]["clue"])

    def test_two_tasks_that_both_fit(self) -> None:
        found = supercand.find("what about billing", rows())
        self.assertEqual(found["named"], [])
        self.assertEqual({item["task"] for item in found["candidates"]}, {"billing-export-fix", "billing-report-design"})
        self.assertTrue(found["ask"])
        self.assertEqual(supercand.line(found), "Candidates: billing-export-fix, billing-report-design")

    def test_kind_only_adds_to_a_task_with_a_clue(self) -> None:
        self.assertEqual(supercand.find("the rca one", rows())["candidates"], [])
        plain = supercand.find("the export job", rows())["candidates"][0]
        with_kind = supercand.find("the export rca job", rows())["candidates"][0]
        self.assertGreater(with_kind["score"], plain["score"])
        self.assertTrue(with_kind["clue"].endswith("+kind"))

    def test_nothing_fits(self) -> None:
        found = supercand.find("good morning, anything new?", rows())
        self.assertEqual(found["candidates"], [])
        self.assertFalse(found["ask"])
        self.assertEqual(supercand.line(found), "")

    def test_closed_rows_are_not_candidates(self) -> None:
        found = supercand.find("the closed work", rows())
        self.assertEqual(found["candidates"], [])

    def test_at_most_three(self) -> None:
        many = [row(f"nightly-job-{index}", title="Nightly job") for index in range(8)]
        found = supercand.find("the nightly job", many)
        self.assertEqual(len(found["candidates"]), 3)
        self.assertEqual(supercand.line(found).count(","), 2)

    def test_best_first(self) -> None:
        found = supercand.find("billing export drops", rows())
        scores = [item["score"] for item in found["candidates"]]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertEqual(found["candidates"][0]["task"], "billing-export-fix")

    def test_chinese_title(self) -> None:
        zh = [row("t-one", title="订单每晚加载"), row("t-two", title="报表布局")]
        found = supercand.find("那个订单加载怎么样了", zh)
        self.assertEqual([item["task"] for item in found["candidates"]], ["t-one"])


class WeakClueSafetyTests(unittest.TestCase):
    def test_a_title_that_looks_like_another_name_names_nothing(self) -> None:
        both = [row("task-aa", title="unrelated-job"), row("unrelated-job", title="Something else")]
        found = supercand.find("ask unrelated-job", both)
        self.assertEqual(found["named"], ["unrelated-job"])  # by its name, which is the person's
        self.assertEqual(found["candidates"], [])
        mixed = [row("task-aa", title="check orders-nightly-load now"), row("orders-nightly-load")]
        self.assertEqual(supercand.find("check", mixed)["named"], [])

    def test_a_title_alone_never_names(self) -> None:
        only = [row("task-aa", title="Quarterly reconciliation")]
        found = supercand.find("quarterly reconciliation", only)
        self.assertEqual(found["named"], [])
        self.assertEqual([item["task"] for item in found["candidates"]], ["task-aa"])

    def test_a_ticket_alone_never_names(self) -> None:
        found = supercand.find("ado:48213", rows())
        self.assertEqual(found["named"], [])
        self.assertTrue(found["ask"])


class PickTests(unittest.TestCase):
    def test_valid_pick(self) -> None:
        found = supercand.find("the nightly thing, stop it", rows(), {"ref": "the nightly thing", "task": "orders-nightly-load"})
        self.assertEqual(found["named"], ["orders-nightly-load"])
        self.assertFalse(found["ask"])
        self.assertEqual(found["candidates"], [])
        self.assertEqual(supercand.line(found), 'The person picked orders-nightly-load for "the nightly thing".')

    def test_ref_not_in_the_words_is_ignored(self) -> None:
        found = supercand.find("stop it", rows(), {"ref": "the nightly thing", "task": "orders-nightly-load"})
        self.assertEqual(found["named"], [])
        self.assertIsNone(found["picked"])
        self.assertEqual(supercand.line(found), "")

    def test_unknown_task_or_bad_shape_is_ignored(self) -> None:
        for pick in ({"ref": "stop", "task": "nothing"}, {"ref": "", "task": "orders-nightly-load"}, {"ref": "stop"}, "x", 3, {"ref": 1, "task": 2}):
            self.assertEqual(supercand.find("stop it", rows(), pick)["named"], [])

    def test_pick_adds_to_what_the_words_name(self) -> None:
        found = supercand.find("stop billing-export-fix and that one", rows(), {"ref": "that one", "task": "orders-nightly-load"})
        self.assertEqual(found["named"], ["billing-export-fix", "orders-nightly-load"])


class BoundTests(unittest.TestCase):
    def test_many_rows_and_a_long_sentence(self) -> None:
        big = [row(f"job-{index}-load", title=f"Load number {index} of the orders") for index in range(5000)]
        start = time.time()
        found = supercand.find("the orders load and nightly billing export " * 3000, big)
        self.assertLess(time.time() - start, 5)
        self.assertLessEqual(len(found["candidates"]), 3)
        start = time.time()
        supercand.find("x" * 100000, big)
        supercand.find(("a-" * 50000) + " 12345 " + "ado:1" * 1000, big)
        self.assertLess(time.time() - start, 5)

    def test_words_that_are_not_text(self) -> None:
        self.assertEqual(supercand.find(["x"], rows())["named"], [])
        self.assertEqual(supercand.line(None), "")
        self.assertEqual(supercand.line({"ask": True, "candidates": [{"x": 1}]}), "")


if __name__ == "__main__":
    unittest.main()
