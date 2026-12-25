"""Terminal commands: what writes a guardrail file, what is denied, what needs a person to confirm.

Reads (`cat`, `rg`, `ls`, `git diff`) match nothing here. A command that matches nothing is allowed, and the
runtime's own terminal confirmation still applies. This is a net for common cases, not a sandbox: a command can write
any path in ways a regular expression does not see.
"""

from __future__ import annotations

import functools
import re
from pathlib import Path
from typing import Callable, List, Optional, Pattern, Tuple

from core import repo_paths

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
_TO = re.compile(r"(<?>>?!?)")  # where a word writes a file: `>x`, `2>>x`, `hi>x`, `1<>x`, and the `!` zsh and tcsh take after the sign (`>!x` writes x)
_TO_NAME = re.compile(r"(<?>>?)")  # the same as bash, sh, dash and ksh read it: the `!` is the first character of the file's name (`>!x` writes `!x`, `>! x` writes `!`)
_STREAM = re.compile(r"^(?:\d+|\*|\{\w+\})$")  # what stands before the sign and is no word of the command: `2>`, `*>` (PowerShell), `{fd}>`
_COPY = re.compile(r"^(?:\d+-?|-)$")  # what `>&` copies a stream to: no file
_TAILS = ("", "&", "|", ";", "&|")  # the separators a shell reads as part of a redirect when they follow its `>` (`shellwords.REDIRECT_TAIL`): `>& x`, `>| x`, `>; x`, `>&| x` write x
_VALUE = re.compile(r"^(-{0,2}[A-Za-z][\w-]*=)(.+)$")  # `of=x.json` of `dd`, `--target-directory=x`: the path is the value
_HERE = re.compile(r"^(?:\./+)+")
_INLINE = re.compile(r"^(?:python3?|py|node|perl|ruby)$", re.IGNORECASE)
# The most text the write rules read for one line: all its readings together. The rules that read these texts take time in proportion to them (the whole judgment: about 2.5 s of processor time for a million characters, more on a busy machine), and a folder written out in
# front of every word makes a text far longer than the line: `cd <2 000 characters> && a b a b ...` in 32 000 characters wrote out 30 million, and the write rules alone took over two minutes (a host runs a call whose hook is too
# slow). A line over the cap is one the gate cannot read (`unread`): the caller refuses it. Measured: the 4 588 terminal lines of past real sessions read 0.24 million characters at most (0.41 million from a folder 60 characters
# below the root). The largest real shape is a file written with a here-document after a `cd`: 16 000 characters of Markdown full of code marks in a folder 60 characters deep are 2.1 million (12 readings); 120 deep, or 32 000 characters, is over
# the cap. The same file with its path written in full (no `cd`, the terminal in the root) is 0.2 million. A line with a backslash in front of a letter is read once more with the backslash taken away (`shellwords.posix`), so
# such a line is 1.5 times the text: Markdown with Windows paths in it, 32 000 characters in a folder 62 deep, is 1.96 million (1.30 before that reading), and over the cap from about 41 000 characters (61 000 before).
READ_CAP = 2_500_000


class Unread(Exception):
    """The paths of a line, written out, are more text than the write rules read (`READ_CAP`)."""


def _bare(word: str) -> str:
    return word.strip("\"'")


def _relative(word: str) -> bool:
    """A word that can be a path under the current folder: not an option, not absolute, not a variable, not a URL."""
    text = _bare(word)
    return bool(text) and not text.startswith(("-", "/", "~", "$", "%", "<", ">", "{", "*")) and ":" not in text and "=" not in text


def _join(folder: str, word: str) -> str:
    quote = word[0] if word[:1] in "\"'" and word[-1:] == word[:1] and len(word) > 1 else ""
    return f"{quote}{folder.rstrip('/')}/{_HERE.sub('', _bare(word))}{quote}"  # only a leading `./` goes: `./.task/x` is `.task/x`, not `task/x`


