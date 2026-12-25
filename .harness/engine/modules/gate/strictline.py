"""A terminal line of an unattended session (`core.unattended`), read strictly; its path rule is that of the read and search tools too (`path_refusal`).

The line passes only when every character, every word and every command of it is on a list in this file. Nothing is looked for and taken out: what is not named here is refused. The reading is
this module's own (one pass, no other reader of the engine). It is narrow enough that bash, zsh, fish, Windows PowerShell 5.1 and PowerShell 7 each read a line that passes as the same commands
with the same words, or fail on the line. `cmd.exe` is not one of them (a single quote is no quote there): a terminal that runs it is outside what an unattended run supports.

  a character   printable ASCII, and inside quotes a line feed. No tab: a terminal that is typed into completes a name on it. Nothing beyond ASCII: bash that is typed into, in a locale that is
                not UTF-8, takes such a byte as an editing key (measured on bash 3.2: the words of an earlier line were put into this one)
  a word        one of three, never two glued together and never an empty quote:
                bare: letters, digits and `_ . / : = + -`, not `=` first (zsh puts the path of a program there). `posix`: a comma between two letters or digits (PowerShell makes two words of it).
                Not `posix`: a backslash inside a path (bash takes it away: the word stays a plain one, its first character the same); no `.` in a word that begins with `-` and a letter
                (PowerShell takes that word for a parameter and cuts it in two at the dot: `-a.b` is `-a` and `.b`, measured on PowerShell 7.7)
                in single quotes: no backslash before a backslash or at the end (fish reads `\\'` as a quote that goes on). Not `posix`: no `"` (Windows PowerShell 5.1 does not escape it
                when it hands the words to a program: the program would read other words than these)
                in double quotes: no `"`, no backtick, no backslash; `$` only before `.` or at the end; `!` only before `=` or a space (the history of a shell that is typed into)
  between       `;`, `&&`, `|`, each with a command on both sides. A line feed outside quotes is refused. After a `|`: no command of `FED` (PowerShell gives it what comes down the pipe as
                its path: `echo '~' | Get-ChildItem` lists the home folder), not `posix` none of `ALSO` either, and no `Select-String` once a `Get-ChildItem` without `-Name` stands before
                it in that pipe (it is handed files, not text, and reads each one, also through a link that points out); all measured on PowerShell 7.7
  a redirect    a whole word of `REDIRECTS`, after the words of its command
  a command     its first word is bare and names the harness, a `cd` to the root or to the folder of the task (a full path of either, or of the harness, holds no `..`: the shell takes it out of the
                text before it follows a link; and no backslash when it is bare: bash drops it; not `posix` a `cd` holds no `*`, `?`, `[` or `]` either), the program of a system this line only reads (`SYSTEMS`), or a read (`READS`, `SAYS`); every option is on the list
                of that program, each as its own word
  a path        of a read: written with what a bare word is written with, a comma, a backslash and a space, nothing else (to a cmdlet of PowerShell a `~` in front is the home folder, inside quotes too, and
                `*`, `?`, `[` are a pattern of names, which a link that points out can be one of; measured on PowerShell 7.7);
                no `..`; a colon only after a drive letter (`env:NAME` is a variable to PowerShell); one that is written in full is inside the root or the folder of temporary files,
                and so is a relative one read from the root and from the folder of the task, or, for a file tool, from the folder of the call and the folders it names (a link that points out; no read
                of a line follows the links it meets on the way down: `grep -R` is not listed, and neither is `-Recurse` or `-Depth` of `Get-ChildItem`, which with `-Name` goes down through a
                link, measured on PowerShell 7.7; to PowerShell `ls` is that cmdlet, its `-R`, `-r`, `-S` are `-Recurse` and its `-d` is `-Depth`; a link that only a mark of a pattern of a file
                tool would match is not found)
                (a path of another computer, `//host/share`, is a call to that computer: its name alone can carry data out; on Windows it is refused before the file system is asked about it).
                Not `posix`: no component that is the name of a device (`CON`, `NUL`, `COM1`..., whatever follows its first dot), and none that ends with a dot or a space (Windows
                drops them: the name it opens is another one)
  input         nothing waits for typing: a program that reads its input when it is given no file (`cat`, `head`, `tail`, `wc`, `grep`) is given one, or stands after a `|`, and `-` stands only
                there; a cmdlet is given what PowerShell would else ask for (`Get-Content`, `Test-Path`, `Select-String`: a path, the last also what to look for; `Write-Output`, not `posix`
                `echo`: words); no word begins with `+` (`tail +0f` follows the file for ever); what is read is a file or a folder; `grep -r` is given its folder, also after a `|` (with none it
                searches the working folder, not the pipe), and goes down no folder that holds anything else (a named pipe waits for a writer)
  second path   to `Get-ChildItem`, and not `posix` to `ls`, one of two paths is `-Filter`, which PowerShell reads from the other. Which of them is not told by their order (`-File a b` lists `b`
                with the filter `a`: measured on PowerShell 7.7), so with two, every word that is no option names no folder, as the value of `-Filter` does
  the harness   and the program of a system are programs of their own, so on Windows the shell hands them one text. A word in single quotes holds no `"`, whatever `posix` is.
                A word of a harness call holds none of `& | < > ^ %` and no line feed: `harness` is a batch file there, and `cmd.exe` reads its words once more
"""

