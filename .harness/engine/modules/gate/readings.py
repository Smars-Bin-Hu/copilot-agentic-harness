"""The other readings of a command line (1.9.4, the decided lists: A14). Standard library only.

A line can say a program by a name that is not the program: a variable (`e=git; $e push origin main`, `$e = 'git'; & $e push origin main`), an alias (`alias g=git`, `Set-Alias g git`), a function that only
passes its words on (`function p { git @args }; p push origin main`), a script block (`& { git push origin main }`). The gate reads the line as written and, with this file, as each of those names resolves:

    `of(command)`  the line first, then every reading that differs from it (the variables the line sets put in, the aliases and the functions it defines put in; `blocks` adds the braces taken for separators, to look for a refusal in a script block).

A name the line does not resolve stays as it is: `$e` that is set from a command (`$e = (Get-Command git)`) is not known, so the reading holds the same `$e`, and the rules that hold a program name nobody can read (`& $x`) hold it. A reading
only adds: a rule that fires on any of them fires for the line (the strictest answer stands), so this can make the gate stricter and never looser.
"""

from __future__ import annotations

import functools
import re
from typing import List, Tuple

from . import shellvars, shellwords

_START = r"(?:^|[;&|(]\s*|(?<!\s)[^\S\n]*\n\s*)"  # as `policy.COMMAND_START`: a run of new lines is gone over once, not from each one (a line of 32 000 of them took 40 s)
_ALIAS_BASH = re.compile(_START + r"alias\s+([\w.-]+)=(?:'([^']*)'|\"([^\"]*)\"|([^\s;&|]+))", re.IGNORECASE)
_ALIAS_POWER = re.compile(_START + r"(?:set-alias|new-alias|sal|nal)\s+(?:-name\s+)?([\w.-]+)\s+(?:-value\s+)?(?:'([^']*)'|\"([^\"]*)\"|([^\s;&|]+))", re.IGNORECASE)
_FUNCTION = re.compile(_START + r"(?:function\s+([\w.-]+)\s*(?:\(\s*\))?|([\w.-]+)\s*\(\s*\))\s*\{(.*?)\}", re.IGNORECASE | re.DOTALL)
_PASSED = re.compile(r"@args\b|\$@|\"\$@\"|\$\*|\"\$\*\"|\$args\b|\$\d")
MAX_READINGS = 8
MAX_DEFINITIONS = 8  # the aliases and the functions of a line that are put in: a line with thousands of them is not read for each


# `(Get-Command git)`, `(gcm git).Source`, `(Get-Command -Name git)`: the program the line names in plain words (1.9.4 review, blocker 2). Only a literal name is resolved; anything else stays an expression, which `listrules.call_expression` holds.
_GET_COMMAND = re.compile(r"\(\s*(?:get-command|gcm)\s+(?:-name\s+)?[\"']?([\w.:\\/-]+)[\"']?(?:\s+-\w+(?:\s+[\w$]+)?)*\s*\)(?:\.(?:source|path|definition|name))?", re.IGNORECASE)


def resolve_commands(text: str) -> str:
    return _GET_COMMAND.sub(lambda found: found.group(1), text) if "(" in text else text


def _definitions(text: str) -> List[Tuple[str, str]]:
    found: List[Tuple[str, str]] = []
    for regex in (_ALIAS_BASH, _ALIAS_POWER):
        for item in regex.finditer(text):
            value = next((group for group in item.groups()[1:] if group), "").strip()
            if value:
                if regex is _ALIAS_POWER and re.search(r"\s", value):
                    value = '"' + value + '"'  # a PowerShell alias is one program, a path with a space in it included: `Set-Alias g "C:\\Program Files\\Git\\cmd\\git.exe"`
                found.append((item.group(1), value))
    return found[:MAX_DEFINITIONS]


