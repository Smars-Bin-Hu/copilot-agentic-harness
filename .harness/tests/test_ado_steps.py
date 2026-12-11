"""ado step-add and step-set (smars-beta, ado 0.6.0-smars.1): one step of a release definition, of one release's stage not deployed yet, or of a task group, put in or changed.
A stand-in server answers; each test reads what the program wrote back (PUT), and the gate test what the held card says."""

from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
import threading
import unittest
from urllib.parse import parse_qs, urlsplit

from support import HarnessTestCase, use_packs

from core import approvals
from taskcase import TaskCase

RUN_LOAD = {"taskId": "py-1", "version": "0.*", "name": "Run load sql", "refName": "runload", "enabled": True, "definitionType": "task", "condition": "succeeded()",
            "inputs": {"scriptSource": "filePath", "scriptPath": "$(System.DefaultWorkingDirectory)/_framework/run.py", "arguments": "--sql sql/load_orders.sql", "workingDirectory": ""}}
DEFINITION = {"id": 7, "name": "orders-release", "revision": 14, "path": "\\Data", "environments": [
    {"id": 1, "name": "DEV", "rank": 1, "deployPhases": [{"name": "Agent job", "phaseType": 1, "workflowTasks": [
        {"taskId": "dl-1", "version": "0.*", "name": "Download artifacts", "enabled": True, "definitionType": "task", "inputs": {"path": "$(System.DefaultWorkingDirectory)"}},
        copy.deepcopy(RUN_LOAD),
        {"taskId": "tg-9", "version": "1.*", "name": "Deploy database", "enabled": True, "definitionType": "metaTask", "inputs": {"server": "$(SqlServer)"}},
        {"taskId": "ps-2", "version": "2.*", "name": "Check counts", "enabled": True, "definitionType": "task", "inputs": {"targetType": "inline", "script": "echo ok"}},
        {"taskId": "ps-2", "version": "2.*", "name": "Check counts", "enabled": False, "definitionType": "task", "inputs": {"targetType": "inline", "script": "echo old"}}]}]},
    {"id": 2, "name": "IST", "rank": 2, "deployPhases": [{"name": "Agent job", "phaseType": 1, "workflowTasks": [copy.deepcopy(RUN_LOAD)]}]},
    {"id": 3, "name": "QAT", "rank": 3, "deployPhases": [{"name": "Prepare", "phaseType": 1, "workflowTasks": []}, {"name": "Deploy", "phaseType": 1, "workflowTasks": []}]}]}


def snapshot(status: str) -> list:
    return [{"name": "Agent job", "phaseType": 1, "workflowTasks": [copy.deepcopy(RUN_LOAD)]}]


RELEASE = {"id": 52, "name": "Release-52", "releaseDefinition": {"id": 7, "name": "orders-release"}, "environments": [
    {"id": 521, "name": "DEV", "status": "succeeded", "deployPhasesSnapshot": snapshot("succeeded")},
    {"id": 522, "name": "IST", "status": "notStarted", "deployPhasesSnapshot": snapshot("notStarted")},
    {"id": 523, "name": "QAT", "status": "inProgress", "deployPhasesSnapshot": snapshot("inProgress")}]}
TASK_GROUP = {"id": "tg-9", "name": "deploy-dacpac-group", "revision": 3, "version": {"major": 1}, "tasks": [
    {"displayName": "Publish dacpac", "enabled": True, "task": {"id": "dac-1", "versionSpec": "1.*", "definitionType": "task"}, "inputs": {"dacpac": "orders.dacpac"}},
    {"displayName": "Run smoke SQL", "enabled": True, "task": {"id": "py-1", "versionSpec": "0.*", "definitionType": "task"}, "inputs": {"scriptPath": "framework/run.py", "arguments": "--sql smoke.sql"}}]}
OTHER_DEFINITION = {"id": 8, "name": "billing-release", "environments": [{"name": "PROD", "deployPhases": [{"workflowTasks": [{"taskId": "tg-9", "definitionType": "metaTask", "name": "Deploy"}]}]},
                                                                         {"name": "DEV", "deployPhases": [{"workflowTasks": [{"taskId": "dl-1", "definitionType": "task", "name": "Download"}]}]}]}
LIST_WITHOUT_STEPS = []  # a test that wants the list of definitions without their steps puts something in it