from __future__ import annotations

import os
import re
import stat
import tempfile
from typing import Any, Callable, Dict, List, Optional, Tuple

from .harnesscmd import rooted

Word = Tuple[str, str]  # (kind, text): "b" bare, "s" in single quotes, "d" in double quotes, "r" a redirect; ("r", "|") as the last word of a command: its output goes to the next one

LIMIT = 8000  # characters of a line that is read; a longer one is refused (the longest of 1,987 real lines: 2,595)
_ALNUM = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")
_BARE = _ALNUM | frozenset("_./:=+-")
_PATH = _ALNUM | frozenset("_.-")
_PLAIN = _BARE | frozenset(",\\ ")  # what the path of a read is written with in a terminal line
_NAMES = _PATH | frozenset("*? ")  # what a pattern of names is written with: nothing that names a folder
_CUT = re.compile(r"-[A-Za-z_]")  # how a bare word begins that PowerShell takes for a parameter
_ENDS = ("", " ", ";", "|", "&")  # what may follow a word
REDIRECTS = {True: ("2>/dev/null", ">/dev/null", "2>&1"), False: ("2>$null", ">$null", "2>&1")}  # by `posix`: the null device of the other family is a file name here


def _quoted(text: str, quote: str, posix: bool) -> str:
    """The first character of a quoted text that is on no list, or ""."""
    for index, char in enumerate(text):
        after = text[index + 1:index + 2]
        if char == "\n":
            continue
        if not " " <= char <= "~":
            return char
        if quote == "'" and (char == "\\" and after in ("", "\\") or char == '"' and not posix):
            return char
        if quote == '"' and (char in "`\\" or (char == "$" and after not in (".", "")) or (char == "!" and after not in ("=", " "))):
            return char
    return ""


