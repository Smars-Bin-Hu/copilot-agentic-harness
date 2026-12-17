"""ado stage-add and def-clone (smars-beta): a stage put into a release definition as a copy, a definition created as a copy.
A stand-in server answers and records what is written (PUT and POST); the gate test reads what the gate does with the lines."""

from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from support import HarnessTestCase, use_packs

from core import approvals, writepass
from taskcase import TaskCase

STEP = {"taskId": "py-1", "version": "0.*", "name": "Run load sql", "refName": "runload", "enabled": True, "definitionType": "task", "inputs": {"scriptPath": "run.py"}}


def stage(number: int, name: str, secret: bool = False) -> dict:
    variables = {"Server": {"value": f"sql-{name.lower()}"}}
    if secret:
        variables["Password"] = {"isSecret": True}
    return {"id": number * 10, "name": name, "rank": number, "owner": {"id": "u-1", "displayName": "Pat"}, "variables": variables, "variableGroups": [4],
            "preDeployApprovals": {"approvals": [{"id": number * 100, "rank": 1, "isAutomated": False, "approver": {"id": "u-2", "displayName": "Sam"}}], "approvalOptions": {"requiredApproverCount": 1}},
            "deployStep": {"id": number * 1000},
            "postDeployApprovals": {"approvals": [{"id": number * 101, "rank": 1, "isAutomated": True}]},
            "deployPhases": [{"name": "Agent job", "phaseType": 1, "rank": 1, "workflowTasks": [copy.deepcopy(STEP)]}],
            "environmentOptions": {"emailNotificationType": "OnlyOnFailure"}, "demands": [], "executionPolicy": {"concurrencyCount": 1},
            "schedules": [{"jobId": "j-1", "startHours": 6}], "retentionPolicy": {"daysToKeep": 30}, "properties": {},
            "preDeploymentGates": {"id": number * 5, "gatesOptions": None, "gates": []}, "postDeploymentGates": {"id": 0, "gates": []},
            "conditions": [{"name": "ReleaseStarted", "conditionType": "event", "value": ""}] if number == 1 else [{"name": f"S{number - 1}", "conditionType": "environmentState", "value": "4"}]}


def definition() -> dict:
    envs = [stage(1, "DEV"), stage(2, "IST", secret=True), stage(3, "QAT")]
    envs[1]["conditions"][0]["name"] = "DEV"
    envs[2]["conditions"][0]["name"] = "IST"
    return {"id": 7, "name": "orders-release", "revision": 14, "path": "\\Data", "url": "http://x/7", "_links": {"self": {}}, "createdBy": {"id": "u-1"}, "createdOn": "2026-01-01", "modifiedBy": {"id": "u-1"},
            "modifiedOn": "2026-02-01", "lastRelease": {"id": 3}, "variables": {"Region": {"value": "eu"}, "Token": {"isSecret": True}}, "triggers": [{"triggerType": "artifactSource"}],
            "artifacts": [{"alias": "drop"}], "environments": envs}


EXISTING = []  # the names a listing of definitions finds, a test fills it


class Server:
    def __init__(self) -> None:
        import http.server

        self.sent: list = []
        sent = self.sent

        class Handler(http.server.BaseHTTPRequestHandler):
            def write(self) -> None:
                size = int(self.headers.get("Content-Length") or 0)
                part = urlsplit(self.path)
                body = json.loads(self.rfile.read(size) or b"{}")
                sent.append((self.command, part.path, {key: values[0] for key, values in parse_qs(part.query).items()}, body))
                self.answer(dict(body, id=100 + len(sent)))

            do_PUT = write  # noqa: N815
            do_POST = write  # noqa: N815

            def do_GET(self) -> None:  # noqa: N802
                part = urlsplit(self.path)
                path, query = part.path, {key: values[0] for key, values in parse_qs(part.query).items()}
                if path.endswith("/release/definitions/7"):
                    self.answer(definition())
                elif path.endswith("/release/definitions"):
                    text = query.get("searchText", "").lower()
                    rows = [{"id": 7, "name": "orders-release"}] + [{"id": 50 + number, "name": name} for number, name in enumerate(EXISTING)]
                    self.answer({"value": [row for row in rows if text in row["name"].lower()]})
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


