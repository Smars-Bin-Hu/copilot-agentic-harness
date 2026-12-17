"""1.9.48 (fixes from the work PC): what the gate cannot read gets a way forward, PowerShell values pass, a variable whose text changes is never put in, and `sqlcmd -i` says why a file was not read.

Through the real hook (a subprocess), with the SQL Server pack and lists of `test_gate_lists.ListedCase`: a dev connection (`localhost,14332`) and a prod one."""

from __future__ import annotations

import io
import json
import unittest
from typing import Any, Dict, Optional

import support  # noqa: F401 - the engine on sys.path
from support import pre_tool
from taskcase import SESSION, TASK
from test_gate_lists import SERVER, ListedCase

from core import calls, messages, outbox, tasks
from modules.gate import checker, external
from modules.gate.terminal import drive_type as REAL_DRIVE_TYPE

UPDATE = f'{SERVER} -Q "UPDATE t SET a = 1 WHERE b = 2"'  # on the write list: a card while the connection is closed, a pass once opened


class Values(unittest.TestCase):
    """(A10) Layer 1 does not work out what a PowerShell value does: a segment that starts with `$` is not sure (the checker reads it), a value that holds a call is that call."""

    def judged(self, command: str) -> list:
        return [(item.unseen, decision) for item, decision in external.classify(command, {"db": {"reach": {"cli": "sqlcmd"}, "env": "dev"}}, unseen=True, power=True)]

    def test_a_value_is_not_sure(self) -> None:
        for line in ("$r.Rows[0].Name", "$x.Count; $c.ExecuteNonQuery()", "$c.Open()", "& $x -Query 1", "$x foo", "$ExecutionContext.InvokeCommand.InvokeScript('x')"):
            with self.subTest(line):
                self.assertIn((True, external.HUMAN), self.judged(line))

    def test_a_value_that_holds_a_call_is_judged_as_that_call(self) -> None:
        self.assertIn((False, external.decide({"env": "dev"}, "dev", external.WRITE)), self.judged('$x = sqlcmd -S s -Q "DROP TABLE t"'))


class Keeps(unittest.TestCase):
    """(A10) `_Ctx.keeps`: a variable's text is put in only on a flat line that sets it once."""

    def keeps(self, line: str, power: bool) -> bool:
        ctx = external._Ctx(line=line)  # noqa: SLF001
        ctx.power = power
        return ctx.keeps("q")

    def test_a_variable_set_once_on_a_flat_line_is_put_in(self) -> None:
        self.assertTrue(self.keeps("$q = 'SELECT 1'; sqlcmd -Q $q", True))
        self.assertTrue(self.keeps("q='SELECT 1'; sqlcmd -Q \"$q\"", False))
        self.assertTrue(self.keeps("export q='SELECT 1'; sqlcmd -Q \"$q\"", False))

    def test_any_other_line_is_never_put_in(self) -> None:
        for line in ("$q='a'; $q = 'b' + 'c'", "$q='a'; [string]$q='b'", "$q='a'; $q += 'b'", "$Q='a'; $q='b'", "$q='a'; foreach ($q in 'b') { }", "$q='a'; ${q} = 'b'",
                     "$q='a'; $script:q = 'b'", "$q='a'; 'b' | Tee-Object -Variable q", "$q='a'; $null = ($q = 'b')", "$q='a'; $z = $q = 'b'", "if ($false) { $q='a' }", "$q='a'; $q++"):
            with self.subTest(line):
                self.assertFalse(self.keeps(line, True))
        for line in ("q='a'; q+='b'", "q='a'; read q", "q='a'; for q in b; do x; done", "q='a'; printf -v q b", "q='a'; : \"${q:=b}\"", "q='a'; declare -n r=q", "q='a'; mapfile -t q",
                     "q='a'; eval x", "true || q='a'", "if false; then q='a'; fi", "q='b'; (q='a')", "q='a'; let q=1", "q='a'; source ./set.sh"):
            with self.subTest(line):
                self.assertFalse(self.keeps(line, False))


