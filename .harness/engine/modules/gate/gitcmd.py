"""git commands in a terminal call: what only reads, what needs a person's approval, what is never approved (A5).

An agent may read with git (and `git fetch` and `git ls-remote` to a remote named in the repository: the first only updates the remote-tracking refs, the second only prints them). Anything else changes a repository, so a person
approves that exact command on a card on the board (1.9.4: the agent gets a `W-` handle, never the code). That includes `git push` to a branch that is not protected.
Some commands are never approved: they throw away history and work (`clean`, `reset --hard`, `branch -D`, any force), and a push that is
forced, goes to a protected branch (`protected_branches` in target.json), sends tags, deletes, mirrors, or goes to a branch the gate cannot
read with certainty. A command that is not clearly a read is treated as a write; the person sees the whole command before approving.

The splitting is quote-aware but it is not a shell parser. A command it cannot see into (a `$VAR` for the sub-command, an
alias) is a write. A script that runs git in a way no pattern sees is not caught: this is a net, not a sandbox.
"""

from __future__ import annotations

import fnmatch
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from core import gitread, messages

from . import readings, shellwords
from .shellwords import name as _name  # noqa: F401 - one place for the name of a program (`/usr/bin/git`, `git.exe`): the other gate files import it from here

NONE, APPROVE, NEVER = "none", "approve", "never"
MAX_DEPTH = 3

READ_ONLY = frozenset(
    "status diff log show blame annotate rev-parse rev-list ls-files ls-tree cat-file describe shortlog grep show-ref "
    "for-each-ref name-rev merge-base diff-tree diff-files diff-index check-ignore check-attr count-objects version help "
    "whatchanged cherry range-diff show-branch verify-commit verify-tag var archive check-ref-format check-mailmap patch-id stripspace get-tar-commit-id show-index verify-pack".split()
)
HASH_OBJECT_PLAIN = frozenset(["-t", "--stdin", "--stdin-paths", "--no-filters", "--literally", "--"])  # `git hash-object` with these only prints a hash; `-w` writes the object
LS_REMOTE_PLAIN = frozenset(["-h", "--heads", "-t", "--tags", "--refs", "-q", "--quiet", "--exit-code", "--symref", "--get-url"])  # `--upload-pack`, `--exec`, `-o` run or send something: not these
REMOTE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
NEVER_SUBCOMMANDS = {
    "clean": "clean",
    "filter-branch": "rewrite",
    "filter-repo": "rewrite",
    "update-ref": "update-ref",
    "prune": "prune",
}


@dataclass
class _Env:
    """What a reading of a push needs from outside the command line: where the command runs and which branches are protected."""

    cwd: str = ""
    protected: Optional[Callable[[Optional[str]], List[str]]] = None  # directory (None: not known) -> patterns
    moved: bool = False  # the line changes folder (`cd x && git push origin HEAD`): the folder git runs in is not the cwd

    def patterns(self, directory: Optional[str]) -> List[str]:
        if self.protected is None:
            return list(gitread.DEFAULT_PROTECTED)
        return list(self.protected(directory))


_MOVES = re.compile(r"(?<![\w./\\-])(?:cd|pushd|chdir|set-location|sl|push-location)(?![\w-])", re.IGNORECASE)


def _why(name: str, **values: Any) -> str:
    return messages.text(f"gate.git.why.{name}", **values)


def _named(what: str, name: str) -> str:
    """`git push`: why it is never approved."""
    return _why("named", what=what, why=_why(name))


