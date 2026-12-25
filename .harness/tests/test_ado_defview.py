"""ado release-steps: a classic release definition read in parts: an overview that folds the stages with the same steps,
the steps of one stage, one step whole. A stand-in server answers; the gate test shows the command is a read."""

from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
import threading
import unittest
from urllib.parse import urlsplit

from support import HarnessTestCase, use_packs

from core import approvals
from taskcase import TaskCase

SCRIPT = "\n".join(f"Write-Host 'line {index}: copy the files of the orders package to the share'" for index in range(1, 13))  # an inline script far over 160 characters
STEPS = [
    {"taskId": "dl-1", "version": "0.*", "name": "Extract files", "enabled": True, "definitionType": "task", "inputs": {"archive": "$(System.DefaultWorkingDirectory)/_orders/drop.zip", "clean": "true", "empty": ""}},
    {"taskId": "ps-2", "version": "2.*", "name": "Copy to share", "enabled": True, "definitionType": "task", "condition": "succeeded()", "inputs": {"targetType": "inline", "script": SCRIPT}},
    {"taskId": "ps-2", "version": "2.*", "name": "Old copy", "enabled": False, "definitionType": "task", "inputs": {"targetType": "inline", "script": "echo old"}},
    {"taskId": "tg-9", "version": "1.*", "name": "Deploy database", "enabled": True, "definitionType": "metaTask", "inputs": {"server": "$(SqlServer)"}},
    {"taskId": "py-1", "version": "0.*", "name": "Run load sql", "enabled": True, "definitionType": "task", "condition": "always()", "continueOnError": True, "timeoutInMinutes": 30,
     "inputs": {"scriptPath": "_framework/run.py", "arguments": "--sql sql/load_orders.sql"}}]


def stage(ident: int, name: str, rank: int, steps: list, after: str = "", approver: str = "") -> dict:
    conditions = [{"name": after, "conditionType": 2}] if after else [{"name": "ReleaseStarted", "conditionType": 1}]
    approvals_before = {"approvals": [{"isAutomated": not approver, **({"approver": {"displayName": approver}} if approver else {})}]}
    return {"id": ident, "name": name, "rank": rank, "conditions": conditions, "preDeployApprovals": approvals_before, "postDeployApprovals": {"approvals": [{"isAutomated": True}]},
            "deployPhases": [{"name": "Agent job", "phaseType": 1, "workflowTasks": copy.deepcopy(steps)}]}


def changed() -> list:
    """The steps of DEV with what a later stage does differently: one input, one step turned off, one step more."""
    steps = copy.deepcopy(STEPS)
    steps[0]["inputs"]["clean"] = "false"
    steps[4]["enabled"] = False
    steps.insert(2, {"taskId": "ap-3", "version": "1.*", "name": "Ask the owner", "enabled": True, "definitionType": "task", "inputs": {"note": "go?"}})
    return steps


OWN = [{"taskId": "zz-1", "version": "1.*", "name": "Send mail", "enabled": True, "definitionType": "task", "inputs": {"to": "team"}}]
DEFINITION = {"id": 7, "name": "orders-release", "revision": 14, "path": "\\Data", "variables": {"SqlServer": {"value": "sql-dev-01"}, "Key": {"value": None, "isSecret": True}},
              "artifacts": [{"alias": "_orders", "type": "Build", "isPrimary": True, "definitionReference": {"definition": {"name": "orders-build"}, "defaultVersionBranch": {"name": "main"}}}],
              "environments": [stage(1, "DEV", 1, STEPS), stage(2, "IST", 2, STEPS, "DEV"), stage(3, "QAT", 3, STEPS, "IST"), stage(4, "PRD", 4, changed(), "QAT", "Ana Owner"),
                               stage(5, "PRD-DR", 5, changed(), "PRD", "Ana Owner"), stage(6, "Notify", 6, OWN, "PRD-DR")]}
