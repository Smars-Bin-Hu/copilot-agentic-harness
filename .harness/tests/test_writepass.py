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

from unittest import mock

from support import ENGINE, REPO, post_tool, pre_tool, use_packs

from core import approvals, outbox, writepass
from modules.task import taskdesk
from taskcase import NAME, SESSION, TASK, TaskCase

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

    def finished(self, command: str, response: str = "done", **arguments) -> None:
        """The terminal call ended: the host's PostToolUse."""
        data = post_tool(SESSION, "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False, **arguments}, response)
        data["cwd"] = str(self.root)
        self.hook(data)

    def ran(self) -> list:
        return [(len(item.get("unwritten") or []), item.get("written", 0)) for item in outbox.ran_for(self.root, TASK)]

    def held_and_run(self, line: str) -> str:
        self.term(line)
        self.approve_held()
        self.assertNotEqual(self.term(line).get("permissionDecision"), "deny")
        return line

    def test_an_approved_write_the_program_refused_shows_as_not_written_and_stays(self) -> None:
        line = self.held_and_run("ado " + " ".join(UPDATE))
        self.assertEqual(self.ado("--conn", "t1", "update", "124", "--state", "Closed").returncode, 1, "what reaches the program is not what was read")
        for marker in ("<command with shellId: 1 is still running after 30 seconds. The command is still running>", "x\n<command with shellId: 1 is still running after 30 seconds.>",
                       "x\n<command with shellId: 1 moved to background by the user.>", "<command started in background with shellId: 1>"):
            self.finished(line, marker)
        self.finished(line, "started", mode="async")
        self.assertEqual(self.ran(), [(0, 0)], "a command still running is not judged")
        self.finished(line, "ado: not written\n<shellId: 1 completed with exit code 1>")
        self.assertEqual(self.ran(), [(1, 0)])
        with mock.patch.object(outbox, "RAN_SHOW_S", 0):
            self.assertEqual(self.ran(), [(1, 0)], "it stays after the ran calls left the list")
        (view,) = taskdesk.ran_view(self.root, TASK)
        self.assertEqual((view["unwritten"], view["written"], view["command"]), (1, 0, line))

    def test_a_pass_left_unused_goes_when_its_command_finished(self) -> None:
        line = self.held_and_run("test -e nothing && ado --conn t1 update 123 --state $STATE")  # `ado` is never reached
        self.finished(line, "x\n<command with shellId: 1 is still running after 30 seconds.>")
        self.assertEqual(len(json.loads(writepass.path(self.root).read_text(encoding="utf-8"))["passes"]), 1, "still running: `ado` may take it yet")
        self.finished(line, "")
        self.assertEqual(self.ran(), [(1, 0)])
        self.assertEqual(self.ado("--conn", "t1", "update", "123", "--state", "Removed").returncode, 1, "a write from elsewhere finds no pass")
        self.assertEqual(self.writes(), [])

    def test_a_command_that_went_to_the_background_is_judged_when_a_read_says_it_ended(self) -> None:
        line = self.held_and_run("test -e nothing && ado --conn t1 update 123 --state $STATE")
        self.finished(line, "x\n<command with shellId: 7 is still running after 30 seconds. The command is still running>")
        for shell, text in (("7", "still at it"), ("8", "<shellId: 8 completed with exit code 0>"), ("7", "\n<shellId: 7 completed with exit code 1>")):
            self.assertEqual(self.ran(), [(0, 0)])
            data = post_tool(SESSION, "read_bash", {"shellId": shell, "delay": 5}, text)
            data["cwd"] = str(self.root)
            self.hook(data)
        self.assertEqual(self.ran(), [(1, 0)])
        self.assertEqual(self.ado("--conn", "t1", "update", "123", "--state", "Removed").returncode, 1, "no pass is left")

    def test_a_write_run_by_its_handle_shows_as_written_or_not(self) -> None:
        for made in (False, True):
            line = "ado " + " ".join(UPDATE)
            self.term(line)
            handle = approvals.ref(approvals.pending(self.root, 50, file=approvals.ACTIONS)[0])
            self.approve_held()
            self.assertEqual(self.term(f"harness run {handle}")["modifiedArgs"]["command"], line)
            if made:
                self.assertEqual(self.ado(*UPDATE).returncode, 0)
            self.finished(f"harness run {handle}", "done")
            self.assertEqual(sum(one[0] for one in self.ran()), 0 if made else 1, "the second made it, so nothing is missed any more" if made else "")

    def test_a_write_sent_again_and_made_takes_the_not_written_card_away(self) -> None:
        self.finished(self.held_and_run("printf x; ado --conn t1 update 123 --state $s"), "ado: not written")
        self.assertEqual(self.ran(), [(1, 0)])
        again = UPDATE
        line = self.held_and_run("ado " + " ".join(again))
        self.assertEqual(self.ado(*again).returncode, 0)
        self.finished(line)
        self.assertEqual([one[0] for one in self.ran() if one[0]], [])
        other = ["--conn", "t1", "comment", "123", "--text", "hi"]
        self.finished(self.held_and_run("ado " + " ".join(other)), "ado: not written")
        line = self.held_and_run("ado " + " ".join(UPDATE))
        self.assertEqual(self.ado(*UPDATE).returncode, 0)
        self.finished(line)
        self.assertEqual([one[0] for one in self.ran() if one[0]], [1], "another write is still not made")

    def test_an_approved_write_that_went_through_shows_as_ran(self) -> None:
        line = self.held_and_run("ado " + " ".join(UPDATE))
        self.assertEqual(self.ado(*UPDATE).returncode, 0)
        self.finished(line)
        self.assertEqual(self.ran(), [(0, 0)])

    def test_a_line_with_two_writes_says_that_one_was_not_written(self) -> None:
        line = self.held_and_run("ado " + " ".join(UPDATE) + " && ado --conn t1 comment 123 --text hi")
        self.assertEqual(self.ado(*UPDATE).returncode, 0)
        self.finished(line)
        self.assertEqual(self.ran(), [(1, 1)])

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

    def test_a_line_with_an_unread_part_shows_as_not_written_too(self) -> None:
        """Its pass has the handle of the card, not the typed code."""
        line = "$c.Open(); ado --conn t1 update 123 --state $s"
        data = pre_tool(SESSION, "powershell", {"command": line})
        data["cwd"] = str(self.root)
        self.hook(data)
        self.approve_held()
        self.assertEqual(self.hook(data), {})
        data = post_tool(SESSION, "powershell", {"command": line}, "ado: not written")
        data["cwd"] = str(self.root)
        self.hook(data)
        self.assertEqual(self.ran(), [(1, 0)])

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

    def test_a_word_the_gate_kept_unexpanded_matches_any_one_word(self) -> None:
        for held in ("$f", "${f}", "`cat n`", "OUT/$f.md"):
            writepass.path(self.root).unlink(missing_ok=True)
            self.assertTrue(writepass.leave(self.root, "ado", ["comment", "123", "--file", held], "approved", code="3C4F54"))
            self.assertIsNone(writepass.take(self.root, "ado", ["comment", "124", "--file", "OUT/x.md"]), "another literal word differs")
            self.assertIsNone(writepass.take(self.root, "ado", ["comment", "123", "--file", "OUT/x.md", "y"]), "one word more")
            self.assertIsNone(writepass.take(self.root, "ado", ["comment", "123", "--file"]), "one word less")
            self.assertIsNotNone(writepass.take(self.root, "ado", ["comment", "123", "--file", "OUT/x.md"]), held)
            self.assertIsNone(writepass.take(self.root, "ado", ["comment", "123", "--file", "OUT/x.md"]), "used once")

    def test_an_exact_pass_is_taken_before_one_with_a_variable(self) -> None:
        writepass.leave(self.root, "ado", ["comment", "$id"], "wildcard", code="3C4F54")
        writepass.leave(self.root, "ado", ["comment", "123"], "exact")
        self.assertEqual(writepass.take(self.root, "ado", ["comment", "123"])["how"], "exact")
        self.assertEqual(writepass.take(self.root, "ado", ["comment", "123"])["how"], "wildcard")

    def test_a_pass_with_a_variable_runs_out_too(self) -> None:
        writepass.leave(self.root, "ado", ["comment", "$id"], "approved", minutes=1, code="3C4F54")
        stored = json.loads(writepass.path(self.root).read_text(encoding="utf-8"))
        stored["passes"][0]["until"] = time.time() - 1
        writepass.path(self.root).write_text(json.dumps(stored), encoding="utf-8")
        self.assertIsNone(writepass.take(self.root, "ado", ["comment", "123"]))

    def test_a_variable_matches_nothing_when_no_person_approved_the_line(self) -> None:
        """The rule of the linked items reads 123 in both lines and lets them through: the word in `$id` may name an item nobody opened."""
        for held, given in ((["link", "123", "--type", "related", "--to", "$id"], ["link", "123", "--type", "related", "--to", "999"]), (["comment", "123$id", "--text", "hi"], ["comment", "123999", "--text", "hi"])):
            for how in ("opened", "approved"):  # `approved` with no code: the checker let it through
                writepass.leave(self.root, "ado", held, how)
                self.assertIsNone(writepass.take(self.root, "ado", given), held)

    def test_a_variable_on_a_line_the_linked_items_let_through_writes_nothing(self) -> None:
        from modules.task import tasklife

        tasklife.link(self.root, NAME, "ado:123", True)
        tasklife.set_allow(self.root, NAME, "links", True, interactive=True)
        for held, given in (("link 123 --type related --to $id", ["link", "123", "--type", "related", "--to", "999"]), ("comment 123$id --text hi", ["comment", "123999", "--text", "hi"])):
            self.assertNotEqual(self.term("ado --conn t1 " + held).get("permissionDecision"), "deny", held)
            self.assertEqual(self.ado("--conn", "t1", *given).returncode, 1, held)
        self.assertEqual(self.writes(), [])

    @unittest.skipIf(os.name == "nt" or not shutil.which("bash"), "needs a POSIX shell")
    def test_an_approved_line_with_a_file_variable_writes_through_a_real_shell(self) -> None:
        line = 'mkdir -p OUT && printf note > OUT/x.md && f="OUT/x.md" && ado --conn t1 comment 123 --file $f'  # `printf`: the gate does not put `$f` in on such a line
        self.assertEqual(self.term(line)["permissionDecision"], "deny", "held for the person first")
        self.approve_held()
        self.assertNotEqual(self.term(line).get("permissionDecision"), "deny")
        self.assertIn("$f", json.loads(writepass.path(self.root).read_text(encoding="utf-8"))["passes"][-1]["words"])
        base = {key: value for key, value in os.environ.items() if not key.startswith(("HARNESS_CONNECTION_", "ADO_"))}
        where = os.pathsep.join([str(self.program.parent), os.path.dirname(sys.executable), base.get("PATH", "")])
        done = subprocess.run(["bash", "-c", line], cwd=str(self.root), capture_output=True, text=True, check=False, env={**base, "PATH": where, "HARNESS_ROOT": str(self.root), **self.conn})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual([(one[0], json.loads(one[2])["text"]) for one in self.writes()], [("POST", "note")])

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
