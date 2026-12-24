"""The strict reader of a terminal line of an unattended session (`modules.gate.strictline`): each rule of its table with a line that passes and one that is refused, and the comparison with the real
shells of this machine: what the reader passes reaches bash and zsh as the same commands with the same words."""

from __future__ import annotations

import json
import os
import random
import shlex
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any, List, Optional
from unittest import mock

from support import ENGINE  # noqa: F401 - puts the engine on the path

from modules.gate import strictline
from test_unattended import REPLAY

ROOT = "/r/copy"
TASK = "/r/copy/work/job-1"
SYSTEMS = {"sqlcmd"}


def why(line: str, posix: bool = True, programs: Any = SYSTEMS, calls: Optional[int] = None, task: str = TASK, harness: Any = None, root: str = ROOT) -> str:
    return strictline.refusal(line, root, programs, harness or (lambda args: True), calls=calls, posix=posix, task=task)[0]


class RuleCase(unittest.TestCase):
    def passes(self, *lines: str, **more: Any) -> None:
        for line in lines:
            with self.subTest(line=line):
                self.assertEqual(why(line, **more), "")

    def refused(self, reason: str, *lines: str, **more: Any) -> None:
        for line in lines:
            with self.subTest(line=line):
                self.assertEqual(why(line, **more), reason)


class CharacterTests(RuleCase):
    def test_printable_ascii_and_a_line_feed_inside_quotes(self) -> None:
        self.passes("ls -la", "grep 'a(b){c}#~*?<>' x", "grep 'one\ntwo' x", 'grep "one\ntwo" x', "ls\r\n")
        self.refused("char", "ls\tx", "grep 'a\tb' x", "cat caf\u00e9.txt", "grep '\u4e94' x", "grep \"a\u2019\" x", "ls \x15x", "grep 'a\rb' x", "ls *.sql", "ls ~", "cat < a", "ls # x", "ls (a)", "ls $HOME", "echo !", "ls \\x")
        self.refused("long", "cat " + "a" * strictline.LIMIT)


class WordTests(RuleCase):
    def test_a_bare_word(self) -> None:
        self.passes("cat a_b./c=+-d", "grep a=b x", "cat a,b", "grep 127.0.0.1,14351 x")
        self.refused("char", "echo =ls", "grep =x y", "cat a@b", "cat a%b", "echo ,a", "echo a,")
        self.refused("char", "cat a,b", posix=False)
        self.passes("cat sub\\file.txt", posix=False)
        self.refused("char", "cat \\file", "cat sub\\", posix=False)
        self.refused("char", "cat sub\\file.txt")

    def test_a_word_powershell_would_cut_at_its_dot(self) -> None:
        self.refused("char", "harness kb show -a.b", "harness kb show -o=x.y", "grep -Ax.5 y z", "sqlcmd -Sserver.name -Q 'SELECT 1'", "cat -_a.b", posix=False)
        self.passes("harness kb show --a.b", "harness kb show -1.5", "harness kb show -.5", "harness kb show a.b -x --x=a.b", posix=False)
        self.passes("harness kb show -a.b")

    def test_single_quotes(self) -> None:
        self.passes("grep 'a\\|b' x", "grep 'say \"x\"' y", "grep '$HOME `x` !e' y")
        self.refused("char", "grep 'a\\\\b' x", "grep 'a\\' x")
        self.refused("quote", "echo ''", "echo 'open")
        self.refused("char", "grep 'say \"x\"' y", "find . -name 'a\" \"b'", "echo 'a\"b'", posix=False)
        self.passes("grep \"it's\" x", "grep 'a b' x", posix=False)

    def test_double_quotes(self) -> None:
        self.passes('grep "$.id" x', 'grep "end$" x', 'grep "a != b" x', 'grep "a! b" x', "grep \"it's\" x")
        self.refused("char", 'echo "$x"', 'echo "$(x)"', 'echo "`x`"', 'echo "a\\b"', 'echo "!!"', 'echo "a!"')
        self.refused("quote", 'echo ""', 'echo "open')

    def test_no_two_words_are_glued(self) -> None:
        self.passes("grep -e 'a' \"b\"")
        self.refused("glue", "grep a'b' x", "grep 'a'b x", "grep 'a''b' x", 'grep "a"\'b\' x', "h''arness skill list", "echo 'a'#x")


