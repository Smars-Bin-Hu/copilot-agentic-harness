"""1.7.38 (C12 Q14, C13): closing is the person's acceptance. The agent closes nothing: a development task is accepted by its promote and the board closes it; every other task, a look and a ticket chore included,
is delivered with a short summary and accepted on the board. The agent never asks "close the task?"."""

from __future__ import annotations

import json
from unittest import mock
from typing import Any, Dict, List

from support import confirm_requirement, counting_stats, payload
from taskcase import NAME, PLAN, SESSION, TASK, TaskCase

from core import messages, tasks
from modules.task import accept, boardserve, commitmsg, reviewcheck, taskboard, taskdesk, tasklife, task as task_ops
from modules.task.common import CommandError

SUMMARY = "RCA done.\nThe load drops rows with a NULL warehouse (usp_load_orders, inner join).\nLook at RCA.md, section 3."


class FakeLink:
    def __init__(self) -> None:
        self.sent: List[Any] = []

    def overlay(self, rows: List[Dict[str, Any]]) -> None:
        return None

    def ask_of(self, task: str) -> None:
        return None

    def status(self) -> Dict[str, Any]:
        return {"ready": False}

    def hurry(self) -> None:
        return None

    def making(self) -> List[Dict[str, Any]]:
        return []

    def dispatch(self, *arguments: Any, **keywords: Any) -> Dict[str, Any]:
        self.sent.append(arguments)
        return {"chat": "c1", "title": "t", "turn": "x"}

    def chat_of(self, task: str) -> Dict[str, Any]:
        return {"bound": False}

    def check(self, task: str, kind: str) -> str:
        """An idle chat (1.8.55: the board asks before it tells the agent of an approval): a message can go, a steer cannot."""
        return "not-busy" if kind in ("steer", "queue", "stop") else ""


class AcceptCase(TaskCase):
    def stop(self, session: str = SESSION) -> Dict[str, Any]:
        """The agent ends its turn. A Stop the harness blocks once (a loose end of the write-back) is answered by the agent: the second Stop is the real one."""
        first = self.hook(payload("Stop", session))
        return self.hook(payload("Stop", session, stop_hook_active=True)) if first.get("decision") == "block" or first.get("permissionDecision") == "deny" else first

    def deliver(self, *extra: str, ok: bool = True) -> Any:
        return self.run_cli("task", "deliver", "--task", NAME, *extra, ok=ok)

    def result(self, name: str, text: str) -> None:
        (self.root / TASK / name).write_text(text + "\n", encoding="utf-8")

    def board(self) -> boardserve.Board:
        board = boardserve.Board(self.root, False, 8796, ["accept", "close", "pause", "resume"])
        board.link = FakeLink()
        return board


