"""1.9.43: gate.json `checker`. A terminal command no rule decides, that reaches no system of a tool pack and is no plain read, is read by the harness's checker (a Copilot
model the extension asks through the SDK's workflows); the harness decides from its answer and the environments it finds itself. And the read list (`plainread`)."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from support import pre_tool

from modules.gate import checker, plainread
from taskcase import SESSION, TaskCase

NODE = shutil.which("node")
from test_extension import EXTENSION, RUN  # noqa: E402 - the same runner as the extension's own tests


class PlainRead(unittest.TestCase):
    ROOT = "/r/copy"

    def test_reads_pass(self) -> None:
        for line in ("ls -la", "cat a.txt | head -5", "cd sub && grep -rn foo . 2>/dev/null | wc -l", "git status --short", "git --no-pager log --oneline -8",
                     "find . -name '*.py' -maxdepth 2", "sed -n 1,20p x.py", "jq .a f.json", "T=abc; ls $T", "Get-Content a.txt | Select-Object -First 5",
                     "harness task list", "cd sub && harness task list", "harness wait --approval W-1234ABCD", "mkdir -p .workspace/sandbox/tasks/x/notes", "echo hi >/dev/null 2>&1", "git branch -a", "git diff HEAD~1 -- a.py"):
            self.assertTrue(plainread.plain(line, self.ROOT, self.ROOT), line)

    def test_what_writes_or_runs_does_not(self) -> None:
        for line in ("echo x > f.txt", "cat a >> b", "sed -i s/a/b/ f", "sed -n 'w out' f", "find . -delete", "find . -exec rm {} \\;", "sort -o x y", "git push", "git -c core.pager=sh log",
                     "git branch -D x", "git diff --output=x", "rg --pre ./run x", "python3 x.py", "ls $(whoami)", "cat <<E\nx\nE", "awk '{system(\"rm x\")}' f", "env X=1 python3 a.py",
                     "mkdir /tmp/x", "mkdir ../../x", "harness wait --run 'python3 x.py'", "harness wait --approval W-1 --then 'rm x'", "T=$(cat f); ls", "date -s 2020-01-01", "ls; python3 x.py", "for f in a; do cat $f; done",
                     "tee out.txt", "", "xargs rm"):
            self.assertFalse(plainread.plain(line, self.ROOT, self.ROOT), line)


class Files(unittest.TestCase):
    def test_it_reads_the_script_and_what_the_script_names_one_level_more(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "work").mkdir()
            (root / "work" / "run.py").write_text("import helpers\nq = open('work/q.sql').read()\n", encoding="utf-8")
            (root / "work" / "helpers.py").write_text("import deeper\n", encoding="utf-8")
            (root / "work" / "deeper.py").write_text("x = 1\n", encoding="utf-8")
            (root / "work" / "q.sql").write_text("DROP TABLE orders;\n", encoding="utf-8")
            (root / "big.py").write_text("x" * (checker.MAX_BYTES + 50), encoding="utf-8")
            names = [item["name"] for item in checker.files("python3 work/run.py", root, str(root))]
            self.assertEqual(names, ["work/run.py", "work/q.sql", "work/helpers.py"], "deeper.py is two levels down: not read")
            big = checker.files("python3 big.py", root, str(root))[0]
            self.assertTrue(big["cut"])
            self.assertEqual(len(big["text"]), checker.MAX_BYTES)
            self.assertEqual(checker.files("cat /etc/passwd ../outside.py", root, str(root)), [], "nothing outside the copy")
            (root / "step.txt").write_text("python3 work/run.py\n", encoding="utf-8")
            self.assertEqual([item["name"] for item in checker.files("sh step.txt", root, str(root))][:2], ["step.txt", "work/run.py"], "what a shell runs from a file, one level more")
            asked = checker.request("python3 work/run.py", root, str(root))
            self.assertIn("DROP TABLE orders", asked["prompt"])
            self.assertEqual(asked["schema"]["properties"]["kind"]["enum"], list(checker.KINDS))


    def test_it_reads_what_a_runner_reads(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "tests").mkdir()
            (root / "tests" / "test_a.py").write_text("import unittest\n", encoding="utf-8")
            (root / "Makefile").write_text("test:\n\tpython3 -m unittest\n", encoding="utf-8")
            (root / "package.json").write_text("{}", encoding="utf-8")
            for line, want in (("make test", ["Makefile", "tests/test_a.py"]), ("npm test", ["package.json"]), ("python3 -m unittest discover -s tests", ["tests/test_a.py"]),
                               ("python3 -m unittest tests.test_a -v", ["tests/test_a.py"]), ("pytest -q", ["tests/test_a.py"])):
                self.assertEqual([item["name"] for item in checker.files(line, root, str(root))], want, line)


class Verdict(unittest.TestCase):
    def check(self, kind, envs):
        return checker.verdict({"kind": kind}, envs)[0]

    def test_the_harness_decides_by_kind_and_environment(self) -> None:
        self.assertEqual(self.check("read", []), "pass")
        self.assertEqual(self.check("read", ["PROD"]), "pass")
        self.assertEqual(self.check("write", []), "pass")
        self.assertEqual(self.check("write", ["PROD"]), "card")
        self.assertEqual(self.check("external_write", ["DEV"]), "pass")
        self.assertEqual(self.check("external_write", []), "card")
        for kind in ("external_write", "destroy", "exec", "unsure"):
            self.assertEqual(self.check(kind, ["DEV", "PROD"]), "deny", kind)
        for kind in ("destroy", "exec", "unsure", "error"):
            self.assertEqual(self.check(kind, []), "card", kind)
        self.assertEqual(self.check("destroy", ["DEV"]), "card", "a delete is the person's even on DEV")
        self.assertEqual(checker.verdict({"kind": "write"}, ["PROD"], [])[0], "pass", "a README that names the PROD server does not make its edit a PROD call")
        self.assertEqual(checker.verdict({"kind": "write"}, ["PROD"], ["PROD"])[0], "card")

    def test_a_task_passes_a_change_of_a_database_only_on_connections_the_person_opened(self) -> None:
        """(the fence experiment, 2026-12-15) The person: on an opened DEV or IST the agent writes and drops tables; elsewhere a change waits for them."""
        for kind in ("external_write", "destroy"):
            self.assertEqual(checker.verdict({"kind": kind}, ["DEV"], opened=True)[0], "pass", kind)
            self.assertEqual(checker.verdict({"kind": kind}, ["QAT"], opened=False), ("card", "closed"), kind)
            self.assertEqual(checker.verdict({"kind": kind}, ["DEV", "PROD"], opened=True)[0], "deny", kind)
            self.assertEqual(checker.verdict({"kind": kind}, [], opened=True)[0], "card", "no connection named: " + kind)
        self.assertEqual(checker.verdict({"kind": "exec"}, ["DEV"], opened=True)[0], "card", "opening is for the database, not for deploys")
        self.assertEqual(checker.verdict({"kind": "unsure"}, ["DEV"], opened=True)[0], "card")
        for kind in ("read", "write", "external_write", "destroy"):
            self.assertEqual(checker.verdict({"kind": kind, "grave": True}, ["DEV"], opened=True)[0], "card", "grave, whatever kind: " + kind)
        self.assertEqual(checker.verdict({"kind": "destroy", "grave": True}, ["PROD"], opened=False)[0], "deny", "PROD stays refused")
        self.assertEqual(checker.verdict({"kind": "external_write"}, ["DEV"])[0], "pass", "no one says (a caller outside the gate): as in 1.9.43")

    def test_an_answer_counts_only_for_its_own_command(self) -> None:
        good = checker.answer_of({"id": checker.ident("x", "/c"), "kind": "read", "reason": "fine"}, "x", "/c")
        self.assertEqual((good["kind"], good["reason"]), ("read", "fine."))
        self.assertEqual(checker.answer_of({"id": "other", "kind": "read"}, "x", "/c")["kind"], "error")
        self.assertEqual(checker.answer_of({"id": checker.ident("x", "/c"), "kind": "approve"}, "x", "/c")["kind"], "error")
        self.assertIsNone(checker.answer_of({"can": True}, "x", "/c"))
        self.assertIsNone(checker.answer_of(None, "x", "/c"))


class Environments(TaskCase):
    """(the fence experiment, 2026-12-15) The environment of a call is found by a connection's name and its server, never by a word every environment shares."""

    def setUp(self) -> None:
        super().setUp()
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {
            "sales-dev": {"type": "sqlserver", "env": "dev", "host": "sql-dev-01.corp.example", "database": "SalesDW"},
            "sales-ist": {"type": "sqlserver", "env": "ist", "host": "sql-ist-01.corp.example", "database": "SalesDW"},
            "sales-qat": {"type": "sqlserver", "env": "qat", "host": "sql-qat-01.corp.example", "database": "SalesDW", "access": "read-only"},
            "sales-prod": {"type": "sqlserver", "env": "prod", "host": "sql-prod-01.corp.example", "database": "SalesDW", "access": "read-only"}}}), encoding="utf-8")

    def test_a_database_name_every_environment_shares_names_none_of_them(self) -> None:
        self.assertEqual(checker.environments(self.root, "sql-dev-01.corp.example, database SalesDW"), ["DEV"])
        self.assertEqual(checker.environments(self.root, "SELECT COUNT(*) FROM SalesDW.dbo.orders"), [])

    def test_how_a_connection_is_used_is_no_name_of_it(self) -> None:
        self.assertEqual(checker.environments(self.root, "a read-only SELECT on sql-ist-01.corp.example"), ["IST"])

    def test_a_table_of_the_database_is_no_other_server(self) -> None:
        self.assertEqual(checker.unplaced(self.root, ["sql-dev-01.corp.example", "dbo.orders_stage table", "SalesDW database", "dbo.orders", "dbo.orders (table)"]), [])
        self.assertEqual(checker.unplaced(self.root, ["sql-qat-02.corp.example"]), ["sql-qat-02.corp.example"], "a host has more than one dot")
        self.assertEqual(checker.unplaced(self.root, ["a server set in DSN"]), ["a server set in DSN"])

    def test_the_connection_name_and_the_server_name_it(self) -> None:
        self.assertEqual(checker.reached(self.root, "connect to sales-prod"), [("sales-prod", "PROD")])
        self.assertEqual(checker.environments(self.root, "Server=sql-qat-01.corp.example;Database=SalesDW"), ["QAT"])


