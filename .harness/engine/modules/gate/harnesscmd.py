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

from core import messages, personcmds, tasks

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
UNATTENDED = frozenset({("task", "new"), ("task", "status"), ("task", "deliver"), ("task", "propose"), ("connections", "find"), ("skill", "show"), ("skill", "list")})
UNATTENDED_KB = frozenset({"reads", "check", "cicd", "show", "stale", "near", "status"})  # the `kb` commands that only read


def _path(value: str) -> str:
    return value.replace("\\", "/").rstrip("/")


def _own_task(value: str, names: Any, root: str) -> bool:
    """Is `value` one of the run's own tasks: its name, its folder from the root, or the folder's full path?"""
    text = _path(value)
    return any(text in (name, f"{tasks.TASKS_DIR}/{name}") or bool(root) and _rooted(text, root, f"{tasks.TASKS_DIR}/{name}") for name in names)


def _listed(args: List[str]) -> bool:
    """Is the subcommand of this harness call on the list of an unattended session?"""
    head = tuple([word for word in args if word != JSON_FLAG][:2])
    return head in UNATTENDED or (len(head) == 2 and head[0] == "kb" and head[1] in UNATTENDED_KB)


def unattended_call(args: List[str], task: str, held: str, root: str = "", sessions: Any = ()) -> bool:
    """Does an unattended session run this harness call (`args`: the words after `harness`)? The subcommand is on the list; `task new` makes the one of the board's name; `task status` and `task deliver`
    work on one of the run's tasks (with none named, only in a chat that holds a task: else the command takes whatever task is open); a task named with `--from` is one of them too; a `--session-id`
    is the chat's own. Options are read as bash and argparse read them: a backslash is nothing, and a long option may be cut short."""
    words = [word for word in args if word != JSON_FLAG]
    if not _listed(words):
        return False
    names = {name for name in (task, held) if name}
    given: Dict[str, List[str]] = {"--task": [], "--from": [], "--session-id": []}
    for index, word in enumerate(words):
        option, equals, value = word.partition("=")
        option = option.replace("\\", "")
        for full, values in given.items():
            if len(option) > 2 and full.startswith(option):
                after = words[index + 1:index + 2]
                if full == "--from" and not equals and (not after or after[0].startswith("-")):
                    continue  # `--from` may stand alone: this chat's own task
                values.append(value if equals else "".join(after))
    head = tuple(words[:2])
    if head == ("task", "new") and not (len(words) > 2 and words[2] in names):
        return False
    if head in (("task", "status"), ("task", "deliver")) and not (given["--task"] or held):
        return False
    return all(value in sessions for value in given["--session-id"]) and all(_own_task(value, names, root) for value in given["--task"] + given["--from"])  # an empty value is no name: the command would take the one open task


def unattended_refusal(command: str, task: str, held: str, root: str = "", sessions: Any = ()) -> str:
    """The first harness call of the line that an unattended session does not run (`unattended_call`), or "". No look at the text first: a quote inside a word hides it from a search."""
    made, lost = call_words(command)
    if lost:
        return lost
    for args in made:
        if not unattended_call(args, task, held, root, sessions):
            return "harness " + " ".join(word for word in args if word != JSON_FLAG)
    return ""


# What else a terminal line of an unattended session may hold. A session that may run any program can take its own mark away (`perl -e 'unlink ...'`), so the line is a list too, and a narrower one than
# `plainread`: that one spares a model call, this one holds the mark. Not on it, each for what it can run or write: git (the `config` of a folder), sed, awk, gawk, foreach-object, file, tree, mkdir,
# compare (ImageMagick's writes a file). `cd` is judged by where it goes (`CHANGES_FOLDER`).
UNATTENDED_READS = frozenset(
    """popd ls cat head tail grep egrep fgrep rg wc echo printf pwd jq sort uniq cut tr diff cmp od hexdump stat du df which type basename dirname realpath readlink column nl true false test [ sleep
    whoami id uname printenv md5 md5sum shasum sha1sum sha256sum date find get-content gc get-childitem gci dir select-string sls get-item gi test-path get-location gl write-output write-host
    measure-object measure select-object select sort-object format-table ft format-list fl out-string convertfrom-json convertto-json get-date where-object where get-itemproperty gp get-filehash
    get-acl resolve-path rvpa import-csv ipcsv compare-object findstr out-null""".split()
)


# The shell of a terminal tool keeps its folder from one call to the next, and `harness` takes the engine of the folder it is in (bin/harness looks upward): a `cd` goes to the root and nowhere else.
CHANGES_FOLDER = frozenset(("cd", "pushd", "set-location", "sl"))


