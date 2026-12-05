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

from . import shellvars

_START = r"(?:^|[;&|\n(]\s*)"
_ALIAS_BASH = re.compile(_START + r"alias\s+([\w.-]+)=(?:'([^']*)'|\"([^\"]*)\"|([^\s;&|]+))", re.IGNORECASE)
_ALIAS_POWER = re.compile(_START + r"(?:set-alias|new-alias|sal|nal)\s+(?:-name\s+)?([\w.-]+)\s+(?:-value\s+)?(?:'([^']*)'|\"([^\"]*)\"|([^\s;&|]+))", re.IGNORECASE)
_FUNCTION = re.compile(_START + r"(?:function\s+([\w.-]+)\s*(?:\(\s*\))?|([\w.-]+)\s*\(\s*\))\s*\{(.*?)\}", re.IGNORECASE | re.DOTALL)
_PASSED = re.compile(r"@args\b|\$@|\"\$@\"|\$\*|\"\$\*\"|\$args\b|\$\d")
MAX_READINGS = 8
MAX_DEFINITIONS = 8  # the aliases and the functions of a line that are put in: a line with thousands of them is not read for each


def _definitions(text: str) -> List[Tuple[str, str]]:
    found: List[Tuple[str, str]] = []
    for regex in (_ALIAS_BASH, _ALIAS_POWER):
        for item in regex.finditer(text):
            value = next((group for group in item.groups()[1:] if group), "").strip()
            if value:
                found.append((item.group(1), value))
    return found[:MAX_DEFINITIONS]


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
        except Exception:  # noqa: BLE001 - the line as written is still read
            pass
    for text in list(found):
        if "alias" in lower or "sal " in lower or "nal " in lower:
            add(_put_aliases(text))
        if "{" in text or "(" in text:
            add(_put_functions(text))
    return tuple(found)


def of(command: str) -> List[str]:
    """The line, then the other readings of it that differ (at most `MAX_READINGS`): variables, aliases and functions put in."""
    return list(_of(command))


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