def words(command: str, posix: bool = True) -> Tuple[Optional[List[List[Word]]], Tuple[str, str]]:
    """(the commands of the line, each a list of words, ("", "")), or (None, (why, what)) for a line that is not on the lists. `why`: char, quote, glue, between, redirect, long."""
    if len(command) > LIMIT:
        return None, ("long", "")
    command = command.strip(" \n" if posix else " \r\n")  # a carriage return ends a line of PowerShell; to bash it is one more character of the last word, and inside a line it is no character of the lists
    found: List[List[Word]] = [[]]
    index, size = 0, len(command)
    while index < size:
        char = command[index]
        if char == " ":
            index += 1
            continue
        if char in "'\"":
            end = command.find(char, index + 1)
            if end < 0:
                return None, ("quote", char)
            text = command[index + 1:end]
            bad = _quoted(text, char, posix)
            if not text or bad:
                return None, ("char", bad) if bad else ("quote", char)
            if command[end + 1:end + 2] not in _ENDS:
                return None, ("glue", command[end + 1])
            found[-1].append(("s" if char == "'" else "d", text))
            index = end + 1
            continue
        if char == ";" or char == "|" or command.startswith("&&", index):
            width = 2 if char == "&" else 1
            if not found[-1] or command[index + width:index + width + 1] in (";", "|", "&"):
                return None, ("between", command[index:index + width + 1])
            if char == "|":
                found[-1].append(("r", "|"))
            found.append([])
            index += width
            continue
        mark = next((one for one in REDIRECTS[posix] if command.startswith(one, index) and command[index + len(one):index + len(one) + 1] in _ENDS), "")
        if mark:
            found[-1].append(("r", mark))
            index += len(mark)
            continue
        start = index
        while index < size:
            char, before, after = command[index], command[index - 1] if index > start else "", command[index + 1:index + 2]
            if char in _BARE:
                index += 1
            elif char == "," and posix and before in _ALNUM and after in _ALNUM and before and after:
                index += 1
            elif char == "\\" and not posix and (before in _PATH or before == ":") and before and after in _PATH and after:
                index += 1
            else:
                break
        if index == start or command[index:index + 1] not in _ENDS:
            return None, ("glue" if command[index] in "'\"" else "char", command[index])
        if command[start] == "=":
            return None, ("char", "=")
        if not posix and _CUT.match(command, start) and "." in command[start:index]:
            return None, ("char", ".")
        found[-1].append(("b", command[start:index]))
    if not found[-1]:
        return None, ("between", "")
    for one in found:
        marks = [kind == "r" for kind, _text in one]
        if marks[0] or sorted(marks) != marks:  # a redirect stands after the words of its command
            return None, ("redirect", "")
    return found, ("", "")


# What a program may be given. The kinds of a value: "n" a number, "t" a text that does not begin with `-`, "p" a path (a text; a colon only after a drive letter: `env:NAME` is a variable to
# PowerShell), "q" the text of a query (a `$` only before `.` or at its end: sqlcmd puts a variable of the environment where `$(NAME)` stands), "f" a pattern of names (no `/`, `\\`, `:` and
# no `..`: to PowerShell 7.7 the value of `-Filter` may hold a folder, and `-Filter '../*'` lists the one above, measured), "" no value.
#   letters   the flags of one letter, alone or grouped (`-la`)
#   valued    an option by its exact spelling, with the kind of its value: the next word
#   glued     those of `valued` whose number may follow at once (`-A3`)
#   digits    `-20`
#   named     an option by its full name, whatever the case (a parameter of PowerShell)
#   operands  the kind of a word that is no option, or None when the program takes none
#   pattern   the option that names what to look for; without it the first operand is that, and no path
#   once      no option twice
#   needs     the program waits for typing when it is given nothing to work on: it is given a file (a program that takes a pattern also the pattern), or what comes down a pipe
#   down      the flags with which it opens every file below a folder
#   filtered  with two paths, PowerShell takes one for `-Filter`: each word that is no option is then a pattern of names besides being a path
#   ordered   every option stands before the first word that is none: such a program may stop reading options there and take the rest for files (`grep x a -e /etc/hosts` reads that file
#             when `POSIXLY_CORRECT` is set, measured on macOS; `cat` and `ls` of macOS always do)
# An option that is on none of these is refused; nothing is cut short and nothing is guessed.
class Spec:
    def __init__(self, letters: str = "", valued: Optional[Dict[str, str]] = None, glued: Any = (), digits: bool = False, named: Optional[Dict[str, str]] = None, operands: Optional[str] = None, pattern: Any = (), once: bool = False, ordered: bool = False, needs: bool = False, down: str = "", filtered: bool = False) -> None:
        self.letters, self.valued, self.glued, self.digits, self.named, self.operands, self.pattern, self.once, self.ordered = frozenset(letters), dict(valued or {}), frozenset(glued), digits, dict(named or {}), operands, tuple(pattern), once, ordered
        self.needs, self.down, self.filtered = needs, frozenset(down), filtered