# The redirects an unattended line may hold, whole: a stream into another (`2>&1`), and output thrown away. Every other one is refused, `> nul` too (on macOS it is a file of that name).
_REDIRECT_FOUND = re.compile(r"((?<![0-9])[0-9]+|&|\*)?(<>|>>|>\||>&|>|<)[ \t]*([^\s;|&<>]*)")  # the look behind keeps a long row of digits from being read once per digit
_DISCARDS = re.compile(r">[ \t]*\$null(?![\w:])", re.IGNORECASE)
_EXPANDS = re.compile(r"\$[\w@*#?$!{(\[\-~=^+]")  # a `$` the shell would expand; a `$` before anything else (`'$.id'` in SQL) is a character


def _quiet_redirects(command: str) -> bool:
    """No redirect but the listed ones, and nothing glued to a redirect but the number of a stream. The reader of the line drops such a number; `"9">x` or `a9<x` is a word to the shell, which would be an
    operand the reading never saw."""
    from . import plainread  # it imports this module

    text = plainread._unquoted(command)  # noqa: SLF001
    for found in _REDIRECT_FOUND.finditer(text):
        stream, how, target = found.group(1) or "", found.group(2), found.group(3)
        if found.start() and text[found.start() - 1] not in " \t\n;|&":
            return False
        if how == "<" and target and stream != "*":  # input
            continue
        if how == ">&" and re.fullmatch(r"[0-9]*", stream) and re.fullmatch(r"[0-9]+", target):
            continue
        if how == ">" and stream in ("", "1", "2") and (target == "/dev/null" or target.lower() == "$null"):
            continue
        return False
    return True


def _expansion(command: str) -> str:
    """"$" when the line holds a variable the shell would expand: outside quotes or in double quotes (`$_` of bash is the last word of the command before, `$@` is nothing: `-de$@lete` is `-delete`)."""
    text, quote = _DISCARDS.sub(">", command), ""
    for index, char in enumerate(text):
        if char == "$" and quote != "'" and (_EXPANDS.match(text, index) or (not quote and text[index + 1:index + 2] in ("'", '"'))):
            return "$"
        if quote:
            quote = "" if char == quote else quote
        elif char in "\"'":
            quote = char
    return ""


def _unattended_text(command: str) -> str:
    """The part of the line that no unattended session runs, or "": whatever makes a shell read the line another way than it is read here. A substitution (quoted or not: `printf` of zsh and `test -v`
    evaluate it), a quote that could be read two ways, a control character (a terminal acts on it), a backslash at the end (the next call is glued on), a `!` of the history; outside quotes a group,
    a block, a here-document, a here-string of PowerShell, its `--%`, and a `#` that could start a comment."""
    for mark in ("$(", "`", "\\'", '\\"', "\\\n", "\u2018", "\u2019", "\u201a", "\u201b", "\u201c", "\u201d", "\u201e"):
        if mark in command:
            return mark
    if any((char < " " and char not in "\t\n") or char == "\x7f" for char in command):
        return "a control character"
    if command.rstrip(" \t\n").endswith("\\"):
        return "\\"
    quote, before = "", " "
    for index, char in enumerate(command):
        if char == "!" and quote != "'" and command[index + 1:index + 2] not in ("", " ", "\t", "\n", "=", '"'):
            return char
        if quote:
            quote = "" if char == quote else quote
        elif char in "\"'":
            if before == "@":
                return "@" + char
            quote = char
        elif char == "\\" and command[index + 1:index + 2] in (";", "|", "&", "<", ">"):
            return command[index:index + 2]  # a character of the word to the shell, a separator or a redirect to the reader: `find . \;x -delete`
        elif char in "(){}" or (char == "#" and not (before.isalnum() or before == "_")):
            return char
        elif char == "<" and before == "<":
            return "<<"
        elif char == "-" and command.startswith("--%", index):
            return "--%"
        before = char
    return quote


def _operands(args: List[str]) -> List[str]:
    """The words a program without GNU's reordering reads as files: from the first one that is no option on, every word (BSD `uniq in -x` writes `-x`), and every word after `--`."""
    for index, word in enumerate(args):
        if word == "--":
            return args[index + 1:]
        if word == "-" or not word.startswith("-"):
            return args[index:]
    return []