class Hook(ListedCase):
    def setUp(self) -> None:
        super().setUp()
        path = self.root / ".harness/policies/gate.json"
        policy = json.loads(path.read_text(encoding="utf-8"))
        policy["checker"] = True
        path.write_text(json.dumps(policy), encoding="utf-8")

    def ps(self, command: str, mark: Optional[Dict[str, Any]] = None, agent: str = "", tool: str = "powershell") -> Dict[str, Any]:
        data = pre_tool(SESSION, tool, {"command": command})
        data["cwd"] = str(self.root)
        if mark is not None:
            data["harness_checker"] = mark
        if agent:
            data["agent_type"] = agent
        return self.hook(data)

    def answer(self, command: str, kind: str, parts=("1",)) -> Dict[str, Any]:
        return self.ps(command, {"id": checker.ident(command, str(self.root)), "kind": "segments", "segments": [{"id": part, "kind": kind, "grave": False, "does": [], "deletes": [], "systems": [], "reason": "It reads."} for part in parts], "ms": 5})

    def outcome(self, out: Dict[str, Any]) -> str:
        if not out:
            return "pass"
        if "harnessCheck" in out:
            return "checker"
        return "card" if "--approval W-" in out.get("permissionDecisionReason", "") else "deny"

    def approve_all(self) -> None:
        for entry in outbox.pending_for(self.root, TASK):
            self.assertTrue(outbox.approve_action(self.root, reader=lambda _prompt, code=entry["code"]: code, interactive=True, out=io.StringIO())["approved"])

    def test_everyday_powershell_with_the_pack_on(self) -> None:
        """(A10) Layer 1 does not work out what a PowerShell value does: the checker reads it. A variable set once on a flat line is put in."""
        for line in ("Get-Content PLAN.md | ForEach-Object { if ($_.Length -gt 400) { $_.Substring(0,400) } else { $_ } }", "$x = Get-Content PLAN.md; $x.Count"):
            self.assertEqual(self.outcome(self.ps(line, {"can": True})), "checker", line)
        self.assertEqual(self.ps(f"$q = 'SELECT 1'; {SERVER} -Q $q"), {})

    def test_an_unseen_line_goes_to_the_checker_which_decides(self) -> None:
        line = "$c.Open()"
        self.assertEqual(self.outcome(self.ps(line, {"can": True})), "checker")
        self.assertEqual(self.outcome(self.answer(line, "read")), "pass")
        self.assertEqual(self.outcome(self.answer(line, "unsure")), "card")

    def test_without_the_checker_an_unseen_line_is_a_card_and_an_approval_runs_it_once(self) -> None:
        line = f"$c.Open(); {UPDATE}"
        self.assertEqual(self.outcome(self.ps(line)), "card")
        self.assertEqual(len(outbox.pending_for(self.root, TASK)), 1, "one card for the whole line")
        self.approve_all()
        self.assertEqual(self.ps(line), {}, "the person approved the line")
        self.assertIn(("write", "approved"), [(item["verb"], item["how"]) for item in calls.read(self.root, TASK)], "the pack's part is noted for the task (its pass: test_writepass)")
        self.assertEqual(self.outcome(self.ps(line)), "card", "once only")

    def test_the_checker_never_speaks_for_another_part_that_is_held(self) -> None:
        line = f"$c.Open(); {UPDATE}"
        self.assertEqual(self.outcome(self.ps(line, {"can": True})), "card", "the write waits for the person: the checker is not asked")
        self.assertEqual(self.outcome(self.answer(line, "read")), "card", "an answer for it lets nothing through either")
        before = len(outbox.pending_for(self.root, TASK))
        self.assertEqual(self.outcome(self.ps(f'$c.Open(); {SERVER} -Q "DROP TABLE t"', {"can": True})), "deny", "a part the gate refuses: refused")
        self.assertEqual(len(outbox.pending_for(self.root, TASK)), before)

    def test_a_line_the_checker_passes_leaves_the_passes_of_its_pack_calls(self) -> None:
        self.open_connection()
        line = f"$c.Open(); {UPDATE}"
        self.assertEqual(self.outcome(self.ps(line, {"can": True})), "checker", "the write passes on the opened connection: only the unseen part is left")
        asked = self.ps(line, {"can": True})["harnessCheck"]
        self.assertEqual([(item["id"], item["text"]) for item in asked["segments"]], [("1", "$c.Open()")], "(A9) the unseen part goes the road of every part the gate cannot tell")
        self.assertEqual(self.outcome(self.answer(line, "read")), "pass")
        self.assertEqual(calls.read(self.root, TASK)[-1]["how"], "opened")

    def test_what_the_gate_cannot_read_is_not_sure(self) -> None:
        """(A10) An encoded command goes to the checker, or a card with no checker. A program set in its own command (`S=... $S`) runs nothing it says: refused. A subagent's call stays refused."""
        self.assertEqual(self.outcome(self.ps("S='sqlcmd -Q x' $S", {"can": True}, tool="run_in_terminal")), "deny")
        for line, tool in (("powershell -enc ZQBjAGgAbwA=", "powershell"),):
            with self.subTest(line):
                self.assertEqual(self.outcome(self.ps(line, {"can": True}, tool=tool)), "checker")
                self.assertEqual(self.outcome(self.ps(line, tool=tool)), "card")
        before = len(outbox.pending_for(self.root, TASK))
        for mark in (None, {"can": True}):
            self.assertEqual(self.outcome(self.ps("$c.Open()", mark, "reviewer")), "deny")
        self.assertEqual(len(outbox.pending_for(self.root, TASK)), before, "no card")

    def test_an_unseen_program_on_a_prod_server_stays_refused(self) -> None:
        """Round 3: `& $a -S <prod>` was refused on 1.9.47 and stays refused, never a card. (A10) A line only the checker can read goes to it on PROD too."""
        before = len(outbox.pending_for(self.root, TASK))
        line = "$a = 'sqlcmd'; & $a -S localhost,14339 -Q 'drop table t'"
        self.assertEqual(self.outcome(self.ps(line)), "deny")
        self.assertEqual(self.outcome(self.ps(line, {"can": True})), "deny", "a rule of the terminal holds `& $a` for the person: on PROD that is refused")
        self.assertEqual(self.outcome(self.ps("$c.Open(); sqlcmd -S localhost,14339 -Q 'SELECT 1'", {"can": True})), "checker", "what only the checker can read goes to it on PROD too")
        self.assertEqual(len(outbox.pending_for(self.root, TASK)), before, "no card")
        for mark in ({"can": True}, None):  # a rule of the terminal holds `& $a` for the person (it is not handed to the checker)
            self.assertEqual(self.outcome(self.ps("$a = 'sqlcmd'; & $a -S localhost,14332 -Q 'drop table t'", mark)), "card")

    def test_autorun_without_the_checker_refuses_as_before(self) -> None:
        path = tasks.state_file(self.root, TASK)
        data = json.loads(path.read_text(encoding="utf-8"))
        data["autorun"] = {"state": "on"}
        path.write_text(json.dumps(data), encoding="utf-8")
        out = self.ps("$c.Open()")
        self.assertEqual(self.outcome(out), "deny")
        self.assertEqual(self.outcome(self.ps("$c.Open()", {"can": True})), "checker", "with the checker it reads the line")

    def test_a_variable_whose_text_changes_is_not_put_in(self) -> None:
        for line, tool in ((f"$q='SELECT 1'; $q = 'DROP TABLE ' + 't'; {SERVER} -Q $q", "powershell"), (f"$q='SELECT 1'; [string]$q='DROP TABLE t'; {SERVER} -Q $q", "powershell"),
                           (f"$q='SELECT 1'; $q += '; DROP TABLE t'; {SERVER} -Q $q", "powershell"), (f"q='SELECT 1'; q+='; DROP TABLE t'; {SERVER} -Q \"$q\"", "run_in_terminal"),
                           (f"q='SELECT 1'; read q <<< 'DROP TABLE t'; {SERVER} -Q \"$q\"", "run_in_terminal"), (f"true || q='SELECT 1'; {SERVER} -Q \"$q\"", "run_in_terminal")):
            with self.subTest(line):
                self.assertNotEqual(self.ps(line, tool=tool), {})
        self.assertEqual(self.ps(f"q='SELECT 1'; {SERVER} -Q \"$q\"", tool="run_in_terminal"), {}, "set once, plainly: put in")


