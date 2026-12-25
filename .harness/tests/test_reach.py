"""Can the agent reach each environment from VS Code (1.7.9): the probes at the start of a chat, the agent's own calls, and what the board shows."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import support  # noqa: F401 - puts the engine on the path
from support import HarnessTestCase, post_tool, put_type

from core import reach, systems as outside

GOOD = f"{sys.executable} -c \"print('CORP\\\\me')\""
SYSTEMS = {"sql": {"reach": {"cli": "sqlcmd"}, "env_from": [{"pattern": "dev", "env": "dev"}, {"pattern": "ist", "env": "ist"}],
                   "needs": {"probes": {"dev": GOOD, "ist": GOOD}, "expect": r"^(CORP\\\S+)", "denied": "Login failed|TCP Provider", "launch": "Start VS Code with start-vscode.cmd."}}}

ROWS = "n\n-\n4\n(1 row affected)"
TYPES = Path(__file__).resolve().parents[1] / "toolpacks"


def ended(output: str, code: int = 0) -> str:
    """What the hook gets of a terminal call: the output, then the host's line with the exit code (recorded, PostToolUse.Bash.exit1.json)."""
    return f"{output}\n<shellId: 5 completed with exit code {code}>"


def run(command: str):
    return outside.run_probe(command)


class ReachTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())

    def states(self):
        return {line["env"]: (line["state"], line["who"]) for line in reach.view(self.root, SYSTEMS)}

    def test_a_probe_per_environment_and_the_account_the_pack_captures(self) -> None:
        self.assertEqual(outside.validate(SYSTEMS), [])
        self.assertEqual(self.states(), {"dev": ("unknown", ""), "ist": ("unknown", "")})
        reach.probe_all(self.root, SYSTEMS, run)
        self.assertEqual(self.states(), {"dev": ("ok", "CORP\\me"), "ist": ("ok", "CORP\\me")})

    def test_a_wrong_identity_or_a_refused_login_is_not_reached(self) -> None:
        other = json.loads(json.dumps(SYSTEMS))
        other["sql"]["needs"]["probes"]["ist"] = f"{sys.executable} -c \"print('OTHER\\\\you')\""
        other["sql"]["needs"]["probes"]["dev"] = f"{sys.executable} -c \"print('Login failed for user'); raise SystemExit(1)\""
        reach.probe_all(self.root, other, run)
        found = {line["env"]: line for line in reach.view(self.root, other)}
        self.assertEqual((found["dev"]["state"], found["ist"]["state"]), ("denied", "denied"))
        self.assertEqual(found["dev"]["launch"], "Start VS Code with start-vscode.cmd.")

    def test_a_call_of_the_agent_updates_the_state_without_a_probe(self) -> None:
        reach.note_call(self.root, "sql", SYSTEMS["sql"], "dev", "Sqlcmd: Error: TCP Provider: No connection could be made", False)
        self.assertEqual(self.states()["dev"][0], "denied")
        reach.note_call(self.root, "sql", SYSTEMS["sql"], "dev", ended(ROWS), False)
        self.assertEqual(self.states()["dev"][0], "ok")
        reach.note_call(self.root, "sql", SYSTEMS["sql"], "ist", "", True)  # a failed call with no answer says nothing about the way in
        self.assertEqual(self.states()["ist"][0], "unknown")

    def test_a_call_counts_as_reached_only_when_that_is_sure(self) -> None:
        unsure = {
            "another exit code, in words no list has": ended("Sqlcmd:  unknown flag: --no-such-option", 1),
            "still running": "<command with shellId: 7 is still running after 30 seconds. The command is still running but hasn't produced output yet.>",
            "no word of the host about its end": ROWS,
            "a pipe hides the exit code, and the type has no word for it": ended("lookup sql-ist.example.local: no such host\nexit 0"),
            "nothing": "",
        }
        for title, answer in unsure.items():
            with self.subTest(title):
                reach.note_call(self.root, "sql", SYSTEMS["sql"], "ist", answer, False)
                self.assertEqual(self.states()["ist"][0], "unknown")
        reach.record(self.root, "sql:ist", reach.FAILED, "no-answer")
        reach.note_call(self.root, "sql", SYSTEMS["sql"], "ist", unsure["still running"], False)
        self.assertEqual(self.states()["ist"][0], "failed", "what is not sure leaves the line as it was")
        reach.note_call(self.root, "sql", SYSTEMS["sql"], "ist", ended(ROWS), False)
        self.assertEqual(self.states()["ist"][0], "ok")

    def test_a_chat_start_probes_in_the_background_and_not_again_while_fresh(self) -> None:
        with mock.patch.object(reach.subprocess, "Popen") as started:
            self.assertTrue(reach.start(self.root, SYSTEMS))
            self.assertEqual(started.call_args[0][0][-3:], ["tools", "reach", "--probe"])
        reach.probe_all(self.root, SYSTEMS, run)
        with mock.patch.object(reach.subprocess, "Popen") as started:
            self.assertFalse(reach.start(self.root, SYSTEMS))  # all reached a moment ago
            started.assert_not_called()
        self.assertFalse(reach.fresh(self.root, SYSTEMS, now=reach.time.time() + reach.FRESH_MINUTES * 60 + 5))  # later: probe again

    def test_several_systems_make_one_mark_per_environment(self) -> None:
        both = dict(SYSTEMS, cloud={"reach": {"cli": "cloudctl"}, "env_from": [{"pattern": "dev", "env": "dev"}], "needs": {"probe": GOOD, "launch": "Sign in with cloudctl login."}},
                    tickets={"reach": {"cli": "tk"}, "env": "none", "needs": {"probe": GOOD}})
        self.assertEqual(outside.validate(both), [])
        reach.probe_all(self.root, both, run)
        reach.note_call(self.root, "cloud", both["cloud"], "dev", "", False)
        found = reach.by_env(reach.view(self.root, both))
        self.assertEqual([(line["label"], line["state"]) for line in found], [("DEV", "ok"), ("IST", "ok"), ("TICKETS", "ok")])
        self.assertEqual(found[0]["systems"], ["sql", "cloud"])
        state = json.loads(reach.path(self.root).read_text(encoding="utf-8"))
        state["cloud:dev"]["state"] = "denied"
        reach.path(self.root).write_text(json.dumps(state), encoding="utf-8")
        found = reach.by_env(reach.view(self.root, both))
        self.assertEqual((found[0]["state"], found[0]["launch"]), ("denied", "Sign in with cloudctl login."))  # one system of DEV not reached: DEV is not

    def test_a_pack_with_needs_but_no_probe_is_an_error(self) -> None:
        broken = {"sql": {"reach": {"cli": "sqlcmd"}, "env": "dev", "needs": {"launch": "x"}}}
        self.assertTrue(any("probe" in error for error in outside.validate(broken)))
        bad_env = {"sql": {"reach": {"cli": "sqlcmd"}, "env": "dev", "needs": {"probes": {"uat": "x"}}}}
        self.assertTrue(any("not an environment" in error for error in outside.validate(bad_env)))