DEFINITION["environments"].append({"id": 9, "name": "Two jobs", "rank": 7, "conditions": [], "deployPhases": [
    {"name": "Prepare", "workflowTasks": [{"taskId": "a", "name": "Same name", "enabled": True, "inputs": {"x": "1"}}]},
    {"name": "Deploy", "workflowTasks": [{"taskId": "a", "name": "Same name", "enabled": True, "inputs": {"x": "2"}}]}]})
TASK_GROUP = {"id": "tg-9", "name": "deploy-dacpac-group", "revision": 3, "tasks": [
    {"displayName": "Publish dacpac", "enabled": True, "task": {"id": "dac-1", "versionSpec": "1.*", "definitionType": "task"}, "inputs": {"dacpac": "orders.dacpac"}},
    {"displayName": "Run smoke SQL", "enabled": False, "task": {"id": "py-1", "versionSpec": "0.*", "definitionType": "task"}, "inputs": {"arguments": "--sql smoke.sql"}}]}

GROUPS: list = []  # the variable groups the server knows: a test fills it


class Server:
    def __init__(self) -> None:
        import http.server

        self.asked: list = []
        asked = self.asked

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - the name the server calls
                path = urlsplit(self.path).path
                asked.append(path)
                if path.endswith("/release/definitions"):
                    self.answer({"value": [{"id": 7, "name": "orders-release"}]})
                elif path.endswith("/release/definitions/7"):
                    self.answer(DEFINITION)
                elif path.endswith("/distributedtask/taskgroups/tg-9"):
                    self.answer({"count": 1, "value": [TASK_GROUP]})
                elif path.endswith("/distributedtask/variablegroups") and GROUPS:
                    self.answer({"count": len(GROUPS), "value": GROUPS})
                else:
                    self.answer({"message": "no such path " + path}, 404)

            def do_PUT(self) -> None:  # noqa: N802
                asked.append("PUT " + self.path)
                self.answer({}, 500)

            do_POST = do_PATCH = do_DELETE = do_PUT

            def answer(self, found: dict, code: int = 200) -> None:
                body = json.dumps(found).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args) -> None:  # noqa: D102 - no noise
                return

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"


