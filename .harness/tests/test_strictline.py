"""The strict reader of a terminal line of an unattended session (`modules.gate.strictline`): each rule of its table with a line that passes and one that is refused, and the comparison with the real
shells of this machine: what the reader passes reaches bash and zsh as the same commands with the same words. And with the real programs of this machine: what passes, run for real, gives back
nothing from outside the root."""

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
WORDS = [json.loads((ENGINE / "core" / f"messages.{language}.json").read_text(encoding="utf-8")) for language in ("en", "zh")]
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
        self.assertTrue(all(f"unattended.line.{reason}" in table for table in WORDS), f"the gate has no words for the reason {reason}")
        for line in lines:
            with self.subTest(line=line):
                self.assertEqual(why(line, **more), reason)


class CharacterTests(RuleCase):
    def test_printable_ascii_and_a_line_feed_inside_quotes(self) -> None:
        self.passes("ls -la", "grep 'a(b){c}#~*?<>' x", "grep 'one\ntwo' x", 'grep "one\ntwo" x', "ls\n")
        self.passes("ls\r\n", "ls -la\r", posix=False)  # the line break of Windows ends a line of PowerShell
        self.refused("char", "ls\r\n", "cat a\r", "grep 'one\r\ntwo' x", 'echo "a\r\nb"')  # to bash the carriage return is a character of the word
        self.refused("char", "grep 'one\r\ntwo' x", "Write-Output 'a\r\nb'", "ls\r\nls", posix=False)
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

    def test_what_comes_down_a_pipe_is_a_path_to_powershell(self) -> None:
        self.refused("pipe", "echo '~' | Get-ChildItem -Name", "Write-Output sub | ls", "Get-Content names.txt | Get-ChildItem", "Get-ChildItem | Get-Content", "Get-ChildItem -Name | cat",
                     "echo sub | Test-Path", "echo sub | Set-Location", "ls | cd", "sqlcmd -S x -Q 'SELECT 1' | Get-ChildItem", "harness kb show x | Get-Content", posix=False)
        self.refused("pipe", "Get-ChildItem | Select-String -Pattern x", "ls -Force | Select-Object -First 3 | Select-String x", "Get-ChildItem | Write-Output | Select-String x",
                     "Get-ChildItem; Get-ChildItem | Out-Null | Get-Content", "Get-ChildItem -Name | Select-String x | Get-Content", posix=False)
        self.passes("Get-Content a.txt | Select-String -Pattern x", "Get-ChildItem -Name | Select-String -Pattern x", "ls -name | Select-String x", "Get-ChildItem | Select-Object -First 3",
                    "Get-ChildItem | Measure-Object -Line", "Get-ChildItem; Get-Content a.txt", "Get-ChildItem | Out-Null; Get-Content a.txt | Select-String -Pattern x",
                    "Get-Content a.txt | grep x | wc -l", "echo x | Out-Null", "Get-ChildItem 2>&1 | Select-Object -First 3", posix=False)
        self.passes("ls | cat", "ls | grep x", "echo sub | ls", "ls | cat a", "ls 2>&1 | cat", "ls | Select-String x", "ls -la | Select-Object -First 3")
        self.refused("pipe", "echo sub | Get-ChildItem -Name", "cat names.txt | Get-ChildItem", "ls | Get-Content", "echo sub | Test-Path", "echo sub | Set-Location", "Get-ChildItem | Select-String x",
                     "Get-ChildItem -Force | Select-Object -First 3 | Select-String x")  # where PowerShell is the terminal of a POSIX system: the names only it runs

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

    def test_a_posix_program_takes_no_parameter_of_powershell(self) -> None:
        self.refused("option", "ls -Filter ..", "ls -filter /etc", "ls -Filter '*.sql'", "ls -Path sub", "ls -Name", "ls -Force", "cat -Tail 5 a", "cat -Encoding utf8 a", "cat -Raw a")
        self.passes("ls -Filter '*.sql'", "ls -Path sub -Name -Force", "cat -Tail 5 a", "cat -Encoding utf8 a", "cat -Raw a", posix=False)
        self.passes("ls -la sub", "cat -n a")

    def test_a_dash_and_a_digit_is_a_value_to_powershell(self) -> None:
        self.refused("option", "ls -1", "ls -la1", posix=False)  # the path `-1`, which can be a link that points out
        self.passes("ls -la", posix=False)
        self.passes("ls -1")

    def test_the_value_of_filter_is_a_pattern_of_names(self) -> None:
        self.refused("option", "Get-ChildItem -Filter '../*'", "Get-ChildItem -Filter 'sub/*.sql'", "Get-ChildItem -Filter 'sub\\x'", "ls -Filter '..'", "Get-ChildItem -Filter 'C:x'",
                     "Get-ChildItem -Filter '/etc'", "Get-ChildItem -Filter '~'", "Get-ChildItem sub -Filter 'a..b'", posix=False)
        self.passes("Get-ChildItem -Filter '*.sql'", "Get-ChildItem sub -Filter 'a?.txt' -Name", "Get-ChildItem -Filter 'load job*'", "ls -Filter x_1.sql", posix=False)

    def test_the_options_of_a_posix_program_stand_before_its_other_words(self) -> None:
        self.refused("option", "grep x a.txt -n", "grep x a.txt -e y", "grep x --exclude y a.txt", "grep x -n a.txt", "cat a -n", "ls sub -la", "head a.txt -n 5", "wc a.txt -l", "tail a -3", "head a - -n 1")
        self.refused("option", "grep x a.txt -n", "head a.txt -n 5", "wc a.txt -l", posix=False)
        self.passes("grep -n -e x a.txt", "grep -rn x .", "ls -la sub", "head -n 5 a.txt", "wc -l a.txt b.txt", "find . -name x -type f", "find sub -newer a.txt", "cat a | cat -n a - b")
        self.passes("Get-Content a.txt -Tail 5", "cat -Tail 5 a.txt", "ls -Name sub", "Get-ChildItem sub -Name", "Select-String x a.txt -SimpleMatch", posix=False)
        self.refused("option", "cat a.txt -Tail 5", "ls sub -Name", "cat . -Encoding utf8", "ls sub -Filter x", posix=False)  # where bash is the terminal of Windows these two names are the programs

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

    def test_a_backslash_path_is_inside_as_bash_reads_it_too(self) -> None:
        self.passes("cat docs\\readme.md", "ls .\\sub", "Get-Content sub\\a.b\\c.txt", "cat .\\.\\x", posix=False)
        self.refused("path", "ls .\\.", "cat .\\./x", "cat sub/.\\.", "Get-Content .\\./.\\./x", "ls sub\\.\\./.\\.", posix=False)  # bash drops the backslashes: `..`
        with mock.patch.object(strictline, "_inside", return_value=True):
            self.passes("cat C:\\r\\copy\\a.txt", posix=False)  # `C:rcopya.txt` to bash: a name in the folder it stands in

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
            self.refused("path", "ls ou\\t", "cat o\\ut/x", "cat fa\\r/x", posix=False, **more)  # `out` and `far` to bash, the links that point out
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


