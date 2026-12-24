"""The harness commands only a person may run, read as the shell reads them (1.7.38, C13 F2).

The deny rules of `gate.json` (`task close`, `task approve-plan`, `approve-action`, `admin on`...) are patterns over the text of the line. A shell does not read text: it takes the quotes away and puts variables in, so
`harness task 'close'`, `harness task cl''ose`, `C=close; harness task $C` and `echo close | xargs harness task` are the same command and the pattern missed them (the agent never closes a task, and a quote was enough).

This module reads each call of the harness command line the way the shell does (the words after the quotes are taken away, a variable the line set put in), writes it as `harness <words>`, and gives that to the same deny rules.
A call whose words cannot be read (a variable the line did not set, a command inside a word, the arguments on a pipe, a one-line interpreter that starts the command line) is refused with the way: write the harness
command out in full. It reads the same lines through `bash -c`, `pwsh -Command`, `eval`, `harness as`, and a here-document. Stdlib only."""

from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional, Tuple

from core import messages, personcmds

from . import external, listrules, shellwords
from .gitcmd import _name, join_lines, split_segments

_CODE_RUNS = re.compile(r"subprocess|os\.system|popen|\bexec|spawn|\bsystem\s*\(|check_output|check_call|runpy|cli\.main|import cli\b|from cli\b|require\(['\"]child_process|`", re.IGNORECASE)
_CODE_NAMES = re.compile(r"\bharness\b|\bcli\.py\b|\bcli\.main\b|\bimport cli\b|\bfrom cli\b", re.IGNORECASE)
JSON_FLAG = "--json"  # the one option the command line takes anywhere (cli.py)


def _texts(command: str) -> List[str]:
    """The line, the command strings a shell is given inside it, and the bodies of here-documents. A line with a PowerShell escape in it (`` harness task cl`ose ``) is also read with the escape taken away: that is the command
    PowerShell runs (1.7.38, C13 FR3). A here-document that is only data (`cat > TASK.md <<'EOF'` with `harness task new x` in its prose) is no text of the line: the shell runs none of it (`listrules._without_data`)."""
    command = listrules._without_data(command)  # noqa: SLF001
    plain = shellwords.dialect(command, "power")
    lines = [command] + ([plain] if plain else [])
    every = [text for line in lines for text in [line] + external.nested(line)]
    found = list(every)
    for text in every:
        _plain, bodies = external._heredocs(join_lines(text))
        found += [body for body, _expands in bodies]
    return list(dict.fromkeys(found))


def _harness_args(tokens: List[str], at: int) -> Optional[List[str]]:
    """The words after the harness command line in this segment (`harness ...`, `.harness/bin/harness ...`, `cli.py ...`, `python3 cli.py ...`, `python3 -m cli ...`); None when the segment does not start it."""
    head = tokens[at]
    if external._program(head) == "harness" or _name(head) == "cli.py":
        return tokens[at + 1:]
    if external._is_interpreter(head):
        kind, index = external._interp(tokens, at)
        if kind == "script" and index is not None and _name(tokens[index]) == "cli.py":
            return tokens[index + 1:]
        if kind == "module" and index is not None and tokens[index].lower() in ("cli", "engine.cli", ".harness.engine.cli"):
            return tokens[index + 1:]
    return None


def _unreadable(tokens: List[str], at: int) -> bool:
    """Does this segment start the harness command line in a way that its words cannot be read: `xargs` with it, a one-line interpreter that runs it (`python3 -c "import subprocess; ..."`), a find -exec of it?"""
    words = [item for item in tokens if item.strip()]
    if any(_name(item) == "xargs" for item in words) and any(external._program(item) == "harness" or _name(item) == "cli.py" for item in words):
        return True
    if external._is_interpreter(tokens[at]):
        kind, index = external._interp(tokens, at)
        if kind == "code" and index is not None:
            code = " ".join(tokens[index + 1:])
            return bool(_CODE_NAMES.search(code) and _CODE_RUNS.search(code))
    if any(item in ("-exec", "-execdir") for item in words) and any(external._program(item) == "harness" or _name(item) == "cli.py" for item in words):
        return True
    return False


