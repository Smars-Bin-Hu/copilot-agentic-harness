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

from core import messages, once, personcmds, tasks

from . import external, listrules, shellwords
from .gitcmd import _name, join_lines, split_segments

_CODE_RUNS = re.compile(r"subprocess|os\.system|popen|\bexec|spawn|\bsystem\s*\(|check_output|check_call|runpy|cli\.main|import cli\b|from cli\b|require\(['\"]child_process|`", re.IGNORECASE)
_CODE_NAMES = re.compile(r"\bharness\b|\bcli\.py\b|\bcli\.main\b|\bimport cli\b|\bfrom cli\b", re.IGNORECASE)
JSON_FLAG = "--json"  # the one option the command line takes anywhere (cli.py)


def _texts(command: str) -> List[str]:
    """The line, the command strings a shell is given inside it, and the bodies of here-documents. A line with a PowerShell escape in it (`` harness task cl`ose ``) is also read with the escape taken away: that is the command
    PowerShell runs (1.7.38, C13 FR3), and one with a backslash in it as a POSIX shell reads it (`harness task cl\\ose`, `shellwords.posix`). A here-document that is only data (`cat > TASK.md <<'EOF'` with `harness task new x` in its prose) is no text of the line: the shell runs none of it (`listrules._without_data`)."""
    command = listrules._without_data(command)  # noqa: SLF001
    lines = [command] + shellwords.dialects(command)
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
    """`calls`, each call as its words (after `harness`), so a value with a space stays one word. The gate asks this several times of one line (`check`, `runs_wait`, `new_task_in`, the two job checks): the line is read
    once in a judgment (`core/once.py`), and no caller changes what it gets. No caller looks for a word in the text of the line first: a quote inside a word (`h""arness`, `w''ait`) is a text no such look finds."""
    return once.value(("harness-calls", command), lambda: _call_words(command))


def _call_words(command: str) -> Tuple[List[List[str]], str]:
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
    readings = 1 + len(shellwords.posix(listrules._without_data(command)))  # noqa: SLF001 - a backslash in the line (`harness task note "a\nb"`) makes a text more: the line as a POSIX shell could read it. Each must be the same calls, and there is no other text
    if unreadable or not found or runs_wait(command) or len(_texts(command)) != readings:
        return False
    segments = [tokens for tokens in split_segments(join_lines(command), plain=True) if external._setting_words(tokens)]
    return len(segments) * readings == len(found)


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
    words, _unreadable = call_words(command)
    for args in words:
        positional = [item for item in args if not item.startswith("-")]
        if [item.lower() for item in positional[:2]] != ["job", "watch"]:
            continue
        for index, word in enumerate(args):
            value = args[index + 1] if word == "--probe" and index + 1 < len(args) else word[len("--probe="):] if word.startswith("--probe=") else None
            if value is None:
                continue
            from core import watches  # loaded here: only a probe needs it

            ok, system, _env, why = watches.judge(root, value, folder)
            if not ok and why in ("job.not_read", "job.not_allowed"):
                return {"key": why, "system": system or "-"}
    return None


def new_task_in(command: str) -> Optional[str]:
    """1.9.13: the name of the task a line makes with `harness task new <name>` or `harness task fork <name>`, or None. A chat that works on an open task makes no second one there (the gate asks only then): the chat would move to the
    new task and leave the first one without its chat. The way is `harness task propose`: the person starts the new task in a chat of its own with one click."""
    found, _lost = call_words(command)
    for args in found:
        positional = [item for item in args if not item.startswith("-")]
        if len(positional) >= 2 and positional[0].lower() == "task" and positional[1].lower() in ("new", "fork"):
            return positional[2] if len(positional) > 2 else ""
    return None


def runs_wait(command: str) -> bool:
    """1.9.4 (D4): does the line run `harness wait ...` (the program spelled any way `call_words` reads, in bash or pwsh)? Only `wait`; the other harness commands are not asked about here."""
    found, _lost = call_words(command)
    for args in found:
        positional = [item for item in args if not item.startswith("-")]
        if positional and positional[0].lower() == "wait":
            return True
    return False


# What an unattended session (core.unattended) may run of the harness: a list, no cleverness. Everything else is refused. The gate asks here about each harness call of the line.
UNATTENDED = frozenset({("task", "new"), ("task", "status"), ("task", "deliver"), ("task", "propose"), ("connections", "find"), ("skill", "show"), ("skill", "list")})
UNATTENDED_KB = frozenset({"reads", "check", "cicd", "show", "stale", "near", "status"})  # the `kb` commands that only read
# The options of each of those, by their full spelling. Nobody judges a path in the words of a harness call, so no option that names a file or a folder is here (`--path`, `--summary-file`).
UNATTENDED_OPTIONS = {
    ("task", "new"): "--kind --tier --domain --surface --session-id", ("task", "status"): "--task", ("task", "deliver"): "--task --summary --skipped --todo-open",
    ("task", "propose"): "--kind --text --why --from --surface --session-id", ("connections", "find"): "--session-id", ("skill", "show"): "", ("skill", "list"): "--domain --task --owner",
    ("kb", "reads"): "--days --task", ("kb", "check"): "--domain", ("kb", "cicd"): "--step --stage", ("kb", "show"): "--domain", ("kb", "stale"): "--domain --diff", ("kb", "near"): "--depth --up --down",
    ("kb", "status"): "--quick",
}