def _unattended_read(program: str, args: List[str]) -> bool:
    """A program of `UNATTENDED_READS` with no option that writes a file or runs a program."""
    args = [word.replace("\\", "") for word in args]  # bash reads `\-delete` as `-delete`
    if program == "find":
        return not any(word in ("-delete", "-exec", "-execdir", "-ok", "-okdir", "-fls") or word.startswith("-fprint") for word in args)
    if program == "sort":  # -o writes a file and -T takes a folder for its own; `sort.exe` of Windows has /O and /T. `sort-object` has no option that writes a file
        return not any(word.startswith(("--o", "--co", "--t")) or (word[:1] == "-" and word[1:2] != "-" and re.search("[oOT]", word)) or word.lower().startswith(("/o", "/t")) for word in args)
    if program == "uniq":  # `uniq in out` writes out, and a pattern may be two files
        operands = _operands(args)
        return len(operands) <= 1 and not any(mark in word for word in operands for mark in "*?[")
    if program == "rg":
        return not any(word.startswith(("--pre", "--hostname-bin")) for word in args)
    if program == "date":  # `-s` sets the clock, also behind the flags that take no value (`-us`)
        return not any(re.match(r"-[uRjn]*s|--s", word) for word in args)
    if program == "jq":  # `env` and `$ENV` print every variable, the password of a connection too; a filter in a file is not seen
        return not any(word.startswith(("-f", "--from-file")) or re.search(r"(?<![\w.])env\b|\$ENV", word) for word in args)
    if program in ("test", "[", "printf"):
        return not any(word.startswith("-v") for word in args)  # `printf -vNAME` sets a variable too
    return True


# What the program of a system may be given in an unattended run, each option as its own word: (the flags, the options whose value is the next word, those of them that take a number). A list, so a
# grouped spelling (`-Wo file`) is not read for what it might hold. A program with no list here does not run.
UNATTENDED_OPTIONS = {"sqlcmd": (frozenset("-b -C -E -I -W -X".split()), frozenset("-S -d -Q -s".split()), frozenset("-h -l -t -w -y -Y".split()))}


def _listed_options(program: str, args: List[str]) -> bool:
    if program not in UNATTENDED_OPTIONS:
        return False
    flags, texts, numbers = UNATTENDED_OPTIONS[program]
    words = iter(args)
    for word in words:
        if word in flags:
            continue
        value = next(words, None)
        if value is None or not (word in texts and not value.startswith("-") or word in numbers and re.fullmatch(r"-?[0-9]+", value)):
            return False
    return True


def _rooted(word: str, root: str, *files: str) -> bool:
    """Is `word` the full path of one of these files of the root?"""
    return os.path.isabs(word) and os.path.normcase(os.path.realpath(word)) in [os.path.normcase(os.path.realpath(os.path.join(root, name))) for name in files]


def unattended_line(command: str, root: str, programs: Any, harness: Any = _listed) -> str:
    """The first thing of a terminal line that an unattended session does not run, or "". Every command of the line is a harness call that `harness` takes (asked with the words this reading found, so the
    two readers of a line cannot differ: the gate gives `unattended_call`), a `cd` to the root, a read of the list, or a
    program of `programs` (the calls of this line that only read a system). The program is named bare (`./cat` and `.\\sqlcmd` are files anybody can write), nothing is set before it, and no output
    goes into a file."""
    text = command.replace("\r\n", "\n").replace("\r", "\n")  # no script block is taken out first: a pattern that does not follow the quotes can take out code (`echo 'where{$_.a -eq '; touch x; echo '}'`)
    found = _unattended_text(text) or _expansion(text)
    if found:
        return found
    if not _quiet_redirects(text):
        return ">"
    for words in split_segments(join_lines(text), plain=True):
        head = words[0].replace("\\", "/")
        program = head.lower()[:-4] if head.lower().endswith(".exe") else head.lower()
        args = words[1:]
        # the harness by its name or by the root's full path: a relative `.harness/...` can be a file of another folder
        own: Optional[List[str]] = None
        if program == "harness" or _rooted(head, root, ".harness/bin/harness", ".harness/bin/harness.cmd"):
            own = args
        elif program in ("python", "python3") and args and _rooted(args[0].replace("\\", "/"), root, ".harness/engine/cli.py"):
            own = args[1:]
        if own is not None:
            if harness(own):
                continue
            return " ".join(words)
        if "/" not in head and program in CHANGES_FOLDER:
            if len(args) == 1 and _rooted(args[0], root, "."):
                continue
            return " ".join(words)
        if "/" not in head and (program in programs and _listed_options(program, args) or program in UNATTENDED_READS and _unattended_read(program, args)):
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