_CONTENT = {"-path": "p", "-literalpath": "p", "-totalcount": "n", "-head": "n", "-first": "n", "-tail": "n", "-raw": "", "-encoding": "t"}
_ITEMS = {"-path": "p", "-literalpath": "p", "-filter": "f", "-force": "", "-name": "", "-file": "", "-directory": ""}  # no `-Recurse` and no `-Depth`, which is one
_FIRST = {"-first": "n", "-last": "n", "-skip": "n"}
_LINES = Spec(valued={"-n": "n", "-c": "n"}, glued=("-n", "-c"), digits=True, operands="p", ordered=True, needs=True)
READS: Dict[str, Spec] = {
    "cat": Spec(letters="n", operands="p", ordered=True, needs=True),
    "ls": Spec(letters="laARdh1trSFp", operands="p", ordered=True),
    "head": _LINES,
    "tail": _LINES,
    "grep": Spec(letters="cniErlhvoFHIwxsq", valued={"-A": "n", "-B": "n", "-C": "n", "-m": "n", "-e": "t", "--include": "t", "--exclude": "t", "--exclude-dir": "t"}, glued=("-A", "-B", "-C", "-m"), operands="p", pattern=("-e",), ordered=True, needs=True, down="r"),
    "wc": Spec(letters="lcwm", operands="p", ordered=True, needs=True),
    "find": Spec(
        valued={"-type": "t", "-name": "t", "-iname": "t", "-path": "t", "-ipath": "t", "-maxdepth": "n", "-mindepth": "n", "-mtime": "n", "-newer": "p", "-size": "t", "-not": "", "-o": "", "-a": "", "-prune": "", "-print": "", "-empty": ""},
        operands="p",
    ),
    "pwd": Spec(),
    "get-content": Spec(named=_CONTENT, operands="p", needs=True),
    "get-childitem": Spec(named=_ITEMS, operands="p", filtered=True),
    "select-string": Spec(named={"-path": "p", "-literalpath": "p", "-pattern": "t", "-simplematch": "", "-casesensitive": "", "-notmatch": "", "-list": "", "-allmatches": "", "-context": "n"}, operands="p", pattern=("-pattern",), needs=True),
    "select-object": Spec(named=_FIRST),
    "measure-object": Spec(named={"-line": "", "-word": "", "-character": ""}),
    "test-path": Spec(named={"-path": "p", "-literalpath": "p"}, operands="p", needs=True),
    "get-location": Spec(),
    "out-null": Spec(),
}
# Not `posix`, in place of the one of `READS`: to PowerShell these two names are cmdlets with parameters (`ls` without the letters that are `-Recurse` and `-Depth` there, and without
# a digit: `-1` is no parameter to PowerShell but a value, the path it lists). `posix` they are
# the real programs, which take a parameter for a row of flags and its value for one more path: `ls -Filter ..` lists the folder above (measured on macOS).
WINDOWS: Dict[str, Spec] = {"cat": Spec(letters="n", named=_CONTENT, operands="p", ordered=True, needs=True), "ls": Spec(letters="laAhtFp", named=_ITEMS, operands="p", ordered=True, filtered=True)}
SAYS = frozenset(("echo", "write-output"))  # any words; a bare one that begins with `-` is a row of `-` and `=` (`echo ---`); not `posix`: not `--` (PowerShell takes the first one away)
CASED = frozenset(("cat", "ls", "head", "tail", "grep", "wc", "find", "pwd", "echo", "cd"))  # named as written here; every other name of this file whatever the case, as PowerShell takes it
GOES = frozenset(("cd", "set-location"))
FED = frozenset(("get-content", "get-childitem", "test-path", "set-location"))  # none of these after a `|`: PowerShell gives them what comes down the pipe as their path (whatever the reading: only it runs these names)
ALSO = frozenset(("cat", "ls", "cd"))  # not `posix`: the names PowerShell of Windows has for the same cmdlets; on a POSIX system they are the programs, which read text from a pipe or nothing
# The program of a system: each option by its exact spelling, as its own word, once. No operand. `-X` is not here: sqlcmd of this Mac (the Go one) then takes no query and waits for typing.
SYSTEMS: Dict[str, Spec] = {
    "sqlcmd": Spec(valued={**{name: "" for name in "-b -C -E -I -W".split()}, **{name: "q" for name in "-S -d -Q -s".split()}, **{name: "n" for name in "-h -l -t -w -y -Y".split()}}, once=True),
}
_NUMBER = re.compile(r"[+-]?[0-9]+")
_DRIVE = re.compile(r"[A-Za-z]:[\\/][^:]*")
_DEVICES = frozenset(("con", "conin$", "conout$", "prn", "aux", "nul", *(f"{port}{number}" for port in ("com", "lpt") for number in "0123456789\u00b9\u00b2\u00b3")))  # Windows takes these names for a device, in any folder and with any ending
_AGAIN = frozenset("&|<>^%\n")  # what `cmd.exe` reads once more in the words of a batch file


