"""The models of autorun's agents when Harness cost optimization picks them (`subpick`): the person's table of 2026-12-01, worked out from the same facts as the brain slider."""

from __future__ import annotations

import copy
import unittest
from typing import Any, Dict

import support  # noqa: F401 - the engine on sys.path
from test_thinklevel import HAIKU, LISTED, OPUS, SONNET, facts

from modules.task import subpick, thinklevel

RULES = copy.deepcopy(thinklevel.DEFAULTS)


def picked(level: int, review: int = 1, **over: Any) -> Dict[str, Any]:
    return subpick.picks(level, facts(**over), RULES, review, 200000, 18000)


def role(found: Dict[str, Any], name: str) -> str:
    one = found[name]
    return f"{one['model']} {one['effort'] or '-'} {one['reason']}"


class MainAgentTests(unittest.TestCase):
    def test_with_review_on_the_flow_model_runs_the_run(self) -> None:
        self.assertEqual(role(picked(0, current=OPUS["id"]), "main"), "claude-sonnet-5.5 medium flow")  # hands out steps, reads summaries, counts passes
        self.assertEqual(role(picked(3, current=OPUS["id"]), "main"), "claude-sonnet-5.5 medium flow")  # the level is for the workers, not for handing out

    def test_with_review_off_the_chat_keeps_its_model_and_thinking(self) -> None:
        self.assertEqual(role(picked(2, review=0, current=OPUS["id"]), "main"), "claude-opus-5.5 - chat")  # it is the only one that checks the work
        self.assertEqual(role(picked(0, review=0, current=""), "main"), "claude-sonnet-5.5 medium chat")  # no chat model known: what the level gives

    def test_a_chat_below_the_flow_model_is_not_raised(self) -> None:
        self.assertEqual(role(picked(0, current=HAIKU["id"]), "main"), "claude-haiku-5.5 - chat")

    def test_no_model_list_picks_nothing(self) -> None:
        found = subpick.picks(2, facts(base=None, strong=None, models={}, current=""), RULES, 1, 200000, None)
        self.assertEqual([found[name]["reason"] for name in ("main", "worker", "reviewer")], ["none"] * 3)


class WorkerTests(unittest.TestCase):
    def test_a_worker_runs_on_what_the_level_gives_a_new_chat(self) -> None:
        self.assertEqual([role(picked(level), "worker") for level in range(4)],
                         ["claude-sonnet-5.5 medium level", "claude-sonnet-5.5 high level", "claude-opus-5.5 medium level", "claude-opus-5.5 high level"])
        self.assertEqual(role(picked(2, cache="warm", history=900000), "worker"), "claude-opus-5.5 medium level")  # a worker is a new chat: no warm cache to wait for

    def test_the_highest_level_holds(self) -> None:
        self.assertEqual(role(picked(3, cap=1), "worker"), "claude-sonnet-5.5 high level")
        self.assertEqual(picked(3, cap=1)["level"], 1)

    def test_a_step_with_no_files_gets_the_level_worker_pick_not_the_light_model(self) -> None:
        """1.9.7 (the person): a plan of an older version has no `(files: ...)`, and an agent may leave the note out; a step that writes must not run on the light model for that."""
        self.assertNotIn("reader", picked(0))
        for level in range(4):
            self.assertEqual(subpick.for_step(picked(level), {"files": [], "model": ""}, RULES), picked(level)["worker"])
        self.assertEqual(subpick.for_step(picked(0), {"files": [], "model": HAIKU["id"]}, RULES)["model"], SONNET["id"], "1.9.7: no worker below the flow tier, also when the step names one")

    def test_no_worker_runs_below_sonnet_medium(self) -> None:
        """1.9.7 (the person): Haiku is for the super agent, the Help desk and QA chats; a worker of a QA task, or of a step that names Haiku, runs on the flow model at medium thinking at least."""
        qa = picked(0, base=HAIKU, current=HAIKU["id"])  # a QA task: the brain level gives Haiku
        self.assertEqual(role(qa, "worker"), "claude-sonnet-5.5 medium worker_floor")
        self.assertEqual(subpick.for_step(qa, {"files": [], "model": HAIKU["id"]}, RULES)["model"], SONNET["id"])
        self.assertEqual(subpick.for_step(qa, {"files": [], "model": OPUS["id"]}, RULES)["model"], OPUS["id"])  # a step that names a stronger model keeps it
        self.assertEqual(role(picked(0), "worker"), "claude-sonnet-5.5 medium level")  # already at the floor: unchanged
        lone = picked(0, base=HAIKU, strong=None, current="", models={HAIKU["id"]: HAIKU})  # no flow model listed: nothing to raise to
        self.assertEqual(lone["worker"]["model"], HAIKU["id"])
        self.assertEqual(subpick.for_step(lone, {"files": [], "model": HAIKU["id"]}, RULES)["model"], HAIKU["id"])

    def test_each_step_gets_its_model(self) -> None:
        found = picked(0)
        self.assertEqual(found["top"], OPUS["id"])  # no highest level set: a step may ask for the strongest model
        self.assertEqual(subpick.for_step(found, {"files": ["a.sql"], "model": ""}, RULES)["model"], SONNET["id"])
        self.assertEqual(subpick.for_step(found, {"files": [], "model": ""}, RULES)["model"], SONNET["id"])  # 1.9.7: no files is not "only reads"
        self.assertEqual(subpick.for_step(found, {"files": ["a.sql"], "model": "Claude Opus 5.5 (copilot)"}, RULES), {"model": OPUS["id"], "effort": "", "reason": "step"})  # the plan marked it hard
        self.assertEqual(subpick.for_step(found, {"files": ["a.sql"], "model": "gpt-6-luna"}, RULES)["model"], SONNET["id"])  # no tier: the level's pick
        self.assertEqual(subpick.for_step(found, None, RULES)["model"], SONNET["id"])  # a call that names no step of the plan
        capped = picked(0, cap=0)
        self.assertEqual(capped["top"], SONNET["id"])
        self.assertEqual(subpick.for_step(capped, {"files": ["a.sql"], "model": OPUS["id"]}, RULES)["model"], SONNET["id"])  # above the highest level: not taken


