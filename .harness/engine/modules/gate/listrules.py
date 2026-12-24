"""The decided lists of 1.9.4 that a pattern of `gate.json` cannot say (the person's decisions of 2026-12-04, written down in `docs/15-gate-list.md`). Standard library only.

Five things live here, each a function the handler calls:

    `sensitive(command)`       A1, A2, A3: a command that names a file of the sensitive-file list waits for a person. The list is `SENSITIVE_FILES` below, in one place: add a line to extend it. Every other read passes (D8).
    `hidden_lines(command)`    A5, A12: the command lines hidden in code the line runs (`python -c`, `node -e`, `ruby -e`, `perl -e`) and in the arguments of `Start-Process`; the handler judges each as if it were written directly. Code or
                               arguments the gate cannot read to the end are returned as a reason: they are held, never passed.
    `reader_fed(command)`      B3: a statement that writes or destroys, sent into a program that reads statements (`sqlcmd`) through a here-string, a pipe or a here-document: refused, it goes around the rules that read statements.
    `task_file_delete(...)`    C1: a delete of explicit files inside the task folder (no folder, no pattern) does not wait.
    (A14 is `readings.py`, B4 is `handler.asks_board`, the rest are rules of `gate.json`.)

Pass is strict: every function errs towards holding. A line it cannot read is held by the caller, never passed.
"""

from __future__ import annotations

import fnmatch
import functools
import os
import posixpath
import re
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from core import messages, tasks

from . import external, readings, shellwords, terminal
from .gitcmd import head_index, split_segments

# --- A1, A2, A3: the sensitive-file list ---------------------------------------------------------------------------------------------------------------------------------------------------------
# One entry is one file, folder or pattern. `/` also matches `\` (a command is read with `\` turned into `/`). `*` is any run of characters of a name. A trailing `/` is a folder: everything inside it. The match is
# on any word of the command, in any case, so `cat`, `Get-Content`, `type`, `cp`, `scp`, `python -c "open(...)"` and `grep` on such a file all wait for a person. Anything else outside the task folder is read freely (D8).
SENSITIVE_FILES: Tuple[str, ...] = (
    # private keys and certificates
    ".ssh/", "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "*.pem", "*.pfx", "*.p12", "*.key", "*.ppk", "*.jks", "*.keystore", "*.kdbx",
    # cloud and tool credentials
    ".aws/", ".azure/", ".config/gcloud/", ".config/harness-byok/", ".gnupg/", ".kube/config", ".docker/config.json", ".config/gh/hosts.yml", ".netrc", "_netrc", ".npmrc", ".pypirc", ".git-credentials", ".pgpass",  # W8-10: `.config/harness-byok/` holds the person's own model API key (providers.json)
    # files that hold passwords of a project
    ".env", ".env.*",
    # the passwords of a computer
    "/etc/passwd", "/etc/shadow", "/etc/gshadow", "/etc/master.passwd", "/etc/sudoers", "/etc/sudoers.d/",
    "Library/Keychains/", "*.keychain", "*.keychain-db",
    "system32/config/sam", "system32/config/security", "system32/config/system", "ntds.dit", "Microsoft/Credentials/", "Microsoft/Protect/", "Microsoft/Vault/",
)
_NAME = r"[^\s\"';|&<>()/=,]"


def _regex(entry: str) -> "re.Pattern[str]":
    folder = entry.endswith("/")
    body = entry.rstrip("/")
    escaped = re.escape(body).replace(r"\*", _NAME + "*")
    # a `~` or `:` is not a start for an entry that opens with `*`: it is a name character, so a long run of them would be tried from every one (quadratic)
    lead = r"(?:^|(?<=[\s\"'=:(~,]))" if body.startswith("/") else (r"(?:^|(?<=[\s\"'=(,/]))" if body.startswith("*") else r"(?:^|(?<=[\s\"'=:(~,/]))")
    tail = r"(?:/|(?=[\s\"';|&)<>*?]|$))" if folder else r"(?=[\s\"';|&)<>/]|$)"
    return re.compile(lead + escaped + tail, re.IGNORECASE)


_SENSITIVE = [_regex(entry) for entry in SENSITIVE_FILES]
_TEMPLATE = re.compile(r"\.(?:example|sample|template|dist|defaults?)$", re.IGNORECASE)  # `.env.example` and its kind hold no password: a project ships them to be read


_DOTS = re.compile(r"(?:^|(?<=[\s\"'=(]))[^\s\"';|&<>()]*(?:/\.\./|/\./|//)[^\s\"';|&<>()]*")


def _spellings(texts: List[str]) -> List[str]:
    """The texts, and each with the paths in it written plainly (`/etc/../etc/shadow` is `/etc/shadow`, `a//b` and `a/./b` are `a/b`)."""
    out = list(texts)
    for text in texts:
        if "/." in text or "//" in text:
            plain = _DOTS.sub(lambda found: posixpath.normpath(found.group(0)) if found.group(0).strip() else found.group(0), text)
            if plain != text:
                out.append(plain)
    return out