class AdoDefEdit(HarnessTestCase):
    def setUp(self) -> None:
        super().setUp()
        from support import ENGINE, REPO

        del EXISTING[:]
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
        return method, path, query, body

    def test_the_copy_goes_after_the_stage_copied_with_new_ranks_and_no_ids(self) -> None:
        out = self.ok("stage-add", "--def", "orders-release", "--like", "IST", "--name", "UAT")
        method, path, query, body = self.put()
        self.assertEqual((method, query["api-version"]), ("PUT", "7.1"))
        self.assertTrue(path.endswith("/release/definitions"), path)
        self.assertEqual(body["revision"], 14, "written back with the revision it was read with")
        envs = body["environments"]
        self.assertEqual([(env["name"], env["rank"]) for env in envs], [("DEV", 1), ("IST", 2), ("UAT", 3), ("QAT", 4)])
        new = envs[2]
        self.assertNotIn("id", new)
        self.assertNotIn("id", new["deployStep"])
        self.assertTrue(all("id" not in one for one in new["preDeployApprovals"]["approvals"] + new["postDeployApprovals"]["approvals"]))
        self.assertNotIn("id", new["preDeploymentGates"])
        self.assertEqual(new["preDeployApprovals"]["approvals"][0]["approver"], {"id": "u-2", "displayName": "Sam"}, "an id that points elsewhere stays")
        self.assertEqual(new["variables"], stage(2, "IST", secret=True)["variables"])
        self.assertEqual(new["conditions"], [{"name": "IST", "conditionType": "environmentState", "value": "4"}])
        self.assertEqual(new["deployPhases"], stage(2, "IST")["deployPhases"])
        expected = definition()
        for env in expected["environments"]:
            if env["name"] == "QAT":
                env["rank"] = 4
        self.assertEqual([envs[0], envs[1], envs[3]], [expected["environments"][0], expected["environments"][1], expected["environments"][2]], "the other stages are as they were")
        self.assertEqual({key: value for key, value in body.items() if key != "environments"}, {key: value for key, value in expected.items() if key != "environments"})
        self.assertIn("put in the stage UAT (a copy of IST", out)
        self.assertIn("  3 UAT   <- this one", out)
        self.assertIn("Password", out, "the secret's name is listed")
        self.assertNotIn("sql-ist", out, "no value is printed")

    def test_place_options(self) -> None:
        cases = [(("--first",), ["UAT", "DEV", "IST", "QAT"], "release"), (("--last",), ["DEV", "IST", "QAT", "UAT"], "QAT"), (("--before", "IST"), ["DEV", "UAT", "IST", "QAT"], "DEV"),
                 (("--after", "DEV"), ["DEV", "UAT", "IST", "QAT"], "DEV"), (("--before", "DEV"), ["UAT", "DEV", "IST", "QAT"], "release")]
        for option, order, behind in cases:
            del self.fake.sent[:]
            self.ok("stage-add", "--def", "7", "--like", "QAT", "--name", "UAT", *option)
            envs = self.put()[3]["environments"]
            self.assertEqual([env["name"] for env in envs], order, option)
            self.assertEqual([env["rank"] for env in envs], [1, 2, 3, 4], option)
            new = [env for env in envs if env["name"] == "UAT"][0]
            want = [{"name": "ReleaseStarted", "conditionType": "event", "value": ""}] if behind == "release" else [{"name": behind, "conditionType": "environmentState", "value": "4"}]
            self.assertEqual(new["conditions"], want, option)

    def test_start_options(self) -> None:
        self.ok("stage-add", "--def", "7", "--like", "IST", "--name", "UAT", "--start", "manual")
        self.assertEqual(self.put()[3]["environments"][2]["conditions"], [])
        del self.fake.sent[:]
        self.ok("stage-add", "--def", "7", "--like", "IST", "--name", "UAT", "--start", "release")
        self.assertEqual(self.put()[3]["environments"][2]["conditions"], [{"name": "ReleaseStarted", "conditionType": "event", "value": ""}])
        del self.fake.sent[:]
        self.ok("stage-add", "--def", "7", "--like", "IST", "--name", "UAT", "--start", "after:DEV")
        self.assertEqual(self.put()[3]["environments"][2]["conditions"], [{"name": "DEV", "conditionType": "environmentState", "value": "4"}])
        del self.fake.sent[:]
        self.assertIn("no stage NOPE", self.refused("stage-add", "--def", "7", "--like", "IST", "--name", "UAT", "--start", "after:NOPE"))
        self.assertIn("after:<stage>, manual or release", self.refused("stage-add", "--def", "7", "--like", "IST", "--name", "UAT", "--start", "later"))

    def test_a_name_in_use_or_a_missing_stage_is_refused_and_nothing_is_written(self) -> None:
        self.assertIn("has a stage named qat already", self.refused("stage-add", "--def", "7", "--like", "IST", "--name", "qat"))
        self.assertIn("has no stage PROD", self.refused("stage-add", "--def", "7", "--like", "PROD", "--name", "UAT"))
        self.assertIn("has no stage PROD", self.refused("stage-add", "--def", "7", "--like", "IST", "--name", "UAT", "--after", "PROD"))

    def test_a_new_stage_gets_its_own_values_and_says_what_stays_the_same(self) -> None:
        name = next(key for key, value in stage(2, "IST", secret=True)["variables"].items() if not value.get("isSecret"))
        out = self.ok("stage-add", "--def", "7", "--like", "IST", "--name", "UAT", "--var", f"{name.lower()}=sql-uat", "--var", "Region=us")
        envs = self.put()[3]["environments"]
        self.assertEqual((envs[2]["variables"][name]["value"], envs[2]["variables"]["Region"]["value"]), ("sql-uat", "us"))
        self.assertEqual(envs[1]["variables"], stage(2, "IST", secret=True)["variables"], "the stage copied keeps its values")
        self.assertIn(f"-> sql-uat", out)
        self.assertIn("Region: us  (its own value here; the definition has eu)", out)
        del self.fake.sent[:]
        self.assertIn(f"variables with the same value as in IST: {name}", self.ok("stage-add", "--def", "7", "--like", "IST", "--name", "UAT", "--check"))
        self.assertIn("has no variable Servr; its variables:", self.refused("stage-add", "--def", "7", "--like", "IST", "--name", "UAT", "--var", "Servr=x"))
        self.assertIn("is a secret variable", self.refused("stage-add", "--def", "7", "--like", "IST", "--name", "UAT", "--var", "Password=x"))

    def test_var_set_changes_only_the_variables_named(self) -> None:
        out = self.ok("var-set", "--def", "orders-release", "--stage", "qat", "--var", "Region=us", "--new", "BatchSize=500")
        method, _path, _query, body = self.put()
        expected = definition()
        expected["environments"][2]["variables"].update(Region={"value": "us"}, BatchSize={"value": "500"})
        self.assertEqual((method, body), ("PUT", expected))
        self.assertIn("  BatchSize: 500  (new)", out)
        del self.fake.sent[:]
        out = self.ok("var-set", "--def", "7", "--var", "region=us")
        expected = definition()
        expected["variables"]["Region"]["value"] = "us"
        self.assertEqual(self.put()[3], expected)
        self.assertIn("  Region: eu -> us", out)
        del self.fake.sent[:]
        self.ok("var-set", "--def", "7", "--var", "Region=us", "--check")
        for words, said in ((["--var", "Nope=1"], "has no variable Nope; its variables: Region, Token. A variable that is not there yet: --new Nope=<value>"), (["--new", "Region=1"], "has a variable Region already"),
                            (["--var", "Token=1"], "is a secret variable"), (["--stage", "QAT", "--var", "Token=1"], "is a secret variable"), (["--new", "DbPassword=1"], "says it is a secret"), ([], "say what to change"),
                            (["--stage", "NOPE", "--var", "Region=1"], "has no stage NOPE")):
            self.assertIn(said, self.refused("var-set", "--def", "7", *words), words)

    def test_check_writes_nothing_for_both_commands(self) -> None:
        out = self.ok("stage-add", "--def", "7", "--like", "IST", "--name", "UAT", "--check")
        self.assertIn("check only, nothing written:", out)
        self.assertIn("would be:", out)
        out = self.ok("def-clone", "7", "--name", "orders-copy", "--count", "2", "--check")
        self.assertIn("check only, nothing written:", out)
        self.assertIn("orders-copy-1, orders-copy-2", out)
        self.assertEqual(self.fake.sent, [])
        self.assertIn("--check stands inside a value", self.refused("stage-add", "--def", "7", "--like", "IST", "--name", "a --check b"))

    def test_a_clone_has_no_ids_no_triggers_and_no_schedules(self) -> None:
        out = self.ok("def-clone", "orders-release", "--name", "orders-copy", "--folder", "Data/Try")
        method, path, query, body = self.put()
        self.assertEqual((method, query["api-version"]), ("POST", "7.1"))
        self.assertTrue(path.endswith("/release/definitions"), path)
        for key in ("id", "revision", "url", "_links", "createdBy", "createdOn", "modifiedBy", "modifiedOn", "lastRelease"):
            self.assertNotIn(key, body)
        self.assertEqual((body["name"], body["path"], body["triggers"]), ("orders-copy", "\\Data\\Try", []))
        self.assertEqual(body["artifacts"], [{"alias": "drop"}])
        self.assertEqual([env["name"] for env in body["environments"]], ["DEV", "IST", "QAT"])
        for env in body["environments"]:
            self.assertNotIn("id", env)
            self.assertEqual(env["schedules"], [])
            self.assertNotIn("id", env["deployStep"])
            self.assertTrue(all("id" not in one for one in env["preDeployApprovals"]["approvals"]))
        self.assertIn("no trigger and no schedule", out)
        self.assertIn("The copy deploys to the same places as the original", out)
        self.assertIn("secret variables to fill in by hand", out)
        self.assertIn("definition: Token", out)
        self.assertIn("stage IST: Password", out)
        for value in ("sql-ist", "sql-dev", "eu"):
            self.assertNotIn(value, out, "no variable value is printed")

    def test_the_folder_of_the_original_stays_without_folder(self) -> None:
        self.ok("def-clone", "7", "--name", "orders-copy")
        self.assertEqual(self.put()[3]["path"], "\\Data")

    def test_count_makes_numbered_copies(self) -> None:
        out = self.ok("def-clone", "7", "--name", "orders-try", "--count", "3")
        self.assertEqual([(method, body["name"]) for method, path, query, body in self.fake.sent], [("POST", "orders-try-1"), ("POST", "orders-try-2"), ("POST", "orders-try-3")])
        self.assertIn("created: 101 (orders-try-1)", out)
        for count in ("11", "0"):
            self.assertIn("--count takes 2 to 10", self.ado("def-clone", "7", "--name", "x", "--count", count).stderr)

    def test_an_existing_name_is_refused_before_anything_is_posted(self) -> None:
        EXISTING.append("orders-try-2")
        self.assertIn("orders-try-2 exists already: nothing was written", self.refused("def-clone", "7", "--name", "orders-try", "--count", "3"))
        EXISTING[:] = ["Orders-Copy"]
        self.assertIn("exists already", self.refused("def-clone", "7", "--name", "orders-copy"))