class DeliverTests(AcceptCase):
    def test_the_agent_delivers_a_summary_and_is_told_to_say_it_and_stop(self) -> None:
        self.new(kind="rca")
        done = self.deliver("--summary", SUMMARY)
        self.assertTrue(done["delivered"])
        self.assertIn("Do not ask whether to close", messages.text("accept.delivered") if messages.language() == "en" else "Do not ask whether to close")
        found = self.data()["deliver"]
        self.assertEqual(found["summary"], SUMMARY)
        self.assertEqual(found["skipped"], [])
        self.assertEqual([event["what"] for event in self.data()["events"]][-1], "deliver")

    def test_a_summary_is_needed_and_a_look_is_delivered_too(self) -> None:
        self.new(kind="rca")
        self.assertIn("--summary", self.refused("task", "deliver", "--task", NAME))
        self.prompt("start", session="sess-two")
        self.new(name="look", kind="qa", session="sess-two")
        done = self.run_cli("task", "deliver", "--task", "look", "--summary", "answered")  # C13: the agent closes nothing, a look included
        self.assertTrue(done["delivered"])
        self.assertEqual(self.data(".workspace/sandbox/tasks/look")["status"], "open", "delivered, not closed: the person accepts it on the board")
        self.assertEqual(self.data(".workspace/sandbox/tasks/look")["deliver"]["summary"], "answered")

    def test_a_promoted_development_task_may_be_delivered_again(self) -> None:
        self.promoted()  # 1.9.4: the promote no longer closes the task: the agent may go on and deliver (a pull request, review comments)
        self.assertTrue(self.deliver("--summary", "done")["delivered"])

    def test_steps_of_the_todo_not_ticked_stop_it_unless_it_says_why(self) -> None:
        self.new(kind="test")  # 2026-12-21: no REQ.md and nothing to confirm: a test task delivers at once
        (self.task / "TODO.md").write_text("# TODO\n\n- [ ] run DEV\n- [x] write the guide\n", encoding="utf-8")
        self.assertIn("run DEV", self.refused("task", "deliver", "--task", NAME, "--summary", "done"))
        self.deliver("--summary", "DEV passed; IST and UAT skipped.", "--todo-open", "IST and UAT are skipped")
        self.assertEqual(self.data()["deliver"]["todo_open"], "IST and UAT are skipped")

    def test_a_skipped_environment_is_kept_with_its_reason(self) -> None:
        self.new(kind="test")  # 2026-12-21: no REQ.md and nothing to confirm: a test task delivers at once
        self.deliver("--summary", "DEV and IST passed.", "--skipped", "UAT: skipped on the user's word: the release is frozen", "--skipped", " QAT:  not in scope ")
        self.assertEqual(self.data()["deliver"]["skipped"], ["UAT: skipped on the user's word: the release is frozen", "QAT: not in scope"])
        view = accept.view(dict(self.data(), waiting={"since": "x", "why": "accept"}))
        self.assertEqual(view["skipped"], self.data()["deliver"]["skipped"])

    def test_a_skip_of_a_test_task_stays_over_a_later_delivery_that_does_not_repeat_it(self) -> None:
        self.new(kind="test")
        self.deliver("--summary", "IST passed.", "--skipped", "UAT: the user said not this time")
        self.deliver("--summary", "IST passed, said again.")
        self.assertEqual(self.data()["deliver"]["skipped"], ["UAT: the user said not this time"])
        self.deliver("--summary", "IST passed.", "--skipped", "QAT: frozen")  # a new word replaces the old one
        self.assertEqual(self.data()["deliver"]["skipped"], ["QAT: frozen"])

    def test_a_skip_that_is_kept_over_a_later_delivery_is_not_worded_a_second_time(self) -> None:
        self.new(kind="test")
        (self.task / "REQ.md").write_text("# Requirement\n\n## Done when\n\n- [R1] IST: the load ends\n", encoding="utf-8")  # a test task from before 2026-12-21 may have one
        self.assertEqual(reviewcheck.done_items(self.root, TASK)["envs"], {"R1": "IST"})
        self.deliver("--summary", "DEV passed.", "--skipped", "IST: no window")
        first = self.data()["deliver"]["skipped"]
        self.deliver("--summary", "DEV passed, said again.")
        self.assertEqual(self.data()["deliver"]["skipped"], first)

    def test_a_long_summary_comes_from_a_file_of_the_task_only(self) -> None:
        self.new(kind="design")
        (self.task / "SUMMARY.md").write_text("Two options.\nOption B is cheaper.\n", encoding="utf-8")
        self.deliver("--summary-file", f"{TASK}/SUMMARY.md")
        self.assertEqual(self.data()["deliver"]["summary"], "Two options.\nOption B is cheaper.")
        (self.root / "outside.md").write_text("x", encoding="utf-8")
        self.assertIn(".workspace/sandbox/tasks/job1", self.refused("task", "deliver", "--task", NAME, "--summary-file", "outside.md"))

    def test_the_summary_is_cut(self) -> None:
        self.new(kind="rca")
        self.deliver("--summary", "x" * 5000)
        self.assertEqual(len(self.data()["deliver"]["summary"]), accept.SUMMARY_CHARS)