_GLOB_CHARS = re.compile(r"[*?\[]")
_WORDS = re.compile(r"[^\s\"';|&<>()=,]+")
_MAX_GLOBS = 2000  # a line with more glob words than this is not read to the end: it is held (pass is strict; K9: past 40 the old cap passed the rest unread)


_BRACKET = re.compile(r"\[[^\]]*\]")
_ESCAPED = re.compile(r"\[[*?\[]\]")  # a wildcard character the shell takes as itself, as `_text_line` writes it
_SELF_GLOBBING = frozenset(["find", "fd", "rg", "git", "tar", "rsync", "zip"])  # programs that read a quoted pattern as file names themselves (`find ~ -name '.*'`)
_GLOB_OPTION = re.compile(r"(?:^|\s)--?(?:include|exclude|glob|g)\b")
# `walk` followed by a dash is a name, no call (`cd ~/temp/walk-A`: K9); every other name keeps main's word boundary (`fast-glob`, `1-Dir['.*']`)
_CODE_GLOBS = re.compile(r"\b(?:i?glob|rglob|fnmatch|listdir|scandir|readdir(?:Sync)?|opendir|Dir)\b|\bwalk\b(?!-)")
# K9: a line made only of these programs neither expands nor runs any text it is given, so a pattern in its quotes is text even with a letter (`grep -o "N'[A-Za-z_]*'"`). Any `$`, backtick, `#`, here-document or other program: not such a line.
_TEXT_ONLY = frozenset("cd cat grep egrep fgrep ls head tail wc sort uniq cut tr nl".split())
_TEXT_LINE_BREAKERS = re.compile(r"[$`#]|<<|[<>]\(")
_FILE_OPTION = re.compile(r"^(?:--?\S*(?:inc|exc|glob)|-[A-Za-z]*g)", re.IGNORECASE)  # options of a text line that may read a pattern as file names


def _part_counts(part: str, quoted: Callable[[str], bool]) -> bool:
    """Whether one component of a glob word may decide that it names a file of the list (fix/gate-false-holds, W1-14, W4-20, W8-04). Its letters outside the wildcards and the `[...]` classes decide:
    a letter or a digit counts (`.e*`, `sha*`, `id_rs?`, `.[e]nv`); nothing at all never counts (`*`, `[a-zA-Z_]*`); only marks (`.*`, `_[a-z]*`) count where the shell expands them (`cat .*`, `cat ~/.*/credentials`),
    not in a pattern in quotes (`grep -c '.*'`, `sed 's/: .*/x/'`, `re.sub(r": .*", ...)`): `quoted` says that of the component."""
    literal = _BRACKET.sub("", part).replace("*", "").replace("?", "")
    if re.search(r"[A-Za-z0-9]", literal):
        return True
    if not literal:
        return False
    return not quoted(part)


@functools.lru_cache(maxsize=8)
def _quoted_mask(command: str) -> Tuple[str, Tuple[bool, ...], bool]:
    """The line with `\\` as `/` (as the rules read it, same length), which of its characters stand inside quotes, and whether the shell puts something into the line (a `$` outside single quotes)."""
    mask: List[bool] = []
    quote = ""
    expands = False
    index = 0
    while index < len(command):
        char = command[index]
        if quote == "'":
            mask.append(True)
            quote = "" if char == "'" else quote
        elif char == "\\" and index + 1 < len(command):
            mask += [bool(quote), True]
            index += 2
            continue
        elif quote == '"':
            mask.append(True)
            expands = expands or char == "$"
            quote = "" if char == '"' else quote
        else:
            mask.append(char in "'\"")
            quote = char if char in "'\"" else ""
            expands = expands or char == "$"
        index += 1
    return command.replace("\\", "/"), tuple(mask), expands


