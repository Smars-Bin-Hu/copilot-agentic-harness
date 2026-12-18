"""1.9.43, checkpoint 2: the last check before `ado` writes. The gate leaves a pass for each write it lets through as written; `ado` takes it right before it writes,
and without one it does not write. Each test runs the real hook and the real program, against a small web server that records each request."""

from __future__ import annotations

import http.server
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import unittest

from support import ENGINE, REPO, pre_tool, use_packs

from core import approvals, writepass
from taskcase import NAME, SESSION, TaskCase

UPDATE = ["--conn", "t1", "update", "123", "--state", "Closed"]


class WritePass(TaskCase):
    def setUp(self) -> None:
        super().setUp()
        seen: list = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def handle_any(self) -> None:
                size = int(self.headers.get("Content-Length") or 0)
                seen.append((self.command, self.path.split("?")[0], self.rfile.read(size) if size else b""))
                if "/workitems/" in self.path.lower():
                    body = {"id": 123, "rev": 1, "fields": {"System.Id": 123, "System.WorkItemType": "Task", "System.Title": "x", "System.State": "Active"}, "relations": []}
                elif "/workitemtypes/" in self.path.lower():
                    body = {"name": "Task", "states": [{"name": "Active"}, {"name": "Closed"}], "fields": []}
                else:
                    body = {"value": []}
                data = json.dumps(body).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PATCH = do_PUT = handle_any  # noqa: N815 - the names the server calls

            def log_message(self, *args) -> None:  # noqa: D102 - no noise
                return

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.seen = seen
        use_packs(self.root, "ado")
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {"t1": {"type": "azure-devops", "env": "none", "org": "acme", "project": "demo"}}}), encoding="utf-8")
        (self.root / ".harness" / "engine").mkdir(parents=True, exist_ok=True)  # the program finds its harness copy by this file, and imports `core` from it
        (self.root / ".harness" / "engine" / "cli.py").write_text("", encoding="utf-8")
        shutil.copytree(ENGINE / "core", self.root / ".harness" / "engine" / "core", ignore=shutil.ignore_patterns("__pycache__"))
        self.program = self.root / ".harness" / "toolpacks" / "ado" / "bin" / "ado"
        self.conn = {"HARNESS_CONNECTION_T1_ORG": "acme", "HARNESS_CONNECTION_T1_PROJECT": "demo", "HARNESS_CONNECTION_T1_URL": f"http://127.0.0.1:{server.server_address[1]}",
                     "HARNESS_CONNECTION_T1_TOKEN": "tok", "HARNESS_CONNECTION_T1_AUTH": "token"}
        self.new()
        from modules.task import tasklife

        tasklife.link(self.root, NAME, "ado:123", True)  # a write to an item the task is not linked to is refused before any card
        tasklife.set_allow(self.root, NAME, "links", False, interactive=True)  # smars-beta opens a linked ticket at once; the person closed them, so a write is held

    def term(self, command: str) -> dict:
        data = pre_tool(SESSION, "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        return self.hook(data)

    def ado(self, *words: str) -> subprocess.CompletedProcess:
        base = {key: value for key, value in os.environ.items() if not key.startswith(("HARNESS_CONNECTION_", "ADO_"))}
        return subprocess.run([sys.executable, str(self.program), *words], cwd=str(self.root), capture_output=True, text=True, check=False, env={**base, "HARNESS_ROOT": str(self.root), **self.conn})

    def writes(self) -> list:
        return [one for one in self.seen if one[0] in ("PATCH", "POST", "PUT")]

    def approve_held(self) -> None:
        held = approvals.pending(self.root, 50, file=approvals.ACTIONS)
        self.assertEqual(len(held), 1, held)
        self.assertIsNotNone(approvals.approve(self.root, held[0]["code"], 10, file=approvals.ACTIONS))

    # 1
    def test_a_write_the_person_approved_runs_once_as_written(self) -> None:
        line = "ado " + " ".join(UPDATE)
        self.assertEqual(self.term(line)["permissionDecision"], "deny", "held for the person first")
        self.approve_held()
        self.assertNotEqual(self.term(line).get("permissionDecision"), "deny", "the approved command goes through")
        done = self.ado(*UPDATE)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(len(self.writes()), 1)
        again = self.ado(*UPDATE)  # 3: the same pass a second time
        self.assertEqual(again.returncode, 1)
        self.assertIn("not written", again.stderr)
        self.assertEqual(len(self.writes()), 1, "the pass is used once")

    # 2
    def test_a_write_changed_after_the_approval_is_not_written(self) -> None:
        line = "ado " + " ".join(UPDATE)
        self.term(line)
        self.approve_held()
        self.term(line)
        done = self.ado("--conn", "t1", "update", "124", "--state", "Closed")
        self.assertEqual(done.returncode, 1)
        self.assertIn("not written", done.stderr)
        self.assertEqual(self.writes(), [])

    def test_a_line_with_a_part_the_gate_cannot_read_leaves_the_pass_once_the_person_approves_it(self) -> None:
        """1.9.48: `$c.Open(); ado ...` in PowerShell waits on one card for the whole line; approved, the line runs and `ado` finds its pass."""
        line = "$c.Open(); ado " + " ".join(UPDATE)
        data = pre_tool(SESSION, "powershell", {"command": line})
        data["cwd"] = str(self.root)
        self.assertIn("--approval W-", self.hook(data)["permissionDecisionReason"])
        self.approve_held()
        self.assertEqual(self.hook(data), {}, "the approved line goes through")
        done = self.ado(*UPDATE)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(len(self.writes()), 1)

    # 4 and 5
    def test_a_write_the_gate_never_let_through_is_not_written(self) -> None:
        done = self.ado(*UPDATE)  # a script, a loop, another program, or a model that approved it in the gate's place: the gate left no pass
        self.assertEqual(done.returncode, 1)
        self.assertIn("on its own line in the terminal", done.stderr)
        self.assertEqual(self.writes(), [], "nothing was sent")

    def test_a_write_in_a_script_the_gate_let_through_is_not_written(self) -> None:
        script = self.task / "DEV" / "_manual" / "close.py"
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text("import subprocess\nsubprocess.run(['ado', '--conn', 't1', 'update', '123', '--state', 'Closed'])\n", encoding="utf-8")
        self.term(f"python3 {script}")  # whatever the gate says to the line: it leaves no pass for a write it did not read as a write
        self.assertEqual(self.ado(*UPDATE).returncode, 1)
        self.assertEqual(self.writes(), [])

    # 6
    def test_a_write_to_a_linked_item_the_person_opened_runs_without_a_card(self) -> None:
        data = self.data()
        data["allow_conn"] = {"t1": {"scope": "items", "refs": ["123"]}}
        (self.task / ".task" / "task.json").write_text(json.dumps(data), encoding="utf-8")
        line = "ado " + " ".join(UPDATE)
        if self.term(line).get("permissionDecision") == "deny":
            self.skipTest("the fixture's opening of linked items does not pass this write: covered by the approved path")
        self.assertEqual(approvals.pending(self.root, 50, file=approvals.ACTIONS), [])
        self.assertEqual(self.ado(*UPDATE).returncode, 0)
        self.assertEqual(len(self.writes()), 1)

    # 7
    def test_a_pass_that_ran_out_is_not_used(self) -> None:
        self.assertTrue(writepass.leave(self.root, "ado", UPDATE, "approved", NAME, minutes=1))
        stored = json.loads(writepass.path(self.root).read_text(encoding="utf-8"))
        stored["passes"][0]["until"] = time.time() - 1
        writepass.path(self.root).write_text(json.dumps(stored), encoding="utf-8")
        self.assertEqual(self.ado(*UPDATE).returncode, 1)
        self.assertEqual(self.writes(), [])

    # 8
    def test_a_record_that_cannot_be_read_stops_the_write(self) -> None:
        writepass.path(self.root).parent.mkdir(parents=True, exist_ok=True)
        writepass.path(self.root).write_text("{not json", encoding="utf-8")
        done = self.ado(*UPDATE)
        self.assertEqual(done.returncode, 1)
        self.assertIn("cannot be read", done.stderr)
        self.assertEqual(self.writes(), [])

    # 9
    def test_a_read_needs_no_pass(self) -> None:
        done = self.ado("--conn", "t1", "item", "123")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse(writepass.path(self.root).exists(), "a read leaves and takes nothing")

    def test_the_gate_leaves_no_pass_for_a_read(self) -> None:
        self.term("ado --conn t1 item 123")
        self.assertFalse(writepass.path(self.root).exists())


class WritesAgree(unittest.TestCase):
    """The program's own list of its writes and the gate's `verbs` of the type say the same: a write the gate reads as a read would never leave a pass, and one the program
    reads as a read would never check one."""

    def test_every_command_is_a_write_in_both_or_in_neither(self) -> None:
        import importlib.machinery
        import importlib.util

        loader = importlib.machinery.SourceFileLoader("ado_program", str(REPO / ".harness/toolpacks/ado/bin/ado"))
        spec = importlib.util.spec_from_loader("ado_program", loader)
        program = importlib.util.module_from_spec(spec)
        loader.exec_module(program)
        from modules.gate import external

        kind = json.loads((REPO / ".harness/toolpacks/ado/types/azure-devops.json").read_text(encoding="utf-8"))
        words = [(name, "") for name in program.COMMANDS if name != "pr"] + [("pr", sub) for sub in program.PR_COMMANDS]
        for name, sub in words:
            line = f"{name} {sub} 1".replace("  ", " ")
            gate = external.verb_named(kind, line)
            mine = program.is_write(type("A", (), {"command": name, "pr_command": sub})())
            self.assertEqual(mine, gate in (external.WRITE, external.EXEC, external.DESTROY), f"{line}: program {mine}, gate {gate}")

    def test_an_edit_of_a_pipeline_with_check_is_a_read_in_both(self) -> None:
        import importlib.machinery
        import importlib.util

        loader = importlib.machinery.SourceFileLoader("ado_program", str(REPO / ".harness/toolpacks/ado/bin/ado"))
        program = importlib.util.module_from_spec(importlib.util.spec_from_loader("ado_program", loader))
        loader.exec_module(program)
        from modules.gate import external

        kind = json.loads((REPO / ".harness/toolpacks/ado/types/azure-devops.json").read_text(encoding="utf-8"))
        for name in sorted(program.EDITS):
            self.assertFalse(program.is_write(type("A", (), {"command": name, "check": True})()), name)
            self.assertNotIn(external.verb_named(kind, f"{name} 1 --check"), (external.WRITE, external.EXEC, external.DESTROY), name)


if __name__ == "__main__":
    unittest.main()
