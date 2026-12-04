"""The facts of a git change that is held for a person (1.9.4, step 3): read once, at the moment of the hold, and kept in the entry (`core/gitcard.py` says them in words).

A held git command is a call to the pseudo-system `git` of the action approvals, like an outside call: `system`, `verb` (the subcommand), `task`, `cwd`, and what the card shows: `repo`, `branch`, `remote`, `from`, `base`, `behind`,
`commits`, `total`, `protected` and `why`. The reads are cheap and local (no network: `symbolic-ref`, `rev-parse`, `rev-list`, `log` over refs the repository already has); each one that fails leaves its fact out, and the card says less. Never raises.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from core import gitcard, gitread

from . import gitcmd

READ_SECONDS = 5  # one read of the repository; a slow disk makes the card say less, never wait long
NAME = re.compile(r"[A-Za-z0-9_@][A-Za-z0-9_.@/-]*")  # a branch, a remote or a ref the card reads: nothing that git could take for an option
MAX_SPECS = 5  # refspecs of one push the card lists commits for


def _git(directory: str, *arguments: str) -> str:
    try:
        return gitread.run(Path(directory), "HEAD", *arguments, timeout=READ_SECONDS, allow_failure=True).decode("utf-8", errors="replace").strip()
    except Exception:  # noqa: BLE001 - a fact that cannot be read is left out
        return ""


def _repo_name(found: Any, directory: Optional[str]) -> str:
    """The name of the target repository that holds `directory`, else the name of the folder of the repository it is in (or of the folder itself)."""
    if not directory:
        return ""
    try:
        best = _target(found, directory)
        here = os.path.realpath(directory)
        if best is not None:
            return str(best.name)
        top = _git(directory, "rev-parse", "--show-toplevel") if os.path.isdir(directory) else ""
        return os.path.basename((top or here).rstrip("/\\"))
    except Exception:  # noqa: BLE001
        return ""


def _target(found: Any, directory: str) -> Any:
    """The target repository that holds `directory` (the deepest), or None."""
    best = None
    try:
        here = os.path.realpath(directory)
        for repo in (found.repos.values() if found is not None else []):
            base = os.path.realpath(str(repo.path))
            if (here == base or here.startswith(base.rstrip(os.sep) + os.sep)) and (best is None or len(str(repo.path)) > len(str(best.path))):
                best = repo
    except Exception:  # noqa: BLE001
        return None
    return best


def _base(found: Any, directory: str, remote: str) -> str:
    """The branch a pull request of this one would go to: the target repository's base, else what the remote's HEAD names, else the first of main, master, develop that the remote has. "" when none is known."""
    repo = _target(found, directory)
    given = str(getattr(repo, "base_ref", "") or "")
    if given:
        return given[len(remote) + 1:] if given.startswith(remote + "/") else given
    named = _git(directory, "symbolic-ref", "--short", f"refs/remotes/{remote}/HEAD")
    if named.startswith(remote + "/"):
        return named[len(remote) + 1:]
    for candidate in ("main", "master", "develop"):
        if _git(directory, "rev-parse", "--verify", "-q", f"refs/remotes/{remote}/{candidate}"):
            return candidate
    return ""


def _push(extra: Dict[str, Any], words: List[str], directory: str, found: Any) -> None:
    remote = words[0] if words else ""
    extra["remote"] = remote
    names: List[str] = []
    commits: List[Dict[str, str]] = []
    total = 0
    capped = False
    extra["base"] = _base(found, directory, remote) if remote else ""
    for spec in words[1:1 + MAX_SPECS]:
        source, colon, target = spec.partition(":")
        branch = target if colon else source
        rev = source if colon else source
        if source in ("HEAD", "@"):
            rev = "HEAD"
            branch = branch if colon else (extra.get("branch") or "")
        if branch.startswith("refs/heads/"):
            branch = branch[len("refs/heads/"):]
        if rev.startswith("refs/heads/"):
            rev = rev[len("refs/heads/"):]
        if not branch:
            continue
        if not (NAME.fullmatch(branch) and NAME.fullmatch(rev)):
            continue
        names.append(branch)
        if not _git(directory, "rev-parse", "--verify", "-q", rev):
            continue
        if _git(directory, "rev-parse", "--verify", "-q", f"refs/remotes/{remote}/{branch}"):
            base = f"{remote}/{branch}"
        elif extra["base"] and _git(directory, "rev-parse", "--verify", "-q", f"refs/remotes/{remote}/{extra['base']}"):
            base = f"{remote}/{extra['base']}"
        elif extra["base"] and _git(directory, "rev-parse", "--verify", "-q", extra["base"]):
            base = extra["base"]
        else:
            continue
        listing = _git(directory, "log", "--format=%h%x1f%s", f"-n{gitcard.TOTAL_CAP + 1}", f"{base}..{rev}", "--")
        rows = [one.split("\x1f", 1) for one in listing.splitlines() if one.strip()]
        capped = capped or len(rows) > gitcard.TOTAL_CAP
        total += min(len(rows), gitcard.TOTAL_CAP)
        commits += [{"sha": row[0], "subject": row[1] if len(row) > 1 else ""} for row in rows[:gitcard.MAX_COMMITS]]
    if names:
        extra["branch"] = ", ".join(dict.fromkeys(names))  # the branch it goes to: a push names it, and it may not be the one HEAD is on
    extra["commits"] = commits[:gitcard.MAX_COMMITS]
    extra["total"] = total
    if capped:
        extra["capped"] = True
    extra["target"] = f"{remote}/{extra.get('branch', '')}".strip("/")


def entry_extra(event: Any, verdict: Any, found: Any, task: Optional[str], protected: List[str]) -> Dict[str, Any]:
    """The extra of the entry that holds this git command (see the head of this file). `verdict`: `gitcmd.classify` of the command, kind `approve`."""
    extra: Dict[str, Any] = {"system": gitcard.SYSTEM, "env": "", "verb": "git", "target": "", "task": task or "", "cwd": event.cwd or "", "named": True, "holds": [], "why": str(verdict.why or "")}
    try:
        got = next((one for one in (gitcmd.parts(line) for line in verdict.commands) if one), None)
        if got is None:
            return extra
        extra["verb"] = got["sub"]
        cwd = event.cwd or ""
        moved = bool(gitcmd._MOVES.search(event.command or ""))  # noqa: SLF001 - `cd x && git ...`: the folder git runs in is not the terminal's
        directory = None if moved else (got["directory"] if got["directory"] and os.path.isabs(got["directory"]) else os.path.join(cwd, got["directory"]) if got["directory"] and cwd else cwd or None)
        if not directory or not os.path.isdir(directory):
            return extra
        extra["repo"] = _repo_name(found, directory)
        extra["branch"] = gitcmd._current_branch(directory) or ""  # noqa: SLF001
        words = [item for item in got["words"] if not item.startswith("+")]
        if got["sub"] == "pull":
            extra["remote"] = extra["from"] = words[0] if words and NAME.fullmatch(words[0]) else ""
            if len(words) > 1 and extra["remote"] and NAME.fullmatch(words[1]):
                count = _git(directory, "rev-list", "--count", f"HEAD..{extra['remote']}/{words[1]}")
                if count.isdigit():
                    extra["behind"] = int(count)
        elif got["sub"] == "merge":
            extra["from"] = words[0] if words and NAME.fullmatch(words[0]) else ""
        elif got["sub"] == "push":
            _push(extra, words, directory, found)
            extra["protected"] = list(protected)
    except Exception:  # noqa: BLE001 - the card says less; the hold stands
        pass
    return extra
