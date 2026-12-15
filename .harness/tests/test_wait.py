"""`harness wait` (1.7.5): one terminal call that runs a read of a listed system until its output matches, saving the last output in the task."""

from __future__ import annotations

import json
import os
import unittest
from unittest import mock
from typing import Any, Dict, List

from support import HarnessTestCase, pre_tool
from test_gate_external import SYSTEMS

from core import approvals, messages, outbox
from modules.gate import external, wait
from modules.gate.commands import CommandError


class Done:
    def __init__(self, text: str) -> None:
        self.stdout, self.stderr = text, ""


class WaitTests(HarnessTestCase):
    def setUp(self) -> None:
        super().setUp()
        (self.root / ".harness" / "policies" / "tools.override.json").write_text(json.dumps({"systems": SYSTEMS}), encoding="utf-8")
        (self.root / ".workspace" / "sandbox" / "tasks" / "job" / "RUNS").mkdir(parents=True)
        self.calls: List[str] = []
        self.answers = ["RUNNING", "RUNNING", "SUCCEEDED"]
        self.slept: List[int] = []
        self.now = [0.0]

    def runner(self, command: str) -> Done:
        self.calls.append(command)
        self.now[0] += 1
        return Done(self.answers.pop(0) if self.answers else "RUNNING")

    def wait(self, **extra: Any) -> Dict[str, Any]:
        options = {"command": "cloudctl --sub dev show --name j", "until": r"SUCCEEDED|FAILED", "every": 30, "timeout": 600, "out": ".workspace/sandbox/tasks/job/RUNS/wait.txt"}
        options.update(extra)
        return wait.run_wait(self.root, runner=self.runner, clock=lambda: self.now[0], sleep=lambda seconds: (self.slept.append(seconds), self.now.__setitem__(0, self.now[0] + seconds)), **options)

    def test_it_runs_the_read_until_the_output_matches_and_keeps_the_last_output_in_the_task(self) -> None:
        found = self.wait()
        self.assertEqual((found["matched"], found["rounds"], found["system"], found["env"], self.slept), (True, 3, "cloud", "dev", [30, 30]))
        self.assertEqual(found["out"], ".workspace/sandbox/tasks/job/RUNS/wait.txt")
        self.assertEqual((self.root / found["out"]).read_text(encoding="utf-8"), "SUCCEEDED")
        self.assertNotIn("exit_code", found)
        self.assertEqual(len(set(self.calls)), 1)

    def test_a_timeout_ends_it_with_exit_code_1_and_the_last_output(self) -> None:
        self.answers = []
        found = self.wait(timeout=100)
        self.assertEqual((found["matched"], found["exit_code"]), (False, 1))
        self.assertLessEqual(found["seconds"], 100)
        self.assertEqual(found["last_output"], "RUNNING")
        self.assertGreaterEqual(found["rounds"], 3)

    def test_with_no_timeout_given_it_waits_one_lap_under_the_life_of_the_cache(self) -> None:
        """LW-1: `--run` too. It was 540 seconds: the call after it paid for the whole chat again."""
        self.answers = []
        found = self.wait(timeout=None)
        self.assertEqual(found["matched"], False)
        self.assertLessEqual(found["seconds"], 240)
        self.assertGreater(found["seconds"], 200)
        self.assertNotIn("10 minutes", found["next"])
        (self.root / ".harness" / "policies" / "gate.override.json").write_text(json.dumps({"wait": {"lap_seconds": 90}}), encoding="utf-8")
        self.now[0] = 0.0
        self.assertLessEqual(self.wait(timeout=None)["seconds"], 90)
        self.now[0] = 0.0
        self.assertGreater(self.wait(timeout=600)["seconds"], 500, "a longer wait may still be asked for")

    def test_only_a_read_of_a_listed_system_may_be_the_probe(self) -> None:
        with self.assertRaises(CommandError):
            self.wait(command="cloudctl --sub dev create --name j")  # a write
        with self.assertRaises(CommandError):
            self.wait(command="cloudctl --sub dev run --name j")  # exec
        with self.assertRaises(CommandError):
            self.wait(command="rm -rf x")  # no listed system: not a way around the gate
        with self.assertRaises(CommandError):
            self.wait(command="cloudctl --sub dev show --name j && cloudctl --sub dev delete x")  # the strictest part counts
        self.assertEqual(self.calls, [])

    def test_the_output_file_must_be_inside_a_task_folder(self) -> None:
        for bad in (".harness/policies/x.txt", "README.md", ".workspace/sandbox/tasks/wait.txt", "/tmp/wait.txt", "RUNS/DEV/wait.txt"):  # the last: no task to read it from here
            with self.assertRaises(CommandError):
                self.wait(out=bad)
        self.assertEqual(self.wait(out="")["out"], "")  # none is fine

    def test_a_path_from_the_task_folder_means_the_tasks_own_file(self) -> None:
        """Hand test 2026-11-05: the agent wrote `--out RUNS/DEV/wait-vs.txt`, as the skill says, and was refused because it was read from the root."""
        data = pre_tool("w", "run_in_terminal", {"command": "ls", "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        self.hook(data)
        completed = self.cli("task", "new", "job2", "--kind", "rca", "--session-id", "w")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        found = self.wait(out="RUNS/DEV/wait.txt", task="job2")
        self.assertEqual(found["out"], ".workspace/sandbox/tasks/job2/RUNS/DEV/wait.txt")
        self.assertTrue((self.root / found["out"]).is_file())
        with self.assertRaises(CommandError):
            self.wait(out="../../x.txt", task="job2")  # out of the task

    def test_the_bounds_and_the_pattern_are_checked(self) -> None:
        with self.assertRaises(CommandError):
            self.wait(every=1)
        with self.assertRaises(CommandError):
            self.wait(timeout=99999)
        with self.assertRaises(CommandError):
            self.wait(until="(")

    def test_a_query_with_escaped_quotes_inside_run_is_read_whole(self) -> None:
        """Hand test 2026-11-05: `-Q \"SET NOCOUNT ON; SELECT ...\"` inside `--run "..."` was cut at the escaped quote and split at the `;`, so the read counted as a write."""
        systems = {"sql": {"reach": {"cli": "sqlcmd"}, "env": "dev", "verbs": [{"pattern": r"\binto\b|\binsert\b", "verb": "write"}, {"pattern": r"\b(?:select|set\s+nocount)\b", "verb": "read"}]}}
        command = 'harness wait --run "sqlcmd -S h,1433 -U sa -Q \\"SET NOCOUNT ON; SELECT status FROM dbo.job_log WHERE job_name = N\'x\'\\"" --until "DONE" --every 30'
        judged = external.classify(command, systems)
        self.assertEqual([(action.verb, decision) for action, decision in judged], [("read", "allow")])
        self.assertIn("SELECT status FROM dbo.job_log", judged[0][0].text)
        self.assertEqual([(action.verb, decision) for action, decision in external.classify(command.replace("SELECT status", "SELECT * INTO dbo.t"), systems)], [("write", "outbox")])

    def test_the_gate_sees_through_harness_wait_and_judges_the_inner_command(self) -> None:
        """The agent runs `harness wait --run "..."` in the terminal: the hook classifies the command inside, so a read is allowed and a write is not."""
        read = 'python3 .harness/engine/cli.py wait --run "cloudctl --sub dev show --name j" --until "DONE" --out .workspace/sandbox/tasks/job/RUNS/w.txt'
        write = 'harness wait --run "cloudctl --sub dev create --name j" --until "DONE"'
        self.assertEqual([(action.verb, decision) for action, decision in external.classify(read, SYSTEMS)], [("read", "allow")])
        self.assertEqual([(action.verb, decision) for action, decision in external.classify(write, SYSTEMS)], [("write", "task")])
        for command, expected in ((read, {}), ):
            data = pre_tool("w", "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False})
            data["cwd"] = str(self.root)
            self.assertEqual(self.hook(data), expected)
        data = pre_tool("w", "run_in_terminal", {"command": write, "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        self.assertEqual(self.hook(data)["permissionDecision"], "deny")
        row = [row for row in self.session_log("w") if row.get("external")][-1]
        self.assertEqual((row["external"]["system"], row["external"]["verb"]), ("cloud", "write"))


class ApprovalWaitTests(HarnessTestCase):
    """`harness wait --approval <code>` (1.7.38, C12 Q12): the agent waits for the person's answer on a held call in one terminal call, with no model call."""

    COMMAND = 'tk comment T-7 "PR 12 merged"'

    def setUp(self) -> None:
        super().setUp()
        patcher = mock.patch.dict(os.environ, {"HARNESS_LANGUAGE": "en"})  # the tests speak Chinese; the English texts are the ones asserted here
        patcher.start()
        self.addCleanup(patcher.stop)
        messages.reset()
        self.addCleanup(messages.reset)
        self.minutes = 10
        self.code = approvals.request(self.root, "vscode", "s1", self.COMMAND, self.minutes, file=approvals.ACTIONS, extra={"system": "tickets", "env": "none", "verb": "write", "task": "t/job", "offers": [{"system": "tickets", "env": "none", "scope": "all"}]})
        self.handle = approvals.ref_of(self.root, self.code, file=approvals.ACTIONS)  # 1.9.2 (U12): what the agent types and is told; `self.code` is the person's
        self.now = [0.0]
        self.slept: List[float] = []
        self.after: Dict[int, Any] = {}  # poll number -> what the person does at that moment

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now[0] += seconds
        action = self.after.get(len(self.slept))
        if action:
            action()

    def wait(self, **extra: Any) -> Dict[str, Any]:
        options = {"timeout": 60}
        options.update(extra)
        return wait.run_approval_wait(self.root, self.handle, clock=lambda: self.now[0], sleep=self.sleep, **options)

    def entry(self) -> Dict[str, Any]:
        return approvals.find(self.root, self.code, self.minutes, file=approvals.ACTIONS) or {}

    def test_it_returns_at_once_when_the_person_approves_and_costs_no_model_call(self) -> None:
        self.after[3] = lambda: approvals.approve(self.root, self.code, self.minutes, file=approvals.ACTIONS)
        found = self.wait()
        self.assertEqual((found["approved"], found["state"], found["code"]), (True, "approved", self.handle))
        self.assertEqual(len(self.slept), 3, "it looked once a second and stopped when the person had decided")
        self.assertIn(f"harness run {self.handle}", found["next"])
        self.assertNotIn("exit_code", found)
        self.assertTrue(approvals.consume(self.root, "s1", self.COMMAND, self.minutes, file=approvals.ACTIONS), "it did not use the approval up: the command does")

    def test_a_call_approved_before_the_wait_started_returns_at_once(self) -> None:
        approvals.approve(self.root, self.code, self.minutes, file=approvals.ACTIONS)
        self.assertEqual((self.wait()["approved"], self.slept), (True, []))

    def test_it_returns_when_the_person_opens_the_connection_for_the_task(self) -> None:
        self.after[2] = lambda: approvals.mark_opened(self.root, self.code, ["tickets"], self.minutes, file=approvals.ACTIONS)
        found = self.wait()
        self.assertEqual((found["approved"], found["opened"], found["names"], found["state"]), (False, True, "tickets", "opened"))
        self.assertIn("no further approval", found["next"])
        self.assertNotIn("exit_code", found)

    def test_a_connection_that_opens_only_its_linked_items_says_so_to_the_agent(self) -> None:
        approvals.rewrite(self.root, self.code, "s1", self.COMMAND, self.minutes, extra={"offers": [{"system": "ado", "scope": "items", "refs": ["ado:7"]}]}, file=approvals.ACTIONS)
        self.after[2] = lambda: approvals.mark_opened(self.root, self.code, ["ado"], self.minutes, file=approvals.ACTIONS)
        found = self.wait()
        self.assertEqual(found["names"], "ado")
        self.assertIn(messages.text("desk.outbox.opened.items", name="ado"), found["next"])
        self.assertEqual(outbox.opened_words("tickets", [{"system": "tickets", "scope": "all"}]), "tickets")

    def test_one_connection_of_two_opened_is_not_the_end_of_the_wait(self) -> None:
        approvals.rewrite(self.root, self.code, "s1", self.COMMAND, self.minutes, extra={"offers": [{"system": "a", "scope": "all"}, {"system": "b", "scope": "all"}]}, file=approvals.ACTIONS)
        self.after[2] = lambda: approvals.mark_opened(self.root, self.code, ["a"], self.minutes, file=approvals.ACTIONS)
        found = self.wait(timeout=10)
        self.assertEqual((found["approved"], found.get("waiting")), (False, True), "b still waits for the person")

    def test_a_dismissal_comes_back_as_not_approved_with_the_reason_and_the_line(self) -> None:
        self.after[2] = lambda: approvals.dismiss(self.root, self.code, self.minutes, file=approvals.ACTIONS, reason="command", note="use the dev ticket")
        found = self.wait()
        self.assertEqual((found["approved"], found["dismissed"], found["reason"], found["note"], found["exit_code"]), (False, True, "command", "use the dev ticket", 1))
        self.assertIn("Reason: the command is wrong.", found["next"])
        self.assertIn('The user wrote: "use the dev ticket"', found["next"])  # 1.7.38 (C12 TB-09): the person's line on a line of its own, in quotes: no doubled stop
        self.assertIn("Change the command", found["next"])
        self.assertIn("held again as usual", found["next"])

    def test_each_reason_has_its_own_rule_for_the_agent(self) -> None:
        said = {}
        for reason in outbox.REASONS + ("",):
            said[reason] = outbox.decided({"state": "dismissed", "reason": reason, "note": ""})["next"]
        self.assertIn("held again as usual", said["command"])
        self.assertIn("harness connections find", said["connection"])
        self.assertIn("Do it the way the reason says", said["other_way"])
        for reason in ("later", ""):  # not now, or no reason: stop that path, say what was not done, never retry, never go round
            self.assertIn("Stop this path and say what was not done", said[reason])
            self.assertIn("Do not retry", said[reason])
            self.assertIn("do not reach the same result another way", said[reason])
        self.assertIn("no reason given", said[""])

    def test_a_dismissal_without_a_reason_says_so(self) -> None:
        self.after[1] = lambda: approvals.dismiss(self.root, self.code, self.minutes, file=approvals.ACTIONS)
        found = self.wait()
        self.assertEqual((found["dismissed"], found["reason"], found["note"]), (True, "none", ""))
        self.assertIn("no reason given", found["why"])

    def test_with_no_answer_a_lap_ends_by_time_and_tells_the_agent_to_wait_once_more(self) -> None:
        found = self.wait(timeout=30)
        self.assertEqual((found["approved"], found["waiting"], found["state"]), (False, True, "pending"))
        self.assertNotIn("exit_code", found, "not an error")
        self.assertEqual((found["lap"], found["laps"], found.get("again")), (1, 4, True))
        self.assertIn(f"wait --approval {self.handle}", found["next"])
        self.assertIn("once more", found["next"])
        self.assertNotIn("end your turn", found["next"].lower().replace("no end of turn", ""))
        self.assertEqual(found["seconds"], 30)
        self.assertEqual((self.entry()["wait"]["state"], self.entry()["wait"]["laps"]), ("lap", 1))

    def test_the_last_lap_tells_the_agent_to_write_the_task_file_and_end_its_turn(self) -> None:
        """LW-2: 4 laps at most. The count is in the held call's entry, so it holds whatever the agent types."""
        texts = [self.wait(timeout=30) for _lap in range(4)]
        self.assertEqual([found["lap"] for found in texts], [1, 2, 3, 4])
        self.assertEqual([bool(found.get("again")) for found in texts], [True, True, True, False])
        last = texts[-1]["next"]
        self.assertIn("TASK.md", last)
        self.assertIn("end your turn", last)
        self.assertIn("last of the 4 waits", last)
        self.assertNotIn(self.handle, last, "the agent is not asked to say the name of the call (1.7.38, C12 TB-10)")
        self.assertNotIn(self.code, last)
        self.assertEqual((self.entry()["wait"]["state"], self.entry()["wait"]["laps"]), ("timeout", 4))
        self.assertEqual(outbox.agent_place(self.entry()), "ended", "the board knows: its turn ended on this card")
        self.assertEqual(self.now[0], 120.0)

    def test_a_wait_after_the_last_lap_does_not_wait_however_it_is_typed(self) -> None:
        for _lap in range(4):
            self.wait(timeout=5)
        self.slept.clear()
        for typed in ({}, {"timeout": 5}, {"timeout": 500}):
            found = self.wait(**typed)
            self.assertEqual((found["seconds"], found["waiting"], found["lap"]), (0, True, 4))
            self.assertIn("used up", found["next"])
            self.assertIn("TASK.md", found["next"])
            self.assertNotIn(self.handle, found["next"])
            self.assertNotIn(self.code, found["next"])
        self.assertEqual(self.slept, [], "no second of waiting")
        self.assertEqual(self.entry()["wait"]["laps"], 4, "and no count past the limit")
        done = self.cli("wait", "--approval", self.handle.lower(), "--timeout", "9")
        self.assertEqual(json.loads(done.stdout)["seconds"], 0, "the command line too, with the handle in small letters")

    def test_a_decision_is_still_heard_after_the_last_lap(self) -> None:
        for _lap in range(4):
            self.wait(timeout=5)
        approvals.approve(self.root, self.code, self.minutes, file=approvals.ACTIONS)
        self.assertEqual(self.wait()["state"], "approved")

    def test_the_same_command_held_again_keeps_its_code_and_its_count(self) -> None:
        for _lap in range(4):
            self.wait(timeout=5)
        again = approvals.request(self.root, "vscode", "s1", self.COMMAND + "  \r\n", self.minutes, file=approvals.ACTIONS, extra={"task": "t/job"})
        self.assertEqual(again, self.code, "the same call with a CRLF and trailing spaces is the same held call (1.9.2, F1b: spaces inside a command now count, line ends do not)")
        self.assertEqual(self.wait()["seconds"], 0)

    def test_the_persons_next_message_starts_the_count_again_for_the_task_only(self) -> None:
        for _lap in range(4):
            self.wait(timeout=5)
        self.assertEqual(approvals.wait_new_turn(self.root, "t/other", self.minutes, file=approvals.ACTIONS), 0)
        self.assertEqual(self.entry()["wait"]["laps"], 4)
        self.assertEqual(approvals.wait_new_turn(self.root, "t/job", self.minutes, file=approvals.ACTIONS), 1)
        self.assertEqual(self.entry()["wait"]["laps"], 0)
        self.assertEqual(self.wait(timeout=5)["lap"], 1)
        self.assertEqual(approvals.wait_new_turn(self.root, "", self.minutes, file=approvals.ACTIONS), 0)

    def test_an_interrupted_wait_is_no_lap_and_keeps_the_count(self) -> None:
        self.wait(timeout=5)

        def stop() -> None:
            raise KeyboardInterrupt

        self.after[len(self.slept) + 2] = stop
        with self.assertRaises(KeyboardInterrupt):
            self.wait()
        self.assertEqual((self.entry()["wait"]["state"], self.entry()["wait"]["laps"]), ("gone", 1))

    def test_one_lap_is_240_seconds_and_shorter_than_the_cache(self) -> None:
        """LW-1: the model's cache lives 300 seconds. A wait of 540 came back cold every time it ran out."""
        self.assertEqual(wait.DEFAULT_TIMEOUT, 240)
        self.assertLess(wait.DEFAULT_TIMEOUT, 300)
        shipped = json.loads((self.root / ".harness" / "policies" / "gate.json").read_text(encoding="utf-8"))["wait"]
        self.assertEqual(shipped, {"lap_seconds": 240, "laps": 4})
        self.assertEqual(wait.settings(self.root), {"lap_seconds": 240, "laps": 4})
        found = self.wait(timeout=None)
        self.assertEqual(found["seconds"], 240)
        self.assertAlmostEqual(sum(self.slept), 240)
        self.slept.clear()
        self.now[0] = 0.0
        self.assertEqual(self.wait(timeout=540)["seconds"], 240, "a longer one is cut to one lap: it would come back cold")
        self.assertAlmostEqual(sum(self.slept), 240)

    def test_the_lap_and_the_number_of_laps_are_settings(self) -> None:
        (self.root / ".harness" / "policies" / "gate.override.json").write_text(json.dumps({"wait": {"lap_seconds": 60, "laps": 2}}), encoding="utf-8")
        self.assertEqual(wait.settings(self.root), {"lap_seconds": 60, "laps": 2})
        first, second = self.wait(timeout=None), self.wait(timeout=None)
        self.assertEqual((first["seconds"], first.get("again"), second.get("again"), second["laps"]), (60, True, None, 2))
        self.assertIn("TASK.md", second["next"])
        for bad in ({"lap_seconds": 0, "laps": 0}, {"lap_seconds": 9999, "laps": 99}, {"lap_seconds": "240", "laps": True}, "x"):
            self.assertEqual(approvals.wait_settings({"wait": bad}), {"lap_seconds": 240, "laps": 4}, bad)
        self.assertEqual(approvals.wait_settings(None), {"lap_seconds": 240, "laps": 4})

    def test_a_lap_that_just_ended_is_not_an_agent_that_went_away(self) -> None:
        self.wait(timeout=5)
        entry = self.entry()
        beat = entry["wait"]["beat"]
        self.assertEqual(outbox.agent_place(entry, now=beat + 10), "ended", "the agent is on its way to the next lap: the card says nothing yet")
        self.assertEqual(outbox.agent_place(entry, now=beat + outbox.START_GRACE_S + 1), "away", "it never came back")

    def test_the_held_call_text_names_no_minutes_and_sends_the_agent_to_what_the_wait_says(self) -> None:
        from modules.gate import rules

        text = rules.external_outbox(external.Action("tickets", "none", "write", "", self.COMMAND), self.COMMAND, self.handle, 10, "")
        self.assertNotIn("9 minutes", text)
        self.assertIn("do what it says", text)
        self.assertIn("TASK.md", text)

    def test_the_time_it_says_is_the_time_that_was_asked_not_a_second_less(self) -> None:
        for asked in (5, 7, 240):
            self.now[0] = 0.0
            self.slept.clear()
            found = self.wait(timeout=asked)
            self.assertEqual(found["seconds"], asked)
            self.assertIn(f"No answer in {asked} seconds", found["next"])
            self.assertAlmostEqual(sum(self.slept), asked, msg="it waited as long as it said")

    def test_while_it_runs_it_beats_so_the_board_knows_the_agent_waits(self) -> None:
        seen: List[str] = []
        self.after[7] = lambda: seen.append(outbox.agent_place(self.entry()))  # time 7: the first beat (time 0) and one more (time 5)
        self.wait(timeout=20)
        self.assertEqual(seen, ["wait"])
        self.assertEqual(outbox.agent_place(dict(self.entry(), wait={"state": "running", "beat": 0})), "away", "an old beat is not a wait")

    def test_an_interrupted_wait_leaves_a_mark_that_the_agent_no_longer_waits(self) -> None:
        def stop() -> None:
            raise KeyboardInterrupt

        self.after[2] = stop
        with self.assertRaises(KeyboardInterrupt):
            self.wait()
        self.assertEqual(self.entry()["wait"]["state"], "gone")
        self.assertNotEqual(outbox.agent_place(self.entry()), "wait")

    def test_a_code_no_call_has_is_an_error_with_the_way_on(self) -> None:
        with self.assertRaises(CommandError) as raised:
            wait.run_approval_wait(self.root, "ZZZZZZ", clock=lambda: 0.0, sleep=lambda _s: None)
        self.assertIn("ZZZZZZ", str(raised.exception))
        self.assertIn("Run the command again", str(raised.exception))

    def test_a_call_that_is_gone_while_it_waits_ends_the_wait_with_an_error(self) -> None:
        self.after[1] = lambda: approvals.consume(self.root, "s1", self.COMMAND, self.minutes, file=approvals.ACTIONS) or (self.root / ".harness" / "runtime" / "action-approvals.json").write_text('{"entries": []}', encoding="utf-8")
        with self.assertRaises(CommandError):
            self.wait()

    def test_the_time_is_kept_under_what_vs_code_allows(self) -> None:
        with self.assertRaises(CommandError):
            self.wait(timeout=600)
        with self.assertRaises(CommandError):
            self.wait(timeout=1)
        self.assertEqual(wait.APPROVAL_TIMEOUT[1], 570)
        self.assertLess(wait.DEFAULT_TIMEOUT, wait.APPROVAL_TIMEOUT[1])

    def test_the_command_takes_either_form_and_clamps_the_time(self) -> None:
        import subprocess
        import sys
        from modules.gate import commands

        approvals.approve(self.root, self.code, self.minutes, file=approvals.ACTIONS)
        done = self.cli("wait", "--approval", self.handle, "--timeout", "9999")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["state"], "approved")
        neither = self.cli("wait")
        self.assertNotEqual(neither.returncode, 0)
        self.assertIn("--approval", neither.stderr)
        self.assertIsNotNone(commands)
        self.assertIsNotNone(subprocess) and self.assertIsNotNone(sys)


if __name__ == "__main__":
    unittest.main()