def _moved(word: str, folder: str, program: bool = False, signs: Pattern[str] = _TO) -> str:
    """One word of a command with its paths written out from `folder`: the word itself, the value of a `name=value` (`of=x`), or what stands on each side of a redirect in it (`>x`, `2>>x`, `hi>x`, `*>x`, `1<>x`, `a>b>c`).
    `program`: the word begins a command, so what stands before its first redirect is the program and stays (`>x echo hi` has none)."""
    if ">" in word:
        pieces = signs.split(word)  # text, sign, text, sign, text ...: one pass, however many signs the word has
        for index in range(0, len(pieces), 2):
            if pieces[index] and not (index == 0 and (program or _STREAM.match(pieces[index]))) and _relative(pieces[index]):
                pieces[index] = _join(folder, pieces[index])
        return "".join(pieces)
    found = _VALUE.match(word)
    if found:
        return found.group(1) + (_join(folder, found.group(2)) if _relative(found.group(2)) else found.group(2))
    return _join(folder, word) if _relative(word) else word


def after_cd(text: str, start: str = "") -> Optional[str]:
    """The command with the paths after a `cd` written out from where the command began, or None when it has no `cd`.

    `cd tasks/t1/.task && echo x > task.json` names no guarded path in any single part. Written out it is
    `echo x > tasks/t1/.task/task.json`, and the write rules see it. An inline script (`python -c`) after a `cd` gets the
    folder as a word in front of its code, so the inline-script rule sees a guarded folder. A `cd` to a variable ends the
    rewriting: where it goes is not known. This stays a net, not a sandbox.

    `start`: the folder the terminal is in when the line begins (`folders`). The line is then read as if a `cd` to it came first:
    `echo x > task.json` in `tasks/t1/.task` is the same write. A `..` in a path is folded later (`_plain`).

    Raises `Unread` when the text written out passes `READ_CAP`.
    """
    folder = start
    found = bool(start)
    out = []
    done = 0  # how much of `text` the parts in `out` stand for
    size = 0  # how much text the parts written out are
    tail: Optional[str] = None  # not None: the part before ended in `>`, and these separators came since. While they are a tail of a redirect (`_TAILS`), the next word is the file the line writes
    for part in _SPLIT.split(text):
        if not part or _SPLIT.fullmatch(part):
            tail = tail + part.strip() if tail is not None and tail + part.strip() in _TAILS else None
            out.append(part)
            done += len(part)
            continue
        words = part.split()
        if not words:
            out.append(part)
            done += len(part)
            continue
        target_first, tail = tail, ("" if part.rstrip().endswith(">") else None)
        if _CD.match(words[0]):
            target = _bare(next((word for word in words[1:] if not word.startswith("-")), ""))
            if not target or target.startswith(("$", "%", "-")):
                return "".join(out) + text[done:] if found else None  # unknown from here on
            folder = target if target.startswith(("/", "~")) or ":" in target or not folder else f"{folder.rstrip('/')}/{target}"
            found = True
            out.append(part)
            done += len(part)
            continue
        done += len(part)
        if not folder:
            out.append(part)
            continue
        first = words[0]
        program = target_first is None or bool(target_first == "&" and _COPY.match(first))  # `2>&1` copies a stream: the word after it is a program again
        bang = ">!" in part or (target_first == "&" and first.startswith("!"))
        most = len(part) + (len(words) + part.count(">")) * len(folder)  # a word is written out once, and once more for each redirect in it
        if size + (2 * most if bang else most) > READ_CAP:  # the most it can come to, counted before the words are written out: one part can be the whole line
            raise Unread()
        if program:
            first = _moved(first, folder, program=True) if ">" in first else first  # `>x echo hi`, `hi>x`
        elif target_first == "&" and first.startswith("!"):
            first = "!" + _moved(first[1:], folder)  # `>&!x` and `>&! x` (zsh, tcsh)
        else:
            first = _moved(first, folder)  # `echo hi >| x`, `>& x`, `>; x`: the first word is where the line writes, not a program
        rewritten = [first] + [_moved(word, folder) for word in words[1:]]
        if bang:  # the words above are how zsh and tcsh read a `!` after the sign. bash and sh write a file whose name begins with it: that file is added as one more redirect of the command
            rewritten += [_moved(word, folder, program=program and index == 0, signs=_TO_NAME) for index, word in enumerate(words) if ">!" in word]
            if not program and words[0].startswith("!") and _relative(words[0]):
                rewritten.append(">" + _join(folder, words[0]))
        if _INLINE.match(words[0]):
            rewritten.insert(1, folder.rstrip("/") + "/")  # the script runs in that folder: its bare file names are in it
        out.append(" ".join(rewritten))
        size += len(out[-1])
    return "".join(out) if found else None