class BetweenTests(RuleCase):
    def test_what_stands_between_commands(self) -> None:
        self.passes("ls; ls", "ls && ls", "ls | wc -l", "ls;ls", "ls&&ls|wc")
        self.refused("between", "ls ||ls", "ls; ; ls", "ls;", "ls &&", "; ls", "ls |& wc", "ls;;ls")
        self.refused("char", "ls & ls", "ls\nls", "ls &", "{ ls; }")

    def test_redirects_by_the_family_of_the_shell(self) -> None:
        self.passes("ls 2>/dev/null", "ls >/dev/null 2>&1", "ls 2>&1|wc", posix=True)
        self.passes("ls 2>$null", "ls >$null 2>&1", posix=False)
        self.refused("char", "ls > f", "ls >> f", "ls 2> f", "ls &> f", "ls > /dev/null", "ls >/dev/null2", "ls >$null", posix=True)
        self.refused("char", "ls 2>/dev/null", "ls >/dev/null", "ls > $null", posix=False)
        self.refused("redirect", "2>&1 ls", "ls; >/dev/null cat", "ls 2>&1 -l")

    def test_no_redirect_to_or_from_a_file(self) -> None:
        for posix in (True, False):
            self.refused("char", "ls >x", "ls > x", "ls >>x", "ls 2>x", "ls &>x", "cat <a", "cat < a", posix=posix)


