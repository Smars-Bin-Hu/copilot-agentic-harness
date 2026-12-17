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

from core import approvals, writepass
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


BUILD = {"id": 41, "name": "orders-build", "revision": 9, "path": "\\Data", "repository": {"id": "r-orders", "name": "orders", "defaultBranch": "refs/heads/main"},
         "variables": {"FeedKey": {"value": None, "isSecret": True}}, "process": {"type": 1, "phases": [
             {"name": "Build", "refName": "Job_1", "condition": "succeeded()", "steps": [
                 {"displayName": "Restore", "refName": "", "enabled": True, "condition": "succeeded()", "task": {"id": "cmd-1", "versionSpec": "2.*", "definitionType": "task"}, "inputs": {"script": "nuget restore"}},
                 {"displayName": "Set version", "refName": "ver", "enabled": True, "condition": "succeeded()", "task": {"id": "ps-2", "versionSpec": "2.*", "definitionType": "task"},
                  "inputs": {"targetType": "inline", "script": "$v = 1\nWrite-Host $v", "apiToken": "typed-in"}, "environment": {"MODE": "fast"}},
                 {"displayName": "Pack", "refName": "", "enabled": False, "condition": "succeeded()", "task": {"id": "cmd-1", "versionSpec": "2.*", "definitionType": "task"}, "inputs": {"script": "pack $(ver.number)"}},
                 {"displayName": "Deploy group", "refName": "", "enabled": True, "task": {"id": "tg-9", "versionSpec": "1.*", "definitionType": "metaTask"}, "inputs": {}}]},
             {"name": "Publish", "refName": "Job_2", "steps": None}]}}
YAML_BUILD = {"id": 42, "name": "orders-ci", "revision": 2, "repository": {"id": "r-orders", "name": "orders", "defaultBranch": "refs/heads/main"}, "process": {"type": 2, "yamlFilename": "/pipelines/orders-ci.yml"}}
SERVER_YAML = "steps:\n- script: echo hi\n"


