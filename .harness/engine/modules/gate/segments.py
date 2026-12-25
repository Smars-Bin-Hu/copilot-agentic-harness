"""(A9) A terminal line cut into the commands it runs one after the other, so that each is judged by its own effect. Standard library only.

    `cut(command, cwd, power)`  the parts of the line, in order. A part ends at `;`, `&&`, `||` or a new line outside quotes and brackets. A pipe (`a | b`) stays in one
                                part: what flows between the programs matters. A line the cut cannot read safely is one part, judged as a whole: a here-document, a
                                backtick, `$( )`, a loop or a block, a function, a quote or a bracket left open, a line too long or with too many parts.
    `gate_reads(part, ...)`     True when the gate judges the whole part itself: each command of it is a plain read (`plainread`), a call of a pack's program
                                (`external.owns`), a harness command, a plain option of the shell (`set -e`, `wait`), or a set that cannot reach another
                                program (`set_kind`). Any other part is the checker's.
    `asked(parts, ...)`         the parts the checker is asked about: those the gate does not read, and every part after a set that can reach another program
                                (`export PATH=...; ls`: `ls` may be another program now).

A part carries what the parts before it set: `before` holds every earlier part that sets a variable or moves the folder, as written (a PROD server set there is the part's
too); `own` holds the folder moves and the sets of a variable the part names (only these may show that the part reaches an opened connection); `cwd` is the folder it runs in.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core import procenv

from . import external, plainread
from .gitcmd import _is_environment, split_segments

MAX_LINE = 4000
MAX_PARTS = 12
UNCUT = ("<<", "`", "$(", "<(", ">(", "@'", '@"')  # a here-document or here-string, a backtick, a command inside the line: one part
BLOCK_WORDS = frozenset("for foreach while until if case select function filter workflow do done then else elif fi esac switch try catch finally trap begin process end".split())
_FUNCTION = re.compile(r"^\s*[\w.:-]+\s*\(\s*\)")  # `f() { ... }`: a later part may call it
_CD = frozenset(["cd", "pushd", "chdir", "set-location", "sl", "push-location"])
_BACK = frozenset(["popd", "pop-location"])
_POWER_SET = re.compile(r"^\s*\$(?:env:)?([A-Za-z_]\w*)\s*[+-]?=(?!=)\s*(.*)$", re.DOTALL | re.IGNORECASE)
_POWER_NAME = re.compile(r"^\s*\$([\w:]+)\s*[+-]?=(?!=)", re.IGNORECASE)
_POWER_PLAIN = frozenset(["erroractionpreference", "progresspreference"])  # preferences that change no program a later part runs
_POWER_SPECIAL = frozenset("ofs maximumhistorycount host executioncontext profile pwd input args this psitem _ null true false".split())
_UPPER = re.compile(r"^[A-Z][A-Z0-9_]+$")  # a name of the shell's own kind (`IFS`, `PROMPT_COMMAND`, `BASH_ENV`): the shell may read it, exported or not
_SHELL_OPTION = re.compile(r"^[-+][a-zA-Z]+$")
_SHELL_OPTION_NAMES = frozenset("errexit nounset pipefail xtrace verbose noclobber noglob".split())
_LITERAL = re.compile(r"""^(?:'[^']*'|"[^"$`]*"|[^\s'"$`();|&<>{}@\[\]]+)$""")


@dataclass(frozen=True)
class Part:
    id: str
    text: str
    before: Tuple[str, ...] = ()
    own: Tuple[str, ...] = ()
    cwd: str = ""


def _pieces(text: str, power: bool = False) -> Optional[List[str]]:
    """The texts between the ends of commands, or None when a quote or a bracket is left open. In PowerShell a backslash escapes nothing (`Y:\\in\\; b` is two commands):
    its escape is the backtick, and a line with one is not cut."""
    out: List[str] = []
    start, depth, quote, index = 0, 0, "", 0
    while index < len(text):
        char = text[index]
        if quote:
            if char == quote:
                quote = ""
            elif char == "\\" and quote == '"':
                index += 1
            index += 1
            continue
        if char in "'\"":
            quote = char
        elif char == "\\" and not power:  # an escaped character (`\;` of `find -exec`, a line joined with `\`): no end
            index += 2
            continue
        elif char in "({[":
            depth += 1
        elif char in ")}]":
            depth -= 1
            if depth < 0:
                return None
        elif depth == 0 and (char in ";\n" or text.startswith("&&", index) or text.startswith("||", index)):
            out.append(text[start:index])
            index += 1 if char in ";\n" else 2
            start = index
            continue
        index += 1
    if quote or depth:
        return None
    out.append(text[start:])
    return [piece.strip() for piece in out if piece.strip()]


