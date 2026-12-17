"""Report rebuild, back end: the one reading of Copilot's record (a full record of each model call, the Credits by cause), the Credits object of the report, and the Gate-first count of
failed, refused and held calls. The rows are shaped like Copilot's own (`session.usage_record` with `copilotUsage.tokenDetails`), the rest is produced by the code under test."""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from unittest import mock
from pathlib import Path
from typing import Any, Dict, List, Optional

import support  # noqa: F401 - the engine on sys.path
from core import copilot_events, messages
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
        self.assertEqual(sorted(found["who"]), ["checker", "compaction", "main", "small", "subagents"])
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


class FindingWordsTests(unittest.TestCase):
    def result(self, **totals: Any) -> Dict[str, Any]:
        base = {"active_s": 400.0, "waiting_s": 0.0, "paused_s": 0.0, "model_s": 100.0, "tool_s": 100.0, "approval_s": 0.0, "subagent_s": 0.0, "other_s": 200.0, "aiu": 10.0, "failed_tool_calls": 0, "denied": 0, "held": 0,
                "reviews": 0, "review_fails": 0, "compactions": 0, "cache_cold_calls": 0, "cache_cold_write_tokens": 0, "context_tokens_first": None, "context_tokens_max": None, "cache_warm_rewrite_calls": 0, "rewrites": {"expired_calls": 0, "expired_tokens": 0, "warm_calls": 0, "warm_tokens": 0}}
        entry = {"n": 1, "active_s": 400.0, "aiu": 10.0, "turns": 1, "context_tokens": None, "compactions": [], "model_s": 100.0, "tool_s": 100.0, "approval_s": 0.0, "subagent_s": 0.0, "tool_calls": 1, "slowest_tool": None}
        return {"totals": dict(base, **totals), "prompts": [entry], "waits": [], "stages": [], "subagents": [], "source": taskinsight.SOURCE_EVENTS, "credits": None}

    def text(self, found: List[Dict[str, Any]], kind: str) -> str:
        return next((item["text"] for item in found if item["kind"] == kind), "")

    def test_problems_names_only_the_counts_that_are_not_zero(self) -> None:
        said = self.text(taskinsight.findings(self.result(denied=2, held=2)), "problems")
        self.assertNotIn(" 0", said)
        self.assertIn("2", said)
        only_failed = self.text(taskinsight.findings(self.result(failed_tool_calls=3)), "problems")
        self.assertIn("3", only_failed)
        closing = messages.text("insight.finding.problems.closing").strip()
        self.assertNotIn(closing, only_failed)  # nothing was refused or held: no closing sentence
        self.assertIn(closing, said)

    def test_the_reread_sentence_leaves_out_a_part_that_is_zero(self) -> None:
        credits = {"total": 10.0, "cause": {"warm": 0.0}, "reread": {"total": 4.0, "share": 0.4, "read": 4.0, "expired": 0.0, "warm": 0.0, "main": 4.0, "warm_rewrite": 0.0}}
        said = self.text(taskinsight.findings(dict(self.result(), credits=credits)), "reread")
        self.assertIn("4", said)
        self.assertNotIn(messages.text("insight.finding.reread.sub", aiu="0.00", share="0%")[:6], said)
        self.assertNotIn(messages.text("insight.finding.reread.expired", aiu="0")[:8], said)

    def test_a_share_is_never_100_unless_it_is_all_and_never_0_unless_it_is_none(self) -> None:
        self.assertEqual([taskinsight.percent(value) for value in (0.998, 1.0, 0.0, 0.002, 0.5, 0.995)], [">99%", "100%", "0%", "<1%", "50%", ">99%"])

    def test_the_approval_wait_is_not_told_twice(self) -> None:
        found = taskinsight.findings(self.result(model_s=10.0, tool_s=10.0, approval_s=300.0, other_s=80.0))
        self.assertIn("approval", [item["kind"] for item in found])
        self.assertNotIn(messages.text("insight.part.approval"), self.text(found, "time_split"))  # W9-03: the wait is no part of the working time; the split names a part of it
        self.assertIn("time_split", [item["kind"] for item in taskinsight.findings(self.result())])

    def credits(self, **reread: float) -> Dict[str, Any]:
        parts = dict({"read": 3.0, "expired": 0.0, "warm": 0.0, "main": 3.0, "warm_rewrite": 0.0}, **reread)
        total = parts["read"] + parts["expired"] + parts["warm"]
        return {"total": 10.0, "cause": {"warm": parts["warm"], "expired": parts["expired"]}, "reread": dict(parts, total=total, share=total / 10.0)}

    def test_a_clause_whose_number_shows_as_zero_is_left_out(self) -> None:
        said = self.text(taskinsight.findings(dict(self.result(), credits=self.credits(warm=0.004, expired=0.003, main=3.007))), "reread")
        self.assertNotIn(messages.text("insight.finding.reread.warm", aiu="0.00")[:6], said)
        self.assertNotIn(messages.text("insight.finding.reread.expired", aiu="0.00")[:6], said)
        self.assertNotIn(messages.text("insight.finding.reread.sub", aiu="0.00", share="0%")[:6], said)

    def test_credits_are_written_as_the_page_writes_them(self) -> None:
        self.assertEqual([taskinsight.credits_text(value) for value in (7.8283, 0.114, 99.994, 123.456, 1234.5, None)], ["7.83", "0.11", "99.99", "123.5", "1,234.5", "-"])
        said = taskinsight.findings(dict(self.result(), credits=self.credits(warm=0.006, main=3.0)))
        self.assertIn("0.01", self.text(said, "reread"))  # shows as 0.01: it stays
        said = taskinsight.findings(dict(self.result(), credits=self.credits(warm=0.004, main=3.0)))
        self.assertNotIn(messages.text("insight.finding.reread.warm", aiu="0.00")[:6], self.text(said, "reread"))  # shows as 0.00: it goes

    def test_the_cache_sentence_gives_the_tokens_of_the_part_the_credits_are_of(self) -> None:
        credits = self.credits(expired=4.0, main=7.0)
        credits["cause"] = {"warm": 0.0, "expired": 4.0}
        result = self.result(cache_cold_calls=2, cache_cold_write_tokens=90000, rewrites={"expired_calls": 2, "expired_tokens": 50000, "warm_calls": 0, "warm_tokens": 0}, credits=credits)
        said = self.text(taskinsight.findings(dict(result, credits=credits)), "cache_expired")
        self.assertIn("50,000", said)
        self.assertNotIn("90,000", said)  # the whole write is another quantity

    def test_the_warm_sentence_leads_with_the_pages_number_and_gives_the_set_as_of_which(self) -> None:
        credits = self.credits(warm=3.0, warm_rewrite=2.0, main=6.0)  # the page's warm row 3.00; the calls over the threshold 2.00
        credits["cause"] = {"warm": 3.0, "expired": 0.0}
        sets = {"expired_calls": 0, "expired_tokens": 0, "warm_calls": 4, "warm_tokens": 12345}
        said = self.text(taskinsight.findings(dict(self.result(rewrites=sets), credits=credits)), "warm_rewrite")
        for figure in ("3.00", "30%", "4", "12,345", "2.00"):
            self.assertIn(figure, said)
        same = self.text(taskinsight.findings(dict(self.result(rewrites=sets), credits=dict(credits, reread=dict(credits["reread"], warm_rewrite=3.0)))), "warm_rewrite")
        self.assertEqual(same.count("3.00"), 1)  # one figure when the set is all of it

    def test_a_pair_is_decided_after_the_cut_both_ways(self) -> None:
        credits = self.credits(warm=2.0, warm_rewrite=2.0, main=5.0)  # warm 2 of 10: the warm-rewrite sentence is also given
        warm = messages.text("insight.finding.reread.warm", aiu="2.00")
        both = taskinsight.findings(dict(self.result(), credits=credits))
        self.assertIn("warm_rewrite", [item["kind"] for item in both])
        self.assertNotIn(warm, self.text(both, "reread"))  # told by the other sentence
        with mock.patch.object(taskinsight, "FINDINGS_KEPT", 1):  # the other sentence is cut: this one keeps the number
            only = taskinsight.findings(dict(self.result(), credits=credits))
        self.assertEqual([item["kind"] for item in only], ["reread"])
        self.assertIn(warm, only[0]["text"])

    def test_the_expired_credits_are_in_the_cache_sentence_and_not_twice(self) -> None:
        credits = dict(self.credits(expired=4.0, main=7.0), total=10.0)
        credits["cause"] = {"warm": 0.0, "expired": 4.0}
        result = dict(self.result(cache_cold_calls=2, cache_cold_write_tokens=50000, rewrites={"expired_calls": 2, "expired_tokens": 50000, "warm_calls": 0, "warm_tokens": 0}), credits=credits)
        found = taskinsight.findings(result)
        self.assertIn("4", self.text(found, "cache_expired"))
        self.assertIn("40%", self.text(found, "cache_expired"))
        self.assertNotIn(messages.text("insight.finding.reread.expired", aiu="4.00")[:6], self.text(found, "reread"))
        with mock.patch.object(taskinsight, "FINDINGS_KEPT", 1):
            self.assertIn(messages.text("insight.finding.reread.expired", aiu="4.00"), self.text(taskinsight.findings(result), "reread"))
        none = self.text(taskinsight.findings(dict(result, credits=None)), "cache_expired")
        self.assertNotIn("Credits", none)  # no price: no Credits clause

    def test_the_approval_sentence_and_the_split_of_the_working_time_are_both_told(self) -> None:
        result = self.result(model_s=10.0, tool_s=10.0, approval_s=300.0, other_s=80.0, denied=1)
        kinds = [item["kind"] for item in taskinsight.findings(result)]
        self.assertIn("approval", kinds)
        self.assertIn("time_split", kinds)  # W9-03: the split is of the working time, which no longer holds the wait: it tells something else
        self.assertIn("problems", kinds)
        with mock.patch.object(taskinsight, "FINDINGS_KEPT", 1):
            self.assertEqual([item["kind"] for item in taskinsight.findings(result)], ["approval"])

    def test_a_share_a_little_under_the_whole_does_not_read_100(self) -> None:
        result = dict(self.result(active_s=1.0, waiting_s=99999.0), waits=[{"seconds": 99999.0, "after_prompt": 1, "reason": "reply"}])
        self.assertIn(">99%", self.text(taskinsight.findings(result), "waiting"))
        self.assertEqual(taskinsight.percent(0.99996), ">99%")