@functools.lru_cache(maxsize=8)
def _quotes_protect(command: str) -> bool:
    """Whether quotes keep a pattern from the shell anywhere in this POSIX line: not when the shell puts something into the line (`$`), when a program of the line reads a quoted pattern as file names itself
    (`find -name '.*'`, `--include`), when a shell or a runner is given text, or when code lists files itself. Read once per line (K9: a long line has hundreds of patterns)."""
    text, _mask, expands = _quoted_mask(command)
    if expands or _GLOB_OPTION.search(text) or external.nested(command):
        return False  # `nohup bash -c 'cat .*'`: a string a shell is given is a line of its own
    for segment in split_segments(command):
        head = next((item for item in segment if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", item)), "")
        if not head:
            continue
        if shellwords.name(head) in _SELF_GLOBBING or shellwords.name(head) in _RUNNERS or shellwords.family(head) in ("shell", "power", "cmd"):
            return False  # a shell given a string (`bash -c 'cat .*'`) expands what is quoted here
        if shellwords.is_interpreter(head) and _CODE_GLOBS.search(text):
            return False  # code that lists files itself (`glob.glob('~/.*')`)
    return True


def _only_in_quotes(word: str, command: str) -> bool:
    """Whether the glob `word` (or a component of one) stands in this POSIX line only inside quotes, where the shell does not expand it (`_quotes_protect`). Not so when it is not written in the line at all (a variable put it there)."""
    if not _quotes_protect(command):
        return False
    text, mask, _expands = _quoted_mask(command)
    found, at = False, text.find(word)
    while at != -1:
        if not all(mask[at:at + len(word)]):
            return False
        found = True
        at = text.find(word, at + 1)
    return found


def _comp_could_match(word: str, entry: str) -> bool:
    """Could the glob `word` (one component of a path) name `entry` (one component of an entry of the list; it may hold `*`)? An entry with a `*` is tried with the star as nothing and as one letter."""
    low, name = word.lower(), entry.lower()
    if "*" not in name:
        return fnmatch.fnmatchcase(name, low)
    return any(fnmatch.fnmatchcase(name.replace("*", fill), low) for fill in ("", "x"))


def _wildcard_hit(word: str, quoted: Callable[[str], bool] = lambda _part: False) -> Optional[str]:
    """The entry of the sensitive-file list that a glob word could name (`/etc/sha*` -> `/etc/shadow`, `.e*` -> `.env`, `~/.a*/credentials` -> `.aws/`), or None. Which components may decide: `_part_counts`.
    `quoted`: whether a component stands only inside quotes of a POSIX line (`_only_in_quotes`)."""
    parts = [item for item in word.replace("\\", "/").split("/") if item]
    if not parts or not _GLOB_CHARS.search(word):
        return None
    for entry in SENSITIVE_FILES:
        pieces = [item for item in entry.rstrip("/").split("/") if item]
        for start in range(0, len(parts) - len(pieces) + 1):
            run = parts[start:start + len(pieces)]
            if all(_comp_could_match(one, two) for one, two in zip(run, pieces)) and any(_part_counts(one, quoted) for one in run):
                if entry.startswith("/") and start != 0 and not word.startswith("/"):
                    continue
                return entry
    return None


def _text_line(command: str) -> Optional[str]:
    """K9: a POSIX line of `_TEXT_ONLY` programs and nothing else, with its quotes taken away and every wildcard character that stood in quotes written `[*]`: the shell takes it as itself.
    None for any other line, for one this cannot read to the end (a quote left open), and for a `\\` outside single quotes (`cat \\'; sh -c '...'`: the shell and `split_segments` may read it apart)."""
    if _TEXT_LINE_BREAKERS.search(command):
        return None
    out: List[str] = []
    bare: List[str] = []
    quote = ""
    for char in command:
        if char == "\\" and quote != "'":
            return None
        if char in "'\"" and quote in ("", char):
            quote = "" if quote else char
            continue
        if not quote and char == "[":
            return None  # `cat .e[n"*"]v`: a quoted character in a class the shell still expands
        bare.append(char)
        out.append(f"[{char}]" if quote and char in "*?[" else char)
    if quote or external.nested(command):
        return None
    plain = "".join(bare)
    if _GLOB_OPTION.search(plain) or any(_FILE_OPTION.match(word) for word in plain.split()):
        return None  # `grep -r "--include=.env*"`, `--incl=`, `-rg`: an option that reads a pattern as names, however it is quoted or shortened
    for segment in split_segments(command, plain=True):
        if segment and (shellwords.name(segment[0]) not in _TEXT_ONLY or re.search(r"[/\\]", segment[0])):
            return None  # `./cat '.e*'`: a program of the folder named like a text program
    return "".join(out)


def sensitive_glob(command: str, posix: bool = False) -> Optional[str]:
    """The reason (a message) when a glob word of this command could name a file of the sensitive-file list (`cat /etc/sha*`, `cat .e*`): held, as the file written out is (1.9.4 review, 10).
    `posix`: the line is run by a POSIX shell, which does not expand a pattern in quotes (PowerShell does, for the `-Path` of its commands): only then may a quoted pattern of marks (`grep -c '.*'`) pass, and a quoted
    pattern with a letter only on a line of text programs (`_text_line`)."""
    seen = 0
    plain = _text_line(command) if posix else None
    command = _without_data(command)
    for text in terminal.texts(plain if plain is not None else command):
        for word in _WORDS.findall(text):
            if not _GLOB_CHARS.search(_ESCAPED.sub("", word)):
                continue
            seen += 1
            if seen > _MAX_GLOBS:
                return messages.text("gate.list.globs", count=_MAX_GLOBS)
            strict = not posix or plain is not None
            entry = _wildcard_hit(word, (lambda _part: False) if strict else (lambda part: _only_in_quotes(part, command)))
            if entry and not _TEMPLATE.search(word.rstrip("/")):
                return messages.text("gate.list.sensitive", name=f"{word} -> {entry.strip('/')}")
    return None


_DATA_SINKS = frozenset(["cat", "tee"])
_DATA_LINE = _TEXT_ONLY | frozenset("tee mkdir echo printf touch cp mv rm ln chmod true test [ pwd date diff".split())  # programs that run no file a here-document wrote (`harness`: only `_DATA_HARNESS`)
_DATA_HARNESS = frozenset([("task", "deliver"), ("task", "diff")])  # what an agent runs right after it wrote its TASK.md; they run nothing. Add one here only after a look at its code
_HERE = re.compile(r"(?<!<)<<(?!<)")
_TAG = re.compile(_HERE.pattern + r"-?[ \t]*(?:\0|[A-Za-z_][\w.-]*)(?=[ \t\n;&|<>)]|$)")  # over the text of `shellwords.bare`: a tag in quotes is `\0`; one with more glued to it (`<<EOF'x'` ends at `EOFx`, a `\r` too) is none
_STREAMS = re.compile(r"[12]>&[12](?=[\s;|)]|$)")  # `2>&1`: its `&` ends no command
_SHELL_SETS = re.compile(r"(?:PATH|PROMPT_COMMAND|BASH_ENV|ENV|PS\d|(?:LD|DYLD)_\w+)=")  # a variable that makes the shell run another program, or one later
_RUNS_TEXT = re.compile(r"\$\(|`|<\(|>\(")
_RUNNERS = frozenset(["source", ".", "eval", "exec", "xargs"])


def _without_data(command: str) -> str:
    """The line without the text of a here-document that is only data (fix/gate-false-holds, W1-14, W8-04): one given to `cat` or `tee` to be written to a file or shown (`cat > NOTES.md <<'EOF'` with `**Chain`,
    `.pem` or `.*\\.csv` in its prose names no file). The whole line is read as before when a body is not only data: the shell puts the output of a command into it (an unquoted tag and a `$(`), the command
    hands it on (`cat <<EOF | sh`), the line runs text (`$(...)`, backticks, `<(...)`) or starts an interpreter or a shell that could run the file just written (`sh run.sh`, `python3 x.py`, `source`).
    Nor when it is not sure that the shell sees the same here-document: a `<<` in a comment or in quotes a shell reads another way (`shellwords.bare`), a tag with more glued to it, a body whose last line ends in a
    backslash (joined with the end line by `join_lines`, not by the shell): the lines after it are commands then."""
    if "<<" not in command:
        return command
    try:
        plain, bodies = external._heredocs(external.join_lines(command))  # noqa: SLF001
        line = (shellwords.bare(plain) or ("", []))[0]
        tags = list(_TAG.finditer(line))
        if not bodies or not len(tags) == len(bodies) == len(_HERE.findall(line)) or _RUNS_TEXT.search(plain) or external.join_lines(external._heredocs(command)[0]) != plain:  # noqa: SLF001
            return command
        for segment in split_segments(_STREAMS.sub("", plain)):
            words = segment[next((at for at, word in enumerate(segment) if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", word)), len(segment)):]
            if any(_SHELL_SETS.match(word) for word in segment[:len(segment) - len(words)]):
                return command
            if not words or (words[0] == "harness" and tuple(words[1:3]) in _DATA_HARNESS):
                continue
            if words[0] not in _DATA_LINE or (words[0] == "sort" and any(word.startswith("--co") for word in words)):  # the bare name: `./cat` is another program; `sort --compress-program=./x` runs x
                return command  # K9 review: a program not known to leave a file alone may run the one just written (`./x`, `sed -f`, `sqlcmd -i`)
        kept: List[str] = []
        for tag, (body, expands) in zip(tags, bodies):
            left = max(line.rfind(char, 0, tag.start()) for char in ";&|(\n") + 1
            right = min([at for at in (line.find(char, tag.end()) for char in ";&|\n") if at != -1] or [len(line)])
            words = line[left:tag.start()].split()
            head = next((word for word in words if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", word)), "")
            piped = line[right:right + 1] == "|" and line[right + 1:right + 2] != "|"
            if piped or shellwords.name(head) not in _DATA_SINKS or (expands and _RUNS_TEXT.search(body)):
                kept.append(body)
        return "\n".join([plain] + kept)
    except Exception:  # noqa: BLE001 - pass is strict: the line is read whole
        return command


def sensitive(command: str) -> Optional[str]:
    """The reason (a message) when a word of this command is on the sensitive-file list, or None. The command is read as the write rules read it: `\\` as `/`, the quotes taken away, the variables the line sets put in."""
    for text in _spellings(terminal.texts(_without_data(command))):
        for regex in _SENSITIVE:
            found = regex.search(text)
            if found and found.group(0).strip("/ \t") and not _TEMPLATE.search(found.group(0).rstrip("/")):
                return messages.text("gate.list.sensitive", name=found.group(0).strip().strip("/") or found.group(0))
    return None


# --- A5, A12: code and arguments that hide a command ---------------------------------------------------------------------------------------------------------------------------------------------
_LITERAL = re.compile(r"""[rRbBuUfF]{0,2}(\"\"\"|'''|"|'|`)((?:\\.|(?!\1).)*?)\1""", re.DOTALL)
_LIST = re.compile(r"""[\[(]\s*((?:[rRbBuUfF]{0,2}(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')\s*,\s*)+[rRbBuUfF]{0,2}(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'))\s*,?\s*[\])]""", re.DOTALL)
# A call that starts another program, and what follows its `(`. A string written out in the call can be read; anything else (a variable, a join, a call of another function) cannot.
_LAUNCH = re.compile(
    r"\b(?:os\.(?:system|popen|exec[lv]p?e?|spawn[lv]p?e?|startfile)|subprocess\.\w+|pty\.spawn|commands\.getoutput|(?:Popen|check_output|check_call|getoutput|execSync|execFileSync|spawnSync|execFile|exec|spawn|fork|system|popen)(?=\s*\())\s*\(\s*"
    r"|\b(?:system|exec)\s+(?=[^\s(\"'`\[])",
)
_STRING_START = re.compile(r"""[\[(]?\s*[rRbBuUfF]{0,2}["'`]""")
_DECODERS = re.compile(r"\b(?:b64decode|decodebytes|unhexlify|fromCharCode|fromhex|atob|from_base64|unpack)\b|Buffer\.from\(", re.IGNORECASE)
_CODE_FAMILIES = ("python", "node", "ruby")
MAX_LINES = 40
MAX_DEPTH = 2


def _unescape(text: str) -> str:
    return text.replace("\\n", "\n").replace("\\'", "'").replace('\\"', '"').replace("\\\\", "\\")


def _literals(code: str, depth: int = 0) -> List[str]:
    found: List[str] = []
    for item in _LITERAL.finditer(code):
        inner = _unescape(item.group(2))
        if inner.strip():
            found.append(inner)
            if depth + 1 < MAX_DEPTH and re.search(r"[\"'`]", inner):
                found.extend(_literals(inner, depth + 1))
    return found


def _code_lines(code: str) -> Tuple[List[str], str]:
    """`(lines, why)`: the command lines the code writes out as text (`why` is a message when the code starts a program in a way it does not write out)."""
    lines: List[str] = []
    every = _literals(code)
    lines.extend(every)
    for item in _LIST.finditer(code):
        words = [_unescape(match.group(2)) for match in _LITERAL.finditer(item.group(1))]
        lines.append(" ".join(words))
    if len(every) > 1:
        lines.append(" ".join(every))
        lines.append("".join(every))
        for start in range(len(every) - 1):  # neighbours joined: `'/etc/' + 'shadow'`, `'http://localhost:' + '8765/api/x'` (1.9.4 review, 9 and 10)
            lines.append("".join(every[start:start + 2]))
            lines.append("".join(every[start:start + 3]))
    why = ""
    for item in _LAUNCH.finditer(code):
        if not _STRING_START.match(code, item.end()):
            why = messages.text("gate.list.inline_unreadable")
            break
    if not why and _DECODERS.search(code) and _LAUNCH.search(code):
        why = messages.text("gate.list.inline_unreadable")
    return [line for line in dict.fromkeys(lines) if line.strip()][:MAX_LINES], why


_START_FLAGS_WITH_VALUE = ("verb", "workingdirectory", "windowstyle", "redirectstandardinput", "redirectstandardoutput", "redirectstandarderror", "credential", "environment", "inputobject")
_START_SWITCHES = ("wait", "passthru", "nonewwindow", "usenewenvironment", "loaduserprofile", "whatif", "confirm")
_START_NAMES = ("start-process", "saps")


def _flag_is(flag: str, name: str, least: int = 1) -> bool:
    flag = flag.lstrip("-").lower()
    return len(flag) >= least and name.startswith(flag)


def _started(tokens: List[str]) -> Tuple[List[str], str]:
    """The line a `Start-Process` starts, and a reason when it names the program or the arguments in a way that cannot be read."""
    at = head_index(tokens)
    if at is None or shellwords.name(tokens[at]) not in _START_NAMES:
        return [], ""
    program, arguments, index = "", [], at + 1
    positional = 0
    unread = False
    while index < len(tokens):
        word = tokens[index]
        if word.startswith("-") and len(word) > 1 and not word[1].isdigit():
            flag = word.split(":", 1)[0]
            if _flag_is(flag, "filepath", 2):
                program = tokens[index + 1] if index + 1 < len(tokens) else ""
                index += 2
                continue
            if _flag_is(flag, "argumentlist", 1) or flag.lower() == "-args":
                index += 1
                while index < len(tokens):
                    arguments.extend(piece for piece in tokens[index].split(",") if piece)
                    more = tokens[index].endswith(",")
                    index += 1
                    if not more:
                        break
                continue
            if any(_flag_is(flag, name, 2) for name in _START_FLAGS_WITH_VALUE):
                index += 2
                continue
            if any(_flag_is(flag, name, 2) for name in _START_SWITCHES):
                index += 1
                continue
            unread = True  # a parameter this reading does not know: what it does to the call is not known
            index += 1
            continue
        if positional == 0 and not program:
            program = word
        else:
            arguments.extend(piece for piece in word.split(",") if piece)
        positional += 1
        index += 1
    if not program:
        return [], messages.text("gate.list.start_unreadable")
    words = [program] + arguments
    flat = [program] + [part for item in arguments for part in item.split()]
    if shellwords.is_interpreter(program) and shellwords.family(program) in ("shell", "power", "cmd"):  # 1.9.4 review (7): a shell given an encoded command or a script file by `Start-Process` is read nowhere else: held, as `powershell -EncodedCommand` is
        if shellwords.encoded(flat, 0) or shellwords.interp(flat, 0)[0] == "script":
            return [" ".join(words)], messages.text("gate.list.start_unreadable")
    if unread or any(_dynamic(word) for word in words):
        return [" ".join(words)], messages.text("gate.list.start_unreadable")
    return [" ".join(words)], ""


def _dynamic(word: str) -> bool:
    """A word that is built at run time: `$x`, `$(...)`, `%X%`. A `$` in it is enough: the gate does not tell a quoted `'$'` from a variable here."""
    return "$" in word or bool(re.search(r"%\w+%", word))


def hidden_lines(command: str) -> Tuple[List[str], str]:
    """`(lines, why)`: every command line hidden in code (`python -c`, `node -e`, `ruby -e`, `perl -e`) or in the arguments of `Start-Process` that the line runs, in the line itself, in the readings of it (`readings.of`) and in the
    command strings of the shells it starts; `why` is a message when something of the kind cannot be read to the end (the caller holds the line)."""
    lines: List[str] = []
    reasons: List[str] = []
    seen = set()
    texts = list(readings.of(command))
    for text in list(texts):
        try:
            texts.extend(external.nested(text))
        except Exception:  # noqa: BLE001 - the line is still read as written, and held: what could not be read is not passed (1.9.4 review, 10)
            reasons.append(messages.text("gate.list.unreadable"))
    for text in dict.fromkeys(texts):
        if text in seen:
            continue
        seen.add(text)
        try:
            segments = split_segments(text)
        except Exception:  # noqa: BLE001
            reasons.append(messages.text("gate.list.unreadable"))
            continue
        for tokens in segments:
            at = head_index(tokens)
            if at is None:
                continue
            if shellwords.is_interpreter(tokens[at]) and shellwords.family(tokens[at]) in _CODE_FAMILIES:
                kind, index = shellwords.interp(tokens, at)
                if kind == "code" and index is not None and index + 1 < len(tokens):
                    code_lines, why = _code_lines(tokens[index + 1])
                    lines.extend(code_lines)
                    if why:
                        reasons.append(why)
            else:
                started, why = _started(tokens)
                lines.extend(started)
                if why:
                    reasons.append(why)
    return [line for line in dict.fromkeys(lines) if line.strip()][:MAX_LINES], (reasons[0] if reasons else "")


# --- 1.9.4 review (8): a delete through the API of a language -----------------------------------------------------------------------------------------------------------------------------------
_DELETE_CALL = re.compile(
    r"\b(?:shutil\.rmtree|rmtree|os\.(?:rmdir|removedirs|remove|unlink)|pathlib\.Path|(?:fs|fsp|fs\.promises)\.(?:rmSync|rmdirSync|unlinkSync|rm|rmdir|unlink)|rmSync|rmdirSync|unlinkSync|FileUtils\.(?:rm_rf|rm_r|rm_f|rm|remove_dir|remove_entry)|File\.delete|Dir\.(?:rmdir|delete|unlink)|\.unlink|\.rmdir|os\.RemoveAll)\s*\(\s*(?P<arg>[^)]*)",
    re.IGNORECASE,
)
_SYSTEM_LITERAL = re.compile(
    r"^(?:/|~|\$home|[a-z]:[/\\]?|/(?:etc|usr|bin|sbin|lib|lib32|lib64|boot|dev|proc|sys|var|opt|root|home|srv|run|system|library|applications|users|private(?:/(?:etc|var|tmp))?|volumes)|[a-z]:[/\\](?:windows|program files(?: \(x86\))?|programdata|users))[/\\]?\*?$",
    re.IGNORECASE,
)
_ARG_LITERAL = re.compile(r"""^[rRbBuU]?(["'])((?:\\.|(?!\1).)*)\1""")


def api_deletes(command: str) -> Optional[Tuple[str, str]]:
    """`("deny", why)` or `("ask", why)` when code the line runs with `-c` or `-e` deletes files through the API of its language (`shutil.rmtree`, `os.rmdir`, `os.remove`, `fs.rmSync`...), else None. The root, the home folder, a drive and a system folder
    written out as the path are refused, like `rm -rf /`; any other delete waits for a person, like `rm` (a path built at run time is not read: it waits too)."""
    verdict: Optional[Tuple[str, str]] = None
    for text in dict.fromkeys(readings.of(command)):
        try:
            segments = split_segments(text)
        except Exception:  # noqa: BLE001 - `hidden_lines` holds a line that cannot be split
            continue
        for tokens in segments:
            at = head_index(tokens)
            if at is None or not shellwords.is_interpreter(tokens[at]) or shellwords.family(tokens[at]) not in _CODE_FAMILIES:
                continue
            kind, index = shellwords.interp(tokens, at)
            if kind != "code" or index is None or index + 1 >= len(tokens):
                continue
            for call in _DELETE_CALL.finditer(tokens[index + 1]):
                literal = _ARG_LITERAL.match(call.group("arg").strip())
                if literal and _SYSTEM_LITERAL.match(_unescape(literal.group(2)).strip()):
                    return "deny", messages.text("gate.list.api_delete_system")
                verdict = verdict or ("ask", messages.text("gate.list.api_delete"))
    return verdict


# --- B3: a here-string sent into a program that reads statements ------------------------------------------------------------------------------------------------------------------------------------
READERS = ("sqlcmd", "osql", "psql", "mysql", "sqlite3", "sqlplus")  # programs that read statements from their input
_WRITES = re.compile(r"\b(?:drop|truncate|delete|update|insert|alter|create|merge|exec|execute|grant|revoke|shutdown)\b", re.IGNORECASE)
MAX_READERS = 20  # a line names a reader of statements this many times at most before the rest is not read: the line is held by the rules that read it
_HERE_STRING = re.compile(r"@['\"]")
_READER = re.compile(r"(?<![\w.-])(?:" + "|".join(READERS) + r")(?:\.exe)?(?![\w-])", re.IGNORECASE)


def reader_fed(command: str) -> Optional[str]:
    """The reason (a message) when a statement that writes or destroys is sent into a program that reads statements in a here-string (PowerShell `@'...'@ | sqlcmd`, bash `sqlcmd <<< "..."`), or None. A statement that only reads, a
    text that is piped (`echo '...' | sqlcmd`) or a here-document, or a text the line does not show, is not decided here (the rules of the tool packs hold it)."""
    for text in readings.of(command):
        for count, reader in enumerate(_READER.finditer(text)):
            if count >= MAX_READERS:
                break
            before = text[:reader.start()]
            rest = text[reader.end():]
            piped = before.rstrip().endswith("|") and bool(_HERE_STRING.search(before))  # a PowerShell here-string (`@'...'@`, `@"..."@`) piped in
            word = "<<<" in rest  # a bash here-string
            if not (piped or word):
                continue
            if _WRITES.search(before if piped else rest):
                return messages.text("gate.list.reader_fed", program=reader.group(0).lower())
    return None


# --- A14: a program named by an expression ----------------------------------------------------------------------------------------------------------------------------------------------------
_CALL = re.compile(r"(?:^|(?<=[;|\n({]))[ \t]*(?:&|\.(?=[ \t]))[ \t]*", re.MULTILINE)
_PLAIN_TARGET = re.compile(r"""(?:"[^"$`(]*"|'[^']*'|[^\s"'$`(){}@+%;|&<>,]+)(?=\s|$|[;|)])""")


def _plain_word(value: str) -> bool:
    return bool(_PLAIN_TARGET.match(value.strip()))


def call_expression(command: str) -> Optional[str]:
    """The reason (a message) when the program of a command is named by an expression the gate cannot read to a name (1.9.4 review, blocker 2, A14): the call operator `&` (or `.`) followed by a `(...)`, a `$x`, a string that is joined (`& ("g"+"it") push`), or an
    alias whose value is such an expression. `(Get-Command git)` with a literal name is first written as `git` (`readings.of`), so it is judged as that program and is no reason to hold. A script block (`& { ... }`) is read as the commands in it (`readings.blocks`)."""
    for text in readings.of(command):
        if readings.resolve_commands(text) != text:
            continue  # a `(Get-Command git)` in it is read in the reading with the name written out
        for found in _CALL.finditer(text):
            rest = text[found.end():]
            if not rest.strip() or rest.startswith("{"):
                continue
            if not _plain_word(rest):
                return messages.text("gate.list.call_expression")
        if not re.search(r"alias|\bsal\b|\bnal\b", text, re.IGNORECASE):  # the patterns that find a definition are slow on a long run of white space: a line with no such word has none
            continue
        for _name, value in readings.definitions(text):
            if not _plain_word(value) and not re.match(r"[\w.-]+(?:\s|$)", value):
                return messages.text("gate.list.call_expression")
    return None


# --- A11: a change of rights that opens a file to others ---------------------------------------------------------------------------------------------------------------------------------------
_MODE = re.compile(r"[0-7]{1,4}")
_CHMOD_FLAGS = frozenset(["-R", "-v", "-f", "-c", "-h", "-H", "-L", "-P", "--recursive", "--verbose", "--changes", "--silent", "--quiet", "--no-dereference", "--preserve-root"])
_CLAUSE = re.compile(r"([ugoa]*)([-+=])([rwxXstugo]*)")


def _opens(mode: str) -> bool:
    """Does this `chmod` mode give write to the group or to others, or set the setuid, setgid or sticky bit? A mode the gate cannot read is taken as one that does."""
    if _MODE.fullmatch(mode):
        value = int(mode, 8)
        return bool(value & 0o7000 or (value >> 3) & 2 or value & 2)
    for clause in mode.split(","):
        found = _CLAUSE.fullmatch(clause)
        if not found:
            return True
        who, operator, perms = found.groups()
        if operator != "-" and set(perms) & set("st"):
            return True  # setuid, setgid, sticky
        if operator != "-" and (not who or set(who) & set("goa")) and "w" in perms:
            return True
        if operator == "=" and (not who or set(who) & set("goa")) and set(perms) & set("ugo"):
            return True  # `g=u` copies the owner's rights, write included
    return False


def rights_change(command: str) -> Optional[str]:
    """The reason (a message) when a `chmod` of the line opens a file to others (A11: `chmod 777`, `chmod o+w`, `chmod u+s`), or None. `chmod +x` and `chmod 644` pass."""
    try:
        segments = split_segments(command)
    except Exception:  # noqa: BLE001
        return None
    for tokens in segments:
        at = head_index(tokens)
        if at is not None and shellwords.name(tokens[at]) in ("install", "mkdir"):  # `install -m 777 a /usr/local/bin/a`, `mkdir -m 777 d` (1.9.4 review, 10)
            for position, word in enumerate(tokens[at + 1:], at + 1):
                mode = word[2:] if re.fullmatch(r"-m.+", word) else word[7:] if word.startswith("--mode=") else (tokens[position + 1] if word in ("-m", "--mode") and position + 1 < len(tokens) else "")
                if mode and _opens(mode):
                    return messages.text("gate.list.rights")
            continue
        if at is None or shellwords.name(tokens[at]) != "chmod":
            continue
        modes = [word for word in tokens[at + 1:] if word != "--" and word not in _CHMOD_FLAGS and not word.startswith("--reference")]
        if not modes or _opens(modes[0]):
            return messages.text("gate.list.rights")
    return None


# --- C1: deleting a file inside the task folder -------------------------------------------------------------------------------------------------------------------------------------------------
_DELETERS = frozenset(["rm", "unlink", "del", "erase", "remove-item", "ri"])
_PLAIN_FLAGS = frozenset(["-f", "-v", "-i", "--force", "--verbose", "-force", "-verbose", "-whatif", "-confirm:$false", "-confirm:false", "--"])
_PATH_FLAGS = frozenset(["-path", "-literalpath", "-lp"])
_GLOB = re.compile(r"[*?\[\]${}`~%<>]")
PERSON_FOLDERS = tuple(tasks.PERSON_DIRS) + (".task",)  # the person's folders of a task and the CLI's own: the agent deletes nothing there by this rule


def task_file_delete(segment: str, task_dir: Optional[Path], cwd: str, nested: bool = False) -> bool:
    """Is this one command (the text between two separators of a line) a delete of explicit files that all lie inside the task folder? Not a folder (`-r`), not a pattern, not the person's folders, and nothing the gate cannot place.
    `nested` (A10): only files in a folder below the task folder (`DEV/...`), not its own files (`REQ.md`, `PLAN.md`, `TASK.md`)."""
    if task_dir is None:
        return False
    try:
        tokens = split_segments(segment)
    except Exception:  # noqa: BLE001
        return False
    if len(tokens) != 1:
        return False
    tokens = tokens[0]
    if not tokens or shellwords.name(tokens[0]) not in _DELETERS:
        return False
    base = Path(cwd) if cwd else task_dir
    root = os.path.realpath(str(task_dir))
    paths: List[str] = []
    index = 1
    while index < len(tokens):
        word = tokens[index]
        low = word.lower()
        if low in _PATH_FLAGS:
            index += 1
            if index >= len(tokens):
                return False
            paths.append(tokens[index])
        elif low in _PLAIN_FLAGS:
            pass
        elif word.startswith("-") and len(word) > 1:
            return False  # `-r`, `-Recurse`, `-Include`, an option this reading does not know
        else:
            paths.append(word)
        index += 1
    if not paths:
        return False
    for path in paths:
        if _GLOB.search(path):
            return False
        absolute = os.path.realpath(os.path.join(str(base), path))
        if absolute == root or not absolute.startswith(root + os.sep):
            return False
        below = absolute[len(root) + 1:].replace(os.sep, "/").split("/", 1)[0].lower()
        if below in PERSON_FOLDERS or os.path.isdir(absolute) or (nested and os.sep not in absolute[len(root) + 1:]):
            return False
    return True


def exempt_for(task_dir: Optional[Path], cwd: str) -> Callable[[str], bool]:
    """The function `terminal.check` is given: says of one command whether the rule that asks about a delete lets it pass (C1)."""
    return functools.partial(_exempt, task_dir, cwd)


def _exempt(task_dir: Optional[Path], cwd: str, segment: str) -> bool:
    return task_file_delete(segment, task_dir, cwd)