# Subcommands where a lone `-f` means force. (`git tag -F`, `git config -f <file>` mean something else.)
FORCE_SHORT = frozenset("add checkout switch branch tag mv rm fetch pull worktree submodule clean push".split())
# Words that may stand before `git` without hiding it.
WRAPPERS = frozenset("sudo env nohup time command exec nice timeout xargs call start watch builtin busybox".split())  # `busybox sh -c '...'`: the applet is the shell (1.7.38, C13 FR3)
SHELLS = shellwords.SHELL_NAMES | shellwords.POWER_NAMES | frozenset(["cmd"])  # the shells that are given a command line (`-c`, `-Command`, `/c`): the names are in shellwords.py
SHELL_FLAGS = frozenset(["-c", "-command", "/c", "/k", "/r", "-lc", "-ic", "-encodedcommand", "--command", "--commands"])
SCRIPT_RUNNERS = frozenset("python python3 py node perl ruby".split())
SCRIPT_FLAGS = frozenset(["-c", "-e", "-r"])
OPTIONS_WITH_VALUE = frozenset(["-c", "-C", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env", "--exec-path", "--attr-source"])
CONFIG_OPTIONS = ("-c", "--config-env", "--exec-path")
CONFIG_WRITES = frozenset(["--add", "--replace-all", "--unset", "--unset-all", "--rename-section", "--remove-section", "--edit", "-e"])
SEPARATORS = ";&|()`\n"
# Shell words that open or close a group and stand before the real command of a segment: `{ git push; }`, `if x; then git push; fi`, `for i in 1; do git push; done` (1.7.23).
LEADING_KEYWORDS = frozenset(["{", "}", "!", "if", "then", "else", "elif", "fi", "do", "done", "while", "until", "builtin"])


@dataclass
class Verdict:
    kind: str = NONE
    why: str = ""
    commands: List[str] = field(default_factory=list)  # the git commands found, one per line, for the person to read


def collapse(command: str) -> str:
    """One spelling of a command for comparing: runs of white space become one space."""
    return " ".join(command.split())


def join_lines(text: str) -> str:
    """The text as the shell reads it before it splits it (1.7.25): a backslash and a new line join the two lines (not inside single quotes), and a pair of
    backticks is a `$( )`, so `ado\\` + new line + `comment` is `ado comment`, and a command inside backticks is looked at like one inside `$( )`."""
    if "\\\n" not in text and "\\\r\n" not in text and "`" not in text:
        return text
    out: List[str] = []
    quote = ""
    ticks: List[int] = []  # where an open backtick pair began, in `out`
    index = 0
    while index < len(text):
        char = text[index]
        if char == "\\" and quote != "'":
            rest = text[index + 1:index + 3]
            if rest.startswith("\n") or rest == "\r\n":
                index += 3 if rest == "\r\n" else 2
                continue
            out.append(char)
            if index + 1 < len(text):
                out.append(text[index + 1])
            index += 2
            continue
        if quote:
            if char == quote:
                quote = ""
        elif char in "\"'":
            quote = char
        if char == "`" and quote != "'":
            if ticks:
                out[ticks.pop()] = "$("
                out.append(")")
            else:
                ticks.append(len(out))
                out.append("`")
            index += 1
            continue
        out.append(char)
        index += 1
    return "".join(out)


def split_segments(text: str, plain: bool = False) -> List[List[str]]:
    """The commands of a command line, each as tokens with their quotes removed. Quote-aware: `;` inside quotes splits nothing.
    A quote escaped with a backslash (`\"`, inside double quotes or outside any) is a quote character of the token, not an end of the quoting: the
    command a tool is given in quotes (`sqlcmd -Q \"SELECT ...\"` inside `harness wait --run "..."`) keeps its own quotes (1.7.5).
    `plain`: the redirections (`> out.txt`, `2>&1`, `&> f`, `< in`) are no words of the command and are left out (the git reading, 1.9.4 review blocker 1); the other readers need them (`external._redirect_targets`)."""
    text = join_lines(text)
    segments: List[List[str]] = [[]]
    token: Optional[List[str]] = None  # the characters of the word so far. A list: a string that grows by one character is copied each time on Python 3.12, and a word of 200 000 characters took a second
    quote = ""
    index = 0
    skip = False  # the next word is the target of a redirection (`> out.txt`, `2>&1`): it is no word of the command (1.9.4 review, blocker 1)

    def end_token() -> None:
        nonlocal token, skip
        if token is not None:
            if skip:
                skip = False
            else:
                segments[-1].append("".join(token))
            token = None

    while index < len(text):
        char = text[index]
        if plain and not quote and (char in "<>" or (char == "&" and text[index + 1:index + 2] == ">")):
            if token is not None and ("".join(token).isdigit() or token == ["*"]):
                token = None  # the number of the stream: `2>`, `*>`
            end_token()
            while index < len(text) and text[index] in "<>&|":
                index += 1
            skip = True
            continue
        if char == "\\" and quote != "'" and index + 1 < len(text) and text[index + 1] == '"':
            token = token or []
            token.append('"')
            index += 2
            continue
        if quote:
            if char == quote:
                quote = ""
            else:
                token = token or []
                token.append(char)
        elif char in "\"'":
            quote = char
            token = token or []
        elif char in SEPARATORS:
            end_token()
            skip = False
            if segments[-1]:
                segments.append([])
        elif char.isspace():
            end_token()
        else:
            token = token or []
            token.append(char)
        index += 1
    end_token()
    cleaned = []
    for item in segments:
        while item and item[0] in LEADING_KEYWORDS:
            item = item[1:]
        if item:
            cleaned.append(item)
    return cleaned


def _is_environment(token: str) -> bool:
    return bool(re.match(r"^[A-Za-z_]\w*=", token))


def head_index(tokens: List[str]) -> Optional[int]:
    """The word that starts the program of a command: the first one that is no wrapper, no environment setting, no option and no number."""
    for index, token in enumerate(tokens):
        if not (_name(token) in WRAPPERS or _is_environment(token) or token.startswith("-") or token.isdigit()):
            return index
    return None


def shell_code(tokens: List[str]) -> Optional[Tuple[int, List[str]]]:
    """`(index of the flag, the texts the shell is given as its command)` when this command starts a shell with a command line (`bash -c '...'`, `pwsh -Command ...`, `cmd /c ...`, `ksh -c`, `nu -c`); else None. The words after
    the flag are read as `shellwords.readings` reads them: never joined with spaces and read a second time as if that were what the command line said (1.7.38, C13 FR3)."""
    at = head_index(tokens)
    if at is not None and shellwords.is_interpreter(tokens[at]) and shellwords.family(tokens[at]) in ("shell", "power", "cmd") and not shellwords.encoded(tokens, at):
        kind, index = shellwords.interp(tokens, at)
        if kind == "code" and index is not None and index + 1 < len(tokens):
            return index, shellwords.readings(tokens[index + 1:], shellwords.family(tokens[at]))
    shell_at = next((i for i, item in enumerate(tokens) if _name(item) in SHELLS), None)
    if shell_at is not None:
        for i in range(shell_at + 1, len(tokens)):
            if tokens[i].lower() in SHELL_FLAGS and i + 1 < len(tokens):
                return i, shellwords.readings(tokens[i + 1:], shellwords.family(tokens[shell_at]))
    return None


def _git_start(tokens: List[str], name: str) -> Optional[int]:
    """Index of the program `name` when only wrappers, environment settings and numbers stand before it."""
    for index, token in enumerate(tokens):
        if _name(token) == name:
            return index
        if not (_name(token) in WRAPPERS or _is_environment(token) or token.startswith("-") or token.isdigit()):
            return None
    return None


def _flags(arguments: List[str]) -> List[str]:
    return [item for item in arguments if item.startswith("-")]


def _positional(arguments: List[str]) -> List[str]:
    return [item for item in arguments if not item.startswith("-")]


def _force(subcommand: str, arguments: List[str]) -> bool:
    for item in arguments:
        if item in ("--force", "--discard-changes") or item.startswith(("--force=", "--force-with-lease", "--force-if-includes")):
            return True
        if subcommand in FORCE_SHORT and re.match(r"^-[A-Za-z]*f[A-Za-z]*$", item):
            return True
    return False


def _reads(subcommand: str, arguments: List[str]) -> bool:
    """Whether a command that is only sometimes a read is a read here."""
    flags, words = _flags(arguments), _positional(arguments)
    first = words[0].lower() if words else ""
    if subcommand == "branch":
        lists = any(item in ("-l", "--list") for item in flags)
        changes = any(item in ("-d", "-D", "-m", "-M", "-c", "-C", "-u", "-f", "--delete", "--move", "--copy", "--force", "--unset-upstream", "--edit-description") or item.startswith("--set-upstream") for item in flags)
        return not changes and (lists or not words)
    if subcommand == "tag":
        lists = any(item in ("-l", "--list", "-n") or item.startswith(("--contains", "--points-at", "--merged", "--no-merged", "--sort")) for item in flags)
        changes = any(item in ("-d", "-a", "-s", "-u", "-m", "-F", "-f", "--delete", "--force") for item in flags)
        return not changes and (lists or not words)
    if subcommand == "stash":
        return first in ("list", "show")
    if subcommand == "remote":
        return first in ("", "show", "get-url") and not any(item in ("add", "remove", "rename") for item in words)
    if subcommand == "config":
        if any(item in CONFIG_WRITES for item in flags):
            return False
        if any(item in ("--get", "--get-all", "--get-regexp", "--list", "-l", "--get-urlmatch", "--show-origin", "--show-scope") for item in flags):
            return True
        # A key alone reads its value; a key and a value set it. Only a key has a dot, so `git config edit` does not pass as one.
        return first == "list" or (first == "get" and len(words) == 2) or (len(words) == 1 and "." in first)
    if subcommand == "worktree":
        return first == "list"
    if subcommand == "fetch":  # only updates remote-tracking refs: no option, a remote name, at most one branch name. `--prune`, `--all`, a refspec with `:`, a URL are not this.
        return not flags and len(words) <= 2 and (not words or REMOTE_NAME.fullmatch(words[0]) is not None) and all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./-]*", item) is not None for item in words[1:])
    if subcommand == "ls-remote":  # like `fetch`: a remote of the repository by its name (or none), at most one branch name, options that only choose what is printed. A URL is not this (fix/gate-false-holds)
        return all(item in LS_REMOTE_PLAIN or item.startswith("--sort=") for item in flags) and len(words) <= 2 and (not words or REMOTE_NAME.fullmatch(words[0]) is not None) and all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./-]*", item) is not None for item in words[1:])
    if subcommand == "hash-object":  # prints the hash of a file; `-w` writes it into the repository (fix/gate-false-holds)
        return all(item in HASH_OBJECT_PLAIN or item.startswith("--path=") for item in flags)
    if subcommand == "symbolic-ref":  # one name reads where it points; a second name, `-d` or `-m` changes it
        return len(words) == 1 and all(item in ("-q", "--quiet", "--short", "--no-recurse") for item in flags)
    if subcommand == "reflog":
        return first in ("", "show", "exists")
    if subcommand == "submodule":
        return first in ("status", "summary")
    return subcommand in READ_ONLY