class ProgramTests(RuleCase):
    TABLE = {
        "cat": ("cat -n a b", "cat -v a"),
        "ls": ("ls -laARdh1trSFp sub", "ls --color a"),
        "head": ("head -20 a | head -n 5 | head -c5", "head -q a"),
        "tail": ("tail -n 5 a", "tail -f a"),
        "grep": ("grep -rniE -A3 -e 'x' --include '*.py' --exclude-dir sub .", "grep -f list a"),
        "wc": ("wc -lcwm a", "wc -L a"),
        "find": ("find . -type f -name '*.sql' -maxdepth 2 -not -path '*/x/*' -o -newer a -print", "find . -delete"),
        "pwd": ("pwd", "pwd -P"),
        "get-content": ("Get-Content -Path a -TotalCount 5 -Raw", "Get-Content -Wait a"),
        "get-childitem": ("Get-ChildItem sub -Filter '*.sql' -File -Name -Force", "Get-ChildItem -FollowSymlink"),
        "select-string": ("Select-String -Pattern 'x' -Path a -Context 2", "Select-String -Encoding ascii x"),
        "select-object": ("ls | Select-Object -First 5 -Skip 1", "ls | Select-Object -ExpandProperty Name"),
        "measure-object": ("ls | Measure-Object -Line", "ls | Measure-Object -Sum"),
        "test-path": ("Test-Path -LiteralPath a", "Test-Path -IsValid a"),
        "get-location": ("Get-Location", "Get-Location -Stack"),
        "out-null": ("ls | Out-Null", "ls | Out-Null -InputObject"),
    }

    def test_each_table(self) -> None:
        self.assertEqual(set(self.TABLE), set(strictline.READS))
        for name, (good, bad) in self.TABLE.items():
            with self.subTest(name):
                self.assertEqual(why(good), "", good)
                self.assertEqual(why(bad), "option", bad)

    def test_nothing_else_runs(self) -> None:
        self.refused("program", "git log", "sed -n 1p a", "sort x", "uniq a", "rg x", "jq . a", "python3 x.py", "perl -e 1", "tee f", "xargs rm", "./ls", "bin/cat a", "A=1 ls", "CAT a", "LS", "'ls'", '"cat" a', "Invoke-Sqlcmd -Query x")

    def test_what_is_only_said(self) -> None:
        self.passes("echo --- '===' x -", "Write-Output hello '-x'")
        self.refused("option", "echo -n x", "Write-Output -NoEnumerate x")
        self.passes("echo -- x")
        self.refused("option", "echo -- x", "Write-Output x --", posix=False)
        self.passes("echo --- x '--'", posix=False)

    def test_the_program_of_a_system(self) -> None:
        self.passes("sqlcmd -S 'x,1' -d db -E -C -I -b -W -h -1 -t 30 -y 0 -Y 30 -w 200 -l 5 -s '|' -Q \"SELECT 1\"", "sqlcmd.exe -S x -Q 'SELECT 1'")
        self.refused("option", "sqlcmd -S x -Q 'SELECT 1' -X", "sqlcmd -S x -Q 'SELECT 1' -o f", "sqlcmd -S x -i f", "sqlcmd /Q 'SELECT 1'", "sqlcmd query 'SELECT 1'", "sqlcmd -Wo f", "sqlcmd -S x -h x", "sqlcmd -S x -Q '$(x)'")
        self.refused("program", "sqlcmd -S x -Q 'SELECT 1'", programs=set())
        self.refused("program", "ado pipelines list", programs={"ado"})

    def test_an_option_once(self) -> None:
        self.refused("option", "sqlcmd -S x -Q 'SELECT 1' -Q 'SELECT 2'", "sqlcmd -C -C -Q 'SELECT 1'")
        self.passes("grep -e a -e b x")

    def test_a_value_that_starts_with_a_dash(self) -> None:
        self.refused("option", "sqlcmd -s -Q -Q 'SELECT 1'", "sqlcmd -d -o -Q 'SELECT 1'", "grep -e -x y", "cat '-n' a")
        self.passes("sqlcmd -h -1 -Q 'SELECT 1'")

    def test_more_system_commands_than_the_gate_judged(self) -> None:
        two = "sqlcmd -S x -Q 'SELECT 1'; sqlcmd -S x -Q 'SELECT 2'"
        self.passes(two, calls=2)
        self.refused("unjudged", two, calls=1)
        self.refused("unjudged", "sqlcmd -S x -Q 'SELECT 1'", calls=0)
        self.passes("ls", calls=0)