def _own_words(args: List[str]) -> List[str]:
    """The words of the harness itself: all of them, but for `harness as <connection> -- <command>` (in any shape `external.as_run` reads: the options of the harness before `as`, the `--` before the alias or after it, no `--`):
    the command after the connection is not a harness command, it is read in its own right (`nested`), as the same words are without the prefix (1.7.38, C13 FR2 1, FR3)."""
    words = [item for item in args if item != JSON_FLAG]
    sub = external._harness_sub(words)  # noqa: SLF001
    if sub is None or sub[1] != "as":
        return args
    rest = words[sub[0] + 1:]
    at = next((index for index, word in enumerate(rest) if not word.startswith("-")), None)
    return words[: sub[0] + 1 + at + 1] if at is not None else args


def calls(command: str) -> Tuple[List[str], str]:
    """`(the harness calls of the line as `harness <words>`, the first segment whose call cannot be read or "")`."""
    found, unreadable = call_words(command)
    return ["harness " + " ".join(item for item in args if item != JSON_FLAG) for args in found], unreadable


def call_words(command: str) -> Tuple[List[List[str]], str]:
    """`calls`, each call as its words (after `harness`), so a value with a space stays one word."""
    found: List[List[str]] = []
    for text in _texts(command):
        variables: dict = {}
        for tokens in split_segments(join_lines(text)):
            tokens = external._setting_words(tokens)
            if not tokens:
                continue
            if all(external._is_environment(item) for item in tokens):
                for item in tokens:
                    key, _, value = item.partition("=")
                    variables[key] = value
                continue
            tokens = external._without_redirects(external._expand([item.replace("\\$", "$") for item in tokens], variables))  # `\$C` inside a double-quoted string is the `$C` of the shell that string is given to
            at = external._head_index(tokens)
            if at is None:
                continue
            if _unreadable(tokens, at):
                return found, " ".join(tokens)[:200]
            args = _harness_args(tokens, at)
            if args is None:
                continue
            own = _own_words(args)
            if any("$" in item or "`" in item for item in own):
                return found, " ".join(tokens)[:200]
            found.append(list(args))
    return found, ""


def only_harness(command: str) -> bool:
    """(1.9.43) Every command of the line is a call of the harness command line, each one read whole, and none runs another command (`harness wait --run`). The gate
    judges these itself (the deny rules above): they are not left to Copilot's model."""
    found, unreadable = call_words(command)
    if unreadable or not found or runs_wait(command) or len(_texts(command)) != 1:
        return False
    segments = [tokens for tokens in split_segments(join_lines(command), plain=True) if external._setting_words(tokens)]
    return len(segments) == len(found)


_JOB_TASK = ("--ta", "--tas", "--task")  # `--t` alone is also `--then`: argparse refuses it


def job_task_refusal(command: str, bound: str, root: Any = None) -> Optional[str]:
    """1.9 (LJ-3): `harness job ... --task X` may name only the task this chat is bound to, and `harness job wait|stop <id>` only a job of that task (with `root`). The name of the
    other task, when there is one; None otherwise. A chat bound to no task is not checked here (the command then needs an open task of that name)."""
    if not bound:
        return None
    mine = str(bound).replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
    words, _unreadable = call_words(command)
    for args in words:
        plain = [item for item in args if item != JSON_FLAG]
        positional = [item for item in plain if not item.startswith("-")]
        if not positional or positional[0].lower() != "job":
            continue
        if root is not None and len(positional) >= 3 and positional[1].lower() in ("wait", "stop"):
            from core import watches

            owner = watches.task_of(root, positional[2])
            if owner and owner != mine:
                return owner
        for index, word in enumerate(plain):
            value = None
            if word in _JOB_TASK and index + 1 < len(plain):
                value = plain[index + 1]
            else:
                value = next((word[len(option) + 1:] for option in _JOB_TASK if word.startswith(option + "=")), None)
            if value is not None:
                name = value.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
                if name != mine:
                    return name
    return None


def job_probe_refusal(command: str, root: Any, folder: Any = None) -> Optional[Dict[str, str]]:
    """A `harness job watch` whose `--probe` is a write, or a read the policy holds for the person, is refused here: the command takes only a read that passes by itself, so an approval (what the gate asks for
    otherwise) would lead nowhere. The message key and the system; None when the probe is fine or cannot be told here (the gate and the command then judge it as before)."""
    if "job" not in command:
        return None
    from core import watches

    words, _unreadable = call_words(command)
    for args in words:
        positional = [item for item in args if not item.startswith("-")]
        if [item.lower() for item in positional[:2]] != ["job", "watch"]:
            continue
        for index, word in enumerate(args):
            value = args[index + 1] if word == "--probe" and index + 1 < len(args) else word[len("--probe="):] if word.startswith("--probe=") else None
            if value is None:
                continue
            ok, system, _env, why = watches.judge(root, value, folder)
            if not ok and why in ("job.not_read", "job.not_allowed"):
                return {"key": why, "system": system or "-"}
    return None


