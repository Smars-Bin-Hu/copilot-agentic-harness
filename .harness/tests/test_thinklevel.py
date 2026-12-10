"""The brain slider (1.9): what a message runs on for each level, by the state of the chat. `brain.decide` is pure: every case here is a dict in, a dict out."""

from __future__ import annotations

import copy
import unittest
from typing import Any, Dict

import support  # noqa: F401 - the engine on the path

from modules.task import thinklevel as brain


def model(name: str, levels: Any = ("low", "medium", "high"), sizes: Any = (200000, 1000000)) -> Dict[str, Any]:
    return {"id": name, "name": name.title(), "thinking": {"levels": list(levels), "default": "medium", "key": "thinkingLevel", "labels": {item: item.upper() for item in levels}} if levels else None,
            "context": {"sizes": [{"id": size, "label": str(size)} for size in sizes], "default": sizes[0]} if sizes else None}


SONNET, OPUS, HAIKU = model("claude-sonnet-5.5"), model("claude-opus-5.5"), model("claude-haiku-5.5")
LISTED = {item["id"]: item for item in (SONNET, OPUS, HAIKU)}
RULES = copy.deepcopy(brain.DEFAULTS)


def facts(**over: Any) -> Dict[str, Any]:
    return {"base": SONNET, "strong": OPUS, "models": LISTED, "current": SONNET["id"], "cache": "warm", "history": 200000, "fresh": False, "prices": {}, **over}