_WORD = re.compile(r"[^\s\"'=;|&<>()]+")
_UNKNOWN = re.compile(r"^~|[$%`]|^[A-Za-z]:$")  # a folder whose place the text does not say: the home folder, a variable, a drive


def _folded(found: "re.Match[str]") -> str:
    word = found.group(0)
    if "/.." not in word:
        return word
    kept: List[str] = []
    for name in word.split("/"):
        if name == ".." and kept and kept[-1] not in ("", ".", "..") and not _UNKNOWN.search(kept[-1]):
            kept.pop()
        else:
            kept.append(name)
    return "/".join(kept) or "."


def _plain(text: str) -> str:
    """The text with every path in it written plainly: no `/./`, no doubled `/`, and a `name/..` folded away (`tasks/t1/DEV/../.task/x` is `tasks/t1/.task/x`). One pass over the words of the text."""
    text = _SLASHES.sub("/", _DOT_SLASH.sub("", text))
    return _WORD.sub(_folded, text) if "/.." in text else text


def folders(cwd: str, root: Path) -> Tuple[str, ...]:
    """The folder a terminal is in, for the write rules: its full path in normal form, once for each way to read it (as given, and as a link resolves). Empty when it is the root of the workspace
    or not known: a line is then read as written, as before. A session opened on a folder below the root sends that folder with every call (measured on Copilot CLI 1.0.129)."""
    if not cwd or not str(cwd).strip():
        return ()
    if "." in repo_paths.repo_relative(str(cwd), root):
        return ()
    return tuple(dict.fromkeys(repo_paths.resolve(str(cwd), root)))


def _texts(command: str, here: Tuple[str, ...] = ()) -> List[str]:
    """The texts the write rules are matched against: the line, and the line with the paths after a `cd` written out. A line with a PowerShell escape in it (`` r`m ``, `` .harness/eng`ine ``) is also read with the escape
    taken away: that is what PowerShell runs (1.7.38, C13 FR3). A line that sets variables (`d=.harness; ... > $d/runtime/x`) is also read with their values put in (hook speed round 3, red team: `shellvars.expand`).
    `here` (`folders`): the folder the terminal is in when it is not the root. The line is also read with its paths written out from there. A reading is only ever added: what was refused as written still is.
    A line whose readings are more text than `READ_CAP` is not read whole: `unread` says so, and the caller refuses it."""
    return list(_texts_of(command, tuple(here))[0])


def unread(command: str, here: Tuple[str, ...] = ()) -> bool:
    """True when the readings of the line are more text than the write rules read (`READ_CAP`): the rules did not see all of it, so the line does not pass."""
    return not _texts_of(command, tuple(here))[1]


def _over(texts: List[str]) -> bool:
    return sum(map(len, texts)) > READ_CAP


