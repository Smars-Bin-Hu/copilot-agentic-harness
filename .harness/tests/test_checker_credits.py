"""The harness's own gate checker in the numbers: its Credits and time have a line of their own in the report, and no count of subagents holds it.

The rows have the shape a real run writes (Copilot CLI 1.0.x, 2026-12-17): `subagent.started` names the checker by a hash, and `subagent.selected` right after it says `harness-checker`."""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest import mock

import support  # noqa: F401 - the engine on sys.path
from adapters import copilot_vscode
from core import callrecord, copilot_events, messages, state
from core.events import Decision, HookEvent
from modules.observe import stats
from modules.task import boardnumbers, chatrounds, perfdata, perfreview, taskagents, taskinsight, tasktrace
from test_report_credits_be import START, row, stamp, usage

HASH = "workflow-role:" + "b07f" * 16
SMALL, BIG = "claude-haiku-5.5", "claude-sonnet-5.5"


def agent_rows(at: float, agent: str, name: str, shown: str, model: str, seconds: float, checker: bool, priced: bool = True) -> List[Dict[str, Any]]:
    """The rows of one agent in the record of the chat that started it."""
    told = {"toolCallId": agent, "agentName": name, "agentDisplayName": shown, "model": model}
    rows = [row(at, "subagent.started", **told), row(at + 0.01, "subagent.configured", model=model)]
    if checker:
        rows.append(row(at + 0.02, "subagent.selected", agentName="harness-checker", agentDisplayName="harness-checker", tools=[]))
    rows += [row(at + 0.03, "user.message", content="judge this"), usage(at + seconds - 0.1, 0, 0, 2000, 90, agent=agent, model=model),
             row(at + seconds, "assistant.message", content="answer of " + agent), row(at + seconds, "subagent.completed", totalTokens=2090, durationMs=int(seconds * 1000), totalToolCalls=0, **told)]
    if not priced:
        for item in rows:
            if item["type"] == "session.usage_record":
                item["data"]["usage"].pop("copilotUsage")
    return [dict(item, agentId=agent) for item in rows]


def record(priced: bool = True, reviewer: bool = True) -> List[Dict[str, Any]]:
    """One prompt: the main agent, two checks, and one subagent of the agent."""
    rows = [row(0, "user.message", content="go"), row(0.5, "assistant.turn_start"), usage(1, 0, 1000, 0, 50, model=BIG),
            row(2, "tool.execution_start", toolCallId="c1", toolName="bash", arguments={})]
    rows += agent_rows(2.1, "chk-1", HASH, "check", SMALL, 2, True, priced)
    rows += [row(5, "tool.execution_complete", toolCallId="c1", success=True), row(6, "tool.execution_start", toolCallId="c2", toolName="bash", arguments={})]
    rows += agent_rows(6.1, "chk-2", HASH, "check", SMALL, 3, True, priced)
    rows += [row(10, "tool.execution_complete", toolCallId="c2", success=True)]
    if reviewer:
        rows += [row(11, "tool.execution_start", toolCallId="rev-1", toolName="task", arguments={"agent_type": "reviewer"})]
        rows += agent_rows(11.1, "rev-1", "reviewer", "reviewer", BIG, 8, False)
        rows += [row(20, "tool.execution_complete", toolCallId="rev-1", success=True)]
    return rows + [usage(21, 1000, 200, 0, 40, model=BIG), row(22, "assistant.turn_end")]


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(self.folder), True)

    def file(self, rows: List[Dict[str, Any]]) -> Path:
        path = self.folder / "events.jsonl"
        path.write_text("".join(json.dumps(item) + "\n" for item in rows), encoding="utf-8")
        return path

    def prompt(self, rows: List[Dict[str, Any]]) -> Dict[str, Any]:
        found = copilot_events.read(self.file(rows))
        assert found is not None
        self.assertEqual(len(found["prompts"]), 1)
        return found["prompts"][0]

    def info(self, rows: List[Dict[str, Any]]) -> Dict[str, Any]:
        """The report of a task with this record."""
        found = copilot_events.read(self.file(rows), 300)
        assert found is not None
        prompts = taskinsight.from_events(found, [], [START - 5])
        for item in prompts:
            item.update(session_id="s", next_at=None, mine=True)
        sessions = [{"session_id": "s", "surface": "vscode", "source": taskinsight.SOURCE_EVENTS, "prompts": prompts, "rows": [], "main_rows": [], "child_rows": {}}]
        data = {"task": "dev/orders-view", "name": "orders-view", "kind": "dev", "tier": "standard", "status": "active", "round": 1, "created_at": stamp(-5), "events": [], "sessions": [], "review": {"rounds": []}}
        with mock.patch.object(taskinsight, "task_sessions", return_value=sessions):
            return taskinsight.build(support.REPO, "dev/orders-view", data)