class WaitTests(AcceptCase):
    def test_after_a_delivery_the_stop_of_the_agent_makes_the_task_wait_to_accept(self) -> None:
        self.new(kind="rca")
        self.stop()
        self.assertEqual(self.data()["waiting"]["why"], "stopped", "no delivery: it only stopped")
        self.prompt("go on")
        self.deliver("--summary", SUMMARY)
        self.assertIsNone(self.data().get("waiting"), "delivered, but the agent has not stopped yet")
        self.stop()
        self.assertEqual(self.data()["waiting"]["why"], "accept")
        row = next(row for row in tasklife.list_tasks(self.root)["tasks"] if row["name"] == NAME)
        self.assertEqual((row["state"], row["waiting_why"], row["waiting"]), ("waiting", "accept", messages.text("task.waiting.accept")))

    def test_the_persons_next_message_takes_the_delivery_away(self) -> None:
        self.new(kind="rca")
        self.deliver("--summary", SUMMARY)
        self.stop()
        self.assertEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "accept")
        self.prompt("not yet: the second section is thin")
        data = self.data()
        self.assertNotIn("deliver", data)
        self.assertFalse(data.get("waiting"))
        self.result("RCA.md", "v2")
        self.stop()
        self.assertEqual(self.data()["waiting"]["why"], "stopped", "it changed the work and stopped without delivering it")

    def test_a_delivery_the_agent_did_not_stop_after_is_taken_away_by_the_next_message_too(self) -> None:
        self.new(kind="rca")
        self.deliver("--summary", SUMMARY)
        self.prompt("one more thing")
        self.assertNotIn("deliver", self.data())

    def test_a_held_call_comes_before_the_acceptance(self) -> None:
        self.new(kind="rca")
        self.deliver("--summary", SUMMARY)
        self.stop()
        from core import approvals

        approvals.request(self.root, "vscode", SESSION, "tk comment T-1 x", 10, file=approvals.ACTIONS, extra={"system": "tk", "env": "none", "verb": "write", "task": TASK})
        self.assertEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "outbox")

    def test_the_page_gets_the_summary_and_the_board_the_one_button(self) -> None:
        self.new(kind="test")  # 2026-12-21: no REQ.md and nothing to confirm: a test task delivers at once
        self.deliver("--summary", SUMMARY, "--skipped", "UAT: skipped on the user's word")
        self.stop()
        desk = taskdesk.desk(self.root, NAME, ("accept", "close"))
        self.assertEqual(desk["waiting_why"], "accept")
        self.assertEqual((desk["accept"]["summary"], desk["accept"]["skipped"]), (SUMMARY, ["UAT: skipped on the user's word"]))
        self.assertIn("accept", [item["action"] for item in desk["actions"]])
        unserved = taskdesk.desk(self.root, NAME, ())
        self.assertNotIn("accept", [item["action"] for item in unserved["actions"]], "a saved page has no command to copy for it")
        rows, _problems = taskboard.board_rows(self.root, False, 0, ("accept",), rewrite=False)
        row = next(item for item in rows["tasks"] if item["task"] == TASK)
        self.assertEqual([item["action"] for item in row["actions"]][0], "accept")
        self.assertEqual(row["actions"][0]["command"], "", "the board only: no command in a terminal")


class RedeliverTests(AcceptCase):
    def test_after_a_follow_up_that_changed_nothing_the_delivery_stands_and_the_agent_is_not_stopped(self) -> None:
        self.new(kind="rca")
        self.deliver("--summary", SUMMARY)
        self.stop()
        self.prompt("one more question about the second finding")
        self.assertEqual(self.hook(payload("Stop", SESSION)), {})
        self.assertEqual((self.data()["waiting"]["why"], self.data()["deliver"]["summary"]), ("accept", SUMMARY))


