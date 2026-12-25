"""The run of a script is judged (1.7.38, C13 FR 17b, narrowed in FR2 3).

The agent may write a script into its task folder (that is what a task is for) and run it. The gate does not read what a script does when it writes it, and it did not read it when it ran it: a script that rewrites an
engine file or a policy was a way round every guardrail (`helper.py` writes `.harness/engine/modules/gate/pin.py`, then everything passes). A line that runs a script file (`python3 x.py`, `node x.js`, `bash x.sh`,
`pwsh -File x.ps1`, `./x.sh`, `source x.sh`), or code in the line itself (`python3 -c`, `node -e`), is read here.

It is refused when the script WRITES TO a guardrail path: the target of a write (the file `open(..., "w")` opens, what `write_text`, `shutil.copy`, `os.remove`, `fs.writeFileSync`, `Set-Content`, `rm`, `mv`, `tee`, a
redirection names) is a guardrail path, written in it (`.harness/engine/x.py`) or put together in the same expression (`os.path.join(".harness", "engine")`, `".har" + "ness"`, a name the script set a line before). A script
that only reads a guardrail file, that names one in a comment, or that writes somewhere else, runs. This is best effort: a path made at run time from pieces in several statements, a script that imports another, a program
that writes by itself pass this check. `docs/12` says so; the guardrail files themselves are checked against the list the person accepted (`integrity.py`) whatever is run, and that list lies in a folder that is guarded too
(`core/guardrails.py`). The harness's own engine and tests are not read (they are what runs).

It is refused as well when the target is a path only the CLI writes (`gate.json` `cli_owned_paths`, 2026-12-23): a script in the task folder rewrote the task's own `.task/task.json`, opened a connection the person had
not opened and marked the plan approved, while the same write typed in the line or made with a write tool was refused. Nothing checks those files afterwards, so this list is their only guard against a script.
"""

from __future__ import annotations

import functools
import os
import re
import shlex
from typing import Any, Dict, List, Optional, Tuple

from core import guardrails, messages, procenv
from core.paths import cli_command

from . import external
from . import shellvars
from . import shellwords
from .gitcmd import LEADING_KEYWORDS, join_lines, split_segments

MAX_BYTES = 200 * 1024
EXTRA = (r"\.harness\b", r"\.github[\\/]+hooks", r"\.copilot-harness\b", r"HARNESS_INTEGRITY_DIR")  # named whole, even when the policy lists fewer; the folder of the lists the guardrails trust (1.7.38, C13 FR2 11b) too
EXACT = ("AGENTS.md", "Start Harness.command", "Start Harness.cmd")  # file names: the whole name, not a part of a longer one
OWNED_SHORT = (r"\.task",)  # the folder of a task's state, by its name alone: a script in the task folder reaches it by a short path (`.task/task.json`, `Path(__file__).parent / ".task"`). The other places of the list are common words (`REVIEW`, `OUTBOX`): they count by their full path only
SEPARATOR = r"[\\/]+"  # between two names of a path: a script on Windows writes `.vscode\settings.json`
SHOWN = 90  # characters of the write that a refusal quotes
SHELL_SUFFIXES = (".sh", ".bash", ".zsh", ".ps1", ".psm1", ".cmd", ".bat")


def names_of(policy: Dict[str, Any], admin: bool = False, roots: Optional[List[str]] = None) -> "re.Pattern[str]":
    """The guardrail paths as one pattern over the text of a write target: each path of the policy without its `/**`, and the names that are always guarded (`EXTRA`). In an admin session only what stays closed there.
    The programs at the root (`python.exe`...) are named in any folder, `python` and `python3` where the root is meant (`core.guardrails`); `roots` are the full paths of the workspace."""
    return re.compile(_guard_text(policy, admin, roots) or "(?!x)x", re.IGNORECASE)


def owned_text(policy: Dict[str, Any]) -> str:
    """The paths only the CLI writes (`cli_owned_paths`) as the text of one pattern over a write target: each path of the list as it is written from the root, without its `/**` (a `*` is one name: the task's), and
    the names of `OWNED_SHORT`. The same in an admin session: the write tools and the terminal rule refuse these paths there too."""
    parts = list(OWNED_SHORT)
    for path in (policy or {}).get("cli_owned_paths") or []:
        plain = re.sub(r"(?:/\*\*|/\*)$", "", str(path).strip().replace("\\", "/")).strip("/")
        names = [name for name in plain.split("/") if name and not plain.startswith("!")]
        while names and names[0] == "**":  # `**/x`: `x` in any folder
            names = names[1:]
        if "**" in names:  # `a/**/b`: all of `a`. Wider than the list says, and never a pattern that reads a long path in many ways
            names = names[:names.index("**")]
        if names:
            parts.append(SEPARATOR.join(_glob(name) for name in names))
    return "(?<![\\w.-])(?:" + "|".join(parts) + ")(?![\\w.-])"


def _glob(name: str) -> str:
    """One name of a listed path as a pattern: `*` is any text inside the name, `?` one character of it. A name that is `*` alone has one character at least: with none, the separators on its two sides are one run, read
    once for each place to cut it, and a path with 10 000 slashes took 4 s (measured 2026-12-23)."""
    name = re.sub(r"\*+", "*", name)
    if name == "*":
        return "[^\\s\"'\\\\/]+"
    return "".join("[^\\s\"'\\\\/]*" if char == "*" else "[^\\s\"'\\\\/]" if char == "?" else re.escape(char) for char in name)