def _blocky(piece: str) -> bool:
    words = piece.lstrip("!").split()
    return bool(words) and (words[0].lower() in BLOCK_WORDS or bool(_FUNCTION.match(piece)))


def _commands(text: str) -> Optional[List[List[str]]]:
    try:
        return split_segments(text, plain=True)
    except Exception:  # noqa: BLE001 - a text the reader cannot cut is read as nothing known
        return None


def _sets(piece: str) -> List[str]:
    """The variables this part sets, when it is a command that only sets them (`A=1`, `export A=1`, `$a = ...`, `Set-Variable a ...`, `read a`, `printf -v a`)."""
    found = _POWER_SET.match(piece)
    if found:
        return [found.group(1)]
    commands = _commands(piece)
    if not commands or len(commands) != 1:
        return []
    tokens = external._setting_words(commands[0])  # noqa: SLF001 - the same reading of `export A=1` as the scan of the line
    if tokens and all(_is_environment(token) for token in tokens):
        return [token.partition("=")[0] for token in tokens]
    head = tokens[0].lower() if tokens else ""
    words = [token for token in tokens[1:] if not token.startswith("-")]
    if head in ("set-variable", "sv", "new-variable", "nv", "read", "mapfile", "readarray"):
        return words[:1] if head not in ("read", "mapfile", "readarray") else words
    if head == "set" and words and "=" in words[0]:
        return [words[0].partition("=")[0].strip('"')]
    if head == "printf" and "-v" in tokens[:-1]:
        return [tokens[tokens.index("-v") + 1]]
    return []


def _names(piece: str, name: str) -> bool:
    return bool(re.search(r"(?:\$\{?|\$env:|%)" + re.escape(name) + r"(?![\w])", piece, re.IGNORECASE))


def _moved(piece: str, folder: str, start: str) -> Optional[str]:
    """The folder after this part when it only changes the folder (`cd x`); None when it does not. A folder the gate cannot read is the folder the line started in."""
    commands = _commands(piece)
    if not commands or len(commands) != 1 or not commands[0]:
        return None
    tokens = commands[0]
    head = tokens[0].lower()
    if head in _BACK:
        return start
    if head not in _CD:
        return None
    words = [token for token in tokens[1:] if not token.startswith("-")]
    target = words[0] if words else ""
    if not target or "$" in target or target.startswith("~") or not folder:
        return start
    return os.path.normpath(target if os.path.isabs(target) else os.path.join(folder, target))


def set_kind(text: str, power: bool = False) -> str:
    """What a part that sets a variable may do to the parts after it: "" (it sets none), "plain" (a variable no other program reads: a shell variable that is not exported and
    is no name the environment or the shell already uses; in PowerShell a `$name` that is no `$env:`, no scope and no preference, except `$ErrorActionPreference` and
    `$ProgressPreference`), "reach" (anything else: a later program may run otherwise, so the checker reads the line)."""
    found = _POWER_NAME.match(text)
    if found:
        if not power:
            return "reach" if found.group(1).lower().startswith("env:") else ""  # `$x=1` runs `$x` in a POSIX shell: no set
        name = found.group(1).lower()
        if ":" in name or name.startswith("ps") or (name.endswith("preference") and name not in _POWER_PLAIN) or name in _POWER_SPECIAL:
            return "reach"
        return "plain"
    commands = _commands(text)
    if not commands or len(commands) != 1 or not commands[0]:
        return ""
    tokens = commands[0]
    head = tokens[0].lower()
    if head in ("alias", "set-alias", "new-alias", "sal", "nal", "function", "set-item") or head == "export" or (head in ("declare", "typeset") and any(token.startswith("-") and "x" in token for token in tokens[1:])):
        return "reach"
    words = external._setting_words(tokens)  # noqa: SLF001
    if head in ("declare", "typeset", "local", "readonly") or all(_is_environment(token) for token in words):
        names = [token.partition("=")[0] for token in words if _is_environment(token)]
        if not names or len(names) != len(words):
            return "reach" if head in ("declare", "typeset", "local", "readonly") else ""
        env = {key.lower() for key in procenv.environ()} if os.name == "nt" else set(procenv.environ())
        return "reach" if any(_UPPER.match(name) or (name.lower() if os.name == "nt" else name) in env for name in names) else "plain"
    return ""


