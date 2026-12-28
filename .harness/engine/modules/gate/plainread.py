"""Lines that only read (2.0, the read list). Standard library only.

When the harness would hand a line to a model (`checker` or `assisted` in `gate.json`), a line that only reads is not worth a model call: each command of it is a
known program that reads, with no option that writes or runs another program, and no output into a file. `cd`, plain `NAME=value` words, the harness's own
commands and `mkdir` inside the copy count too. The list is short on purpose: a line it does not know goes on to the model, never to a pass it did not earn.

    `plain(command, root)`  True when every command of the line is on the list.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, List, Optional

from . import harnesscmd, shellwords
from .gitcmd import join_lines, split_segments

# programs that only read or print, whatever their words are (the options that write or run are refused below, per program)
READS = frozenset(
    """ls cat head tail grep egrep fgrep rg wc echo printf pwd cd pushd popd jq sort uniq cut paste tr diff cmp od hexdump file stat du df which type basename
    dirname realpath readlink tree column nl true false test [ sleep whoami id uname printenv md5 md5sum shasum sha1sum sha256sum date find sed awk gawk
    get-content gc get-childitem gci dir select-string sls get-item gi test-path get-location gl write-output write-host measure-object measure
    select-object select sort-object format-table ft format-list fl out-string convertfrom-json convertto-json get-date where-object where foreach-object
    get-itemproperty gp get-filehash get-acl resolve-path rvpa import-csv ipcsv compare-object compare findstr""".split()
)
GIT_READS = frozenset("status log diff show rev-parse ls-files blame grep shortlog describe cat-file ls-tree reflog".split())
_UNSAFE_TEXT = ("$(", "<(", ">(", "<<", "`")
_REDIRECT = re.compile(r"(\d*|&)(>>?|>\|)\s*(&?[^\s;|&)]*)")  # the target ends where the command does (`2>/dev/null; ls`)
_SED_WRITES = re.compile(r"(?:^|[;{}\s/])[wWe](?:\s|$)|(?:^|[;{}\s])[wW]\s*\S")


def _outside(text: str) -> List[bool]:
    """For each character, True when it stands outside quotes (a quote itself does)."""
    out: List[bool] = []
    quote = ""
    for char in text:
        out.append(not quote or char == quote)
        quote = ("" if char == quote else quote) if quote else (char if char in "\"'" else "")
    return out


def _unquoted(text: str) -> str:
    """The text with what is inside quotes taken out (the quotes stay, empty)."""
    return "".join(char for char, kept in zip(text, _outside(text)) if kept)


_WORD_END = "\r\n;&|()<>"
_STUCK = re.compile(r"(?:^|(?<=[\s;&|()<>]))([^\s;&|()<>]*)[<>]")  # the word a redirection is stuck to
_QUOTED_WORD = re.compile(r'(?<!\\)\\"[A-Za-z0-9_%:.,=/+-]*\\"')  # `\"alias\"`: two escaped quotes around letters. Read as two quote characters or as two ends of a string, the words of the line are the same


def misread(text: str) -> bool:
    """True when a shell may read the text another way than this reader does: it is then no plain read. A backslash before a quote with more text behind it (the string ends there for one shell and
    not for another: `dir "D:\\x\\" | ...`), but for a `_QUOTED_WORD` (`grep "\\"alias\\"" x.json`). A backslash outside quotes before a character that ends a command or a word (`find . -name x\\;echo -delete`
    is one command to bash, with `-delete`). A word stuck to a redirection that is no plain stream number (`uniq a "9">x`, `uniq a *>x`: to bash the word is a file `uniq` writes).
    A backslash before a blank is read by `_command` (both ways) and by `_redirects_ok`."""
    text = join_lines(text)
    outside = _outside(text)
    paired = {index for found in _QUOTED_WORD.finditer(text) for index in (found.start(), found.end() - 2)}
    for index, char in enumerate(text):
        if char == "\\" and index not in paired:
            after = text[index + 1:index + 2]
            if (after in ("'", '"') and text[index + 2:].strip()) or (outside[index] and after and after in _WORD_END):
                return True
    for found in _STUCK.finditer(text):
        word = found.group(1)
        bare = word.replace('"', "").replace("'", "")
        if outside[found.end() - 1] and (word == "*" or ((word != bare or not word.isascii()) and (bare.isdigit() or bare == "*"))):
            return True
    return False


def _redirects_ok(text: str, root: Any = None, cwd: str = "") -> bool:
    """No output into a file; with `root`, a plain file inside the workspace is allowed too. The text is read as written and with every redirect written as `>` (`shellwords.plain_redirects`): `>& ~/x` and `>! ~/x`
    write `~/x`, and read as written their file was `&` or `!`, a name inside the workspace."""
    plain = _unquoted(text)
    for reading in dict.fromkeys((plain, shellwords.plain_redirects(plain))):
        for found in _REDIRECT.finditer(reading):
            target = found.group(3)
            if target.endswith("\\"):  # the name goes on behind an escaped blank (`> a\ ../../x`): not read
                return False
            if target not in ("/dev/null", "&1", "&2", "$null", "nul", "NUL") and not (found.group(1) == "&" and target.startswith("/dev/null")) and not (root is not None and _inside(target, root, cwd)):
                return False
    return True


def _inside(word: str, root: Path, cwd: str) -> bool:
    if not word or word.startswith("~") or "$" in word:
        return False
    base = cwd or str(root)
    full = os.path.normcase(os.path.normpath(word if os.path.isabs(word) else os.path.join(base, word)))
    top = os.path.normcase(os.path.normpath(str(root)))
    return full == top or full.startswith(top.rstrip(os.sep) + os.sep)


def _git(words: List[str]) -> bool:
    rest = words[1:]
    while rest and rest[0] in ("-C", "--no-pager", "-P", "--no-optional-locks"):
        rest = rest[2:] if rest[0] == "-C" else rest[1:]
    if not rest:
        return False
    sub, args = rest[0], rest[1:]
    if any(arg.startswith("--output") or _long(arg, "output", "ext-diff") for arg in args):  # also cut short: `--ext`, `--out=x`
        return False
    if sub in GIT_READS:
        return not (sub == "reflog" and args[:1] and args[0] in ("expire", "delete"))
    if sub == "branch":
        return all(arg in ("-a", "-r", "-v", "-vv", "--list", "--show-current", "--all", "--remotes", "--no-color") for arg in args)
    if sub == "remote":
        return all(arg in ("-v", "--verbose", "get-url", "show") or not arg.startswith("-") for arg in args) and (not args or args[0] in ("-v", "--verbose", "get-url", "show"))
    if sub in ("fetch", "merge-base"):  # (A10) the remote-tracking refs, a read: names only, no refspec (`+a:b`), no option that runs a program (`--upload-pack=`)
        return all(arg in ("--is-ancestor", "--all") and sub == "merge-base" or re.match(r"^[\w./@^~][\w./@^~-]*$", arg) for arg in args)
    if sub in ("tag", "stash", "worktree", "config"):
        allowed = {"tag": ("-l", "--list"), "stash": ("list", "show"), "worktree": ("list",), "config": ("--get", "--list", "-l", "--get-all", "--show-origin")}[sub]
        return (not args and sub in ("tag", "worktree")) or (bool(args) and args[0] in allowed)
    return False


_SED_OPTION = re.compile(r"-(?:[nErsuz]+e?|e|-(?:quiet|silent|regexp-extended|expression|null-data|separate|unbuffered|posix|help|version))$")


def _command(words: List[str], root: Path, cwd: str) -> bool:
    """One command of the read list. A word with a backslash is read both ways: as written (PowerShell: `DEV\\a.sql` is a path) and as bash reads it (`-d\\elete` is `-delete`, `a\\ b` is one word).
    An option that writes or runs is found however it is spelled: joined behind other letters (`sort -ro out`), with its value in the same word (`-oout`), or its long name cut short (`--out=x`)."""
    bash: List[str] = []
    glued = False
    for word in words:
        lone = (len(word) - len(word.rstrip("\\"))) % 2 == 1  # an escaped blank came next: bash goes on with the same word
        text = re.sub(r"\\(.)", r"\1", word[:-1] if lone else word)
        if glued:
            bash[-1] += " " + text
        else:
            bash.append(text)
        glued = lone
    return _listed(words, root, cwd) and (bash == words or _listed(bash, root, cwd))


def _long(arg: str, *names: str) -> bool:
    """Is the word one of these long options, whole or cut short (`--out=x` is `--output=x` to a program that takes a name by its start)?"""
    word = arg.split("=", 1)[0]
    return len(word) > 2 and word.startswith("--") and any(name.startswith(word[2:]) for name in names)


# a variable that makes a program on the list run another one, or another program run under its name; `GIT_PAGER=cat` and an empty value only switch the pager off
_STEERS = re.compile(r"(?:PATH|PATHEXT|PAGER|IFS|ENV|BASH_ENV|LESS\w*|GIT_\w*|LD_\w*|DYLD_\w*|RIPGREP_\w*)=", re.IGNORECASE)
_NO_PAGER = re.compile(r"(?:GIT_)?PAGER=(?:cat)?$")
_SYSTEM_FOLDER = re.compile(r"(?:/usr(?:/local)?|/opt/homebrew)?/bin/[^/\\]+$")


def _listed(words: List[str], root: Path, cwd: str) -> bool:
    while words and re.match(r"^[A-Za-z_]\w*=", words[0]):
        if "$" in words[0] or (_STEERS.match(words[0]) and not _NO_PAGER.match(words[0])):
            return False
        words = words[1:]
    if not words:
        return True
    program = shellwords.name(words[0])
    if program.endswith(".exe"):
        program = program[:-4]
    args = words[1:]
    passed = harnesscmd._harness_args(words, 0)
    if passed is not None:
        if passed[:1] == ["wait"] and not any(word.startswith(("--run", "--then", "--ru", "--th")) for word in passed):
            return all(not word.startswith("-") or word in ("--approval", "--job", "--json", "--timeout") for word in passed[1:]) and "$" not in " ".join(passed)  # waiting for a person or a job runs nothing
        return harnesscmd.only_harness(" ".join(shellwords.quote(word) for word in words))
    if re.search(r"[/\\]", words[0]) and not _SYSTEM_FOLDER.match(words[0]):  # `bin/cat`: a file of that name, not the program
        return False
    if program == "git":
        return _git(words)
    if program == "mkdir":
        paths = [arg for arg in args if not arg.startswith("-")]
        return bool(paths) and all(arg in ("-p", "--parents", "-v") for arg in args if arg.startswith("-")) and all(_inside(path, root, cwd) for path in paths)
    if program == "gh":  # (A10) `gh issue list`: a read of the issues, unless it opens a browser
        return args[:2] == ["issue", "list"] and not any(arg.startswith(("-w", "--web")) for arg in args)
    if program == "command":
        return args[:1] == ["-v"]
    if program not in READS:
        return False
    if program == "find":
        return not any(arg in ("-delete", "-exec", "-execdir", "-ok", "-okdir") or arg.startswith("-fprint") or arg == "-fls" for arg in args)
    if program == "sed":
        return all(_SED_OPTION.match(arg) if arg.startswith("-") else not _SED_WRITES.search(arg) for arg in args)  # only the options known to read, whole: `-ni`, `-i.bak`, `-e'w out'`, `--in-p` and `-f prog` are not
    if program in ("awk", "gawk"):
        return not any(mark in " ".join(args) for mark in ("system", "|", ">", "getline")) and not any(re.match(r"-[bcCghLMnNOPrsStV]*[fiEl]", arg) or _long(arg, "file", "include", "exec", "load") for arg in args)  # (A10) `-f prog`, `-i inplace`, also behind letters that take no value (`-bf prog`)
    if program == "sort":
        return not any(re.match(r"-[bdfgiMhnRrVcCmsuz]*o", arg) or _long(arg, "output", "compress-program") or re.match(r"/o(?:u(?:t(?:p(?:ut?)?)?)?)?$", arg, re.IGNORECASE) for arg in args)  # `-o out`, `-ro out`, `-oout`, `--out=x`, `--compress-program`; `/O out` of the Windows program
    if program == "foreach-object":  # `foreach-object Delete` calls the method; the one block that is known is already taken out (`unblocked`)
        return not args
    if program == "file":  # `file -C` writes a compiled magic file
        return not any(re.match(r"-[^-]*C", arg) or _long(arg, "compile") for arg in args)
    if program == "compare":  # the image program writes its third file
        return len([arg for arg in args if not arg.startswith("-")]) <= 2
    if program == "uniq":  # (A10) `uniq in out` writes out
        return len([arg for arg in args if not arg.startswith("-")]) <= 1
    if program == "tree":  # (A10) `tree -o out` writes out
        return not any(re.match(r"-[^-]*o", arg) or _long(arg, "output") for arg in args)  # its one-dash words are all letters: `-ao out` too
    if program == "rg":
        return not any(arg.startswith(("--pre", "--hostname-bin")) for arg in args)
    if program == "date":
        return not any(re.match(r"-[uRjn]*s", arg) or _long(arg, "set") for arg in args)  # `-s`, `-us`, `-s<time>`, `--se=`
    if program in ("printenv", "env"):
        return not args or program == "printenv"
    return True


# (A10) the only script blocks the read list knows, whole: `Where-Object { $_.<Name> -<comparison> <literal> }` and `ForEach-Object { $_.<Name> }`. Any other block is not read
_BLOCKS = re.compile(r"(?<![\w-])(where-object|where|foreach-object)\s*\{\s*\$_\.\w+\s*(?:-(?:eq|ne|gt|ge|lt|le|like|notlike|match|notmatch|ceq|cne|clike|cmatch)\s+(?:-?\d+(?:\.\d+)?|'[^'$`{}]*'|\$true|\$false|\$null)\s*)?\}", re.IGNORECASE)


def _block_ok(found: "re.Match[str]") -> bool:
    return (found.group(1).lower() == "foreach-object") != bool(re.search(r"\s-\w", found.group(0)))  # a filter compares, a ForEach only names


def unblocked(command: str) -> Optional[str]:
    """The line with the two known blocks taken out, or None when it holds any other script block, group or brace."""
    outside = _outside(command)
    blocks = [found for found in _BLOCKS.finditer(command) if outside[found.start()]]  # a `where{...}` that starts inside a string is the string's text, and what it would take out may hold commands
    if any(not _block_ok(found) for found in blocks):
        return None
    for found in reversed(blocks):
        command = command[:found.start()] + found.group(1) + command[found.end():]
    return None if re.search(r"[{}]", _unquoted(command)) else command


def plain(command: Any, root: Any, cwd: str = "") -> bool:
    if not isinstance(command, str) or not command.strip() or len(command) > 4000:
        return False
    command = unblocked(command)
    if command is None:
        return False
    text = join_lines(command)
    if any(mark in text for mark in _UNSAFE_TEXT) or misread(text) or not _redirects_ok(text):
        return False
    try:
        segments = split_segments(text, plain=True)
    except Exception:  # noqa: BLE001 - a line it cannot read is no plain read
        return False
    return bool(segments) and all(_command(words, Path(str(root)), cwd) for words in segments)


_SEARCH = re.compile(r"\s*(?:grep|egrep|fgrep|rg|select-string|sls|findstr)(?:\.exe)?\s", re.IGNORECASE)


def without_patterns(command: str, root: Any) -> str:
    """The line without the quoted words of its searches (`grep -E '"(server|env|kind)"'`: the `|env|` is a pattern, no command). As written when a program of the line is not on the read list
    (it may run the text: `| sh`, `eval`) or the quotes are not plain (`shellwords.bare`). The words of any other program stay: `jq '.|env'` prints the environment, `sed 's|x|env|e'` runs it."""
    found = shellwords.bare(command) if "'" in command or '"' in command else None
    if found is None or not plain(command, root):
        return command
    line, strings = found
    out: List[str] = []
    for part in re.split(r"([;&|()\n])", line):
        words, strings = strings[:part.count("\0")], strings[part.count("\0"):]
        for word in words:
            part = part.replace("\0", "''" if _SEARCH.match(part) else word, 1)
        out.append(part)
    return "".join(out)
