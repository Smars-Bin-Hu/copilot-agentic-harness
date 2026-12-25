"""smars-beta 2.0.18: the `ssis` tool pack through the real hook. `ssis` rides on the connections of the `sqlserver` pack (`"uses": "sqlserver"` in its type): a deploy names one connection's
server with `--server`, waits for the person on DEV and IST (or runs when they opened that connection for the task), and is refused on QAT and PROD, on a server that is no connection, and
when the agent calls the deploy programs around it (`ISDeploymentWizard`, `dtutil`)."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import unittest
from typing import Any, Dict
from unittest import mock

import support  # noqa: F401 - the engine on sys.path
from support import pre_tool, use_packs
from taskcase import NAME, SESSION, TASK, TaskCase

from core import approvals, config, connections, toolpacks
from modules.task import boardserve, taskdesk

PROJECT = f"{TASK}/DEV/etl/src/Etl/Etl.dtproj"  # 2.0.20: the project as the task has it
TO = "/SSISDB/Sales/Etl"


def deploy(server: str, extra: str = "") -> str:
    return f"ssis deploy --server {server} --project {PROJECT} --to {TO}{extra}"


class SsisCase(TaskCase):
    def setUp(self) -> None:
        super().setUp()
        use_packs(self.root, "sqlserver", "ssis")
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {
            "sales-dev": {"type": "sqlserver", "env": "dev", "host": "localhost", "port": "14332", "auth": "windows"},
            "sales-ist": {"type": "sqlserver", "env": "ist", "host": "localhost", "port": "14333", "auth": "windows"},
            "sales-qat": {"type": "sqlserver", "env": "qat", "host": "localhost", "port": "14334", "auth": "windows", "access": "read-only"},
            "sales-prod": {"type": "sqlserver", "env": "prod", "host": "localhost", "port": "14339", "auth": "windows"}}}), encoding="utf-8")
        self.new()
        self.board = boardserve.Board(self.root, False, 8797, ["task allow", "approve-action", "dismiss action"])

    def term(self, command: str) -> Dict[str, Any]:
        data = pre_tool(SESSION, "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        return self.hook(data)

    def pending(self) -> int:
        return len(approvals.pending(self.root, 10, file=approvals.ACTIONS))

    def runs(self, command: str) -> None:
        self.assertEqual(self.term(command), {}, command)

    def held(self, command: str) -> Dict[str, Any]:
        before = self.pending()
        out = self.term(command)
        self.assertEqual(out.get("permissionDecision"), "deny", command)
        self.assertEqual(self.pending(), before + 1, f"held on a card: {command}")
        return approvals.pending(self.root, 10, file=approvals.ACTIONS)[-1]

    def refused(self, command: str) -> str:
        before = self.pending()
        out = self.term(command)
        self.assertEqual(out.get("permissionDecision"), "deny", command)
        self.assertEqual(self.pending(), before, f"refused, nothing to approve: {command}")
        return out["permissionDecisionReason"]

    def stopped(self, command: str) -> str:
        """Not let through: refused or (1.9.48, the gate is not sure) a card."""
        out = self.term(command)
        self.assertEqual(out.get("permissionDecision"), "deny", command)
        return out["permissionDecisionReason"]

    def open(self, alias: str, code: str) -> None:
        with mock.patch.object(boardserve.Board, "idle", return_value=False):
            self.board.act("task allow", NAME, "act", code=code, env_name=alias, who="on")


class RiderTests(SsisCase):
    def test_the_rider_is_no_connection_type_and_makes_one_system_per_connection(self) -> None:
        self.assertNotIn("ssis", connections.types(self.root))
        self.assertIn("ssis", connections.riders(self.root))
        systems = config.load_policy(self.root, "tools")["systems"]
        for alias in ("sales-dev", "sales-ist", "sales-qat", "sales-prod"):
            self.assertEqual(systems[f"{alias}__ssis"]["base"], alias)
            self.assertNotIn("access", systems[f"{alias}__ssis"])  # a read-only QAT connection opens for its reads, never for a deploy
            self.assertNotIn("needs", systems[f"{alias}__ssis"])

    def test_the_pack_checks_clean(self) -> None:
        self.assertEqual(toolpacks.check_folder(self.root, self.root / ".harness" / "toolpacks" / "ssis")["problems"], [])

    def test_a_type_with_uses_needs_no_auth_but_a_program_and_a_match(self) -> None:
        self.assertEqual(connections.type_problems({"type": "x", "uses": "sqlserver", "cli": ["x"], "match": "--server {host}"}), [])
        self.assertTrue(connections.type_problems({"type": "x", "uses": "sqlserver", "cli": ["x"]}))
        self.assertTrue(connections.type_problems({"type": "x", "uses": "sqlserver", "cli": ["x"], "match": "m", "auth": {"a": {"identity": "env"}}}))
        self.assertTrue(connections.type_problems({"type": "x", "uses": "x", "cli": ["x"], "match": "m"}))


class DeployTests(SsisCase):
    def test_a_deploy_on_dev_and_ist_waits_on_a_card_that_says_what_goes_where(self) -> None:
        for server in ("localhost,14332", "localhost,14333", "tcp:LOCALHOST:14332"):
            card = self.held(deploy(server))
            self.assertIn("deploy", card["command"])
        text = json.dumps(approvals.pending(self.root, 10, file=approvals.ACTIONS)[0], ensure_ascii=False)
        self.assertIn(TO, text)
        kind = json.loads((Path(toolpacks.__file__).resolve().parents[2] / "toolpacks" / "ssis" / "types" / "ssis.json").read_text(encoding="utf-8"))
        said = taskdesk.call_words(deploy("localhost,14332"), kind, self.root)["say"]
        self.assertTrue(PROJECT in said and TO in said and said.index(PROJECT) < said.index(TO), said)  # the card's title, in either language: which project of the task goes where

    def test_an_opened_dev_connection_lets_the_deploy_run(self) -> None:
        code = self.held(deploy("localhost,14332"))["code"]
        self.open("sales-dev", code)
        self.runs(deploy("localhost,14332"))
        self.held(deploy("localhost,14333"))  # IST is another connection: not opened

    def test_opening_the_sqlserver_connection_opens_the_deploy_too(self) -> None:
        before = self.pending()
        self.term('sqlcmd -S localhost,14332 -C -Q "UPDATE t SET a = 1 WHERE b = 2"')
        self.assertEqual(self.pending(), before + 1)
        self.open("sales-dev", approvals.pending(self.root, 10, file=approvals.ACTIONS)[-1]["code"])
        self.runs(deploy("localhost,14332"))

    def test_qat_and_prod_are_refused(self) -> None:
        self.refused(deploy("localhost,14334"))
        self.refused(deploy("localhost,14339"))

    def test_a_read_only_qat_connection_opened_for_reads_does_not_open_a_deploy(self) -> None:
        from core import tasks

        path = tasks.state_file(self.root, TASK)
        data = json.loads(path.read_text(encoding="utf-8"))
        data["allow_conn"] = {"sales-qat": {"env": "qat"}}
        path.write_text(json.dumps(data), encoding="utf-8")
        self.runs('sqlcmd -S localhost,14334 -C -Q "SELECT 1"')
        self.refused(deploy("localhost,14334"))

    def test_a_deploy_to_the_other_address_of_a_server_is_judged_as_to_its_connection(self) -> None:
        path = self.root / ".harness/policies/connections.company.json"
        listed = json.loads(path.read_text(encoding="utf-8"))
        for alias, name in (("sales-dev", "salesdev01.example.local"), ("sales-prod", "salesprd01.example.local")):
            listed["connections"][alias]["other_hosts"] = [name]
        path.write_text(json.dumps(listed), encoding="utf-8")
        code = self.held(deploy("salesdev01.example.local,14332"))["code"]
        self.refused(deploy("salesprd01.example.local,14339"))
        self.stopped(deploy("other01.example.local,14332"))
        self.open("sales-dev", code)
        self.runs(deploy("salesdev01.example.local,14332"))
        self.refused(deploy("salesprd01.example.local,14339"))

    def test_a_server_that_is_no_connection_or_none_is_refused_with_the_way(self) -> None:
        for command in (deploy("db.example.com,1433"), deploy("127.0.0.1,14332"), f"ssis deploy --project {PROJECT} --to {TO}",
                        deploy("localhost,14332") + " --server localhost,14333", "ssis deploy --server $SRV --project x.dtproj --to /SSISDB/a/b"):
            self.assertIn("harness connections find", self.stopped(command), command)

    def test_help_needs_no_server_and_an_unknown_command_is_refused(self) -> None:
        self.runs("ssis --help")
        self.refused("ssis publish --server localhost,14332")

    def test_the_deploy_programs_around_it_are_refused_with_the_way(self) -> None:
        for command in ("ISDeploymentWizard.exe /Silent /SourcePath:x.ispac /DestinationServer:localhost,14332 /DestinationPath:/SSISDB/Sales/Etl",
                        '"C:\\Program Files\\Microsoft SQL Server\\160\\DTS\\Binn\\ISDeploymentWizard.exe" /S /SP:x.ispac',
                        "isdeploymentwizard /Silent", "dtutil /FILE x.dtsx /COPY SQL;x", "devenv.com Etl.sln /Deploy Development", "devenv Etl.sln /deploy", "SSISDeploy.exe -s:Etl.ispac -d:catalog;/SSISDB/Sales;prodbox",
                        '"C:\\VS\\Common7\\IDE\\devenv.exe" Etl.dtproj /Build Development'):
            self.assertIn("ssis deploy", self.stopped(command), command)


class NoConnectionTests(TaskCase):
    def test_with_no_sqlserver_connection_a_deploy_is_refused_and_names_sqlserver(self) -> None:
        use_packs(self.root, "sqlserver", "ssis")
        self.new()
        data = pre_tool(SESSION, "run_in_terminal", {"command": deploy("localhost,14332"), "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        out = self.hook(data)
        self.assertEqual(out.get("permissionDecision"), "deny")
        self.assertIn("sqlserver", out["permissionDecisionReason"])


if __name__ == "__main__":
    unittest.main()