class RecordTests(Case):
    def test_a_check_is_no_subagent_and_the_total_stays_the_sum_of_all_calls(self) -> None:
        found = self.prompt(record())
        self.assertEqual([item["agent"] for item in found["subagents"]], ["reviewer"])
        self.assertEqual([(item["id"], item["seconds"]) for item in found["checks"]], [("chk-1", 2.0), ("chk-2", 3.0)])
        self.assertEqual([call["who"] if call["who"] in ("main", "checker") else "subagent" for call in found["usage"]], ["main", "checker", "checker", "subagent", "main"])
        self.assertAlmostEqual(found["subagent_s"], 8.0, places=1)  # the reviewer's only

    def test_only_the_name_the_harness_gives_it_makes_a_checker(self) -> None:
        rows = [item for item in record() if item["type"] != "subagent.selected"]
        rows.insert(5, dict(row(2.12, "subagent.selected", agentName="reviewer", agentDisplayName="reviewer", tools=[]), agentId="chk-1"))
        found = self.prompt(rows)
        self.assertEqual((len(found["subagents"]), found["checks"]), (3, []))


class ReportTests(Case):
    def test_the_report_gives_the_checker_its_own_line_and_the_cuts_add_up(self) -> None:
        rows = record()
        info = self.info(rows)
        spent = {agent: sum(item["data"]["usage"]["copilotUsage"]["totalNanoAiu"] for item in rows if item["type"] == "session.usage_record" and str(item.get("agentId") or "").startswith(agent)) / copilot_events.NANO
                 for agent in ("chk", "rev")}
        credits = info["credits"]
        self.assertAlmostEqual(credits["who"]["checker"], spent["chk"], places=4)
        self.assertAlmostEqual(credits["who"]["subagents"], spent["rev"], places=4)
        self.assertAlmostEqual(sum(credits["who"].values()), credits["total"], places=3)
        self.assertAlmostEqual(sum(item["total"] for item in credits["models"]), credits["total"], places=3)
        self.assertEqual(len(info["subagents"]), 1)
        checker = info["checker"]
        self.assertEqual((checker["n"], checker["calls"], checker["unpriced"], checker["seconds"], checker["models"]), (2, 2, 0, 5.0, [SMALL]))
        self.assertAlmostEqual(checker["aiu"], credits["who"]["checker"], places=4)
        self.assertAlmostEqual(info["totals"]["subagent_s"], 8.0, places=1)

    def test_a_check_with_no_price_is_unknown_and_never_zero(self) -> None:
        info = self.info(record(priced=False))
        self.assertIsNone(info["checker"]["aiu"])
        self.assertEqual((info["checker"]["n"], info["checker"]["unpriced"]), (2, 2))
        self.assertEqual({item["model"]: item["unknown"] for item in info["credits"]["models"]}, {BIG: False, SMALL: True})

    def test_a_task_the_checker_was_never_asked_in_has_no_line(self) -> None:
        rows = [item for item in record() if not str(item.get("agentId") or "").startswith("chk")]
        self.assertIsNone(self.info(rows)["checker"])

    def test_the_review_evidence_names_the_checker_apart_from_the_subagents(self) -> None:
        part = perfdata.blank()
        self.assertTrue(perfdata.read_events(self.file(record()), "s", part))
        self.assertEqual([item["name"] for item in part["agents"].values()], ["reviewer"])
        self.assertEqual([(item["who"], item["agent"]) for item in part["models"] if item["who"] == "checker"], [("checker", perfdata.CHECKER_NAME)] * 2)
        self.assertNotIn("chk-1", json.dumps([part["context"], part["said"]]))  # what it answered is not the agent's work
        found = self.info(record())["credits"]
        self.assertIn("the harness's own gate checker " + perfreview.credits_text(found["who"]["checker"]), "\n".join(perfreview.credits_lines({"credits": found})))