def _folders(root: str) -> List[str]:
    """Where a path that is written in full may point: the root and the folder of temporary files, each real and in the case of this computer."""
    return [os.path.normcase(os.path.realpath(one)) for one in (root, tempfile.gettempdir())]


def _full(word: Word, root: str, *files: str) -> bool:
    """`rooted`, for a word of the line. A bare one holds no backslash: bash (Git Bash on Windows) drops it, and what is left names another file, which the run may have written itself."""
    kind, text = word
    return kind != "r" and not (kind == "b" and "\\" in text) and rooted(text, root, *files)


def _inside(path: str, folders: Any) -> bool:
    """Is it, through every link, in one of these folders, and, when it is there, a file or a folder? A read of a named pipe waits for a writer."""
    real = os.path.normcase(os.path.realpath(path))
    if not any(real == one or real.startswith(one.rstrip(os.sep) + os.sep) for one in folders):
        return False
    try:
        mode = os.stat(real).st_mode
    except (OSError, ValueError):
        return True  # nothing is there: the program says so and ends
    return stat.S_ISREG(mode) or stat.S_ISDIR(mode)


def _holds_a_pipe(top: str) -> bool:
    """Is there, below this folder, anything that is no file, folder or link? `grep -r` of macOS opens a named pipe it meets and waits; it follows no link it meets. Windows keeps none in a folder."""
    folders = [] if os.name == "nt" else [top]
    while folders:
        try:
            with os.scandir(folders.pop()) as entries:
                for entry in entries:
                    if entry.is_dir(follow_symlinks=False):
                        folders.append(entry.path)
                    elif not (entry.is_file(follow_symlinks=False) or entry.is_symlink()):
                        return True
        except OSError:
            continue  # a file, or a folder the program cannot open either
    return False


def _path(text: str, folders: Any, posix: bool, bases: Any = (), plain: bool = True) -> bool:
    """May a read be given this path? `bases`: the folders a relative one is read from; from each of them it must end inside, also through a link. `plain`: it is a word of a terminal
    line (a file tool takes a pattern of paths: `core.unattended.plain_pattern` is the list of what that is written with). Not `posix`: a backslash is a separator to PowerShell, and bash
    drops it from a bare word (a dot, a backslash and a dot are the folder above to Git Bash); which of the two reads the line is not known here, so the path is inside both ways."""
    if not posix and "\\" in text:
        flat = text.replace("\\", "")
        if not _path(flat[2:] if re.match(r"[A-Za-z]:", flat) else flat, folders, posix, bases, plain):  # `C:\a\b` is `C:ab` to bash: the name `ab` in the folder it stands in
            return False
    parts = text.replace("\\", "/").split("/")
    if ".." in parts or (plain and not _PLAIN.issuperset(text)):
        return False
    if not posix and any(part.split(".")[0].rstrip(" ").lower() in _DEVICES or (part != "." and part[-1:] in (".", " ")) for part in parts):
        return False
    drive = bool(_DRIVE.fullmatch(text))
    if ":" in text and (posix or not drive):
        return False
    if drive or text[:1] in ("/", "\\"):
        if not posix and text.replace("\\", "/").startswith("//") and not any(one.startswith(os.sep * 2) for one in folders):
            return False  # asking Windows for the real path of `//host/share` is already the call to that computer
        return _inside(text, folders)
    return all(_inside(os.path.join(base, text), folders) for base in bases)