class DecideCase(unittest.TestCase):
    def ran(self, level: int, **over: Any) -> Dict[str, Any]:
        return brain.decide(level, facts(**over), RULES)

    def on(self, found: Dict[str, Any]) -> str:
        return f"{found['model']['id'] if found['model'] else '-'} {found['effort']['id'] if found['effort'] else '-'}"

    def test_off_is_the_default_and_costs_one(self) -> None:
        found = self.ran(0)
        self.assertEqual((self.on(found), found["reason"], found["multiplier"], found["switch_credits"], found["later"]), ("claude-sonnet-5.5 medium", "default", 1.0, 0.0, None))
        self.assertEqual(found["context"], 0)  # the chat goes on with the model it has: no size is named, so its window stays
        self.assertEqual(self.ran(0, context_now=1000000)["context"], 1000000)  # the size its newest message asked for is repeated
        self.assertEqual(self.ran(0, fresh=True, context_now=1000000)["context"], 200000)  # a new chat: the largest size not over the rule's 200k
        light = model("claude-haiku-5.5", sizes=(100000, 936000))
        self.assertEqual(brain.context_for(light, 200000), 100000)  # measured on a real host: not 936000
        self.assertEqual(brain.context_for(light, 1000000), 936000)
        self.assertEqual(brain.context_for(light, 50000), 100000)  # none fits under: the smallest
        self.assertEqual(self.ran(2, cache="cold", context_now=1000000)["context"], 200000)  # another model: its own size
        self.assertEqual(found["effort"]["name"], "MEDIUM")  # the host's own label goes with the id

    def test_deep_keeps_the_model_and_thinks_longer(self) -> None:
        for over in ({"cache": "cold"}, {"history": 100000}, {"fresh": True}):
            found = self.ran(1, **over)
            self.assertEqual((self.on(found), found["switch_credits"]), ("claude-sonnet-5.5 high", 0.0), over)
        self.assertEqual(self.ran(1, cache="cold")["reason"], "same_model")
        self.assertGreater(self.ran(1, cache="cold")["multiplier"], 1.0)
        self.assertLess(self.ran(1, cache="cold")["multiplier"], self.ran(3)["multiplier"])

    def test_a_new_thinking_level_on_the_same_model_goes_with_the_next_message(self) -> None:
        # the person's rule, 2026-12-08: the level they set counts at once, on a warm long chat too (it waited for the pause from 2026-12-01)
        for over in ({"effort_now": "medium"}, {"cache": None, "effort_now": "medium"}, {}, {"effort_now": "high"}, {"autorun": True, "effort_now": "medium"}):
            found = self.ran(1, **over)
            self.assertEqual((self.on(found), found["reason"], found["later"], found["switch_credits"]), ("claude-sonnet-5.5 high", "same_model", None, 0.0), over)
        for over in ({"effort_now": "high"}, {}, {"autorun": True, "effort_now": "high"}):  # back down at once too
            found = self.ran(0, **over)
            self.assertEqual((self.on(found), found["reason"], found["later"]), ("claude-sonnet-5.5 medium", "default", None), over)
        found = self.ran(2, current=OPUS["id"], effort_now="high")  # Max to Smart on the stronger model
        self.assertEqual((self.on(found), found["reason"], found["later"]), ("claude-opus-5.5 medium", "same_model", None))

    def test_smart_waits_while_the_cache_is_warm_and_the_chat_is_long(self) -> None:
        found = self.ran(2)
        self.assertEqual((self.on(found), found["reason"], found["switch_credits"]), ("claude-sonnet-5.5 high", "cache_warm_wait", 0.0))  # the model waits; its own model runs the step between meanwhile
        self.assertEqual((found["later"]["model"]["id"], found["later"]["effort"]["id"]), ("claude-opus-5.5", "medium"))
        self.assertGreater(found["later"]["multiplier"], found["multiplier"])
        self.assertGreater(found["multiplier"], self.ran(0)["multiplier"])  # dearer than the default, cheaper than the level's own model
        for now in ("medium", "high", "low", ""):  # whatever the chat's newest message named
            self.assertEqual(self.on(self.ran(2, effort_now=now)), "claude-sonnet-5.5 high", now)
        self.assertEqual(self.on(self.ran(2, autorun=True)), "claude-sonnet-5.5 high")  # autorun has no pause: the step between is what the run gets

    def test_the_step_between_is_the_nearest_one_the_chats_own_model_has(self) -> None:
        on_opus = {"current": OPUS["id"]}
        for level, now in ((0, "high"), (0, "medium"), (1, "high"), (1, "medium")):  # down from the stronger model: it thinks at the default while it waits
            found = self.ran(level, effort_now=now, **on_opus)
            self.assertEqual((self.on(found), found["reason"], found["later"]["model"]["id"]), ("claude-opus-5.5 medium", "cache_warm_wait", "claude-sonnet-5.5"), (level, now))
        self.assertEqual(self.ran(1, **on_opus)["later"]["effort"]["id"], "high")  # what it turns into at the pause is the level itself
        on_haiku = {"current": HAIKU["id"]}  # a model that is neither: the level's own thinking, as that model has it
        self.assertEqual([self.on(self.ran(level, **on_haiku)) for level in (0, 1, 2)], ["claude-haiku-5.5 medium", "claude-haiku-5.5 high", "claude-haiku-5.5 medium"])
        few = model("claude-sonnet-5.5", ("low", "medium"))  # no `high`: the strongest it has
        self.assertEqual(self.on(brain.decide(2, facts(base=few, models=dict(LISTED, **{few["id"]: few})), RULES)), "claude-sonnet-5.5 medium")
        bare = model("claude-sonnet-5.5", ())  # no levels: none is named
        self.assertEqual(self.on(brain.decide(2, facts(base=bare, models=dict(LISTED, **{bare["id"]: bare})), RULES)), "claude-sonnet-5.5 -")

    def test_smart_switches_when_the_cache_is_cold(self) -> None:
        found = self.ran(2, cache="cold")
        self.assertEqual((self.on(found), found["reason"], found["switch_credits"], found["later"]), ("claude-opus-5.5 medium", "cache_cold", 0.0, None))

    def test_smart_switches_when_the_chat_is_short(self) -> None:
        found = self.ran(2, history=20000)
        self.assertEqual((self.on(found), found["reason"]), ("claude-opus-5.5 medium", "history_short"))
        self.assertEqual(found["switch_credits"], 10.0)  # 20k tokens written at 500 a million
        self.assertEqual(self.ran(2, history=115000)["reason"], "history_short")  # 55k fixed start + 60k of history: the line itself is still short
        self.assertEqual(self.ran(2, history=115001)["reason"], "cache_warm_wait")

    def test_a_cache_that_is_not_known_is_taken_as_warm(self) -> None:
        self.assertEqual(self.ran(2, cache=None)["reason"], "cache_warm_wait")
        self.assertEqual(self.ran(2, cache=None, history=None)["reason"], "cache_warm_wait")  # no size either: nothing is paid on a guess

    def test_a_change_of_model_that_waits_says_what_the_rewrite_would_have_cost(self) -> None:
        now = brain.decide(2, facts(history=200000), dict(RULES, switch_tokens=10 ** 9))  # the same chat, switched at once: what it pays
        self.assertEqual(self.ran(2, history=200000)["avoided_credits"], now["switch_credits"])
        self.assertGreater(now["switch_credits"], 0)
        self.assertIsNone(self.ran(2, cache=None, history=None)["avoided_credits"])  # no size: no figure
        self.assertIsNone(self.ran(1, effort_now="medium")["avoided_credits"])  # a new thinking level: the model stays, nothing is put off
        self.assertIsNone(self.ran(2, history=20000)["avoided_credits"])  # switched: nothing was put off
        self.assertIsNone(self.ran(0)["avoided_credits"])

    def test_max_switches_now_and_says_what_it_costs(self) -> None:
        found = self.ran(3)
        self.assertEqual((self.on(found), found["reason"], found["switch_credits"], found["later"]), ("claude-opus-5.5 high", "switch_now", 100.0, None))  # 200k at 500 a million
        self.assertIsNone(self.ran(3, history=None)["switch_credits"])  # the size is not known: the cost is not made up
        self.assertEqual((self.ran(3, cache="cold")["reason"], self.ran(3, cache="cold")["switch_credits"]), ("cache_cold", 0.0))

    def test_autorun_goes_down_at_once_when_the_calls_ahead_pay_for_it(self) -> None:
        on_opus = {"current": OPUS["id"], "autorun": True}
        found = self.ran(0, **on_opus)
        self.assertEqual((self.on(found), found["reason"], found["later"]), ("claude-sonnet-5.5 medium", "autorun_down", None))  # no pause comes under autorun: waiting would keep 2x
        self.assertEqual(found["switch_credits"], 50.0)  # 200k written once at 250 a million
        self.assertEqual(self.ran(1, **on_opus)["reason"], "autorun_down")
        self.assertEqual(self.ran(0, current=OPUS["id"])["reason"], "cache_warm_wait")  # a person's chat waits for the pause, as before
        self.assertEqual(brain.decide(0, facts(**on_opus), dict(RULES, down_payback_calls=0))["reason"], "cache_warm_wait")  # 0 turns it off
        self.assertEqual(brain.decide(0, facts(**on_opus), dict(RULES, down_payback_calls=20))["reason"], "cache_warm_wait")  # 20 calls do not pay for the rewrite (about 21 are needed)
        self.assertEqual(self.ran(0, history=None, **on_opus)["reason"], "cache_warm_wait")  # no size: nothing is paid on a guess
        self.assertEqual(self.ran(2, current=HAIKU["id"], autorun=True)["reason"], "cache_warm_wait")  # going up is not a saving: it waits for the next cheap moment (the pit stop's compaction)
        self.assertEqual(self.ran(0, current=HAIKU["id"], autorun=True)["reason"], "cache_warm_wait")
        self.assertIn("autorun_down", brain.REASONS)

    def test_a_new_chat_pays_no_switch(self) -> None:
        for over in ({"fresh": True}, {"current": ""}):
            found = self.ran(2, **over)
            self.assertEqual((self.on(found), found["reason"], found["switch_credits"]), ("claude-opus-5.5 medium", "fresh_chat", 0.0))
        self.assertEqual(self.ran(0, fresh=True)["reason"], "default")

    def test_once_on_the_strong_model_the_chat_stays_there(self) -> None:
        found = self.ran(2, current=OPUS["id"])
        self.assertEqual((self.on(found), found["reason"], found["later"]), ("claude-opus-5.5 medium", "same_model", None))  # warm, and no way back to the weaker model with high thinking

    def test_going_down_waits_for_a_cheap_moment_too(self) -> None:
        found = self.ran(0, current=OPUS["id"])
        self.assertEqual((self.on(found), found["reason"], found["later"]["model"]["id"]), ("claude-opus-5.5 medium", "cache_warm_wait", "claude-sonnet-5.5"))
        self.assertEqual(self.on(self.ran(1, current=OPUS["id"], effort_now="medium")), "claude-opus-5.5 medium")  # deep while it waits: the stronger model at the default is the step nearest to it
        self.assertEqual(self.on(self.ran(0, current=OPUS["id"], cache="cold")), "claude-sonnet-5.5 medium")

    def test_a_chat_on_a_model_the_host_does_not_list_names_no_model_while_it_waits(self) -> None:
        found = self.ran(2, current="some-other-model")
        self.assertEqual((found["model"], found["effort"], found["multiplier"], found["reason"]), (None, None, None, "cache_warm_wait"))
        self.assertEqual(found["later"]["model"]["id"], "claude-opus-5.5")

    def test_the_persons_cap_stops_the_slider_and_every_decision(self) -> None:
        held = facts(cap=1, fresh=True)
        self.assertEqual(brain.top(held), (1, "capped"))
        found = brain.decide(3, held, RULES)
        self.assertEqual((found["level"], self.on(found)), (1, "claude-sonnet-5.5 high"))  # Max asked, Deep given: no Opus
        self.assertEqual([item["level"] for item in brain.preview(held, RULES)["levels"]], [0, 1])
        self.assertEqual(brain.top(facts(cap=0)), (0, "capped"))
        self.assertEqual(brain.top(facts(cap=3)), (3, ""))  # a cap at the top changes nothing
        self.assertEqual(brain.top(facts(cap=2, strong=None)), (1, "no_stronger"))  # the lower of the two holds
        for odd in (None, True, -1, 7, "1"):
            self.assertEqual(brain.top(facts(cap=odd)), (3, ""))

    def test_without_a_stronger_model_the_slider_ends_at_deep(self) -> None:
        for strong in (None, SONNET):
            held = facts(strong=strong)
            self.assertEqual(brain.top(held), (1, "no_stronger"))
            found = brain.decide(3, held, RULES)
            self.assertEqual((found["level"], self.on(found), found["reason"]), (1, "claude-sonnet-5.5 high", "same_model"))
            self.assertEqual([item["level"] for item in brain.preview(held, RULES)["levels"]], [0, 1])

    def test_without_a_model_list_the_level_is_kept_and_nothing_is_named(self) -> None:
        held = facts(base=None, strong=None, models={})
        found = brain.decide(2, held, RULES)
        self.assertEqual((found["level"], found["model"], found["effort"], found["multiplier"], found["reason"]), (2, None, None, None, "no_models"))
        seen = brain.preview(held, RULES)
        self.assertEqual((seen["max_level"], seen["max_reason"], len(seen["levels"])), (3, "no_models", 4))

    def test_preview_has_every_level(self) -> None:
        seen = brain.preview(facts(), RULES)
        self.assertEqual((seen["max_level"], seen["max_reason"], [item["level"] for item in seen["levels"]]), (3, "", [0, 1, 2, 3]))
        self.assertTrue(all(item["reason"] in brain.REASONS for item in seen["levels"]))

    def test_the_mark_figure_does_not_move_with_the_cache(self) -> None:
        self.assertEqual(brain.nominal(2, facts(cache="warm"), RULES), brain.nominal(2, facts(cache="cold"), RULES))
        self.assertEqual(brain.nominal(2, facts(), RULES), 2.0)  # every token of the stronger model is twice the price
        self.assertEqual(brain.nominal(0, facts(), RULES), 1.0)