class Drives(unittest.TestCase):
    """(A10) A line that names a shared folder (UNC, or a drive letter that is no disk of this computer: `terminal.drive_type`, replaced here) passes layer 1 only as a line of plain
    reads with plain words. Any other waits for the person; with the checker on, the checker takes it (`Compiled.handed`)."""

    KINDS = {"y": 4, "x": 4, "c": 3, "d": 2, "r": 6, "z": 1}

    def setUp(self) -> None:
        from unittest import mock

        from modules.gate import policy, terminal

        self.terminal = terminal
        self.compiled = policy.Compiled(json.loads((support.REPO / ".harness/policies/gate.json").read_text(encoding="utf-8")))
        self.looked: list = []
        patch = mock.patch.object(terminal, "drive_type", side_effect=self.kind)
        patch.start()
        self.addCleanup(patch.stop)

    def kind(self, letter: str) -> int:
        self.looked.append(letter)
        return self.KINDS.get(letter.lower(), -1)

    def held(self, line: str) -> bool:
        return self.terminal._check(line, self.compiled) is not None

    WRITES = (r"Clear-Content \\srv\share\a", r"Set-Content -Path:\\srv\share\x.txt a", r"Expand-Archive a.zip \\srv\share\o", r"Compress-Archive C:\a \\srv\share\a.zip",
              r"Start-Transcript -Path \\srv\share\t.txt", r"Set-ItemProperty \\srv\share\a -Name IsReadOnly -Value $true", r"Copy-Item a.txt \\srv\share\a.txt", r"'a' > \\srv\share\a.txt",
              r"net use Z: \\srv\share", r"New-PSDrive -Name S -PSProvider FileSystem -Root \\srv\share", r"cd \\srv\share; Set-Content x.txt a", "cp a.txt //srv/share/",
              r"cmd /c copy a Y:\a", "Y:; Set-Content x.txt a", r'$p="Y:"; Set-Content "$p\x.txt" a', r"$f='Y:\x.txt'; Set-Content $f a", r"[IO.File]::WriteAllText('Y:\x.txt','a')",
              r"Clear-Content Y:\a", r"Set-Content -Path:Y:\x.txt a", r"Expand-Archive a.zip Y:\o", r"Compress-Archive C:\a Y:\a.zip", r"Start-Transcript -Path Y:\t.txt",
              r"Set-ItemProperty Y:\a -Name IsReadOnly -Value $true", r"Set-Content -Path Y:\GC\x.ps1 -Value 'a'", r"Copy-Item .\x.ps1 Y:\GC\x.ps1", r"'hostname' | Set-Content Y:\GC\where.ps1",
              r"echo a > Y:\GC\x.txt", r"robocopy .\out Y:\GC /MIR", r"Set-Content Z:\x.txt 'a'", r"Set-Content W:\x.txt 'a'", r"Set-Content Q:\x.txt 'a'", "Set-Content y:/GC/x.txt 'a'",
              r'Set-Content "Y:\GC\x y.txt" a', r"Copy-Item -Path .\x.ps1 -Destination 'Y:\GC\x.ps1'", r"Copy-Item -Destination Y:\GC -Path .\x.ps1", r"Set-Content C:\a.txt 'a'; Set-Content Y:\b.txt 'b'",
              r"robocopy Y:\GC C:\work /MOV", r"robocopy \\srv\share C:\work /MOVE", r"Move-Item Y:\GC\a.txt C:\work", r"Move-Item \\srv\share\a.txt C:\work",
              r"powershell -ExecutionPolicy Bypass -File Y:\GC\run.ps1", r"& Y:\GC\run.ps1", r"& \\srv\share\run.ps1", r"cd Y:\GC; Copy-Item a.txt b.txt",
              r"Copy-Item Y:\GC\a.txt Z:\b.txt", "xcopy a.dtsx Y:\\GC\\", "xcopy a.dtsx \\\\srv\\share\\")
    READS = (r"Get-Content \\srv\share\a.txt", r"Get-ChildItem \\srv\share", r"gci Y:\GC", r"dir Y:\GC", r"ls Y:\GC", r"type Y:\GC\a.txt", r"cat Y:\GC\a.txt", r"Get-Item Y:\GC\a.txt",
             r"Get-ItemProperty Y:\GC\a.txt", r"Get-FileHash \\srv\share\a.zip", r"Get-Acl Y:\GC", r"Test-Path Y:\GC\a.txt", r"Resolve-Path Y:\GC", r"Select-String -Path Y:\GC\*.txt -Pattern x",
             r"findstr x Y:\GC\a.txt", r"Import-Csv Y:\GC\a.csv | Select-Object -First 3", r"Compare-Object (Get-Content Y:\a.txt) (Get-Content C:\b.txt)", r"Get-ChildItem Y:\GC | Measure-Object",
             r"Get-ChildItem Y:\GC | Where-Object { $_.Length -gt 0 } | Sort-Object Name | Format-Table", r"Copy-Item Y:\GC\x.ps1 C:\work\x.ps1", r"Copy-Item \\srv\share\a.dtsx .",
             r"robocopy Y:\GC C:\work", r"robocopy \\srv\share C:\work *.dtsx", r"Expand-Archive Y:\a.zip .\o", r"cd Y:\GC; Get-ChildItem", r"cd \\srv\share; Get-ChildItem; Get-Content a.txt",
             r"$f='Y:\x.txt'; Get-Content $f", r"Set-Content -Path C:\work\x.ps1 -Value 'a'", r"Copy-Item .\x.ps1 c:\work\x.ps1", r"echo a > C:\work\x.txt", r"robocopy .\out C:\work /MIR",
             r"Copy-Item .\x.ps1 D:\x.ps1", r"Set-Content R:\x.txt 'a'", r"cd C:\work; Set-Content x.ps1 'a'", r"Get-Content Y:\a.txt; Set-Content C:\work\b.txt x",
             "echo see https://srv/share/x", "node build.js  # copies to //srv/share/x later", "grep -E '^//srv/share/' notes.txt", r"git commit -m 'a: fix the c: drive note'")

    WRITES += ('$d="Y:\\GC"; Copy-Item a.txt $d', '$d="Y:\\GC"; Copy-Item a.txt -Destination $d\\sub', 'cmd /c "del Y:\\a.txt"', 'cmd /c "echo a > Y:\\a.txt"', 'pwsh -c "Set-Content Y:\\x a"', 'powershell -Command "Set-Content Y:\\x a"', 'Set-Content \\\\?\\UNC\\srv\\share\\x a', 'Set-Content Microsoft.PowerShell.Core\\FileSystem::\\\\srv\\share\\x a', 'Set-Content Microsoft.PowerShell.Core\\FileSystem::Y:\\x a', "$h=@{Path='Y:\\x.txt';Value='a'}; Set-Content @h", '$d="\\\\srv\\share"; Copy-Item a.txt $d', '$d="\\\\srv\\share"; Copy-Item a.txt -Destination $d\\sub', 'cmd /c "del \\\\srv\\share\\a.txt"', 'cmd /c "echo a > \\\\srv\\share\\a.txt"', 'pwsh -c "Set-Content \\\\srv\\share\\x a"', "$h=@{Path='\\\\srv\\share\\x.txt';Value='a'}; Set-Content @h", 'Get-Content C:\\a.txt | Set-Content Y:\\b.txt', 'Get-Content Y:\\a.txt > Y:\\b.txt', 'gci Y:\\GC | % { "$(Remove-Item $_)" }')  # round 4
    READS += ('Get-Content \\\\srv\\share\\a.txt | Set-Content C:\\work\\b.txt', 'Get-Content \\\\srv\\share\\a.txt | Out-File C:\\work\\b.txt', 'Get-Content \\\\srv\\share\\a.csv | Export-Csv C:\\work\\b.csv', 'Get-Content \\\\srv\\share\\a.txt > C:\\work\\b.txt', 'Get-Content Y:\\a.txt | Set-Content C:\\work\\b.txt', 'Get-Content Y:\\a.txt > C:\\work\\b.txt', 'gci Y:\\GC | % { "$($_.Name) $($_.Length)" }', 'gci \\\\srv\\share | % { "$($_.Name) $($_.Length)" }')  # round 4

    WRITES += ('echo a>Y:\\a', 'echo a>>Y:\\a', 'echo a>\\\\srv\\sh\\a', 'Get-Content a>Y:\\b', 'Get-Content a 2>Y:\\err.txt', 'Get-Content a *>Y:\\all.txt', 'echo a>X:\\a', 'Expand-Archive -Path a.zip -DestinationPath:Y:\\o', 'Expand-Archive -Path a.zip -DestinationPath:\\\\srv\\sh\\o', 'Copy-Item a -Destination:Y:\\b', 'Copy-Item -Path:a -Destination:Y:\\b', "$p='Y:\\x'; $q=$p; Set-Content $q a", '$p=\'Y:\'; $q="$p\\x"; Set-Content $q a', 'Set-Content \\\\srv@8080\\DavWWWRoot\\x a', 'Set-Content \\\\srv@SSL\\DavWWWRoot\\x a')  # round 5
    READS += ('echo a>C:\\work\\a.txt', 'echo a>a.txt', 'Get-Content Y:\\a>C:\\work\\b.txt', 'Expand-Archive -Path:Y:\\a.zip -DestinationPath:C:\\work\\o', "$p='Y:\\x'; $q=$p; Get-Content $q", 'git clone https://user@example.invalid/a/b', 'Write-Output "a -> b"', 'Get-Content a 2>&1')  # round 5

    PLAIN = (r"Get-Content \\srv\share\a.txt", r"Get-ChildItem \\srv\share", r"gci Y:\GC", r"dir Y:\GC", r"type Y:\GC\a.txt", r"cat Y:\GC\a.txt", r"Get-Item Y:\GC\a.txt",
             r"Test-Path Y:\GC\a.txt", r"Get-ChildItem Y:\GC | Measure-Object", "Get-Content Y:a.txt", r"Get-Content \\?\UNC\srv\share\x", "echo see https://srv/share/x",
             "grep -E '^//srv/share/' notes.txt", r"Set-Content -Path C:\work\x.ps1 -Value 'a'", r"Copy-Item .\x.ps1 D:\x.ps1", r"Set-Content R:\x.txt 'a'", "Write-Host a:b", "echo C:a",
             "Set-Content C:a.txt 1", "echo 9:30", r"Set-Content \\?\C:\tmp\a 1", "git clone https://user@example.invalid/a/b")

    def test_a_write_to_a_shared_folder_waits(self) -> None:
        for line in self.WRITES + ("Set-Content Y:a.txt 1", "Copy-Item a.csv Y:in", "echo a > Y:a", "Set-Content -Path:Y:a 1", "Set-Content X:a 1", "Set-Content \\\\?\\UNC\\srv\\share\\x a",
                                   "Set-Content \\\\.\\UNC\\srv\\share\\x a", "Set-Content \\\\?\\Y:\\x a"):
            with self.subTest(line):
                self.assertTrue(self.held(line))
                self.assertIsNone(self.terminal._check(line, self.compiled.handed()), "with the checker on, it takes the line")

    def test_only_a_line_of_plain_reads_passes(self) -> None:
        for line in self.PLAIN:
            with self.subTest(line):
                self.assertFalse(self.held(line))

    def test_any_other_form_is_not_sure(self) -> None:
        """Layer 1 does not work out what a copy, a group or a variable does: it waits (the checker reads it when it is on)."""
        for line in [one for one in self.READS if one not in self.PLAIN] + ["scp y:file .", "Copy-Item Y:a.csv C:\\work\\a.csv"]:
            with self.subTest(line):
                if self.held(line):
                    self.assertIsNone(self.terminal._check(line, self.compiled.handed()))

    def test_a_line_with_no_shared_path_looks_nothing_up(self) -> None:
        for line in (r"Set-Content .\x.txt a", "echo hi > out.txt", "Get-Content PLAN.md | Select-Object -First 3", "cp a.txt b.txt", r"Get-ChildItem Y:\GC"):
            with self.subTest(line):
                self.held(line)
        self.assertEqual(self.looked, [], "no drive lookup: a read needs none, a line with no letter needs none")

    def test_without_windows_there_are_no_drive_letters(self) -> None:
        import os

        if os.name == "nt":
            self.skipTest("Windows has drive letters")
        self.assertEqual(REAL_DRIVE_TYPE("Y"), 3, "`Y:/x` is a folder named `Y:` here: the write passes as before")