def _guard_text(policy: Dict[str, Any], admin: bool = False, roots: Optional[List[str]] = None) -> str:
    """The text of the pattern of `names_of`; "" when nothing is guarded."""
    parts: List[str] = [] if admin else list(EXTRA[:2])
    parts += list(EXTRA[2:])
    exact: List[str] = [] if admin else list(EXACT)
    rooted: List[str] = []
    programs: List[str] = []
    for path in (guardrails.admin_locked(policy or {}) if admin else guardrails.guardrail_paths(policy or {})):
        plain = re.sub(r"(?:/\*\*|/\*)$", "", str(path)).strip("/")
        if plain in guardrails.PROGRAM_GUARDRAILS:
            programs.append(plain)
        elif plain in guardrails.ROOT_ONLY_GUARDRAILS:
            rooted.append(plain)
        elif plain and not plain.startswith(("*", "!")) and "*" not in plain:
            (parts if "/" in plain or plain.startswith(".") else exact).append(re.escape(plain).replace("/", SEPARATOR))  # `re.escape` leaves `/` as it is: the old `.replace(r"\/", ...)` changed nothing, and `.vscode\settings.json` in a script was not seen (2026-12-23)
    for folder in guardrails.home_folders():  # a folder `HARNESS_INTEGRITY_DIR` names, written by its full path
        parts.append(re.escape(folder).replace(r"\/", r"[\\/]+"))
    body = "(?:" + "|".join(parts) + ")(?![\\w-])" if parts else ""
    whole = "(?<![\\w.-])(?:" + "|".join(re.escape(item) for item in exact) + ")(?![\\w.-])" if exact else ""
    root = guardrails.root_pattern(rooted, roots or []) if rooted else ""  # files at the root of the workspace: not `src/python`
    program = guardrails.program_pattern(programs) if programs else ""
    return "|".join(item for item in (body, whole, root, program) if item)


# --- reading a text: assignments, expressions, calls ---------------------------------------------------------------------------------------------------------------------------------------------------

_ASSIGN = re.compile(r"^[ \t]*(?:export[ \t]+|const[ \t]+|let[ \t]+|var[ \t]+|local[ \t]+|readonly[ \t]+|declare[ \t]+(?:-\w+[ \t]+)*|\$script:|\$)?([A-Za-z_]\w*)[ \t]*(\+?=|:=)(?!=)[ \t]*(.+?)[ \t]*;?[ \t]*$", re.MULTILINE)
_FOR = re.compile(r"^[ \t]*for[ \t(]+(?:const[ \t]+|let[ \t]+|var[ \t]+)?\$?([\w, \t]+?)[ \t]+(?:in|of)[ \t]+(.+?)[ \t]*[:{;)]?(?:[ \t]*(?:do|then))?[ \t]*$", re.MULTILINE)
_QUOTED = re.compile(r"""'(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*"|`(?:[^`\\]|\\.)*`""")
_LITERAL = re.compile(r"""'((?:[^'\\\n]|\\.)*)'|"((?:[^"\\\n]|\\.)*)"|`((?:[^`\\]|\\.)*)`""")
_IDENT = re.compile(r"\$?\{?\b([A-Za-z_]\w*)\b\}?")
_INSIDE = re.compile(r"\$\{(\w+)\}|\$(\w+)\b|%(\w+)%|\{(\w+)\}")


def _assignments(body: str) -> Dict[str, str]:
    """What the script sets by simple assignments and `for` heads (`BASE = ".harness"`, `P += "/engine"`, `for p in [".harness/engine"]:`): the text on the right of each name, as written. Best effort."""
    found: Dict[str, str] = {}
    for match in _ASSIGN.finditer(body):
        name, operator, value = match.group(1), match.group(2), match.group(3)
        found[name] = (found.get(name, "") + " " + value) if operator == "+=" else value
    for match in _FOR.finditer(body):
        for name in re.split(r"[,\s]+", match.group(1).strip()):
            if name:
                found[name] = found.get(name, "") + " " + match.group(2)
    return found


def _expand(expression: str, assigned: Dict[str, str]) -> str:
    """The expression with the names the script set put in: outside quotes each plain name, inside a quote the forms a string takes names in (`{x}`, `${x}`, `$x`, `%x%`)."""
    text = expression
    for _ in range(4):
        out: List[str] = []
        last = 0
        for quoted in _QUOTED.finditer(text):
            out.append(_IDENT.sub(lambda m: assigned.get(m.group(1), m.group(0)), text[last:quoted.start()]))
            out.append(_INSIDE.sub(lambda m: assigned.get(next(g for g in m.groups() if g), m.group(0)), quoted.group(0)))
            last = quoted.end()
        out.append(_IDENT.sub(lambda m: assigned.get(m.group(1), m.group(0)), text[last:]))
        again = "".join(out)[:4000]
        if again == text:
            break
        text = again
    return text


def _pieces(text: str) -> List[str]:
    return [next(part for part in item if part) if any(item) else "" for item in _LITERAL.findall(text)]


def _named(expression: str, names: "re.Pattern[str]", assigned: Dict[str, str]) -> str:
    """The guardrail path this expression names (written in it, or put together from its own pieces), or "". The pieces are tried joined as they are (`".har" + "ness"`) and with a slash between (`os.path.join(".harness", "engine")`)."""
    for text in (expression, _expand(expression, assigned)):
        found = names.search(text)
        if found:
            return found.group(0)
        for joined in _joins(_pieces(text)):
            found = names.search(joined)
            if found:
                return found.group(0)
    return ""


def _joins(pieces: List[str]) -> List[str]:
    """The ways the pieces of an expression can be joined into one path: each place between two of them may be nothing (`".har" + "ness"`) or a slash (`os.path.join(".harness", "engine")`), and both can be in one expression."""
    if not pieces:
        return []
    if len(pieces) > 8:
        return ["".join(pieces), "/".join(pieces)]
    out = [""]
    for index, piece in enumerate(pieces):
        out = [(item + sep + piece) if index else piece for item in out for sep in (("", "/") if index else ("",))]
    return list(dict.fromkeys(item.replace("//", "/") for item in out))