class WordsOfTheShippedTypes(unittest.TestCase):
    """What the programs of the shipped types print, as they printed it (go sqlcmd 1.10.0, ODBC sqlcmd 18; 2026-12-24). `denied` and `down` know the program's own error, and no word in the data of a good answer."""

    ODBC = "Sqlcmd: Error: Microsoft ODBC Driver 18 for SQL Server : "
    NO_ANSWER = (
        "lookup ordsist01.example.local: no such host",
        "lookup ordsist01.example.local on 192.0.2.53:53: server misbehaving",
        "unable to open tcp connection with host '127.0.0.1:1': dial tcp 127.0.0.1:1: connect: connection refused",
        "unable to open tcp connection with host '192.0.2.1:1433': dial tcp 192.0.2.1:1433: i/o timeout",
        "no instance matching 'inst' returned from host 'nohost'",
        "TLS Handshake failed: tls: failed to verify certificate: x509: \u201cSSL_Self_Signed_Fallback\u201d certificate is not standards compliant",
        "EOF\nEOF",  # the port is open and the server closes it (it is still starting)
        ODBC + "TCP Provider: Error code 0x2AFA.",
        ODBC + "SQL Server Network Interfaces: Error Locating Server/Instance Specified [xFFFFFFFF]. .\n" + ODBC + "Login timeout expired.",
    )
    REFUSED = (
        "mssql: login error: Login failed for user 'reader'.",
        ODBC + "Login failed for user 'reader'..",
        ODBC + 'Cannot open database "nope_db" requested by the login. The login failed..',
        ODBC + "SSPI Provider: No Kerberos credentials available.\n" + ODBC + "Cannot generate SSPI context.",
        "Msg 18456, Level 14, State 1, Server SQL1, Line 1\nLogin failed for user 'reader'.",
    )
    ROWS = (
        "message\n-------\nLogin failed for user etl\n(1 row affected)",
        "message\n-------\nExecuted as user: etl. TCP Provider: The wait operation timed out. Login timeout expired [SQLSTATE HYT00]. Connection refused.\n(1 row affected)",
        'OLE DB provider "MSOLEDBSQL" for linked server "FAR" returned message "Login timeout expired".',
        "Msg 50000, Level 16, State 1, Server SQL1, Line 1\nLogin failed for user etl",
        "name\n----\nEOF",
    )
    ADO_ROWS = (
        "#5 Task  Renew the expired token  (Active)",
        "#6 Task  Write the design in 2-4 sentences  (Active)",
        "##[error]Login failed for user 'svc_ist'. The request timed out. Run az login first.",
        "- `ado: \u2026 401 \u2026`: ask the user to press **Sign in** (or set the token)\n- `ado: cannot reach \u2026 CERTIFICATE`: tell the user.",  # the pack's own skill, shown by a call on the same line
    )

    def said(self, file: str, output: str):
        return reach._judge({key: value for key, value in json.loads((TYPES / file).read_text(encoding="utf-8")).items() if key in ("denied", "down")}, 0, output)[:2]  # noqa: SLF001

    def test_sqlcmd(self) -> None:
        for outputs, right in ((self.NO_ANSWER, (reach.FAILED, "no-answer")), (self.REFUSED, (reach.DENIED, "identity")), (self.ROWS, (reach.OK, ""))):
            for output in outputs:
                with self.subTest(output[:90]):
                    self.assertEqual(self.said("sqlserver/types/sqlserver.json", output), right)

    def test_ado_as_the_program_says_it_now(self) -> None:
        import http.server
        import threading

        class Refuses(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - the name the server calls
                self.send_response(401)
                self.end_headers()
                self.wfile.write(b"<!DOCTYPE html>\n<html>\nAccess denied\n</html>")

            def log_message(self, *arguments) -> None:
                return

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Refuses)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def ado(url: str, token: str) -> str:
            given = {"ORG": "o", "PROJECT": "p", "AUTH": "token", "URL": url, "TOKEN": token}
            env = {**os.environ, "HARNESS_ROOT": tempfile.mkdtemp(), **{f"HARNESS_CONNECTION_TRIAL_{key}": value for key, value in given.items()}}
            done = subprocess.run([sys.executable, str(TYPES / "ado" / "bin" / "ado"), "--conn", "trial", "me", "--short"], env=env, capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(done.returncode, 1, done.stdout)
            return done.stderr

        file = "ado/types/azure-devops.json"
        for title, output, right in (
            ("the port is closed", ado("http://127.0.0.1:1", "made-up"), (reach.FAILED, "no-answer")),
            ("no token is saved", ado("http://127.0.0.1:1", ""), (reach.DENIED, "identity")),
            ("the server refuses the token", ado(f"http://127.0.0.1:{server.server_address[1]}", "made-up"), (reach.DENIED, "identity")),
            ("az has no sign-in", "ado: not signed in to Azure DevOps (Please run 'az login' to setup account.): ask the user to press Sign in", (reach.DENIED, "identity")),
            *((output[:60], output, (reach.OK, "")) for output in self.ADO_ROWS),
        ):
            with self.subTest(title):
                self.assertEqual(self.said(file, output), right, output)


class CallsThroughTheHook(HarnessTestCase):
    """A call of the shipped sqlserver type, as the host hands it to the hook: a server whose name does not resolve was kept as reached (`"state": "ok", "source": "call"`), seen with two real agents on 2026-12-24."""

    CALL = 'sqlcmd -S ordsist01.example.local,1450 -E -C -Q "SELECT name FROM sys.databases"'
    NO_HOST = "lookup ordsist01.example.local: no such host\nlookup ordsist01.example.local: no such host"

    def setUp(self) -> None:
        super().setUp()
        put_type(self.root, json.loads((TYPES / "sqlserver" / "types" / "sqlserver.json").read_text(encoding="utf-8")), pack="sqlserver")
        (self.root / ".harness" / "policies" / "connections.company.json").write_text(json.dumps({"connections": {
            "ords-ist": {"type": "sqlserver", "env": "ist", "auth": "windows", "host": "ordsist01.example.local", "port": "1450"}}}), encoding="utf-8")

    def line_after(self, command: str, answer: str):
        self.hook(post_tool("reach-call", "Bash", {"command": command}, answer))
        line = reach.read(self.root).get("ords-ist:ist") or {}
        return line.get("state"), line.get("why"), line.get("source")

    def test_a_name_that_does_not_resolve_is_no_answer_whatever_the_exit_code_says(self) -> None:
        self.assertEqual(self.line_after(self.CALL, ended(self.NO_HOST, 1)), ("failed", "no-answer", "call"))
        reach.record(self.root, "ords-ist:ist", reach.OK)  # reached before: this call says it is not now
        self.assertEqual(self.line_after(self.CALL + ' 2>&1 | tee run.txt; echo "exit $?"', ended(self.NO_HOST + "\nexit 0")), ("failed", "no-answer", "call"))

    def test_an_answer_is_reached_and_a_refused_login_is_denied(self) -> None:
        self.assertEqual(self.line_after(self.CALL, ended(ROWS)), ("ok", "", "call"))
        self.assertEqual(self.line_after(self.CALL, ended("mssql: login error: Login failed for user 'reader'.", 1)), ("denied", "identity", "call"))
        self.assertEqual(self.line_after(self.CALL + " 2>&1 | head -40", ended(ROWS)), ("ok", "", "call"))

    def test_a_good_answer_whose_data_holds_a_failure_word_is_reached(self) -> None:
        for data in ("Login failed for user etl", "Executed as user: etl. Login timeout expired [SQLSTATE HYT00]"):
            with self.subTest(data):
                reach.record(self.root, "ords-ist:ist", reach.FAILED, "no-answer")
                self.assertEqual(self.line_after(self.CALL + " 2>&1 | head -40", ended(f"message\n-------\n{data}\n(1 row affected)")), ("ok", "", "call"))


class SharedFileTests(unittest.TestCase):
    """(hook concurrency) The board judges calls of several sessions in threads of one process: calls of listed systems that end together each keep their line, and the file is never a mixed text."""

    def test_calls_that_end_together_all_keep_their_line(self) -> None:
        import threading

        root = Path(tempfile.mkdtemp())
        names = [f"env{number}" for number in range(24)]
        errors = []
        kept, now = sys.getswitchinterval(), 1e-5
        sys.setswitchinterval(now)
        self.addCleanup(sys.setswitchinterval, kept)

        def one(env: str) -> None:
            try:
                reach.note_call(root, "sql", SYSTEMS["sql"], env, ended(ROWS), False)
            except BaseException as error:  # noqa: BLE001
                errors.append(error)

        threads = [threading.Thread(target=one, args=(env,)) for env in names]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        self.assertEqual(errors, [])
        found = reach.read(root)
        self.assertEqual(sorted(found), sorted(f"sql:{env}" for env in names))
        self.assertEqual({line["state"] for line in found.values()}, {"ok"})
        self.assertEqual([path.name for path in reach.path(root).parent.iterdir()], ["reach.json"])  # no temporary file is left


if __name__ == "__main__":
    unittest.main()


class WhyItFailed(unittest.TestCase):
    """1.7.21: a probe that fails says what the program said first; a refused identity that is kept here is not told to start VS Code again."""

    def test_the_first_line_is_the_reason_and_an_empty_answer_keeps_the_exit_code(self) -> None:
        needs = {"expect": r"^(\S+)$", "denied": "Login failed", "down": "refused"}
        self.assertEqual(reach._judge(needs, 1, "\n  Error: unknown project demo\nmore\n"), (reach.FAILED, "Error: unknown project demo", ""))  # noqa: SLF001
        self.assertEqual(reach._judge(needs, 3, ""), (reach.FAILED, "exit-3", ""))  # noqa: SLF001
        self.assertEqual(reach._judge(needs, 1, "Login failed for user")[:2], (reach.DENIED, "identity"))  # noqa: SLF001
        self.assertEqual(reach._judge(needs, 1, "connection refused")[:2], (reach.FAILED, "no-answer"))  # noqa: SLF001