TASKS = [
    {"id": "py-1", "name": "PythonScript", "friendlyName": "Python script", "author": "Microsoft", "version": {"major": 0, "minor": 225, "patch": 0},
     "inputs": [{"name": "scriptSource", "defaultValue": "filePath"}, {"name": "scriptPath", "defaultValue": ""}, {"name": "arguments", "defaultValue": ""}]},
    {"id": "py-1", "name": "PythonScript", "friendlyName": "Python script", "author": "Microsoft", "version": {"major": 0, "minor": 200, "patch": 0}, "inputs": [{"name": "old", "defaultValue": ""}]},
    {"id": "ps-2", "name": "PowerShell", "friendlyName": "PowerShell", "author": "Microsoft", "version": {"major": 2, "minor": 247, "patch": 1},
     "inputs": [{"name": "targetType", "defaultValue": "filePath"}, {"name": "filePath", "defaultValue": ""}, {"name": "arguments", "defaultValue": ""}, {"name": "script", "defaultValue": ""}]},
    {"id": "ps-2", "name": "PowerShell", "friendlyName": "PowerShell", "author": "Microsoft", "version": {"major": 1, "minor": 2, "patch": 3}, "inputs": [{"name": "scriptType", "defaultValue": ""}]},
    {"id": "sq-a", "name": "SqlRun", "friendlyName": "Run SQL", "author": "Team A", "version": {"major": 1, "minor": 0, "patch": 0}, "inputs": []},
    {"id": "sq-b", "name": "SqlRun", "friendlyName": "Run SQL (B)", "author": "Team B", "version": {"major": 1, "minor": 0, "patch": 0}, "inputs": []}]


class Server:
    def __init__(self) -> None:
        import http.server

        self.sent: list = []
        sent = self.sent

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_PUT(self) -> None:  # noqa: N802 - the name the server calls
                size = int(self.headers.get("Content-Length") or 0)
                part = urlsplit(self.path)
                body = json.loads(self.rfile.read(size) or b"{}")
                sent.append(("PUT", part.path, {key: values[0] for key, values in parse_qs(part.query).items()}, body))
                self.answer(body)

            def do_GET(self) -> None:  # noqa: N802
                part = urlsplit(self.path)
                path, query = part.path, {key: values[0] for key, values in parse_qs(part.query).items()}
                if path.endswith("/release/definitions") and query.get("$expand") == "environments":
                    rows = [DEFINITION, OTHER_DEFINITION]
                    self.answer({"value": [dict(row, environments=[{"name": env["name"]} for env in row["environments"]]) for row in rows] if LIST_WITHOUT_STEPS else rows})
                elif path.endswith("/release/definitions"):
                    self.answer({"value": [{"id": 7, "name": "orders-release"}, {"id": 8, "name": "billing-release"}]})
                elif path.endswith("/release/definitions/7"):
                    self.answer(DEFINITION)
                elif path.endswith("/release/releases/52"):
                    self.answer(RELEASE)
                elif path.endswith("/distributedtask/taskgroups"):
                    self.answer({"value": [{"id": "tg-9", "name": "deploy-dacpac-group"}, {"id": "tg-10", "name": "smoke-group"}]})
                elif path.endswith("/distributedtask/taskgroups/tg-9"):
                    self.answer({"count": 1, "value": [TASK_GROUP]})
                elif path.endswith("/acme/_apis/distributedtask/tasks"):
                    self.answer({"value": TASKS})
                else:
                    self.answer({"message": "no such path " + path}, 404)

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


def names(steps: list) -> list:
    return [step.get("name") or step.get("displayName") for step in steps]