def _arguments(text: str, at: int) -> Tuple[List[str], int]:
    """The arguments of the call whose `(` stands just before `at` (quotes and brackets kept whole), and where the call ends."""
    args: List[str] = []
    depth, quote, begin, index = 0, "", at, at
    while index < len(text) and index - at < 4000:
        char = text[index]
        if quote:
            if char == "\\":
                index += 1
            elif char == quote:
                quote = ""
        elif char in "'\"`":
            quote = char
        elif char in "([{":
            depth += 1
        elif char in ")]}":
            if depth == 0:
                args.append(text[begin:index].strip())
                return [item for item in args if item], index + 1
            depth -= 1
        elif char == "," and depth == 0:
            args.append(text[begin:index].strip())
            begin = index + 1
        index += 1
    args.append(text[begin:index].strip())
    return [item for item in args if item], index


def _receiver(text: str, dot: int) -> str:
    """The expression a method is called on, as it stands before the `.` at `dot`: names, dots and brackets back to the start of it."""
    index, depth = dot, 0
    while index > 0:
        char = text[index - 1]
        if char in ")]}":
            depth += 1
        elif char in "([{":
            if depth == 0:
                break
            depth -= 1
        elif depth == 0 and not (char.isalnum() or char in "_.$"):
            if char in "'\"`":
                begin = text.rfind(char, 0, index - 1)
                if begin == -1:
                    break
                index = begin + 1
            else:
                break
        index -= 1
    return text[index:dot]


# --- what writes -----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------

_MODULES = frozenset("io codecs gzip bz2 lzma tarfile os fs fsp promises file fileutils shutil zipfile builtins pathlib".split())
_OPEN = re.compile(r"(?<![\w$.])(?:(?:io|codecs|gzip|bz2|lzma|tarfile|os|fs|fsp|promises|File|zipfile|builtins)\.)?(open|openSync|fopen|ZipFile|TarFile)\s*\(")
_METHOD_OPEN = re.compile(r"\.\s*open\s*\(")
_PATH_METHODS = frozenset("write_text write_bytes unlink rmdir touch chmod lchmod chown mkdir symlink_to hardlink_to truncate".split())
_PATH_MOVES = frozenset("rename replace".split())
_FIRST_ARG_METHODS = frozenset("save to_csv to_json to_excel to_parquet to_pickle to_feather to_hdf savefig savetxt tofile extractall extract".split())
_METHOD = re.compile(r"\.\s*(" + "|".join(sorted(_PATH_METHODS | _PATH_MOVES | _FIRST_ARG_METHODS)) + r")\s*\(")
_FUNCTIONS = (
    "remove unlink rename renames replace rmdir removedirs makedirs mkdir chmod chown lchown lchmod truncate symlink link utime copy copy2 copyfile copyfileobj copymode copystat copytree move rmtree make_archive unpack_archive "
    "write writeFile writeFileSync appendFile appendFileSync createWriteStream rm rmSync rmdirSync unlinkSync renameSync copyFile copyFileSync cp cpSync mkdirSync chmodSync truncateSync symlinkSync linkSync utimes binwrite "
    "delete rm_f rm_rf rm_r mv cp_r touch ln ln_s install safe_unlink mkdir_p remove_entry writeAllText writeAllBytes writeAllLines appendAllText"
).split()
_FUNCTION = re.compile(r"(?<![\w$])(?:os|shutil|fs|fsp|promises|File|FileUtils|IO|Dir|Pathname|\[(?:System\.)?IO\.(?:File|Directory)\]:)\s*[.:]+\s*(" + "|".join(sorted(_FUNCTIONS, key=len, reverse=True)) + r")\s*\(", re.IGNORECASE)
_BARE_FUNCTION = re.compile(r"(?<![\w$])(writeFileSync|appendFileSync|createWriteStream|rmSync|unlinkSync|renameSync|copyFileSync|cpSync|mkdirSync|rmdirSync|truncateSync|chmodSync|symlinkSync|file_put_contents)\s*\(|(?<![\w$.])(unlink|rmdir)\s*\(")
_SHELL_CALL = re.compile(r"(?<![\w$])(?:os\s*\.\s*(?:system|popen|exec\w*|spawn\w*)|subprocess\s*\.\s*\w+|child_process\s*\.\s*\w+|execSync|execFileSync|spawnSync|execFile|system|popen|Popen|check_output|check_call|getoutput)\s*\(")
_CHDIR = re.compile(r"(?:^|[;&|(\s])(?:cd|pushd|chdir|set-location|sl|push-location)[ \t]+(?:/d[ \t]+)?[\"']?([^\s;&|\"')]+)|\b(?:os|process)\s*\.\s*chdir\s*\(([^)]*)\)", re.IGNORECASE)
_ALL_ARGS_SHELL = frozenset(
    "rm rmdir unlink del erase rd remove-item ri shred truncate touch mkdir md chmod chown chgrp attrib icacls setfacl new-item ni set-content sc add-content ac clear-content clc out-file set-itemproperty sp rename-item rni ren rename mv move move-item mi "
    "tee tee-object patch mkfifo mknod export-csv export-clixml expand-archive set-acl".split()
)
_DESTINATION_SHELL = frozenset("cp copy copy-item cpi install rsync xcopy robocopy ln scp".split())
_GIT_WRITES = frozenset("checkout restore reset stash rm mv clean apply am cherry-pick revert switch merge rebase pull".split())
_REDIRECT_OP = re.compile(r"(?<![<>=&\w-])(?:\d?>>?|&>>?|>\|)[ \t]*")
_LINES = re.compile(r"[;\n]|&&|\|\||(?<![&>])&(?![&>])|\|")  # where one command of a text ends (not quote-aware: `shellvars.scan` has turned the separators inside quotes into `FILL`)