class PathTests(RuleCase):
    def test_no_step_up_and_a_colon_only_after_a_drive(self) -> None:
        self.passes("cat sub/a.txt", "cat a..b")
        self.refused("path", "cat ../a", "cat sub/../a", "cat '..\\a'", "cat env:PATH", "cat HKLM:", "find . -newer ../a")
        self.refused("path", "cat env:PATH", "cat variable:x", posix=False)

    def test_a_path_is_written_with_plain_characters(self) -> None:
        for posix in (True, False):
            self.passes("cat 'my file.txt'", "ls 'sub dir/a-b_c.d'", "Get-Content -Path 'a b'", posix=posix)
            self.refused(
                "path", "cat '~/x'", "ls '~'", 'cat "~/x"', "Get-Content -LiteralPath '~/x'", "Select-String -Pattern x -Path '~/a'", "find '~' -name x", "find . -newer '~/x'", "Test-Path '~'",
                "cat 'a*'", "ls 'sub/?'", "cat '[a]b'", "cat 'a`b'", "cat 'a@b'", "cat 'a(b)'", "grep x 'a{b}'", "wc -l 'a$'", posix=posix,
            )
        self.assertEqual(strictline.path_refusal("sub/[ab]*/x?.sql", ROOT), "")  # a file tool takes a pattern: its own list is `unattended.plain_pattern`

    def test_a_name_windows_would_cut_short(self) -> None:
        self.refused("path", "cat a.txt.", "cat 'a '", "ls 'sub /a'", "ls '.. /x'", "cat '...'", "cat sub./a", posix=False)
        self.assertEqual(strictline.path_refusal("sub./a", ROOT, posix=False), "path")
        self.passes("cat ./a", "ls .", "cat 'a b'", "ls sub/", posix=False)
        self.passes("cat a.txt.", "cat 'a '")

    def test_a_path_written_in_full(self) -> None:
        temp = os.path.realpath(tempfile.gettempdir())
        self.passes(f"cat {ROOT}/a", f"cat '{temp}/a'", f"ls {ROOT}")
        self.refused("path", "cat /etc/hosts", "cat /r/copy-other/a", "cat //host/share/x", "cat '/etc/hosts'")
        self.refused("path", "cat //host/share/x", "cat C:\\other\\a", "cat C:/other/a", posix=False)
        self.refused("char", "cat '\\\\host\\share\\x'", posix=False)  # two backslashes in quotes: the line is not read at all
        for posix in (True, False):
            self.assertEqual(strictline.path_refusal("\\\\host\\share\\x", ROOT, posix=posix), "path")

    def test_a_flag_is_told_apart_by_its_case(self) -> None:
        """What to look for is no path: `-E` does not name it, so it is still the first operand. `-e` does, and then every operand is a file. A parameter of PowerShell has any case."""
        self.passes("grep -E 'key: a|b' x", 'grep -rE "/v1/items" .', "Select-String -PATTERN 'a:b' -Path x")
        self.refused("path", "grep -E a /etc/x", "grep -E -e a b:c", "grep -e a b:c", "Select-String -Pattern a b:c")

    def test_device_names_of_windows(self) -> None:
        for name in ("CON", "nul", "conin$", "CONOUT$", "Aux.txt", "prn", "com0", "COM9.sql", "lpt1.a.b", "sub/nul", "sub\\con.log"):
            with self.subTest(name):
                self.assertEqual(why(f"cat '{name}'", posix=False), "path")
                self.assertEqual(strictline.path_refusal(name, ROOT, posix=False), "path")
        for name in ("com\u00b9", "LPT\u00b2.x", "sub/com\u00b3"):  # the superscript digits (a terminal line holds ASCII only, so this is the rule of the file tools)
            with self.subTest(name):
                self.assertEqual(strictline.path_refusal(name, ROOT, posix=False), "path")
        self.passes("cat console.txt con_1 a.nul com10", posix=False)
        self.passes("cat nul con.txt")

    def test_a_path_of_another_computer_is_not_asked_about(self) -> None:
        with mock.patch.object(strictline, "_inside", side_effect=AssertionError("the file system was asked")):
            self.assertEqual(strictline.path_refusal("//host/share/x", ROOT, posix=False), "path")
            self.refused("path", "cat //host/share/x", "ls '//host/share'", posix=False)

    @unittest.skipUnless(hasattr(os, "symlink") and os.name != "nt", "needs symbolic links")
    def test_a_relative_path_through_a_link_that_points_out(self) -> None:
        with tempfile.TemporaryDirectory(prefix="strictline-") as folder:
            root = os.path.realpath(folder)
            task = os.path.join(root, "work", "job-1")
            os.makedirs(os.path.join(root, "sub"))
            os.makedirs(task)
            os.symlink(os.path.abspath(os.sep), os.path.join(root, "out"))
            os.symlink(os.path.abspath(os.sep), os.path.join(task, "far"))
            os.symlink(os.path.join(root, "sub"), os.path.join(root, "near"))
            more = {"root": root, "task": task}
            self.passes("cat near/a", "ls near", "cat no/such/file", "cat far-away", **more)
            self.refused("path", "cat out/x", "ls out", "grep -r y out", "find out -name x", "head far/x", f"cd {task} && cat far/x", "find . -newer out", **more)
            self.assertEqual(strictline.path_refusal("out/x", root), "path")
            self.assertEqual(strictline.path_refusal("far/x", root, cwd=task), "path")
            self.assertEqual((strictline.path_refusal("near/**", root), strictline.path_refusal("far/x", root)), ("", ""))

    def test_no_listed_read_follows_the_links_it_meets(self) -> None:
        self.passes("grep -r x .", "ls -R .", "ls -ltr sub")
        for posix in (True, False):
            self.refused("option", "Get-ChildItem -Recurse .", "Get-ChildItem -Depth 2 -Name", "ls -Recurse -Name", "Get-ChildItem . -recurse -Filter 'a'", posix=posix)
        self.refused("option", "ls -R .", "ls -r .", "ls -S", "ls -lR sub", "ls -ltr sub", "ls -d 3 -Name", "ls -ld sub", posix=False)  # to PowerShell `ls` is `Get-ChildItem`: these letters are its `-Recurse` and its `-Depth`
        self.passes("ls -la .", "ls -t", "ls -Name -Force sub", posix=False)
        self.passes("ls -ld sub")
        self.refused("option", "grep -R x .", "grep -nR x .", "find -L . -name x", "find . -follow", "ls -L .")

    def test_the_rule_for_the_file_tools(self) -> None:
        self.assertEqual((strictline.path_refusal("a/b.sql", ROOT), strictline.path_refusal("**/*.sql", ROOT), strictline.path_refusal(f"{ROOT}/**", ROOT)), ("", "", ""))
        self.assertEqual({strictline.path_refusal(path, ROOT) for path in ("../a", "/etc/x", "//host/share", "file://host/share")}, {"path"})


