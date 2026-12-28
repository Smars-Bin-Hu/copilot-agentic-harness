"""How the gate reads the words of a shell line and the wrappers in it (1.7.38, C13 FR3). Standard library only.

One rule: a word that was split and unquoted once is never joined again with spaces and read a second time. A `;` inside `-Q 'SELECT 1; DROP TABLE t'` is a character of the word, not a separator, and a joined
text forgets that. When a wrapper hands words to another shell, the gate reads the words as they were given (each one quoted again: `readings`) and also as the shell that gets them will join them (PowerShell and
`cmd` join the words of `-Command` and `/c` with spaces and read the result as code), and the stricter reading stands. A shell quotes in its own way (a PowerShell backtick, a `cmd` caret hide a letter from the
words as POSIX reads them), so the text of a PowerShell or `cmd` string is read once more with that escape taken away (`dialect`).

The names of the shells and the interpreters are here (`SHELL_NAMES`, `POWER_NAMES`, `INTERPRETERS`; `gitcmd.SHELLS` is made from them): one place to add a name when one is found. The wrapper words (`env`, `nohup`, `busybox`...) are `gitcmd.WRAPPERS`.
"""

from __future__ import annotations

import posixpath
import re
from typing import List, Optional, Tuple

SHELL_NAMES = frozenset("bash sh zsh dash fish ksh csh tcsh nu xonsh".split())  # a POSIX-like shell (and the ones that read the same `-c 'string'`)
POWER_NAMES = frozenset(["pwsh", "powershell"])
INTERPRETERS = frozenset("python python3 py node ruby perl cmd".split()) | SHELL_NAMES | POWER_NAMES
ENCODED = "encodedcommand"


def name(token: str) -> str:
    """`/usr/bin/git`, `C:\\Program Files\\Git\\cmd\\git.exe` and `git.exe` are all `git`."""
    base = posixpath.basename(token.replace("\\", "/")).lower()
    return base[:-4] if base.endswith(".exe") else base


def is_interpreter(token: str) -> bool:
    plain = name(token)
    return plain in INTERPRETERS or bool(re.fullmatch(r"python\d(?:\.\d+)?", plain))


def family(token: str) -> str:
    plain = name(token)
    if plain in SHELL_NAMES:
        return "shell"
    if plain in POWER_NAMES:
        return "power"
    if plain == "cmd":
        return "cmd"
    if plain == "node":
        return "node"
    if plain in ("ruby", "perl"):
        return "ruby"
    return "python"


def interp(tokens: List[str], at: int) -> Tuple[str, Optional[int]]:
    """What the interpreter at `tokens[at]` is given (1.7.25): `("script", i)` a file, `("module", i)` a module (`-m`), `("code", i)` code in the line (`-c`, `-e`, `-Command`, `/c`, `-EncodedCommand`),
    or `("stdin", None)` nothing: it reads its code from the pipe or the terminal. `i` is the index of the flag for `code`."""
    kind = family(tokens[at])
    index = at + 1
    while index < len(tokens):
        word = tokens[index]
        low = word.lower()
        if word in ("-", "<<<"):
            return "stdin", None
        if kind == "shell":
            if word in ("-o", "+o", "-O", "+O"):
                index += 2
                continue
            if word == "-s":
                return "stdin", None
            if low in ("--command", "--commands") or re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", word):  # `-c`, `-lc`, `-xc`, `-ce`; `nu --commands`, `fish --command`
                return "code", index
            if word.startswith("-") or word.startswith("+"):
                index += 1
                continue
        elif kind == "power":
            flag = low.lstrip("-/") if word[:1] in "-/" else ""
            if flag:
                if "command".startswith(flag) or ENCODED.startswith(flag) or flag == "ec":
                    if "command".startswith(flag) and index + 1 < len(tokens) and tokens[index + 1] == "-":
                        return "stdin", None  # `pwsh -Command -`: the code comes on the input
                    return "code", index
                if "file".startswith(flag):
                    return ("script", index + 1) if index + 1 < len(tokens) and tokens[index + 1] != "-" else ("stdin", None)
                index += 2 if flag in ("executionpolicy", "ep", "windowstyle", "w", "workingdirectory", "wd", "inputformat", "outputformat", "version", "v", "configurationname", "settingsfile", "custompipename") else 1
                continue
        elif kind == "cmd":
            if low in ("/c", "/k", "/r"):
                return "code", index
            index += 1  # `/d`, `/q`, `/s`, `/a`, `/u`, `/e:on`, `/v:on`, a word cmd ignores: no code in the line unless `/c` or `/k` comes
            continue
        elif kind == "node":
            if low in ("-e", "-p", "--eval", "--print"):
                return "code", index
            if low in ("-r", "--require"):
                index += 2
                continue
            if word.startswith("-"):
                index += 1
                continue
        elif kind == "ruby":
            if low == "-e" or re.fullmatch(r"-[0-9A-DF-HJ-Za-hj-z]*[eE]", word):  # `-ne`, `-pe`, `-lane` (not `-i`: it takes the rest of the word as a suffix)
                return "code", index
            if word.startswith("-"):
                index += 1
                continue
        else:
            if word == "-c":
                return "code", index
            if word == "-m":
                return ("module", index + 1) if index + 1 < len(tokens) else ("stdin", None)
            if word in ("-X", "-W", "-Q") or low in ("-w",):
                index += 2
                continue
            if word.startswith("-"):
                index += 1
                continue
        return "script", index
    return "stdin", None


