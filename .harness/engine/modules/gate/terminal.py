"""Terminal commands: what writes a guardrail file, what is denied, what needs a person to confirm.

Reads (`cat`, `rg`, `ls`, `git diff`) match nothing here. A command that matches nothing is allowed, and the
runtime's own terminal confirmation still applies. This is a net for common cases, not a sandbox: a command can write
any path in ways a regular expression does not see.
"""

from __future__ import annotations

import functools
import re
from typing import Callable, List, Optional, Pattern, Tuple

from . import external, shellvars, shellwords
from .policy import Compiled

# (permission, why)
Verdict = Tuple[str, str]


_SEPARATORS = ";&|(\n"


def normalize(command: str) -> str:
    """One spelling for paths in a command (`\\` becomes `/`), and quoted text cannot start a new command.

    `rg "rm -rf|git checkout" src` has a `|` inside quotes. It is not a pipe, so it is turned into a space.
    A quote that never closes is left alone.
    """
    text = command.replace("\\", "/")
    out = []
    index = 0
    while index < len(text):
        char = text[index]
        if char in "\"'":
            end = text.find(char, index + 1)
            if end != -1:
                inner = "".join(" " if item in _SEPARATORS else item for item in text[index + 1:end])
                out.append(char + inner + char)
                index = end + 1
                continue
        out.append(char)
        index += 1
    return "".join(out)


_DOT_SLASH = re.compile(r"/\.(?=/)")
_SLASHES = re.compile(r"/{2,}")
_CD = re.compile(r"^(?:cd|pushd|chdir|set-location|push-location|sl)$", re.IGNORECASE)
# A separator with the white space around it. The white space in front is taken only from the beginning of a run (`(?<!\s)`): started at every character of a run of 10 000 spaces, the old pattern went over the run again from each one (3 s, and 30 000 took
# 80 s). A separator that follows white space a match before it took (`;  ;`) is found without it: the groups are the same (a test compares them with the old pattern on random lines).
_SPLIT = re.compile(r"((?:(?<!\s)\s*)?(?:&&|\|\||[;&|\n()])\s*)")
_REDIRECT = re.compile(r"^(\d*>>?)(.*)$")
_INLINE = re.compile(r"^(?:python3?|py|node|perl|ruby)$", re.IGNORECASE)


def _bare(word: str) -> str:
    return word.strip("\"'")


def _relative(word: str) -> bool:
    """A word that can be a path under the current folder: not an option, not absolute, not a variable, not a URL."""
    text = _bare(word)
    return bool(text) and not text.startswith(("-", "/", "~", "$", "%", "<", ">", "{", "*")) and ":" not in text and "=" not in text


def _join(folder: str, word: str) -> str:
    quote = word[0] if word[:1] in "\"'" and word[-1:] == word[:1] and len(word) > 1 else ""
    return f"{quote}{folder.rstrip('/')}/{_bare(word).lstrip('./') if _bare(word).startswith('./') else _bare(word)}{quote}"


def after_cd(text: str) -> Optional[str]:
    """The command with the paths after a `cd` written out from where the command began, or None when it has no `cd`.

    `cd tasks/t1/.task && echo x > task.json` names no guarded path in any single part. Written out it is
    `echo x > tasks/t1/.task/task.json`, and the write rules see it. An inline script (`python -c`) after a `cd` gets the
    folder as a word in front of its code, so the inline-script rule sees a guarded folder. A `cd` to a variable ends the
    rewriting: where it goes is not known. This stays a net, not a sandbox.
    """
    folder = ""
    found = False
    out = []
    for part in _SPLIT.split(text):
        if not part or _SPLIT.fullmatch(part):
            out.append(part)
            continue
        words = part.split()
        if not words:
            out.append(part)
            continue
        if _CD.match(words[0]):
            target = _bare(next((word for word in words[1:] if not word.startswith("-")), ""))
            if not target or target.startswith(("$", "%", "-")):
                return "".join(out) + text[len("".join(out)):] if found else None  # unknown from here on
            folder = target if target.startswith(("/", "~")) or ":" in target or not folder else f"{folder.rstrip('/')}/{target}"
            found = True
            out.append(part)
            continue
        if not folder:
            out.append(part)
            continue
        rewritten = [words[0]]
        for word in words[1:]:
            redirect = _REDIRECT.match(word)
            if redirect and redirect.group(2):
                rewritten.append(redirect.group(1) + (_join(folder, redirect.group(2)) if _relative(redirect.group(2)) else redirect.group(2)))
            elif _relative(word):
                rewritten.append(_join(folder, word))
            else:
                rewritten.append(word)
        if _INLINE.match(words[0]):
            rewritten.insert(1, folder.rstrip("/") + "/")  # the script runs in that folder: its bare file names are in it
        out.append(" ".join(rewritten))
    return "".join(out) if found else None


