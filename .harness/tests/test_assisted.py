"""1.9.37: gate.json `assisted`. A terminal command no rule of the harness decides, and that reaches no system of a tool pack, is left to Copilot's assisted permissions (`harnessLeave`):
the extension gives Copilot no decision, so Copilot's model runs it or asks the person. What the harness decides stays decided. The board's side (a chat on assisted only while its
extension is there, a left call waits for the person) is in test_judgeguard."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import unittest

from support import pre_tool, use_packs

from modules.task import chatask
from taskcase import SESSION, TaskCase

NODE = shutil.which("node")
from test_extension import EXTENSION, RUN  # noqa: E402 - the same runner as the extension's own tests


class Assisted(TaskCase):
    def setUp(self) -> None:
        super().setUp()
        use_packs(self.root, "ado")
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {"t1": {"type": "azure-devops", "env": "none", "org": "acme", "project": "demo"}}}), encoding="utf-8")
        self.new()
        (self.root / "work").mkdir()
        (self.root / "work" / "notify.py").write_text("print('batch 42 loaded')\n", encoding="utf-8")

    def switch(self, on: bool) -> None:
        path = self.root / ".harness/policies/gate.json"
        policy = json.loads(path.read_text(encoding="utf-8"))
        policy["assisted"] = on
        path.write_text(json.dumps(policy), encoding="utf-8")

    def term(self, command: str) -> dict:
        data = pre_tool(SESSION, "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        return self.hook(data)

    def test_off_a_command_no_rule_decides_passes_as_before(self) -> None:
        self.assertEqual(self.term("python3 work/notify.py"), {})

    def test_on_a_command_no_rule_decides_is_left_to_copilot(self) -> None:
        self.switch(True)
        for command in ("python3 work/notify.py", "ls -la", "npm test"):
            self.assertEqual(self.term(command), {"harnessLeave": True}, command)

    def test_on_what_the_harness_decides_stays_decided(self) -> None:
        self.switch(True)
        self.assertEqual(self.term("ado --conn t1 item 123"), {}, "a read of a pack's system the harness knows: it passes, no judge")
        self.assertEqual(self.term("ado --conn t1 update 123 --state Closed").get("permissionDecision"), "deny", "a write to an item the task is not linked to")
        self.assertEqual(self.term("rm .harness/policies/gate.json").get("permissionDecision"), "deny", "a guardrail file")
        self.assertEqual(self.term("echo x > .harness/policies/gate.json").get("permissionDecision"), "deny")

    def test_on_the_harness_own_commands_are_judged_by_the_gate_not_left(self) -> None:
        """The gate has its own rules for the harness command line: a line of harness calls only costs no review of Copilot's model."""
        self.switch(True)
        for command in ("harness task list", "harness task list --json 2>&1", "harness task list; harness task show job1"):
            self.assertNotIn("harnessLeave", self.term(command), command)
        for command in ("harness task list; ls -la", "harness task list | grep x", "harness wait --run 'python3 work/notify.py'"):
            self.assertNotEqual(self.term(command), {}, command + ": another command on the line is not let through as a harness call")

    def test_only_a_plain_true_turns_it_on(self) -> None:
        for value in ("true", 1, "yes", None):
            path = self.root / ".harness/policies/gate.json"
            policy = json.loads(path.read_text(encoding="utf-8"))
            policy["assisted"] = value
            path.write_text(json.dumps(policy), encoding="utf-8")
            self.assertNotIn("harnessLeave", self.term("python3 work/notify.py"), value)


@unittest.skipUnless(NODE, "node is not installed")
class ExtensionLeaves(unittest.TestCase):
    def decide(self, output, board: bool):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / "run.mjs"
            script.write_text(RUN % json.dumps((EXTENSION / "hooks.mjs").as_uri()), encoding="utf-8")
            run = subprocess.run([NODE, str(script), json.dumps({"fn": "decide", "args": ["PreToolUse", {"output": output, "board": board}]})], capture_output=True, text=True, timeout=60, check=False)
            self.assertEqual(run.returncode, 0, run.stderr)
            got = json.loads(run.stdout.strip().splitlines()[-1])
            return None if got["undef"] else got["value"]

    def test_a_left_call_gets_no_decision_in_a_board_chat_too(self) -> None:
        self.assertIsNone(self.decide({"harnessLeave": True}, True))
        self.assertIsNone(self.decide({"harnessLeave": True}, False))
        self.assertEqual(self.decide({"harnessLeave": True, "additionalContext": "x"}, True), {"additionalContext": "x"})

    def test_a_decision_is_kept_and_the_mark_never_reaches_copilot(self) -> None:
        self.assertEqual(self.decide({"harnessLeave": True, "permissionDecision": "deny", "permissionDecisionReason": "r"}, True), {"permissionDecision": "deny", "permissionDecisionReason": "r"})
        self.assertEqual(self.decide({}, True), {"permissionDecision": "allow"}, "a pass of the harness in a board chat, as before")
        self.assertIsNone(self.decide({}, False))


class JudgeShown(unittest.TestCase):
    def item(self, **extra):
        call = {"toolCallId": "c1", "toolName": "bash", "status": "pending-confirmation", "toolInput": json.dumps({"command": "python3 x.py"}), **extra}
        return {"id": "i1", "chat": "chat:1", "kind": chatask.CONFIRM, "turnId": "t1", "toolCall": call}

    def test_the_card_says_why_copilots_model_asks(self) -> None:
        view = chatask.shown(self.item(riskAssessment={"kind": "judge", "status": "complete", "reason": "It writes to a database.", "safety": 0}))
        self.assertEqual(view["judge"], "It writes to a database.")
        self.assertNotIn("judge", chatask.shown(self.item()))
        self.assertNotIn("judge", chatask.shown(self.item(riskAssessment={"kind": "other", "reason": "x"})))


if __name__ == "__main__":
    unittest.main()