class HarnessTests(RuleCase):
    def test_the_ways_the_harness_is_named(self) -> None:
        seen: List[List[str]] = []

        def harness(args: List[str]) -> bool:
            seen.append(args)
            return True

        for head in ("harness", f"{ROOT}/.harness/bin/harness", f"{ROOT}/.harness/bin/harness.cmd", f"python {ROOT}/.harness/engine/cli.py", f"python3 {ROOT}/.harness/engine/cli.py"):
            with self.subTest(head):
                self.assertEqual(why(f"{head} skill list", harness=harness), "")
                self.assertEqual(seen[-1], ["skill", "list"])
        self.refused("program", "python3 .harness/engine/cli.py skill list", "sub/.harness/bin/harness skill list", "HARNESS skill list", "python3 cli.py x")
        self.refused("harness", "harness task close", harness=lambda args: False)

    def test_what_cmd_would_read_again(self) -> None:
        self.passes("harness task deliver --summary 'say (x); y'")
        self.refused("char", "harness x --t 'a&b'", "harness x --t 'a|b'", "harness x --t 'a<b'", 'harness x --t "a>b"', "harness x --t 'a^b'", 'harness x --t "a%b"', "harness x --t 'a\nb'", "harness x --t 'a\" --task \"b'")
        self.refused("char", "sqlcmd -S x -Q 'SELECT \"a\"'")
        self.passes("grep 'a\"b' x", "sqlcmd -S x -Q \"SELECT 1 WHERE 1 < 2\"")


class CdTests(RuleCase):
    def test_the_root_and_the_folder_of_the_task(self) -> None:
        self.passes(f"cd {ROOT} && ls", f"cd '{ROOT}/'", f"Set-Location {TASK}", f"cd {TASK}; ls")
        self.refused("cd", "cd", "cd -", "cd ..", "cd sub", f"cd {ROOT}/sub", "cd /etc", f"cd {ROOT} x")
        self.refused("cd", f"cd {TASK}", task="")
        self.refused("program", f"pushd {ROOT}", f"sl {ROOT}", f"CD {ROOT}")