def _shell_only(tokens: List[str]) -> bool:
    """`set -e`, `set -euo pipefail`, `wait`, `wait %1`: the shell's own options and waits, which run nothing."""
    head = tokens[0].lower() if tokens else ""
    if head == "wait":
        return all(re.match(r"^%?\d+$|^-n$", token) for token in tokens[1:])
    if head != "set" or len(tokens) < 2:
        return False
    before = ""
    for token in tokens[1:]:
        if _SHELL_OPTION.match(token):
            before = token
            continue
        if token in _SHELL_OPTION_NAMES and before.endswith("o"):  # `-o pipefail`, `-euo pipefail`
            before = ""
            continue
        return False
    return True


def asked(parts: List[Part], systems: Dict[str, Any], root: Any, power: bool = False) -> List[Part]:
    out: List[Part] = []
    reached = False
    for part in parts:
        if reached or not gate_reads(part.text, systems, root, part.cwd, power):
            out.append(part)
        if set_kind(part.text, power) == "reach":
            reached = True
    return out


def cut(command: str, cwd: str = "", power: bool = False) -> List[Part]:
    text = (command or "").replace("\r\n", "\n")
    whole = [Part("1", text.strip(), cwd=cwd)]
    if len(text) > MAX_LINE or any(mark in text for mark in UNCUT):
        return whole
    pieces = _pieces(text, power)
    if not pieces or len(pieces) == 1 or len(pieces) > MAX_PARTS or any(_blocky(piece) for piece in pieces):
        return whole
    parts: List[Part] = []
    before: List[Tuple[str, List[str]]] = []  # (the part, the variables it sets; none for a move of the folder)
    folder = cwd
    for number, piece in enumerate(pieces, 1):
        own = tuple(item for item, names in before if not names or any(_names(piece, name) for name in names))
        parts.append(Part(str(number), piece, tuple(item for item, _names_set in before), own, folder))
        names = _sets(piece)
        if names:
            before.append((piece, names))
            continue
        moved = _moved(piece, folder, cwd)
        if moved is not None:
            before.append((piece, []))
            folder = moved
    return parts


def gate_reads(text: str, systems: Dict[str, Any], root: Any, cwd: str = "", power: bool = False, depth: int = 0) -> bool:
    """True when the gate judges this part itself, with no checker: see the top of the file. A text it cannot read is not."""
    if not text.strip() or len(text) > MAX_LINE:
        return False
    kind = set_kind(text, power)
    if kind == "reach":
        return False
    if plainread.plain(text, root, cwd):
        return True
    if any(mark in text for mark in plainread._UNSAFE_TEXT) or plainread.unblocked(text) is None:  # noqa: SLF001 - the same marks and blocks the read list does not read
        return False
    found = _POWER_SET.match(text) if power and kind == "plain" else None
    if found:
        value = found.group(2).strip()
        if _LITERAL.match(value):
            return True
        text = value  # `$x = sqlcmd ...`, `$x = Get-Content a`: the value runs
    commands = _commands(text)
    if not commands:
        return False
    owned = listed = False
    for tokens in commands:
        tokens = external._setting_words(tokens)  # noqa: SLF001
        if not tokens or all(_is_environment(token) for token in tokens):
            if set_kind(" ".join(tokens)) == "reach":
                return False
            continue
        if _shell_only(tokens):
            continue
        if external.owns(tokens, systems):
            owned = True
            continue
        wrapped = external.as_run(tokens)
        inner = [wrapped[1]] if wrapped else (external._wait_run(tokens) or "").split("\n")  # noqa: SLF001 - `harness as x -- <call>`, `harness wait --run "<call>"`
        inner = [item for item in inner if item.strip()]
        if inner:
            if depth < 2 and all(gate_reads(item, systems, root, cwd, power, depth + 1) for item in inner):
                owned = True
                continue
            return False
        if plainread._command(tokens, Path(str(root)), cwd):  # noqa: SLF001 - one command of the read list
            listed = True
            continue
        return False
    if listed and plainread.misread(text):  # the read list vouches for a command only in a text every shell reads as this reader does
        return False
    if owned:  # (A10) a pack's call writes its output only into the workspace (`> ~/.bashrc` is not sure)
        return plainread._redirects_ok(text, Path(str(root)), cwd)  # noqa: SLF001
    return plainread._redirects_ok(text)  # noqa: SLF001 - a read that writes its output into a file is no read