PUSH_PLAIN = frozenset(["-u", "--set-upstream", "-v", "--verbose", "-q", "--quiet", "-n", "--dry-run", "--no-verify", "--verify", "--atomic", "--porcelain", "--progress"])
PUSH_SHORT = re.compile(r"^-[uvqn]+$")
BRANCH_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.@/-]*$")


def _current_branch(directory: Optional[str]) -> Optional[str]:
    """The branch `HEAD` is on in `directory` (`git symbolic-ref --short HEAD`), or None: not known, not a repository, a detached HEAD."""
    if not directory or not os.path.isdir(directory):
        return None
    try:
        name = gitread.run(Path(directory), "HEAD", "symbolic-ref", "--short", "HEAD", timeout=10).decode("utf-8", errors="replace").strip()
    except Exception:  # noqa: BLE001 - any failure means "not sure"
        return None
    return name or None


def _local_tag(directory: Optional[str], name: str) -> bool:
    """Whether a tag of this name exists in the repository (a bare `git push origin <name>` may then send the tag, not a branch)."""
    if not directory or not os.path.isdir(directory):
        return False
    try:
        return bool(gitread.run(Path(directory), "tag", "rev-parse", "--verify", "-q", f"refs/tags/{name}", timeout=10, allow_failure=True).strip())
    except Exception:  # noqa: BLE001
        return False


