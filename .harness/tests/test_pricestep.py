"""1.9.6 (step 7, Q12): a model whose price steps up (Haiku 5.5: a call over 100,000 tokens of input costs five times as much) stays on its small window unless the stage was compacted twice; a message that names
no size names the size under the step; a warm chat of such a model on a larger window than it needs is compacted before the step; the prices are those the session records bill."""

from __future__ import annotations

import copy
from typing import Any, Dict

import support  # noqa: F401 - the engine on the path
from test_newchatmodel import MODELS, ModelCase
from test_thinklevel import OPUS, SONNET, model

from modules.task import policy, thinkfacts, thinklevel, thinkroute

HAIKU = model("claude-haiku-5.5", sizes=(100000, 936000))
RULES = copy.deepcopy(thinklevel.DEFAULTS)


def window(listed: Dict[str, Any], fresh: bool = True, **over: Any) -> Any:
    return thinklevel.window(listed, fresh, "", {"reread": 0, "compactions": 0, **over}, RULES)


class WindowTests(ModelCase):
    def test_the_price_steps_are_in_the_rules_and_the_policy_file(self) -> None:
        self.assertEqual(thinklevel.price_step("claude-haiku-5.5", RULES), {"tokens": 100000, "times": 5})
        self.assertIsNone(thinklevel.price_step("claude-sonnet-5.5", RULES))
        held = thinkfacts.rules(self.root)
        self.assertEqual(held["price_steps"], RULES["price_steps"])  # the shipped policy says the same
        self.assertEqual((held["price_step_margin"], held["prices"]["claude-sonnet-*"]["output"]), (20000, 1000))
        self.assertEqual(policy.POLICY_SCHEMA["properties"]["think"]["properties"]["price_steps"], {"type": "object"})

    def test_a_big_start_does_not_open_haiku_large_but_two_compactions_do(self) -> None:
        self.assertEqual(window(HAIKU, reread=500000), (100000, "default"))  # a stepped model: not for a big start
        self.assertEqual(window(SONNET, reread=500000), (1000000, "big_start"))  # any other model: as before
        self.assertEqual(window(HAIKU, compactions=2), (936000, "compacted"))  # today's rule, kept: the same stage was compacted twice
        self.assertEqual(window(HAIKU, compactions=1), (100000, "default"))

    def test_a_message_that_names_no_size_names_the_size_under_the_step(self) -> None:
        named = thinkfacts.sized(self.root, self.vs, {"id": "claude-haiku-5.5"})
        self.assertEqual(named["config"]["contextSize"], 200000)  # this fixture lists 200K and 1M: the largest not over the step is its smallest, 200K (below); the real host test is the next class

    def test_a_new_task_that_names_haiku_with_no_size_does_not_open_it_large(self) -> None:
        """Walk C1 (1.9.6): `/api/create` with a model and no context, mode `me`, opened Haiku on the host's largest window while the head said 100K."""
        from unittest import mock
        for mode in ("me", "harness"):
            plan = {"kind": "dev", "model": {"id": "claude-haiku-5.5"}}
            with mock.patch.object(thinkfacts, "mode", return_value=mode), mock.patch.object(thinkfacts, "collect_live", side_effect=RuntimeError("no facts")):
                thinkfacts.plan_new(self.root, self.vs, plan, None)
            self.assertEqual(plan["model"]["config"]["contextSize"], 200000, mode)

    def test_sized_leaves_other_models_and_named_sizes_alone(self) -> None:
        self.assertEqual(thinkfacts.sized(self.root, self.vs, {"id": "claude-sonnet-5.5"}), {"id": "claude-sonnet-5.5"})
        self.assertEqual(thinkfacts.sized(self.root, self.vs, {"id": "claude-haiku-5.5", "config": {"contextSize": 936000}}), {"id": "claude-haiku-5.5", "config": {"contextSize": 936000}})
        self.assertIsNone(thinkfacts.sized(self.root, self.vs, None))
        self.assertEqual(thinkfacts.sized(self.root, self.vs, {"id": "claude-haiku-5.5", "config": {"thinkingLevel": "low"}})["config"]["thinkingLevel"], "low")


class HostWithTheRealSizes(ModelCase):
    def test_the_size_under_the_step_is_100k_on_a_host_that_lists_100k_and_1m(self) -> None:
        self.vs.model_list = lambda: [dict(item, context={"sizes": [{"id": 100000}, {"id": 936000}], "default": 100000}) if item["id"] == "claude-haiku-5.5" else item for item in MODELS]  # type: ignore[method-assign]
        self.assertEqual(thinkfacts.sized(self.root, self.vs, {"id": "claude-haiku-5.5"})["config"]["contextSize"], 100000)
        found = thinkfacts.new_chat_model(self.root, self.vs, "", {"kind": "qa"}, {"id": "claude-haiku-5.5"})[0]  # the person picked Haiku and no size
        self.assertEqual(found["config"]["contextSize"], 100000)


class GuardTests(ModelCase):
    FACTS = {"bound": True, "state": "idle", "cache": "warm", "history": 85000, "fixed": 55000, "reread": 18000, "handoff": "fresh", "autorun": False, "making": False,
             "model": "claude-haiku-5.5", "window": 872000, "compactions": 0}

    def placed(self, **over: Any) -> Dict[str, Any]:
        facts = dict(self.FACTS, **over)
        return thinkroute.step_guard(facts, RULES, thinkroute.place(facts, RULES))

    def test_the_line_is_the_step_less_the_margin(self) -> None:
        self.assertEqual(thinkroute.step_line("claude-haiku-5.5", RULES), 80000.0)
        self.assertIsNone(thinkroute.step_line("claude-sonnet-5.5", RULES))

    def test_a_warm_haiku_chat_on_a_big_window_compacts_before_the_step(self) -> None:
        found = self.placed()
        self.assertEqual((found["chat"], found["reason"], found["compact_line"]), ("compact", "price_step", 80000.0))
        self.assertEqual(self.placed(history=70000)["chat"], "keep")  # under the line
        self.assertEqual(thinkroute.place(dict(self.FACTS), RULES)["chat"], "keep")  # `place` itself is not changed: it kept this chat

    def test_it_leaves_a_chat_alone_that_has_a_reason_for_its_window_or_is_not_stepped(self) -> None:
        self.assertEqual(self.placed(window=100000)["chat"], "keep")  # the small window: Copilot compacts there itself
        self.assertEqual(self.placed(compactions=2)["chat"], "keep")  # the same stage was compacted twice: large on purpose
        self.assertEqual(self.placed(model="claude-sonnet-5.5")["chat"], "keep")
        self.assertEqual(self.placed(cache="cold")["chat"], "keep")  # a cold chat is `place`'s to decide (this one is under its new-chat line)
        self.assertEqual(self.placed(state="busy")["reason"], "not_idle")
        self.assertEqual(self.placed(autorun=True)["chat"], "keep")
        self.assertEqual(self.placed(window=None)["chat"], "keep")  # not known: as before
        self.assertEqual(self.placed(history=900000)["chat"], "compact")  # place's own line still compacts it, with its own reason
        self.assertEqual(self.placed(history=900000)["reason"], "warm_full")

    def test_the_board_uses_the_guard(self) -> None:
        import inspect

        self.assertIn("thinkroute.step_guard(route, held, found)", inspect.getsource(thinkfacts.place_of))
