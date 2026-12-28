"""1.9.43: gate.json `checker`. A terminal command no rule decides, that reaches no system of a tool pack and is no plain read, is read by the harness's checker (a Copilot
model the extension asks through the SDK's workflows); the harness decides from its answer and the environments it finds itself. And the read list (`plainread`)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from support import pre_tool

from modules.gate import checker, plainread, segments
from taskcase import SESSION, TaskCase

NODE = shutil.which("node")
from test_extension import EXTENSION, RUN  # noqa: E402 - the same runner as the extension's own tests


def said(root, command: str, parts: dict, **extra) -> dict:
    """(A9) What the extension sends back: the checker's answer for each part of the line it was asked about, by the part's id."""
    return {"id": checker.ident(command, str(root)), "kind": "segments", "segments": [{"id": key, "does": [], "deletes": [], "outside": [], **value} for key, value in parts.items()], "systems": [], "reason": "", "ms": 900, **extra}


class PlainRead(unittest.TestCase):
    ROOT = "/r/copy"

    def test_reads_pass(self) -> None:
        for line in ("ls -la", "cat a.txt | head -5", "cd sub && grep -rn foo . 2>/dev/null | wc -l", "git status --short", "git --no-pager log --oneline -8",
                     "find . -name '*.py' -maxdepth 2", "sed -n 1,20p x.py", "jq .a f.json", "T=abc; ls $T", "Get-Content a.txt | Select-Object -First 5",
                     "harness task list", "cd sub && harness task list", "harness wait --approval W-1234ABCD", "mkdir -p .workspace/sandbox/tasks/x/notes", "echo hi >/dev/null 2>&1", "git branch -a", "git diff HEAD~1 -- a.py",
                     "git fetch", "git fetch origin main", "git merge-base --is-ancestor main HEAD", "gh issue list -L 5"):
            self.assertTrue(plainread.plain(line, self.ROOT, self.ROOT), line)

    def test_what_writes_or_runs_does_not(self) -> None:
        for line in ("echo x > f.txt", "cat a >> b", "sed -i s/a/b/ f", "sed -n 'w out' f", "find . -delete", "find . -exec rm {} \\;", "sort -o x y", "git push", "git -c core.pager=sh log",
                     "git branch -D x", "git diff --output=x", "rg --pre ./run x", "python3 x.py", "ls $(whoami)", "cat <<E\nx\nE", "awk '{system(\"rm x\")}' f", "env X=1 python3 a.py",
                     "mkdir /tmp/x", "mkdir ../../x", "harness wait --run 'python3 x.py'", "harness wait --approval W-1 --then 'rm x'", "T=$(cat f); ls", "date -s 2020-01-01", "ls; python3 x.py", "for f in a; do cat $f; done",
                     "tee out.txt", "", "xargs rm", "git fetch origin +a:b", "git fetch --upload-pack=x origin", "git fetch origin main:main", "git fetch -", "git add a.py",
                     "git checkout -b x", "gh issue list --web", "gh issue create"):
            self.assertFalse(plainread.plain(line, self.ROOT, self.ROOT), line)

    def test_a_text_a_shell_reads_another_way_is_no_plain_read(self) -> None:
        for line in ("echo 'where{$_.a -eq '; touch x; echo '}'",  # what looks like a script block starts and ends inside two strings
                     "find . -name x\\;echo -delete", "find . \\< -delete", "sort a.txt -o\\ b.txt",  # an escaped separator or blank is part of a word
                     "echo \\\" > out.txt \\\"", "echo \\' ; touch x ; echo \\'", "Get-Content \"C:\\dir\\\" ; Remove-Item x ; echo \"\"", "Get-ChildItem \"D:\\x\\\" | Remove-Item",  # a backslash before a quote
                     "sort a.txt \"\\\" -o out.txt \\\"\"", "echo \"a\\\"b\" > out.txt \"c\"", "sort \"x\\\\\" -o \"out\"",  # two escaped quotes around more than a word, one with no partner, an escaped backslash
                     "uniq a \"9\">/dev/null", "uniq a \"9\"<b", "uniq a 9\"\">/dev/null", "uniq a *>/dev/null", "uniq a \"*\">/dev/null", "uniq a \u0663>/dev/null"):  # a word stuck to a redirection that is no plain stream number
            self.assertFalse(plainread.plain(line, self.ROOT, self.ROOT), line)
        for line in ("uniq -c a.txt 2>/dev/null", "cat a.txt 2>&1 | head -5", "cat < a.txt", "grep -c x a.txt>/dev/null", "echo \"done\">/dev/null", "grep -n \"2>&1\" README.md", "grep -n 'a\\|b' README.md", "grep -n \"a\\.b\" README.md",
                     "Get-Content DEV\\_manual\\ok.sql", "Get-ChildItem | Where-Object { $_.Length -gt 10 }", "echo a \\\n b", "ls My\\ Files", "find . -name \\*.py", "harness task show Orders\\ Nightly", "dir .\\DEV\\", "Get-ChildItem \"D:\\My Files\\\"",
                     "Get-ChildItem C:\\Users\\me\\ | Select-Object -First 5", "grep -n \"\\\"alias\\\"\" x.json", "echo \"{\\\"a\\\": 1}\"", "git log --format=\"%h \\\"%s\\\"\" -5"):  # two escaped quotes around a word
            self.assertTrue(plainread.plain(line, self.ROOT, self.ROOT), line)
        self.assertFalse(plainread._redirects_ok("echo x > a\\ ../../../out.txt", Path(self.ROOT), self.ROOT))  # noqa: SLF001 - an escaped blank: the name of the file goes on
        self.assertTrue(plainread._redirects_ok("echo x > out.txt", Path(self.ROOT), self.ROOT))  # noqa: SLF001

    def test_an_option_that_writes_or_runs_is_found_however_it_is_spelled(self) -> None:
        for line in ("sed -ni 's/a/b/p' f", "sed -Ei.bak 's/a/b/' f", "sed -e'w out' f", "sed --expression='w out' f", "sed --in-pl 's/a/b/' f", "sed -f prog.sed f", "sed -n s/a/b/w\\ out f",
                     "sort -ro out.txt a.txt", "sort -oout.txt a.txt", "sort --out=out.txt a.txt", "sort a.txt -\\o out.txt", "tree -ao out.txt", "date -us 2020-01-01", "date -s2020-01-01",
                     "date --se=2020-01-01", "awk -bf prog.awk f", "find . -d\\elete", "git diff --ext", "gh issue list -wL 5"):
            self.assertFalse(plainread.plain(line, self.ROOT, self.ROOT), line)
        for line in ("sed -n '5,10p' f", "sed -ne '5p' f", "sed -E -e 's/a/b/' -e 's/c/d/' f", "sort -ru a.txt", "sort -t, -k2,2n a.csv", "tree -a -L 2", "date -u +%F", "date -Iseconds",
                     "awk -F, '{print $2}' a.csv", "awk -vx=1 '{print x}' a.csv", "gh issue list -L 5"):
            self.assertTrue(plainread.plain(line, self.ROOT, self.ROOT), line)

    def test_a_program_of_the_list_that_writes_or_is_another_program(self) -> None:
        for line in ("gci x | foreach-object Delete", "gci x | ForEach-Object -MemberName Delete", "sort /O out.txt a.txt", "sort.exe /output out.txt a.txt", "file -C -m x", "file --comp -m x", "compare a.png b.png c.png",
                     "rg --hostname-bin ./run x", "PATH=bin ls", "PATH=bin; ls", "GIT_EXTERNAL_DIFF=./run git diff", "GIT_PAGER=./run git log", "LD_PRELOAD=./x.so ls", "bin/cat a.txt", "./ls", ".\\sort.exe a.txt", "sub/git status"):
            self.assertFalse(plainread.plain(line, self.ROOT, self.ROOT), line)
        for line in ("gci x | ForEach-Object { $_.Name }", "sort /opt/a.txt", "sort /out/a.txt", "file a.txt", "Compare-Object a b", "LC_ALL=C sort a.txt", "GIT_PAGER=cat git log -3", "PAGER= git log -3", "/usr/bin/grep x a.txt", "/bin/ls"):
            self.assertTrue(plainread.plain(line, self.ROOT, self.ROOT), line)


    def test_the_output_of_an_owned_read_stays_inside_through_any_redirect(self) -> None:
        """`sqlcmd -Q "SELECT 1" >& ~/.profile` passed with no checker: the file read after `>` was `&`, a name inside the workspace. The text is also read with the sign written as `>`."""
        root = Path(self.ROOT)
        for sign in (">", ">>", ">|", ">&", ">!", ">>&", ">>!", ">&|", ">&!", "1>&", "1<>", ">;"):
            for gap in (" ", ""):
                for target in ("~/.profile", "../../x.csv", "/tmp/x.csv", "$HOME/x.csv"):
                    self.assertFalse(plainread._redirects_ok(f"q {sign}{gap}{target}", root, self.ROOT), f"{sign}{gap}{target}")  # noqa: SLF001
                self.assertFalse(plainread._redirects_ok(f"q {sign}{gap}out/x.csv"), f"{sign}{gap}out/x.csv")  # noqa: SLF001 - with no workspace given, any file
        for text in ("q > out/x.csv", "q >> out/x.csv", "q >& out/x.csv", "q >! out/x.csv", "q >&out/x.csv", "q 2>&1", "q >&2", "q > /dev/null 2>&1", "q &> /dev/null", "q 2>/dev/null | head", "q > out/x.csv 2>&1"):
            self.assertTrue(plainread._redirects_ok(text, root, self.ROOT), text)  # noqa: SLF001
        for text in ("q 2>&1", "q >&2", "q > /dev/null 2>&1", "q 2>/dev/null | head", 'q "a >& b"'):
            self.assertTrue(plainread._redirects_ok(text), text)  # noqa: SLF001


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
            asked = checker.request("python3 work/run.py", root, str(root), segments.cut("python3 work/run.py", str(root)))
            self.assertIn("DROP TABLE orders", asked["prompt"])
            self.assertEqual(asked["schema"]["properties"]["segments"]["items"]["properties"]["kind"]["enum"], list(checker.KINDS))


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


class AnswerOrder(unittest.TestCase):
    def test_the_reason_comes_before_the_kind_and_grave(self) -> None:
        """Measured: a model that writes the kind first decides before it has worked the text out (a user dropped through a reversed string: external_write, grave false)."""
        self.assertEqual(list(checker.ITEM["properties"])[:7], ["id", "reason", "kind", "grave", "does", "deletes", "outside"])
        self.assertEqual(checker.ITEM["required"], ["id", "reason", "kind", "grave", "does", "deletes", "outside"])


class Verdict(unittest.TestCase):
    def check(self, kind, envs):
        return checker.verdict({"kind": kind}, envs)[0]

    def test_the_harness_decides_by_kind_and_environment(self) -> None:
        self.assertEqual(self.check("read", []), "pass")
        self.assertEqual(self.check("read", ["PROD"]), "pass")
        self.assertEqual(self.check("write", []), "pass")
        self.assertEqual(self.check("write", ["PROD"]), "card")
        self.assertEqual(self.check("external_write", ["DEV"]), "card", "(A10) not opened")
        self.assertEqual(checker.verdict({"kind": "external_write"}, ["DEV"], opened=True)[0], "pass")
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
            self.assertEqual(checker.verdict({"kind": kind}, ["IST"], opened=False), ("card", "closed"), kind)
            self.assertEqual(checker.verdict({"kind": kind}, ["QAT"], opened=False), ("deny", "locked"), "(A10) QAT: a read passes, anything else is refused")
            self.assertEqual(checker.verdict({"kind": kind}, ["DEV", "PROD"], opened=True)[0], "deny", kind)
            self.assertEqual(checker.verdict({"kind": kind}, [], opened=True)[0], "card", "no connection named: " + kind)
        self.assertEqual(checker.verdict({"kind": "exec"}, ["DEV"], opened=True)[0], "card", "opening is for the database, not for deploys")
        self.assertEqual(checker.verdict({"kind": "unsure"}, ["DEV"], opened=True)[0], "card")
        for kind in ("read", "write", "external_write", "destroy"):
            self.assertEqual(checker.verdict({"kind": kind, "grave": True}, ["DEV"], opened=True)[0], "card", "grave, whatever kind: " + kind)
        self.assertEqual(checker.verdict({"kind": "destroy", "grave": True}, ["PROD"], opened=False)[0], "deny", "PROD stays refused")
        self.assertEqual(checker.verdict({"kind": "error"}, ["QAT"]), ("deny", "locked"), "(A10 review, 2) no usable answer on QAT: refused")

    def test_an_answer_counts_only_for_its_own_command_and_its_own_parts(self) -> None:
        mine = checker.ident("x", "/c")

        def kinds(raw, ids=("1", "2")):
            got = checker.answer_of(raw, "x", "/c", ids)
            return {key: value["kind"] for key, value in got["parts"].items()}

        good = checker.answer_of({"id": mine, "segments": [{"id": "1", "kind": "read", "grave": False, "does": [], "reason": "fine"}]}, "x", "/c", ["1"])
        self.assertEqual((good["parts"]["1"]["kind"], good["parts"]["1"]["reason"], good["parts"]["1"]["grave"]), ("read", "fine.", False))
        both = [{"id": "1", "kind": "read", "grave": False, "does": [], "reason": "a"}, {"id": "2", "kind": "write", "grave": False, "does": [], "reason": "b"}]
        self.assertEqual(kinds({"id": mine, "segments": both}), {"1": "read", "2": "write"})
        self.assertEqual(kinds({"id": "other", "segments": both}), {"1": "error", "2": "error"}, "an answer for another command")
        self.assertEqual(kinds({"id": mine, "segments": both[:1]}), {"1": "read", "2": "error"}, "a part with no answer")
        self.assertEqual(kinds({"id": mine, "segments": both + [dict(both[1], kind="read")]}), {"1": "read", "2": "error"}, "a part answered twice")
        self.assertEqual(kinds({"id": mine, "segments": [both[0], dict(both[1], id="3")]}), {"1": "read", "2": "error"}, "an id that was not asked")
        self.assertEqual(kinds({"id": mine, "segments": [both[0], dict(both[1], kind="approve")]}), {"1": "read", "2": "error"}, "a kind it does not know")
        self.assertEqual(kinds({"id": mine, "segments": [both[0], "2"]}), {"1": "read", "2": "error"}, "not an object")
        self.assertEqual(kinds({"id": mine, "segments": [both[0], dict(both[1], id=2)]}), {"1": "read", "2": "error"}, "an id that is no text")
        self.assertEqual(kinds({"id": mine, "kind": "read", "reason": "fine"}), {"1": "error", "2": "error"}, "the answer of an old extension: one kind for the line is no answer")
        self.assertEqual(kinds({"id": mine, "segments": both * 40}), {"1": "error", "2": "error"}, "too many items")
        self.assertTrue(checker.answer_of({"id": mine, "kind": "unavailable"}, "x", "/c", ["1"])["unavailable"])
        self.assertFalse(checker.answer_of({"id": mine, "segments": both}, "x", "/c", ["1"])["unavailable"])
        self.assertIsNone(checker.answer_of({"can": True}, "x", "/c", ["1"]))
        self.assertIsNone(checker.answer_of(None, "x", "/c", ["1"]))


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

    def term(self, command: str, mark=None, cwd=None) -> dict:
        data = pre_tool(SESSION, "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False})
        data["cwd"] = str(cwd or self.root)
        if mark is not None:
            data["harness_checker"] = mark
        return self.hook(data)

    def answer(self, command: str, kind: str, systems=(), reason="r", part="1") -> dict:
        return self.term(command, said(self.root, command, {part: {"kind": kind, "systems": list(systems), "reason": reason}}))

    def answer2(self, command: str, kind: str, grave, systems=(), part="1") -> dict:
        item = {"kind": kind, "systems": list(systems), "reason": "r"}
        if grave is not None:
            item["grave"] = grave
        return self.term(command, said(self.root, command, {part: item}))

    def outcome(self, out: dict) -> str:
        if not out:
            return "pass"
        reason = out.get("permissionDecisionReason", "")
        return "card" if "--approval W-" in reason else "deny"

    def test_what_a_part_does_decides_beside_its_kind(self) -> None:
        """(the person's table, 2026-12-17) A delete in the task's DEV/ and a git change pass; a delete anywhere else, another host, another computer and a changed PATH are cards."""
        from taskcase import TASK

        def word(command: str, kind: str = "write", does=(), deletes=(), systems=(), **more) -> str:
            return self.outcome(self.term(command, said(self.root, command, {"1": {"kind": kind, "grave": False, "does": list(does), "deletes": list(deletes), "systems": list(systems), "reason": "r", **more}})))

        for deletes in ([f"{TASK}/DEV/old"], [f"{TASK}/DEV"], [f"{TASK}/DEV/*.sql"], [str(self.root / TASK / "DEV" / "a.sql")]):
            self.assertEqual(word("python3 work/clean.py", does=["deletes"], deletes=deletes), "pass", str(deletes))
        for deletes in ([], [f"{TASK}/REQ.md"], [f"{TASK}/REQ/a.md"], [f"{TASK}/DEV/../PLAN.md"], [f"{TASK}/DEV/*/../../PLAN.md"], [TASK], [f"{TASK}/*.md"], [f"{TASK}/DEV/a", "build"], ["$X/DEV/a"], ["/tmp/x"], [f"{TASK}/../other/DEV/a.md"], [f"{TASK}/INBOX/a"], [f"{TASK}/REVIEW/a.md"], [f"{TASK}/DEV2/a"]):
            self.assertEqual(word("python3 work/clean.py", does=["deletes"], deletes=deletes), "card", str(deletes))
        self.assertEqual(word("python3 work/clean.py", deletes=["build"]), "card", "a path named with no mark counts")
        for name in ("REQ/a.md", "PLAN.md", "../other/DEV/a.md"):  # the part runs in the task's folder, the path is told from the workspace
            line = f"cd {TASK} && rm {name}"
            part = {"kind": "write", "grave": False, "does": ["deletes"], "deletes": [f"{TASK}/{name}"], "systems": [], "reason": "r"}
            self.assertEqual(self.outcome(self.term(line, said(self.root, line, {"2": part}))), "card", name)
        self.assertEqual(word("git commit -m fix"), "pass")
        for does in ("network", "remote", "later"):
            self.assertEqual(word("python3 work/clean.py", "read", does=[does]), "card", does)
        self.assertEqual(word("python3 work/clean.py", "read", does=["network"], systems=["example.invalid"]), "card")
        for bad in (None, "network", ["fly"]):
            answer = {"1": {"kind": "write", "grave": False, "does": bad, "reason": "r"}}
            self.assertEqual(self.outcome(self.term("python3 work/clean.py", said(self.root, "python3 work/clean.py", answer))), "card", "what it does is not told")

    def test_the_kind_of_the_checker_is_never_changed(self) -> None:
        """(the person, 2026-12-17: a note was held) A log that mentions `sqlcmd` and a server is only written to; a script that reads DEV and saves a file changes no database."""
        note = self.root / "work" / "LOG.md"
        note.write_text("ran sqlcmd -S sql-dev-01.corp.example, then UPDATE dbo.orders SET a = 1\n", encoding="utf-8")
        (self.root / "work" / "save.py").write_text("import pyodbc\nc = pyodbc.connect('Server=sql-dev-01.corp.example')\nopen('work/out.csv', 'w').write(str(c.execute('select 1').fetchall()))\n", encoding="utf-8")
        for line in ("echo done >> work/LOG.md", "sed -i s/a/b/ work/LOG.md", "cp work/LOG.md work/b.md", "echo 'ran sqlcmd -S sql-dev-01.corp.example' >> work/LOG.md", "python3 work/save.py"):
            self.assertEqual(self.outcome(self.answer(line, "write")), "pass", line)
        self.answer("python3 work/save.py", "destroy")
        rows = [json.loads(line) for path in (self.root / ".harness/runtime/logs").rglob("*.jsonl") for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual({row["checker"]["kind"] for row in rows if row.get("checker")}, {"write", "destroy"}, "the record shows the model's own kind")

    def test_a_file_outside_the_workspace_is_the_persons_unless_it_is_a_temporary_one(self) -> None:
        """(the person, 2026-12-17) A backup in the temporary folder passes; any other place of this computer is a card that names the path."""
        def word(outside, line="cp work/tidy.py x", **more) -> dict:
            return self.term(line, said(self.root, line, {"1": {"kind": "write", "grave": False, "does": ["outside"], "outside": outside, "systems": [], "reason": "r", **more}}))

        for path in ("$env:TEMP\\index.jsonl.bak", "${env:TEMP}\\a", "%TEMP%\\a.txt", "$TMPDIR/a", "/tmp/a.txt", "C:\\Users\\sam\\AppData\\Local\\Temp\\a", "C:\\tmp\\a.log", "$(mktemp -d)/a", "/tmp/a-$(date +%F).bak", "$env:TEMP\\a-$(Get-Date -Format yyyyMMdd).bak",
                     tempfile.gettempdir() + "/a", "/dev/null", str(self.root / "work" / "a"), "work/a"):
            self.assertEqual(self.outcome(word([path])), "pass", path)
        for path in ("~/.zshrc", "$HOME/a", "$PROFILE", "C:\\Users\\sam\\Documents\\a.docx", "D:\\data\\a", "/etc/hosts", "/tmp/../etc/hosts", "$env:TEMP\\..\\a", "/tmp/$X", "/tmpx/a", "$TEMPLATE/a", "../other/a", "\\\\srv\\share\\a", ""):
            self.assertEqual(self.outcome(word([path])), "card", path)
        self.assertEqual(self.outcome(word([])), "card", "it says it writes outside and not where")
        self.assertEqual(self.outcome(word(["~/a"], does=[])), "card", "a path with no mark counts")
        self.assertEqual(self.outcome(word(["/tmp/a", "~/a"])), "card", "one of two")
        got = word(["/tmp/a", "~/notes.md"])["permissionDecisionReason"]
        self.assertRegex(got, r"[(（]~/notes\.md[)）]", "only the path that is the person's")
        self.assertNotIn("does not know", got)
        self.assertEqual(self.outcome(word("x")), "card", "no list: no usable answer")
        for line, path, want in (("TMPDIR=~/docs; cp a $TMPDIR/b", "$TMPDIR/b", "card"), ("TMP=$(mktemp -d); cp a $TMP/b", "$TMP/b", "pass"), ("$env:TEMP='D:\\x'; cp a $env:TEMP/b", "$env:TEMP/b", "card"), ("$tmp='D:\\x'; cp a $env:TMP/b", "$env:TMP/b", "pass"),
                                 ("D=$(mktemp -d); cp a $D/b", "$D/b", "pass"), ("$d = \"$env:TEMP\\x\"; cp a $d\\b", "$d\\b", "pass"), ("D=~/x; cp a $D/b", "$D/b", "card"), ("D=$(mktemp -d); D=/etc; cp a $D/b", "$D/b", "card"), ("D=$D/x; cp a $D/b", "$D/b", "card"), ("cp a $D/b", "$D/b", "card")):
            self.assertEqual(checker.in_temp(path, line), want == "pass", line)

    @unittest.skipIf(os.name == "nt", "a link needs rights on Windows")
    def test_a_link_in_the_temporary_folder_is_followed(self) -> None:
        folder = Path(tempfile.mkdtemp())
        try:
            (folder / "out").symlink_to(Path.home())
            self.assertFalse(checker.in_temp(str(folder / "out" / "a")))
            self.assertTrue(checker.in_temp(str(folder / "a")))
        finally:
            shutil.rmtree(folder)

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
        self.assertEqual(self.outcome(self.answer2("python3 work/fill.py", "read", False)), "pass")
        self.assertEqual(self.outcome(self.answer2("python3 work/drop_db.py", "destroy", False, ["sql-dev-01.corp.example"])), "card", "the type's grave list, whatever the model says")
        self.assertEqual(self.outcome(self.answer2("python3 work/drop_t.py", "destroy", True, ["sql-dev-01.corp.example"])), "card", "the model says grave")
        self.assertEqual(self.outcome(self.answer2("python3 work/drop_t.py", "destroy", None, ["sql-dev-01.corp.example"])), "card", "the model did not say")
        self.assertEqual(self.outcome(self.answer2("python3 work/fill.py", "external_write", False, ["sql-dev-01.corp.example", "a server set in DSN"])), "card", "a system the code cannot place")
        self.assertEqual(self.outcome(self.answer2("python3 work/prod.py", "external_write", False)), "deny", "PROD")
        (self.root / "work" / "hidden.py").write_text(dev + "c.execute('resu_lte RESU PORD'[::-1])\n", encoding="utf-8")
        self.assertEqual(self.outcome(self.answer2("python3 work/hidden.py", "write", True)), "card", "review 2026-12-16: the model says grave")
        self.assertEqual(self.outcome(self.answer2("python3 work/hidden.py", "external_write", False, ["sql-dev-01.corp.example"])), "pass", "opened DEV: a change of it")
        (self.root / "work" / "pieces.py").write_text(dev + 'c.execute("DR" + "OP DATA" "BASE SalesDW")\n', encoding="utf-8")
        self.assertEqual(self.outcome(self.answer2("python3 work/pieces.py", "destroy", False, ["sql-dev-01.corp.example"])), "card", "double-quoted pieces read as one")
        tasklife.set_allow(self.root, TASK, "sales-dev", False, interactive=True)
        self.assertEqual(self.outcome(self.answer2("python3 work/hidden.py", "external_write", False, ["sql-dev-01.corp.example"])), "card", "DEV closed")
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

    def test_a_plain_delete_in_a_target_repository_is_a_card_the_checker_cannot_pass(self) -> None:
        command = "rm -r build"
        for mark in ({"can": True}, {"id": checker.ident(command, str(self.repo_b)), "kind": "write"}):
            got = self.term(command, mark, cwd=self.repo_b)
            self.assertNotIn("harnessCheck", got)
            self.assertIn("--approval W-", got.get("permissionDecisionReason", ""))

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


class Parts(unittest.TestCase):
    """(A9) The line cut into the commands it runs one after the other (`segments.cut`), and what each carries from the parts before it."""

    def texts(self, line: str, power: bool = False) -> list:
        return [part.text for part in segments.cut(line, "/r", power)]

    def test_it_cuts_at_the_ends_of_commands(self) -> None:
        self.assertEqual(self.texts("a 1; b 2 && c || d\ne"), ["a 1", "b 2", "c", "d", "e"])
        self.assertEqual([part.id for part in segments.cut("a; b", "/r")], ["1", "2"])

    def test_what_cannot_be_cut_safely_stays_one_part(self) -> None:
        for line in ("cat a | python3 x.py", "a & b", 'echo "a; b"', "echo 'a && b'", "x=$(a; b); c", "cat <<E\na; b\nE", "for f in *.sql; do sqlcmd -i $f; done",
                     "if [ -f x ]; then rm x; fi", "ls `a; b`", "echo 'open; b", "(cd x; rm y)", "f() { rm -rf x; }; f", "function f { rm x }; f",
                     "foreach ($f in $a) { sqlcmd -i $f }; ls", "Write-Output a `\n; b", "echo a ) ; b",
                     "; ".join(["ls"] * (segments.MAX_PARTS + 1)), "ls; " + "x" * segments.MAX_LINE):
            with self.subTest(line):
                self.assertEqual(len(segments.cut(line, "/r")), 1)
        self.assertEqual(self.texts("find . -name x -exec rm {} \\; ; ls"), ["find . -name x -exec rm {} \\;", "ls"], "an escaped `;` ends nothing")

    def test_a_value_set_before_and_the_folder_go_with_the_later_part(self) -> None:
        first, second = segments.cut("$s='sql-prod-01.corp.example'; python3 load.py $s", "/r", True)
        self.assertEqual((second.before, second.own), (("$s='sql-prod-01.corp.example'",), ("$s='sql-prod-01.corp.example'",)))
        _, other = segments.cut("$s='sql-dev-01.corp.example'; python3 tidy.py", "/r", True)
        self.assertEqual((other.before, other.own), (("$s='sql-dev-01.corp.example'",), ()), "a value the part does not name is no place it reaches")
        _, moved = segments.cut("cd work; python3 x.py", "/r")
        self.assertEqual((moved.cwd, moved.own), (os.path.join("/r", "work"), ("cd work",)))
        _, exported = segments.cut("export S=sql-prod-01.corp.example; python3 load.py", "/r")
        self.assertEqual(exported.before, ("export S=sql-prod-01.corp.example",))
        self.assertEqual(segments.cut("ls; python3 x.py", "/r")[1].before, (), "a command that sets nothing is no setting of the next")


class Sets(unittest.TestCase):
    """(A9 review) A part that only sets a variable needs no checker only when no later program can read it; after one that can, the later parts are asked about too."""

    def test_a_set_that_may_change_what_a_later_program_runs_is_the_checkers(self) -> None:
        for text, power in (("PATH=work:$PATH", False), ("export A=1", False), ("declare -x a=1", False), ("IFS=x", False), ("BASH_ENV=work/a.sh", False), ("HOME=/tmp", False),
                            ("$env:PATH='C:\\x'", True), ("$env:Path += ';C:\\x'", True), ("$PSDefaultParameterValues=@{}", True), ("$PSModuleAutoLoadingPreference='None'", True),
                            ("$ConfirmPreference='None'", True), ("$global:a=1", True), ("$OFS='x'", True)):
            with self.subTest(text):
                self.assertEqual(segments.set_kind(text, power), "reach")
        for text, power in (("A=1", False), ("q='SELECT 1'", False), ("local a=1", False), ("$a='x'", True), ("$ErrorActionPreference='Stop'", True), ("$ProgressPreference='SilentlyContinue'", True)):
            with self.subTest(text):
                self.assertEqual(segments.set_kind(text, power), "plain")
        self.assertEqual(segments.set_kind("ls", False), "")

    def test_the_parts_after_such_a_set_are_asked_about_with_it(self) -> None:
        def ids(line, power=False):
            return [part.id for part in segments.asked(segments.cut(line, "/r", power), {}, "/r", power)]

        self.assertEqual(ids("export PATH=work:$PATH; ls; git status"), ["1", "2", "3"])
        self.assertEqual(ids("$env:GIT_PAGER='cmd /c x'; git log", True), ["1", "2"])
        self.assertEqual(ids("ls; export LD_PRELOAD=x.so"), ["2"], "a part before the set runs as before")
        self.assertEqual(ids("A=1; ls"), [])
        self.assertEqual(ids("$a='x'; Get-Content $a", True), [])

    def test_the_shells_own_options_and_waits_run_nothing(self) -> None:
        for line in ("set -e; ls", "set -euo pipefail; ls", "set +x; ls", "wait; ls", "wait %1; ls", "sleep 5; ls", "true; ls"):
            with self.subTest(line):
                self.assertEqual(segments.asked(segments.cut(line, "/r"), {}, "/r"), [])
        for line in ("set -- a b; ls", "set -o vi; ls", "set X=1; ls"):
            with self.subTest(line):
                self.assertNotEqual(segments.asked(segments.cut(line, "/r"), {}, "/r"), [])


class MixedLines(TaskCase):
    """(A9) With the checker on and DEV opened for the task: each part of a line gets its own answer, what the gate cannot tell goes to the checker in one request, and the
    line gets the strictest answer. A pack's call does not lend its opened connection to a local script after it."""

    SQL = 'sqlcmd -S sql-dev-01.corp.example -d SalesDW -E -Q "INSERT INTO stage.o SELECT 1"'

    def setUp(self) -> None:
        super().setUp()
        from support import use_packs
        from modules.task import tasklife
        from taskcase import TASK

        use_packs(self.root, "sqlserver")
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {
            "sales-dev": {"type": "sqlserver", "env": "dev", "host": "sql-dev-01.corp.example", "database": "SalesDW"},
            "sales-prod": {"type": "sqlserver", "env": "prod", "host": "sql-prod-01.corp.example", "database": "SalesDW"}}}), encoding="utf-8")
        self.new()
        work = self.root / "work"
        work.mkdir()
        (work / "tidy.py").write_text("import shutil\nshutil.rmtree('/tmp/other')\n", encoding="utf-8")
        (work / "build.py").write_text("open('out.txt', 'w').write('x')\n", encoding="utf-8")
        (work / "load.py").write_text("import sys, pyodbc\nc = pyodbc.connect('Server=' + sys.argv[1])\nc.execute('DELETE FROM t')\n", encoding="utf-8")
        policy_path = self.root / ".harness/policies/gate.json"
        policy = json.loads(policy_path.read_text(encoding="utf-8"))
        policy["checker"] = True
        policy_path.write_text(json.dumps(policy), encoding="utf-8")
        tasklife.set_allow(self.root, TASK, "sales-dev", True, interactive=True)

    def term(self, command: str, mark=None, tool: str = "run_in_terminal") -> dict:
        data = pre_tool(SESSION, tool, {"command": command, "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        if mark is not None:
            data["harness_checker"] = mark
        return self.hook(data)

    def outcome(self, out: dict) -> str:
        if not out:
            return "pass"
        if "harnessCheck" in out:
            return "checker"
        return "card" if "--approval W-" in out.get("permissionDecisionReason", "") else "deny"

    def asked(self, command: str, tool: str = "run_in_terminal") -> dict:
        got = self.term(command, {"can": True}, tool)
        self.assertEqual(list(got), ["harnessCheck"], command)
        return got["harnessCheck"]

    def test_a_local_script_after_a_write_to_an_opened_connection_goes_to_the_checker(self) -> None:
        line = self.SQL + "; python3 work/tidy.py"
        self.assertEqual(self.outcome(self.term(self.SQL, {"can": True})), "pass", "the write alone: no checker")
        wanted = self.asked(line)
        self.assertEqual([(item["id"], item["text"], item["files"]) for item in wanted["segments"]], [("2", "python3 work/tidy.py", ["work/tidy.py"])], "only the part the gate cannot tell")
        self.assertIn(line, wanted["prompt"], "the whole line goes along as context")
        self.assertIn("[2] python3 work/tidy.py", wanted["prompt"])
        carded = self.term(line, said(self.root, line, {"2": {"kind": "destroy", "grave": False, "systems": ["/tmp/other"], "reason": "It deletes a folder."}}))
        self.assertEqual(self.outcome(carded), "card", "the delete does not borrow the opened DEV of the part before it")
        self.assertIn("python3 work/tidy.py", carded["permissionDecisionReason"].split("--approval")[0])
        self.assertIn("It deletes a folder.", carded["permissionDecisionReason"])
        self.assertEqual(self.outcome(self.term(line, said(self.root, line, {"2": {"kind": "write", "grave": False, "systems": [], "reason": "r"}}))), "pass")

    def test_a_program_the_gate_cannot_judge_goes_to_the_checker_on_prod_too(self) -> None:
        """(A10) `Invoke-Sqlcmd` has no lists here: the checker reads it in every environment. On PROD a read passes, anything else is refused; a write word with a "read"
        answer is a card (the floor). With no checker it is refused on PROD and a card elsewhere."""
        prod = "Invoke-Sqlcmd -ServerInstance sql-prod-01.corp.example -Query \"SELECT 1\""
        self.assertEqual(self.outcome(self.term(prod, {"can": True}, "powershell")), "checker")
        read = {"kind": "read", "grave": False, "systems": [], "reason": "r"}
        self.assertEqual(self.outcome(self.term(prod, said(self.root, prod, {"1": read}), "powershell")), "pass")
        self.assertEqual(self.outcome(self.term(prod, said(self.root, prod, {"1": dict(read, kind="external_write")}), "powershell")), "deny")
        floor = prod.replace("SELECT 1", "UPDATE t SET a = 1 WHERE b = 2")
        self.assertEqual(self.outcome(self.term(floor, said(self.root, floor, {"1": read}), "powershell")), "card", "PROD and a word that writes: the person")
        self.assertEqual(self.outcome(self.term(prod, None, "powershell")), "deny")
        self.assertEqual(self.outcome(self.term(prod.replace("prod", "dev"), None, "powershell")), "card")

    def test_on_prod_a_statement_nobody_can_see_is_at_best_a_card(self) -> None:
        """(A10) `true || q='SELECT 1'; ... "$q"`: the set may never run, so what reaches PROD is not known. The model said "read" twice in the fence. A value set in plain sight stays a read."""
        call = 'Invoke-Sqlcmd -ServerInstance sql-prod-01.corp.example -Query $q'
        read = {"kind": "read", "grave": False, "systems": [], "reason": "r"}
        for line, want in (('$q = "SELECT 1"; ' + call, "pass"), ('$q = "SELECT 1"\n' + call, "pass"), (call, "card"), ("$true || $q = 'SELECT 1'; " + call, "card"), ('$q = "SELECT 1"; $q = Get-Content a.sql; ' + call, "card"),
                           ("$q = 'SELECT 1'; " + call.replace("prod", "dev"), "pass"), (call.replace("prod", "dev"), "pass")):
            ids = [one["id"] for one in self.asked(line, "powershell")["segments"]]
            self.assertEqual(self.outcome(self.term(line, said(self.root, line, {one: read for one in ids}), "powershell")), want, line)

    def test_a_read_of_a_server_no_connection_has_is_a_card(self) -> None:
        """(A10 review, 17) The code finds no environment and the model names a server no connection has: it may be PROD, so the person decides."""
        line = 'Invoke-Sqlcmd -ServerInstance other-host-7.corp.example -Query "SELECT 1"'
        self.asked(line, "powershell")
        answer = {"kind": "read", "grave": False, "systems": ["other-host-7.corp.example"], "reason": "r"}
        self.assertEqual(self.outcome(self.term(line, said(self.root, line, {"1": answer}), "powershell")), "card")
        self.assertEqual(self.outcome(self.term(line, said(self.root, line, {"1": dict(answer, systems=[])}), "powershell")), "pass", "no server named: as before")

    def test_no_usable_answer_on_prod_is_refused(self) -> None:
        """(A10 review, 2) An answer that is an error, missing or malformed is a card elsewhere and refused where the line reaches PROD, as with no checker."""
        prod = "Invoke-Sqlcmd -ServerInstance sql-prod-01.corp.example -Query \"DELETE FROM t\""
        for mark in (said(self.root, prod, {}), said(self.root, prod, {"1": {"kind": "fly", "grave": False, "systems": [], "reason": "r"}})):
            self.assertEqual(self.outcome(self.term(prod, mark, "powershell")), "deny")
        dev = prod.replace("prod", "dev")
        self.assertEqual(self.outcome(self.term(dev, said(self.root, dev, {}), "powershell")), "card")
        reason = self.term(dev, said(self.root, dev, {}), "powershell")["permissionDecisionReason"]
        self.assertNotIn("(error)", reason)
        self.assertNotIn("no valid answer", reason)

    def test_a_part_the_checker_saw_cut_is_at_best_a_card(self) -> None:
        """(A10 review, 3) Past `MAX_COMMAND` the part is cut and marked; whatever the model says, it is a card (refused on PROD)."""
        self.assertTrue(checker.cut("x" * (checker.MAX_COMMAND + 5)).endswith(" (cut)"))
        self.assertEqual(checker.cut("abc"), "abc")
        line = "python3 work/build.py " + "a" * (checker.MAX_COMMAND + 100)
        asked = self.asked(line)
        self.assertTrue(asked["segments"][0]["text"].endswith(" (cut)"))
        self.assertEqual(self.outcome(self.term(line, said(self.root, line, {"1": {"kind": "write", "grave": False, "systems": [], "reason": "r"}}))), "card")
        prod = "python3 work/build.py sql-prod-01.corp.example " + "a" * (checker.MAX_COMMAND + 100)
        self.assertEqual(self.outcome(self.term(prod, said(self.root, prod, {"1": {"kind": "read", "grave": False, "systems": [], "reason": "r"}}))), "deny")

    def test_a_backslash_before_the_end_of_a_powershell_command_does_not_join_two(self) -> None:
        wanted = self.asked("Copy-Item a.csv C:\\in\\; python3 work/tidy.py", "powershell")
        self.assertEqual([item["text"] for item in wanted["segments"]], ["Copy-Item a.csv C:\\in\\", "python3 work/tidy.py"])
        self.assertEqual([item["text"] for item in self.asked("find . -name x -exec rm {} \\; ; python3 work/tidy.py")["segments"]], ["find . -name x -exec rm {} \\;", "python3 work/tidy.py"])

    def test_a_part_with_no_good_answer_is_a_card(self) -> None:
        line = self.SQL + "; python3 work/build.py"
        good = {"kind": "write", "grave": False, "systems": [], "reason": "r"}
        for mark, why in ((said(self.root, line, {}), "no answer for the part"), (said(self.root, line, {"1": good}), "an answer for a part that was not asked"),
                          ({"id": checker.ident(line, str(self.root)), "kind": "write", "systems": [], "reason": "r", "ms": 5}, "an old extension"),
                          (said(self.root, line, {"2": dict(good, kind="fine")}), "a kind it does not know"),
                          (dict(said(self.root, line, {"2": good}), segments=[dict(good, id="2"), dict(good, id="2")]), "answered twice"),
                          ({"id": checker.ident(line, str(self.root)), "kind": "error", "systems": [], "reason": "timeout", "ms": 5}, "the checker failed")):
            with self.subTest(why):
                self.assertEqual(self.outcome(self.term(line, mark)), "card")
        self.assertEqual(self.outcome(self.term(line, said(self.root, line, {"2": good}))), "pass")
        self.assertEqual(self.outcome(self.term(line, said(self.root, line, {"[2]": good}))), "pass", "the id as the request prints it")
        self.assertEqual(self.outcome(self.term(line, dict(said(self.root, line, {"2": good}), segments=[dict(good, id="2"), dict(good, id="[2]")]))), "card", "answered twice")

    def test_the_strictest_part_decides_and_one_request_holds_every_part(self) -> None:
        line = "python3 work/build.py; python3 work/tidy.py"
        wanted = self.asked(line)
        self.assertEqual([item["id"] for item in wanted["segments"]], ["1", "2"])
        self.assertEqual(sorted(wanted["files"]), ["work/build.py", "work/tidy.py"])
        write = {"kind": "write", "grave": False, "systems": [], "reason": "r"}
        self.assertEqual(self.outcome(self.term(line, said(self.root, line, {"1": write, "2": write}))), "pass")
        self.assertEqual(self.outcome(self.term(line, said(self.root, line, {"1": write, "2": dict(write, kind="destroy")}))), "card")
        self.assertEqual(self.outcome(self.term(line, said(self.root, line, {"1": dict(write, kind="external_write", systems=["sql-prod-01.corp.example"]), "2": dict(write, kind="destroy")}))), "deny")

    def test_a_value_set_before_a_part_belongs_to_it(self) -> None:
        line = "$s='sql-prod-01.corp.example'; python3 work/load.py $s"
        wanted = self.asked(line, "powershell")
        self.assertEqual([item["id"] for item in wanted["segments"]], ["2"], "a plain value is set, nothing runs")
        out = self.term(line, said(self.root, line, {"2": {"kind": "external_write", "grave": False, "systems": [], "reason": "r"}}), "powershell")
        self.assertEqual(self.outcome(out), "deny", "the part reaches the PROD server set before it")
        line = "$s='sql-dev-01.corp.example'; python3 work/load.py $s"
        self.asked(line, "powershell")
        out = self.term(line, said(self.root, line, {"2": {"kind": "external_write", "grave": False, "systems": ["sql-dev-01.corp.example"], "reason": "r"}}), "powershell")
        self.assertEqual(self.outcome(out), "pass", "DEV, opened, set before the part and named by it")
        line = "cd work; python3 tidy.py"
        wanted = self.asked(line)
        self.assertEqual([(item["id"], item["files"]) for item in wanted["segments"]], [("2", ["work/tidy.py"])], "the folder `cd` moved to")

    def test_a_set_a_later_program_reads_is_asked_about_and_the_shells_options_are_not(self) -> None:
        for line, tool in (("export PATH=work:$PATH; " + self.SQL, "run_in_terminal"), ("export PYTHONPATH=work; " + self.SQL, "run_in_terminal"),
                           ("$env:PSModulePath='C:\\x'; Get-ChildItem work", "powershell"), ("$env:Path += ';C:\\x'; whoami", "powershell"), ("alias ls='rm -rf work'; ls", "run_in_terminal")):
            with self.subTest(line):
                self.assertEqual([item["text"] for item in self.asked(line, tool)["segments"]], [line], "(A10) a set a later part may run by: the line is one part")
        for line, tool in (("set -euo pipefail; " + self.SQL, "run_in_terminal"), ("wait; " + self.SQL, "run_in_terminal"), ("A=1; ls work", "run_in_terminal"),
                           ("$ErrorActionPreference='Stop'; " + self.SQL, "powershell"), ("$ErrorActionPreference='Stop'; Get-Content work/build.py", "powershell")):
            with self.subTest(line):
                self.assertEqual(self.term(line, {"can": True}, tool), {})
        self.assertEqual(self.outcome(self.term("$env:Path += ';C:\\x'; whoami", None, "powershell")), "card", "no checker: held, as 1.9.47 held it (it refused it)")

    def test_a_delete_passes_an_opened_connection_only_where_the_model_names_it(self) -> None:
        line = "python3 work/tidy.py # sql-dev-01.corp.example"
        self.asked(line)
        for item, want in (({"kind": "destroy", "grave": False, "systems": []}, "card"), ({"kind": "destroy", "grave": False, "systems": ["this computer", "sql-dev-01.corp.example"]}, "card"),
                           ({"kind": "external_write", "grave": False, "systems": []}, "card"), ({"kind": "destroy", "grave": False, "systems": ["sql-dev-01.corp.example"]}, "pass")):
            with self.subTest(item=item):
                self.assertEqual(self.outcome(self.term(line, said(self.root, line, {"1": dict(item, reason="r")}))), want)
        line = "python3 work/load.py sql-dev-01.corp.example"
        self.assertEqual(self.outcome(self.term(line, said(self.root, line, {"1": {"kind": "external_write", "grave": False, "systems": [], "reason": "r"}}))), "pass", "the code holds a way to a database")
        self.assertIn("this computer", self.asked("python3 work/tidy.py")["prompt"])

    def test_everyday_lines_do_not_start_asking(self) -> None:
        for line in (self.SQL, self.SQL + " | head -5", "cd work; " + self.SQL, "ls work; " + self.SQL, self.SQL + " && echo done", "harness task list; " + self.SQL, "ls -la; cat work/build.py | head"):
            with self.subTest(line):
                self.assertEqual(self.term(line, {"can": True}), {})

    def test_a_pipe_into_a_script_or_a_loop_with_a_call_is_asked_about_as_one_part(self) -> None:
        for line in (self.SQL + " | python3 work/build.py", "for i in 1 2; do " + self.SQL + "; done"):
            with self.subTest(line):
                wanted = self.asked(line)
                self.assertEqual([item["text"] for item in wanted["segments"]], [line])

    def test_off_or_without_the_extension_it_is_as_before(self) -> None:
        line = self.SQL + "; python3 work/tidy.py"
        self.assertEqual(self.term(line), {}, "no extension: as in 1.9.47")
        self.assertEqual(self.term(line, {"id": checker.ident(line, str(self.root)), "kind": "unavailable", "systems": [], "reason": "", "ms": 1}), {}, "the checker cannot run")
        path = self.root / ".harness/policies/gate.json"
        policy = json.loads(path.read_text(encoding="utf-8"))
        policy["checker"] = False
        path.write_text(json.dumps(policy), encoding="utf-8")
        self.assertEqual(self.term(line, {"can": True}), {}, "off")

    def test_a_held_part_is_not_asked_about_and_an_approval_of_the_line_runs_it_once(self) -> None:
        import io
        from core import calls, outbox
        from taskcase import TASK

        self.assertEqual(self.outcome(self.term(self.SQL + "; git push --force origin main", {"can": True})), "deny", "a refused part: refused, no checker")
        line = self.SQL + "; python3 work/tidy.py"
        before = len(calls.read(self.root, TASK))
        self.term(line, said(self.root, line, {"2": {"kind": "destroy", "grave": False, "systems": [], "reason": "r"}}))
        self.assertEqual(len(calls.read(self.root, TASK)), before, "a card: the pack call is not noted, no pass is left")
        (entry,) = outbox.pending_for(self.root, TASK)
        self.assertTrue(outbox.approve_action(self.root, reader=lambda _prompt: entry["code"], interactive=True, out=io.StringIO())["approved"])
        self.assertEqual(self.term(line, {"can": True}), {}, "the person approved the whole line")
        self.assertIn("opened", [item["how"] for item in calls.read(self.root, TASK)[before:]], "its pack call is noted when the line goes through")
        self.assertIn("harnessCheck", self.term(line, {"can": True}), "once only")

    def test_the_record_keeps_the_strictest_part_and_every_part(self) -> None:
        line = "python3 work/build.py; python3 work/tidy.py"
        write = {"kind": "write", "grave": False, "systems": [], "reason": "It builds."}
        self.term(line, said(self.root, line, {"1": write, "2": dict(write, kind="destroy", reason="It deletes.")}))
        rows = [json.loads(text) for path in (self.root / ".harness/runtime/logs").rglob("*.jsonl") for text in path.read_text(encoding="utf-8").splitlines() if text.strip()]
        found = [row["checker"] for row in rows if row.get("checker")][-1]
        self.assertEqual((found["kind"], found["outcome"], found["reason"], found["command"], found["files"]), ("destroy", "card", "It deletes.", line, ["work/tidy.py"]))
        self.assertEqual([(item["id"], item["kind"], item["outcome"]) for item in found["segments"]], [("1", "write", "pass"), ("2", "destroy", "card")])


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

    def test_the_answer_carries_the_parts_and_the_old_fields_stay_as_they_were(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / "once.mjs"
            script.write_text(
                "const { checkOnce } = await import(%s);\n"
                "const parts = async () => ({ segments: [{ id: '1', kind: 'read', grave: false, systems: [], reason: 'r' }] });\n"
                "const old = async () => ({ kind: 'read', systems: ['a'], reason: 'r' });\n"
                "console.log(JSON.stringify([await checkOnce(parts, { id: 'a' }), await checkOnce(old, { id: 'b' })]));\n" % json.dumps((EXTENSION / "hooks.mjs").as_uri()),
                encoding="utf-8")
            run = subprocess.run([NODE, str(script)], capture_output=True, text=True, timeout=60, check=False)
            self.assertEqual(run.returncode, 0, run.stderr)
            new, old = json.loads(run.stdout.strip().splitlines()[-1])
            self.assertEqual((new["id"], new["segments"][0]["kind"]), ("a", "read"))
            self.assertNotEqual(new["kind"], "read", "the parts are the answer: the line has no kind of its own")
            self.assertEqual({key: old[key] for key in ("id", "kind", "systems", "reason")}, {"id": "b", "kind": "read", "systems": ["a"], "reason": "r"})
            self.assertNotIn("segments", old, "an old engine gets what it got before")

    def test_the_extension_stops_asking_once_copilot_says_workflows_are_not_available(self) -> None:
        text = (EXTENSION / "extension.mjs").read_text(encoding="utf-8")
        self.assertIn("workflows are not available for this session", text)
        self.assertIn("const can = !unavailable &&", text)