def is_protected(branch: str, patterns: List[str]) -> bool:
    """Whether `branch` matches one of the git-style globs (`*` also crosses `/`: `release/*` holds `release/2.1/hotfix`); case does not matter."""
    low = branch.lower()
    return any(fnmatch.fnmatchcase(low, item.strip().lower()) for item in patterns if item.strip())


def _push(arguments: List[str], directory: Optional[str], env: _Env) -> Tuple[str, str]:
    """`(kind, why)` of one `git push`: a push of named branches that are not protected waits for a person; everything the gate is not sure of is refused."""
    unsure = _why("push_unclear")
    if _force("push", arguments):
        return NEVER, _why("push_force")
    words: List[str] = []
    for item in arguments:
        if item == "--":
            continue
        if item.startswith("-") and len(item) > 1:
            low = item.lower()
            if low == "--tags" or low.startswith("--follow-tags"):
                return NEVER, _why("push_tag")
            if low in ("--delete", "-d"):
                return NEVER, _why("push_delete")
            if low in ("--mirror", "--all", "--branches", "--prune"):
                return NEVER, _why("push_mirror")
            if item in PUSH_PLAIN or PUSH_SHORT.match(item):
                continue
            return NEVER, unsure  # an option the gate does not know (`--repo`, `-o`, `--receive-pack`, `--exec`...)
        words.append(item)
    if len(words) < 2:
        return NEVER, _why("push_unnamed")
    patterns = env.patterns(directory)
    for spec in words[1:]:
        if spec.startswith("+"):
            return NEVER, _why("push_force")
    for spec in words[1:]:
        source, colon, target = spec.partition(":")
        if colon and not source:
            return NEVER, _why("push_delete")
        if colon and (not target or ":" in target or target in ("HEAD", "@")):
            return NEVER, unsure
        name = target if colon else source
        if not colon and source in ("HEAD", "@"):
            name = (_current_branch(directory) if not env.moved else None) or ""
            if not name:
                return NEVER, unsure
        if name.startswith(("refs/tags/", "tags/")):
            return NEVER, _why("push_tag")
        if name.startswith("refs/heads/"):
            name = name[len("refs/heads/"):]
        if not BRANCH_NAME.match(name) or ".." in name or "//" in name or name.endswith(("/", ".", ".lock")) or name.startswith("refs/"):
            return NEVER, unsure  # a wildcard, a `refs/` name that is no branch, a character no branch has
        if is_protected(name, patterns):
            return NEVER, _why("protected", branch=name)
        if not colon and _local_tag(directory, name):
            return NEVER, _why("push_tag")
    return APPROVE, _why("push_hold")