class DeliveredWithAnOpenRequirementTests(AcceptCase):
    """1.9.32 (walk W4-02; replaces C12 TB-01): a full task stands on a requirement the person confirmed. `task deliver` is refused while it waits for the confirmation, and a requirement that changed after the delivery
    comes before the acceptance: the page never offers Accept beside Confirm requirement. A task of kind `other` (no fixed standard of done) stands on a confirmation on every tier that has REQ.md;
    qa, rca and design deliver without one (`tasks.needs_req`)."""

    def written(self, kind: str = "dev", tier: str = "full") -> None:
        self.new(kind=kind)
        req = self.task / "REQ.md"  # every line of the template written: a line left as `<...>` keeps the confirm button away
        lines = [("Run DEV and IST." if task_ops._PLACEHOLDER.match(line.strip()) else line) for line in req.read_text(encoding="utf-8").splitlines()]
        req.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.assertEqual((self.data()["tier"], task_ops.req_state(self.root, TASK)), (tier, "open"))

    def confirm(self) -> None:
        import hashlib
        import io

        code = hashlib.sha256((self.task / "REQ.md").read_bytes()).hexdigest()[:6]
        task_ops.confirm_req(self.root, TASK, reader=lambda _prompt: code, interactive=True, out=io.StringIO())

    def test_a_full_task_is_not_delivered_on_a_requirement_that_waits_for_the_confirmation(self) -> None:
        self.written()
        said = self.refused("task", "deliver", "--task", NAME, "--summary", SUMMARY)
        self.assertIn("req.md", said.lower())  # the reason, in either language
        self.assertNotIn("deliver", self.data())
        self.stop()
        self.assertEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "req", "the board asks for the confirmation, and only for it")
        desk = taskdesk.desk(self.root, NAME, ("accept", "close", "confirm-req"))
        names = [item["action"] for item in desk["actions"]]
        self.assertIn("confirm-req", names)
        self.assertNotIn("accept", names)
        self.assertIsNone(desk["accept"])

    def test_a_full_task_whose_requirement_is_still_the_template_is_not_delivered(self) -> None:
        self.new(kind="dev")
        self.assertEqual(task_ops.req_state(self.root, TASK), "unwritten")
        said = self.refused("task", "deliver", "--task", NAME, "--summary", SUMMARY)
        self.assertIn(messages.text("accept.req_unwritten", task=NAME).split("REQ.md")[0].strip()[:12], said)  # the reason: write it first, then the person confirms
        self.assertNotIn("deliver", self.data())
        confirm_requirement(self.root, TASK)  # written and confirmed through the project's own code
        self.assertTrue(self.deliver("--summary", SUMMARY)["delivered"])

    def test_after_the_confirmation_the_work_is_delivered_and_accepted(self) -> None:
        self.written()
        self.confirm()
        self.prompt("go on")
        self.assertTrue(self.deliver("--summary", SUMMARY)["delivered"])
        self.stop()
        self.assertEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "accept")
        self.assertEqual(self.board().act("accept", NAME, "act")["status"], "closed")

    def test_a_requirement_changed_after_the_delivery_comes_before_the_acceptance(self) -> None:
        self.written()
        self.confirm()
        self.prompt("go on")
        self.deliver("--summary", SUMMARY)
        self.stop()
        req = self.task / "REQ.md"
        req.write_text(req.read_text(encoding="utf-8").replace("Run DEV and IST.", "Run DEV, IST and QAT.", 1), encoding="utf-8")
        self.assertEqual(task_ops.req_state(self.root, TASK), "changed")
        self.assertEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "req")
        desk = taskdesk.desk(self.root, NAME, ("accept", "close", "confirm-req"))
        self.assertNotIn("accept", [item["action"] for item in desk["actions"]], "never Accept beside Confirm requirement")
        with self.assertRaises(Exception):
            self.board().act("accept", NAME, "act")

    def test_an_other_task_on_the_medium_tier_waits_for_the_confirmation_and_delivers_after_it(self) -> None:
        self.new(kind="other")
        self.assertEqual((self.data()["tier"], task_ops.req_state(self.root, TASK)), ("medium", "unwritten"))
        self.assertIn(messages.text("accept.req_unwritten", task=NAME).split("REQ.md")[0].strip()[:12], self.refused("task", "deliver", "--task", NAME, "--summary", SUMMARY))
        req = self.task / "REQ.md"
        lines = [("Map which jobs write the same tables." if task_ops._PLACEHOLDER.match(line.strip()) else line) for line in req.read_text(encoding="utf-8").splitlines()]
        req.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.assertEqual(task_ops.req_state(self.root, TASK), "open")
        self.assertIn(messages.text("accept.req_open", task=NAME).split("REQ.md")[0].strip()[:12], self.refused("task", "deliver", "--task", NAME, "--summary", SUMMARY))
        self.stop()
        self.assertEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "req", "the board waits for the person, as for a full task")
        row = next(item for item in tasklife.list_tasks(self.root)["tasks"] if item["name"] == NAME)
        self.assertEqual((row["state"], row["waiting_why"]), ("waiting", "req"))
        rows, _problems = taskboard.board_rows(self.root, False, 0, ("confirm-req",), rewrite=False)
        board_row = next(item for item in rows["tasks"] if item["task"] == TASK)
        self.assertEqual(board_row["actions"][0]["action"], "confirm-req")
        self.assertTrue(board_row["req_unconfirmed"])
        desk = taskdesk.desk(self.root, NAME, ("accept", "close", "confirm-req"))
        self.assertTrue((desk["needs_req"], desk["req_unconfirmed"]) == (True, True))
        self.assertIn("confirm-req", [item["action"] for item in desk["actions"]])
        self.confirm()
        self.assertEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "go-req", "the same as a full task: the board tells the agent once")
        self.prompt("go on")
        self.assertEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "", "no plan on a medium task: the wait ended with the confirmation and does not come back")
        self.assertTrue(self.deliver("--summary", SUMMARY)["delivered"])
        self.stop()
        self.assertEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "accept")
        req.write_text(req.read_text(encoding="utf-8").replace("Map which jobs", "Map which nightly jobs", 1), encoding="utf-8")
        self.assertEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "req", "a requirement changed after the confirmation waits again")

    def test_qa_rca_and_design_deliver_without_a_confirmed_requirement(self) -> None:
        for name, kind in (("look-a", "qa"), ("look-b", "rca"), ("look-c", "design")):
            self.prompt("start", session="s-" + name)
            self.new(name=name, kind=kind, session="s-" + name)
            task = f".workspace/sandbox/tasks/{name}"
            self.assertFalse(taskdesk.needs_req(self.data(task)), kind)
            self.assertTrue(self.run_cli("task", "deliver", "--task", name, "--summary", SUMMARY)["delivered"], kind)

    def test_the_kind_decides_not_the_tier_an_rca_raised_to_full_delivers_and_is_accepted(self) -> None:
        """2026-12-22: `needs_req` went by the tier, so an RCA raised to full (autorun, a script on a server) was refused at the delivery for a confirmation nobody had asked for."""
        for kind in tasks.FREE_KINDS:
            for written in (False, True):
                name = f"full-{kind}-{int(written)}"
                with self.subTest(name):
                    session, task = "s-" + name, f"{tasks.TASKS_DIR}/{name}"
                    self.prompt("start", session=session)
                    self.new(name=name, kind=kind, session=session)
                    self.run_cli("task", "upgrade", "--tier", "full", "--task", name)
                    self.assertEqual((self.data(task)["tier"], self.data(task)["kind"]), ("full", kind))
                    if written:
                        req = self.root / task / "REQ.md"
                        lines = [("Find why rows are lost." if task_ops._PLACEHOLDER.match(line.strip()) else line) for line in req.read_text(encoding="utf-8").splitlines()]
                        req.write_text("\n".join(lines) + "\n", encoding="utf-8")
                        self.assertEqual(task_ops.req_state(self.root, task), "open")
                    self.assertNotEqual(tasklife.waiting(self.root, task, self.data(task))["why"], "req", "the board does not ask for it either")
                    self.assertTrue(self.run_cli("task", "deliver", "--task", name, "--summary", SUMMARY)["delivered"])
                    self.stop(session)
                    self.assertEqual(tasklife.waiting(self.root, task, self.data(task))["why"], "accept")
                    desk = taskdesk.desk(self.root, name, ("accept", "close", "confirm-req"))
                    self.assertFalse(desk["needs_req"] or desk["req_unconfirmed"])
                    self.assertIsNotNone(desk["accept"])
                    self.assertEqual(self.board().act("accept", name, "act")["status"], "closed")

    def test_an_rca_with_a_plan_waits_for_the_plan_alone_and_a_changed_requirement_still_ends_the_approval(self) -> None:
        self.new("--tier", "full", kind="rca")
        req = self.task / "REQ.md"
        lines = [("Find why rows are lost." if task_ops._PLACEHOLDER.match(line.strip()) else line) for line in req.read_text(encoding="utf-8").splitlines()]
        req.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.write(f"{TASK}/PLAN.md", PLAN)
        self.assertEqual(task_ops.step_of(self.root, TASK, self.data()), "approve")
        self.assertEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "plan", "the plan is still the person's to approve")
        self.assertFalse(tasks.plan_approved(self.root, TASK))
        self.approve_plan(with_req=False)
        self.assertEqual(task_ops.req_state(self.root, TASK), "open", "approved without a confirmation")
        self.assertTrue(tasks.plan_approved(self.root, TASK))
        req.write_text(req.read_text(encoding="utf-8").replace("Find why rows are lost.", "Find why rows are doubled.", 1), encoding="utf-8")
        self.assertFalse(tasks.plan_approved(self.root, TASK), "the plan was approved for another requirement")
        self.assertEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "plan")

    def test_an_other_task_on_the_light_tier_has_nothing_to_confirm(self) -> None:
        self.new("--tier", "light", kind="other")
        self.assertEqual((self.data()["tier"], task_ops.req_state(self.root, TASK)), ("light", "none"))
        self.assertTrue(self.deliver("--summary", SUMMARY)["delivered"])

    def test_without_a_delivery_the_confirmation_still_tells_the_agent_to_go_on(self) -> None:
        self.new(kind="dev")
        confirm_requirement(self.root, TASK)
        self.assertEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "go-req")

    def test_a_call_held_for_an_answer_that_the_agent_waits_on_is_not_covered(self) -> None:
        self.new(kind="rca")
        self.deliver("--summary", SUMMARY)
        self.stop()
        from core import approvals

        approvals.request(self.root, "vscode", SESSION, "tk comment T-1 x", 10, file=approvals.ACTIONS, extra={"system": "tk", "env": "none", "verb": "write", "task": TASK})
        approvals.wait_mark(self.root, next(item["code"] for item in approvals.pending(self.root, 10, file=approvals.ACTIONS)), "running", 10, file=approvals.ACTIONS)
        self.assertNotEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "accept")