def _redirects(line: str) -> List[Tuple[str, str]]:
    """The files a line writes with `>`, `>>`, `1>`, `&>`, `>|`: `(the redirection as written, the file)`. The file is the whole word after the sign, quotes taken away (`"$d"/runtime/x` is `$d/runtime/x`): it ends at white
    space, `;&|<>()` or a backtick outside quotes. One pass over the word, never a pattern that can go back."""
    out: List[Tuple[str, str]] = []
    for found in _REDIRECT_OP.finditer(line):
        end, quote = found.end(), ""
        while end < len(line):
            char = line[end]
            if quote:
                if char == quote:
                    quote = ""
            elif char in "\"'":
                quote = char
            elif char in " \t\n;&|<>)(`":
                break
            end += 1
        word = line[found.end():end].replace('"', "").replace("'", "")
        if word:
            out.append((line[found.start():end].strip()[:SHOWN], word))
    return out


_WRAPPERS = frozenset("sudo env nohup time command exec nice timeout call start builtin xargs watch busybox".split())
_VALUE_OPTIONS = {"curl": ("-o", "--output", "-D", "--dump-header", "--stderr", "-c", "--cookie-jar", "--trace", "--trace-ascii"), "wget": ("-O", "--output-document", "-P", "--directory-prefix", "-o", "--output-file", "-a", "--append-output"),
                  "invoke-webrequest": ("-outfile",), "iwr": ("-outfile",), "invoke-restmethod": ("-outfile",), "irm": ("-outfile",), "start-bitstransfer": ("-destination",)}


def _mode_of(args: List[str], at: int, keyword: str = "mode") -> Optional[str]:
    """The mode argument of an `open`: the keyword form, else the positional one at `at`; None when there is none."""
    for item in args:
        found = re.match(keyword + r"\s*=\s*(.+)$", item)
        if found:
            return found.group(1)
    return args[at] if len(args) > at else None


def _is_write_mode(mode: Optional[str], assigned: Dict[str, str]) -> bool:
    """Does the mode argument of an `open` write? No mode reads; a literal with `w`, `a`, `x` or `+` writes; a mode that is no literal (a variable that cannot be read) is taken as a write."""
    if mode is None:
        return False
    text = _expand(mode, assigned)
    if re.search(r"O_(?:WRONLY|RDWR|APPEND|CREAT|TRUNC)|FileMode\.(?:Create|Append|OpenOrCreate|Truncate)", text):
        return True
    literals = _pieces(text)
    if not literals:
        return bool(text.strip()) and not re.fullmatch(r"None|undefined|null|nil", text.strip())
    return any(re.search(r"[wax+]", item) or item.lstrip().startswith((">", "+<", "|")) for item in literals)


def _shell_writes(text: str, again: bool = True) -> List[Tuple[str, str]]:
    """The writes of the shell commands in a text: `(the command, the words that name what it writes)`. A redirection names its file; `rm`, `mv`, `tee`, `touch`... name all their words; `cp`, `install`, `ln`... their
    destination; `sed -i` and `perl -i` their files; `git checkout` and the like what they are given; `curl -o`, `wget -O`... their file."""
    out: List[Tuple[str, str]] = []
    for whole in shellwords.posix(text) if again else []:  # a POSIX shell takes a backslash away, and with it the new line behind it (`echo x > \` + new line + `<file>` is one command): read that way too
        out.extend(_shell_writes(whole, False))
    plain = shellwords.plain_redirects(text)
    if plain != text:  # `>& x`, `>! x`, `>&| x`, `>; x`, `1<> x`: the same write as `> x`. One reading more: the lines below are read as written
        for line in _LINES.split(plain):
            out.extend(_redirects(line))
    for line in _LINES.split(text.replace(">|", "> ")):
        out.extend(_redirects(line))
        try:
            words = shlex.split(line.replace("\\", "/"), posix=True)  # a Windows path (`.harness\engine\x.py`) keeps its names: its backslash is a separator
        except ValueError:
            words = line.replace("\\", "/").split()
        for _round in range(4):  # `find . -exec cp {} dest \;` runs a command: it is read as one (and no more than four deep)
            if words and words[0].startswith("(") and len(words[0]) > 1:
                words[0] = words[0].lstrip("(")  # `(cd x && ...)`: a group
            while words and (words[0].lower() in _WRAPPERS or words[0] in LEADING_KEYWORDS or words[0] == "(" or re.match(r"^[A-Za-z_]\w*=", words[0]) or re.fullmatch(r"\d+", words[0]) or (words[0].startswith("-") and len(words) > 1)):
                words = words[1:]
            if not words:
                break
            name = os.path.basename(words[0].replace("\\", "/")).lower()
            name = name[:-4] if name.endswith(".exe") else name
            rest = words[1:]
            if name == "find":
                at = next((i for i, item in enumerate(rest) if item in ("-exec", "-execdir", "-ok", "-okdir")), None)
                if at is None:
                    break
                words = [item for item in rest[at + 1:] if item.strip("+;/\\" + shellvars.FILL)]  # the end of the command (`\;` is `/` here, the backslash being read as a separator)
                continue
            positional = [item for item in rest if not item.startswith("-")]
            shown = " ".join(words)[:SHOWN]
            if name in _ALL_ARGS_SHELL:
                out.append((shown, " ".join(rest)))
            elif name in _DESTINATION_SHELL:
                targets = [rest[i + 1] for i, item in enumerate(rest[:-1]) if item.lower() in ("-t", "--target-directory", "-destination", "-dest")]
                out.append((shown, " ".join(targets) if targets else (positional[-1] if positional else "")))
            elif name == "dd":
                out.append((shown, " ".join(item[3:] for item in rest if item.startswith("of="))))
            elif name in ("sed", "perl", "ruby", "gawk", "awk"):
                if any(re.fullmatch(r"-[A-Za-z]*i(?:[A-Za-z]*|[^A-Za-z].*)", item) or item.startswith("--in-place") or item == "inplace" for item in rest):  # `-i`, `-pi`, and with the suffix of the copy it keeps: `-i.bak`, `-pi.orig`
                    out.append((shown, " ".join(rest)))
            elif name == "git":
                word = next((item for item in rest if not item.startswith("-")), "")
                if word in _GIT_WRITES:
                    out.append((shown, " ".join(rest)))
            elif name in _VALUE_OPTIONS:
                wanted = _VALUE_OPTIONS[name]
                targets = [rest[i + 1] for i, item in enumerate(rest[:-1]) if item.lower() in wanted] + [item.split("=", 1)[1] for item in rest if "=" in item and item.split("=", 1)[0].lower() in wanted]
                out.append((shown, " ".join(targets)))
            elif name in ("tar", "unzip", "7z", "7za", "gunzip", "bunzip2", "xz", "unxz"):
                if name != "tar" or any(re.fullmatch(r"-?[a-zA-Z]*x[a-zA-Z]*", item) or item == "--extract" for item in rest[:2]):
                    out.append((shown, " ".join(rest)))
            break
    return [item for item in out if item[1]]