def _git(tokens: List[str], start: int, env: Optional[_Env] = None) -> Tuple[str, str]:
    """`(kind, why)` of one git command. `tokens[start]` is the program."""
    environment = [item for item in tokens[:start] if _is_environment(item) and item.upper().startswith("GIT_")]
    rest = tokens[start + 1:]
    env = env or _Env()
    exotic = bool(environment)
    directory: Optional[str] = env.cwd or None
    index = 0
    while index < len(rest) and rest[index].startswith("-"):
        option = rest[index]
        if option in CONFIG_OPTIONS or option.startswith(("--config-env=", "--exec-path=")):
            exotic = True
        if option == "-C" and index + 1 < len(rest):
            value = rest[index + 1]
            directory = os.path.join(directory, value) if directory else (value if os.path.isabs(value) else None)
        elif option in ("--git-dir", "--work-tree") or option.startswith(("--git-dir=", "--work-tree=", "-C")):
            directory = None
        index += 2 if option in OPTIONS_WITH_VALUE else 1
    if env.moved:
        directory = None  # the line changes folder before git runs: the cwd is not where git runs
    if index >= len(rest):
        return NONE, ""  # `git`, `git --version`, `git --help`
    subcommand, arguments = rest[index].lower(), rest[index + 1:]
    if re.search(r"[$%]|^\W", subcommand):
        return APPROVE, _why("unclear")
    if subcommand == "clean" and any(item == "--dry-run" or re.fullmatch(r"-[a-zA-Z]*n[a-zA-Z]*", item) for item in arguments[:1]):
        return NONE, ""  # a dry run only lists what it would remove (1.7.27)
    if subcommand in NEVER_SUBCOMMANDS:
        return NEVER, _named(f"git {subcommand}", NEVER_SUBCOMMANDS[subcommand])
    if subcommand == "push":
        if exotic:
            env = _Env(env.cwd, env.protected, True)  # an environment setting or `-c` may point git at another repository: `HEAD` is not read
        kind, why = _push(arguments, directory, env)
        return (APPROVE, _why("exotic")) if kind == APPROVE and exotic else (kind, why)
    if subcommand == "reset" and any(item == "--hard" for item in arguments):
        return NEVER, _named("git reset --hard", "reset_hard")
    if subcommand == "gc" and any(item.startswith("--prune") for item in arguments):
        return NEVER, _named("git gc --prune", "prune")
    if subcommand == "reflog" and _positional(arguments)[:1] in (["expire"], ["delete"]):
        return NEVER, _named("git reflog expire/delete", "reflog")
    if subcommand == "branch" and any(item == "-D" for item in arguments):
        return NEVER, _named("git branch -D", "branch_delete")
    if _force(subcommand, arguments):
        return NEVER, _why("force", subcommand=subcommand)
    if exotic or any(item.startswith("--output") or item == "-o" for item in arguments if subcommand in READ_ONLY):
        return APPROVE, _why("exotic")
    if subcommand == "grep" and any(item.startswith(("-O", "--open-files-in-pager")) for item in arguments):
        return APPROVE, _why("grep_open")
    if _reads(subcommand, arguments):
        return NONE, ""
    if subcommand == "ls-remote":
        return APPROVE, _why("remote")  # it changes nothing: it reaches an address that is not a remote of the repository by its name, or with an option that runs or sends something
    return APPROVE, _why("writes", subcommand=subcommand)


