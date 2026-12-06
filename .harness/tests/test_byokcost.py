"""`core/byokcost.py` (1.10, the CLI way): the estimate of what model calls on the person's API key cost. The token numbers are copied from six real calls of the 2026-12-06 spike
(Copilot CLI 1.0.121, Claude Haiku 5.5 on an API key; the ids are cut): the S8 turn (two calls on the key, two of a Copilot subagent) and the S10 turn after 30 idle minutes (the cache was written again)."""

from __future__ import annotations

import json
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

import support  # noqa: F401

from core import acpbridge, byokcost


def call(model: str, status: str, sent: int, out: int, read: int, write: int, kind: str = "conversation-agent") -> Dict[str, Any]:
    display = "Claude Haiku 5.5 (API key)" if status == "unavailable" else model
    return {"model": model, "modelDisplayName": display, "aiCreditsStatus": status, "cost": 0.0 if status == "unavailable" else 1.0,
            "inputTokens": sent, "outputTokens": out, "cacheReadTokens": read, "cacheWriteTokens": write, "interactionType": kind}


# S8: a turn with a subagent (explore ran on a Copilot model)
S8_FIRST = call("claude-haiku-5-5", "unavailable", 26026, 217, 0, 26022)
S8_SUB1 = call("gpt-6-luna", "complete", 4472, 44, 0, 4469, "conversation-subagent")
S8_SUB2 = call("gpt-6-luna", "complete", 4530, 8, 4469, 58, "conversation-subagent")
S8_LAST = call("claude-haiku-5-5", "unavailable", 26255, 9, 26022, 231)
# S10: the first call of a chat, then one 30 minutes later: nothing read from the cache, all written again
S10_WARM = call("claude-haiku-5-5", "unavailable", 35547, 43, 20242, 15301)
S10_LATE = call("claude-haiku-5-5", "unavailable", 36003, 3, 0, 35999)
SIX = [S8_FIRST, S8_SUB1, S8_SUB2, S8_LAST, S10_WARM, S10_LATE]

# by hand, $ per million: in 0.10, out 0.50, cache read 0.01, cache write 0.125 (prompt up to 100K)
WANT = {
    "S8_FIRST": (4 * 0.10 + 217 * 0.50 + 0 * 0.01 + 26022 * 0.125) / 1e6,   # 0.00336165
    "S8_LAST": (2 * 0.10 + 9 * 0.50 + 26022 * 0.01 + 231 * 0.125) / 1e6,    # 0.000293795
    "S10_WARM": (4 * 0.10 + 43 * 0.50 + 20242 * 0.01 + 15301 * 0.125) / 1e6,  # 0.002136945
    "S10_LATE": (4 * 0.10 + 3 * 0.50 + 0 * 0.01 + 35999 * 0.125) / 1e6,     # 0.004501775
}