class InputFiles(ListedCase):
    def test_a_missing_file_is_told_at_once_with_the_closest_name(self) -> None:
        self.script("SELECT 1;\n", "load_orders.sql")
        reason = self.refused(f"{SERVER} -i {TASK}/DEV/_manual/load_order.sql")
        self.assertIn("load_order.sql", reason)
        self.assertIn(f"{TASK}/DEV/_manual/load_orders.sql", reason, "the closest name, as the command would write it")
        self.assertNotIn("--approval", reason)
        self.assertNotIn("load_orders", self.refused(f"{SERVER} -i {TASK}/DEV/_manual/zzz_nothing_like_it.sql"))

    def test_a_name_that_is_not_close_is_not_offered(self) -> None:
        """Round 3: `missing.sql` offered `bin.sql` and `png.sql`. Only a likely typo, or the same name in another folder, is offered."""
        self.script("SELECT 1;\n", "bin.sql")
        self.script("SELECT 1;\n", "png.sql")
        reason = self.refused(f"{SERVER} -i {TASK}/DEV/_manual/missing.sql")
        self.assertNotIn("bin.sql", reason)
        self.assertNotIn("png.sql", reason)
        self.assertNotIn(messages.text("gate.external.input_near").split("{name}")[0].strip(), reason)

    def test_a_typo_or_the_same_name_in_another_folder_is_offered(self) -> None:
        self.script("SELECT 1;\n", "load_orders.sql")
        self.assertIn(f"{TASK}/DEV/_manual/load_orders.sql", self.refused(f"{SERVER} -i {TASK}/DEV/_manual/laod_orders.sql"), "two letters swapped")
        self.assertIn(f"{TASK}/DEV/_manual/load_orders.sql", self.refused(f"{SERVER} -i {TASK}/DEV/load_orders.sql"), "the same name one folder down")

    def test_a_file_too_big_or_not_text_says_why_and_waits(self) -> None:
        big = self.script("SELECT 1;\n" * 30000, "big.sql")
        self.assertIn(messages.text("gate.external.input_big").format(file=big), self.held(f"{SERVER} -i {big}"))  # the tests speak the language HARNESS_LANGUAGE sets
        packed = self.script("SELECT 1;\x00\x01", "packed.sql")
        self.assertIn(messages.text("gate.external.input_binary").format(file=packed), self.held(f"{SERVER} -i {packed}"))

    def test_a_file_the_line_writes_first_is_not_missing(self) -> None:
        reason = self.refused(f"echo 'SELECT 1' > {TASK}/DEV/_manual/new.sql; {SERVER} -i {TASK}/DEV/_manual/new.sql")
        self.assertNotIn(messages.text("gate.external.input_missing").split("{file}")[0], reason)


if __name__ == "__main__":
    unittest.main()