class WindowCase(unittest.TestCase):
    def size(self, level: int = 0, **over: Any) -> Any:
        found = brain.decide(level, facts(**over), RULES)
        return found["context"], found["context_reason"]

    def test_a_new_chat_opens_small_unless_the_task_needs_more(self) -> None:
        self.assertEqual(self.size(fresh=True), (200000, "default"))
        self.assertEqual(self.size(fresh=True, reread=100000), (200000, "default"))  # the line itself is still small
        self.assertEqual(self.size(fresh=True, reread=100001), (1000000, "big_start"))
        self.assertEqual(self.size(fresh=True, compactions=1), (200000, "default"))
        self.assertEqual(self.size(fresh=True, compactions=2), (1000000, "compacted"))
        self.assertEqual(self.size(2, fresh=True, reread=150000), (1000000, "big_start"))  # the stronger model of a new chat too

    def test_a_chat_that_goes_on_keeps_its_window(self) -> None:
        self.assertEqual(self.size(reread=500000), (0, "kept"))  # nothing is named: the chat keeps what it has; what a new chat would read back does not count
        self.assertEqual(self.size(reread=500000, compactions=1), (0, "kept"))  # once is under the line
        self.assertEqual(self.size(context_now=200000, compactions=1), (200000, "kept"))
        self.assertEqual(self.size(context_now=1000000, compactions=5), (1000000, "kept"))  # it has the large window already
        self.assertEqual(self.size(window=1000000, compactions=5), (0, "kept"))  # so the host says, though no message named a size
        self.assertEqual(self.size(1, context_now=200000), (200000, "kept"))  # deep: the same model

    def test_a_chat_on_the_large_window_goes_back_to_the_small_one_in_a_new_stage_when_it_fits(self) -> None:
        # the person's rule, 2026-12-10: the large window is for the stage that needed it; left on, later stages have no stop inside a turn
        fits = dict(context_now=1000000, compactions=0, reread=40000, history=60000)
        self.assertEqual(self.size(**fits), (200000, "stage"))
        self.assertEqual(self.size(**dict(fits, compactions=1)), (200000, "stage"))  # under the line
        self.assertEqual(self.size(**dict(fits, history=100000)), (200000, "stage"))  # half of the small window is still in
        self.assertEqual(self.size(**dict(fits, context_now=None, window=872000)), (200000, "stage"))  # no size named: the host's window says it is large
        self.assertEqual(self.size(1, **fits), (200000, "stage"))  # deep: the same model
        self.assertEqual(self.size(**dict(fits, autorun=True)), (200000, "stage"))
        self.assertEqual(self.size(**dict(fits, compactions=2)), (1000000, "kept"))  # the stage still needs it
        self.assertEqual(self.size(**dict(fits, compactions=None)), (1000000, "kept"))  # not known is not gone
        self.assertEqual(self.size(**dict(fits, history=100001)), (1000000, "kept"))  # Copilot would sum it up at once
        self.assertEqual(self.size(**dict(fits, history=None)), (1000000, "kept"))
        self.assertEqual(self.size(**dict(fits, reread=100001)), (1000000, "kept"))  # it opened large for its start, and still would
        self.assertEqual(self.size(**dict(fits, reread=None)), (1000000, "kept"))
        self.assertEqual(self.size(**dict(fits, context_now=200000)), (200000, "kept"))  # on the small one already
        self.assertEqual(self.size(**dict(fits, context_now=None, window=200000)), (0, "kept"))
        self.assertEqual(self.size(**dict(fits, context_now=None)), (0, "kept"))  # nothing known about its size
        light = model("claude-haiku-5.5", sizes=(100000, 936000))  # a price step: a big start was never its reason, so what a new chat reads back does not hold it
        found = brain.decide(0, facts(base=light, models={light["id"]: light}, current=light["id"], context_now=936000, compactions=0, reread=500000, history=40000), RULES)
        self.assertEqual((found["context"], found["context_reason"]), (100000, "stage"))
        found = brain.decide(0, facts(base=light, models={light["id"]: light}, current=light["id"], context_now=936000, compactions=0, history=60000), RULES)
        self.assertEqual((found["context"], found["context_reason"]), (936000, "kept"))
        one = model("claude-sonnet-5.5", sizes=(1000000,))  # no smaller size to go back to
        found = brain.decide(0, facts(base=one, models={one["id"]: one}, **fits), RULES)
        self.assertEqual((found["context"], found["context_reason"]), (1000000, "kept"))

    def test_a_chat_that_goes_on_gets_the_large_window_with_its_next_message_once_its_stage_was_compacted_twice(self) -> None:
        # the person's rule, 2026-12-08: the chat that was summed up is the one that needs the window; it does not wait for a new chat
        self.assertEqual(self.size(context_now=200000, compactions=2), (1000000, "compacted"))
        self.assertEqual(self.size(compactions=2), (1000000, "compacted"))  # no size named so far, and the host's window not known
        self.assertEqual(self.size(window=200000, compactions=3), (1000000, "compacted"))
        self.assertEqual(self.size(window=872000, compactions=3), (0, "kept"))  # the host shows the prompt limit, which is under the size: over 200,000 means it is on the large one already
        self.assertEqual(self.size(1, context_now=200000, compactions=5), (1000000, "compacted"))  # deep: the same model
        self.assertEqual(self.size(2, context_now=200000, compactions=2), (1000000, "compacted"))  # the model waits for the pause; the window does not
        self.assertEqual(self.size(context_now=200000, compactions=2, autorun=True), (1000000, "compacted"))
        self.assertEqual(self.size(context_now=200000, compactions=None), (200000, "kept"))  # no record: not known is not twice
        light = model("claude-haiku-5.5", sizes=(100000, 936000))  # the host's own spelling of the large size
        found = brain.decide(0, facts(base=light, models={light["id"]: light}, current=light["id"], context_now=100000, compactions=2), RULES)
        self.assertEqual((found["context"], found["context_reason"]), (936000, "compacted"))
        found = brain.decide(0, facts(base=light, models={light["id"]: light}, current=light["id"], context_now=936000, compactions=2), RULES)
        self.assertEqual((found["context"], found["context_reason"]), (936000, "kept"))
        one = model("claude-sonnet-5.5", sizes=(200000,))  # no larger size to give
        found = brain.decide(0, facts(base=one, models={one["id"]: one}, context_now=200000, compactions=2), RULES)
        self.assertEqual((found["context"], found["context_reason"]), (200000, "kept"))

    def test_a_switch_of_model_takes_the_window_the_task_needs(self) -> None:
        self.assertEqual(self.size(2, cache="cold", compactions=2), (1000000, "compacted"))  # another model: the chat is written again anyway
        self.assertEqual(self.size(2, cache="cold", reread=300000), (200000, "default"))  # the start of a chat that goes on is not what it reads back
        self.assertEqual(self.size(2, cache="cold"), (200000, "default"))

    def test_a_model_without_the_large_size_gets_its_largest(self) -> None:
        small = model("claude-sonnet-5.5", sizes=(128000, 400000))
        found = brain.decide(0, facts(base=small, models={small["id"]: small}, current=small["id"], fresh=True, reread=200000), RULES)
        self.assertEqual((found["context"], found["context_reason"]), (400000, "big_start"))
        bare = model("claude-sonnet-5.5", sizes=())
        found = brain.decide(0, facts(base=bare, models={bare["id"]: bare}, fresh=True, reread=200000), RULES)
        self.assertEqual((found["context"], found["context_reason"]), (0, "none"))

    def test_the_rules_can_switch_it_off(self) -> None:
        rules = dict(RULES, big_after_compactions=0, big_start_tokens=10 ** 9)
        self.assertEqual(brain.decide(0, facts(fresh=True, reread=500000, compactions=9), rules)["context"], 200000)
        found = brain.decide(0, facts(context_now=200000, compactions=9), rules)  # the chat that goes on too
        self.assertEqual((found["context"], found["context_reason"]), (200000, "kept"))

    def test_every_answer_names_a_known_reason(self) -> None:
        for over in ({}, {"fresh": True}, {"fresh": True, "reread": 200000}, {"compactions": 3, "cache": "cold"}, {"compactions": 3}, {"base": None}):
            for level in brain.LEVELS:
                self.assertIn(brain.decide(level, facts(**over), RULES)["context_reason"], brain.CONTEXT_REASONS)