@functools.lru_cache(maxsize=16)
def _texts_of(command: str, here: Tuple[str, ...] = ()) -> Tuple[Tuple[str, ...], bool]:
    """`(texts, ok)`. `ok` False: the readings are over `READ_CAP`, and `texts` holds only the ones made before that was known."""
    out: List[str] = []
    plain = shellwords.dialect(command, "power")
    whole = shellwords.posix(command)  # a POSIX shell takes a backslash away (`echo x > tas\k.json`, `echo x > \` + new line + `task.json`); to this file it is a `/`. Both are read
    sources = [command] + ([plain] if plain else []) + whole
    for line in [command] + whole:
        try:
            for inner in external.nested(line):  # a command a shell is given (`bash -c '...'`) is read as a line of its own: its variables are its own, and so is its `cd` (`sh -c 'cd tasks/t1/.task && echo x > task.json'`)
                sources += [inner] + shellwords.posix(inner)  # and the shell that gets it takes its backslashes away
        except Exception:  # noqa: BLE001 - the line as written is still checked
            pass
    if "$" in command or "%" in command or "`" in command:  # a line with no variable in it has nothing this reading would change
        for source in list(sources):
            try:
                sources += shellvars.expand(source)[0]
            except Exception:  # noqa: BLE001 - the line as written is still checked, and `scriptcheck.dynamic_refusal` refuses what cannot be read
                pass
    for source in sources:
        text = normalize(source)
        out.append(text)
        for start in ("",) + here:
            try:
                moved = after_cd(text, start)
            except Unread:
                return tuple(dict.fromkeys(out)), False
            except Exception:  # noqa: BLE001 - the plain text is still checked
                moved = None
            if moved and moved != text:
                out.append(moved)
                if _over(out):  # known as soon as it is so, and before the two readings below, which can make the text four times as much
                    return tuple(dict.fromkeys(out)), False
    for text in list(out):  # `.harness/./runtime/x` and `.harness//runtime/x` are the same file as `.harness/runtime/x` (hook speed round 3, red team): the line is also read with the `/./` and the doubled `/` taken out, and a `name/..` folded
        try:
            clean = _plain(text)
        except Exception:  # noqa: BLE001 - the text as it is was checked
            continue
        if clean != text and clean not in out:
            out.append(clean)
    for text in list(out):  # the shell joins what is split by quotes (`py''thon.exe`, `.har"ness"`): the line is also read with the quote marks taken away (red team N3). The separators inside quotes were turned into spaces above
        joined = text.replace("'", "").replace('"', "").replace("^", "")  # `^` is the escape of `cmd`
        if joined != text and joined not in out:
            out.append(joined)
    return tuple(dict.fromkeys(out)), not _over(out)


def texts(command: str) -> List[str]:
    """The texts the rules read a command line as (`_texts`), for a rule of another file that reads a line the same way."""
    return _texts(command)


def _first(command: str, rules: List[Tuple[Pattern[str], str]], here: Tuple[str, ...] = ()) -> Optional[str]:
    for text in _texts(command, here):
        for regex, why in rules:
            if regex.search(text):
                return why
    return None


# The four write rules. `here` (`folders`) is the folder the terminal is in when it is not the root: `echo x > task.json` in a task's `.task/` is the write `echo x > <task>/.task/task.json` is.

def guardrail_write(command: str, compiled: Compiled, here: Tuple[str, ...] = ()) -> Optional[str]:
    """Why this command changes a guardrail file, or None."""
    return _first(command, compiled.guard_writes, here)


def owned_write(command: str, compiled: Compiled, here: Tuple[str, ...] = ()) -> Optional[str]:
    """Why this command changes a file only the CLI writes, or None."""
    return _first(command, compiled.owned_writes, here)


def git_write(command: str, compiled: Compiled, here: Tuple[str, ...] = ()) -> Optional[str]:
    """Why this command changes a `.git` folder or a path a target repository refuses, or None."""
    return _first(command, compiled.target_writes, here)


def tree_write(command: str, compiled: Compiled, here: Tuple[str, ...] = ()) -> Optional[str]:
    """Why this command writes into the working tree of a target repository (named by its full path), or None."""
    return _first(command, compiled.tree_writes, here)


_PLAIN_DELETE = re.compile(r"\s*(?:rm|rmdir|unlink|del|erase|rd|remove-item)\s(?:(?!\.\.)[^;&|<>$`(){}\r\n])+", re.IGNORECASE)


def plain_delete(command: str) -> bool:
    """Is the line one delete and nothing else: no second command, no redirect, no variable, no `..`? In a terminal opened in a target repository such a line waits for the person (a card); any other write there is refused."""
    return bool(_PLAIN_DELETE.fullmatch(command))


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
    """`("deny", why)`, `("ask", why)` or None; the line, and the line as each shell reads its own escape (`shellwords.dialects`: a PowerShell backtick, 1.7.38, C13 FR3; a backslash at the end of a line): a deny of
    any stands, and a hold of any when no reading is refused."""
    verdict = _check(command, compiled, judged, exempt)
    for plain in shellwords.dialects(command):
        other = _check(plain, compiled, judged, exempt)
        if other is not None and (verdict is None or (other[0] == "deny" and verdict[0] != "deny")):
            verdict = other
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
            from core import winnet  # the lab's fake drives (tests, the lab board); 3 when none is set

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