GH_OPTIONS_WITH_VALUE = frozenset(["-R", "--repo", "--hostname"])
GH_API_VALUE_FLAGS = frozenset(["-X", "--method", "-f", "--raw-field", "-F", "--field", "-H", "--header", "--input", "-q", "--jq", "-t", "--template", "--cache", "--hostname", "-p", "--preview"])
GH_API_BODY_FLAGS = frozenset(["-f", "--raw-field", "-F", "--field", "--input"])  # a request with a body is a POST unless a method is named
_GH_REFS = re.compile(r"(?:^|/)git/refs/(?:heads/)?(.+)$", re.IGNORECASE)
_GH_MERGE = re.compile(r"/pulls/[^/]+/(?:merge|update-branch)$|/merges$|/merge-upstream$", re.IGNORECASE)


def _gh_api(arguments: List[str], env: _Env) -> Tuple[str, str]:
    """`gh api`: a read passes; a call that sends anything (a method other than GET, a field or a body, which make a POST) waits for a person; one that moves a ref of a protected branch or merges a pull request is never approved (1.9.4 review, blocker 3)."""
    method = ""
    body = False
    endpoint = ""
    index = 0
    while index < len(arguments):
        item = arguments[index]
        if item.startswith("--") and "=" in item:
            flag, _eq, value = item.partition("=")
        else:
            flag, value = item, ""
        if re.fullmatch(r"-X[A-Za-z]+", item):  # `-XPUT`
            method = item[2:].upper()
        elif flag in ("-X", "--method"):
            method = (value or (arguments[index + 1] if index + 1 < len(arguments) else "")).upper()
            index += 0 if value else 1
        elif flag in GH_API_BODY_FLAGS or re.match(r"^-[fF].", item) and not item.startswith("--"):
            body = True
            index += 0 if value or (len(item) > 2 and not item.startswith("--")) else 1
        elif flag in GH_API_VALUE_FLAGS:
            index += 0 if value else 1
        elif item.startswith("-"):
            pass
        elif not endpoint:
            endpoint = item
        index += 1
    writes = (method not in ("", "GET")) or (body and method != "GET")
    if not writes:
        return NONE, ""
    path = endpoint.split("?", 1)[0].strip("/")
    if _GH_MERGE.search("/" + path):
        return NEVER, _named("gh api (merge)", "gh_pr")
    found = _GH_REFS.search(path)
    if found:
        branch = found.group(1)
        if is_protected(branch, env.patterns(None)):
            return NEVER, _why("protected", branch=branch)
    return APPROVE, _why("gh_api")