class CountsTests(Case):
    def test_the_rounds_the_trace_and_the_numbers_window_leave_it_out(self) -> None:
        path = self.file(record())
        rounds = chatrounds.read_events(path)
        self.assertEqual([item["id"] for item in rounds[0]["subs"]], ["rev-1"])
        total = sum(item["data"]["usage"]["copilotUsage"]["totalNanoAiu"] for item in record() if item["type"] == "session.usage_record") / copilot_events.NANO
        self.assertAlmostEqual(rounds[0]["aiu"], total, places=3)  # its Credits stay in the round's
        with mock.patch.object(copilot_events, "events_path", return_value=path):
            self.assertEqual([item[0] for item in tasktrace.subagents(support.REPO, "s", 0.0)], ["rev-1"])
        day = datetime.fromtimestamp(START, timezone.utc).astimezone().strftime("%Y-%m-%d")
        reviewer = next(item for item in record() if item["type"] == "session.usage_record" and item.get("agentId") == "rev-1")["data"]["usage"]["copilotUsage"]["totalNanoAiu"] / copilot_events.NANO
        self.assertAlmostEqual(boardnumbers.subagent_days(path)[day], reviewer, places=6)

    def test_the_numbers_window_still_knows_a_check_whose_calls_come_in_a_later_look(self) -> None:
        rows = record(reviewer=False)
        cut = next(index for index, item in enumerate(rows) if item["type"] == "session.usage_record" and item.get("agentId") == "chk-1")
        path = self.file(rows[:cut])
        self.assertEqual(boardnumbers.subagent_days(path), {})
        with path.open("a", encoding="utf-8") as handle:
            handle.write("".join(json.dumps(item) + "\n" for item in rows[cut:]))
        self.assertEqual(boardnumbers.subagent_days(path), {})


class HookTests(support.HarnessTestCase):
    def start(self, shown: Optional[str]) -> HookEvent:
        return copilot_vscode.parse(dict(support.subagent_start("s", HASH), **({"agentDisplayName": shown} if shown else {})))

    def test_the_hook_side_marks_it_and_its_session_can_still_claim_its_place(self) -> None:
        self.assertEqual([self.start(name).checker for name in ("harness-checker", "reviewer", None)], [True, False, False])
        data = state.new_state("vscode", "s")
        state.track_before(data, self.start("harness-checker"))
        state.track_before(data, copilot_vscode.parse(support.subagent_start("s", "reviewer")))
        entries = data["subagents"]["active"]
        self.assertEqual([(item["awaiting_child"], bool(item.get("checker"))) for item in entries], [(True, True), (True, False)])
        self.assertEqual([item["type"] for item in taskagents.subs_of(data, entries[0]["at"])], ["reviewer"])

    def test_the_checks_session_is_claimed_as_a_child_and_not_taken_for_the_person(self) -> None:
        self.hook(support.payload("UserPromptSubmit", session_id="parent", prompt="work"))
        self.hook(dict(support.subagent_start("parent", HASH), agentDisplayName="harness-checker"))
        self.hook(support.payload("UserPromptSubmit", session_id="chk-1", prompt="judge this"))
        rows = self.session_log("chk-1")
        self.assertEqual(rows[0].get("parent_session_id"), "parent")
        self.assertTrue(self.session_log("parent")[-1].get("checker_agent"))
        self.assertEqual(stats.collect(self.root).get("subagents_started") or {}, {})


class WordsTests(unittest.TestCase):
    def test_every_word_the_page_uses_for_it_is_in_both_languages(self) -> None:
        page = (support.REPO / ".harness" / "engine" / "modules" / "task" / "web" / "task.js").read_text(encoding="utf-8")
        keys = [key for key in messages.table("en") if key.startswith(("report.who.checker", "report.checker.", "report.reread.checker"))]
        self.assertGreater(len(keys), 6)
        for key in keys:
            self.assertIn('"' + key + '"', page)
            self.assertIn(key, messages.table("zh"))


if __name__ == "__main__":
    unittest.main()
