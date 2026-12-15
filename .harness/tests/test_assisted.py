"""1.9.43: gate.json `assisted`. A terminal command no rule of the harness decides, and that reaches no system of a tool pack, is left to Copilot's assisted permissions (`harnessLeave`):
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
        for command in ("python3 work/notify.py", "npm test"):
            self.assertEqual(self.term(command), {"harnessLeave": True}, command)
        self.assertEqual(self.term("ls -la"), {}, "(1.9.43) a plain read is no model's work: it passes")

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
        for command in ("harness task list; python3 work/notify.py", "harness task list | python3 work/notify.py", "harness wait --run 'python3 work/notify.py'"):
            self.assertNotEqual(self.term(command), {}, command + ": another command on the line is not let through as a harness call")

    def test_only_a_plain_true_turns_it_on(self) -> None:
        for value in ("true", 1, "yes", None):
            path = self.root / ".harness/policies/gate.json"
            policy = json.loads(path.read_text(encoding="utf-8"))
            policy["assisted"] = value
            path.write_text(json.dumps(policy), encoding="utf-8")
            self.assertNotIn("harnessLeave", self.term("python3 work/notify.py"), value)


class NoAsk(Assisted):
    """With assisted on, an ask is refused: Copilot's model could answer it in the person's place."""

    def other(self, command: str) -> dict:
        data = pre_tool("no-task-session", "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        return self.hook(data)

    def test_off_a_call_with_no_task_is_asked_as_before(self) -> None:
        self.assertEqual(self.other("curl -s https://example.invalid/x").get("permissionDecision"), "ask")

    def test_on_a_call_with_no_task_is_refused_with_the_way_to_a_task(self) -> None:
        self.switch(True)
        got = self.other("curl -s https://example.invalid/x")
        self.assertEqual(got.get("permissionDecision"), "deny")
        self.assertIn("harness-my-task", got.get("permissionDecisionReason", ""))
        self.switch(False)
        self.assertTrue(got["permissionDecisionReason"].startswith(self.other("curl -s https://example.invalid/x")["permissionDecisionReason"]), "the rule's own reason stays")


class DatabaseScripts(Assisted):
    """1.9.43: a script that reaches a database and holds a write waits for the person, whatever `assisted` says: in a task it is a card."""

    def script(self, name: str, text: str) -> str:
        path = self.task / "DEV" / "_manual" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return str(path.relative_to(self.root))

    def held(self, command: str) -> bool:
        got = self.term(command)
        return "--approval W-" in got.get("permissionDecisionReason", "")  # a card of the task page: the agent waits for the person

    def test_a_script_that_writes_to_a_database_waits_for_the_person(self) -> None:
        for on in (False, True):
            self.switch(on)
            python = self.script("load.py", "import pyodbc\nc = pyodbc.connect(DSN)\nc.execute(\"UPDATE dbo.orders SET status = 'closed' WHERE batch_id = 42\")\n")
            self.assertTrue(self.held(f"python3 {python}"), on)
            power = self.script("load.ps1", "Invoke-Sqlcmd -ServerInstance $s -Query 'DELETE FROM dbo.items WHERE id = 1'\n")
            self.assertTrue(self.held(f"pwsh -File {power}"), on)
            self.assertTrue(self.held('python3 -c "import pymssql; pymssql.connect().cursor().execute(\'TRUNCATE TABLE x\')"'), on)
            self.assertTrue(self.held(f"python3 - <<'EOF'\nimport pyodbc\npyodbc.connect(d).execute('DROP TABLE t')\nEOF"), on)

    def test_a_script_that_reads_or_has_no_database_is_not_held_for_it(self) -> None:
        read = self.script("read.py", "import pyodbc\nrows = pyodbc.connect(DSN).execute('SELECT * FROM dbo.orders').fetchall()\n")
        self.assertFalse(self.held(f"python3 {read}"))
        words = self.script("notes.py", "print('UPDATE dbo.orders SET status = 1 is what the runbook says')\n")
        self.assertFalse(self.held(f"python3 {words}"))

    def test_the_lists(self) -> None:
        from modules.gate import scriptcheck

        self.assertEqual(scriptcheck.db_write_in("import pyodbc\nq='SELECT 1'"), "")
        self.assertEqual(scriptcheck.db_write_in("q = 'UPDATE t SET a = 1'"), "")
        self.assertEqual(scriptcheck.db_write_in("const sql = require('mssql'); await sql.query`INSERT INTO t VALUES (1)`"), "INSERT INTO t")
        self.assertTrue(scriptcheck.db_write_in("$c = New-Object System.Data.SqlClient.SqlConnection; $q = 'EXEC dbo.load_batch 42'"))
        self.assertTrue(scriptcheck.db_write_in("import pyodbc\nq = 'SELECT a INTO #tmp FROM t'"))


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