def _texts(command: str) -> List[str]:
    """The texts the write rules are matched against: the line, and the line with the paths after a `cd` written out. A line with a PowerShell escape in it (`` r`m ``, `` .harness/eng`ine ``) is also read with the escape
    taken away: that is what PowerShell runs (1.7.38, C13 FR3). A line that sets variables (`d=.harness; ... > $d/runtime/x`) is also read with their values put in (hook speed round 3, red team: `shellvars.expand`)."""
    return list(_texts_of(command))


@functools.lru_cache(maxsize=16)
def _texts_of(command: str) -> Tuple[str, ...]:
    out: List[str] = []
    plain = shellwords.dialect(command, "power")
    sources = [command] + ([plain] if plain else [])
    if "$" in command or "%" in command or "`" in command:  # a line with no variable in it has nothing the readings below would change
        try:
            sources += external.nested(command)  # a command a shell is given (`bash -c '...'`) is read as a line of its own: its variables are its own
        except Exception:  # noqa: BLE001 - the line as written is still checked
            pass
    for source in list(sources):
        try:
            sources += shellvars.expand(source)[0]
        except Exception:  # noqa: BLE001 - the line as written is still checked, and `scriptcheck.dynamic_refusal` refuses what cannot be read
            pass
    for source in sources:
        text = normalize(source)
        try:
            moved = after_cd(text)
        except Exception:  # noqa: BLE001 - the plain text is still checked
            moved = None
        out += [text, moved] if moved and moved != text else [text]
    for text in list(out):  # `.harness/./runtime/x` and `.harness//runtime/x` are the same file as `.harness/runtime/x` (hook speed round 3, red team): the line is also read with the `/./` and the doubled `/` taken out
        clean = _SLASHES.sub("/", _DOT_SLASH.sub("", text))
        if clean != text and clean not in out:
            out.append(clean)
    for text in list(out):  # the shell joins what is split by quotes (`py''thon.exe`, `.har"ness"`): the line is also read with the quote marks taken away (red team N3). The separators inside quotes were turned into spaces above
        joined = text.replace("'", "").replace('"', "").replace("^", "")  # `^` is the escape of `cmd`
        if joined != text and joined not in out:
            out.append(joined)
    return tuple(dict.fromkeys(out))


def texts(command: str) -> List[str]:
    """The texts the rules read a command line as (`_texts`), for a rule of another file that reads a line the same way."""
    return _texts(command)


def _first(command: str, rules: List[Tuple[Pattern[str], str]]) -> Optional[str]:
    for text in _texts(command):
        for regex, why in rules:
            if regex.search(text):
                return why
    return None


def guardrail_write(command: str, compiled: Compiled) -> Optional[str]:
    """Why this command changes a guardrail file, or None."""
    return _first(command, compiled.guard_writes)


def owned_write(command: str, compiled: Compiled) -> Optional[str]:
    """Why this command changes a file only the CLI writes, or None."""
    return _first(command, compiled.owned_writes)


def git_write(command: str, compiled: Compiled) -> Optional[str]:
    """Why this command changes a `.git` folder or a path a target repository refuses, or None."""
    return _first(command, compiled.target_writes)


def tree_write(command: str, compiled: Compiled) -> Optional[str]:
    """Why this command writes into the working tree of a target repository (named by its full path), or None."""
    return _first(command, compiled.tree_writes)


def _span(text: str, at: int) -> Tuple[int, int]:
    """Where the one command of the line (cut at `;`, `&`, `|`, `(` and a new line) that the character at `at` is in begins and ends."""
    left = max((text.rfind(char, 0, at) for char in _SEPARATORS), default=-1) + 1
    rights = [index for index in (text.find(char, at) for char in _SEPARATORS) if index != -1]
    return left, min(rights) if rights else len(text)


_NET_PROGRAM = re.compile(r"[\w.-]+$")
JUDGEABLE = frozenset(("curl", "curl.exe", "wget", "wget.exe", "invoke-webrequest", "iwr", "invoke-restmethod", "irm"))  # 1.7.38 (D1-7): the web programs a system the gate knows may judge by the address they name

def cut_short(segment: str) -> bool:
    """(1.7.38, D1-7) The line was cut where PowerShell goes on: a backtick at the end of a line, or a hashtable (`@{a=1; b=2}`) whose `;` ends the segment. What follows is part of the same call (a `-Method Delete`), and the
    gate sees only the first part, so it does not call the part judged."""
    return segment.rstrip().endswith("`") or segment.count("{") > segment.count("}")


def check(command: str, compiled: Compiled, judged: Optional[Callable[[str], bool]] = None, exempt: Optional[Callable[[str], bool]] = None) -> Optional[Verdict]:
    """`("deny", why)`, `("ask", why)` or None; the line, and the line read as PowerShell reads it when it has a backtick in it (1.7.38, C13 FR3): a deny of either stands."""
    verdict = _check(command, compiled, judged, exempt)
    plain = shellwords.dialect(command, "power")
    if plain:
        other = _check(plain, compiled, judged, exempt)
        if other is not None and (verdict is None or (other[0] == "deny" and verdict[0] != "deny")):
            return other
    return verdict


