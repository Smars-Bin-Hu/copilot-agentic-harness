"""Why a release or a run failed (smars-beta, ado 0.6.0-smars.4): the log made short with no list of error words, `release-why`, `why`, `release-diff`, and that all of them are reads."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

from support import REPO, use_packs

from core import approvals
from taskcase import TaskCase

PACK = REPO / ".harness" / "toolpacks" / "ado"


def program() -> Any:
    loader = importlib.machinery.SourceFileLoader("ado_for_test_why", str(PACK / "bin" / "ado"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    made = importlib.util.module_from_spec(spec)
    was = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        loader.exec_module(made)
    finally:
        sys.dont_write_bytecode = was
    return made


ADO = program()
VIEW = ADO.ado_why.ado_logview
AT = "2026-12-02T09:00:01.1234567Z "


def log(*lines: str) -> str:
    return "\n".join(AT + line for line in lines) + "\n"


def noise(count: int = 400) -> List[str]:
    return [f"Processing file {n} of {count}: ok" for n in range(1, count + 1)]


def cleanup() -> List[str]:
    return [f"removed temp file {n}" for n in range(60)] + ["##[error]Process completed with exit code 1."]


class LogViewTests(unittest.TestCase):
    """The cause is there whatever the language writes: nothing in the program knows these formats."""

    def test_a_cause_with_no_error_word_far_from_the_end_is_shown(self) -> None:
        for cause in (["Msg 208, Level 16, State 1, Server s, Line 12", "Invalid object name 'dbo.orders_stage'."], ["ORA-00942: table or view does not exist"], ["The INSERT statement conflicted with the FOREIGN KEY constraint FK_orders"],
                      ["das Objekt ist nicht vorhanden: dbo.orders_stage"]):
            seen = VIEW.view(log(*noise(), *cause, *cleanup()))
            for line in cause:
                self.assertIn(line, seen["text"])
            self.assertLess(seen["shown"], 20)
            self.assertEqual(seen["over"], 0)

    def test_the_good_log_takes_the_background_away(self) -> None:
        steady = [f"check {name}: 12 rows, 0 errors" for name in ("orders", "customers", "stores", "regions", "returns", "stock")] + ["warning: this run has no error handler"]
        seen = VIEW.view(log(*steady, *noise(50), "column customer_id does not take an empty value", *cleanup()), log(*steady, *noise(70), *cleanup()[:-1]))
        self.assertTrue(seen["compared"])
        self.assertIn("+ column customer_id does not take an empty value", seen["text"])
        self.assertNotIn("check orders", seen["text"])
        self.assertEqual([line for line in seen["text"].splitlines() if "error handler" in line], [])
        self.assertIn("also in the log of the success", seen["text"])

    def test_a_number_that_says_something_else_is_not_background(self) -> None:
        """The review of 2026-12-13: `Rows loaded: 0` was hidden as "also in the log of the success"."""
        good = log("start", "Rows loaded: 48211", "HTTP status 200", "took 12 s", "at 10:02:11 id 0f9e8d7c6b5a", "Waiting for lock on dbo.orders (try 1)", "done")
        seen = VIEW.view(log("start", "Rows loaded: 0", "HTTP status 403", "took 31 s", "at 11:40:09 id 77aa88bb99cc", *(f"Waiting for lock on dbo.orders (try {n})" for n in range(1, 401)), "##[error]exit 1"), good)
        self.assertIn("~ Rows loaded: 0   [the success says: Rows loaded: 48211]", seen["text"])
        self.assertIn("~ HTTP status 403", seen["text"])
        self.assertIn("[400 lines like this, 1 in the success]", seen["text"])
        self.assertNotIn("~ took", seen["text"])  # a time, an id: another one in every run
        self.assertNotIn("~ at", seen["text"])

    def test_a_number_that_stands_out_among_its_own_kind(self) -> None:
        for good in ("", log(*(f"table {n} loaded, rows: {4000 + n}" for n in range(40)))):
            for rows in ([5000] * 39, [4000 + 7 * n for n in range(39)]):
                lines = [f"table {n} loaded, rows: {count}" for n, count in enumerate(rows)]
                lines[20] = "table 20 loaded, rows: 0"
                self.assertIn("~ table 20 loaded, rows: 0", VIEW.view(log(*lines, "##[error]exit 1"), good)["text"])

    def test_lines_of_a_kind_of_which_none_is_shown_are_not_called_shown(self) -> None:
        text = log(*(f"word{chr(97 + a)}{chr(97 + b)} told once" for a in range(15) for b in range(15)), *(f"retry {n}: connection refused" for n in range(60)), *(f"tail{chr(97 + a)}{chr(97 + b)} told once" for a in range(15) for b in range(15)))
        seen = VIEW.view(text)
        self.assertNotIn("connection refused", seen["text"])
        self.assertEqual(seen["over"], seen["total"] - seen["shown"])

    def test_every_line_is_shown_or_counted(self) -> None:
        import re

        text = log(*(f"step {'abcdefghij'[n % 10]}{'klmnopqrst'[n // 10 % 10]}{'uvwxyzabcd'[n // 100 % 10]} did its part" for n in range(900)), *cleanup())
        for good in ("", log("another log")):
            seen = VIEW.view(text, good)
            self.assertLessEqual(seen["shown"], VIEW.LINES)
            shown = [int(match.group(1)) for match in re.finditer(r"^ *(\d+)[+ ] ", seen["text"], re.MULTILINE)]
            gaps = [(int(match.group(1)), int(match.group(2) or match.group(1))) for match in re.finditer(r"\.\.\. lines? (\d+)(?:-(\d+))? left out", seen["text"])]
            covered = set(shown)
            for low, high in gaps:
                covered |= set(range(low, high + 1))
            self.assertEqual(covered, set(range(1, seen["total"] + 1)))
            self.assertGreater(seen["over"], 700)
            self.assertIn("OVER THE LIMIT, not read", seen["text"])

    def test_a_long_line_keeps_both_ends(self) -> None:
        seen = VIEW.view(log("Deploy stopped: " + "x" * 3000 + " ROOT: column CustomerId takes no null"))
        self.assertIn("ROOT: column CustomerId takes no null", seen["text"])
        self.assertIn("characters left out", seen["text"])

    def test_an_empty_log_and_a_log_like_the_good_one(self) -> None:
        self.assertEqual(VIEW.view("")["total"], 0)
        same = VIEW.view(log(*noise(5)), log(*noise(9)))
        self.assertEqual(same["new"], 0)


def task(ident: int, name: str, status: str, message: str = "") -> Dict[str, Any]:
    return {"id": ident, "name": name, "status": status, "issues": [{"issueType": "Error", "message": message}] if message else []}


def attempt(number: int, phase: int, tasks: List[Dict[str, Any]], status: str) -> Dict[str, Any]:
    return {"id": phase, "attempt": number, "status": status, "releaseDeployPhases": [{"id": phase, "name": "Agent job", "deploymentJobs": [{"job": {"name": "Agent job"}, "tasks": tasks}]}]}


def steps(arguments: str = "--sql load.sql --db $(TargetDb)", extra: bool = False) -> List[Dict[str, Any]]:
    tasks = [{"taskId": "a", "version": "1.*", "name": "Extract files", "enabled": True, "inputs": {}}, {"taskId": "b", "version": "1.*", "name": "Old copy", "enabled": False, "inputs": {}},
             {"taskId": "c", "version": "1.*", "name": "Run load sql", "enabled": True, "inputs": {"scriptPath": "framework/run.py", "arguments": arguments}}]
    return [{"name": "Agent job", "workflowTasks": tasks + ([{"taskId": "d", "version": "1.*", "name": "Grant rights", "enabled": True, "inputs": {}}] if extra else [])}]


def release(ident: int, status: str, attempts: List[Dict[str, Any]], build: int, snapshot: Optional[List[Dict[str, Any]]] = None, value: str = "Orders") -> Dict[str, Any]:
    return {"id": ident, "name": f"Release-{ident}", "createdOn": f"2026-12-{ident - 50:02d}T08:00:00Z", "releaseDefinition": {"id": 7, "name": "orders-release"}, "variables": {"Notify": {"value": "team"}},
            "artifacts": [{"alias": "_orders", "type": "Build", "definitionReference": {"version": {"id": str(build), "name": f"b.{build}"}, "branch": {"name": "refs/heads/main"}}}],
            "environments": [{"id": ident * 10, "name": "IST", "status": status, "deploySteps": attempts, "deployPhasesSnapshot": snapshot or steps(),
                              "variables": {"TargetDb": {"value": value}, "Key": {"value": None, "isSecret": True}}}]}


class FakeAdo:
    """Answers by path; only GET is there."""

    api = rm = "https://ado.example/acme/demo/_apis/"
    org_url = "https://ado.example/acme"

    def __init__(self, releases: List[Dict[str, Any]], logs: Dict[str, str], more: Optional[Dict[str, Any]] = None) -> None:
        self.releases, self.logs, self.more, self.asked = {one["id"]: one for one in releases}, logs, more or {}, []

    def call(self, method: str, url: str, params: Any = None, text: bool = False, **_more: Any) -> Any:
        assert method == "GET", method
        path = urlsplit(url).path.split("/_apis/")[1]
        self.asked.append((path, params or {}))
        if path in self.more:
            found = self.more[path]
            if isinstance(found, Exception):
                raise found
            return found
        if path == "release/releases":
            return {"value": sorted(self.releases.values(), key=lambda one: -one["id"])}
        if path in self.logs:
            return self.logs[path]
        parts = path.split("/")
        if parts[:2] == ["release", "releases"] and len(parts) == 3 and int(parts[2]) in self.releases:
            return self.releases[int(parts[2])]
        raise ADO.Stop(f"Azure DevOps said 404: {path}")


def log_path(ident: int, phase: int, number: int) -> str:
    return f"release/releases/{ident}/environments/{ident * 10}/deployPhases/{phase}/tasks/{number}/logs"


EXIT = "The process ended with exit code 1"


def good(ident: int, build: int) -> Dict[str, Any]:
    return release(ident, "succeeded", [attempt(1, 1, [task(1, "Extract files", "succeeded"), task(3, "Run load sql", "succeeded")], "succeeded")], build)


def bad(ident: int, build: int, **more: Any) -> Dict[str, Any]:
    return release(ident, "rejected", [attempt(1, 1, [task(1, "Extract files", "succeeded"), task(3, "Run load sql", "failed", EXIT)], "failed")], build, **more)


GOOD_LOG = log("start", *noise(30), "load finished", *cleanup()[:-1])
BAD_LOG = log("start", *noise(12), "Invalid object name 'dbo.orders_stage'.", *cleanup())


def args(**values: Any) -> Any:
    return types.SimpleNamespace(**{"json": False, "env": "", "out": "", "other": "", "tail": None, **values})


class ReleaseWhyTests(unittest.TestCase):
    def test_the_failed_step_its_inputs_and_what_is_new_in_its_log(self) -> None:
        ado = FakeAdo([good(52, 900), bad(53, 901)], {log_path(52, 1, 3): GOOD_LOG, log_path(53, 1, 3): BAD_LOG})
        out = ADO.ado_why.release_why(ado, args(id="53"))
        self.assertIn("✗ IST > Agent job > Run load sql", out)
        self.assertIn("#3 Run load sql", out)  # counted with the step that is off, as release-steps does
        self.assertIn("arguments = --sql load.sql", out)
        self.assertIn("+ Invalid object name 'dbo.orders_stage'.", out)
        self.assertIn("in release 52, the last in which IST succeeded", out)
        self.assertIn('ado release-diff 53 --env "IST"', out)
        facts = json.loads(ADO.ado_why.release_why(ado, args(id="53", json=True)))["failed"][0]
        self.assertEqual((facts["step"], facts["errors"], facts["not_shown"]), ("#3", [EXIT], 0))

    def test_a_release_that_never_went_well_before_says_so(self) -> None:
        out = ADO.ado_why.release_why(FakeAdo([bad(52, 900), bad(53, 901)], {log_path(53, 1, 3): BAD_LOG}), args(id="53"))
        self.assertIn("IST succeeded in none of the 1 releases read before this one", out)
        self.assertIn("Invalid object name", out)

    def test_a_later_release_that_went_well_is_not_the_base(self) -> None:
        out = ADO.ado_why.release_why(FakeAdo([bad(53, 901), good(54, 902)], {log_path(53, 1, 3): BAD_LOG, log_path(54, 1, 3): GOOD_LOG}), args(id="53"))
        self.assertNotIn("release 54", out)

    def test_two_attempts_with_one_message_and_two_causes(self) -> None:
        one = bad(53, 901)
        one["environments"][0]["deploySteps"].append(attempt(2, 2, [task(1, "Extract files", "succeeded"), task(3, "Run load sql", "failed", EXIT)], "failed"))
        logs = {log_path(52, 1, 3): GOOD_LOG, log_path(53, 1, 3): log("start", "the transaction was chosen as the deadlock victim", *cleanup()), log_path(53, 2, 3): log("start", "a duplicate key in dbo.orders", *cleanup())}
        out = ADO.ado_why.release_why(FakeAdo([good(52, 900), one], logs), args(id="53"))
        self.assertIn("ANOTHER log than the one below", out)
        self.assertLess(out.index("deadlock victim"), out.index("a duplicate key in dbo.orders"))
        self.assertIn("(attempt 2)", out)
        logs[log_path(53, 1, 3)] = logs[log_path(53, 2, 3)]
        self.assertIn("its log has no kind of line that the log below has not", ADO.ado_why.release_why(FakeAdo([good(52, 900), one], logs), args(id="53")))

    def test_two_attempts_that_differ_only_in_a_number(self) -> None:
        one = bad(53, 901)
        one["environments"][0]["deploySteps"].append(attempt(2, 2, [task(3, "Run load sql", "failed", EXIT)], "failed"))
        logs = {log_path(52, 1, 3): GOOD_LOG, log_path(53, 1, 3): log("start", "HTTP status 500"), log_path(53, 2, 3): log("start", "HTTP status 403")}
        out = ADO.ado_why.release_why(FakeAdo([good(52, 900), one], logs), args(id="53"))
        self.assertIn("~ HTTP status 500   [the log below says: HTTP status 403]", out)
        del logs[log_path(53, 2, 3)]
        self.assertIn("the two are not compared", ADO.ado_why.release_why(FakeAdo([good(52, 900), one], logs), args(id="53")))

    def test_a_rerun_that_passed_still_shows_the_failure_before_it(self) -> None:
        one = bad(53, 901)
        one["environments"][0]["status"] = "succeeded"
        one["environments"][0]["deploySteps"].append(attempt(2, 2, [task(3, "Run load sql", "succeeded")], "succeeded"))
        out = ADO.ado_why.release_why(FakeAdo([good(52, 900), one], {log_path(53, 1, 3): BAD_LOG}), args(id="53"))
        self.assertIn("attempt 2: succeeded", out)
        self.assertIn("(the last attempt: succeeded; below is the last one that failed)", out)
        self.assertIn("Invalid object name", out)

    def test_the_last_attempt_failed_before_any_task(self) -> None:
        one = bad(53, 901)
        one["environments"][0]["deploySteps"].append(dict(attempt(2, 2, [], "failed"), issues=[{"message": "No agent could be found in pool data-agents"}]))
        out = ADO.ado_why.release_why(FakeAdo([good(52, 900), one], {log_path(53, 1, 3): BAD_LOG}), args(id="53"))
        self.assertIn("error: No agent could be found in pool data-agents", out)
        self.assertIn("the last attempt FAILED before a task did", out)

    def test_two_steps_of_one_name_are_held_against_their_own_twin(self) -> None:
        def twice(status: str, message: str = "") -> List[Dict[str, Any]]:
            return [task(3, "Run load sql", "succeeded"), task(4, "Run load sql", status, message)]

        logs = {log_path(52, 1, 3): log("the first script"), log_path(52, 1, 4): log("the second script"), log_path(53, 1, 4): log("the second script", "no such column")}
        before, now = release(52, "succeeded", [attempt(1, 1, twice("succeeded"), "succeeded")], 900), release(53, "rejected", [attempt(1, 1, twice("failed", EXIT), "failed")], 901)
        out = ADO.ado_why.release_why(FakeAdo([before, now], logs), args(id="53"))
        self.assertIn("+ no such column", out)
        self.assertNotIn("+ the second script", out)
        before["environments"][0]["deploySteps"] = [attempt(1, 1, twice("succeeded")[:1], "succeeded")]
        self.assertIn("2 steps of this name, release 52 had 1: not compared", ADO.ado_why.release_why(FakeAdo([before, now], logs), args(id="53")))

    def test_an_input_with_the_name_of_a_secret_is_not_printed(self) -> None:
        now = bad(53, 901)
        now["environments"][0]["deployPhasesSnapshot"][0]["workflowTasks"][2]["inputs"].update(SqlPassword="typed-by-hand", apiToken="$(Token)", connectionString="Server=s;Password=typed-by-hand;Database=d", script="run --token typed-by-hand --pwd $(Pwd)")
        ado = FakeAdo([good(52, 900), now], {log_path(53, 1, 3): BAD_LOG}, {"build/changes": {"value": []}})
        both = ADO.ado_why.release_why(ado, args(id="53")) + ADO.ado_why.release_diff(ado, args(id="53", env="IST"))
        self.assertNotIn("typed-by-hand", both)
        self.assertIn("apiToken = $(Token)", both)

    def test_a_stage_that_failed_with_no_failed_task(self) -> None:
        one = release(53, "rejected", [dict(attempt(1, 1, [], "failed"), issues=[{"message": "No agent could be found in pool data-agents"}])], 901)
        self.assertIn("No agent could be found in pool data-agents", ADO.ado_why.release_why(FakeAdo([one], {}), args(id="53")))

    def test_a_log_that_cannot_be_read_is_said(self) -> None:
        out = ADO.ado_why.release_why(FakeAdo([good(52, 900), bad(53, 901)], {}), args(id="53"))
        self.assertIn("(no log: Azure DevOps said 404", out)
        out = ADO.ado_why.release_why(FakeAdo([good(52, 900), bad(53, 901)], {log_path(53, 1, 3): BAD_LOG}), args(id="53"))
        self.assertIn("the log of release 52, the last in which IST succeeded, could not be read", out)

    def test_out_keeps_the_whole_log_and_only_in_the_folder_it_runs_in(self) -> None:
        ado = FakeAdo([good(52, 900), bad(53, 901)], {log_path(53, 1, 3): BAD_LOG})
        was = os.getcwd()
        with tempfile.TemporaryDirectory() as folder:
            os.chdir(folder)
            try:
                ADO.ado_why.release_why(ado, args(id="53", out="RUNS/ADO"))
                self.assertEqual((Path(folder) / "RUNS/ADO/release-53-IST-task-3.txt").read_text(encoding="utf-8"), BAD_LOG)
                again = ADO.ado_why.release_why(ado, args(id="53", out="RUNS/ADO"))  # a second time, outside .workspace: not over the first, and the answer is given all the same
                self.assertIn("NOT kept", again)
                self.assertIn("there already", again)
                self.assertIn("Invalid object name", again)
                for _time in range(2):  # the task folder takes it again
                    ADO.ado_why.release_why(ado, args(id="53", out=".workspace/sandbox/tasks/t/RUNS/ADO"))
                for wrong in ("conftest.py", ".husky/pre-commit", "package.json", ".gitignore"):
                    with self.assertRaises(ADO.Stop, msg=wrong):
                        ADO.out_file(wrong)
                for wrong in (".harness/policies", "../elsewhere", ".github"):
                    self.assertIn("NOT kept", ADO.ado_why.release_why(ado, args(id="53", out=wrong)), wrong)
                    self.assertFalse((Path(folder) / wrong).exists(), wrong)
                for wrong in (".harness/policies/gate.json", "../x.txt"):
                    with self.assertRaises(ADO.Stop, msg=wrong):
                        ADO.show_log("a line", types.SimpleNamespace(out=wrong, lines="", grep="", tail=0, json=False), "the log", "")
            finally:
                os.chdir(was)

    def test_lines_of_a_log_carry_the_same_numbers(self) -> None:
        out = ADO.ado_why.lines_of(BAD_LOG, "13-15", "the log")
        self.assertIn("    14  Invalid object name 'dbo.orders_stage'.", out)
        for wrong in ("0-3", "9-2", "x", "900"):
            with self.assertRaises(ADO.Stop, msg=wrong):
                ADO.ado_why.lines_of(BAD_LOG, wrong, "the log")


class ReleaseDiffTests(unittest.TestCase):
    COMMITS = [{"id": "7c1e90ab11", "message": "Rename the stage table\n\nmore", "author": {"displayName": "Ana Dev"}, "timestamp": "2026-12-03T06:00:00Z"}]

    def diff(self, now: Dict[str, Any], more: Any = None, **options: Any) -> str:
        return ADO.ado_why.release_diff(FakeAdo([good(52, 900), now], {}, {"build/changes": more if more is not None else {"value": self.COMMITS}}), args(**{"id": "53", "env": "ist", **options}))

    def test_commits_steps_and_variable_names(self) -> None:
        out = self.diff(bad(53, 901, snapshot=steps("--sql load.sql --db Orders_QA", extra=True), value="hidden-value"))
        self.assertIn("_orders: b.900 -> b.901", out)
        self.assertIn("7c1e90ab", out)
        self.assertIn("-> --sql load.sql --db Orders_QA", out)
        self.assertIn("+ #4 Grant rights", out)
        self.assertIn("IST: TargetDb: another value", out)
        self.assertNotIn("hidden-value", out)
        self.assertIn("IST: Key: a secret, cannot be compared", out)

    def test_nothing_different_is_said_and_what_was_not_compared_too(self) -> None:
        out = self.diff(bad(53, 900))
        self.assertIn("_orders: the same (b.900)", out)
        self.assertIn("the same steps, with the same inputs and settings", out)
        self.assertIn("not compared: the data, the servers, permissions", out)

    def test_commits_that_cannot_be_read_are_not_no_commits(self) -> None:
        out = self.diff(bad(53, 901), ADO.Stop("Azure DevOps said 500: no"))
        self.assertIn("the commits could not be read", out)
        self.assertNotIn("names no commit", out)
        self.assertIn("names no commit between", self.diff(bad(53, 901), {"value": []}))

    def test_settings_of_the_job_and_of_a_step_are_compared_too(self) -> None:
        snapshot = steps()
        snapshot[0]["deploymentInput"] = {"queueId": 14, "demands": []}
        snapshot[0]["workflowTasks"][2].update(timeoutInMinutes=5, environment={"MODE": "hidden-value"})
        out = self.diff(bad(53, 900, snapshot=snapshot))
        for line in ("~ job Agent job: deploymentInput.queueId: (not set) -> 14", "~ #3 Run load sql: timeoutInMinutes: (not set) -> 5", "~ #3 Run load sql: environment.MODE: another value"):
            self.assertIn(line, out)
        self.assertNotIn("hidden-value", out)
        self.assertNotIn("the same steps", out)

    def test_an_artifact_of_another_source_or_with_no_version(self) -> None:
        now = bad(53, 901)
        now["artifacts"][0]["definitionReference"]["definition"] = {"id": "99", "name": "other-build"}
        out = self.diff(now)
        self.assertIn("from ANOTHER source", out)
        self.assertNotIn("7c1e90ab", out)
        now["artifacts"][0]["definitionReference"] = {}
        self.assertIn("gives no version for it here: not compared", self.diff(now))

    def test_an_older_build_is_called_older(self) -> None:
        self.assertIn("an OLDER build than the good one", self.diff(bad(53, 899)))

    def test_no_good_release_and_a_release_named_by_hand(self) -> None:
        ado = FakeAdo([bad(52, 900), bad(53, 901)], {}, {"build/changes": {"value": []}})
        with self.assertRaisesRegex(ADO.Stop, "succeeded in none of the 1 releases.*--with"):
            ADO.ado_why.release_diff(ado, args(id="53", env="IST"))
        self.assertIn("against release 52 (rejected", ADO.ado_why.release_diff(ado, args(id="53", env="IST", other="52")))

    def test_steps_azure_devops_did_not_give_are_not_the_same_steps(self) -> None:
        now = bad(53, 901)
        now["environments"][0]["deployPhasesSnapshot"] = []
        self.assertIn("gave no steps for this release: not compared", self.diff(now))


class RunWhyTests(unittest.TestCase):
    def test_a_run_is_held_against_the_last_good_run_of_its_branch(self) -> None:
        def records(result: str) -> Dict[str, Any]:
            return {"records": [{"id": "j", "type": "Job", "name": "Build"}, {"id": "t", "parentId": "j", "type": "Task", "name": "Compile", "result": result, "log": {"id": 6}, "issues": [{"type": "error", "message": EXIT}] if result == "failed" else []}]}

        more = {"build/builds/9": {"id": 9, "queueTime": "2026-12-03T05:00:00Z", "result": "failed", "sourceBranch": "refs/heads/main", "definition": {"id": 5, "name": "orders-ci"}}, "build/builds/9/timeline": records("failed"), "build/builds/8/timeline": records("succeeded"),
                "build/builds": {"value": [{"id": 12}, {"id": 8}, {"id": 7}]}, "build/builds/9/logs/6": BAD_LOG, "build/builds/8/logs/6": GOOD_LOG}
        ado = FakeAdo([], {}, more)
        out = ADO.ado_why.run_why(ado, args(id="9"))
        self.assertIn("✗ Build > Compile", out)
        self.assertIn("+ Invalid object name", out)
        self.assertIn("in run 8, the last good one", out)  # not run 12: it came after
        self.assertIn("ado log 9 6 --lines A-B", out)
        self.assertEqual([(query.get("branchName"), query.get("maxTime")) for path, query in ado.asked if path == "build/builds"], [("refs/heads/main", "2026-12-03T05:00:00Z")])  # not only the 20 newest of all
        for number, result in ((9, "failed"), (8, "succeeded")):  # two tasks of one name: the first failed, the second did not run
            more[f"build/builds/{number}/timeline"]["records"] = [{"id": "j", "type": "Job", "name": "Build"}, {"id": "t", "parentId": "j", "order": 1, "type": "Task", "name": "Compile", "result": result, "log": {"id": 6}},
                                                                  {"id": "u", "parentId": "j", "order": 2, "type": "Task", "name": "Compile", "result": "skipped" if number == 9 else "succeeded", "log": {"id": 7}}]
        more["build/builds/8/logs/7"] = log("another script")
        self.assertNotIn("+ start", ADO.ado_why.run_why(ado, args(id="9")))
        more["build/builds"] = {"value": []}
        self.assertIn("no run of this branch succeeded before it", ADO.ado_why.run_why(ado, args(id="9")))


class GateTests(TaskCase):
    def setUp(self) -> None:
        super().setUp()
        use_packs(self.root, "ado")
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {"ado": {"type": "azure-devops", "env": "none", "org": "acme", "project": "demo"}}}), encoding="utf-8")

    def term(self, command: str) -> Any:
        from support import pre_tool

        data = pre_tool("sess-main", "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        return self.hook(data)

    def test_the_reads_run_and_a_write_beside_them_is_still_held(self) -> None:
        self.new()
        for line in ("ado release-diff 53 --env IST", "ado --json release-diff 53 --env 'IST' --with 50", "ado release-why 53 --env IST", "ado release-log 53 --env IST --task \"Run load sql\" --attempt 1 --lines 3-9"):
            self.assertEqual(self.term(line), {}, line)
        self.assertEqual(approvals.pending(self.root, 50, file=approvals.ACTIONS), [])
        for line in ("ado release-diff 53 --env IST; ado deploy 53 --env IST", "ado release-diff 53 --env $(ado deploy 53 --env IST)"):
            self.assertNotEqual(self.term(line), {}, line)


if __name__ == "__main__":
    unittest.main()