class Server:
    def __init__(self) -> None:
        import http.server

        self.sent: list = []
        sent = self.sent
        self.posted: list = []
        posted = self.posted

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_PUT(self) -> None:  # noqa: N802 - the name the server calls
                size = int(self.headers.get("Content-Length") or 0)
                part = urlsplit(self.path)
                body = json.loads(self.rfile.read(size) or b"{}")
                sent.append(("PUT", part.path, {key: values[0] for key, values in parse_qs(part.query).items()}, body))
                self.answer(body)

            def do_POST(self) -> None:  # noqa: N802 - Pipelines - Preview: the file given, or the one on the server, "expanded"
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                posted.append((urlsplit(self.path).path, body))
                text = body.get("yamlOverride", SERVER_YAML)
                if "broken" in text:
                    self.answer({"message": "/pipelines/orders-ci.yml (Line: 3, Col: 1): Unexpected value 'broken'" + " x" * 400 + " END"}, 400)
                else:
                    self.answer({"finalYaml": "# expanded\n" + text})

            def do_GET(self) -> None:  # noqa: N802
                part = urlsplit(self.path)
                path, query = part.path, {key: values[0] for key, values in parse_qs(part.query).items()}
                if path.endswith("/release/definitions") and query.get("$expand") == "environments":
                    rows = [DEFINITION, OTHER_DEFINITION]
                    self.answer({"value": [dict(row, environments=[{"name": env["name"]} for env in row["environments"]]) for row in rows] if LIST_WITHOUT_STEPS else rows})
                elif path.endswith("/build/definitions"):
                    rows = [BUILD, YAML_BUILD]
                    if query.get("name"):
                        rows = [row for row in rows if row["name"] == query["name"]] + ([{"id": 51, "name": "twin", "path": "\\A"}, {"id": 52, "name": "twin", "path": "\\B"}] if query["name"] == "twin" else [])
                    self.answer({"value": [{key: value for key, value in row.items() if key != "process" or query.get("includeAllProperties") and not LIST_WITHOUT_STEPS} for row in rows]})
                elif path.endswith("/build/definitions/41"):
                    self.answer(BUILD)
                elif path.endswith("/build/definitions/42"):
                    self.answer(YAML_BUILD)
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
        writepass.leave(self.root, "ado", ["--conn", "t1", *arguments], "approved")  # what the gate leaves when it lets the write through: these tests are about the program after it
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
        self.assertIn("could not be read whole", self.refused("step-add", "--taskgroup", "smoke-group", "--last", "--task", "PowerShell"), "never written back from the row of the list")
        self.assertIn("a task group has no stages", self.refused("step-set", "--taskgroup", "tg-9", "--stage", "DEV", "--step", "#1", "--disable"))
        self.assertIn("no task group nope; the task groups: deploy-dacpac-group, smoke-group", self.refused("step-set", "--taskgroup", "nope", "--step", "#1", "--disable"))

    def test_a_step_moves_inside_its_job_and_nothing_else_changes(self) -> None:
        for words, order, said in ((["--step", "#1", "--after", "Deploy database"], [1, 2, 0, 3, 4], "moved from #1 to #3"), (["--step", "#4", "--first"], [3, 0, 1, 2, 4], "moved from #4 to #1"),
                                   (["--step", "Run load sql", "--last"], [0, 2, 3, 4, 1], "moved from #2 to #5"), (["--step", "#5", "--before", "#2"], [0, 4, 1, 2, 3], "moved from #5 to #2")):
            out = self.ok("step-move", "--def", "7", "--stage", "DEV", *words)
            expected = copy.deepcopy(DEFINITION)
            tasks = expected["environments"][0]["deployPhases"][0]["workflowTasks"]
            expected["environments"][0]["deployPhases"][0]["workflowTasks"] = [tasks[index] for index in order]
            self.assertEqual(self.put()[2], expected, words)
            self.assertIn(said, out)
            del self.fake.sent[:]
        for words in (["--step", "#2", "--after", "#1"], ["--step", "#2", "--before", "#3"], ["--step", "#1", "--first"], ["--step", "#5", "--last"], ["--step", "#2", "--after", "#2"]):
            self.assertIn("is at that place already", self.refused("step-move", "--def", "7", "--stage", "DEV", *words), words)
        self.ok("step-move", "--def", "7", "--stage", "DEV", "--step", "#1", "--last", "--check")
        self.assertEqual(self.fake.sent, [], "a check writes nothing")

    def test_a_step_is_taken_out_and_shown_whole(self) -> None:
        out = self.ok("step-remove", "--def", "7", "--stage", "DEV", "--step", "#5")
        expected = copy.deepcopy(DEFINITION)
        del expected["environments"][0]["deployPhases"][0]["workflowTasks"][4]
        self.assertEqual(self.put()[2], expected, "only that step is gone, not the other one of its name")
        for text in ("the step Check counts taken out", "the step taken out, whole (#5):", "  Check counts  (disabled)", "    script = echo old", "History tab"):
            self.assertIn(text, out)
        del self.fake.sent[:]
        self.assertIn("the job has none now", self.ok("step-remove", "--release", "52", "--stage", "IST", "--step", "Run load sql"))
        self.assertEqual(self.put()[2]["environments"][1]["deployPhasesSnapshot"][0]["workflowTasks"], [])
        del self.fake.sent[:]
        out = self.ok("step-remove", "--taskgroup", "tg-9", "--step", "Publish dacpac")
        self.assertEqual(names(self.put()[2]["tasks"]), ["Run smoke SQL"])
        for text in ("used by release definitions: orders-release (DEV)", "used by classic build pipelines: orders-build", "Nothing here puts it back"):
            self.assertIn(text, out)
        del self.fake.sent[:]
        out = self.ok("step-remove", "--def", "7", "--stage", "DEV", "--step", "#1", "--check")
        self.assertTrue(out.startswith("check only, nothing written: "), out)
        self.assertIn("    path = $(System.DefaultWorkingDirectory)", out)
        self.assertEqual(self.fake.sent, [])
        self.assertIn("2 steps of", self.refused("step-remove", "--def", "7", "--stage", "DEV", "--step", "Check counts"))
        self.assertIn("is inProgress", self.refused("step-remove", "--release", "52", "--stage", "QAT", "--step", "#1"))
        self.assertIn("--taskgroup", self.refused("step-remove", "--def", "7", "--stage", "DEV", "--step", "Run smoke SQL"))

    def test_a_classic_build_pipeline_takes_every_step_command(self) -> None:
        def after(change) -> dict:
            body = copy.deepcopy(BUILD)
            change(body["process"]["phases"][0]["steps"])
            return body

        self.ok("step-set", "--build", "orders-build", "--job", "Build", "--step", "Restore", "--input", "script=nuget restore -x", "--disable")
        path, query, body = self.put()
        self.assertTrue(path.endswith("/demo/_apis/build/definitions/41"), path)
        self.assertEqual((query["api-version"], body["revision"]), ("7.1", 9))
        self.assertEqual(body, after(lambda steps: steps[0].update(enabled=False, inputs={"script": "nuget restore -x"})))
        del self.fake.sent[:]
        out = self.ok("step-move", "--build", "41", "--job", "build", "--step", "Set version", "--after", "Pack")
        self.assertEqual(self.put()[2], after(lambda steps: steps.insert(2, steps.pop(1))))
        self.assertIn("look: Pack reads an output of Set version and now runs before it", out)
        self.assertIn("Every run of this pipeline queued from now on", out)
        del self.fake.sent[:]
        self.assertIn("look: Pack reads an output of Set version and now runs before it", self.ok("step-move", "--build", "41", "--job", "1", "--step", "Pack", "--first", "--check"))
        out = self.ok("step-remove", "--build", "41", "--job", "Build", "--step", "#2")
        self.assertEqual(self.put()[2], after(lambda steps: steps.pop(1)))
        for text in ("      | Write-Host $v", "    env MODE = fast", "    refName = ver", "apiToken = (not shown", "look: Pack reads an output of Set version, which is gone with it"):
            self.assertIn(text, out)
        self.assertNotIn("typed-in", out)
        del self.fake.sent[:]
        self.ok("step-add", "--build", "41", "--job", "Publish", "--first", "--like", "Set version", "--name", "Set again")
        new = self.put()[2]["process"]["phases"][1]["steps"]
        self.assertEqual((names(new), new[0]["refName"], new[0]["task"]["id"]), (["Set again"], "", "ps-2"), "a job that had no steps, a step of the other job")
        del self.fake.sent[:]
        self.ok("step-add", "--build", "41", "--job", "Build", "--last", "--task", "PowerShell@2", "--name", "Say hi", "--input", "script=echo hi")
        new = self.put()[2]["process"]["phases"][0]["steps"][4]
        self.assertEqual((new["displayName"], new["task"]), ("Say hi", {"id": "ps-2", "versionSpec": "2.*", "definitionType": "task"}))
        self.assertNotIn("taskId", new)
        del self.fake.sent[:]
        for words, said in ((["--build", "41", "--step", "#1"], "has 2 jobs: say which with --job; its jobs: Build, Publish"), (["--build", "41", "--stage", "DEV", "--step", "#1"], "has no stages"),
                            (["--build", "orders-ci", "--step", "#1"], "is a YAML pipeline: its steps are in /pipelines/orders-ci.yml of the repository orders (default branch main)"),
                            (["--build", "twin", "--step", "#1"], "2 pipelines are named twin: 51 in \\A; 52 in \\B. Give the id"), (["--build", "nope", "--step", "#1"], "no pipeline named nope")):
            self.assertIn(said, self.refused("step-remove", *words), words)

    def test_the_steps_of_a_classic_build_are_read(self) -> None:
        out = self.ok("pipeline", "41", "--steps")
        for text in ("build pipeline 41  orders-build  revision 9  (classic)", "  #1 Restore", "  #3 Pack  (off)", "  #4 Deploy group  (task group deploy-dacpac-group)", "      #4.1 Publish dacpac", "Publish\n  -"):
            self.assertIn(text, out)
        one = self.ok("pipeline", "orders-build", "--step", "#2", "--job", "Build")
        self.assertIn("    | Write-Host $v", one)
        self.assertNotIn("typed-in", one + self.ok("--json", "pipeline", "41", "--steps"))
        self.assertIn("is a YAML pipeline", self.refused("pipeline", "42", "--steps"))

    def test_a_yaml_file_is_checked_without_a_run(self) -> None:
        file = self.root / "DEV" / "orders" / "pipelines" / "orders-ci.yml"
        file.parent.mkdir(parents=True)
        file.write_text("steps:\n- script: echo hi\n- template: steps/load.yml\n- template: x.yml@shared\n# - template: old.yml\n", encoding="utf-8")
        out = self.ok("yaml-check", "orders-ci", "--file", str(file), "--param", "env=ist")
        (path, first), (_path, second) = self.fake.posted
        self.assertTrue(path.endswith("/demo/_apis/pipelines/42/preview"), path)
        self.assertEqual(first, {"previewRun": True, "resources": {"repositories": {"self": {"refName": "refs/heads/main"}}}, "templateParameters": {"env": "ist"}, "yamlOverride": file.read_text(encoding="utf-8")})
        self.assertEqual((second["previewRun"], "yamlOverride" in second), (True, False))
        for text in ("valid: Azure DevOps expands pipelines/orders-ci.yml", "no run was made", "read from the server, not from this computer (main; one with @ from its own repository): steps/load.yml, x.yml@shared. A change", "+- template: steps/load.yml"):
            self.assertIn(text, out)
        file.write_text(SERVER_YAML, encoding="utf-8")
        self.assertIn("nothing in what Azure DevOps expands has changed", self.ok("yaml-check", "42", "--file", str(file), "--branch", "feature/x"))
        self.assertEqual(self.fake.posted[-1][1]["resources"]["repositories"]["self"]["refName"], "refs/heads/feature/x")
        del self.fake.posted[:]
        self.assertIn("as it is on feature/x of pipeline 42", self.ok("yaml-check", "42", "--branch", "feature/x"))
        self.assertEqual([(body["resources"]["repositories"]["self"]["refName"], "yamlOverride" in body, body["previewRun"]) for _path, body in self.fake.posted], [("refs/heads/feature/x", False, True), ("refs/heads/main", False, True)])
        self.assertIn("say what to check", self.refused("yaml-check", "42"))
        file.write_text("steps:\nbroken\n", encoding="utf-8")
        said = self.refused("yaml-check", "42", "--file", str(file))
        self.assertIn("(Line: 3, Col: 1): Unexpected value 'broken'", said)
        self.assertIn("END", said, "the fault is not cut")
        file.write_bytes("steps:".encode("utf-16"))
        self.assertIn("is not UTF-8 text", self.refused("yaml-check", "42", "--file", str(file)))
        file.write_text("steps:\n- script: 'echo template: no'\n  - template: ${{ parameters.t }}.yml  # x\n", encoding="utf-8")
        self.assertIn("own repository): ${{ parameters.t }}.yml. A change", self.ok("yaml-check", "42", "--file", str(file)))
        count = len(self.fake.posted)
        other = file.with_name("other.yml")
        other.write_text("x", encoding="utf-8")
        self.assertIn("is not the YAML file of pipeline orders-ci: that is pipelines/orders-ci.yml", self.refused("yaml-check", "42", "--file", str(other)))
        self.assertIn("is not a YAML pipeline", self.refused("yaml-check", "41", "--file", str(file)))
        self.assertEqual(len(self.fake.posted), count, "nothing of another file is sent")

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
                     "ado step-set --taskgroup deploy-dacpac-group --step '#1' --disable --check", "ado help releases",
                     "ado step-remove --build orders-build --step '#1' --check", "ado var-set --def 7 --stage IST --var A=1 --check", "ado step-move --def 7 --stage IST --step '#1' --last --check",
                     "ado pipeline 41 --steps", "ado yaml-check orders-ci --file DEV/orders/pipelines/orders-ci.yml"):
            self.assertEqual(self.term(line), {}, line)
        self.assertEqual(approvals.pending(self.root, 50, file=approvals.ACTIONS), [])
        for line in ("ado step-add --def orders-release --stage IST --after 'Run load sql' --like 'Run load sql' --name 'Run x' --input 'arguments=--sql x.sql'",
                     "ado step-add --def 7 --stage IST --last --task PowerShell --input script=a\\ --check",
                     "ado step-set --release 52 --stage IST --step '#1' --disable",
                     "ado var-set --def 7 --stage IST --var A=1", "ado step-remove --build orders-build --step '#1'", "ado step-move --def 7 --stage IST --step '#1' --last", "ado step-remove --def 7 --stage IST --step '#1' # --check",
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
        self.assertEqual(cmdview.say_of(args(line), kind["say"]), "Add the step Run x to IST of release definition orders release")
        self.assertEqual(cmdview.note_of(args(line), kind["say"]), "Every release created from now on has the changed steps; releases already created do not")
        facts = cmdview.facts(line, kind["show"])
        self.assertEqual((facts["def"], facts["stage"], facts["after"], facts["like"], facts["name"], facts["input"]),
                         ("orders release", "IST", "Run load sql", "Run load sql", "Run x", "arguments=--sql x.sql, workingDirectory=sql"))
        line = "ado step-set --release 52 --stage IST --step 'Run load sql' --disable"
        self.assertEqual(cmdview.say_of(args(line), kind["say"]), "Switch off the step Run load sql of IST of release 52")
        self.assertEqual(cmdview.note_of(args(line), kind["say"]), "Only this release changes; its definition does not")
        facts = cmdview.facts(line, kind["show"])
        self.assertEqual((facts["release"], facts["step"], facts["switch"]), ("52", "Run load sql", "disable"))
        line = "ado step-add --taskgroup deploy-dacpac-group --first --task PowerShell@2"
        self.assertEqual(cmdview.say_of(args(line), kind["say"]), "Add a step to task group deploy-dacpac-group")
        self.assertIn("Every pipeline that uses this task group changes", cmdview.note_of(args(line), kind["say"]))
        self.assertEqual((cmdview.facts(line, kind["show"])["task"], cmdview.facts(line, kind["show"])["switch"]), ("PowerShell@2", "first"))
        for line, said in (("ado step-remove --def 7 --stage IST --step 'Run load sql'", "Delete the step Run load sql from IST of release definition 7"), ("ado step-remove --release 52 --stage IST --step '#1'", "Delete the step #1 from IST of release 52"),
                           ("ado step-remove --build orders-build --step Pack", "Delete the step Pack from build pipeline orders-build"), ("ado step-move --taskgroup tg --step Pack --first", "Move the step Pack in task group tg"),
                           ("ado step-set --build 41 --step Pack --disable", "Switch off the step Pack of build pipeline 41"),
                           ("ado step-set --def orders-release --stage IST --step 'Run load' --enable", "Switch on the step Run load of IST of release definition orders-release"),
                           ("ado --conn ado step-set --release 52 --stage IST --step Load --disable 2>&1", "Switch off the step Load of IST of release 52"),
                           ("ado step-set --def 7 --stage IST --step Load --disable --input 'arguments=-x'", "Change the step Load of IST of release definition 7"),
                           ("ado step-set --def 7 --stage IST --step Load --input 'arguments=--disable'", "Change the step Load of IST of release definition 7"),
                           ("ado step-set --build 41 --step Restore --input 'script=cmake --def X --stage Y --taskgroup T'", "Change the step Restore of build pipeline 41"),
                           ("ado step-remove --taskgroup tg-9 --step 'cmake --build .'", "Delete the step cmake --build . from task group tg-9"), ("ado step-remove --step Pack --build=41", "Delete the step Pack from build pipeline 41")):
            self.assertEqual(cmdview.say_of(args(line), kind["say"]), said)
        for name in ("Publish pipeline artifact", "Run release 9", "Run item 123", "why 5 --taskgroup x"):
            facts = cmdview.facts(f"ado step-remove --build orders-build --step '{name}'", kind["show"])
            self.assertEqual((facts["build"], facts["step"], set(facts) & {"pipeline", "release", "item", "run", "taskgroup"}), ("orders-build", name, set()))
        self.assertEqual(cmdview.facts("ado queue orders-ci --branch main", kind["show"])["pipeline"], "orders-ci")
        line = "ado var-set --def orders-release --stage IST --var SqlServer=sql-ist-01 --new Batch=5"
        self.assertEqual(cmdview.say_of(args(line), kind["say"]), "Change variables of IST of release definition orders-release")
        facts = cmdview.facts(line, kind["show"])
        self.assertEqual((facts["def"], facts["stage"], facts["var"], facts["new"]), ("orders-release", "IST", "SqlServer=sql-ist-01", "Batch=5"))
        facts = cmdview.facts("ado stage-add --def 7 --like DEV --name QAT --after IST --start manual --var SqlServer=sql-qat-01", kind["show"])
        self.assertEqual((facts["def"], facts["like"], facts["name"], facts["after"], facts["start"], facts["var"]), ("7", "DEV", "QAT", "IST", "manual", "SqlServer=sql-qat-01"))
        facts = cmdview.facts("ado step-move --build orders-build --job Build --step Pack --after 'Set version'", kind["show"])
        self.assertEqual((facts["build"], facts["job"], facts["step"], facts["after"]), ("orders-build", "Build", "Pack", "Set version"))
        self.assertEqual(cmdview.facts("ado release-set 52 --env IST --var A=1", kind["show"])["release"], "52", "release-set keeps its fact")
        self.assertEqual(cmdview.facts("ado retry 1201 --stage IST", kind["show"])["stage"], "IST", "retry keeps its fact")


if __name__ == "__main__":
    unittest.main()