class AdoReleaseSteps(HarnessTestCase):
    def setUp(self) -> None:
        super().setUp()
        from support import ENGINE, REPO

        self.fake = Server()
        self.addCleanup(self.fake.server.server_close)
        self.addCleanup(self.fake.server.shutdown)
        (self.root / ".harness" / "engine").mkdir(parents=True)
        (self.root / ".harness" / "engine" / "cli.py").write_text("", encoding="utf-8")
        shutil.copytree(ENGINE / "core", self.root / ".harness" / "engine" / "core", ignore=shutil.ignore_patterns("__pycache__"))
        pack = self.root / ".harness" / "toolpacks" / "ado"
        for part in ("bin", "lib"):
            shutil.copytree(REPO / ".harness" / "toolpacks" / "ado" / part, pack / part, ignore=shutil.ignore_patterns("__pycache__"))
        self.program = pack / "bin" / "ado"
        self.mine = {"HARNESS_CONNECTION_T1_ORG": "acme", "HARNESS_CONNECTION_T1_PROJECT": "demo", "HARNESS_CONNECTION_T1_URL": self.fake.url, "HARNESS_CONNECTION_T1_TOKEN": "tok", "HARNESS_CONNECTION_T1_AUTH": "token"}

    def ado(self, *arguments: str) -> subprocess.CompletedProcess:
        base = {key: value for key, value in os.environ.items() if not key.startswith(("HARNESS_CONNECTION_", "ADO_"))}
        return subprocess.run([sys.executable, str(self.program), "--conn", "t1", *arguments], cwd=str(self.root), capture_output=True, text=True, check=False, env={**base, "HARNESS_ROOT": str(self.root), **self.mine})

    def ok(self, *arguments: str) -> str:
        done = self.ado(*arguments)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stderr, "")
        self.assertEqual([path for path in self.fake.asked if path.startswith("PUT")], [], "it only reads")
        return done.stdout

    def test_the_overview_folds_the_stages_with_the_same_steps_and_lists_only_what_differs(self) -> None:
        out = self.ok("release-steps", "orders-release")
        lines = out.splitlines()
        self.assertEqual(lines[0], "release definition 7  orders-release  revision 14  folder \\Data")
        self.assertIn("  _orders  Build  orders-build  branch main  (primary)", lines)
        self.assertIn("  1. DEV  starts when a release starts  5 steps, 1 off, 1 task groups", lines)
        self.assertIn('     steps: its own; ado release-steps 7 --stage "DEV"', lines)
        for name, after in (("2. IST", "DEV"), ("3. QAT", "IST")):
            at = lines.index(f"  {name}  starts after {after}  5 steps, 1 off, 1 task groups")
            self.assertEqual(lines[at + 2], "     steps: the same as DEV")
        at = lines.index("  4. PRD  starts after QAT  6 steps, 2 off, 1 task groups")
        self.assertEqual(lines[at + 1], "     approvals before: Ana Owner   after: automatic")
        self.assertEqual(lines[at + 2:at + 6], ["     steps: as DEV, with 3 differences (~ changed, + only here, - only in DEV)",
                                                "       ~ #1 Extract files: inputs differ: clean", "       + #3 Ask the owner", "       ~ #6 Run load sql: off here, on there"])
        at = lines.index("  5. PRD-DR  starts after PRD  6 steps, 2 off, 1 task groups")
        self.assertEqual(lines[at + 2], "     steps: as DEV, with 3 differences (~ changed, + only here, - only in DEV)")
        at = lines.index("  6. Notify  starts after PRD-DR  1 steps")
        self.assertEqual(lines[at + 2], '     steps: its own; ado release-steps 7 --stage "Notify"')
        self.assertNotIn("Write-Host", out, "no input in the overview")
        self.assertNotIn("sql-dev-01", out, "no value of a variable")
        self.assertLess(len(lines), 45, "seven stages fit one screen")

    def test_one_stage_lists_its_steps_with_the_ones_turned_off_on_one_line(self) -> None:
        out = self.ok("release-steps", "7", "--stage", "dev")
        self.assertIn("stage DEV  starts when a release starts  5 steps, 1 off, 1 task groups", out)
        lines = out.splitlines()
        at = lines.index("Agent job")
        self.assertEqual(lines[at + 1:at + 8], ["  #1 Extract files", "  #2 Copy to share", "  #4 Deploy database  (task group deploy-dacpac-group)", "      #4.1 Publish dacpac",
                                                "      #4.2 Run smoke SQL  (off)", "  #5 Run load sql  when always()", "  off: #3 Old copy  (--all lists them)"])
        self.assertNotIn("=", "\n".join(lines[at:at + 8]), "no inputs unless asked")
        every = self.ok("release-steps", "7", "--stage", "DEV", "--all", "--inputs")
        self.assertIn("  #3 Old copy  (off)", every)
        self.assertNotIn("off: #3", every)
        self.assertIn("      clean = true", every)
        self.assertNotIn("empty =", every, "an input that is not set is left out")
        cut = next(line for line in every.splitlines() if line.strip().startswith("script = Write-Host"))
        self.assertIn(f"… ({len(SCRIPT)} characters: --step '#2')", cut)
        self.assertNotIn("line 12", cut)

    def test_one_step_is_printed_whole(self) -> None:
        out = self.ok("release-steps", "7", "--stage", "DEV", "--step", "#2")
        self.assertIn("release definition 7  orders-release  revision 14  stage DEV  job Agent job", out)
        for line in SCRIPT.splitlines():
            self.assertIn("    | " + line, out)
        self.assertIn("  task ps-2  version 2.*", out)
        by_name = self.ok("release-steps", "7", "--stage", "DEV", "--step", "run load sql")
        self.assertIn("#5 Run load sql", by_name)
        self.assertIn("  when always()  goes on after an error  timeout 30 min", by_name)
        self.assertIn("  arguments = --sql sql/load_orders.sql", by_name)
        group = self.ok("release-steps", "7", "--stage", "DEV", "--step", "#4")
        self.assertIn("  task group deploy-dacpac-group  version 1.*", group)
        self.assertIn("  #4.1 Publish dacpac", group)
        self.assertIn("    dacpac = orders.dacpac", group)
        inner = self.ok("release-steps", "7", "--stage", "DEV", "--step", "#4.2")
        self.assertIn("#4.2 Run smoke SQL  (off)", inner)

    def test_what_cannot_be_found_is_said_with_what_there_is(self) -> None:
        for arguments, said in ((("release-steps", "7", "--stage", "UAT"), "has no stage UAT; its stages: DEV, IST, QAT, PRD, PRD-DR, Notify, Two jobs"),
                                (("release-steps", "7", "--step", "#1"), "--step needs --stage"),
                                (("release-steps", "7", "--stage", "DEV", "--step", "#9"), "no step #9 here. The steps: #1 Extract files; #2 Copy to share"),
                                (("release-steps", "7", "--stage", "Two jobs", "--step", "Same name"), "2 steps match Same name: Prepare #1 Same name; Deploy #1 Same name. Say which with --job"),
                                (("release-steps", "7", "--stage", "Two jobs", "--step", "#1", "--job", "Build"), "no job Build in this stage; its jobs: Prepare, Deploy")):
            done = self.ado(*arguments)
            self.assertEqual(done.returncode, 1, arguments)
            self.assertIn(said, done.stderr)
        self.assertIn("  x = 2", self.ok("release-steps", "7", "--stage", "Two jobs", "--step", "#1", "--job", "Deploy"))
        self.assertIn("  x = 1", self.ok("release-steps", "7", "--stage", "Two jobs", "--step", "Same name", "--job", "1"))

    def test_out_writes_the_answer_into_a_file(self) -> None:
        said = self.ok("release-steps", "7", "--stage", "DEV", "--step", "#2", "--out", "notes/step2.txt")
        text = (self.root / "notes" / "step2.txt").read_text(encoding="utf-8")
        self.assertEqual(said.strip(), f"wrote {len(text.splitlines())} lines to notes/step2.txt")
        self.assertIn("line 12", text)
        for path in (".git/config", ".claude/settings.json", "AGENTS.md", "../outside.txt", str(self.root.parent / "elsewhere.txt")):
            done = self.ado("release-steps", "7", "--out", path)
            self.assertEqual(done.returncode, 1, path)
            self.assertFalse((self.root / path).exists(), path)
        whole = self.ok("release-steps", "7", "--json")
        self.assertNotIn("sql-dev-01", whole, "no value of a variable, as JSON too")
        self.assertEqual(json.loads(whole)["variables"], ["Key", "SqlServer"])
        for path in (".harness/policies/made-by-out.json", ".github/hooks/x.json", "notes/../.harness/x.txt"):
            done = self.ado("release-steps", "7", "--out", path)
            self.assertEqual(done.returncode, 1, path)
            self.assertIn("not into a folder of the harness", done.stderr)
            self.assertFalse((self.root / path).exists(), path)

    def test_files_lists_what_each_step_names(self) -> None:
        out = self.ok("release-steps", "7", "--stage", "DEV", "--files")
        lines = out.splitlines()
        self.assertEqual(lines[0], "release definition 7  orders-release  revision 14  stage DEV: the files its steps name")
        self.assertEqual(lines[1:], ["Agent job", "  #1 Extract files: $(System.DefaultWorkingDirectory)/_orders/drop.zip", "  #4 Deploy database: orders.dacpac",
                                     "  #5 Run load sql: _framework/run.py, sql/load_orders.sql", "  no file named: #2"])

    def test_a_snapshot_and_what_changed_since(self) -> None:
        self.assertEqual(self.ok("release-steps", "7", "--snapshot", "--out", "kb/snapshot.json").strip()[:6], "wrote ")
        kept = json.loads((self.root / "kb" / "snapshot.json").read_text(encoding="utf-8"))
        self.assertEqual((kept["definition"], kept["revision"], kept["variables"], kept["task_groups"]), (7, 14, ["Key", "SqlServer"], {"deploy-dacpac-group": 3}))
        self.assertEqual([step["name"] for step in kept["stages"]["DEV"]["steps"]], [step["name"] for step in STEPS])
        self.assertNotIn("sql-dev-01", json.dumps(kept), "no value of a variable")
        self.assertNotIn("Write-Host", json.dumps(kept), "a mark, not the input")
        same = self.ok("release-steps", "7", "--since", "kb/snapshot.json")
        self.assertIn("revision 14 (read ", same)
        self.assertIn("-> revision 14\nnothing changed: what was written about it still holds", same)
        before = copy.deepcopy(DEFINITION)
        self.addCleanup(lambda: (DEFINITION.clear(), DEFINITION.update(before), TASK_GROUP.update(revision=3)))
        dev = DEFINITION["environments"][0]["deployPhases"][0]["workflowTasks"]
        dev[1]["inputs"]["script"] = "echo new"
        dev[2]["enabled"] = True
        del dev[4]
        dev.insert(0, {"taskId": "zz-1", "version": "1.*", "name": "Send mail", "enabled": True, "definitionType": "task", "inputs": {"to": "team"}})
        DEFINITION["environments"][3]["preDeployApprovals"] = {"approvals": [{"isAutomated": False, "approver": {"displayName": "Bo Lead"}}]}
        del DEFINITION["environments"][5]
        DEFINITION["revision"] = 17
        DEFINITION["variables"]["Batch"] = {"value": "9"}
        TASK_GROUP["revision"] = 4
        out = self.ok("release-steps", "7", "--since", "kb/snapshot.json").splitlines()
        self.assertTrue(out[0].endswith("-> revision 17"), out[0])
        self.assertEqual(out[1], "8 changes (~ a step that differs, + a new step, - a step taken out):")
        text = "\n".join(out)
        for line in ("  stage Notify: gone", "  stage DEV: + #1 Send mail", "  stage DEV: ~ #3 Copy to share: changed", "  stage DEV: ~ #4 Old copy: turned on", "  stage DEV: - Run load sql (was #5)",
                     "  stage PRD: approvals before: Ana Owner -> Bo Lead", "  variable Batch: new", "  task group deploy-dacpac-group: revision 3 -> 4"):
            self.assertIn(line, text)
        for arguments, said in ((("release-steps", "7", "--since", "kb/none.json"), "not a snapshot. Make one with: ado release-steps 7 --snapshot --out FILE"),
                                (("release-steps", "7", "--snapshot", "--stage", "DEV"), "without --stage")):
            done = self.ado(*arguments)
            self.assertEqual(done.returncode, 1, arguments)
            self.assertIn(said, done.stderr)

    def test_json_gives_the_rows(self) -> None:
        rows = json.loads(self.ok("--json", "release-steps", "7", "--stage", "DEV"))
        self.assertEqual([step["name"] for step in rows[0]["steps"]], [step["name"] for step in STEPS])
        self.assertEqual(json.loads(self.ok("release-steps", "7", "--stage", "DEV", "--step", "#2", "--json"))["inputs"]["script"], SCRIPT)

    def test_it_is_listed_with_the_releases(self) -> None:
        self.assertIn("ado release-steps <id>", self.ok("help", "releases"))


class AdoReleaseStepsGate(TaskCase):
    def setUp(self) -> None:
        super().setUp()
        use_packs(self.root, "ado")
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {"ado": {"type": "azure-devops", "env": "none", "org": "acme", "project": "demo"}}}), encoding="utf-8")

    def term(self, command: str):
        from support import pre_tool

        data = pre_tool("sess-main", "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        return self.hook(data)

    def test_it_runs_as_a_read(self) -> None:
        self.new()
        for line in ("ado release-steps orders-release", "ado release-steps 7 --stage DEV --all --inputs", "ado release-steps 7 --since /srv/repos/knowledge-base/cicd/_snapshots/orders-release.json", "ado release-steps 7 --stage DEV --step '#2'", "ado --conn ado release-steps 7 --stage 'PRD-DR' --step 'Copy to share'"):
            self.assertEqual(self.term(line), {}, line)
        self.assertEqual(approvals.pending(self.root, 50, file=approvals.ACTIONS), [])


if __name__ == "__main__":
    unittest.main()