def path_refusal(text: str, root: str, posix: Optional[bool] = None, cwd: str = "", under: Any = ()) -> str:
    """"" when a read of an unattended session may be given this path (or pattern of paths), else "path". `under`: the folders the same call names; a relative path is read from each of them too."""
    bases = [base for base in (root, cwd) if base]
    bases += [os.path.join(base, folder) for base in bases for folder in under]
    return "" if _path(text, _folders(root), os.name != "nt" if posix is None else posix, bases, plain=False) else "path"


def _value(kind: str, word: Optional[Word], folders: Any, posix: bool, bases: Any = ()) -> bool:
    if word is None or word[0] == "r":
        return False
    text = word[1]
    if kind == "n":
        return bool(_NUMBER.fullmatch(text))
    if text.startswith("-"):
        return False  # a value that looks like an option: which of the two it is depends on the program
    if kind == "q":
        return not re.search(r"\$(?!\.|$)", text)
    if kind == "f":
        return _NAMES.issuperset(text) and ".." not in text
    return kind != "p" or _path(text, folders, posix, bases)


def options(spec: Spec, args: List[Word], folders: Any = (), posix: bool = True, bases: Any = (), fed: bool = False) -> Tuple[str, str]:
    """("", ""), or why the program is not given these words and the first word that it is not given: ("option", word), ("path", word) for a path a read may not be given, ("second", word) for a
    path too many, or ("input", word) when it would wait for typing. `fed`: it stands after a `|`."""
    paths: List[str] = []  # every path it is given, to open or to list
    bare: List[str] = []  # those of them that are no option's value
    deep = False  # every file below a folder it is given is opened
    typed = False  # `-` with nothing before it: what is typed
    seen: set = set()
    begun = False  # a word that is no option has been read
    named = {text.lower() if text.lower() in spec.named else text for kind, text in args if kind == "b"}  # a flag is told apart by its case (`grep -E` is not `-e`), a parameter of PowerShell is not
    first = bool(spec.pattern) and not any(name in named for name in spec.pattern)  # the first operand is what to look for
    rest = iter(args)
    for kind, text in rest:
        if kind == "r":
            continue
        if not text.startswith("-") or text == "-":
            if spec.operands is None:
                return "option", text
            begun = True
            if first:
                first = False
            elif text == "-" and spec.needs:
                typed = typed or not fed
            elif spec.operands == "p":
                if text.startswith("+"):
                    return "option", text  # `tail` reads `+N[f]` as an option: from line N, and follow
                if not _path(text, folders, posix, bases):
                    return "path", text
                paths.append(text)
                bare.append(text)
            continue
        if kind != "b" or (begun and spec.ordered):
            return "option", text  # a quoted word that begins with `-`: the program would take it as an option, and the reading here must not differ; so may one after the other words
        need = spec.valued.get(text, spec.named.get(text.lower()))
        if need is not None:
            value = next(rest, None) if need else None
            if (spec.once and text in seen) or (need and not _value(need, value, folders, posix, bases)):
                return ("path", value[1]) if need == "p" and value is not None and value[0] != "r" and not value[1].startswith("-") else ("option", text)
            seen.add(text)
            if need == "p" and value is not None:
                paths.append(value[1])
            continue
        if spec.digits and re.fullmatch(r"-[0-9]+", text):
            continue
        if text[:2] in spec.glued and re.fullmatch(r"[0-9]+", text[2:]):
            continue
        if spec.letters and re.fullmatch(r"-[A-Za-z0-9]+", text) and set(text[1:]) <= spec.letters:
            deep = deep or bool(spec.down.intersection(text[1:]))
            continue
        return "option", text
    if typed or (spec.needs and ((spec.pattern and first) or not (paths or fed))) or (deep and not paths):  # `grep -r` with no folder reads the working folder, not the pipe
        return "input", "-" if typed else ""
    if spec.filtered and len(paths) > 1:
        bad = next((text for text in bare if not _value("f", ("b", text), folders, posix)), "")
        if bad:
            return "second", bad
    if deep:
        bad = next((path for path in paths if any(_holds_a_pipe(os.path.join(base, path)) for base in (bases or [""]))), "")
        if bad:
            return "path", bad
    return "", ""