class PartsCase(unittest.TestCase):
    def test_level_of(self) -> None:
        self.assertEqual([brain.level_of(item) for item in (0, 3, "2", " 1 ", 4, -1, None, True, "x", 1.5)], [0, 3, 2, 1, 0, 0, 0, 0, 0, 0])

    def test_tier_model_takes_the_first_pattern_that_fits_and_the_newest_name(self) -> None:
        listed = [model("claude-sonnet-4"), model("claude-sonnet-4.5"), model("claude-sonnet-10"), model("gpt-9")]
        self.assertEqual(brain.tier_model(listed, ["claude-opus-*", "claude-sonnet-*"])["id"], "claude-sonnet-10")
        self.assertEqual(brain.tier_model(listed, ["gpt-9", "claude-sonnet-*"])["id"], "gpt-9")
        self.assertIsNone(brain.tier_model(listed, ["claude-opus-*"]))
        self.assertIsNone(brain.tier_model(listed, None))

    def test_effort_for(self) -> None:
        self.assertEqual(brain.effort_for(SONNET, "high", True), "high")
        self.assertEqual(brain.effort_for(model("m", ("low", "medium", "xhigh")), "high", True), "xhigh")  # the weakest above it
        self.assertEqual(brain.effort_for(model("m", ("low", "medium")), "high", True), "medium")  # none above: the strongest it has
        self.assertEqual(brain.effort_for(model("m", ("low", "high")), "medium", False), "")  # not raised and not there: the default is named only if the model has it
        self.assertEqual(brain.effort_for(model("m", ()), "high", True), "")
        self.assertEqual(brain.effort_for(None, "high", True), "")

    def test_context_for(self) -> None:
        self.assertEqual(brain.context_for(SONNET, 200000), 200000)
        self.assertEqual(brain.context_for(model("m", sizes=(100000, 400000)), 200000), 100000)  # the largest not over it, not the larger window
        self.assertEqual(brain.context_for(model("m", sizes=(100000,)), 200000), 100000)  # the only one
        self.assertEqual(brain.context_for(model("m", sizes=()), 200000), 0)
        self.assertEqual(brain.context_for({"id": "m", "context": {"sizes": [{"id": "long", "label": "Long"}]}}, 200000), 0)  # not a number: none asked

    def test_prices_seen_in_the_record_win_over_the_rules(self) -> None:
        held = facts(prices={"claude-opus-5.5": {"read": 30, "write": 500, "output": 1000}})
        self.assertEqual(brain.price_of("claude-opus-5.5", held, RULES)["read"], 30.0)
        self.assertEqual(brain.price_of("claude-sonnet-5.5", held, RULES)["read"], 10.0)
        self.assertIsNone(brain.price_of("unlisted-model", held, RULES))
        self.assertIsNone(brain.decide(2, facts(base=model("unlisted-model"), current="unlisted-model", cache="cold"), RULES)["multiplier"])  # no price for the default: no figure


if __name__ == "__main__":
    unittest.main()
