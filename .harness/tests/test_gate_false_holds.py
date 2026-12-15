"""fix/gate-false-holds (walk of 2026-12-11): holds of harmless commands, and what a held card says.

    A  W1-14, W4-20, W8-04   a pattern in quotes (`grep -c '.*'`) or the prose of a here-document written to a file (`**Chain`, `.pem`) was read as a name of the sensitive-file list.
    B  W1-19, W6-26, W8-06   `git hash-object` (no `-w`), `git ls-remote <remote>` and other git reads were held as "changes the repository".
    C  W8-14                 a card's reason stayed in the language of the hook that wrote it, not the page's.
    D  W8-01, W9-17          the card's "what" was the first word of the line (`cd`, `cat`), not the program that was held (`curl`).
    E  W9-16                 `cd <task> && rm DEV/x.md` waited although `rm <task>/DEV/x.md` passes: the delete rule did not follow the `cd`.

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
from modules.gate import gitcmd, handler, listrules, terminal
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


def judged(command: str, posix: bool = True) -> str:
    return "hold" if listrules.sensitive(command) or listrules.sensitive_glob(command, posix=posix) else "pass"


class SensitiveNameTests(unittest.TestCase):
    def test_ordinary_commands_pass(self) -> None:
        self.assertEqual([command for command in NOW_PASS if judged(command) != "pass"], [])

    def test_names_of_the_list_stay_held(self) -> None:
        self.assertEqual([command for command in STAY_HELD if judged(command) != "hold"], [])

    def test_powershell_expands_a_quoted_pattern_so_it_stays_held(self) -> None:
        for command in ("Get-Content '.*'", "grep -c '.*' a.sql"):
            self.assertEqual(judged(command, posix=False), "hold", command)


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