class DeliveryLeavesHeldCallsBehindTests(AcceptCase):
    """C12 TB-03: a call the agent held and never waited on is a call it went on without, as soon as it delivers: the task shows "to accept", not "waits for your approval" for two minutes."""

    def held(self, wait: str = "") -> str:
        from core import approvals

        code = approvals.request(self.root, "vscode", SESSION, "tk comment T-1 x", 10, file=approvals.ACTIONS, extra={"system": "tk", "env": "none", "verb": "write", "task": TASK})
        if wait:
            approvals.wait_mark(self.root, code, wait, 10, file=approvals.ACTIONS)
        return code

    def test_a_call_with_no_wait_is_away_when_the_agent_delivers(self) -> None:
        from core import approvals, outbox

        self.new(kind="rca")
        code = self.held()
        self.assertEqual(outbox.agent_place(approvals.find(self.root, code, 10, file=approvals.ACTIONS)), "ended", "held a moment ago: the agent may still start its wait")
        self.deliver("--summary", SUMMARY)
        self.stop()
        entry = approvals.find(self.root, code, 10, file=approvals.ACTIONS)
        self.assertEqual((entry["state"], entry["reason"]), ("dismissed", "gone"), "withdrawn")
        self.assertEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "accept")
        desk = taskdesk.desk(self.root, NAME, ("accept", "close", "approve-action"))
        self.assertEqual(desk["waiting_why"], "accept")
        self.assertEqual(desk["outbox"], [])
        self.assertIn("accept", [item["action"] for item in desk["actions"]])
        self.assertEqual(self.board().act("accept", NAME, "act")["status"], "closed", "no call waits: no second yes")

    def test_a_call_the_agent_ended_an_earlier_turn_on_is_left_too(self) -> None:
        """1.9.32 (walk W2-12): the agent came back and delivered, so it waits for that call no more; the old mark kept it a wait for a day and the task never showed "to accept"."""
        from core import approvals, outbox

        self.new(kind="rca")
        code = self.held()
        self.stop()  # the Stop hook: the agent ended its turn on the held call (`outbox.agent_ended`)
        self.assertEqual(outbox.agent_place(approvals.find(self.root, code, 10, file=approvals.ACTIONS)), "ended")
        self.assertEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "outbox")
        self.prompt("go on without it")
        self.deliver("--summary", SUMMARY)
        self.assertEqual(approvals.find(self.root, code, 10, file=approvals.ACTIONS)["reason"], "gone")
        self.stop()
        self.assertEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "accept")
        desk = taskdesk.desk(self.root, NAME, ("accept", "close", "approve-action"))
        self.assertEqual(desk["outbox"], [])

    def test_a_call_it_waits_on_is_not_touched(self) -> None:
        from core import approvals, outbox

        self.new(kind="rca")
        code = self.held("running")
        self.deliver("--summary", SUMMARY)
        self.assertEqual(outbox.agent_place(approvals.find(self.root, code, 10, file=approvals.ACTIONS)), "wait")