def _gh(tokens: List[str], start: int, env: Optional[_Env] = None) -> Tuple[str, str]:
    rest = tokens[start + 1:]
    words: List[str] = []
    index = 0
    while index < len(rest):
        item = rest[index]
        if item in GH_OPTIONS_WITH_VALUE:
            index += 2
            continue
        if not item.startswith("-"):
            words.append(item)
            if len(words) == 1 and item.lower() == "api":
                return _gh_api(rest[index + 1:], env or _Env())
            if len(words) >= 1 and item.lower() != "api" and words[0].lower() == "pr":
                break
        index += 1
    if words and words[0].lower() == "pr":
        return NEVER, _named("gh pr", "gh_pr")
    return NONE, ""


def _scan(text: str, depth: int, found: List[Tuple[str, str, str]], env: Optional[_Env] = None) -> None:
    for tokens in split_segments(text, plain=True):
        line = " ".join(tokens)
        start = _git_start(tokens, "git")
        if start is not None:
            kind, why = _git(tokens, start, env)
            if kind != NONE:
                found.append((kind, why, line))
            continue
        start = _git_start(tokens, "gh")
        if start is not None:
            kind, why = _gh(tokens, start, env)
            if kind != NONE:
                found.append((kind, why, line))
            continue
        if not tokens:
            continue
        program = next((_name(item) for item in tokens if not (_name(item) in WRAPPERS or _is_environment(item) or item.startswith("-"))), "")
        shelled = shell_code(tokens)
        if shelled is not None:
            if depth < MAX_DEPTH:
                for inner in shelled[1]:
                    _scan(inner, depth + 1, found, env)
            elif re.search(r"\b(?:git|gh)\b", " ".join(shelled[1])):
                found.append((APPROVE, _why("deep"), line))  # nested deeper than the gate reads, and git is named: it asks, it does not pass (1.7.38, C13 FR3)
        elif any(_name(item) in SHELLS for item in tokens):
            continue
        elif program in SCRIPT_RUNNERS and any(item in SCRIPT_FLAGS for item in tokens) and re.search(r"\bgit\b", line):
            found.append((APPROVE, _why("inline"), line))


def classify(command: str, cwd: str = "", protected: Optional[Callable[[Optional[str]], List[str]]] = None) -> Verdict:
    """What the git commands in this command line need. `never` wins over `approve`; no git write at all is `none`.
    `cwd`: the folder the command runs in (a push of `HEAD` is read there). `protected`: directory (None when not known) -> the protected branch globs; without it the default list."""
    found: List[Tuple[str, str, str]] = []
    env = _Env(cwd=cwd or "", protected=protected, moved=bool(_MOVES.search(command)))
    for text in readings.all_of(command):  # 1.9.4 (A14): a program named by a variable, an alias or a function the line itself defines is judged as that program (`e=git; $e push origin main`)
        _scan(text, 0, found, env)
    plain = shellwords.dialect(command, "power")  # a PowerShell escape (`` git pu`sh ``) hides the word from the reading above: read the line with the escape taken away too (1.7.38, C13 FR3)
    if plain:
        _scan(plain, 0, found, env)
    if not found:
        return Verdict()
    never = [item for item in found if item[0] == NEVER]
    pick = never or found
    return Verdict(NEVER if never else APPROVE, messages.text("list.semicolon").join(dict.fromkeys(item[1] for item in pick)), [item[2] for item in found])


def parts(line: str) -> Optional[Dict[str, Any]]:
    """What a person needs to read of one git command line the gate holds (1.9.4, the card of a git change): `{sub, words, flags, directory}`: the subcommand (lower case), the words after it that are no option (without `--`), the options, and the
    folder `-C` names (None when it names none). None when the line has no git command. It reads, it does not judge: `classify` has judged the same line."""
    tokens = line.split()
    start = _git_start(tokens, "git")
    if start is None:
        return None
    rest = tokens[start + 1:]
    directory: Optional[str] = None
    index = 0
    while index < len(rest) and rest[index].startswith("-"):
        if rest[index] == "-C" and index + 1 < len(rest):
            directory = rest[index + 1] if directory is None or os.path.isabs(rest[index + 1]) else os.path.join(directory, rest[index + 1])
        index += 2 if rest[index] in OPTIONS_WITH_VALUE else 1
    if index >= len(rest):
        return None
    arguments = rest[index + 1:]
    return {"sub": rest[index].lower(), "words": [item for item in arguments if not item.startswith("-") and item != "--"], "flags": _flags(arguments), "directory": directory}