def encoded(tokens: List[str], at: int) -> bool:
    """PowerShell at `tokens[at]` given an encoded command (`-EncodedCommand`, `-enc`, `-e`: any start of the word): its text is not readable."""
    return family(tokens[at]) == "power" and any(item[:1] in "-/" and len(item) > 1 and (ENCODED.startswith(item[1:].lower()) or item[1:].lower() == "ec") for item in tokens[at + 1:])


def quote(token: str) -> str:
    """The word as a POSIX shell is given it again: one word, whatever is in it."""
    return "'" + token.replace("'", "'\"'\"'") + "'" if re.search(r"[\s;&|()$`<>\"'\\]", token) or not token else token


_STRING = re.compile(r"'[^']*'|\"(?:[^\"$`]|\$(?=\w|\{\w+\}))*\"")
_ODD = re.compile(r"[\"'`#]|[\\$@]\0|\$(?!\w|\{\w+\})")  # outside the strings: a quote left open, a comment, `\'`, `$'...'`, `@'...'@`, `$(`, `$[`, `${x:-...}`
_SMART = re.compile("[\u2018-\u201f]")  # PowerShell takes these for quotes, a POSIX shell for letters


def bare(text: str) -> Optional[Tuple[str, List[str]]]:
    """The line with `\\0` in the place of each quoted string, and the strings. None when the quotes are not plain ones, so that a shell may run what this would take for text (or the other way round):
    the caller then reads the line as written. It is asked only to let a text in quotes or in a here-document pass, so None is always the strict answer."""
    strings: List[str] = []

    def keep(found: "re.Match[str]") -> str:
        strings.append(found.group(0))
        return "\0"

    line = _STRING.sub(keep, text)
    if "\0" in text or _ODD.search(line) or _SMART.search(text) or any(item.endswith('\\"') for item in strings):  # `"a\"`: the end of the string to PowerShell, not to a POSIX shell
        return None
    return line, strings


# The signs a shell takes after the first `>` of a redirect that writes a file: `>>`, `>|`, `>&`, `>!`, `>>&`, `>>|`, `>>!`, `>&|`, `>&!`, `>>&|`, `>>&!`, `>;`. One list for every reader of a redirect: the patterns of
# `gate.json` carry it as written (a test compares), and `plain_redirects` writes a line without them. A reader that knew only `>`, `>>` and `>|` read no file after the others, and `echo x >& <guardrail file>` passed.
# Run on macOS, 2026-12-24: `>&` writes the file in bash 3.2, zsh 5.9 and tcsh; `>!`, `>>!`, `>>&`, `>&!`, `>>&!` in zsh and tcsh; `>>|`, `>&|`, `>>&|` in zsh; `>;` in ksh 93. Not run: PowerShell, cmd, fish (`>?`).
REDIRECT_TAIL = r"[>|&!;]{0,3}"
_TAIL = re.compile(r"(?<=>)(?:&(?!\s*(?:\d+-?|-)(?![^\s;&|<>()]))[|!]?|[|!;])|<(?=>)")
_POWER_ESCAPE = re.compile(r"`(\r?\n|.)", re.DOTALL)
_CMD_ESCAPE = re.compile(r"\^(\r?\n|.)", re.DOTALL)


def plain_redirects(text: str) -> str:
    """The text with every redirect that writes a file written as `>` or `>>`: the signs after it (`REDIRECT_TAIL`) and the `<` of `<>` (`1<> x` writes x) are turned into spaces, so the length stays.
    A copy of a stream names no file and stays: `>&2`, `2>&1`, `>& 2`, `>&-`. Not quote-aware: a reader that is drops the quoted text itself. It is one reading more, never the only one: in a shell that
    does not know the sign, what follows it may be a command of its own."""
    return _TAIL.sub(lambda found: " " * len(found.group(0)), text) if ">" in text else text