class AcceptOnTheBoardTests(AcceptCase):
    def test_accept_closes_the_task_with_no_message_to_the_chat(self) -> None:
        self.new(kind="rca")
        self.deliver("--summary", SUMMARY)
        self.stop()
        board = self.board()
        done = board.act("accept", NAME, "act")
        self.assertEqual(done["status"], "closed")
        self.assertEqual(self.data()["status"], "closed")
        self.assertEqual(board.link.sent, [], "no chat, no tokens")
        close = [event for event in self.data()["events"] if event["what"] == "close"][-1]
        self.assertEqual(close["detail"], messages.text("accept.reason"))
        self.assertTrue(done.get("report"), "the report is written, as a close does")

    def test_a_task_that_waits_for_nothing_is_not_accepted(self) -> None:
        self.new(kind="rca")
        self.stop()
        with self.assertRaises(CommandError):
            self.board().act("accept", NAME, "act")
        self.assertEqual(self.data()["status"], "open")

    def test_an_agent_at_work_is_not_in_the_way_of_nothing_it_is_refused(self) -> None:
        self.new(kind="rca")
        self.deliver("--summary", SUMMARY)  # delivered, but no Stop yet: still at work
        with self.assertRaises(CommandError):
            self.board().act("accept", NAME, "act")

    def test_the_acceptance_of_a_task_with_steps_left_open_keeps_the_words(self) -> None:
        self.new(kind="test")  # 2026-12-21: no REQ.md and nothing to confirm: a test task delivers at once
        (self.task / "TODO.md").write_text("# TODO\n\n- [ ] run UAT\n- [x] run DEV\n", encoding="utf-8")
        self.deliver("--summary", "DEV passed.", "--skipped", "UAT: skipped on the user's word", "--todo-open", "UAT is skipped")
        self.stop()
        self.board().act("accept", NAME, "act")
        self.assertIn("UAT is skipped", (self.task / "TODO.md").read_text(encoding="utf-8"))