class AdoDefEditGate(TaskCase):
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
        for line in ("ado stage-add --def orders-release --like IST --name UAT --check", "ado def-clone orders-release --name orders-copy --count 3 --check"):
            self.assertEqual(self.term(line), {}, line)
        self.assertEqual(approvals.pending(self.root, 50, file=approvals.ACTIONS), [])
        for line in ("ado stage-add --def orders-release --like IST --name UAT", "ado def-clone orders-release --name orders-copy",
                     "ado stage-add --def 7 --like IST --name UAT --start manual --check --first", "ado def-clone 7 --name x\\ --check",
                     "ado def-clone 7 --name x # --check", "ado def-clone 7 --name x #1 --check", "ado def-clone 7 --name x <<< --check", "ado def-clone 7 --name x <> --check",
                     "ado stage-add --def 7 --like IST --name UAT ## --check", "ado step-set --def 7 --stage IST --step '#1' --disable # --check"):  # a --check the shell never hands over
            before = len(approvals.pending(self.root, 50, file=approvals.ACTIONS))
            self.assertEqual(self.term(line)["permissionDecision"], "deny", line)
            now = approvals.pending(self.root, 50, file=approvals.ACTIONS)
            self.assertEqual(len(now), before + 1, line)
            self.assertEqual(now[-1]["verb"], "write", line)

    def test_the_help_of_a_write_command_is_a_read(self) -> None:
        self.new()
        for line in ("ado stage-add --help", "ado def-clone --help 2>&1 | head -20", "ado --conn ado step-add --help", "ado release-create --help", "ado deploy 5 --env DEV --help",
                     "ado stage-add --help; ado def-clone --help"):
            self.assertEqual(self.term(line), {}, line)
        self.assertEqual(approvals.pending(self.root, 50, file=approvals.ACTIONS), [])
        for line in ("ado def-clone 7 --name x # --help", "ado def-clone 7 --name x <<< --help", "ado def-clone 7 --name x <> --help", "ado def-clone 7 --name x -- --help", "ado def-clone 7 --name x\\ --help",
                     "ado def-clone 7 --name x --help --count 2", "ado def-clone 7 --name x; echo --help", "ado def-clone 7 --name x --helpful", "ado def-clone 7 --name=--help",
                     "ado release-create orders-release < --help"):  # a --help the program never gets, or not as its last word
            self.assertEqual(self.term(line).get("permissionDecision"), "deny", line)

    def test_a_help_inside_a_value_writes_nothing(self) -> None:
        """The gate sees a line without its quotes: `--name "x --help"` ends in --help for it. The program refuses that line, so the pass never becomes a write."""
        program = Path(__file__).resolve().parents[1] / "toolpacks" / "ado" / "bin" / "ado"
        for words in (["def-clone", "7", "--name", "x --help"], ["stage-add", "--def", "7", "--like", "IST", "--name", "UAT\n--help"], ["release-create", "orders-release", "--description", "--help "]):
            done = subprocess.run([sys.executable, str(program), *words], capture_output=True, text=True, check=False)  # refused before anything is read: no connection is needed
            self.assertEqual(done.returncode, 2, words)
            self.assertIn("--help stands at the end of a value", done.stderr)
            self.assertEqual(done.stdout, "")


if __name__ == "__main__":
    unittest.main()
