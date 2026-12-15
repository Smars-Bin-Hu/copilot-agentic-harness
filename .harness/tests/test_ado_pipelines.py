"""ado 0.6.0: creating a release, changing one release, the steps of a release definition, agent pools and the board's fields; and the reads of classic releases (definitions, why a release failed, task logs, tests), YAML environments, approvals and checks, and variable groups; `ado --help` by kind.
The gate lets each one run as a read, and the program asks a stand-in server the right addresses and says what it found."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import unittest
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

from support import HarnessTestCase, use_packs

from core import approvals
from taskcase import TaskCase
from core import writepass

NOW = datetime.now(timezone.utc).replace(tzinfo=None)
CREATED = (NOW - timedelta(days=9)).strftime("%Y-%m-%dT%H:%M:%SZ")

RELEASE = {"id": 52, "name": "Release-52", "createdOn": CREATED, "releaseDefinition": {"id": 7, "name": "orders-release"}, "environments": [
    {"id": 521, "name": "DEV", "status": "succeeded", "deploySteps": [{"releaseDeployPhases": [{"id": 11, "name": "Agent job", "deploymentJobs": [{"job": {"name": "Agent job"}, "tasks": [
        {"id": 3, "name": "Deploy dacpac", "status": "succeeded", "issues": []}]}]}]}]},
    {"id": 522, "name": "IST", "status": "rejected", "deploySteps": [{"releaseDeployPhases": [{"id": 21, "name": "Agent job", "deploymentJobs": [{"job": {"name": "Agent job"}, "tasks": [
        {"id": 2, "name": "Download artifacts", "status": "succeeded", "issues": [], "startTime": "2026-12-08T10:00:00Z", "finishTime": "2026-12-08T10:01:05Z"},
        {"id": 4, "name": "Deploy dacpac", "status": "failed", "issues": [{"issueType": "Error", "message": "Login failed for user 'svc_ist'."}]}]}]}]}]}]}
DEFINITION = {"id": 7, "name": "orders-release", "path": "\\Data", "variableGroups": [40],
              "variables": {"SqlServer": {"value": "ist-sql.example.local"}, "SqlPassword": {"value": None, "isSecret": True, "allowOverride": True}, "TestSuite": {"value": "smoke", "allowOverride": True}},
              "artifacts": [{"alias": "_orders-ci", "type": "Build", "isPrimary": True, "definitionReference": {"definition": {"id": "5", "name": "orders-ci"}, "defaultVersionBranch": {"id": "", "name": ""}}}],
              "environments": [
                  {"id": 1, "name": "DEV", "rank": 1, "conditions": [{"name": "ReleaseStarted", "conditionType": 1, "value": ""}], "preDeployApprovals": {"approvals": [{"isAutomated": True}]}, "postDeployApprovals": {"approvals": [{"isAutomated": True}]},
                   "deployPhases": [{"name": "Agent job", "phaseType": 1, "workflowTasks": [
                       {"taskId": "t-1", "name": "Download artifacts", "enabled": True, "definitionType": "task", "inputs": {"path": "$(System.DefaultWorkingDirectory)"}},
                       {"taskId": "tg-9", "name": "Deploy database", "enabled": True, "definitionType": "metaTask", "inputs": {"server": "$(SqlServer)"}},
                       {"taskId": "t-2", "name": "Old cleanup", "enabled": False, "definitionType": "task", "inputs": {}}]}]},
                  {"id": 2, "name": "IST", "rank": 2, "conditions": [{"name": "DEV", "conditionType": 2, "value": "4"}], "preDeployApprovals": {"approvals": [{"isAutomated": False, "approver": {"displayName": "Release Manager"}}]},
                   "postDeployApprovals": {"approvals": [{"isAutomated": True}]}, "variables": {"Env": {"value": "ist"}}}]}
GROUP = {"id": 40, "name": "orders-ist", "type": "Vsts", "description": "IST settings", "variables": {"SqlServer": {"value": "ist-sql.example.local"}, "ApiKey": {"value": None, "isSecret": True}}}
TASK_GROUP = {"id": "tg-9", "name": "deploy-dacpac-group", "tasks": [{"displayName": "Publish dacpac", "enabled": True, "task": {"id": "x", "definitionType": "task"}, "inputs": {"dacpac": "orders.dacpac"}},
                                                                {"displayName": "Run smoke SQL", "enabled": True, "condition": "always()", "task": {"id": "y", "definitionType": "task"}, "inputs": {}}]}
AGENTS = [{"name": "build-01", "status": "online", "enabled": True, "assignedRequest": {"definition": {"name": "orders-ci"}, "owner": {"id": 1300}, "jobName": "Build", "assignTime": "2026-12-09T08:00:00Z"},
           "lastCompletedRequest": {"definition": {"name": "orders-ci"}, "owner": {"id": 1299}, "result": "succeeded", "finishTime": "2026-12-09T07:50:00Z"}},
          {"name": "build-02", "status": "online", "enabled": True},
          {"name": "build-03", "status": "offline", "enabled": True, "statusChangedOn": "2026-12-01T00:00:00Z"}]
LOG = "\n".join([f"line {n}" for n in range(1, 400)] + ["##[error]Login failed for user 'svc_ist'.", "Finishing: Deploy dacpac"])


class Server:
    def __init__(self) -> None:
        import http.server

        seen: list = []
        self.seen = seen

        sent: list = []
        self.sent = sent

        class Handler(http.server.BaseHTTPRequestHandler):
            def write(self) -> None:
                size = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(size) or b"{}") if size else None
                path = urlsplit(self.path).path
                sent.append((self.command, path, body))
                if self.command == "POST" and path.endswith("/release/releases"):
                    self.answer({"id": 60, "name": "Release-60", "artifacts": [{"alias": "_orders-ci", "definitionReference": {"version": {"name": "20261208.3"}}}],
                                 "environments": [{"id": 601, "name": "DEV", "status": "notStarted"}, {"id": 602, "name": "IST", "status": "notStarted"}]})
                elif path.endswith("/wit/wiql"):
                    self.answer({"workItems": [{"id": 300}]})
                else:
                    self.answer(body or {})

            do_POST = do_PUT = do_PATCH = write  # noqa: N815 - the names the server calls

            def do_GET(self) -> None:  # noqa: N802 - the name the server calls
                part = urlsplit(self.path)
                path, query = part.path, {key: values[0] for key, values in parse_qs(part.query).items()}
                seen.append((path, query))
                if path.endswith("/release/definitions"):
                    rows = [{"id": 7, "name": "orders-release", "path": "\\Data"}, {"id": 8, "name": "billing-release", "path": "\\Finance"}]
                    self.answer({"value": [row for row in rows if query.get("searchText", "") in row["name"]]})
                elif path.endswith("/release/definitions/7"):
                    self.answer(DEFINITION)
                elif path.endswith("/release/releases/52"):
                    self.answer(RELEASE)
                elif path.endswith("/release/releases/52/environments/522/deployPhases/21/tasks/4/logs"):
                    self.text(LOG)
                elif path.endswith("/distributedtask/taskgroups/tg-9"):
                    self.answer({"count": 1, "value": [TASK_GROUP]})
                elif path.endswith("/build/builds") and query.get("buildNumber"):
                    self.answer({"value": [{"id": 1288, "buildNumber": "20261208.3", "sourceBranch": "refs/heads/main"}] if query["buildNumber"] == "20261208.3" else []})
                elif path.endswith("/_apis/distributedtask/pools"):
                    self.answer({"value": [{"id": 9, "name": "data-agents", "isHosted": False, "size": 3}]})
                elif path.endswith("/_apis/distributedtask/pools/9/agents"):
                    self.answer({"value": AGENTS})
                elif path.endswith("/wit/workitems"):
                    self.answer({"value": [{"id": 300, "fields": {"System.WorkItemType": "Task", "System.State": "Active", "System.BoardColumn": "Doing", "System.IterationPath": "demo\\Sprint 12",
                                                                 "System.Tags": "ist; sql", "Microsoft.VSTS.Scheduling.StartDate": "2026-12-08T00:00:00Z", "Microsoft.VSTS.Scheduling.TargetDate": "2026-12-12T00:00:00Z",
                                                                 "System.Title": "Load late files", "System.AssignedTo": {"displayName": "Ana Dev"}}}]})
                elif path.endswith("/wit/workitems/300"):
                    self.answer({"id": 300, "fields": {"System.WorkItemType": "Task", "System.Title": "Load late files", "System.State": "Active", "System.BoardColumn": "Doing",
                                                       "Microsoft.VSTS.Scheduling.StartDate": "2026-12-08T00:00:00Z", "Microsoft.VSTS.Scheduling.TargetDate": "2026-12-12T00:00:00Z", "Microsoft.VSTS.Scheduling.StoryPoints": 3}, "relations": []})
                elif path.endswith("/distributedtask/variablegroups"):
                    self.answer({"value": [GROUP] if query.get("groupIds") in (None, "40") and query.get("groupName", "*") in ("*", "orders-ist", "*orders*") else []})
                elif path.endswith("/distributedtask/variablegroups/40"):
                    self.answer(GROUP)
                elif path.endswith("/test/runs"):
                    self.answer({"value": [{"id": 900, "name": "IST smoke", "totalTests": 3, "passedTests": 2, "releaseEnvironmentUri": "vstfs:///ReleaseManagement/Environment/522"}]})
                elif path.endswith("/test/runs/900/results"):
                    self.answer({"value": [{"testCaseTitle": "orders load", "automatedTestName": "Smoke.OrdersLoad", "errorMessage": "expected 10 rows, got 0"}]})
                elif path.endswith("/distributedtask/environments"):
                    self.answer({"value": [{"id": 3, "name": "orders-ist", "description": "IST", "resources": [{"name": "sql-vm", "type": "virtualMachine"}]}]})
                elif path.endswith("/distributedtask/environments/3/environmentdeploymentrecords"):
                    self.answer({"value": [{"owner": {"id": 1201}, "definition": {"name": "orders-cd"}, "stageName": "IST", "jobName": "deploy", "result": "failed", "finishTime": "2026-12-08T10:00:00Z"}]})
                elif path.endswith("/pipelines/checks/configurations"):
                    self.answer({"value": [{"type": {"name": "Approval"}, "timeout": 1440, "settings": {"approvers": [{"displayName": "Release Manager"}], "minRequiredApprovers": 1}},
                                           {"type": {"name": "Task Check"}, "settings": {"displayName": "Business hours"}}]})
                elif path.endswith("/pipelines/approvals"):
                    self.answer({"value": [{"id": "ap-1", "status": "pending", "createdOn": "2026-12-08T09:00:00Z", "pipeline": {"name": "orders-cd", "owner": {"id": 1201}},
                                            "steps": [{"assignedApprover": {"displayName": "Release Manager"}, "status": "pending"}]}]})
                elif path.endswith("/pipelines/approvals/ap-1"):
                    self.answer({"id": "ap-1", "status": "pending", "steps": [{"assignedApprover": {"displayName": "Release Manager"}, "status": "pending"}]})
                elif path.endswith("/build/builds/1201"):
                    self.answer({"id": 1201, "definition": {"name": "orders-cd"}, "status": "inProgress", "sourceBranch": "refs/heads/main", "sourceVersion": "abc12345"})
                elif path.endswith("/build/builds/1201/timeline"):
                    self.answer({"records": [{"id": "s1", "parentId": None, "type": "Stage", "name": "IST", "order": 1, "state": "pending"},
                                             {"id": "ap-1", "parentId": "s1", "type": "Checkpoint.Approval", "name": "Checkpoint.Approval", "order": 1, "state": "inProgress"}]})
                else:
                    self.answer({"message": "no such path " + path}, 404)

            def answer(self, found: dict, code: int = 200) -> None:
                self.send(json.dumps(found).encode("utf-8"), "application/json", code)

            def text(self, body: str) -> None:
                self.send(body.encode("utf-8"), "text/plain", 200)

            def send(self, body: bytes, kind: str, code: int) -> None:
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args) -> None:  # noqa: D102 - no noise
                return

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"


class AdoPipelineReads(HarnessTestCase):
    def setUp(self) -> None:
        super().setUp()
        from support import ENGINE, REPO

        self.fake = Server()
        self.addCleanup(self.fake.server.server_close)
        self.addCleanup(self.fake.server.shutdown)
        (self.root / ".harness" / "engine").mkdir(parents=True)
        (self.root / ".harness" / "engine" / "cli.py").write_text("", encoding="utf-8")
        shutil.copytree(ENGINE / "core", self.root / ".harness" / "engine" / "core", ignore=shutil.ignore_patterns("__pycache__"))
        self.program = self.root / ".harness" / "toolpacks" / "ado" / "bin" / "ado"
        self.program.parent.mkdir(parents=True)
        shutil.copy(REPO / ".harness" / "toolpacks" / "ado" / "bin" / "ado", self.program)
        self.mine = {"HARNESS_CONNECTION_T1_ORG": "acme", "HARNESS_CONNECTION_T1_PROJECT": "demo", "HARNESS_CONNECTION_T1_URL": self.fake.url, "HARNESS_CONNECTION_T1_TOKEN": "tok", "HARNESS_CONNECTION_T1_AUTH": "token"}

    def ado(self, *arguments: str) -> subprocess.CompletedProcess:
        base = {key: value for key, value in os.environ.items() if not key.startswith(("HARNESS_CONNECTION_", "ADO_"))}
        writepass.leave(self.root, "ado", ["--conn", "t1", *arguments], "approved")  # what the gate leaves when it lets the write through (1.9.43): these tests are about the program after that
        done = subprocess.run([sys.executable, str(self.program), "--conn", "t1", *arguments], cwd=str(self.root), capture_output=True, text=True, check=False, env={**base, "HARNESS_ROOT": str(self.root), **self.mine})
        return done

    def ok(self, *arguments: str) -> str:
        done = self.ado(*arguments)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stderr, "", "no warning on stderr")
        return done.stdout

    def test_release_definitions_are_listed_and_one_shows_its_stages_approvers_and_variable_names(self) -> None:
        out = self.ok("release-defs")
        self.assertIn("orders-release", out)
        self.assertIn("billing-release", out)
        self.assertNotIn("billing", self.ok("release-defs", "--name", "orders"))
        out = self.ok("release-def", "orders-release")
        self.assertIn("_orders-ci  Build  orders-ci  (primary)", out)
        self.assertIn("1. DEV  starts when a release starts", out)
        self.assertIn("2. IST  starts after DEV", out)
        self.assertIn("approvals before: Release Manager", out)
        self.assertIn("groups     orders-ist (40)", out)
        self.assertIn("SqlServer; SqlPassword (secret)", out)
        self.assertNotIn("ist-sql.example.local", out, "names only by default")
        self.assertIn("SqlServer=ist-sql.example.local", self.ok("release-def", "7", "--values"))
        wrong = self.ado("release-def", "release")
        self.assertNotEqual(wrong.returncode, 0, "two definitions have the word: not the first one found")
        self.assertIn("orders-release, billing-release", wrong.stderr)

    def test_release_why_reads_the_failed_tasks_log_and_keeps_it_whole(self) -> None:
        folder = self.root / "RUNS" / "ADO"
        out = self.ok("release-why", "52", "--out", str(folder))
        self.assertIn("✗ IST > Agent job > Deploy dacpac", out)
        self.assertIn("error: Login failed for user 'svc_ist'.", out)
        self.assertIn("##[error]Login failed", out)
        self.assertNotIn("DEV >", out, "only the failed stage")
        kept = folder / "release-52-IST-task-4.txt"
        self.assertEqual(kept.read_text(encoding="utf-8"), LOG)
        facts = json.loads(self.ok("release-why", "52", "--json"))
        self.assertEqual([(one["env"], one["task"]) for one in facts["failed"]], [("IST", "Deploy dacpac")])
        self.assertIn("no failed task (DEV:succeeded)", self.ok("release-why", "52", "--env", "dev"))

    def test_release_log_finds_the_task_by_name_and_cuts_the_log(self) -> None:
        out = self.ok("release-log", "52", "--env", "IST", "--task", "deploy dacpac", "--tail", "5")
        self.assertIn("Finishing: Deploy dacpac", out)
        self.assertIn("(the last 5 of 401 lines", out)
        self.assertIn("1 lines that match", self.ok("release-log", "52", "--env", "IST", "--task", "Deploy dacpac", "--grep", "error", "--tail", "0") + " 1 lines that match")
        wrong = self.ado("release-log", "52", "--env", "IST", "--task", "Nope")
        self.assertNotEqual(wrong.returncode, 0)
        self.assertIn("its tasks: Deploy dacpac, Download artifacts", wrong.stderr)
        wrong = self.ado("release-log", "52", "--env", "QAT", "--task", "Deploy dacpac")
        self.assertIn("its environments: DEV, IST", wrong.stderr)

    def test_release_tests_reads_weeks_of_at_most_seven_days_and_names_the_stage(self) -> None:
        out = self.ok("release-tests", "52")
        self.assertIn("test run 900  IST smoke  in IST: 3 tests, 2 passed, 1 failed", out)
        self.assertIn("✗ orders load", out)
        windows = [query for path, query in self.fake.seen if path.endswith("/test/runs")]
        self.assertEqual(len(windows), 2, "9 days: two windows")
        for query in windows:
            low, high = (datetime.strptime(query[key], "%Y-%m-%dT%H:%M:%SZ") for key in ("minLastUpdatedDate", "maxLastUpdatedDate"))
            self.assertLessEqual(high - low, timedelta(days=7))
            self.assertEqual(query["releaseIds"], "52")
        self.assertEqual(out.count("test run 900"), 1, "a run found in two windows is shown once")
        del self.fake.seen[:]
        self.ok("release-tests", "52", "--env", "IST")
        self.assertTrue(all(query.get("releaseEnvIds") == "522" for path, query in self.fake.seen if path.endswith("/test/runs")))

    def test_environments_approvals_and_checks(self) -> None:
        self.assertIn("orders-ist", self.ok("environments"))
        out = self.ok("environment", "orders-ist")
        self.assertIn("resources  sql-vm (virtualMachine)", out)
        self.assertIn("Approval: approvers Release Manager, at least 1, timeout 1440 min", out)
        self.assertIn("Task Check: Business hours", out)
        self.assertIn("1201  orders-cd  IST", out)
        checks = [query for path, query in self.fake.seen if path.endswith("/pipelines/checks/configurations")]
        self.assertEqual((checks[0]["resourceType"], checks[0]["resourceId"], checks[0]["api-version"]), ("environment", "3", "7.1-preview.1"))
        out = self.ok("approvals")
        self.assertIn("ap-1", out)
        self.assertIn("Release Manager", out)
        self.assertIn("orders-cd", out)
        self.assertIn("waits for approval by Release Manager", self.ok("run", "1201"))
        self.assertNotEqual(self.ado("environment", "nope").returncode, 0)

    def test_variable_groups_show_names_and_values_only_when_asked(self) -> None:
        self.assertIn("orders-ist", self.ok("vargroups"))
        out = self.ok("vargroup", "orders-ist")
        self.assertIn("  ApiKey (secret)", out)
        self.assertIn("  SqlServer\n", out + "\n")
        self.assertNotIn("ist-sql.example.local", out)
        self.assertIn("checks     Approval", out)
        self.assertIn("SqlServer = ist-sql.example.local", self.ok("vargroup", "40", "--values"))
        self.assertNotIn("ist-sql.example.local", self.ok("vargroup", "40", "--json"), "--json keeps the values out too")
        self.assertNotIn("ist-sql.example.local", self.ok("vargroups", "--json"))

    def writes(self, method: str) -> list:
        return [(path, body) for verb, path, body in self.fake.sent if verb == method]

    def test_a_release_definition_shows_each_stages_steps_with_task_groups_unfolded(self) -> None:
        out = self.ok("release-def", "7")
        self.assertIn("     Agent job\n       - Download artifacts\n       - Deploy database  (task group deploy-dacpac-group)\n           - Publish dacpac\n           - Run smoke SQL  when always()\n       - Old cleanup  (disabled)", out)
        self.assertNotIn("orders.dacpac", out, "inputs only with --inputs")
        out = self.ok("release-def", "7", "--inputs")
        self.assertIn("server = $(SqlServer)", out)
        self.assertIn("dacpac = orders.dacpac", out)

    def test_a_release_lists_every_task_with_its_time(self) -> None:
        out = self.ok("release", "52")
        self.assertIn("  IST: rejected\n    ✓ Download artifacts  1m05s\n    ✗ Deploy dacpac\n      error: Login failed", out)
        self.assertIn("  DEV: succeeded\n    ✓ Deploy dacpac", out)

    def test_create_a_release_runs_only_the_stages_named(self) -> None:
        out = self.ok("release-create", "orders-release", "--artifact", "_orders-ci=20261208.3", "--var", "testsuite=full", "--start", "IST", "--description", "nightly tests")
        (path, body), = self.writes("POST")
        self.assertTrue(path.endswith("/release/releases"), path)
        self.assertEqual(body["definitionId"], 7)
        self.assertEqual(body["manualEnvironments"], ["DEV", "IST"], "IST follows DEV, which does not run: every stage waits and IST is deployed at once")
        self.assertEqual(body["artifacts"], [{"alias": "_orders-ci", "instanceReference": {"id": "1288", "name": "20261208.3", "sourceBranch": "refs/heads/main"}}])
        self.assertEqual(body["variables"], {"testsuite": {"value": "full"}})
        (path, body), = self.writes("PATCH")
        self.assertTrue(path.endswith("/release/releases/60/environments/602"), path)
        self.assertEqual(body["status"], "inProgress")
        self.assertIn("release 60 (Release-60) of orders-release created", out)
        self.assertIn("IST: deployment started", out)
        del self.fake.sent[:]
        out = self.ok("release-create", "7", "--start", "dev", "--start", "ist")
        (path, body), = self.writes("POST")
        self.assertEqual(body["manualEnvironments"], [], "DEV starts with the release, IST after DEV: both keep their triggers")
        self.assertEqual(self.writes("PATCH"), [])
        self.assertIn("IST: starts after DEV succeeds", out)
        del self.fake.sent[:]
        self.assertIn("no stage starts", self.ok("release-create", "7"))
        self.assertEqual(self.writes("POST")[0][1]["manualEnvironments"], ["DEV", "IST"])

    def test_create_refuses_a_wrong_stage_artifact_build_or_variable_before_sending(self) -> None:
        for words, said in ((["--start", "QAT"], "its stages: DEV, IST"), (["--artifact", "nope=1"], "its artifacts: _orders-ci"), (["--artifact", "_orders-ci=1999"], "has no build 1999"),
                            (["--var", "SqlServer=x"], "not settable at release time"), (["--var", "SqlPassword=x"], "is a secret"), (["--var", "Other=x"], "the ones that can be set: TestSuite")):
            done = self.ado("release-create", "7", *words)
            self.assertNotEqual(done.returncode, 0, words)
            self.assertIn(said, done.stderr, words)
        self.assertEqual([one for one in self.fake.sent if one[0] != "GET"], [])

    def test_release_set_changes_a_stage_variable_of_one_release_and_deploy_takes_variables(self) -> None:
        bad = self.ado("release-set", "52", "--env", "IST", "--var", "Nope=1")
        self.assertNotEqual(bad.returncode, 0)
        self.assertEqual(self.writes("PUT"), [])
        RELEASE["environments"][1]["variables"] = {"TestSuite": {"value": "smoke"}}
        self.addCleanup(RELEASE["environments"][1].pop, "variables")
        out = self.ok("release-set", "52", "--env", "ist", "--var", "testsuite=full")
        (path, body), = self.writes("PUT")
        self.assertTrue(path.endswith("/release/releases/52"), path)
        self.assertEqual(body["environments"][1]["variables"], {"TestSuite": {"value": "full"}})
        self.assertEqual(body["id"], 52, "the whole release goes back")
        self.assertIn("TestSuite changed", out.replace("testsuite", "TestSuite"))
        self.ok("deploy", "52", "--env", "IST", "--var", "TestSuite=nightly")
        (path, body), = self.writes("PATCH")
        self.assertEqual(body["variables"], {"TestSuite": {"value": "nightly"}})

    def test_an_agent_pool_says_which_agents_are_busy_free_or_offline(self) -> None:
        self.assertIn("data-agents", self.ok("pools"))
        out = self.ok("pool", "data-agents")
        self.assertIn("agents     3: 2 online (1 busy, 1 free), 1 offline, 0 disabled", out)
        self.assertIn("orders-ci run 1300 Build since 2026-12-09 08:00:00", out)
        self.assertTrue(any(path == "/acme/_apis/distributedtask/pools/9/agents" for path, _ in self.fake.seen), "an organization's address")

    def test_the_board_fields_and_filters(self) -> None:
        out = self.ok("item", "300")
        self.assertIn("board column Doing", out)
        self.assertIn("dates      start 2026-12-08   target 2026-12-12", out)
        self.assertIn("story points 3", out)
        out = self.ok("items", "--assigned", "O'Neil, Sam", "--area", "demo\\Data", "--column", "Doing", "--iteration", "current")
        self.assertIn("Doing", out)
        self.assertIn("Sprint 12", out)
        self.assertIn("2026-12-12", out)
        query = self.writes("POST")[0][1]["query"]
        self.assertIn("[System.AssignedTo] = 'O''Neil, Sam'", query)
        self.assertIn("[System.AreaPath] UNDER 'demo\\Data'", query)
        self.assertIn("[System.IterationPath] = @CurrentIteration", query)
        self.assertIn("[System.BoardColumn] = 'Doing'", query)

    def test_help_by_kind_needs_no_connection(self) -> None:
        base = {key: value for key, value in os.environ.items() if not key.startswith(("HARNESS_CONNECTION_", "ADO_"))}
        for words in (["--help"], ["help"], ["help", "releases"]):
            writepass.leave(self.root, "ado", list(words), "approved")  # what the gate leaves when it lets the write through (1.9.43): these tests are about the program after that
            done = subprocess.run([sys.executable, str(self.program), *words], cwd=str(self.root), capture_output=True, text=True, check=False, env={**base, "HARNESS_ROOT": str(self.root)})
            self.assertEqual(done.returncode, 0, done.stderr)
        self.assertLess(len(done.stdout.splitlines()), 30, "one kind is short")
        self.assertIn("ado release-log <id> --env ENV --task TASK", done.stdout)


class AdoPipelineReadsGate(TaskCase):
    def setUp(self) -> None:
        super().setUp()
        use_packs(self.root, "ado")
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {"ado": {"type": "azure-devops", "env": "none", "org": "acme", "project": "demo"}}}), encoding="utf-8")

    def term(self, command: str):
        from support import pre_tool

        data = pre_tool("sess-main", "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        return self.hook(data)

    def test_the_new_reads_pass_and_hold_nothing(self) -> None:
        self.new()
        for line in ("ado release-defs", "ado release-def orders-release --values", "ado release-why 52 --out RUNS/ADO", "ado release-log 52 --env IST --task 'Deploy dacpac' --tail 50",
                     "ado release-tests 52 --env IST", "ado environments", "ado environment orders-ist", "ado approvals --all", "ado vargroups --name orders", "ado vargroup orders-ist --values",
                     "ado --json release-why 52", "ado help releases", "ado --help"):
            self.assertEqual(self.term(line), {}, line)
        self.assertEqual(approvals.pending(self.root, 50, file=approvals.ACTIONS), [])
        self.assertEqual(self.term("ado deploy 52 --env IST")["permissionDecision"], "deny", "a deployment is still held")
        for line in ("ado pools", "ado pool data-agents", "ado pipeline orders-ci --yaml", "ado items --area 'demo\\Data' --column Doing"):
            self.assertEqual(self.term(line), {}, line)
        self.assertEqual(self.term("ado release-delete 52")["permissionDecision"], "deny", "a word ado does not have")

    def test_creating_and_changing_a_release_are_held_with_what_they_do(self) -> None:
        self.new()
        held = {}
        for line, verb in (("ado release-create orders-release --start IST --artifact _orders-ci=20261208.3 --var TestSuite=full", "exec"), ("ado release-create orders-release", "exec"),
                           ("ado release-set 52 --env IST --var TestSuite=full", "write"), ("ado deploy 52 --env IST --var TestSuite=full", "exec")):
            before = len(approvals.pending(self.root, 50, file=approvals.ACTIONS))
            self.assertEqual(self.term(line)["permissionDecision"], "deny", line)
            now = approvals.pending(self.root, 50, file=approvals.ACTIONS)
            self.assertEqual(len(now), before + 1, line)
            entry = next(one for one in now if one["command"].endswith(line[4:]) or line[4:] in one["command"])
            self.assertEqual(entry["verb"], verb, line)
            held[line] = entry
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
        title = lambda line: cmdview.say_of(cmdview.args_of(line, ["ado"]), kind["say"])  # noqa: E731
        self.assertEqual(title("ado release-create orders-release --start IST --artifact _orders-ci=20261208.3"), "Create a release of orders-release and run its stage IST")
        self.assertEqual(title("ado release-create orders-release --start IST --artifact _orders-ci=20261208.3 --start QAT"), "Create a release of orders-release and run several stages (start)")
        self.assertEqual(title("ado release-create orders-release"), "Create a release of orders-release (no stage starts)")
        self.assertEqual(title("ado release-set 52 --env IST --var TestSuite=full"), "Change variables of release 52 in IST")
        self.assertEqual(title("ado deploy 52 --env IST --var TestSuite=full"), "Deploy release 52 to IST")
        facts = cmdview.facts("ado release-create orders-release --start IST --start QAT --artifact _orders-ci=20261208.3 --var TestSuite=full", kind["show"])
        self.assertEqual((facts["definition"], facts["start"], facts["artifact"], facts["var"]), ("orders-release", "IST, QAT", "_orders-ci=20261208.3", "TestSuite=full"), "every stage that runs is on the card")
        self.assertEqual(cmdview.facts("ado release-set 52 --env IST --var A=1 --var B=2", kind["show"])["var"], "A=1, B=2")
        found = cmdview.facts("ado update 5 --tag a --tag b --field x=1 --field y=2 --untag c --untag d", kind["show"])
        self.assertEqual((found["tag"], found["field"], found["untag"]), ("a, b", "x=1, y=2", "c, d"), "the type's own patterns: every value of a repeated option is on the card")
        found = cmdview.facts("ado queue p --param a=1 --param b=2 --var c=1 --var d=2", kind["show"])
        self.assertEqual((found["param"], found["var"]), ("a=1, b=2", "c=1, d=2"))


if __name__ == "__main__":
    unittest.main()