_FIRST_ARG = frozenset(
    "write writefile writefilesync appendfile appendfilesync createwritestream binwrite writealltext writeallbytes writealllines appendalltext truncate chmod chown lchown lchmod utime utimes mkdir makedirs mkdirsync rm rmsync rmdir rmdirsync "
    "unlink unlinksync remove removedirs rmtree delete rm_f rm_rf rm_r touch safe_unlink mkdir_p remove_entry chmodsync truncatesync file_put_contents".split()
)
_LAST_ARG = frozenset("copy copy2 copyfile copyfileobj copymode copystat copytree copyfilesync cp cpsync cp_r install symlink symlinksync link linksync ln ln_s unpack_archive".split())


def _target_args(name: str, args: List[str]) -> str:
    """The arguments of a call that name what it writes: the first for a call that writes or removes one file, the last for a copy or a link (the destination), all for a move (the place it leaves is written too)."""
    lower = name.lower()
    if lower in _FIRST_ARG or lower in ("make_archive",):
        return args[0]
    if lower in _LAST_ARG:
        return args[-1]
    return " ".join(args)


def writes_of(body: str, assigned: Dict[str, str], shell: bool) -> List[Tuple[str, str]]:
    """Every write in a text as `(the write as it stands, the expression that names what it writes)`. `shell`: the text is shell (or PowerShell): its lines are commands, and a redirection writes."""
    out: List[Tuple[str, str]] = []

    def add(start: int, end: int, target: str) -> None:
        out.append((" ".join(body[start:end].split())[:SHOWN], target))

    for match in _OPEN.finditer(body):
        args, end = _arguments(body, match.end())
        mode = _mode_of(args, 1)
        if args and _is_write_mode(mode, assigned):
            perl = any(item.lstrip().startswith((">", "+<", "|")) for item in _pieces(_expand(mode or "", assigned)))  # `open(my $fh, ">", $path)`, `open(FH, ">$path")`: the path comes after
            add(match.start(), end, " ".join(args[1:]) if perl else args[0])
    for match in _METHOD_OPEN.finditer(body):  # `Path(x).open("w")`
        receiver = _receiver(body, match.start())
        if receiver.split(".")[-1].lower() in _MODULES:
            continue
        args, end = _arguments(body, match.end())
        if _is_write_mode(_mode_of(args, 0), assigned):
            add(max(match.start() - len(receiver), 0), end, receiver)
    for match in _METHOD.finditer(body):
        method = match.group(1)
        receiver = _receiver(body, match.start())
        if receiver.split(".")[-1].lower() in _MODULES and method not in _FIRST_ARG_METHODS:
            continue  # `os.unlink(...)`, `shutil.move(...)`: read below, as a function
        args, end = _arguments(body, match.end())
        if method in _FIRST_ARG_METHODS:
            if args:
                add(match.start(), end, args[0])
        elif method in _PATH_METHODS or re.search(r"Path\s*\(|PurePath|pathlib|\bos\.path\b|Pathname", _expand(receiver, assigned)):  # `s.replace(a, b)` on a string is no path
            add(max(match.start() - len(receiver), 0), end, receiver + " " + " ".join(args) if method in _PATH_MOVES or method in ("symlink_to", "hardlink_to") else receiver)
    for pattern in (_FUNCTION, _BARE_FUNCTION):
        for match in pattern.finditer(body):
            args, end = _arguments(body, match.end())
            if args:
                add(match.start(), end, _target_args(match.group(1) or match.group(2) or "", args))
    for match in _SHELL_CALL.finditer(body):  # `os.system("rm -rf .harness/x")`, `subprocess.run(["rm", ".harness/x"])`: the words of the call are a command line
        args, _end = _arguments(body, match.end())
        flat = re.sub(r"[\[\](),]", " ", " ".join(args)).replace("'", " ").replace('"', " ")
        out.extend(_shell_writes(flat))
    if shell:
        out.extend(_shell_writes(body))
    return out


def written_guard(body: str, names: "re.Pattern[str]", shell: bool, in_guard: bool = False) -> Optional[Tuple[str, str]]:
    """`(the guardrail path, the write)` when a text writes to a guardrail path; None when it does not. `in_guard`: the line went into a guardrail folder before it ran the text (`cd .harness/engine && python3 x.py`): any
    write counts, for a short name written there is a guardrail file."""
    assigned = _assignments(body)
    writes = writes_of(body, assigned, shell)
    if not writes:
        return None
    if in_guard:
        return "cd", writes[0][0]
    for shown, target in writes:
        found = _named(target, names, assigned)
        if found:
            return found, shown
    for found in _CHDIR.finditer(body):  # the script goes into a guardrail folder itself and writes there by a short name
        entered = found.group(1) or found.group(2) or ""
        named = _named(entered, names, assigned) if entered else ""
        if named:
            return named, writes[0][0]
    return None