class OneStateTests(Case):
    def rows(self) -> List[Dict[str, Any]]:
        return [row(0, "user.message", content="go"), usage(1, 0, 1000, 0, 50), usage(5, 1000, 0, 400, 60),
                row(6, "session.compaction_start", currentTokens=1400, trigger="threshold"),
                row(7, "session.compaction_complete", success=True, compactionTokensUsed={"model": "m", "copilotUsage": {"totalNanoAiu": NANO // 4}}),
                usage(8, 0, 300, 0, 5), usage(700, 0, 1300, 0, 5)]  # the last one comes after the cache ran out (300 s)

    def test_the_report_and_the_evidence_read_one_state_for_a_call(self) -> None:
        """Round 6: the report said `warm` for the first call after a compaction and the evidence said `first`. Both read `UsageTracker.call` now, and the word is `compacted`."""
        prompt = self.read(self.rows())["prompts"][0]
        called = [call["state"] for call in prompt["usage"] if call["who"] == "main"]
        shown = [call["state"] for call in prompt["cache_calls"]]
        self.assertEqual(called, ["first", "warm", "compacted", "expired"])
        self.assertEqual(shown, called)

    def test_the_tokens_of_an_expired_call_are_the_ones_sent_before_and_billed_again(self) -> None:
        prompt = self.read(self.rows())["prompts"][0]
        last = prompt["cache_calls"][-1]
        self.assertEqual((last["state"], last["rewritten"]), ("expired", 300))  # 300 were sent by the call before; the 1000 more it wrote are new
        self.assertEqual(prompt["cache_calls"][0]["rewritten"], 0)


class WholeTaskRewritesTests(Case):
    def test_the_expired_and_warm_rewrites_are_counted_over_the_main_agent_and_the_subagents(self) -> None:
        """Round 7: the Credits of the page's rows are the whole task's, so the calls and tokens beside them are too. A subagent that calls again after its cache ran out is in the set."""
        rows = [row(0, "user.message", content="go"), usage(1, 0, 1000, 0, 5), usage(2, 0, 800, 0, 5, agent="sub-1"),
                usage(900, 0, 1100, 0, 5), usage(901, 0, 900, 0, 5, agent="sub-1")]  # both agents call again after their cache (300 s) ran out
        calls = self.read(rows)["prompts"][0]["usage"]
        found = taskinsight.rewrites_of(calls)
        self.assertEqual((found["expired_calls"], found["expired_tokens"]), (2, 1000 + 800))
        expired = sum(call["cause"]["expired"] for call in calls if call["cause"])
        credits = taskinsight.credits_of(calls, {"models": []}, None)
        self.assertAlmostEqual(credits["cause"]["expired"], expired, places=9)
        self.assertEqual(sum(1 for call in calls if call["who"] == "main" and call["state"] == "expired"), 1)  # the cache card's bars stay the main agent's


class RunningAndUnknownTests(Case):
    def test_a_call_that_started_and_has_no_result_is_counted_apart_in_its_prompt(self) -> None:
        rows = [row(0, "user.message", content="go"), row(1, "assistant.turn_start"),
                row(2, "tool.execution_start", toolCallId="a", toolName="bash", arguments={"command": "ls"}), row(3, "tool.execution_complete", toolCallId="a", success=True),
                row(4, "tool.execution_start", toolCallId="b", toolName="bash", arguments={"command": "sleep 99"}),  # no result: the chat was stopped
                row(5, "user.message", content="next"), row(6, "assistant.turn_start")]
        first, second = self.read(rows)["prompts"]
        self.assertEqual((len(first["tools"]), first["running"], second["running"]), (1, 1, 0))

    def test_a_review_round_with_no_run_found_has_no_time_and_no_model_not_zero(self) -> None:
        stamp_ = "2026-01-01T00:00:00+00:00"
        found = taskinsight.review_rounds({"review": {"rounds": [{"number": 1, "task_round": 1, "verdict": "PASS", "started_at": stamp_, "finished_at": stamp_}]}})
        self.assertEqual((found[0]["round_s"], found[0]["seconds"], found[0]["model"], found[0]["tokens"], found[0]["subagent"]), (None, None, None, None, None))


if __name__ == "__main__":
    unittest.main()