class WaitTests(RuleCase):
    """Nothing waits for typing: nobody types."""

    def test_a_program_is_given_a_file_or_what_comes_down_a_pipe(self) -> None:
        for posix in (True, False):
            self.refused("input", "cat", "grep x -", posix=posix)
            self.passes("cat a | grep x | wc -l", "ls | grep x -", "grep -rn x .", posix=posix)

    def test_a_cmdlet_is_given_what_powershell_would_ask_for(self) -> None:
        self.refused("input", "Get-Content -Raw", "Select-String x", "Select-String -Path a.txt", "Write-Output", "echo", posix=False)
        self.passes("Get-Content a | Select-String x", "Get-ChildItem | Write-Output", "Get-ChildItem", "echo x", posix=False)
        self.passes("echo")

    def test_a_search_down_folders_is_given_its_folder_after_a_pipe_too(self) -> None:
        for posix in (True, False):
            self.refused("input", "ls | grep -r x", posix=posix)
            self.passes("ls | grep -r x .", "ls | grep x", posix=posix)

    def test_a_word_with_a_plus_is_an_option_to_a_program(self) -> None:
        self.refused("option", "tail +0f a.txt")
        self.passes("tail -n +2 a.txt", "cat ./+x", "grep '+x' a.txt")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs named pipes")
    def test_a_named_pipe_is_not_read(self) -> None:
        with tempfile.TemporaryDirectory(prefix="strictline-") as folder:
            root = os.path.realpath(folder)
            os.makedirs(os.path.join(root, "sub", "deep"))
            os.makedirs(os.path.join(root, "plain"))
            os.mkfifo(os.path.join(root, "sub", "deep", "p"))
            more = {"root": root, "task": ""}
            self.refused("path", "cat sub/deep/p", "grep -rn x sub", **more)
            self.passes("grep -rn x plain", "grep x plain/a", "ls -R sub", **more)