# --- the line ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------

_EXECUTES = external._EXEC_WORDS  # noqa: SLF001 - code that runs what it loads: the file it opens is then a script


def _read(path: str, ctx: "external._Ctx") -> Optional[str]:
    """The text of a script this line runs, looked for as `external._file_state` looks; None when there is none to read (missing, too big, a binary, or the harness's own program and tests)."""
    if not path or path.startswith(("-", "$")) or "$(" in path or path in ("/dev/null", "NUL"):
        return None
    if re.search(r"(?:^|[\\/])\.harness[\\/](?:engine|tests)[\\/]", path):
        return None
    root = procenv.realpath(str(ctx.root)) if ctx.root is not None else ""
    bases = [os.path.join(ctx.cwd or ".", item) for item in reversed(ctx.dirs)] + [ctx.cwd or "", root or "."]
    if ctx.folder is not None:
        bases.append(str(ctx.folder))
    for base in bases:
        try:
            from . import drives as drivegate

            on_drive = drivegate.spot(path, base)
        except Exception:  # noqa: BLE001 - help only: looked at as before
            on_drive = ""
        if on_drive:  # a file on a network drive: read once, with a time limit, never looked at here
            return drivegate.body(on_drive)
        full = os.path.normpath(os.path.join(base or ".", procenv.expanduser(path.replace("\\", "/") if os.sep == "/" and not re.match(r"^[A-Za-z]:", path) else path)))
        if not os.path.isfile(procenv.anchored(full)):  # a relative name is read from the folder the hook's process was in
            continue
        real = procenv.realpath(full)
        if root:
            try:
                inside = os.path.commonpath([real, root]) == root
            except ValueError:
                inside = False
            if inside and os.path.relpath(real, root).replace("\\", "/").startswith((".harness/engine/", ".harness/tests/")):
                return None
        try:
            if os.path.getsize(procenv.anchored(full)) > MAX_BYTES:
                return None
            with open(procenv.anchored(full), "rb") as handle:
                data = handle.read()
        except OSError:
            return None
        return None if b"\0" in data[:8000] else data.decode("utf-8", errors="replace")
    return None


def _is_shell_script(path: str, body: str) -> bool:
    """Are the lines of this script file shell commands? By its suffix; a file with no suffix and a shell on its first line (`#!/bin/sh`) or none at all is."""
    name = path.lower()
    if name.endswith(SHELL_SUFFIXES):
        return True
    if "." in os.path.basename(name):
        return False
    first = body.split("\n", 1)[0]
    return not first.startswith("#!") or bool(re.search(r"\b(?:ba|z|da|k|c)?sh\b|pwsh", first))


def policy_roots(root: Any) -> List[str]:
    """The workspace as a script may say it (normal form), for `names_of`."""
    try:
        from .policy import root_texts
        from pathlib import Path
        return root_texts(Path(str(root)))
    except Exception:  # noqa: BLE001 - the relative ways stay
        return []


def refusal(command: str, root: Any, cwd: str, folder: Any, policy: Dict[str, Any], admin: bool = False) -> Optional[str]:
    """The words of the refusal when the line runs a script file or code that writes to a guardrail path, or to a path only the CLI writes; None when it runs none, or none such. In an admin session only the guardrails
    that stay closed there count; the paths only the CLI writes count there too. Never raises."""
    try:
        if not command.strip() or root is None:
            return None
        owned = owned_text(policy)
        names = re.compile("|".join(item for item in (_guard_text(policy, admin, policy_roots(root)), owned) if item), re.IGNORECASE)  # one reading of a script for both lists

        def said(file: str, hit: Tuple[str, str]) -> str:
            named = in_guard if hit[0] == "cd" else hit[0]
            if re.fullmatch(owned, named, re.IGNORECASE):
                return messages.text("gate.script.owned", file=file, path=named, write=hit[1], command=cli_command())
            return messages.text("gate.script.refused", file=file, path=hit[0], write=hit[1])

        ctx = external._Ctx(root, cwd, hold=True, folder=folder, line=command)  # noqa: SLF001
        in_guard = ""  # the guarded folder the line went into (`cd .harness/engine && ...`), as the line names it
        texts = [text for line in [command] + shellwords.dialects(command) for text in [line] + external.nested(line)]  # a PowerShell escape in the line (`` .harness/eng`ine ``), a backslash at the end of a line: the line is read with each taken away too (1.7.38, C13 FR3)
        for text in list(texts):  # the line with the values it sets put in (hook speed round 3): `d=.harness; python3 -c "open('$d/runtime/x','w')"`
            texts += shellvars.expand(text)[0]
        for text in texts:
            plain, bodies = _heredocs_of(text)
            for tokens in split_segments(plain):
                tokens = external._without_redirects(external._setting_words(tokens))  # noqa: SLF001
                at = external._head_index(tokens)  # noqa: SLF001
                if at is None:
                    continue
                code = None
                if external._is_interpreter(tokens[at]):  # noqa: SLF001
                    kind, index = external._interp(tokens, at)  # noqa: SLF001
                    shell = external._family(tokens[at]) in ("shell", "power", "cmd")  # noqa: SLF001
                    if kind == "code" and index is not None and not shell:
                        code = " ".join(tokens[index + 1:])  # `python3 -c "..."`, `node -e "..."`: the code is read as a script is
                    elif kind == "stdin":
                        for body, _expands in bodies:  # a here-document that the interpreter is given
                            hit = written_guard(body, names, shell, bool(in_guard))
                            if hit:
                                return said(f"{tokens[at]} (here-document)", hit)
                if code is not None:
                    hit = written_guard(code, names, False, bool(in_guard))
                    if hit:
                        return said(" ".join(tokens[at:at + 2]) + " ...", hit)
                for path in external._runs_files(tokens, at, tokens, False):  # noqa: SLF001
                    maybe = path.startswith("?")  # a file a one-liner opens by name: it is a script only when the code runs what it reads
                    path = path[1:] if maybe else path
                    if maybe and not (code is not None and _EXECUTES.search(code)):
                        continue
                    body = _read(path, ctx)
                    if body is None:
                        continue
                    hit = written_guard(body, names, _is_shell_script(path, body), bool(in_guard))
                    if hit:
                        return said(path, hit)
                if external._name(tokens[at]) in ("cd", "pushd", "chdir", "set-location", "sl") and len(tokens) > at + 1:  # noqa: SLF001
                    ctx.dirs.append(tokens[at + 1])
                    in_guard = in_guard or _named(tokens[at + 1], names, {})  # what runs after a `cd` into a guarded folder writes there by short names
    except Exception:  # noqa: BLE001 - the other checks of the gate stand; this one is best effort
        return None
    return None