class ReviewerTests(unittest.TestCase):
    def test_a_reviewer_is_always_the_strong_model(self) -> None:
        """1.9.6 (Q10): fixed on the strong tier, not lowered by the routing at any level; never below the worker as before."""
        self.assertEqual(role(picked(0), "reviewer"), "claude-opus-5.5 medium strong")
        self.assertEqual(role(picked(2), "reviewer"), "claude-opus-5.5 medium strong")
        self.assertEqual(subpick.reviewer(picked(0), ["claude-haiku-5.5", "Claude Opus 5.5"], RULES)["model"], OPUS["id"])
        self.assertEqual(subpick.reviewer(picked(0), ["claude-haiku-5.5"], RULES)["model"], OPUS["id"])
        no_strong = subpick.picks(0, facts(strong=None, models={SONNET["id"]: SONNET}), RULES, 1, 200000, 18000)  # no strong model listed: the flow model, as before
        self.assertEqual(role(no_strong, "reviewer"), "claude-sonnet-5.5 medium review")

    def test_a_call_fits_the_pick(self) -> None:
        wanted = {"model": SONNET["id"]}
        self.assertTrue(subpick.fits("Claude Sonnet 5.5 (copilot)", wanted, RULES, False))
        self.assertFalse(subpick.fits(OPUS["id"], wanted, RULES, False))  # a worker runs on the pick, not on a dearer one
        self.assertTrue(subpick.fits(OPUS["id"], wanted, RULES, True))  # a reviewer may be stronger
        self.assertFalse(subpick.fits(HAIKU["id"], wanted, RULES, True))
        self.assertFalse(subpick.fits("gpt-6-luna", wanted, RULES, True))  # no tier: not known to be as strong
        self.assertFalse(subpick.fits("", wanted, RULES, True))
        self.assertTrue(subpick.fits("anything", {"model": ""}, RULES, False))  # nothing picked: nothing checked


class PercentTests(unittest.TestCase):
    def test_the_run_compacts_where_layer_2_would(self) -> None:
        """1.9.6 (Q13): the line on the message part is compact_times x R + F, and the percent is of the message part: the window less F."""
        head = 58000
        line = RULES["compact_times"] * 18000 + head
        self.assertEqual(subpick.percent_of(200000, 18000, RULES, head), (round(100 * line / (200000 - head)), "route"))
        self.assertEqual(subpick.percent_of(1000000, 18000, RULES, head), (round(100 * line / (1000000 - head)), "route"))
        self.assertEqual(subpick.percent_of(1000000, 60000, RULES, head)[0], round(100 * (2.5 * 60000 + head) / (1000000 - head)))  # a task that reads more back
        self.assertEqual(subpick.percent_of(100000, 18000, RULES, head), (95, "route"))  # never past 95
        self.assertEqual(subpick.percent_of(200000, 18000, RULES), subpick.percent_of(200000, 18000, RULES, 58000), "no start measured: the default of a main chat")
        self.assertEqual(subpick.percent_of(200000, 18000, RULES, 8000)[0], round(100 * (45000 + 8000) / (200000 - 8000)), "a chat with a short start: its own F")
        self.assertEqual(subpick.percent_of(50000, 18000, RULES, 58000), (None, "window_unknown"), "a window no larger than the start has no message part")
        self.assertEqual(subpick.percent_of(200000, None, RULES)[0], subpick.percent_of(200000, RULES["reread_tokens"], RULES)[0])
        for nothing in (None, 0, "x", True):
            self.assertEqual(subpick.percent_of(nothing, 18000, RULES), (None, "window_unknown"))
        self.assertEqual((picked(0)["compact_percent"], picked(0)["compact_reason"]), subpick.percent_of(200000, 18000, RULES))


if __name__ == "__main__":
    unittest.main()