class PromoteLeavesTheTaskOpenTests(AcceptCase):
    """1.9.4: the promote commits and pushes, and the task stays open for the person's Accept: nothing closes it on a clock."""

    def status(self) -> str:
        text = (self.task / "TASK.md").read_text(encoding="utf-8")
        return next(line for line in text.splitlines() if line.startswith(("- **Status", "- **状态")))

    def today(self) -> str:
        from datetime import datetime, timezone

        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def test_a_promoted_task_whose_agent_stopped_waits_for_the_accept(self) -> None:
        self.promoted()
        self.stop()
        self.assertEqual(self.data()["status"], "open")
        self.assertEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "accept")
        self.assertFalse(hasattr(accept, "sweep"))
        self.assertFalse(hasattr(self.board(), "close_promoted"))
        board = self.board()
        calls = iter([False, True])
        board.sweep_loop(wait=lambda _seconds: next(calls))  # a look of the board on its own clock closes nothing
        self.assertEqual(self.data()["status"], "open")
        view = accept.view(self.data())
        self.assertEqual(view["promoted"]["branch"], self.data()["branch"])
        row = taskboard.board_rows(self.root, False, 0, ["accept", "close"], rewrite=False, hold=False)[0]["tasks"][0]
        self.assertEqual(row["waiting"], messages.text("task.waiting.accept.committed"))  # the test repositories have no remote
        self.assertIn("accept", [item["action"] for item in row["actions"]])

    def test_the_person_accepts_on_the_board_and_the_task_closes(self) -> None:
        self.promoted()
        self.stop()
        done = self.board().act("accept", NAME, "act")
        self.assertEqual(done["status"], "closed")
        self.assertIn(messages.text("accept.status.accepted", date=self.today()), self.status())

    def test_the_agent_may_deliver_after_the_promote(self) -> None:
        self.promoted()
        out = self.deliver("--summary", "The pull request is open.")
        self.assertTrue(out["delivered"])
        self.assertNotIn("promoted", self.data()["deliver"])
        self.stop()
        self.assertEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "accept")

    def test_the_status_line_says_it_waits_for_the_accept(self) -> None:
        self.promoted()
        self.assertIn(messages.text("accept.status.committed", date=self.today()), self.status())

    def test_an_empty_status_or_updated_line_is_filled_and_the_line_below_stays(self) -> None:
        self.new(kind="dev")
        path = self.task / "TASK.md"
        path.write_text("# TASK\n\n- **Updated**:\n- **Status**:\n- **Doing now**: the load\n", encoding="utf-8")
        self.assertTrue(accept.mark_done(self.root, TASK, "accept.status.accepted"))
        words = messages.text("accept.status.accepted", date=self.today())
        self.assertEqual(path.read_text(encoding="utf-8"), f"# TASK\n\n- **Updated**: {self.today()}\n- **Status**: {words}\n- **Doing now**: the load\n")