_CUT = re.compile("[" + re.escape(_SEPARATORS) + "]")


def _exempt_after_cd(text: str, right: int, exempt: Callable[[str], bool]) -> bool:
    """The same exemption for the command that ends at `right`, read with the paths after a `cd` of the line written out (fix/gate-false-holds, W9-16): `cd <task> && rm DEV/x.md` deletes a file of the task
    folder as `rm <task>/DEV/x.md` does. Only when the line read that way has the same commands; a `cd` the gate cannot follow (`cd $X`) is not written out, and the delete waits."""
    try:
        moved = after_cd(text)
    except Exception:  # noqa: BLE001 - the delete waits
        return False
    if not moved or moved == text:
        return False
    parts, plain = _CUT.split(moved), _CUT.split(text)
    index = len(_CUT.findall(text[:right]))  # the command that ends there: a match may start on the separator before it
    return len(parts) == len(plain) and index < len(parts) and exempt(parts[index])


# --- (1.9.48, A10) a shared folder: a UNC path, or a drive letter that is no disk of this computer (`GetDriveTypeW` not 2, 3 or 6; -1 when it cannot be read; 3 off Windows).
# Layer 1 knows one form: a line of plain reads with plain words (`plainread`). Any other line that names one is not sure: a card, or the checker. `\\?\UNC\srv\x` is `\\srv\x`.
_SHARE = re.compile(r"(?<!\w)(//[\w.$@-]+/)|(?<![\w$.{}/-])([a-z]):", re.IGNORECASE)
_URL = re.compile(r"(?<![-\w])[a-z][\w+.-]*://\S*", re.IGNORECASE)


def drive_type(letter: str) -> int:
    try:
        import ctypes, os  # noqa: E401 - only for a line that names a lettered path and is no plain read

        if os.name != "nt":
            from core import winnet  # (smars-beta) the lab's fake drives (tests, the lab board); 3 when none is set

            return winnet.lab_drive_type(letter)
        return int(ctypes.windll.kernel32.GetDriveTypeW(f"{letter.upper()}:\\"))  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001 - a type that cannot be read is held
        return -1


def shared_held(text: str) -> bool:
    from . import plainread

    text = _URL.sub("", re.sub(r"//[?.]/(?=[a-z]:)", "", re.sub(r"//[?.]/unc/", "//", text, flags=re.IGNORECASE), flags=re.IGNORECASE))
    names = {(unc or letter).lower() for unc, letter in _SHARE.findall(text)}
    plain = not names or (not re.search(r"\$(?!/)|[@`(){}\[\]]", text) and plainread.plain(text, ".", ""))
    return not plain and any(name.startswith("//") or drive_type(name) not in (2, 3, 6) for name in names)


def _check(command: str, compiled: Compiled, judged: Optional[Callable[[str], bool]] = None, exempt: Optional[Callable[[str], bool]] = None) -> Optional[Verdict]:
    """`("deny", why)`, `("ask", why)` or None. Deny rules come first.

    `judged` (1.7.38): says of one command of the line whether a system the gate knows has judged it. The `ask` rule of the network does not ask again for a web call that was judged (`curl`, `wget`,
    `Invoke-WebRequest`, `Invoke-RestMethod`, `iwr`, `irm` to an Azure DevOps address is a read, a write or a destroy by its own rule); one to any other address, in the same line or alone, still asks."""
    if not command.strip():
        return None
    text = normalize(command)
    plain = _SLASHES.sub("/", _DOT_SLASH.sub("", text))  # `rm -rf //etc` and `rm -rf /./etc` are `rm -rf /etc` (1.9.4 review, blocker 4)
    for regex, why in compiled.deny:
        if regex.search(text) or (plain != text and regex.search(plain)):
            return "deny", why
    for regex, why in compiled.ask:
        if why in getattr(compiled, "shares", ()):
            if shared_held(command.replace("\\", "/")):  # (1.9.48) the pattern is the cheap look, the code decides, on the line as written (`normalize` blanks a `$(` inside quotes)
                return "ask", why
            continue
        for found in regex.finditer(text):
            program = _NET_PROGRAM.search(found.group(0).strip())
            at = found.start()
            while at < found.end() - 1 and text[at] in _SEPARATORS + " \t":
                at += 1  # the match of `{cmd}` begins on the separator before the program (`x && rm f`): the command is the one after it (fix/gate-false-holds, W9-16)
            left, right = _span(text, at)
            if judged is not None and program and program.group(0).lower() in JUDGEABLE and not cut_short(text[left:right]) and judged(command[left:right]):  # 1.7.38 (C13 F2): the system judges the line as it was written, not with the separators inside quotes blanked: a `pwsh -Command '...'` is read like a bare line
                continue
            if exempt is not None and (exempt(text[left:right]) or _exempt_after_cd(text, right, exempt)):  # 1.9.4 (C1): a delete of explicit files inside the task folder does not wait (`listrules.task_file_delete`)
                continue
            return "ask", why
    return None