def _path(value: str) -> str:
    return value.replace("\\", "/").rstrip("/")


def rooted(word: str, root: str, *files: str) -> bool:
    """Is `word` the full path of one of these files of the root? Not with a component made of dots and spaces only, `.` apart: a shell (and Windows) takes `..` away from the text of a path before it
    follows a link, `realpath` after, so the two would name different places. Not a path of another computer (`//host/share`) either: the file system is not asked about it."""
    text = word.replace("\\", "/")
    if text.startswith("//") or any(part not in ("", ".") and not part.rstrip(" .") for part in text.split("/")):
        return False
    return os.path.isabs(word) and os.path.normcase(os.path.realpath(word)) in [os.path.normcase(os.path.realpath(os.path.join(root, name))) for name in files]


def _own_task(value: str, names: Any, root: str) -> bool:
    """Is `value` one of the run's own tasks: its name, its folder from the root, or the folder's full path?"""
    text = _path(value)
    return any(text in (name, f"{tasks.TASKS_DIR}/{name}") or bool(root) and rooted(text, root, f"{tasks.TASKS_DIR}/{name}") for name in names)


def _listed(args: List[str]) -> bool:
    """Is the subcommand of this harness call on the list of an unattended session?"""
    head = tuple([word for word in args if word != JSON_FLAG][:2])
    return head in UNATTENDED or (len(head) == 2 and head[0] == "kb" and head[1] in UNATTENDED_KB)


def _options(words: List[str]) -> List[str]:
    return ["--help", "-h", *UNATTENDED_OPTIONS[tuple(words[:2])].split()]


def _option(word: str) -> str:
    """The option this word is to argparse, "" when it is a value."""
    option = word.partition("=")[0]
    return option if option.startswith("-") and " " not in option else ""


def extra_option(args: List[str]) -> Tuple[str, str, str]:
    """(the first option a call of the list does not have here, the command, the options it has): what the reason of a refusal names, so that the call can be sent again right. All empty: that is not what is wrong."""
    words = [word for word in args if word != JSON_FLAG]
    wrong = next((_option(word) for word in words if _option(word) and _option(word) not in _options(words)), "") if _listed(words) else ""
    return (wrong, " ".join(words[:2]), " ".join(_options(words)[2:])) if wrong else ("", "", "")


def nameless(args: List[str]) -> bool:
    """A `task new` whose name does not stand where the command takes it: left out, or written behind an option (`--name x`)."""
    words = [word for word in args if word != JSON_FLAG]
    return words[:2] == ["task", "new"] and (len(words) < 3 or words[2].startswith("-"))


def unattended_call(args: List[str], task: str, held: str, root: str = "", sessions: Any = ()) -> bool:
    """Does an unattended session run this harness call (`args`: the words after `harness`)? The subcommand is on the list, and so is every option of it; `task new` makes the one of the board's name; `task status` and `task deliver`
    work on one of the run's tasks (with none named, only in a chat that holds a task: else the command takes whatever task is open); a task named with `--from` is one of them too; a `--session-id`
    is the chat's own. A word that begins with `-` is an option of `UNATTENDED_OPTIONS` as written there (argparse would take one cut short), or holds a space before any `=` and is a value to argparse."""
    words = [word for word in args if word != JSON_FLAG]
    if not _listed(words):
        return False
    names = {name for name in (task, held) if name}
    if extra_option(words)[0]:
        return False
    given: Dict[str, List[str]] = {"--task": [], "--from": [], "--session-id": []}
    for index, word in enumerate(words):
        option, (_, equals, value) = _option(word), word.partition("=")
        if option in given:
            after = words[index + 1:index + 2]
            if option == "--from" and not equals and (not after or after[0].startswith("-")):
                continue  # `--from` may stand alone: this chat's own task
            given[option].append(value if equals else "".join(after))
    head = tuple(words[:2])
    if head == ("task", "new") and not (len(words) > 2 and words[2] in names):
        return False
    if head in (("task", "status"), ("task", "deliver")) and not (given["--task"] or held):
        return False
    return all(value in sessions for value in given["--session-id"]) and all(_own_task(value, names, root) for value in given["--task"] + given["--from"])  # an empty value is no name: the command would take the one open task


def check(command: str, compiled: Any) -> Optional[str]:
    """The text of a refusal when the line runs a harness command that only a person may run, or one the gate cannot read; None when it does not. `compiled.deny` is the deny list of `gate.json`."""
    made, lost = calls(command)
    if lost:
        return messages.text("gate.harness.unreadable", call=lost)
    for line in made:
        for regex, why in compiled.deny:
            if regex.search(line):
                return messages.text("gate.terminal.denied", why=why, next=personcmds.refused(why, line))
    return None