def definitions(text: str) -> List[Tuple[str, str]]:
    """The aliases a line defines, as `(name, value)`: for the rule that holds an alias whose value is not a plain word (`listrules.call_expression`)."""
    return _definitions(text)


def _functions(text: str) -> List[Tuple[str, str]]:
    return [(item.group(1) or item.group(2), item.group(3).strip().rstrip(";").strip()) for item in _FUNCTION.finditer(text) if item.group(3).strip()][:MAX_DEFINITIONS]


def _put_aliases(text: str) -> str:
    out = text
    for name, value in _definitions(text):
        call = re.compile(r"(?P<lead>" + _START + r"(?:&\s*|\.\s+)?)" + re.escape(name) + r"(?=[\s;&|)]|$)", re.IGNORECASE)
        out = call.sub(lambda found: found.group("lead") + value, out)
    return out


def _put_functions(text: str) -> str:
    out = text
    for name, body in _functions(text):
        call = re.compile(r"(?P<lead>" + _START + r"(?:&\s*)?)" + re.escape(name) + r"(?P<rest>(?:[ \t]+[^;&|\n)]*)?)(?=[;&|)\n]|$)", re.IGNORECASE)

        def one(found: "re.Match[str]") -> str:
            rest = found.group("rest").strip()
            return found.group("lead") + (_PASSED.sub(lambda _item: rest, body) if _PASSED.search(body) else body + (" " + rest if rest else ""))

        out = call.sub(one, out)
    return out


_FAILED: set = set()  # lines whose variables could not be put in (an error in `shellvars`): `failed` tells the gate to hold them


def failed(command: str) -> bool:
    """Did a reading of this line raise (so the line was not read to the end)? Pass is strict: the gate holds such a line (1.9.4 review, 10)."""
    lines = [command] + shellwords.posix(command)
    for line in lines:
        _of(line)
    return any(line in _FAILED for line in lines)


@functools.lru_cache(maxsize=32)
def _of(command: str) -> Tuple[str, ...]:
    found: List[str] = [command]

    def add(text: str) -> None:
        if text and text not in found and len(found) < MAX_READINGS:
            found.append(text)

    lower = command.lower()
    if "$" in command or "%" in command or "`" in command:
        try:
            for text in shellvars.expand(command)[0]:
                add(text)
        except Exception:  # noqa: BLE001 - the line as written is still read, and `failed` says it was not read to the end (the gate holds it)
            if len(_FAILED) > 64:
                _FAILED.clear()
            _FAILED.add(command)
    for text in list(found):
        add(resolve_commands(text))
    for text in list(found):
        if "alias" in lower or "sal " in lower or "nal " in lower:
            add(_put_aliases(text))
        if "{" in text or "(" in text:
            add(_put_functions(text))
    return tuple(found)


def of(command: str) -> List[str]:
    """The line, then the other readings of it that differ: variables, aliases and functions put in (at most `MAX_READINGS`). A line with a backslash in it is also read as a POSIX shell reads it
    (`shellwords.posix`), with the readings of that line: `e=gi\\t; $e push origin main` sets `e` to `git`."""
    return list(dict.fromkeys(text for line in [command] + shellwords.posix(command) for text in _of(line)))


def blocks(command: str) -> List[str]:
    """The readings of the line (`of`) with the braces taken for separators, when they differ: a script block (`& { rm -rf / }`, `ForEach-Object { git push origin main }`) read as the commands in it. A reading to look for a
    refusal in, nothing more: a `@{a=1}` or a `{ ... }` of another kind is cut where no command ends."""
    out: List[str] = []
    for text in of(command):
        if "{" in text or "}" in text:
            plain = text.replace("{", ";").replace("}", ";")
            if plain not in out:
                out.append(plain)
    return out


def all_of(command: str) -> List[str]:
    """Every reading, for a rule that only looks for what it must stop (`gitcmd.classify`)."""
    return of(command) + [text for text in blocks(command) if text not in of(command)]