class ReplayTests(RuleCase):
    def test_the_terminal_lines_of_the_real_run(self) -> None:
        root = tempfile.gettempdir()
        lines = [json.loads(text.replace("{ROOT}", "r").replace("{SID}", "s"))["command"] for tool, text in REPLAY if tool == "Bash"]
        self.assertEqual(len(lines), 7)
        self.passes(*lines, root=root, calls=4, task="")


# The comparison with real shells: each program the reader knows is a shell function that records its words; nothing of the system can run (the PATH is an empty folder).

SEED, COUNT = 20261224, 3000
NAMES = sorted(set(strictline.READS) | set(strictline.SAYS) | set(strictline.GOES) | {"harness", "python", "python3", "sqlcmd", "sqlcmd.exe", "Get-Content", "Select-String", "Write-Output", "Set-Location"})
SAFE = "abcXYZ019_./:=+-"
NASTY = list("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~ \n\t") + ["\u00e9", "\u4e94", "\u00a0", "\u2019", "\u2013", "\r", "$(", "${", "$x", "`a`", "~", "*", "\\\n", "\\'", '\\"', "!!", "!e", "!$", "^a^b", "{a,b}", ">x", "<a", "2>&1", ">/dev/null",
                                                                  "2>/dev/null", "&&", "||", "|", ";", "#", "=ls", "$null", "%", "--%", "@"]
HEADS = ["cat", "ls", "head", "tail", "grep", "wc", "find", "pwd", "echo", "harness", "sqlcmd", "cd", "get-content", "select-string", "write-output", "Get-Content", "Select-String", "Write-Output", "Set-Location", "python3", "CAT", 'c""at', "./cat",
         "a=b cat"]
OPTIONS = ["-n", "-l", "-la", "-c", "-20", "-n 5", "-A3", "-e", "-r", "-name", "-type f", "-maxdepth 1", "-o", "-not", "-print", "-S", "-Q", "-d", "-C", "-W", "-b", "-s", "-path", "-pattern", "-raw", "--include", "-delete", "-exec", "-i", "-o x", "--"]
BETWEEN = ["; ", " && ", " | ", ";", "&&", "|", " ; ", " || ", " & ", "\n", " |& ", ";;"]
REDIRECTED = [">/dev/null", "2>/dev/null", "2>&1", ">x", ">>x", "2>x", "<a", "&>/dev/null", ">$null", "2> /dev/null", ">/dev/null2", "1>/dev/null", ">&2"]
ALWAYS = ("ls -la; cat a 2>/dev/null", "grep -n 'a!b;c|d' x | head -5", 'echo "$.x end$" && pwd 2>&1', "sqlcmd -S 127.0.0.1,14351 -Q \"SELECT 'a'\nFROM t\"", "find . -name '*.sql' >/dev/null", "echo --- 'a\\b' '#~{}'")


def _word(rng: random.Random) -> str:
    kind = rng.choice("bbbsd")
    text = "".join(rng.choice(SAFE) if rng.random() < 0.8 else rng.choice(NASTY) for _ in range(rng.randint(1, 7)))
    return text if kind == "b" else ("'" + text + "'" if kind == "s" else '"' + text + '"')


def _command(rng: random.Random, cwd: str) -> str:
    parts = [rng.choice(HEADS) if rng.random() < 0.9 else _word(rng)]
    if parts[0] == "cd" and rng.random() < 0.7:
        parts.append(cwd)
    for _ in range(rng.randint(0, 4)):
        parts.append(rng.choice(OPTIONS) if rng.random() < 0.35 else _word(rng))
    if rng.random() < 0.2:
        parts.append(rng.choice(REDIRECTED))
    return " ".join(parts)


def _line(rng: random.Random, cwd: str) -> str:
    text = _command(rng, cwd)
    for _ in range(rng.choice((0, 0, 1, 1, 2))):
        text += rng.choice(BETWEEN) + _command(rng, cwd)
    for _ in range(rng.choice((0, 0, 0, 1, 2))):  # a character put anywhere
        at = rng.randint(0, len(text))
        text = text[:at] + rng.choice(NASTY) + text[at:]
    return text