def refusal(command: str, root: str, programs: Any, harness: Callable[[List[str]], bool], calls: Optional[int] = None, posix: Optional[bool] = None, task: str = "") -> Tuple[str, str]:
    """("", "") when an unattended session runs this line, else (why, what): the first thing of it that is on no list.

    `programs`: the programs of the systems this line only reads, as the gate judged them; `calls`: how many calls to a system the gate judged in this line (a command of the line that it did
    not judge is refused). `harness`: does the session run this harness call (the words after `harness`)? `task`: the folder of the task of this run, once it is there: the one place besides
    the root that `cd` may go to. `why`: char, quote, glue, between, pipe, redirect, long, program, option, path, second, input, harness, cd, unjudged."""
    posix = os.name != "nt" if posix is None else posix
    found, why = words(command, posix)
    if found is None:
        return why
    folders = _folders(root)
    bases = [base for base in (root, task) if base]
    judged = 0
    piped = files = False  # of the command before: its output goes to this one; what it sends may be files (PowerShell hands on objects, and `Get-ChildItem` without `-Name` makes files)
    for one in found:
        kind, head = one[0]
        args = one[1:]
        texts = [text for mark, text in args if mark != "r"]
        if kind != "b":
            return "program", head
        name = head.lower()
        fed = piped
        if fed and (name in FED or (not posix and name in ALSO) or (files and name == "select-string")):
            return "pipe", head
        piped = one[-1] == ("r", "|")
        files = piped and (files or ((name == "get-childitem" or (not posix and name == "ls")) and "-name" not in [text.lower() for text in texts]))
        first = one[1] if len(one) > 1 else ("r", "")
        own: Optional[List[str]] = None
        if head == "harness" or _full(one[0], root, ".harness/bin/harness", ".harness/bin/harness.cmd"):
            own = texts
        elif head in ("python", "python3") and _full(first, root, ".harness/engine/cli.py"):
            own = texts[1:]
        if own is not None:
            bad = next((char for mark, text in args if mark != "r" for char in text if char in _AGAIN or (mark == "s" and char == '"')), "")
            if bad:
                return "char", bad
            if not harness(own):
                return "harness", " ".join(own)
        elif name in GOES and (head == name or name not in CASED):
            wild = not posix and any(set("*?[]").intersection(text) for text in texts)  # to the `cd` of PowerShell, inside quotes too, a pattern of names: it can name a link beside the folder
            if wild or not (len(texts) == 1 and (_full(first, root, ".") or (task and _full(first, task, ".")))):
                return "cd", ""
        elif name in SAYS and (head == name or name not in CASED):
            bad = next((text for mark, text in args if mark == "b" and text.startswith("-") and (set(text) - set("-=") or (text == "--" and not posix))), "")
            if bad:
                return "option", f"{head} {bad}"
            if not (texts or fed) and (not posix or name == "write-output"):  # PowerShell asks for the words
                return "input", head
        else:
            system = head[:-4] if head.endswith(".exe") else head
            if system in SYSTEMS and system in programs:
                spec: Optional[Spec] = SYSTEMS[system]
                judged += 1
                if any(mark == "s" and '"' in text for mark, text in args):
                    return "char", '"'
            else:
                spec = ((None if posix else WINDOWS.get(name)) or READS.get(name)) if (head == name or name not in CASED) else None
            if spec is None:
                return "program", head
            why, bad = options(spec, args, folders, posix, bases, fed)
            if why:
                return why, bad if why == "path" else f"{head} {bad}".rstrip()
    if calls is not None and judged > calls:
        return "unjudged", ""
    return "", ""