class AdoSteps(HarnessTestCase):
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
        return done.stdout

    def refused(self, *arguments: str) -> str:
        done = self.ado(*arguments)
        self.assertNotEqual(done.returncode, 0, done.stdout)
        self.assertEqual(self.fake.sent, [], "nothing written when refused")
        return done.stderr

    def put(self) -> tuple:
        (method, path, query, body), = self.fake.sent
        return path, query, body

    def test_a_copy_of_a_step_goes_after_the_step_named_and_nothing_else_changes(self) -> None:
        out = self.ok("step-add", "--def", "orders-release", "--stage", "IST", "--after", "Run load sql", "--like", "Run load sql", "--name", "Run customers sql",
                      "--input", "arguments=--sql sql/load_customers.sql")
        path, query, body = self.put()
        self.assertTrue(path.endswith("/release/definitions"), path)
        self.assertEqual(query["api-version"], "7.1")
        self.assertEqual(body["revision"], 14, "written back with the revision it was read with")
        steps = body["environments"][1]["deployPhases"][0]["workflowTasks"]
        self.assertEqual(names(steps), ["Run load sql", "Run customers sql"])
        new = steps[1]
        self.assertEqual((new["taskId"], new["version"], new["refName"]), ("py-1", "0.*", ""))
        self.assertEqual(new["inputs"], dict(RUN_LOAD["inputs"], arguments="--sql sql/load_customers.sql"))
        expected = copy.deepcopy(DEFINITION)
        expected["environments"][1]["deployPhases"][0]["workflowTasks"].insert(1, new)
        self.assertEqual(body, expected, "only the one step is new")
        self.assertIn("IST / Agent job of release definition 7 (orders-release): put in the step Run customers sql (a copy of Run load sql; inputs arguments=--sql sql/load_customers.sql)", out)
        self.assertIn("  #2 Run customers sql   <- this one", out)
        self.assertIn("Every release created from now on has these steps", out)

    def test_a_step_to_copy_may_come_from_another_stage_and_the_place_may_be_first_last_or_before(self) -> None:
        self.ok("step-add", "--def", "7", "--stage", "IST", "--first", "--like", "Download artifacts", "--name", "Get files")
        self.assertEqual(names(self.put()[2]["environments"][1]["deployPhases"][0]["workflowTasks"]), ["Get files", "Run load sql"])
        del self.fake.sent[:]
        self.ok("step-add", "--def", "7", "--stage", "DEV", "--before", "#3", "--like", "#2", "--name", "Run x", "--disabled")
        steps = self.put()[2]["environments"][0]["deployPhases"][0]["workflowTasks"]
        self.assertEqual(names(steps)[:4], ["Download artifacts", "Run load sql", "Run x", "Deploy database"])
        self.assertFalse(steps[2]["enabled"])
        del self.fake.sent[:]
        self.ok("step-add", "--def", "7", "--stage", "IST", "--last", "--task", "PowerShell")
        self.assertEqual(names(self.put()[2]["environments"][1]["deployPhases"][0]["workflowTasks"]), ["Run load sql", "PowerShell"])

    def test_a_task_by_name_takes_the_newest_version_and_its_inputs(self) -> None:
        out = self.ok("step-add", "--def", "7", "--stage", "IST", "--after", "Run load sql", "--task", "pythonscript", "--name", "Run customers sql",
                      "--input", "scriptPath=$(System.DefaultWorkingDirectory)/_framework/run.py", "--input", "arguments=--sql c.sql")
        new = self.put()[2]["environments"][1]["deployPhases"][0]["workflowTasks"][1]
        self.assertEqual((new["taskId"], new["version"], new["definitionType"], new["enabled"]), ("py-1", "0.*", "task", True))
        self.assertEqual(new["inputs"], {"scriptSource": "filePath", "scriptPath": "$(System.DefaultWorkingDirectory)/_framework/run.py", "arguments": "--sql c.sql"}, "0.225's inputs, not 0.200's")
        self.assertIn("the task PythonScript@0", out)
        del self.fake.sent[:]
        self.ok("step-add", "--def", "7", "--stage", "IST", "--last", "--task", "PowerShell@1", "--name", "Old ps")
        self.assertEqual(self.put()[2]["environments"][1]["deployPhases"][0]["workflowTasks"][1]["version"], "1.*")
        del self.fake.sent[:]
        for words, said in ((["--task", "PowerShell@5"], "its versions: 1, 2"), (["--task", "Nope"], "no task Nope"), (["--task", "SqlRun"], "2 tasks are named SqlRun"),
                            (["--task", "PowerShell@x"], "the major version, a number"), (["--task", "PowerShell", "--input", "nope=1"], "its inputs: arguments, filePath, script, targetType")):
            self.assertIn(said, self.refused("step-add", "--def", "7", "--stage", "IST", "--last", *words), words)

    def test_step_add_refuses_what_it_cannot_place(self) -> None:
        cases = ((["--stage", "PROD", "--last", "--like", "#1", "--name", "x"], "its stages: DEV, IST, QAT"),
                 (["--last", "--like", "#1", "--name", "x"], "say which stage"),
                 (["--stage", "QAT", "--last", "--task", "PowerShell"], "QAT has 2 jobs: say which with --job; its jobs: Prepare, Deploy"),
                 (["--stage", "QAT", "--job", "Nope", "--last", "--task", "PowerShell"], "its jobs: Prepare, Deploy"),
                 (["--stage", "DEV", "--after", "Check counts", "--task", "PowerShell", "--name", "y"], "2 steps of DEV / Agent job of release definition 7 (orders-release) are named Check counts: say which with #N"),
                 (["--stage", "DEV", "--after", "#9", "--task", "PowerShell", "--name", "y"], "has 5 steps, no #9"),
                 (["--stage", "DEV", "--after", "Nope", "--task", "PowerShell", "--name", "y"], "its steps: #1 Download artifacts, #2 Run load sql, #3 Deploy database (task group)"),
                 (["--stage", "DEV", "--last", "--like", "Run load sql"], "give the new step a name with --name"),
                 (["--stage", "DEV", "--last", "--like", "Run load sql", "--name", "download ARTIFACTS"], "has a step named download ARTIFACTS already"),
                 (["--stage", "DEV", "--last", "--like", "Run load sql", "--name", "z", "--input", "nope=1"], "the step Run load sql has no input nope; its inputs: arguments, scriptPath, scriptSource, workingDirectory"),
                 (["--stage", "DEV", "--after", "Run smoke SQL", "--task", "PowerShell", "--name", "y"], 'Run smoke SQL is a step of task group deploy-dacpac-group (the step Deploy database of DEV / Agent job of release definition 7 (orders-release)): change it with --taskgroup "deploy-dacpac-group"'))
        for words, said in cases:
            self.assertIn(said, self.refused("step-add", "--def", "7", *words), words)
        self.assertNotEqual(self.ado("step-add", "--def", "7", "--release", "52", "--stage", "IST", "--last", "--task", "PowerShell").returncode, 0, "one target only")
        self.assertNotEqual(self.ado("step-add", "--def", "7", "--stage", "IST", "--last", "--first", "--task", "PowerShell").returncode, 0, "one place only")

    def test_step_set_changes_inputs_name_and_turns_a_step_on_or_off(self) -> None:
        out = self.ok("step-set", "--def", "7", "--stage", "dev", "--step", "run load SQL", "--input", "ARGUMENTS=--sql sql/load_orders_v2.sql")
        steps = self.put()[2]["environments"][0]["deployPhases"][0]["workflowTasks"]
        self.assertEqual(steps[1]["inputs"]["arguments"], "--sql sql/load_orders_v2.sql", "the input keeps the name the step has")
        self.assertIn("the step Run load sql: inputs arguments=--sql sql/load_orders_v2.sql", out)
        del self.fake.sent[:]
        self.ok("step-set", "--def", "7", "--stage", "DEV", "--step", "#5", "--enable", "--name", "Check counts old")
        steps = self.put()[2]["environments"][0]["deployPhases"][0]["workflowTasks"]
        self.assertEqual((steps[4]["name"], steps[4]["enabled"]), ("Check counts old", True))
        self.assertEqual(steps[3]["name"], "Check counts")
        del self.fake.sent[:]
        self.ok("step-set", "--def", "7", "--stage", "DEV", "--step", "Deploy database", "--disable", "--input", "server=other")
        step = self.put()[2]["environments"][0]["deployPhases"][0]["workflowTasks"][2]
        self.assertEqual((step["enabled"], step["inputs"]), (False, {"server": "other"}), "a task group step of a job: its own inputs and switch")
        del self.fake.sent[:]
        for words, said in ((["--step", "Run load sql"], "say what to change"), (["--step", "Run load sql", "--input", "nope=1"], "its inputs: arguments, scriptPath"),
                            (["--step", "Run load sql", "--name", "Check counts"], "has a step named Check counts already"), (["--step", "Run smoke SQL", "--disable"], "--taskgroup")):
            self.assertIn(said, self.refused("step-set", "--def", "7", "--stage", "DEV", *words), words)

    def test_one_release_changes_only_a_stage_not_deployed(self) -> None:
        out = self.ok("step-add", "--release", "52", "--stage", "IST", "--after", "Run load sql", "--like", "Run load sql", "--name", "Run fix sql", "--input", "arguments=--sql fix.sql")
        path, query, body = self.put()
        self.assertTrue(path.endswith("/release/releases/52"), path)
        self.assertEqual(names(body["environments"][1]["deployPhasesSnapshot"][0]["workflowTasks"]), ["Run load sql", "Run fix sql"])
        self.assertEqual(names(body["environments"][0]["deployPhasesSnapshot"][0]["workflowTasks"]), ["Run load sql"])
        self.assertIn("Only this release changes", out)
        del self.fake.sent[:]
        self.assertIn("was deployed already (succeeded)", self.refused("step-set", "--release", "52", "--stage", "DEV", "--step", "#1", "--disable"))
        self.assertIn("is inProgress", self.refused("step-set", "--release", "52", "--stage", "QAT", "--step", "#1", "--disable"))
        self.assertIn("--release takes a release's id", self.refused("step-set", "--release", "Release-52", "--stage", "IST", "--step", "#1", "--disable"))

    def test_a_task_group_is_changed_whole_and_its_users_are_named(self) -> None:
        out = self.ok("step-add", "--taskgroup", "Deploy-Dacpac-Group", "--after", "Run smoke SQL", "--like", "Run smoke SQL", "--name", "Run extra SQL", "--input", "arguments=--sql extra.sql")
        path, query, body = self.put()
        self.assertTrue(path.endswith("/distributedtask/taskgroups/tg-9"), path)
        self.assertEqual(query["api-version"], "7.1")
        self.assertEqual(body["revision"], 3)
        self.assertEqual(names(body["tasks"]), ["Publish dacpac", "Run smoke SQL", "Run extra SQL"])
        self.assertEqual(body["tasks"][2]["task"], {"id": "py-1", "versionSpec": "0.*", "definitionType": "task"})
        self.assertNotIn("refName", body["tasks"][2])
        self.assertIn("used by release definitions: orders-release (DEV); billing-release (PROD)", out)
        del self.fake.sent[:]
        self.ok("step-add", "--taskgroup", "tg-9", "--first", "--task", "PowerShell@2", "--name", "Say hello", "--input", "targetType=inline", "--input", "script=echo hi")
        new = self.put()[2]["tasks"][0]
        self.assertEqual((new["displayName"], new["task"]["versionSpec"], new["inputs"]["script"]), ("Say hello", "2.*", "echo hi"))
        del self.fake.sent[:]
        self.ok("step-set", "--taskgroup", "deploy-dacpac-group", "--step", "Publish dacpac", "--disable")
        self.assertFalse(self.put()[2]["tasks"][0]["enabled"])
        del self.fake.sent[:]
        self.assertIn("a task group has no stages", self.refused("step-set", "--taskgroup", "tg-9", "--stage", "DEV", "--step", "#1", "--disable"))
        self.assertIn("no task group nope; the task groups: deploy-dacpac-group, smoke-group", self.refused("step-set", "--taskgroup", "nope", "--step", "#1", "--disable"))

    def test_who_uses_a_task_group_is_never_none_on_a_list_without_steps(self) -> None:
        self.assertIn("used by release definitions: orders-release (DEV); billing-release (PROD) (of 2 release definitions)", self.ok("step-set", "--taskgroup", "tg-9", "--step", "#1", "--disable", "--check"))
        LIST_WITHOUT_STEPS.append(1)
        self.addCleanup(LIST_WITHOUT_STEPS.clear)
        out = self.ok("step-set", "--taskgroup", "tg-9", "--step", "#1", "--disable", "--check")
        self.assertIn("the list of 2 release definitions came without their steps, so who uses it is not known", out)
        self.assertNotIn("no release definition uses it", out)

    def test_check_says_what_would_change_and_writes_nothing(self) -> None:
        out = self.ok("step-add", "--taskgroup", "tg-9", "--last", "--like", "#2", "--name", "Run extra SQL", "--check")
        self.assertEqual(self.fake.sent, [])
        self.assertTrue(out.startswith("check only, nothing written: task group deploy-dacpac-group: put in the step Run extra SQL"), out)
        self.assertIn("would be:", out)
        self.assertIn("used by release definitions: orders-release (DEV); billing-release (PROD)", out)
        self.ok("step-set", "--def", "7", "--stage", "DEV", "--step", "#1", "--disable", "--check")
        self.assertEqual(self.fake.sent, [])
        said = self.refused("step-add", "--def", "7", "--stage", "IST", "--last", "--task", "PowerShell", "--input", "script=echo --check")
        self.assertIn("the word --check stands inside a value", said, "the gate reads this line as a check (no quotes): it must not write")

    def test_help_lists_the_step_commands_under_releases(self) -> None:
        base = {key: value for key, value in os.environ.items() if not key.startswith(("HARNESS_CONNECTION_", "ADO_"))}
        done = subprocess.run([sys.executable, str(self.program), "help", "releases"], capture_output=True, text=True, check=False, env={**base, "HARNESS_ROOT": str(self.root)})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("ado step-add", done.stdout)
        self.assertIn("ado step-set", done.stdout)
        self.assertIn("--taskgroup TASKGROUP", done.stdout)