@unittest.skipIf(os.name == "nt", "compares with the shells of a POSIX system")
class RealShellTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(prefix="strictline-")
        self.addCleanup(folder.cleanup)
        work = Path(folder.name).resolve()
        self.cwd, empty, dot = work / "cwd", work / "empty", work / "zdot"
        for one in (self.cwd / "d", empty, dot):
            one.mkdir(parents=True)
        for name in ("a", "b", "ab", "x.txt", "-delete", "1", "a1", ".hidden", "d/e", "null", "-n"):
            (self.cwd / name).write_text("x\n", encoding="utf-8")
        self.log, self.stubs = work / "log", work / "stubs.sh"
        self.stubs.write_text(f"LOG={shlex.quote(str(self.log))}\nfunction rec {{ printf '%s\\0' \"$#\" \"$@\" >> \"$LOG\"; }}\n" + "".join(f'function {name} {{ rec {name} "$@"; }}\n' for name in NAMES), encoding="utf-8")
        (dot / ".zshenv").write_text(f"source {shlex.quote(str(self.stubs))}\n", encoding="utf-8")
        self.env = {"PATH": str(empty), "HOME": str(work), "BASH_ENV": str(self.stubs), "ZDOTDIR": str(dot), "null": "", "TERM": "dumb"}

    def records(self) -> List[List[str]]:
        if not self.log.exists():
            return []
        parts = self.log.read_bytes().split(b"\0")
        self.log.unlink()
        found: List[List[str]] = []
        index = 0
        while index < len(parts) - 1:
            if not parts[index].isdigit():
                return [["BROKEN-LOG"]]
            count = int(parts[index])
            found.append([part.decode("utf-8", "replace") for part in parts[index + 1:index + 1 + count]])
            index += 1 + count
        return found

    def ran(self, program: str, shell: str, line: str, typed: bool) -> List[List[str]]:
        self.records()
        if typed:
            args = [program, "--noprofile", "--norc", "-i"] if shell == "bash" else [program, "-f", "-i"]
            text = f"source {shlex.quote(str(self.stubs))}\necho SEED\n{line}\nexit\n"
            subprocess.run(args, input=text.encode(), cwd=self.cwd, env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, check=False)
            found = self.records()
            return found[1:] if found[:1] == [["echo", "SEED"]] else [["NO-SEED"]] + found
        args = [program, "--noprofile", "--norc", "-c", line] if shell == "bash" else [program, "-c", line]
        subprocess.run(args, cwd=self.cwd, env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, check=False)
        return self.records()

    def test_a_line_that_passes_reaches_the_shell_as_it_was_read(self) -> None:
        shells = {name: found for name, found in ((name, shutil.which(name)) for name in ("bash", "zsh")) if found}
        if not shells:
            self.skipTest("neither bash nor zsh is here")
        rng = random.Random(SEED)
        cwd = str(self.cwd)
        lines = list(ALWAYS) + [_line(rng, cwd) for _ in range(COUNT)]
        passed = [line for line in lines if why(line, root=cwd, task="") == ""]
        self.assertGreater(len(passed), len(ALWAYS) + 100, "the generator no longer makes lines that pass")
        different = []
        for line in passed:
            found, _reason = strictline.words(line, True)
            wanted = sorted([one[0][1]] + [text for kind, text in one[1:] if kind != "r"] for one in found)
            for shell, program in shells.items():
                for typed in (False, True):
                    got = sorted(self.ran(program, shell, line, typed))
                    if got != wanted:
                        different.append((line, shell, typed, wanted, got))
        self.assertEqual(different[:10], [], f"{len(different)} runs differ, of {len(passed)} lines in {sorted(shells)}")


if __name__ == "__main__":
    unittest.main()