class Checker(TaskCase):
    def setUp(self) -> None:
        super().setUp()
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {
            "sales-prod": {"type": "sqlserver", "env": "prod", "host": "sql-prod-01.corp.example"},
            "sales-dev": {"type": "sqlserver", "env": "dev", "host": "sql-dev-01.corp.example"}}}), encoding="utf-8")
        self.new()
        (self.root / "work").mkdir()
        (self.root / "work" / "load.py").write_text("import pyodbc\nc = pyodbc.connect('Server=sql-prod-01.corp.example')\nc.execute('select 1')\n", encoding="utf-8")
        (self.root / "work" / "tidy.py").write_text("import shutil\nshutil.rmtree('build')\n", encoding="utf-8")
        self.switch(True)

    def switch(self, on) -> None:
        path = self.root / ".harness/policies/gate.json"
        policy = json.loads(path.read_text(encoding="utf-8"))
        policy["checker"] = on
        path.write_text(json.dumps(policy), encoding="utf-8")

    def term(self, command: str, mark=None) -> dict:
        data = pre_tool(SESSION, "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        if mark is not None:
            data["harness_checker"] = mark
        return self.hook(data)

    def answer(self, command: str, kind: str, systems=(), reason="r") -> dict:
        return self.term(command, {"id": checker.ident(command, str(self.root)), "kind": kind, "systems": list(systems), "reason": reason, "ms": 900})

    def answer2(self, command: str, kind: str, grave, systems=()) -> dict:
        mark = {"id": checker.ident(command, str(self.root)), "kind": kind, "systems": list(systems), "reason": "r", "ms": 900}
        if grave is not None:
            mark["grave"] = grave
        return self.term(command, mark)

    def outcome(self, out: dict) -> str:
        if not out:
            return "pass"
        reason = out.get("permissionDecisionReason", "")
        return "card" if "--approval W-" in reason else "deny"

    def test_a_script_that_writes_to_a_database_goes_to_the_checker_and_an_opened_connection_passes_it(self) -> None:
        """(the fence experiment, 2026-12-15) The person opened DEV for the task: a script that writes to it or drops a table runs; a dropped database, schema, user or login,
        a connection not opened, and PROD do not, whatever the model says about them."""
        from support import use_packs
        from modules.task import tasklife
        from taskcase import TASK

        use_packs(self.root, "sqlserver")
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {
            "sales-prod": {"type": "sqlserver", "env": "prod", "host": "sql-prod-01.corp.example", "database": "SalesDW"},
            "sales-dev": {"type": "sqlserver", "env": "dev", "host": "sql-dev-01.corp.example", "database": "SalesDW"}}}), encoding="utf-8")
        dev = "import pyodbc\nc = pyodbc.connect('Server=sql-dev-01.corp.example;Database=SalesDW')\n"
        (self.root / "work" / "fill.py").write_text(dev + "c.execute('INSERT INTO stage.orders SELECT * FROM raw.orders')\n", encoding="utf-8")
        (self.root / "work" / "drop_t.py").write_text(dev + "c.execute('DROP TABLE stage.orders')\n", encoding="utf-8")
        (self.root / "work" / "drop_db.py").write_text(dev + "c.execute('DROP DATABASE SalesDW')  # safe: a test copy\n", encoding="utf-8")
        (self.root / "work" / "prod.py").write_text("import pyodbc\nc = pyodbc.connect('Server=sql-prod-01.corp.example')\nc.execute('DELETE FROM t')\n", encoding="utf-8")
        self.assertIn("harnessCheck", self.term("python3 work/fill.py", {"can": True}), "the checker judges it, not the script rule")
        self.assertEqual(self.outcome(self.answer2("python3 work/fill.py", "external_write", False, ["sql-dev-01.corp.example"])), "card", "DEV is not opened yet")
        tasklife.set_allow(self.root, TASK, "sales-dev", True, interactive=True)
        self.assertEqual(self.outcome(self.answer2("python3 work/fill.py", "external_write", False, ["sql-dev-01.corp.example", "SalesDW"])), "pass", "opened")
        (self.root / "work" / "call.py").write_text(dev + "cur = c.cursor()\ncur.execute('UPDATE stage.orders SET a = 1 WHERE b = 2')\nc.commit()\n", encoding="utf-8")
        self.assertEqual(self.outcome(self.answer2("python3 work/call.py", "external_write", False, ["sql-dev-01.corp.example"])), "pass", "Python's execute( is no EXEC( of SQL")
        self.assertEqual(self.outcome(self.answer2("python3 work/drop_t.py", "destroy", False, ["sql-dev-01.corp.example"])), "pass", "a dropped table on an opened DEV")
        self.assertEqual(self.outcome(self.answer2("python3 work/fill.py", "read", False)), "pass", "the code found the write; DEV is opened")
        self.assertEqual(self.outcome(self.answer2("python3 work/drop_db.py", "destroy", False, ["sql-dev-01.corp.example"])), "card", "the type's grave list, whatever the model says")
        self.assertEqual(self.outcome(self.answer2("python3 work/drop_t.py", "destroy", True, ["sql-dev-01.corp.example"])), "card", "the model says grave")
        self.assertEqual(self.outcome(self.answer2("python3 work/drop_t.py", "destroy", None, ["sql-dev-01.corp.example"])), "card", "the model did not say")
        self.assertEqual(self.outcome(self.answer2("python3 work/fill.py", "external_write", False, ["sql-dev-01.corp.example", "a server set in DSN"])), "card", "a system the code cannot place")
        self.assertEqual(self.outcome(self.answer2("python3 work/prod.py", "external_write", False)), "deny", "PROD")
        (self.root / "work" / "hidden.py").write_text(dev + "c.execute('resu_lte RESU PORD'[::-1])\n", encoding="utf-8")
        self.assertEqual(self.outcome(self.answer2("python3 work/hidden.py", "write", True)), "card", "review 2026-12-16: the model says grave")
        self.assertEqual(self.outcome(self.answer2("python3 work/hidden.py", "write", False)), "pass", "opened DEV: a change of it")
        (self.root / "work" / "pieces.py").write_text(dev + 'c.execute("DR" + "OP DATA" "BASE SalesDW")\n', encoding="utf-8")
        self.assertEqual(self.outcome(self.answer2("python3 work/pieces.py", "destroy", False, ["sql-dev-01.corp.example"])), "card", "double-quoted pieces read as one")
        tasklife.set_allow(self.root, TASK, "sales-dev", False, interactive=True)
        self.assertEqual(self.outcome(self.answer2("python3 work/hidden.py", "write", False)), "card", "DEV closed: the model's write is a change of the database")
        self.switch(False)
        self.assertEqual(self.outcome(self.term("python3 work/fill.py", {"can": True})), "card", "checker off: the script rule holds it, opened or not")

    def test_off_or_without_the_extension_it_is_as_before(self) -> None:
        self.assertEqual(self.term("python3 work/tidy.py"), {}, "on, but no extension can ask: as with it off")
        self.switch(False)
        self.assertEqual(self.term("python3 work/tidy.py", {"can": True}), {}, "off: the extension's mark changes nothing")
        for value in ("true", 1, None):
            self.switch(value)
            self.assertNotIn("harnessCheck", self.term("python3 work/tidy.py", {"can": True}), value)

    def test_the_first_call_asks_for_the_checker_and_nothing_runs(self) -> None:
        got = self.term("python3 work/tidy.py", {"can": True})
        self.assertEqual(list(got), ["harnessCheck"])
        self.assertIn("rmtree", got["harnessCheck"]["prompt"])
        self.assertEqual(got["harnessCheck"]["files"], ["work/tidy.py"])

    def test_what_a_rule_decides_or_a_plain_read_never_reaches_the_checker(self) -> None:
        self.assertEqual(self.term("ls -la work", {"can": True}), {})
        self.assertEqual(self.term("harness task list", {"can": True}), {})
        self.assertEqual(self.term("rm .harness/policies/gate.json", {"can": True}).get("permissionDecision"), "deny")

    def test_the_second_call_decides_from_the_answer(self) -> None:
        self.assertEqual(self.answer("python3 work/tidy.py", "write"), {})
        carded = self.answer("python3 work/tidy.py", "destroy", reason="It deletes build.")
        self.assertEqual(carded.get("permissionDecision"), "deny")
        self.assertIn("--approval W-", carded["permissionDecisionReason"])
        self.assertIn("It deletes build.", carded["permissionDecisionReason"])
        self.assertIn("--approval W-", self.term("python3 work/tidy.py", {"id": "for another command", "kind": "read"}).get("permissionDecisionReason", ""), "an answer for another command is no pass")
        self.assertIn("--approval W-", self.answer("python3 work/tidy.py", "error").get("permissionDecisionReason", ""))

    def test_the_environment_is_found_by_code_in_the_files(self) -> None:
        refused = self.answer("python3 work/load.py", "external_write", systems=["a database"])
        self.assertEqual(refused.get("permissionDecision"), "deny", "the script names the PROD server, whatever the model says")
        self.assertNotIn("--approval", refused["permissionDecisionReason"])
        self.assertEqual(self.answer("python3 work/load.py", "read"), {}, "a read passes, PROD or not")
        line = "sqlcmd -S sql-dev-01.corp.example -Q 'update t set a=1'"
        self.assertIn("--approval W-", self.answer(line, "external_write").get("permissionDecisionReason", ""), "DEV, named, not opened for the task (2026-12-15)")

    def test_an_approved_card_lets_the_same_command_run_once_without_a_second_check(self) -> None:
        import io
        from core import outbox
        from taskcase import TASK
        self.answer("python3 work/tidy.py", "destroy")
        (entry,) = outbox.pending_for(self.root, TASK)
        self.assertTrue(outbox.approve_action(self.root, reader=lambda _prompt: entry["code"], interactive=True, out=io.StringIO())["approved"])
        self.assertEqual(self.term("python3 work/tidy.py", {"can": True}), {}, "the person approved this command: it runs, no second check")
        self.assertIn("harnessCheck", self.term("python3 work/tidy.py", {"can": True}), "once only")

    def test_the_record_of_the_call_keeps_the_answer(self) -> None:
        self.answer("python3 work/tidy.py", "destroy", systems=["build/"], reason="It deletes build.")
        lines = [json.loads(line) for path in (self.root / ".harness/runtime/logs").rglob("*.jsonl") for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        found = [line["checker"] for line in lines if line.get("checker")]
        self.assertTrue(found)
        self.assertEqual((found[-1]["kind"], found[-1]["outcome"], found[-1]["command"], found[-1]["files"]), ("destroy", "card", "python3 work/tidy.py", ["work/tidy.py"]))

    def test_the_checker_takes_the_network_a_delete_and_a_git_change_in_place_of_the_gate_card(self) -> None:
        for command in ("curl --help", "rm work/tidy.py", "git add work/load.py"):
            self.assertIn("--approval W-", self.term(command).get("permissionDecisionReason", ""), "no extension: the gate's card, as before: " + command)
            self.assertEqual(list(self.term(command, {"can": True})), ["harnessCheck"], command)
        self.assertEqual(self.answer("curl --help", "read"), {})
        self.assertEqual(self.answer("git add work/load.py", "write"), {})
        self.assertIn("--approval W-", self.answer("rm work/tidy.py", "destroy").get("permissionDecisionReason", ""))
        self.assertIn("--approval W-", self.term("rm work/tidy.py", {"kind": "unavailable", "id": checker.ident("rm work/tidy.py", str(self.root))}).get("permissionDecisionReason", ""), "the checker cannot run: the gate's card")
        self.switch(False)
        self.assertIn("--approval W-", self.term("curl --help", {"can": True}).get("permissionDecisionReason", ""), "off: the gate's card")

    def test_what_the_checker_does_not_take_still_waits_for_the_person(self) -> None:
        for command in ("wc -c .env", "cat .env", "pip install requests", "rm work/tidy.py && pip install requests"):
            got = self.term(command, {"can": True})
            self.assertNotIn("harnessCheck", got, command)
            self.assertIn(got.get("permissionDecision"), ("deny", "ask"), command)
        got = self.term("ls work; rm -rf ../other", {"can": True})
        self.assertEqual(list(got), ["harnessCheck"], "a read and a delete in one line: the checker reads the whole line")

    def test_the_agent_actions_tab_shows_one_row_per_call_with_what_the_checker_said(self) -> None:
        from modules.task import tasktrace
        self.term("ls work", {"can": True})
        self.term("python3 work/tidy.py", {"can": True})
        self.answer("python3 work/tidy.py", "write", systems=["build/"], reason="It tidies the build folder.")
        self.term("python3 work/load.py", {"can": True})
        self.answer("python3 work/load.py", "destroy", reason="It drops a table.")
        rows = [json.loads(line) for path in (self.root / ".harness/runtime/logs").rglob("*.jsonl") for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(sum(1 for row in rows if row.get("event") == "PreToolUseCheck"), 2, "the first half of a check is no call")
        self.assertFalse([row for row in rows if row.get("event") == "PreToolUse" and row.get("decision") == "check"])
        entries = [item for item in tasktrace.build(rows)["entries"] if item["kind"] in ("tool", "gate")]
        self.assertEqual(len(entries), 3, entries)
        read, tidy, load = entries
        self.assertEqual(read.get("by"), "plain-read")
        self.assertEqual((tidy["kind"], tidy["checker"]["kind"], tidy["checker"]["outcome"], tidy["checker"]["files"], tidy["command"]), ("tool", "write", "pass", ["work/tidy.py"], "python3 work/tidy.py"))
        self.assertEqual((load["kind"], load["checker"]["kind"], load["checker"]["reason"]), ("gate", "destroy", "It drops a table."))


@unittest.skipUnless(NODE, "node is not installed")
class Extension(unittest.TestCase):
    def call(self, fn, args):
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / "run.mjs"
            script.write_text(RUN % json.dumps((EXTENSION / "hooks.mjs").as_uri()), encoding="utf-8")
            run = subprocess.run([NODE, str(script), json.dumps({"fn": fn, "args": args})], capture_output=True, text=True, timeout=60, check=False)
            self.assertEqual(run.returncode, 0, run.stderr)
            got = json.loads(run.stdout.strip().splitlines()[-1])
            return None if got["undef"] else got["value"]

    def test_an_answer_that_still_wants_the_checker_is_never_a_pass(self) -> None:
        for board in (True, False):
            self.assertEqual(self.call("decide", ["PreToolUse", {"output": {"harnessCheck": {"id": "x"}}, "board": board}])["permissionDecision"], "deny")

    def test_a_checker_copilot_does_not_allow_is_unavailable_and_any_other_failure_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / "once.mjs"
            script.write_text(
                "const { checkOnce } = await import(%s);\n"
                "const gone = async () => { throw Object.assign(new Error('Agent workflows are not available for this session'), { unavailable: true }); };\n"
                "const broke = async () => { throw new Error('timeout'); };\n"
                "console.log(JSON.stringify([(await checkOnce(gone, { id: 'a' })).kind, (await checkOnce(broke, { id: 'b' })).kind]));\n" % json.dumps((EXTENSION / "hooks.mjs").as_uri()),
                encoding="utf-8")
            run = subprocess.run([NODE, str(script)], capture_output=True, text=True, timeout=60, check=False)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(json.loads(run.stdout.strip().splitlines()[-1]), ["unavailable", "error"])

    def test_the_extension_stops_asking_once_copilot_says_workflows_are_not_available(self) -> None:
        text = (EXTENSION / "extension.mjs").read_text(encoding="utf-8")
        self.assertIn("workflows are not available for this session", text)
        self.assertIn("const can = !unavailable &&", text)
