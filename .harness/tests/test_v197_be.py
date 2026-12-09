"""1.9.7 back-end fixes from the walk of 1.9.6 (B1, C6, C7, C8, C9)."""

from __future__ import annotations

import shutil
import unittest

from test_accept import AcceptCase, SUMMARY  # noqa: F401
from taskcase import TASK

from core import approvals, outbox
from modules.task import tasklife


class HeldCallAfterStopTests(AcceptCase):
    def held(self) -> str:
        return approvals.request(self.root, "vscode", "sess-1", "tk comment T-1 x", 10, file=approvals.ACTIONS, extra={"system": "tk", "env": "none", "verb": "write", "task": TASK})

    def test_a_call_the_agent_stopped_on_stays_a_wait_after_the_grace(self) -> None:
        self.new(kind="rca")
        code = self.held()
        self.stop()
        item = approvals.find(self.root, code, 10, file=approvals.ACTIONS)
        late = float(item["at"]) + outbox.START_GRACE_S + 600
        self.assertEqual(outbox.agent_place(item, late), "ended")
        self.assertEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "outbox")

    def test_a_call_held_and_never_stopped_on_is_still_gone_after_the_grace(self) -> None:
        self.new(kind="rca")
        code = self.held()
        item = approvals.find(self.root, code, 10, file=approvals.ACTIONS)
        self.assertEqual(outbox.agent_place(item, float(item["at"]) + outbox.START_GRACE_S + 5), "away")


class StopNamesTheFileTests(AcceptCase):
    def test_a_changed_requirement_is_named_not_the_plan(self) -> None:
        from modules.task import autorun

        self.new(kind="rca")
        (self.root / TASK / "PLAN.md").write_text("# Plan\n\n1. edit a.sql\n", encoding="utf-8")
        self.approve_plan()
        self.assertNotEqual(autorun.facts(self.root, TASK, self.data(), {})[0], "integrity") if not autorun.integrity_problem(self.root) else None
        path = self.root / TASK / "REQ.md"
        path.write_text(path.read_text(encoding="utf-8").replace("给 a.sql 加一列。", "Add two columns to b.sql."), encoding="utf-8")
        why, detail = autorun.facts(self.root, TASK, self.data(), {})
        self.assertEqual(why, "integrity")
        self.assertIn("REQ.md", detail)
        self.assertNotIn("PLAN.md", detail)

    def test_a_changed_plan_is_still_named_as_the_plan(self) -> None:
        from modules.task import autorun

        self.new(kind="rca")
        (self.root / TASK / "PLAN.md").write_text("# Plan\n\n1. edit a.sql\n", encoding="utf-8")
        self.approve_plan()
        (self.root / TASK / "PLAN.md").write_text((self.root / TASK / "PLAN.md").read_text(encoding="utf-8") + "\nA new step.\n", encoding="utf-8")
        why, detail = autorun.facts(self.root, TASK, self.data(), {})
        self.assertEqual((why, "PLAN.md" in detail), ("integrity", True))


class SpendByModelTests(unittest.TestCase):
    def record(self, rows):
        import json
        import tempfile
        from pathlib import Path

        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(folder), True)
        path = folder / "events.jsonl"
        path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
        return path

    def test_a_subagents_credits_go_to_the_model_of_its_calls(self) -> None:
        from core import copilot_events
        from modules.task import taskinsight

        NANO = copilot_events.NANO

        def usage(at: str, model: str, aiu: float, agent: str = "") -> dict:
            return dict({"type": "session.usage_record", "timestamp": at, "data": {"usage": {"model": model, "copilotUsage": {"totalNanoAiu": int(aiu * NANO)}}}}, **({"agentId": agent} if agent else {}))

        rows = [{"type": "session.start", "timestamp": "2026-01-01T00:00:00Z", "data": {"selectedModel": "main-small"}},
                {"type": "user.message", "timestamp": "2026-01-01T00:00:01Z", "data": {"content": "go"}},
                {"type": "assistant.turn_start", "timestamp": "2026-01-01T00:00:02Z", "data": {}},
                usage("2026-01-01T00:00:03Z", "main-small", 2.0),
                usage("2026-01-01T00:00:04Z", "review-big", 3.0, "a1"),
                {"type": "assistant.message", "timestamp": "2026-01-01T00:00:05Z", "data": {"model": "main-small", "content": "x"}},
                {"type": "assistant.turn_end", "timestamp": "2026-01-01T00:00:06Z", "data": {}}]
        found = copilot_events.read(self.record(rows))
        ran = taskinsight.ran_of([dict(prompt, n=index + 1) for index, prompt in enumerate(found["prompts"])])
        taskinsight.add_ran_models(ran, taskinsight.credits_of([call for prompt in found["prompts"] for call in prompt["usage"]], ran, None))  # the real total of a model: all its calls, a subagent's too
        spend = {item["model"]: item["aiu"] for item in ran["models"]}
        self.assertEqual(spend, {"main-small": 2.0, "review-big": 3.0})


from test_taskreview import ReviewCase, FAIL, JOB  # noqa: E402
from modules.task import taskreview  # noqa: E402


class PackageHeaderTests(ReviewCase):
    def test_the_header_counts_rounds_and_does_not_use_the_word_the_body_counts_checks_with(self) -> None:
        self.job()
        self.check(FAIL)
        self.result("v2")
        started = self.start()
        number = self.review_state()["rounds"][-1]["number"]
        text = (self.root / taskreview.round_dir(JOB, number) / taskreview.PACKAGE).read_text(encoding="utf-8")
        title = text.splitlines()[0]
        self.assertEqual((started is not None, "check" in title.lower() or "次检查" in title, str(number) in title), (True, False, True), title)
