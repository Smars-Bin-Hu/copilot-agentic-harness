"""ado release-history (smars-beta, ado 0.6.0-smars.2): what the last releases of a definition did, per stage and per step. A stand-in server answers with six releases;
the gate test shows the command is a read."""

from __future__ import annotations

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

TIMEOUT = "Timeout expired:\n  the load took longer than 30 minutes"
LOGIN = "Login failed for user 'svc_load'"


def task(name: str, status: str, begin: int, seconds: int, message: str = "") -> dict:
    """A task as the release detail has it: name, status, startTime, finishTime, issues. `begin` and `seconds` are seconds after 09:00:00."""
    def at(total: int) -> str:
        return f"2026-01-01T{9 + total // 3600:02d}:{total % 3600 // 60:02d}:{total % 60:02d}.5Z"

    one = {"id": 1, "name": name, "status": status, "startTime": at(begin) if status not in ("skipped", "pending") else None, "finishTime": at(begin + seconds) if status not in ("skipped", "pending") else None, "issues": []}
    if message:
        one["issues"] = [{"issueType": "Warning", "message": "a warning first"}, {"issueType": "Error", "message": message}]
    return one


def attempt(status: str, tasks: list, job: str = "Agent job") -> dict:
    return {"status": status, "releaseDeployPhases": [{"id": 3, "name": "Run on agent", "deploymentJobs": [{"job": {"name": job}, "tasks": tasks}]}]}


def run(extract: int = 60, copy: int = 90, load: int = 120, copy_name: str = "Copy to share") -> list:
    return [task("Extract files", "succeeded", 0, extract), task(copy_name, "succeeded", extract, copy), task("Run load sql", "succeeded", extract + copy, load)]


def broken(message: str) -> list:
    return [task("Extract files", "succeeded", 0, 60), task("Copy to share", "succeeded", 60, 90), task("Run load sql", "failed", 150, 40, message)]


def release(ident: int, date: str, dev: list, ist: list) -> dict:
    return {"id": ident, "name": f"Release-{ident}", "createdOn": f"{date}T09:00:00Z", "releaseDefinition": {"id": 7, "name": "orders-release"},
            "environments": [{"id": ident * 10 + 1, "name": "DEV", "status": "succeeded", "deploySteps": dev}, {"id": ident * 10 + 2, "name": "IST", "status": "succeeded", "deploySteps": ist}]}


RELEASES = [
    release(52, "2026-11-20", [attempt("succeeded", run(copy=100, copy_name="Copy files"))], [attempt("succeeded", run(30, 30, 30, "Copy files"))]),  # the oldest: a step with another name
    release(53, "2026-11-24", [attempt("failed", broken(TIMEOUT)), attempt("succeeded", run())], [attempt("succeeded", run(30, 30, 30))]),
    release(54, "2026-11-27", [attempt("failed", broken(LOGIN))], []),  # IST never deployed
    release(55, "2026-11-30", [attempt("canceled", [task("Extract files", "succeeded", 0, 60), task("Copy to share", "canceled", 60, 20), task("Run load sql", "skipped", 0, 0)])], []),
    release(56, "2026-12-01", [attempt("failed", broken(TIMEOUT)), attempt("succeeded", run(load=130))], [attempt("succeeded", run(30, 30, 30))]),
    release(57, "2026-12-04", [attempt("succeeded", run(70, 90, 150))], [attempt("succeeded", run(30, 30, 30))]),
]
EMPTY = {"id": 8, "name": "fresh-release"}


class Server:
    def __init__(self) -> None:
        import http.server

        self.asked: list = []
        asked = self.asked

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - the name the server calls
                parts = urlsplit(self.path)
                asked.append("GET " + self.path)
                query = parse_qs(parts.query)
                top = int((query.get("$top") or ["50"])[0])
                if parts.path.endswith("/release/definitions"):
                    text = (query.get("searchText") or [""])[0].lower()
                    self.answer({"value": [one for one in ({"id": 7, "name": "orders-release"}, EMPTY) if text in one["name"]]})
                elif parts.path.endswith("/release/definitions/7"):
                    steps = [{"name": name, "enabled": name != "Old copy", "taskId": "t", "definitionType": "task", "inputs": {}} for name in ("Extract files", "Copy to share", "Old copy", "Run load sql")]
                    self.answer({"id": 7, "name": "orders-release", "environments": [{"id": 1, "name": "DEV", "rank": 1, "deployPhases": [{"name": "Run on agent", "workflowTasks": steps}]}]})
                elif parts.path.endswith("/release/releases"):
                    if (query.get("definitionId") or [""])[0] != "7":
                        self.answer({"value": []})
                    else:
                        newest_first = sorted(RELEASES, key=lambda one: -one["id"])[:top]
                        self.answer({"value": [{"id": one["id"], "name": one["name"], "createdOn": one["createdOn"]} for one in newest_first]})
                elif "/release/releases/" in parts.path:
                    found = [one for one in RELEASES if parts.path.endswith("/" + str(one["id"]))]
                    self.answer(found[0] if found else {"message": "no such release"}, 200 if found else 404)
                else:
                    self.answer({"message": "no such path " + parts.path}, 404)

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


HEAD = "release definition 7  orders-release: read 6 releases, 2026-11-20 to 2026-12-04"