def dialect(text: str, kind: str) -> str:
    """The text of a PowerShell (`power`) or `cmd` string with the escape of that shell taken away: `` s`qlcmd `` is `sqlcmd` to PowerShell and `s^qlcmd` is `sqlcmd` to `cmd`, but a POSIX reading sees two words (a backtick
    and a caret are separators or letters there). "" when the text has no such escape. It is one reading more, never the only one."""
    if kind == "power" and "`" in text:
        return _POWER_ESCAPE.sub(lambda found: "" if found.group(1) in ("\n", "\r\n") else found.group(1), text)
    if kind == "cmd" and "^" in text:
        return _CMD_ESCAPE.sub(lambda found: "" if found.group(1) in ("\n", "\r\n") else found.group(1), text)
    return ""


# One pass, pair by pair: `\\` is one backslash, so in `\\` + new line the line ends there. The second group is the list of characters a shell reads the same with a backslash before them and without (a letter, a
# digit, a mark of a path or of an option), and the backslash itself: there the first backslash only goes. Before any other (`\*`, `\>`, `\;`, `\$`, `\~`, a blank, a quote) the backslash is what makes the
# character plain text, so the pair stays as written: `echo a \> f` writes no file and `echo .\*` names none (run in bash, sh, zsh, dash and ksh, 2026-12-24).
_BACKSLASH = re.compile(r"\\(?:(\r?\n)|([\w./:=,@%+\\-])|.)", re.DOTALL)


def _backslashes(text: str, between: str, taken: bool) -> str:
    return _BACKSLASH.sub(lambda found: between if found.group(1) else found.group(2) if taken and found.group(2) else found.group(0), text)


def _other(text: str, taken: bool) -> List[str]:
    one, blank = _backslashes(text, "", taken), _backslashes(text, " ", taken)
    return [item for item in dict.fromkeys([one] + ([blank] if blank.split() != one.split() else [])) if item != text]


def continued(text: str) -> List[str]:
    """The other readings of a text that goes on behind a backslash at the end of a line, the other backslashes kept; none when it has no such line. For a reader that reads the words of a line itself
    (`join_lines` takes the backslash and the new line away): csh and tcsh put a blank there, so `-d Sales\\` + new line + `-Q "..."` is two options to them. That reading is given when its words differ."""
    return _other(text, False) if "\\\n" in text or "\\\r\n" in text else []


def posix(text: str) -> List[str]:
    """The other readings of a text with a backslash in it, as a POSIX shell reads it; none when it has none. The shell takes the backslash away and keeps the character behind it (`harness task cl\\ose` runs
    `close`, `cat .e\\nv` reads `.env`): done here before a character of the list in `_BACKSLASH` only, and a backslash at the end of a line takes the new line with it: `c\\` + new line + `at` is `cat`, `echo x > \\` + new line + `<file>` writes the file. Run on macOS,
    2026-12-24: bash 3.2, sh, zsh 5.9, dash, ksh 93, also inside double quotes, and inside the single quotes of `bash -c '...'` and `eval '...'`, where the shell that gets the string does it. csh and tcsh put a
    blank where the line ended (`cp a\\` + new line + `b` copies a to b): given too when its words differ. Not quote-aware: inside single quotes the outer shell keeps both characters, the inner one may not.
    A reading is only added, never the only one: to PowerShell and `cmd` the backslash is part of a path (`DEV\\a.sql`), and a reader that turns it into `/` still reads the text as written. Not run: PowerShell,
    cmd, fish."""
    return _other(text, True) if "\\" in text else []


def dialects(text: str) -> List[str]:
    """The other readings of a line, as each shell reads its own escape: PowerShell's backtick (`dialect`) and the backslash of a POSIX shell (`posix`). For a reader that looks for a word or a path in the text
    of a line: the strictest answer of all the readings stands."""
    plain = dialect(text, "power")
    return list(dict.fromkeys(([plain] if plain else []) + posix(text)))


def readings(words: List[str], kind: str) -> List[str]:
    """The text(s) a shell is given as its command, from the words that follow `-c`, `-Command` or `/c`: the texts the gate reads, the strictest answer standing.

    One word is a whole command line of that shell. Several words are what the shell that started it was given: a POSIX shell takes the first as the command (the rest are `$0`, `$1`...), PowerShell and `cmd` join all
    of them with spaces and read that as code. So the words are read as they were given (the first as it is, the others quoted again, so a `;` inside one stays inside it) and, for PowerShell and `cmd`, joined as the shell
    joins them. The PowerShell or `cmd` escape is taken away from each text as one more reading."""
    if not words:
        return []
    first = words[0]
    texts = [first]
    if len(words) > 1:
        texts = ([first] if kind == "shell" else []) + [first + " " + " ".join(quote(item) for item in words[1:]), " ".join(words)]
    for text in list(texts):
        plain = dialect(text, kind)
        if plain:
            texts.append(plain)
    return [text for text in dict.fromkeys(texts) if text.strip()]