class AdoStepsGate(TaskCase):
    def setUp(self) -> None:
        super().setUp()
        use_packs(self.root, "ado")
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {"ado": {"type": "azure-devops", "env": "none", "org": "acme", "project": "demo"}}}), encoding="utf-8")

    def term(self, command: str):
        from support import pre_tool

        data = pre_tool("sess-main", "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        return self.hook(data)

    def test_a_change_is_held_and_a_check_runs(self) -> None:
        self.new()
        for line in ("ado step-add --def orders-release --stage IST --after 'Run load sql' --like 'Run load sql' --name 'Run x' --check",
                     "ado step-set --taskgroup deploy-dacpac-group --step '#1' --disable --check", "ado help releases"):
            self.assertEqual(self.term(line), {}, line)
        self.assertEqual(approvals.pending(self.root, 50, file=approvals.ACTIONS), [])
        for line in ("ado step-add --def orders-release --stage IST --after 'Run load sql' --like 'Run load sql' --name 'Run x' --input 'arguments=--sql x.sql'",
                     "ado step-add --def 7 --stage IST --last --task PowerShell --input script=a\\ --check",
                     "ado step-set --release 52 --stage IST --step '#1' --disable",
                     "ado step-set --taskgroup deploy-dacpac-group --step '#1' --input arguments=x"):
            before = len(approvals.pending(self.root, 50, file=approvals.ACTIONS))
            self.assertEqual(self.term(line)["permissionDecision"], "deny", line)
            now = approvals.pending(self.root, 50, file=approvals.ACTIONS)
            self.assertEqual(len(now), before + 1, line)
            self.assertEqual(now[-1]["verb"], "write", line)

    def test_the_card_says_what_changes_where_and_how_far(self) -> None:
        from unittest import mock

        from core import messages
        from modules.task import cmdview
        from support import REPO

        patcher = mock.patch.dict(os.environ, {messages.ENVIRONMENT: "en"})
        patcher.start()
        messages.reset()
        self.addCleanup(messages.reset)
        self.addCleanup(patcher.stop)
        kind = json.loads((REPO / ".harness/toolpacks/ado/types/azure-devops.json").read_text(encoding="utf-8"))
        args = lambda line: cmdview.args_of(line, ["ado"])  # noqa: E731
        line = "ado step-add --def 'orders release' --stage IST --after 'Run load sql' --like 'Run load sql' --name 'Run x' --input 'arguments=--sql x.sql' --input workingDirectory=sql"
        self.assertEqual(cmdview.say_of(args(line), kind["say"]), "Add a step to IST of release definition orders release")
        self.assertEqual(cmdview.note_of(args(line), kind["say"]), "Every release created from now on has the changed steps; releases already created do not")
        facts = cmdview.facts(line, kind["show"])
        self.assertEqual((facts["def"], facts["stage"], facts["after"], facts["like"], facts["name"], facts["input"]),
                         ("orders release", "IST", "Run load sql", "Run load sql", "Run x", "arguments=--sql x.sql, workingDirectory=sql"))
        line = "ado step-set --release 52 --stage IST --step 'Run load sql' --disable"
        self.assertEqual(cmdview.say_of(args(line), kind["say"]), "Change a step of IST of release 52")
        self.assertEqual(cmdview.note_of(args(line), kind["say"]), "Only this release changes; its definition does not")
        facts = cmdview.facts(line, kind["show"])
        self.assertEqual((facts["release"], facts["step"], facts["switch"]), ("52", "Run load sql", "disable"))
        line = "ado step-add --taskgroup deploy-dacpac-group --first --task PowerShell@2"
        self.assertEqual(cmdview.say_of(args(line), kind["say"]), "Add a step to task group deploy-dacpac-group")
        self.assertIn("Every pipeline that uses this task group changes", cmdview.note_of(args(line), kind["say"]))
        self.assertEqual((cmdview.facts(line, kind["show"])["task"], cmdview.facts(line, kind["show"])["switch"]), ("PowerShell@2", "first"))
        self.assertEqual(cmdview.facts("ado release-set 52 --env IST --var A=1", kind["show"])["release"], "52", "release-set keeps its fact")
        self.assertEqual(cmdview.facts("ado retry 1201 --stage IST", kind["show"])["stage"], "IST", "retry keeps its fact")


if __name__ == "__main__":
    unittest.main()
