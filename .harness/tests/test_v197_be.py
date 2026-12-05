"""1.9.7 back-end fixes from the walk of 1.9.6 (B1, C6, C7, C8, C9)."""

from __future__ import annotations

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