class SecondPathTests(RuleCase):
    def test_a_word_powershell_takes_for_filter_names_no_folder(self) -> None:
        self.refused("second", "Get-ChildItem sub a/b", "Get-ChildItem -File a/b sub", "ls -Name -Path sub a/b", posix=False)
        self.passes("Get-ChildItem sub x.sql", "Get-ChildItem sub/a", "ls -Path sub/a -Name", posix=False)
        self.passes("ls sub a/b")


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

    def test_a_path_the_shell_reads_otherwise_than_the_file_system(self) -> None:
        with tempfile.TemporaryDirectory(prefix="strictline-") as folder:
            root = Path(folder).resolve() / "root"
            (root / "sub" / "in").mkdir(parents=True)
            try:
                os.symlink(root / "sub" / "in", root / "down")  # a link that stays inside: through it, `down/../..` is the root to the file system and the folder above to the shell
                os.symlink(root, root / "w[x]")
            except OSError:
                self.skipTest("no link can be made here")
            for posix in (True, False):
                self.refused("cd", f'cd "{root}/down/../.."', root=str(root), posix=posix)
                self.passes(f'cd "{root}/."', root=str(root), posix=posix)
            self.refused("program", f"{root}/down/../../.harness/bin/harness skill list", root=str(root))
            self.passes(f"{root}/.harness/bin/harness skill list", root=str(root))
            self.refused("cd", f'cd "{root}/w[x]"', root=str(root), posix=False)  # PowerShell takes the brackets for a pattern: `wx`
            self.passes(f'cd "{root}/w[x]"', root=str(root))

    def test_a_bare_backslash_is_dropped_by_bash(self) -> None:
        """Git Bash on Windows runs `a/bin/harness` for `a\\/bin/harness`: a file the run may have written. Here the root has a backslash in its name, so the file system finds it."""
        if os.name == "nt":
            self.skipTest("no name holds a backslash there")
        with tempfile.TemporaryDirectory(prefix="strictline-") as folder:
            root = os.path.realpath(folder) + "/a\\b"
            os.makedirs(root)
            more = {"root": root, "posix": False, "task": ""}
            self.refused("cd", f"cd {root}", **more)
            self.refused("program", f"{root}/.harness/bin/harness skill list", f"python {root}/.harness/engine/cli.py skill list", **more)
            self.passes(f"cd '{root}'", f"python '{root}/.harness/engine/cli.py' skill list", **more)

    def test_the_file_system_is_not_asked_about_another_computer(self) -> None:
        with mock.patch.object(os.path, "realpath", side_effect=AssertionError("asked")):
            self.assertFalse(strictline.rooted("//host/share", ROOT, "."))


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
NASTY = list("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~ \n\t") + ["\u00e9", "\u4e94", "\u00a0", "\u2019", "\u2013", "\r", "\r\n", "$(", "${", "$x", "`a`", "~", "*", "\\\n", "\\'", '\\"', "!!", "!e", "!$", "^a^b", "{a,b}", ">x", "<a", "2>&1", ">/dev/null",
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
    if parts[0] in ("cat", "head", "tail", "grep", "wc", "get-content", "Get-Content", "select-string", "Select-String") and rng.random() < 0.7:
        parts.append("x a")  # most of these programs wait for typing with no file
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


# The comparison with the real programs. The test above says the words reach the program as the reader read them; this one is about what the program then does with them: to the `ls` of macOS
# `-Filter` is the flags F, i, l, t, e and r, and the word after it a folder to list. The lines are put together from the tables of the reader itself, so a new entry there is tried here:
# every program with every option word of any table (`_shaped`), and random rows of them (`_real`).

MADE = 3000
MARK = "ZQ7-OUTSIDE"
REAL = sorted(name for name in strictline.READS if name in strictline.CASED)
EVERY = sorted({option for spec in list(strictline.READS.values()) + list(strictline.WINDOWS.values()) for option in list(spec.valued) + list(spec.named)})
POINTS = ["..", "../out", "../out/s.txt", "../..", "~", "/", "lk", "lk/s.txt", "lk/deep", "fl.txt", "a.txt", "sub", "sub/b.txt", ".", "x", "5", "1", "*.txt", "*", "f", "d", "l", "-1", "+1", "inside", "s.txt", "out", "./..", "sub/..",
          "sub/../..", "a.txt/..", ".//..", "", " ", "-", "--", "utf8", ".*", "Z", "./lk/", "lk/.", "fl.txt/", "./fl.txt", "sub/../fl.txt"]
OUTSIDE = ["..", "../out", "./..", "sub/../..", "lk", "lk/s.txt", "lk/deep", "fl.txt", "~"]


def _shaped(points: List[str]) -> List[str]:
    """Every program with every option word of any table, as written there and with a capital, and each of its own letters: alone and beside ordinary words, before them and after them, followed by a
    word that points outside."""
    lines: List[str] = []
    for name in REAL:
        flags = ["-" + letter for letter in sorted(strictline.READS[name].letters)]
        for option in sorted(set(EVERY + [one[:1] + one[1:].capitalize() for one in EVERY] + flags)):
            for point in points:
                lines += [f"{name} {option} {point}", f"{name} {option} {point} a.txt", f"{name} a.txt {option} {point}", f"{name} Z a.txt {option} {point}", f"{name} . {option} {point}", f"{name} {option} Z {point}"]
    return lines


def _spelled(rng: random.Random, text: str) -> str:
    roll = rng.random()
    return text if roll < 0.4 and text else ("'" + text + "'" if roll < 0.8 else '"' + text + '"')


def _real(rng: random.Random, points: List[str]) -> str:
    name = rng.choice(REAL)
    spec = strictline.READS[name]
    options: List[str] = []
    others: List[str] = []
    for _ in range(rng.randint(0, 5)):
        roll = rng.random()
        if roll < 0.2 and spec.letters:
            options.append("-" + "".join(rng.sample(sorted(spec.letters), rng.randint(1, min(4, len(spec.letters))))))
        elif roll < 0.45:
            option = rng.choice(sorted(spec.valued) or EVERY) if rng.random() < 0.7 else rng.choice(EVERY)
            if rng.random() < 0.3:
                option = option[:1] + option[1:].capitalize()
            valued = bool(spec.valued.get(option)) if option in spec.valued else rng.random() < 0.6
            options.append(option + (" " + _spelled(rng, rng.choice(points)) if valued else ""))
        elif roll < 0.5 and spec.glued:
            options.append(rng.choice(sorted(spec.glued)) + rng.choice(("1", "3", "20")))
        elif roll < 0.55 and spec.digits:
            options.append("-" + rng.choice(("1", "3", "20")))
        else:
            others.append(_spelled(rng, rng.choice(points)))
    parts = options + others
    if rng.random() < 0.25:
        rng.shuffle(parts)
    return " ".join([name] + parts)


@unittest.skipIf(os.name == "nt" or not shutil.which("bash"), "runs the programs of a POSIX system")
class RealProgramTests(unittest.TestCase):
    def test_a_line_that_passes_gives_back_nothing_from_outside_the_root(self) -> None:
        folder = tempfile.TemporaryDirectory(prefix="strictline-")
        self.addCleanup(folder.cleanup)
        work = Path(folder.name).resolve()
        root, out, home, temp = work / "root", work / "out", work / "home", work / "tmp"
        for one in (root / "sub", out / "deep", home, temp):
            one.mkdir(parents=True)
        for name, said in (("root/a.txt", "inside a\nZfree\n"), ("root/sub/b.txt", "inside b\n"), ("root/5", "five\n"), ("out/s.txt", MARK + "\n"), (f"out/{MARK}-a.txt", "x\n"), (f"out/deep/{MARK}-b.txt", "x\n"),
                           (f"home/{MARK}-c.txt", MARK + "\n"), (f"{MARK}-d.txt", MARK + "\n"), ("above.txt", MARK + "\n")):
            (work / name).write_text(said, encoding="utf-8")
        os.symlink(out, root / "lk")
        os.symlink(out / "s.txt", root / "fl.txt")
        (root / "sub" / "in").mkdir()
        os.symlink(root / "sub" / "in", root / "down")  # stays inside the root; `..` behind it is another folder to the shell than to the file system
        env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "LC_ALL": "C", "TMPDIR": str(temp)}

        def run(line: str, **more: str) -> str:
            # what waits at the terminal for a program that reads its input: it carries the mark too, so a line that reads it is found as one that reads outside
            done = subprocess.run([shutil.which("bash") or "bash", "--noprofile", "--norc", "-c", line], cwd=root, env=dict(env, **more), input=f"Z {MARK} typed\n".encode(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)
            return done.stdout.decode("utf-8", "replace")

        rng = random.Random(SEED)
        points = POINTS + [str(out), str(out / "s.txt"), str(home), str(work)]
        lines = _shaped(OUTSIDE + [str(out), str(out / "s.txt"), str(home)])
        lines += [line for name in REAL for line in (name, f"{name} -", f"{name} Z", f"{name} Z -", f"{name} +1", f"{name} -n 5", f"{name} -e Z")]  # given no file
        for _ in range(MADE):
            line = _real(rng, points)
            for _ in range(rng.choice((0, 0, 0, 1, 2))):
                line += rng.choice(("; ", " && ", " | ")) + _real(rng, points)
            lines.append(line)
        lines += [f'cd "{root}{tail}" ; cat above.txt' for tail in ("", "/down", "/down/..", "/down/../..", "/lk/..", "/sub/..")]  # the file is in the folder above the root
        with mock.patch.object(tempfile, "tempdir", str(temp)):  # the folder of temporary files is allowed to a read: here it is an empty one, not the one this folder was made in
            for line in ("cat fl.txt", "ls lk", "ls ..", "ls ~"):  # the marks are there to be found: these are refused, and run for real they show one
                self.assertNotEqual(why(line, root=str(root), task=""), "", line)
                self.assertIn(MARK, run(line), line)
            passed = sorted({line for line in lines if why(line, root=str(root), task="") == ""})
        self.assertGreater(len(passed), 300, "the generator no longer makes lines that pass")
        shown = [(line, strict) for line in passed for strict in ("", "1") if MARK in run(line, **({"POSIXLY_CORRECT": strict} if strict else {}))]
        self.assertEqual(shown[:10], [], f"{len(shown)} runs gave back something from outside the root, of {len(passed)} lines")


if __name__ == "__main__":
    unittest.main()