def new_task_in(command: str) -> Optional[str]:
    """1.9.13: the name of the task a line makes with `harness task new <name>` or `harness task fork <name>`, or None. A chat that works on an open task makes no second one there (the gate asks only then): the chat would move to the
    new task and leave the first one without its chat. The way is `harness task propose`: the person starts the new task in a chat of its own with one click."""
    if not re.search(r"new|fork", command, re.IGNORECASE):
        return None
    found, _lost = call_words(command)
    for args in found:
        positional = [item for item in args if not item.startswith("-")]
        if len(positional) >= 2 and positional[0].lower() == "task" and positional[1].lower() in ("new", "fork"):
            return positional[2] if len(positional) > 2 else ""
    return None


def runs_wait(command: str) -> bool:
    """1.9.4 (D4): does the line run `harness wait ...` (the program spelled any way `call_words` reads, in bash or pwsh)? Only `wait`; the other harness commands are not asked about here."""
    if not re.search(r"wait", command, re.IGNORECASE):
        return False
    found, _lost = call_words(command)
    for args in found:
        positional = [item for item in args if not item.startswith("-")]
        if positional and positional[0].lower() == "wait":
            return True
    return False


# What an unattended session (core.unattended) may run of the harness: a list, no cleverness. Everything else is refused, and so is a line that cannot be read.
UNATTENDED = frozenset({("task", "new"), ("task", "next"), ("task", "deliver"), ("task", "propose"), ("connections", "find"), ("skill", "show"), ("skill", "list")})
UNATTENDED_KB = frozenset({"reads", "check", "cicd", "show", "stale", "near", "status"})  # the `kb` commands that only read


def unattended_refusal(command: str, task: str, held: str) -> str:
    """The first harness call of the line that an unattended session does not run, or "". `task` is the name the board gave the run, `held` the task the chat holds. `task new` only makes the one of the
    board's name; `task next` and `task deliver` only work on one of the two (with none named, only in a chat that holds a task: else the command takes whatever task is open)."""
    if not re.search(r"harness|cli|\bpython|\bnode|perl|ruby|xargs", command, re.IGNORECASE):
        return ""
    made, lost = call_words(command)
    if lost:
        return lost
    names = {name for name in (task, held) if name}
    for args in made:
        words = [word for word in args if word != JSON_FLAG]
        head = tuple(words[:2])
        fine = head in UNATTENDED or (len(head) == 2 and head[0] == "kb" and head[1] in UNATTENDED_KB)
        if fine and head == ("task", "new"):
            fine = len(words) > 2 and words[2] in names
        if fine and head in (("task", "next"), ("task", "deliver")):
            given = []
            for index, word in enumerate(words):
                option, equals, value = word.partition("=")
                if len(option) > 2 and "--task".startswith(option):
                    given.append(value if equals else "".join(words[index + 1:index + 2]))
            fine = all(value.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1] in names for value in given) if given else bool(held)
        if not fine:
            return "harness " + " ".join(words)
    return ""


# What else a terminal line of an unattended session may hold. A session that may run any program can take its own mark away (`perl -e 'unlink ...'`), so the line is a list too, and a narrower one than
# `plainread`: that one spares a model call, this one holds the mark. Not on it, each for what it can run or write: git (the `config` of a folder), sed, awk, gawk, foreach-object, file, tree, mkdir.
UNATTENDED_READS = frozenset(
    """cd pushd popd set-location sl ls cat head tail grep egrep fgrep rg wc echo printf pwd jq sort uniq cut tr diff cmp od hexdump stat du df which type basename dirname realpath readlink column nl true false test [ sleep
    whoami id uname printenv md5 md5sum shasum sha1sum sha256sum date find get-content gc get-childitem gci dir select-string sls get-item gi test-path get-location gl write-output write-host
    measure-object measure select-object select sort-object format-table ft format-list fl out-string convertfrom-json convertto-json get-date where-object where get-itemproperty gp get-filehash
    get-acl resolve-path rvpa import-csv ipcsv compare-object compare findstr""".split()
)