class CallTests(unittest.TestCase):
    def setUp(self) -> None:
        self.prices = byokcost.table()

    def test_each_call_on_the_key(self) -> None:
        for name in WANT:
            with self.subTest(name):
                self.assertAlmostEqual(byokcost.call_usd(globals()[name], self.prices), WANT[name], places=12)

    def test_plain_input_is_input_less_the_cache(self) -> None:
        self.assertEqual(byokcost.tokens_of(S10_WARM), {"in": 4, "out": 43, "read": 20242, "write": 15301, "prompt": 35547})

    def test_copilot_calls_are_not_on_the_key(self) -> None:
        self.assertFalse(byokcost.on_key(S8_SUB1))
        self.assertFalse(byokcost.on_key(call("claude-haiku-5.5", "complete", 55144, 201, 0, 55140)))  # the same model through Copilot: its credits, not the key
        self.assertTrue(byokcost.on_key(S8_FIRST))

    def test_the_six_calls(self) -> None:
        tally = byokcost.Tally()
        for one in SIX:
            tally.add(one, self.prices)
        self.assertEqual(tally.calls, 4)
        self.assertEqual(tally.unpriced, 0)
        self.assertAlmostEqual(tally.usd, sum(WANT.values()), places=12)
        self.assertAlmostEqual(tally.out()["usd"], 0.010294, places=6)

    def test_the_idle_gap_costs_more(self) -> None:  # S10: the same chat after 30 minutes pays the cache write again
        self.assertGreater(byokcost.call_usd(S10_LATE, self.prices), 2 * byokcost.call_usd(S10_WARM, self.prices) - 0.0001)

    def test_a_long_prompt_takes_the_higher_price(self) -> None:
        big = call("claude-haiku-5-5", "unavailable", 150_000, 1000, 100_000, 40_000)
        want = (10_000 * 0.50 + 1000 * 2.50 + 100_000 * 0.05 + 40_000 * 0.625) / 1e6
        self.assertAlmostEqual(byokcost.call_usd(big, self.prices), want, places=12)
        edge = call("claude-haiku-5-5", "unavailable", 100_000, 0, 0, 0)
        self.assertAlmostEqual(byokcost.call_usd(edge, self.prices), 100_000 * 0.10 / 1e6, places=12)  # 100K is still the low price

    def test_names(self) -> None:
        for name in ("anthropic/claude-haiku-5-5", "claude-haiku-5.5", "CLAUDE-HAIKU-5-5", "claude-haiku-5-5-20261001"):
            with self.subTest(name):
                self.assertIs(byokcost.price_of(self.prices, name), self.prices["models"]["claude-haiku-5-5"])
        self.assertIsNone(byokcost.price_of(self.prices, "anthropic/claude-haiku-5"))

    def test_a_model_with_no_price_is_never_free(self) -> None:
        tally = byokcost.Tally()
        tally.add(call("claude-unknown-9", "unavailable", 1000, 10, 0, 0), self.prices)
        self.assertEqual(tally.out(), {"usd": None, "calls": 1, "unpriced": 1})
        tally.add(S8_FIRST, self.prices)
        self.assertEqual(tally.out()["unpriced"], 1)
        self.assertAlmostEqual(tally.out()["usd"], round(WANT["S8_FIRST"], 6))

    def test_missing_tokens(self) -> None:
        self.assertIsNone(byokcost.call_usd({"model": "claude-haiku-5-5", "aiCreditsStatus": "unavailable"}, self.prices))


class PolicyTests(unittest.TestCase):
    def test_the_policy_changes_a_model_and_adds_one(self) -> None:
        policy = {"board": {"byok_prices": {"checked": "2027-01-02", "models": {
            "claude-haiku-5.5": {"in": 1, "out": 5, "read": 0.1, "write": 1.25},
            "anthropic/claude-new-6": {"in": 3, "out": 15, "read": 0.3, "write": 3.75},
            "claude-bad": {"in": 1}}}}}
        with mock.patch("core.config.load_policy", return_value=policy):
            found = byokcost.table(Path("/nowhere"))
        self.assertEqual(found["checked"], "2027-01-02")
        self.assertEqual(found["models"]["claude-haiku-5-5"]["in"], 1)
        self.assertNotIn("tiers", found["models"]["claude-haiku-5-5"])
        self.assertIn("claude-new-6", found["models"])
        self.assertNotIn("claude-bad", found["models"])  # a price without all four numbers is not taken
        self.assertEqual(byokcost.PRICES["models"]["claude-haiku-5-5"]["in"], 0.10)  # the built-in table is not changed

    def test_a_policy_that_cannot_be_read(self) -> None:
        with mock.patch("core.config.load_policy", side_effect=ValueError("broken")):
            self.assertEqual(byokcost.table(Path("/nowhere"))["models"]["claude-haiku-5-5"]["in"], 0.10)


def record(usage: Dict[str, Any], stamp: str) -> str:
    return json.dumps({"type": "session.usage_record", "data": {"usage": usage}, "timestamp": stamp})


