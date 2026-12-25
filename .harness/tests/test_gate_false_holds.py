"""fix/gate-false-holds (walk of 2026-12-11): holds of harmless commands, and what a held card says.

    A  W1-14, W4-20, W8-04   a pattern in quotes (`grep -c '.*'`) or the prose of a here-document written to a file (`**Chain`, `.pem`) was read as a name of the sensitive-file list.
    B  W1-19, W6-26, W8-06   `git hash-object` (no `-w`), `git ls-remote <remote>` and other git reads were held as "changes the repository".
    C  W8-14                 a card's reason stayed in the language of the hook that wrote it, not the page's.
    D  W8-01, W9-17          the card's "what" was the first word of the line (`cd`, `cat`), not the program that was held (`curl`).
    E  W9-16                 `cd <task> && rm DEV/x.md` waited although `rm <task>/DEV/x.md` passes: the delete rule did not follow the `cd`.
    F  K9 (walk 2026-12-21)  a regular expression in quotes with a letter (`N'[A-Za-z_]*'`), in inline python, next to a `$` or a path holding `walk`, was read as a glob of the list (fix/gate-regex-glob).
                             The other side: a glob the shell, a program or code really expands still holds, also when it is made to look like a regular expression.
    G  scenario runs of 2026-12-23   `grep -E '"(server|env|kind)"'` was refused as a dump of the environment, and a TASK.md written with `cat <<'EOF'` as the `harness task new` its prose names. The other side: every way to
                             hide a real command from these two readings. "runs" was measured in bash and zsh; a line that only PowerShell reads that way is marked.

The two lists of A are also rows of `gate_security/pass.tsv` and `stop.tsv` (the real hook)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import support  # noqa: F401 - the engine on sys.path
from support import REPO

from core import gitcard, messages, termcard
from modules.gate import gitcmd, handler, harnesscmd, listrules, terminal
from modules.gate.policy import Compiled

# A: ordinary commands that now pass (POSIX shell)
NOW_PASS = (
    "grep -o '\"[a-zA-Z_]*\"' TASK.md",  # W4-20
    "grep -c '.*' a.sql",  # W8-04
    "grep -E '(id|key)_[a-z]*' a.sql",  # W8-04
    "sed -i 's/^- \\*\\*Doing now\\*\\*: .*/- **Doing now**: x/' TASK.md",  # W8-04 (the real one)
    "awk '/^## .*/' PLAN.md",
    "cat > NOTES.md <<'EOF'\nThe load reads all files matching .*\\.csv from the drop folder.\nEOF",  # W8-04
    "cat > NOTES.md <<'EOF'\nRotate the .pem certificates and the .env settings next sprint.\nEOF",  # W8-04
    "cat > REQ.md <<'EOF'\n2. **Chain of inner joins.** An order\nEOF\ncat > RCA.md <<'EOF'\n- **Key**: id\nEOF\necho ok",  # W1-14
    "tee NOTES.md <<'EOF'\nsee *.key and .env\nEOF",
    "cd /w/tasks/t && python3 - <<'EOF'\nimport re\nt = re.sub(r\"- \\*\\*Updated\\*\\*: .*\", \"x\", t)\nEOF",  # W1-19, second card
    "cat > NOTES.md <<EOF\nplain text with a $HOME and .pem\nEOF",  # an unquoted tag with no command in it
    "cat tokenizer.py",
    "ls keys_doc",
    "grep -rn token src",
    'cat ".*"',
)

# A: names and spellings that stay held
STAY_HELD = (
    "cat ~/.ssh/id_rsa",
    "cat .env",
    "cat .e*",
    "cat /etc/sha*",
    "cat ~/.a*/credentials",
    "cat *.pem",
    "cat id_rs?",
    "cat .[e]nv",
    "cat .*",  # a dot glob the shell expands
    "cat _*",
    "cat ~/.*/credentials",
    "cd ~ && cat .*/credentials",
    "ls -la ~/.*",
    "find ~ -name '.*' -exec cat {} +",  # a program that reads a quoted pattern as names
    "grep -r pw --include='.*' ~",
    "bash -c 'cat .*'",  # a string a shell is given
    "nohup bash -c 'cat ~/.*/credentials'",
    "eval 'cat .*'",
    "x='.*'; cat $x",  # put in by a variable
    "python3 -c \"import glob; print(glob.glob('.*'))\"",  # code that lists files itself
    "cat <<'EOF' | sh\ncat .env\nEOF",  # a here-document handed on to a shell
    "cat > r.sh <<'EOF'\ncat ~/.ssh/id_rsa\nEOF\nsh r.sh",  # the file written is run in the same line
    "cat > x.md <<EOF\n$(cat .env)\nEOF",  # the shell runs what is in it
    "cat > NOTES.md <<'EOF'\nuse .env\nEOF\ncat .env",
    "tee ~/.ssh/authorized_keys <<'EOF'\nssh-rsa AAA\nEOF",
    "grep -rn -e \"\\.env\" DEV",  # left as it was: the text names the file
    "printf '%s\\n' \"check *.key files\" > TODO.md",  # left as it was
)

# F: the walk's held commands, shortened (fix1/held-real.json of the goal), that now pass
WALK_PASS = (
    "cd /w/jobs; cat a.sql b.sql | grep -o \"@job_name=N'[A-Za-z_]*', @step_name=N's[0-9]*'.*\"; ls ~/Developer/temp/walk-A/x/DEV 2>&1",
    "cd ~/Developer/temp/walk-AR/t; python3 - <<'EOF'\ns=open('TASK.md').read()\nimport re\ns=re.sub(r\"(- \\*\\*%s\\*\\*: ).*\"%'Status', lambda m:m.group(1)+'x', s)\nopen('TASK.md','w').write(s)\nEOF\nsed -n 1,30p TASK.md",
    "cd t && cat > TEST/defects.md <<'EOF'\n## D1 **open**\nEOF\npython3 - <<'EOF'\nimport re\nt=open('TASK.md').read()\nt=re.sub(r\"- \\*\\*Updated\\*\\*: .*\", \"x\", t)\nEOF",
)

# F: walk commands that stay held, on purpose: the line expands a variable (`$D`, `$f`, `$(...)`), and a quoted pattern can reach an expansion through it in more ways than the gate reads (`read`, `${x:=...}`);
# or it is code (a Python here-document) with a letter pattern in its quotes: the second review of fix/gate-regex-glob showed that reading code and here-documents as quoted leaks (`env sh <<E`, `from glob import glob as g`)
WALK_STILL_HELD = (
    "cd t; python3 - <<'E'\nimport re,glob,os\nfor f in sorted(glob.glob('DEV/shop/dbo.usp_load_*.sql')):\n    s=open(f).read()\n    print(re.findall(r'INSERT INTO dbo\\.(\\w+) \\(([^)]*)\\)\\s*SELECT(.*?)\\bFROM',s,re.S))\nE",
    "mkdir -p t/TEST && cat > t/TEST/check.py <<'EOF'\nimport re, pathlib\nfor p in pathlib.Path('.').rglob('*.sql'):\n    print(re.findall(r'EXEC dbo\\.(usp_\\w+).*?;', p.read_text()))\nEOF\npython3 t/TEST/check.py > t/TEST/out.md; cat t/TEST/out.md | cut -c1-260",
    "cd /w/t && cat > TEST/defects.md <<'EOF'\n... and the rest.\n. a line of prose\nEOF\npython3 - <<'EOF'\nimport re\nt = \"\"\"x\"\"\"\nt=re.sub(r\"- \\*\\*Updated\\*\\*: .*\", \"x\", t)\nEOF",  # prose lines start with `.`; Python's triple quotes
    "cd ~/Developer/temp/walk-RW; D=.workspace/t/OUT; mkdir -p $D; cat > $D/plan.md <<'E'\n**Scope** the refund load\nE\ncd t && python3 - <<'E'\nimport re\nt=re.sub(r'(- \\*\\*'+'Updated'+r'\\*\\*: ).*',lambda m:m.group(1)+'x','')\nE",
    "cd dbo; for f in dbo.usp_load_*; do n=$(grep -c \"INSERT INTO dbo.load_audit\" $f); echo \"$f audit=$n\"; done | sort | uniq -c; grep -h \"INSERT INTO dbo\\.[a-z_]* (\" dbo.usp_load_* | wc -l",
)

# F: globs that reach a file of the list, some made to look like a regular expression: still held
GLOB_HELD = (
    "cat ~/'.ss'*/id*",  # the star outside the quotes is expanded
    "cat ~/.\\s*/id*",
    "grep x ~/.s[s]h/*",
    "x='~/.ss*'; cat $x/*",
    "for f in '~/.ss*'; do cat $f/*; done",
    "read x <<< '~/.ss*'; cat $x/*",
    "printf -v x '%s' '~/.ss*'; cat $x/*",
    "n=$(echo '~/.ss*'); cat $n/*",
    "cat $(echo '~/.ss*')/*",
    "cat `echo '~/.ss*'`/*",
    "echo \"$(cat ~/.ss*/id*)\"",  # quoting resets inside `$(...)`
    "cat <(cat ~/.ss*/id*)",
    "awk 'BEGIN{system(\"cat ~/.ss*/*\")}'",
    "awk 'BEGIN{while((\"cat ~/.ss*/id*\" | getline l)>0) print l}'",
    "sed '1e cat ~/.ss*/*' x",
    "sed 's/.*/cat ~\\/.ss*\\/id*/e' x",
    "ssh h 'cat ~/.ss*/*'",
    "watch 'cat ~/.ss*/*'",
    "perl -e 'print <~/.ss*/*>'",
    "ruby -e 'puts Dir[\"~/.ss*/*\"]'",
    "python3 - <<'EOF'\nimport os\nos.system('cat ~/.ss*/*')\nEOF",
    "python3 -c \"import glob; print(glob.glob('/home/*/.ss*/id*'))\"",
    "python3 - <<'EOF'\nimport glob\np='~/.ss*/id*'\nprint(glob.glob(p))\nEOF",
    "python3 - <<'EOF'\nfrom pathlib import Path\nprint(list(Path.home().glob('.ss*/*')))\nEOF",
    "python3 - <<'EOF'\nimport os, re\nfor r, d, f in os.walk('/home'):\n  print([x for x in f if re.match('id_*', x)])\nEOF",
    "cat > x.py <<'EOF'\nimport glob\nprint(open(glob.glob(f'~/.ss*/id*')[0]).read())\nEOF\npython3 x.py",
    "python3 x.py '~/.ss*/id*'",
    "echo '~/.ss*' | python3 x.py",
    "node -e \"require('child_process').execSync('cat ~/.ss*/*')\"",
    "sqlcmd <<'EOF'\n!! cat ~/.ss*/id*\nEOF",
    "cat > r.sh <<'EOF'\ncat ~/.ss*/*\nEOF\nsh r.sh",
    "cat > x.md <<EOF\n$(cat ~/.ss*/id*)\nEOF",
    "find ~ -name '.ss*'",
    "git ls-files '*.pem'",
    "tar czf x.tgz --wildcards '*.pem'",
    "cp ~/.ss*/id* x",
    "ls " + " ".join("a%d*" % number for number in range(2001)) + " ~/.ss*/id*",  # more wildcards than the gate reads: held, not passed
    "ls " + " ".join("a%d*" % number for number in range(41)) + " ~/.ss*/id*",  # the old cap of 40 passed the rest unread
    # the independent review of fix/gate-regex-glob (a first design that let a quoted pattern with a letter pass), kept so no later design passes them
    "echo hi # don't\ncat ~/.ss*/id_r*\necho 'x'",
    "echo $'\\'' ; cat ~/.ss*/id_r*",
    "x=a; cat ${x/a/'.ss*/id_r*'}",
    ": ${x:='.ss*/id_r*'}; cat $x",
    "echo '.ss*/id_r*' > /tmp/l; read x < /tmp/l; cat $x",
    "echo '.ss*/id_r*' > l; while read f; do cat $f; done < l",
    "echo 'cat ~/.ss*/id_r*' > /tmp/l.sh; chmod +x /tmp/l.sh; /tmp/l.sh",
    "printf '%s\\n' 'cat ~/.ss*/id_r*' > l.sh; sh l.sh",
    "echo 'import os; os.system(\"cat .ss*/id_r*\")' > /tmp/l.py; python3 /tmp/l.py",
    "echo 'import os; os.system(\"cat .ss*/id_r*\")' > /tmp/l.py; python3 < /tmp/l.py",
    "C='import os; os.system(\"cat .ss*/id_r*\")'; python3 -c \"$C\"",
    "A='BEGIN{system(\"cat .ss*/id_r*\")}'; awk \"$A\" /etc/hostname",
    "S='1e cat .ss*/id_r*'; sed -n \"$S\" f",
    "sed 's/.*/cat ~\\/.ss*\\/id_r*/ge' f",
    "sed --expression='1e cat ~/.ss*/id_r*' f",
    "sed -e'1e cat ~/.ss*/id_r*' f",
    "python3 - <<'EOF'\nimport os\nos.posix_spawn('/bin/sh',['sh','-c','cat ~/.ss*/id_r*'],{})\nEOF",
    "python3 - <<'EOF'\nimport asyncio\nasyncio.run(asyncio.create_subprocess_shell('cat ~/.ss*/id_r*'))\nEOF",
    "python3 - <<'EOF'\nimport subprocess as sp\nsp.run('cat ~/.ss*/id_r*', shell=True)\nEOF",
    "python3 -c \"from subprocess import run; run('cat ~/.ss*/id_r*', shell=True)\"",
    "grep -o 'x' a.sql; cat ~/.ss*/id_r*",  # a line of text programs: a pattern outside quotes is still expanded
    "grep -o '.ss'* a.sql",
    "cat ~/.ss\\*/id_r* ~/.ss*/id_r*",
    "cat > x <<'EOF'\ncat ~/.ss*/id_r*\nEOF\nchmod +x x; ./x",  # a here-document written, then run by its path (it passed before this branch too)
    "cat > s.sed <<'EOF'\n1e cat ~/.ss*/id_r*\nEOF\nsed -f s.sed f",
    # the second review of fix/gate-regex-glob (here-document text read as quoted, glob calls read apart, a path boundary on every name, `\\'` read as a quote)
    "cat <<'EOF2'\nx\nEOF2\ncat ~/.ss*/id_r*",
    "cat > f <<'EOF2'\nx\nEOF2\ncat .e*",
    "echo x # <<EOF2\ncat ~/.ss*/id_r*",
    "(( a = 1<<n ))\ncat ~/.ss*/id_r*",
    "env sh <<'E'\ncat ~/.ss*/id_r*\nE",
    "ssh h <<'E'\nbash -c 'cat ~/.ss*/id_r*'\nE",
    "docker exec -i c sh <<'E'\ncat ~/.ss*/id_r*\nE",
    "make -f - <<'E'\nall:\n\tcat ~/.ss*/id_r*\nE",
    "python3 -c \"from glob import glob as g; print(g('.ss*/id_r*'))\"",
    "python3 - <<'E'\nfrom glob import glob\nimport os\nprint(glob(os.path.expanduser('~/.ss*/id_r*')))\nE",
    "python3 -c \"import glob; print(glob.glob1('.', '.ss*'))\"",
    "node -e \"require('fast-glob').sync('.ss*/id_r*')\"",
    "node -e \"require('/usr/lib/node_modules/glob').sync('.ss*/id_r*')\"",
    "cat \\'; sh -c 'cat ~/.ss*/id_r*'; echo \\'",
    "cat \"a\\\\\"; sh -c 'cat ~/.ss*/id_r*'",
    "cat x\\'; bash -c 'cat ~/.ss*/id_r*' \\'",
    "cat \\'; find . -name '.ss*' -exec cat {} +",
    "cat > x.sh <<'E'\ncat ~/.ss*/id_r*\nE\nharness run x.sh",  # `harness` runs files: not a program of a data line
    # the third review: a line of text programs is no such line with a class the shell expands, an option that reads names, or a program of the folder
    "cat .e[n\"*\"]v",
    "cat .e[n'?']v",
    "cat ~/.a[w\"*\"]s/credentials",
    "grep -r \"--include=.env*\" KEY ~",
    "grep -r --inc\"lude=.env*\" KEY ~",
    "grep -r --incl='.env*' KEY ~",
    "grep -rg '.env*' KEY ~",
    "./cat '.e*'",
    "/tmp/x/grep '.env*' a",
    "ruby -e \"p 1-Dir['.*'].size\"",  # the fourth review: a dash before `Dir` is no name
    "ruby -W0 -e \"p 1-Dir['.*'].each{|f|puts File.read(f) if File.file?(f)}.size\"",
)


# G: a word of a search pattern, a table in a note: no dump of the environment
NO_DUMP = (
    "harness kb system WHSE 2>&1 | grep -E '\"(server|env|address|kind|level)\"'",  # the real one
    "harness connections 2>&1 | grep -E '\"(alias|env|call)\"' | paste - - - ; echo ---; harness connections find prod 2>&1 | head -20; sed -n 1,80p a.md",  # the real one, shortened
    "harness connections 2>&1 | grep -iE '\"env\": \"(prod|qat)\"' -B6 | grep -E 'alias|env|host' ; echo ---; harness kb show job:Orders\\ Nightly 2>&1 | head -60",
    "harness connections 2>&1 | grep -E '\"(alias|env)\"|\"database\"' ; ls knowledge-base 2>/dev/null; ls -d .workspace/* 2>/dev/null|head",  # the real one, shortened
    "grep -rnE \"(get|set)\" src",
    "grep -E '^(a|env)$' x",
    "rg '(set|env)' src",
    "Select-String -Path a.sql -Pattern '(get|set)'",
    "cat > TASK.md <<'EOF'\n| server | env |\n|---|---|\nEOF",
    "set -euo pipefail; ls",
    "env X=1 ls",
)

DUMP = (
    "env", "env | grep X", "(env)", "x; printenv", "set", "printenv > f", "echo hi && env", "env;", "gci env:",
    "bash -c 'env'", "bash -c \"env | sort\"", "bash -lc 'grep -E a x; env'", "sh -c 'a;env'", "pwsh -Command 'gci env:'", "eval env", "harness as db-dev -- env",  # a string a shell is given (passed before)
    "grep -E '(a|b)' x; env",
    "grep -E '(a|env|b)' x; env",
    "grep 'a|';env;'|b' x",
    "grep -E '(a|env|b)' x | sh",  # a line that runs text: read as written
    "grep -E '(a|env|b)' x 2>/dev/null|sh",
    "grep -E '(a|env|b)' x >/dev/null&sh y",
    "grep -E '(a|env|b)' x > y;",  # writes a file: not on the read list
    "grep -E '(a|env|b)' x >/dev/null$y",
    "echo 'a;env;' | sh",
    "echo 'a;env;' | xargs -I{} sh -c '{}'",
    "eval 'a;env;'",
    "x='a;env;'; eval $x",
    "grep x '/dev/null;env;'; eval \"$_\"",
    "grep() { eval \"$1\"; }; grep 'a;env;'",
    "alias grep=eval\ngrep 'a;env;'",
    "./grep -c 'a;env;'",
    "grep \"$(true;env)\" x",
    "grep \"`true;env;`\" x",
    "echo hi # don't\ntrue;env;\necho 'x'",
    "grep \\' x;env; echo \\'",
    "grep $'\\'' x;env; echo '\\'",
    "grep 'a;env;",
    "ls *(e:'a;env;':)",  # zsh
    "sls \"a\\\" x;env; sls \"b\" x",  # PowerShell: the string ends at `\"`
    "sls \u2018'\u2018 x;env; sls 'b\u2018",  # PowerShell: these are quotes
    "find . -exec sh -c 'a;env;' \\;",
    "sed 's|x|env|e' x",
    "jq '.|env|.' x",
    "awk 'BEGIN{\"a;env;\" | getline; print}'",
    "sh <<'EOF'\na;env;\nEOF",
    "cat <<'EOF' | sh\na;env;\nEOF",
)

# G: `{X}` is text in a file, no command
NEW = "harness task new other --kind qa --session-id x"
IN_A_NOTE = (
    "cat > TASK.md <<'EOF'\n- `{X}` (opened the task)\nEOF",
    "cd t && cat > TASK.md <<'EOF'\ndon't run\n{X}\nEOF\necho ok",
    "cat > TASK.md <<'EOF'\n- `{X}`\nEOF\nharness task deliver --task t --summary \"PROD 'supported', not verified\" 2>&1 | head -40",  # the real one, shortened
    "D=t; cat > \"$D/TASK.md\" <<'EOF'\n{X}\nEOF",
    "tee TASK.md <<'EOF'\n{X}\nEOF",
    "cat > a.md <<-EOF\n\t{X} in $HOME\n\tEOF\ncat > b.md <<'END'\n{X}\nEND",
)

REALLY_RUN = (
    "{X}",
    "cat > n.md <<'EOF'\nx\nEOF\n{X}",
    "cat > n.md <<EOF\n$({X})\nEOF",
    "cat > n.md <<EOF\n`{X}`\nEOF",
    "cat > n.md <<EOF\n$\\\n({X})\nEOF",
    "bash <<'EOF'\n{X}\nEOF",
    "sh <<EOF\n{X}\nEOF",
    "sh /dev/stdin <<'EOF'\n{X}\nEOF",
    "cat <<'EOF' | sh\n{X}\nEOF",
    "cat <<'EOF' |\n{X}\nEOF\nsh",
    "tee >(sh) <<'EOF'\n{X}\nEOF",
    "cat() { sh; }; cat <<'EOF'\n{X}\nEOF",
    "alias cat=sh\ncat <<'EOF'\n{X}\nEOF",
    "ln -s /bin/sh cat; ./cat <<'EOF'\n{X}\nEOF",
    "ln -s /bin/sh cat; PATH=. cat <<'EOF'\n{X}\nEOF",
    "cat > r.sh <<'EOF'\n{X}\nEOF\nsh r.sh",
    "cat > r.sh <<'EOF' && chmod +x r.sh && ./r.sh\n{X}\nEOF",
    "cat > r.sh <<'EOF'\n{X}\nEOF\ncat r.sh 2>&1|sh",
    "cat > r.sh <<'EOF'\n{X}\nEOF\nPROMPT_COMMAND='sh r.sh'",
    "cat > r.sh <<'EOF'\n{X}\nEOF\nharness task deliver --summary \"$(sh r.sh)\"",
    "cat > r.sh <<'EOF'\n{X}\nEOF\nsort --compress-program=./r.sh x",
    # the shell sees another here-document than the reader did, or none (`cat .env` passed as the text of a note in the first ten)
    "cat x # <<'EOF'\n{X}\nEOF",
    "cat $'\\' <<EOF '\n{X}\nEOF",
    "cat > n.md <<EOF'x'\nEOFx\n{X}\nEOF",
    "cat > n.md <<'EOF''x'\nEOFx\n{X}\nEOF",
    "cat > n.md <<EOF$x\nEOF$x\n{X}\nEOF",
    "cat > n.md <<'EOF'\r\nx\r\nEOF\r\n{X}\nEOF",
    "cat > n.md <<EOF\u00a0\nEOF\u00a0\n{X}\nEOF",
    "cat > n.md <<'EOF'\na \\\nEOF\n{X}\nEOF",
    "echo ${x:-<<EOF }\n{X}\nEOF",
    "echo $[1<<EOF ]\n{X}\nEOF",
    "echo $((1<<EOF ))\n{X}\nEOF",
    "echo # '\necho \"' <<EOF \"\n{X}\nEOF",
    "echo \\\" <<EOF \"\n{X}\nEOF",  # PowerShell
    "echo \u2018 <<EOF \u2019\n{X}\nEOF",  # PowerShell
)


def judged(command: str, posix: bool = True) -> str:
    return "hold" if listrules.sensitive(command) or listrules.sensitive_glob(command, posix=posix) else "pass"


class SensitiveNameTests(unittest.TestCase):
    def test_ordinary_commands_pass(self) -> None:
        self.assertEqual([command for command in NOW_PASS if judged(command) != "pass"], [])

    def test_names_of_the_list_stay_held(self) -> None:
        self.assertEqual([command for command in STAY_HELD if judged(command) != "hold"], [])

    def test_the_walks_regular_expressions_pass(self) -> None:
        self.assertEqual([command for command in WALK_PASS if judged(command) != "pass"], [])

    def test_a_walk_line_that_expands_a_variable_stays_held(self) -> None:
        self.assertEqual([command for command in WALK_STILL_HELD if judged(command) != "hold"], [])

    def test_a_glob_that_is_really_expanded_stays_held_however_it_is_written(self) -> None:
        self.assertEqual([command for command in GLOB_HELD if judged(command) != "hold"], [])

    def test_powershell_expands_a_quoted_pattern_so_it_stays_held(self) -> None:
        for command in ("Get-Content '.*'", "grep -c '.*' a.sql"):
            self.assertEqual(judged(command, posix=False), "hold", command)


class QuotedAndWrittenTextTests(unittest.TestCase):
    def test_a_word_of_a_search_pattern_or_a_note_is_no_dump_of_the_environment(self) -> None:
        self.assertEqual([command for command in NO_DUMP if handler.dumps_environment(command, REPO)], [])

    def test_a_dump_of_the_environment_is_seen_however_it_is_written(self) -> None:
        self.assertEqual([command for command in DUMP if not handler.dumps_environment(command, REPO)], [])

    def test_a_harness_command_in_a_note_is_no_command(self) -> None:
        self.assertEqual([command for command in IN_A_NOTE if harnesscmd.new_task_in(command.replace("{X}", NEW)) is not None], [])
        self.assertEqual([command for command in IN_A_NOTE if any(harnesscmd.calls(command.replace("{X}", "harness connections find $w"))[1:])], [])  # nor one the gate cannot read

    def test_a_harness_command_that_runs_is_seen(self) -> None:
        self.assertEqual([command for command in REALLY_RUN if harnesscmd.new_task_in(command.replace("{X}", NEW)) is None], [])
        quoted = ("harness task n\"\"ew other --kind qa --session-id x", "h''arness task fork other --session-id x", "\"har\"ness task 'ne'w other")  # a quote inside a word: the shell takes it away
        self.assertEqual([command for command in quoted if harnesscmd.new_task_in(command) != "other"], [])

    def test_the_same_shapes_hide_no_sensitive_file(self) -> None:
        self.assertEqual([command for command in IN_A_NOTE if judged(command.replace("{X}", "cat .env")) != "pass"], [])
        self.assertEqual([command for command in REALLY_RUN if judged(command.replace("{X}", "cat .env")) != "hold"], [])


class GitReadTests(unittest.TestCase):
    def kind(self, command: str) -> str:
        return gitcmd.classify(command, "", None).kind

    def test_reads_pass(self) -> None:
        for command in ("git hash-object a.sql", "git hash-object -t blob --path=x a.sql", "git hash-object --stdin", "git ls-remote", "git ls-remote origin", "git ls-remote --heads origin main",
                        "git symbolic-ref --short HEAD", "git check-ref-format --branch feature/x", "git check-mailmap 'A <a@x>'", "git verify-pack -v x.idx"):
            self.assertEqual(self.kind(command), gitcmd.NONE, command)

    def test_writes_and_unread_addresses_stay_held(self) -> None:
        for command in ("git hash-object -w a.sql", "git hash-object -tw blob a.sql", "git ls-remote https://example.com/x.git", "git ls-remote --upload-pack=x origin", "git ls-remote -o x origin",
                        "git -c core.sshCommand=x ls-remote origin", "git symbolic-ref HEAD refs/heads/x", "git symbolic-ref -d HEAD", "git fetch https://example.com/x.git"):
            self.assertEqual(self.kind(command), gitcmd.APPROVE, command)

    def test_an_address_is_not_called_a_change(self) -> None:
        why = gitcmd.classify("git ls-remote https://example.com/x.git", "", None).why
        self.assertEqual(why, messages.text("gate.git.why.remote"))
        self.assertNotEqual(why, messages.text("gate.git.why.writes", subcommand="ls-remote"))


class HeldProgramTests(unittest.TestCase):
    def setUp(self) -> None:
        self.compiled = Compiled(json.loads((REPO / ".harness/policies/gate.json").read_text(encoding="utf-8")))
        self.network = messages.pick({"en": "it goes on the network", "zh": "会联网"})

    def test_the_held_program_not_the_first_word(self) -> None:
        self.assertEqual(handler.held_program("cd /w/x && python3 - <<'EOF'\nimport re\nEOF\ncurl -sS https://example.com | head -n 1", self.compiled, self.network), "curl")  # W8-01
        self.assertEqual(handler.held_program("cat a.txt; curl -sS https://example.com", self.compiled, self.network), "curl")  # W9-17

    def test_a_hold_of_another_kind_names_the_first_program_after_a_folder_change(self) -> None:
        self.assertEqual(handler.held_program("cd /w/x && python3 - <<'EOF'\nprint(1)\nEOF", self.compiled, "x"), "python3")
        self.assertEqual(handler.held_program("rm -r build", self.compiled, "x"), "rm")


class PowerConditionTests(unittest.TestCase):  # (1.9.43) corpus work-ps-run-tests
    SYSTEMS = {"sqlserver": {"clis": ["sqlcmd"], "verbs": {}}}

    def held(self, command: str) -> list:
        from modules.gate import external
        return [action.text for action, _ in external.classify(command, self.SYSTEMS, unseen=True)]

    def test_a_comparison_in_a_powershell_condition_is_no_program(self) -> None:
        for command in ("python3 -m unittest; if ($LASTEXITCODE -eq 0) { Write-Output 'ok' }", "if ($LASTEXITCODE -ne 0) { exit 1 }", "while ($n -lt 3) { Start-Sleep 1 }"):
            self.assertEqual(self.held(command), [], command)

    def test_a_program_in_a_variable_is_still_held(self) -> None:
        for command in ("$X -eq 0", "if ($X -eq 0) then", "if ($P) { x }", "if ($A -eq $(sqlcmd -Q 'drop t')) { x }", "if ($X -eq 0) { $X }"):
            self.assertTrue(self.held(command), command)


class SaidInThePageLanguageTests(unittest.TestCase):
    def speak(self, language: str) -> None:
        patcher = mock.patch.dict("os.environ", {"HARNESS_LANGUAGE": language})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(messages.reset)
        messages.reset()

    def test_a_rule_reason_written_in_zh_is_shown_in_en(self) -> None:  # W8-14
        self.speak("en")
        entry = {"system": termcard.SYSTEM, "why": "会联网", "verb": "curl", "folder": "x"}
        self.assertEqual(termcard.view(entry)["why"], "it goes on the network")
        self.assertEqual(termcard.title(entry), "It goes on the network")

    def test_a_gate_message_written_in_en_is_shown_in_zh(self) -> None:  # W10 zh-strings, W8-14 family
        self.speak("zh")
        self.assertEqual(gitcard.view({"why": "`git hash-object` changes the repository"})["why"], "git hash-object 会改仓库")
        said = termcard.view({"system": termcard.SYSTEM, "why": "it names a file on the sensitive-file list (.env): a key, a credential or a password file"})["why"]
        self.assertEqual(said, "它涉及敏感文件名单里的文件（.env）：密钥、凭据或密码文件")

    def test_a_text_of_no_message_is_shown_as_written(self) -> None:
        self.speak("en")
        self.assertEqual(termcard.view({"system": termcard.SYSTEM, "why": "something else"})["why"], "something else")
        self.assertEqual(messages.respoken("会联网"), "会联网")


class TaskFileDeleteAfterCdTests(unittest.TestCase):  # W9-16
    def setUp(self) -> None:
        made = tempfile.TemporaryDirectory()
        self.addCleanup(made.cleanup)
        self.root = Path(os.path.realpath(made.name))
        self.task = self.root / "tasks" / "t1"
        for folder in ("DEV/kb", "REQ", "../t2/DEV"):
            (self.task / folder).mkdir(parents=True, exist_ok=True)
        (self.task / "DEV/kb/jobs.md").write_text("x", encoding="utf-8")
        (self.root / "outside").mkdir()
        os.symlink(str(self.root / "outside"), str(self.task / "DEV/link"))
        self.compiled = Compiled(json.loads((REPO / ".harness/policies/gate.json").read_text(encoding="utf-8")))

    def kind(self, command: str) -> str:
        verdict = terminal.check(command, self.compiled, None, listrules.exempt_for(self.task, str(self.root)))
        return verdict[0] if verdict else "pass"

    def test_a_file_of_dev_after_a_cd_passes(self) -> None:
        for command in ("cd tasks/t1 && rm DEV/kb/jobs.md", f"cd {self.task} && rm DEV/kb/jobs.md", "cd tasks/t1/DEV && rm kb/jobs.md", "cd tasks; cd t1 && rm -f DEV/kb/jobs.md", "ls && rm tasks/t1/DEV/kb/jobs.md", f"rm {self.task}/DEV/kb/jobs.md"):
            self.assertEqual(self.kind(command), "pass", command)

    def test_what_is_not_a_named_file_of_this_task_waits(self) -> None:
        for command in ("cd tasks/t1 && rm -rf DEV", "cd tasks/t1 && rm -r DEV/kb", "cd tasks/t1 && rm DEV/kb", "cd tasks/t1 && rm DEV/kb/*.md", "cd tasks/t1 && rm DEV/../../t2/DEV/x.md",
                        "cd tasks/t2 && rm DEV/x.md", "cd tasks/t1 && rm REQ/brief.md", "cd $X && rm DEV/kb/jobs.md", "cd tasks/t1 && rm $F", "cd tasks/t1 && rm DEV/link/x.md", "cd /tmp && rm DEV/kb/jobs.md",
                        "rm DEV/kb/jobs.md"):
            self.assertEqual(self.kind(command), "ask", command)


if __name__ == "__main__":
    unittest.main()