class AdoReleaseHistory(HarnessTestCase):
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
        self.assertEqual([path for path in self.fake.asked if not path.startswith("GET")], [], "only GET requests")
        return done.stdout

    def test_the_overview_has_one_line_per_stage(self) -> None:
        lines = self.ok("release-history", "orders-release").splitlines()
        self.assertEqual(lines, [HEAD,
                                 "DEV  8 attempts: 4 succeeded, 3 failed, 1 cancelled, 0 not deployed  median 4m40s  failed most: Run load sql x3",
                                 "IST  6 attempts: 4 succeeded, 0 failed, 0 cancelled, 2 not deployed  median 1m30s"])

    def test_a_stage_lists_its_steps_with_their_failures(self) -> None:
        lines = self.ok("release-history", "7", "--stage", "dev").splitlines()
        self.assertEqual(lines, [HEAD, "stage DEV",
                                 "#1 Extract files  runs 8  failed 0  skipped 0  median 1m00s",
                                 "#2 Copy to share  runs 7  failed 0  skipped 0  median 1m30s",
                                 "#4 Run load sql  runs 7  failed 3  skipped 1  median 2m05s",
                                 "    Timeout expired: the load took longer than 30 minutes  x2  last Release-56, 2026-12-01",
                                 "    then: rerun succeeded 2 of 2 times",
                                 "    Login failed for user 'svc_load'  x1  last Release-54, 2026-11-27",
                                 "only in older releases",
                                 "  Copy files  runs 1  failed 0  skipped 0  median 1m40s",
                                 "#N is the step's number in the definition as it is now: `ado release-steps` and `ado step-set` count the same way."])

    def test_a_stage_that_never_failed_says_nothing_below_its_steps(self) -> None:
        lines = self.ok("release-history", "orders-release", "--stage", "IST").splitlines()
        self.assertEqual(lines[1:4], ["stage IST", "#1 Extract files  runs 4  failed 0  skipped 0  median 0m30s", "#2 Copy to share  runs 3  failed 0  skipped 0  median 0m30s"])
        self.assertEqual(lines[-2:], ["only in older releases", "  Copy files  runs 1  failed 0  skipped 0  median 0m30s"])
        self.assertFalse([line for line in lines if line.startswith("    ")])

    def test_top_limits_the_releases_read(self) -> None:
        out = self.ok("release-history", "7", "--top", "2")
        self.assertEqual(out.splitlines()[0], "release definition 7  orders-release: read 2 releases, 2026-12-01 to 2026-12-04")
        self.assertIn("DEV  3 attempts: 2 succeeded, 1 failed, 0 cancelled, 0 not deployed  median 4m55s  failed most: Run load sql x1", out)
        self.assertTrue(any("%24top=2" in path or "$top=2" in path for path in self.fake.asked))
        for number in ("0", "51"):
            done = self.ado("release-history", "7", "--top", number)
            self.assertEqual(done.returncode, 1)
            self.assertIn("between 1 and 50", done.stderr)

    def test_what_cannot_be_read_is_refused_clearly(self) -> None:
        for arguments, said in ((("release-history", "nothing-like-it"), "no release definition named nothing-like-it"),
                                (("release-history", "orders-release", "--stage", "PRD"), "releases read has the stage PRD; they have: DEV"),
                                (("release-history", "fresh-release"), "has no releases yet")):
            done = self.ado(*arguments)
            self.assertEqual(done.returncode, 1, arguments)
            self.assertIn(said, done.stderr)

    def test_out_writes_the_answer_into_a_file(self) -> None:
        said = self.ok("release-history", "7", "--stage", "DEV", "--out", "notes/history.txt")
        text = (self.root / "notes" / "history.txt").read_text(encoding="utf-8")
        self.assertEqual(said.strip(), f"wrote {len(text.splitlines())} lines to notes/history.txt")
        self.assertIn("#4 Run load sql", text)
        for path in (".harness/policies/made-by-out.json", ".github/hooks/x.json", "notes/../.harness/x.txt"):
            done = self.ado("release-history", "7", "--out", path)
            self.assertEqual(done.returncode, 1, path)
            self.assertIn("not into a folder of the harness", done.stderr)
            self.assertFalse((self.root / path).exists(), path)

    def test_json_gives_the_same_facts(self) -> None:
        found = json.loads(self.ok("--json", "release-history", "7"))
        self.assertEqual((found["releases"], found["from"], found["to"]), (6, "2026-11-20", "2026-12-04"))
        dev = found["stages"][0]
        self.assertEqual((dev["stage"], dev["attempts"], dev["failed"], dev["median_seconds"], dev["failed_most"]), ("DEV", 8, 3, 280.0, [{"step": "Run load sql", "count": 3}]))
        steps = json.loads(self.ok("release-history", "7", "--stage", "DEV", "--json"))["steps"]
        self.assertEqual([step["n"] for step in steps], ["#1", "#2", "#4"])  # as the definition counts them now: its step #3 is turned off and never ran
        self.assertEqual(steps[2]["failures"][0], {"message": "Timeout expired: the load took longer than 30 minutes", "count": 2, "last_release": "Release-56", "last_date": "2026-12-01", "rerun_got_through": 2, "rerun_of": 2})

    def test_it_is_listed_with_the_releases(self) -> None:
        self.assertIn("ado release-history <definition>", self.ok("help", "releases"))


class AdoReleaseHistoryGate(TaskCase):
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
        for line in ("ado release-history orders-release", "ado release-history 7 --top 50 --stage DEV", "ado release-history 7 --stage 'IST' --out notes/h.txt", "ado --conn ado --json release-history 7"):
            self.assertEqual(self.term(line), {}, line)
        self.assertEqual(approvals.pending(self.root, 50, file=approvals.ACTIONS), [])


if __name__ == "__main__":
    unittest.main()