# --- a write whose target is built at run time (hook speed round 3, red team) -----------------------------------------------------------------------------------------------------------------------------
# `d=.harness; printf x > $d/runtime/x.json`, `cp x "$(echo .harness)"/runtime/`, `cd $d && echo x > state.json`: the target is not written out, so no literal rule of the gate sees the folder. Two readings meet it:
# the variables the line sets are put in (`shellvars.expand`: the line is then read by every rule that reads a line as written, `terminal._texts` and `refusal`), and, here, a write whose target holds a variable, a
# substitution, `%X%` or `$env:X` is refused when a word of that target names a part of a guardrail folder (`core.guardrails.dynamic_hit`). A variable the line does not set (`> $TMPDIR/a`, `> "$out"`) names nothing and passes.
# A target that is a plain value of the environment (`> $OUT`) cannot be told from one that holds the runtime folder: it passes, and `docs/12` says so.

_CD = frozenset("cd pushd chdir set-location sl push-location".split())
_SHELLS = shellwords.SHELL_NAMES | shellwords.POWER_NAMES | frozenset(["cmd"])
_NOT_SHOWN = str.maketrans({shellvars.FILL: " ", shellvars.TICK: "", shellvars.LITERAL: "$"})


def _shown(text: str) -> str:
    return text.translate(_NOT_SHOWN)[:SHOWN]


def _absolute(word: str) -> bool:
    return word.startswith(("/", "~")) or bool(re.match(r"[A-Za-z]:/", word))


def _dynamic_word(word: str) -> bool:
    return shellvars.dynamic(word) or "(" in word or ")" in word  # PowerShell: `(Join-Path $d 'runtime')`


@functools.lru_cache(maxsize=16)
def _heredocs_of(text: str) -> Tuple[str, Tuple[Tuple[str, bool], ...]]:
    """The text without the bodies of its here-documents, and the bodies (`external._heredocs`): read once for a line, as `refusal` and `dynamic_refusal` both ask."""
    plain, bodies = external._heredocs(join_lines(text))  # noqa: SLF001
    return plain, tuple(bodies)


def _enters(line: str, fragments: List[Tuple[str, ...]]) -> bool:
    """Does this command of the line go into a folder (`cd`, `pushd`, `Set-Location`...) that a variable or a substitution names and that holds a guardrail folder?"""
    low = line.lower()
    if not any(name in low for name in ("cd", "pushd", "location", "chdir", "sl")):
        return False
    words = line.split()
    while words and (words[0] in LEADING_KEYWORDS or words[0] in ("(", "{")):
        words = words[1:]
    if not words or words[0].lstrip("(").lower() not in _CD:
        return False
    argument = next((item for item in words[1:] if not item.startswith("-") and item.lower() != "/d"), "")
    return bool(argument) and _dynamic_word(argument) and bool(guardrails.dynamic_hit(argument, fragments))


def _dynamic_in(text: str, fragments: List[Tuple[str, ...]]) -> Optional[Tuple[str, str]]:
    """`(the fragment, the write)` for the first write in a text whose target is built at run time and names a guardrail fragment; `("", "")` when the text could not be read; None when there is none."""
    plain, bodies = _heredocs_of(text)
    sources = [plain]
    if any(word in _SHELLS for word in re.findall(r"[A-Za-z]+", plain.lower())):  # a here-document that a shell is given is code
        sources += [body for body, _expands in bodies]
    for source in sources:
        _plain, mask, ok = shellvars.scan(source.replace(">|", "> "))
        if not ok:
            return "", ""
        lines = _LINES.split(mask)
        entered = {index for index, line in enumerate(lines) if _enters(line, fragments)}  # `cd $d` where the folder is named by a variable that holds a guardrail folder
        first = min(entered) if entered else -1
        if not entered:
            lines = [mask]  # the common case: one pass over the whole text, where the writes are
        for number, line in enumerate(lines):
            if entered and number in entered:
                continue
            guarded = bool(entered) and number > first  # what the line writes after that `cd` is written there
            if not guarded and "$" not in line and "%" not in line and "(" not in line and ")" not in line:
                continue  # nothing in it is built at run time
            for shown, target in writes_of(line, {}, True):
                targets = target.split()
                for word in targets:
                    if _dynamic_word(word):
                        hit = guardrails.dynamic_hit(word, fragments)
                        if hit:
                            return hit, _shown(shown)
                if guarded and targets and not all(_absolute(item) and not guardrails.dynamic_hit(item, fragments) for item in targets):
                    return "cd", _shown(shown)
    return None


