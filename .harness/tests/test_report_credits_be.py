"""Report rebuild, back end: the one reading of Copilot's record (a full record of each model call, the Credits by cause), the Credits object of the report, and the Gate-first count of
failed, refused and held calls. The rows are shaped like Copilot's own (`session.usage_record` with `copilotUsage.tokenDetails`), the rest is produced by the code under test."""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional

import support  # noqa: F401 - the engine on sys.path
from core import copilot_events
from modules.task import taskinsight

NANO = copilot_events.NANO
START = 1_800_000_000.0


def stamp(offset: float) -> str:
    return copilot_events.datetime.fromtimestamp(START + offset, copilot_events.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def details(read: int, write: int, plain: int, out: int) -> List[Dict[str, Any]]:
    """A bill as Copilot writes it: a price per million tokens by type (read 10, write 125, input 100, output 500 AIU, scaled to nano)."""
    prices = {"cache_read": (read, 10), "cache_write": (write, 125), "input": (plain, 100), "output": (out, 500)}
    return [{"batchSize": 1_000_000, "costPerBatch": price * NANO // 10, "tokenCount": count, "tokenType": kind, "model": "m"} for kind, (count, price) in prices.items()]


def usage(at: float, read: int, write: int, plain: int, out: int, agent: str = "", model: str = "m", kind: str = "conversation-agent", expires: Optional[float] = None) -> Dict[str, Any]:
    bill = details(read, write, plain, out)
    total = sum(item["tokenCount"] * item["costPerBatch"] // item["batchSize"] for item in bill)
    body = {"model": model, "inputTokens": read + write + plain, "outputTokens": out, "cacheReadTokens": read, "cacheWriteTokens": write, "interactionType": "conversation-subagent" if agent else kind,
            "cacheExpiresAt": stamp(expires if expires is not None else at + 300), "copilotUsage": {"totalNanoAiu": total, "tokenDetails": bill}}
    return {"type": "session.usage_record", "timestamp": stamp(at), "data": {"usage": body}, **({"agentId": agent} if agent else {})}


def row(at: float, kind: str, **data: Any) -> Dict[str, Any]:
    return {"type": kind, "timestamp": stamp(at), "data": data}


class Case(unittest.TestCase):
    def read(self, rows: List[Dict[str, Any]]) -> Dict[str, Any]:
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(folder), True)
        path = folder / "events.jsonl"
        path.write_text("".join(json.dumps(item) + "\n" for item in rows), encoding="utf-8")
        found = copilot_events.read(path)
        assert found is not None
        return found


class CauseTests(Case):
    def rows(self) -> List[Dict[str, Any]]:
        return [
            row(0, "user.message", content="go"), row(0.5, "assistant.turn_start"),
            usage(1, 0, 1000, 0, 50),             # the first call: nothing was sent before, all of it is new
            usage(5, 1000, 0, 400, 60),            # warm: the 1000 sent before are read from the cache, 400 are new
            usage(700, 0, 1400, 0, 40),            # after the cache ran out (300 s): the 1400 sent before are written again
            row(701, "assistant.turn_end"),
        ]

    def test_the_causes_of_a_call_add_up_to_its_credits_and_say_what_was_sent_before(self) -> None:
        calls = self.read(self.rows())["usage_calls"]
        self.assertEqual([call["state"] for call in calls], ["first", "warm", "expired"])
        self.assertEqual([call["old"] for call in calls], [0, 1000, 1400])
        for call in calls:
            self.assertAlmostEqual(sum(call["cause"].values()), call["aiu"], places=9)
        first, warm, expired = (call["cause"] for call in calls)
        self.assertEqual((first["read"], first["expired"], first["warm"]), (0.0, 0.0, 0.0))
        self.assertGreater(first["new"], 0)
        self.assertGreater(warm["read"], 0)  # read from the cache
        self.assertGreater(warm["new"], 0)
        self.assertGreater(expired["expired"], 0)  # written again after the cache had run out
        self.assertEqual((expired["read"], expired["warm"]), (0.0, 0.0))

    def test_a_call_that_read_far_less_than_the_call_before_sent_in_a_warm_cache_is_a_warm_rewrite(self) -> None:
        rows = [row(0, "user.message", content="go"), usage(1, 0, 6000, 0, 10), usage(4, 1000, 5000, 0, 10)]  # alive (300 s), but 5000 of the 6000 sent before were written again
        calls = self.read(rows)["usage_calls"]
        self.assertEqual([call["warm_rewrite"] for call in calls], [False, True])
        self.assertGreater(calls[1]["cause"]["warm"], 0)

    def test_a_subagent_has_its_own_line_and_a_compaction_starts_the_main_agent_again(self) -> None:
        rows = [row(0, "user.message", content="go"), usage(1, 0, 1000, 0, 5), usage(2, 0, 800, 0, 5, agent="sub-1"), usage(3, 1000, 0, 100, 5),
                row(4, "session.compaction_start", currentTokens=1100, trigger="threshold"),
                row(5, "session.compaction_complete", success=True, preCompactionTokens=1100, postCompactionTokens=300,
                    compactionTokensUsed={"model": "m", "copilotUsage": {"totalNanoAiu": 2 * NANO}}),
                usage(6, 0, 300, 0, 5)]
        record = self.read(rows)
        calls = record["usage_calls"]
        self.assertEqual([(call["who"], call["old"]) for call in calls], [("main", 0), ("sub", 0), ("main", 1000), ("compaction", 0), ("main", 0)])  # the subagent does not take the main agent's place, and nothing was sent before the compaction
        self.assertEqual(calls[3]["cause"]["compaction"], 2.0)
        self.assertAlmostEqual(record["prompts"][0]["aiu"], sum(call["aiu"] for call in calls), places=9)

    def test_a_compaction_is_counted_once_even_when_the_checkpoint_after_it_counts_it_too(self) -> None:
        rows = [row(0, "user.message", content="go"), usage(1, 0, 1000, 0, 5),
                row(4, "session.compaction_start", currentTokens=1100, trigger="threshold"),
                row(5, "session.compaction_complete", success=True, compactionTokensUsed={"model": "m", "copilotUsage": {"totalNanoAiu": 2 * NANO}}),
                row(6, "session.usage_checkpoint", totalNanoAiu=int(2 * NANO + usage(1, 0, 1000, 0, 5)["data"]["usage"]["copilotUsage"]["totalNanoAiu"]), totalPremiumRequests=1)]
        record = self.read(rows)
        costs = [call["aiu"] for call in record["usage_calls"]]
        self.assertEqual(len(costs), 2)  # the call and the compaction: no third line for what the checkpoint says on top
        self.assertAlmostEqual(record["prompts"][0]["aiu"], sum(costs), places=9)

    def test_a_call_with_no_price_has_no_credits_and_no_cause(self) -> None:
        bare = {"type": "session.usage_record", "timestamp": stamp(1), "data": {"usage": {"model": "m", "inputTokens": 500, "outputTokens": 5, "cacheReadTokens": 0, "cacheWriteTokens": 500}}}
        call = self.read([row(0, "user.message", content="go"), bare])["usage_calls"][0]
        self.assertEqual((call["aiu"], call["cause"], call["priced"]), (None, None, False))


class CreditsTests(Case):
    def test_the_credits_of_a_report_are_cut_three_ways_and_each_cut_adds_up(self) -> None:
        rows = [row(0, "user.message", content="go"), usage(1, 0, 1000, 0, 50), usage(2, 0, 700, 0, 20, agent="sub-1", model="big"), usage(3, 1000, 0, 100, 10),
                usage(4, 0, 100, 0, 5, kind="small-call"),
                row(5, "session.compaction_complete", success=True, compactionTokensUsed={"model": "m", "copilotUsage": {"totalNanoAiu": NANO // 2}})]
        calls = self.read(rows)["prompts"][0]["usage"]
        ran = {"models": [{"model": "m", "prompts": 1, "aiu": None}]}
        found = taskinsight.credits_of(calls, ran, None)
        assert found is not None
        total = sum(call["aiu"] for call in calls)
        self.assertAlmostEqual(found["total"], total, places=6)
        self.assertAlmostEqual(sum(found["cause"].values()), total, places=6)
        self.assertAlmostEqual(sum(found["who"].values()), total, places=6)
        self.assertAlmostEqual(sum(item["total"] for item in found["models"]), total, places=6)
        self.assertEqual(sorted(found["who"]), ["compaction", "main", "small", "subagents"])
        self.assertEqual(found["who"]["compaction"], 0.5)
        totals_by_model = [item["total"] for item in found["models"]]
        self.assertEqual(totals_by_model, sorted(totals_by_model, reverse=True))
        big = next(item for item in found["models"] if item["model"] == "big")
        self.assertEqual((big["subagents"], big["main"], big["calls"]), (big["total"], 0.0, 1))
        self.assertAlmostEqual(found["reread"]["total"], found["cause"]["read"] + found["cause"]["expired"] + found["cause"]["warm"], places=9)
        self.assertIsNone(found["makeup"])

    def test_no_priced_call_means_no_credits_object(self) -> None:
        bare = {"type": "session.usage_record", "timestamp": stamp(1), "data": {"usage": {"model": "m", "inputTokens": 500, "outputTokens": 5}}}
        calls = self.read([row(0, "user.message", content="go"), bare])["prompts"][0]["usage"]
        self.assertIsNone(taskinsight.credits_of(calls, {"models": []}, None))


class GateFirstTests(unittest.TestCase):
    def tools(self, *starts: float) -> List[Dict[str, Any]]:
        return [{"name": "bash", "at": at, "ok": False, "seconds": 1.0} for at in starts]

    def test_a_line_is_given_the_call_that_started_before_it_not_the_next_one(self) -> None:
        """Two refused calls started 2 s apart: each line is written a moment after its own call started (found on a real record: the lines were given to each other's call)."""
        calls = [(START + 0.0, "bash"), (START + 2.1, "bash")]
        hooks = [(START + 0.35, "Bash"), (START + 2.45, "Bash")]
        self.assertEqual(taskinsight.pair_gate(hooks, calls), {0: 0, 1: 1})

    def test_the_record_names_a_subagent_call_task_and_the_hook_names_it_agent(self) -> None:
        self.assertEqual(taskinsight.pair_gate([(START + 0.05, "Agent")], [(START, "task")]), {0: 0})

    def test_the_gate_decides_first_then_the_result_and_no_call_is_in_two(self) -> None:
        tools = [dict(item, name=name) for item, name in zip(self.tools(START, START + 10, START + 20), ("bash", "bash", "bash"))]
        rows = [{"event": "PreToolUse", "at": copilot_events.datetime.fromtimestamp(START + 0.1, copilot_events.timezone.utc).isoformat(), "tool_name": "Bash", "decision": "deny", "kind": "autorun-write"},
                {"event": "PreToolUse", "at": copilot_events.datetime.fromtimestamp(START + 10.1, copilot_events.timezone.utc).isoformat(), "tool_name": "Bash", "decision": "deny", "kind": "terminal-approval"}]
        taskinsight.judge(tools, rows, START - 1, START + 100)
        self.assertEqual([tool["verdict"] for tool in tools], ["denied", "held", "failed"])  # the third has no line: the result says it failed


class SubagentRowsAndHooksTests(Case):
    def test_a_subagent_with_calls_and_no_completed_row_still_has_a_row_and_the_rows_add_up(self) -> None:
        done = row(6, "subagent.completed", agentName="worker", model="m", totalTokens=900, durationMs=3000, totalToolCalls=1)
        done["agentId"] = "sub-1"
        rows = [row(0, "user.message", content="go"), usage(1, 0, 1000, 0, 50), usage(2, 0, 800, 0, 5, agent="sub-1"), usage(3, 0, 600, 0, 5, agent="sub-2", model="big"), done]  # sub-2 never completed
        prompt = self.read(rows)["prompts"][0]
        runs = [dict(run, at=taskinsight.utc_text(run["at"])) for run in prompt["subagents"]]  # as `build` has made them before `assemble`
        items = [{"prompt": prompt, "entry": {"n": 1}, "sub_counts": {"sub-1": {"failed": 1, "denied": 2, "held": 3}}}]
        taskinsight.numbered_subagents(runs, prompt["usage"], items)
        self.assertEqual(sorted(run["id"] for run in runs), ["sub-1", "sub-2"])
        open_one = next(run for run in runs if run["id"] == "sub-2")
        self.assertEqual((open_one["seconds"], open_one["tokens"], open_one["model_calls"]), (None, None, 1))
        self.assertGreater(open_one["aiu"], 0)
        self.assertEqual([(run["failed"], run["denied"], run["held"]) for run in sorted(runs, key=lambda run: run["id"])], [(1, 2, 3), (0, 0, 0)])
        found = taskinsight.credits_of(prompt["usage"], {"models": []}, None)
        self.assertAlmostEqual(sum(run["aiu"] for run in runs), found["who"]["subagents"], places=9)

    def test_every_hook_counts_a_subagents_too_and_the_one_that_runs_when_a_message_is_sent_goes_to_that_message(self) -> None:
        def hook(at: float, end: float, kind: str, ident: str, agent: str = "") -> List[Dict[str, Any]]:
            first, last = row(at, "hook.start", hookInvocationId=ident, hookType=kind), row(end, "hook.end", hookInvocationId=ident, hookType=kind)
            if agent:
                first["agentId"] = last["agentId"] = agent
            return [first, last]
        rows = (hook(0, 1, "sessionStart", "a") + hook(9, 10, "userPromptSubmitted", "b") + [row(10.5, "user.message", content="one")] + hook(12, 14, "preToolUse", "c", "sub-1")
                + hook(20, 22, "agentStop", "d") + hook(29, 30, "userPromptSubmitted", "e") + [row(30.5, "user.message", content="two")])
        prompts = self.read(rows)["prompts"]
        self.assertEqual([(round(p["hook_s"], 3), p["hook_calls"]) for p in prompts], [(1 + 1 + 2 + 2, 4), (1, 1)])  # the first prompt has the session start hook, its own message hook, the subagent's and the stop; the second, its message hook


if __name__ == "__main__":
    unittest.main()