class MonthTests(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Path(tempfile.mkdtemp(prefix="byok-"))
        self.addCleanup(shutil.rmtree, self.home, True)

    def chat(self, name: str, lines: List[str]) -> Path:
        folder = self.home / "session-state" / name
        folder.mkdir(parents=True)
        path = folder / "events.jsonl"
        path.write_text("\n".join(lines + [json.dumps({"type": "assistant.message", "data": {}})]) + "\n")
        return path

    def test_this_month_only(self) -> None:
        self.chat("a", [record(S8_FIRST, "2026-12-06T17:50:48.217Z"), record(S8_SUB1, "2026-12-06T17:50:49.698Z"), record(S8_LAST, "2026-12-06T17:50:50.638Z")])
        self.chat("b", [record(S10_WARM, "2026-12-06T17:53:38.439Z"), record(S10_LATE, "2026-12-06T18:23:40.089Z")])
        self.chat("old", [record(S10_LATE, "2026-11-20T10:00:00Z")])
        self.chat("copilot", [record(S8_SUB2, "2026-12-06T10:00:00Z")])
        now = time.mktime((2026, 12, 20, 12, 0, 0, 0, 0, -1))
        with mock.patch("core.config.load_policy", return_value={}):
            found = byokcost.month(Path("/nowhere"), self.home, now=now)
        self.assertEqual(found["chats"], 2)
        self.assertEqual(found["calls"], 4)
        self.assertEqual(found["since"], "2026-12-01")
        self.assertAlmostEqual(found["usd"], round(sum(WANT.values()), 6), places=6)

    def test_nothing_yet(self) -> None:
        with mock.patch("core.config.load_policy", return_value={}):
            found = byokcost.month(Path("/nowhere"), self.home)
        self.assertEqual((found["usd"], found["calls"], found["chats"]), (None, 0, 0))

    def test_a_changed_file_is_read_again(self) -> None:
        path = self.chat("a", [record(S8_FIRST, "2026-12-06T17:50:48.217Z")])
        now = time.mktime((2026, 12, 20, 12, 0, 0, 0, 0, -1))
        with mock.patch("core.config.load_policy", return_value={}):
            self.assertEqual(byokcost.month(Path("/nowhere"), self.home, now=now)["calls"], 1)
            with open(path, "a") as handle:
                handle.write(record(S8_LAST, "2026-12-06T17:50:50.638Z") + "\n")
            self.assertEqual(byokcost.month(Path("/nowhere"), self.home, now=now)["calls"], 2)


class BridgeTurnTests(unittest.TestCase):
    """The bridge adds up a turn's calls on the key and puts the sum on every usage of the turn (`_meta["harness.cost"]`)."""

    def test_the_s8_turn(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="byok-bridge-"))
        self.addCleanup(shutil.rmtree, root, True)
        bridge = acpbridge.Bridge(root, "copilot", {})
        one = acpbridge.Session("sid-1", acpbridge.SESSION_PREFIX + "sid-1", str(root))
        one.state["activeTurn"] = {"id": "t1", "responseParts": []}
        folder = bridge.home / "session-state" / "sid-1"
        folder.mkdir(parents=True)
        events = folder / "events.jsonl"
        sent: List[Dict[str, Any]] = []
        bridge._emit = lambda session, action, *rest: sent.append(action)  # type: ignore[assignment]
        with mock.patch("core.config.load_policy", return_value={}):
            events.write_text("\n".join(record(one_call, "2026-12-06T17:50:48Z") for one_call in (S8_FIRST, S8_SUB1)) + "\n")
            bridge._read_usage(one)
            events.write_text(events.read_text() + "\n".join(record(one_call, "2026-12-06T17:50:50Z") for one_call in (S8_SUB2, S8_LAST)) + "\n")
            bridge._read_usage(one)
        costs = [action["usage"]["_meta"].get("harness.cost") for action in sent]
        self.assertEqual(len(costs), 4)
        self.assertEqual(costs[0], {"usd": round(WANT["S8_FIRST"], 6), "calls": 1, "unpriced": 0})
        self.assertEqual(costs[-1], {"usd": round(WANT["S8_FIRST"] + WANT["S8_LAST"], 6), "calls": 2, "unpriced": 0})
        one.state["activeTurn"] = {"id": "t2", "responseParts": []}  # the next turn starts from 0
        with mock.patch("core.config.load_policy", return_value={}):
            events.write_text(events.read_text() + record(S10_WARM, "2026-12-06T17:53:38Z") + "\n")
            bridge._read_usage(one)
        self.assertEqual(sent[-1]["usage"]["_meta"]["harness.cost"]["calls"], 1)


if __name__ == "__main__":
    unittest.main()