def dynamic_refusal(command: str, policy: Dict[str, Any], admin: bool = False) -> Optional[str]:
    """The words of the refusal when the line writes to a path that is built at run time and names a guardrail folder; None otherwise. In an admin session only what stays closed there counts. A line that cannot be read
    (nested too deep, or put together to a size over the limit) is refused, and so is one this check breaks on: the gate does not pass what it cannot judge (a line with no variable in it is not read at all)."""
    if "$" not in command and "%" not in command and "`" not in command:
        return None
    try:
        fragments = guardrails.dynamic_fragments(policy or {}, admin)
        texts = [command] + external.nested(command)
        for line in shellwords.dialects(command):  # a PowerShell escape in the line (`` .harness/eng`ine ``), a backslash at the end of a line: the line is read with each taken away too
            texts += [line] + external.nested(line)
        for text in dict.fromkeys(texts):
            variants, ok = shellvars.expand(text)
            if not ok:
                return messages.text("gate.guard.dynamic.unread")
            for reading in variants or [text]:  # with the values the line sets put in: a variable the line sets to a harmless value (`d=src; > $d/runtime/x`) is no longer built at run time
                hit = _dynamic_in(reading, fragments)
                if hit is not None:
                    if not hit[0]:
                        return messages.text("gate.guard.dynamic.unread")
                    return messages.text("gate.guard.dynamic.cd" if hit[0] == "cd" else "gate.guard.dynamic", fragment=hit[0], write=hit[1])
    except Exception:  # noqa: BLE001 - a line this check breaks on is not passed
        return messages.text("gate.guard.dynamic.unread")
    return None


# --- a script that writes to a database (1.9.43) ------------------------------------------------------------------------------------------------------------------------------------------------------------
# A script reaches a database with a driver of its language, not with a program the line names: the tool packs never see it, and Copilot's model sees the command line only (`python3 load.py`).
# Two lists decide it: the script names a way to a database (`DB_WAYS`) and holds a statement that writes (`DB_WRITES`). Then the call waits for the person (an ask, which a task turns into a card).
# A script that reads only, or whose statements are put together from pieces at run time, passes this check; `docs/12` says so.

DB_WAYS = re.compile(r"(?:\b(?:pyodbc|pymssql|sqlalchemy|psycopg2?|asyncpg|pymysql|mysql\.connector|cx_Oracle|oracledb|teradatasql|snowflake\.connector|databricks\.sql"
                     r"|Invoke-Sqlcmd|Invoke-DbaQuery|SqlConnection|SqlCommand|System\.Data\.SqlClient|Microsoft\.Data\.SqlClient|OleDbConnection|OdbcConnection"
                     r"|sqlcmd|bcp|osql|psql|mysql|sqlplus)\b"
                     r"|require\(\s*['\"](?:mssql|tedious|pg|mysql2?|oracledb)['\"]\s*\)|\bfrom\s+['\"](?:mssql|tedious|pg|mysql2?|oracledb)['\"])", re.IGNORECASE)
DB_WRITES = re.compile(r"\b(?:INSERT\s+(?:INTO\s+)?[\w\[\]\"`.#@]+|UPDATE\s+[\w\[\]\"`.#@]+\s+SET\b|DELETE\s+(?:FROM\s+)?[\w\[\]\"`.#@]+|MERGE\s+(?:INTO\s+)?[\w\[\]\"`.#@]+"
                       r"|TRUNCATE\s+TABLE\b|(?:DROP|ALTER|CREATE)\s+(?:TABLE|VIEW|PROCEDURE|PROC|FUNCTION|TRIGGER|INDEX|SCHEMA|DATABASE|USER|LOGIN|ROLE|SEQUENCE)\b"
                       r"|EXEC(?:UTE)?\s+(?:sp_|xp_|[\w\[\]]+\.)|GRANT\s+\w|REVOKE\s+\w|BULK\s+INSERT\b|SELECT\b[^;]*?\bINTO\s+[\w\[\]#.]+\s+FROM\b)", re.IGNORECASE)


def db_write_in(text: str) -> str:
    """The write statement a text holds when it also names a way to a database, as it stands (cut); "" when it does not."""
    if not text or not DB_WAYS.search(text):
        return ""
    found = DB_WRITES.search(text)
    return " ".join(found.group(0).split())[:80] if found else ""


def db_write(command: str, root: Any, cwd: str, folder: Any) -> Optional[str]:
    """(1.9.43) Why the person must confirm the line: a script file it runs, code it runs with `-c`/`-e`, or a here-document it hands an interpreter reaches a database and
    holds a write. None when there is none. Never raises: a script that cannot be read is the business of the other rules."""
    try:
        if not command.strip() or root is None:
            return None
        ctx = external._Ctx(root, cwd, hold=True, folder=folder, line=command)  # noqa: SLF001
        for text in [command] + external.nested(command):
            plain, bodies = _heredocs_of(text)
            for tokens in split_segments(plain):
                tokens = external._without_redirects(external._setting_words(tokens))  # noqa: SLF001
                at = external._head_index(tokens)  # noqa: SLF001
                if at is None or not external._is_interpreter(tokens[at]):  # noqa: SLF001
                    continue
                kind, index = external._interp(tokens, at)  # noqa: SLF001
                found = []
                if kind == "code" and index is not None:
                    found.append((" ".join(tokens[at:at + 2]) + " ...", " ".join(tokens[index + 1:])))
                elif kind == "stdin":
                    found += [(f"{tokens[at]} (here-document)", body) for body, _expands in bodies]
                for path in external._runs_files(tokens, at, tokens, False):  # noqa: SLF001
                    path = path[1:] if path.startswith("?") else path
                    body = _read(path, ctx)
                    if body is not None:
                        found.append((path, body))
                for where, body in found:
                    hit = db_write_in(body)
                    if hit:
                        return messages.text("gate.script.db_write", file=where, write=hit)
        return None
    except Exception:  # noqa: BLE001 - see above
        return None