def _unattended_text(command: str) -> str:
    """The part of the line that no unattended session runs, or "": a substitution (quoted or not: `printf` of zsh and `test -v` evaluate it), a quote that could be read two ways, and outside
    quotes a group, a block or a comment."""
    for mark in ("$(", "`", "\\'", '\\"', "\\\n", "\u2018", "\u2019", "\u201a", "\u201b", "\u201c", "\u201d", "\u201e"):
        if mark in command:
            return mark
    quote, before = "", " "
    for char in command:
        if quote:
            quote = "" if char == quote else quote
        elif char in "\"'":
            quote = char
        elif char in "(){}" or (char == "#" and before in " \t\n;&|"):
            return char
        before = char
    return quote


def _unattended_read(program: str, args: List[str]) -> bool:
    """A program of `UNATTENDED_READS` with no option that writes a file or runs a program."""
    if program == "find":
        return not any(word in ("-delete", "-exec", "-execdir", "-ok", "-okdir", "-fls") or word.startswith("-fprint") for word in args)
    if program == "sort":  # `sort-object` has no option that writes a file
        return not any(word.startswith(("--o", "--co")) or (word[:1] == "-" and word[1:2] != "-" and "o" in word) for word in args)
    if program == "uniq":  # `uniq in out` writes out
        return len([word for word in args if word == "-" or not word.startswith("-")]) <= 1
    if program == "rg":
        return not any(word.startswith(("--pre", "--hostname-bin")) for word in args)
    if program == "date":
        return not any(word.startswith(("-s", "--s")) for word in args)
    if program in ("test", "[", "printf"):
        return "-v" not in args
    return True


def _rooted(word: str, root: str, *files: str) -> bool:
    """Is `word` the full path of one of these files of the root?"""
    return os.path.isabs(word) and os.path.realpath(word) in [os.path.realpath(os.path.join(root, name)) for name in files]


def unattended_line(command: str, root: str, programs: Any) -> str:
    """The first thing of a terminal line that an unattended session does not run, or "". Every command of the line is a harness call (which one: `unattended_refusal`), a read of the list, or a
    program of `programs` (the calls of this line that only read a system). The program is named bare (`./cat` and `.\\sqlcmd` are files anybody can write), nothing is set before it, and no output
    goes into a file."""
    from . import plainread  # it imports this module

    text = plainread.unblocked(command.replace("\r\n", "\n").replace("\r", "\n"))
    if text is None:
        return "{ }"
    found = _unattended_text(text)
    if found:
        return found
    if not plainread._redirects_ok(re.sub(r"([;|])", r" \1 ", text)):  # noqa: SLF001 - `2>&1;` is `2>&1` and the next command
        return ">"
    for words in split_segments(join_lines(text), plain=True):
        head = words[0].replace("\\", "/")
        program = head.lower()[:-4] if head.lower().endswith(".exe") else head.lower()
        args = words[1:]
        # the harness by its name or by the root's full path: a relative `.harness/...` can be a file of another folder
        if program == "harness" or _rooted(head, root, ".harness/bin/harness", ".harness/bin/harness.cmd"):
            continue
        if program in ("python", "python3") and args and _rooted(args[0].replace("\\", "/"), root, ".harness/engine/cli.py"):
            continue
        if "/" not in head and (program in programs or (program in UNATTENDED_READS and _unattended_read(program, args))):
            continue
        return " ".join(words) or "''"  # never "": an empty first word must not end the look
    return ""


def check(command: str, compiled: Any) -> Optional[str]:
    """The text of a refusal when the line runs a harness command that only a person may run, or one the gate cannot read; None when it does not. `compiled.deny` is the deny list of `gate.json`."""
    if not re.search(r"harness|cli|\bpython|\bnode|perl|ruby|xargs", command, re.IGNORECASE):
        return None  # a line that names none of the ways to start it
    made, lost = calls(command)
    if lost:
        return messages.text("gate.harness.unreadable", call=lost)
    for line in made:
        for regex, why in compiled.deny:
            if regex.search(line):
                return messages.text("gate.terminal.denied", why=why, next=personcmds.refused(why, line))
    return None