class RulesForTheAgentTests(AcceptCase):
    def next_of(self, kind: str, **extra: str) -> str:
        self.prompt("start", session=f"s-{kind}")
        made = self.new(kind=kind, name=f"n-{kind}", session=f"s-{kind}", **extra)
        return made["next"]

    def test_no_kind_is_told_to_ask_whether_to_close(self) -> None:
        for kind in tasks.KINDS:
            text = self.next_of(kind)
            for phrase in ("ask the user whether to close", "whether to close the task, and run", "问用户是否关闭", "用户说可以才运行"):
                self.assertNotIn(phrase, text, kind)

    def test_each_kind_gets_its_way_to_end(self) -> None:
        qa = self.next_of("qa")
        self.assertIn("task deliver", qa)
        self.assertNotIn("then run `harness task close", qa)
        for kind in ("rca", "design", "other"):
            text = self.next_of(kind)
            self.assertIn("task deliver", text, kind)
        full = self.next_of("test")
        self.assertIn("task deliver", full)
        self.assertIn("--skipped", full)

    def test_a_development_task_with_target_repositories_is_told_the_promote_is_the_acceptance(self) -> None:
        self.new(kind="dev")
        self.write_plan()
        self.approve_plan()
        text = self.run_cli("task", "status")["next"]
        self.assertNotIn("task deliver", text)
        self.assertIn("task close", text)  # the sentence says not to run it
        self.assertIn(messages.text("task.finish.dev"), text)

    def test_after_the_promote_the_agent_stops_and_does_not_close(self) -> None:
        done = self.promoted()
        self.assertIn(messages.text("promote.done.accept"), done["next"])
        self.assertIn("task close", done["next"])  # the sentence says not to run it

    def test_after_the_promote_the_test_card_command_runs_as_written(self) -> None:
        """2026-12-13: the promote text gives the whole `task propose ... --from` command of the test task; with the session id put in, it makes the card."""
        import re
        import shlex

        done = self.promoted()
        found = re.search(r"`[^`]*?(task propose [^`]+)`", done["next"])
        self.assertIsNotNone(found, done["next"])
        words = shlex.split(found.group(1).replace("<session id>", SESSION))
        made = self.run_cli(*words)
        proposal = self.data()["proposals"][-1]
        self.assertEqual((proposal["name"], proposal["kind"], proposal["from"], proposal["state"]), ("test-job1", "test", NAME, "open"), made)
        self.assertIn("generic-test-guide", proposal["text"])
        self.assertEqual(self.data()["status"], "open", "the development task stays open for the Accept")

    def promote_again(self) -> Dict[str, Any]:
        """A promote of a later round (a round is promoted once; another change opens a new round): new plan approved, one change, dry run, the person's approval, promote."""
        self.open()
        self.write_plan(PLAN + "\nOne more column.\n")
        self.approve_plan()
        self.commit_message()
        self.fetch("repo_b/src/a.sql")
        self.dev("repo_b/src/a.sql", "select 1, 2, 3;\n")
        self.run_cli("task", "promote", "--dry-run")
        self.approve_promote()
        return self.run_cli("task", "promote")

    def first_card(self, state: str) -> None:
        """The first promote, and the agent puts the test card it gives; `state` is where the person left it."""
        import re
        import shlex

        done = self.promoted()
        words = shlex.split(re.search(r"`[^`]*?(task propose [^`]+)`", done["next"]).group(1).replace("<session id>", SESSION))
        self.run_cli(*words)
        with task_ops.locked(self.root, TASK) as data:
            data["proposals"][-1]["state"] = state

    def test_a_first_promote_gives_the_test_card(self) -> None:
        done = self.promoted()
        self.assertIn("task propose test-job1 --kind test --from", done["next"])
        self.assertFalse(task_ops.proposed_a_test(self.data()), "nothing proposed yet")

    def test_a_later_promote_gives_no_second_card_while_the_first_is_open(self) -> None:
        self.first_card("open")
        self.assertNotIn("task propose", self.promote_again()["next"])

    def test_a_later_promote_gives_no_second_card_after_the_first_was_started(self) -> None:
        self.first_card("started")
        self.assertNotIn("task propose", self.promote_again()["next"])

    def test_a_later_promote_gives_no_second_card_after_the_person_dismissed_it(self) -> None:
        self.first_card("dismissed")
        self.assertNotIn("task propose", self.promote_again()["next"])

    def test_a_proposal_of_another_kind_does_not_count(self) -> None:
        self.assertFalse(task_ops.proposed_a_test({"proposals": [{"id": "p1", "kind": "rca", "state": "dismissed"}]}))
        self.assertTrue(task_ops.proposed_a_test({"proposals": [{"id": "p1", "kind": "test", "state": "dismissed"}]}))

    def test_the_test_task_name_fits_the_name_rule(self) -> None:
        self.assertEqual(task_ops.proposed_test_name("a" * 48), "test-" + "a" * 43)
        self.assertEqual(task_ops.proposed_test_name("a" * 42 + "-b"), "test-" + "a" * 42, "no `-` at the end")
