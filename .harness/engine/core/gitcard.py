"""The card of a git change that waits for a person (1.9.4, step 3).

A git command that needs approval is a held call like any outside call: an entry of `action-approvals.json` with `system: "git"` (a pseudo-system: no connection, nothing to Open). The gate writes the facts it can read at the
moment of the hold (`modules/gate/gitcard.py`); this file only says them in words, for the task page, the super view and the green cards. Nothing here runs git.

Entry fields (besides the common ones): `verb` (the git subcommand), `repo` (a target repository's name, else the folder's), `branch` (the branch HEAD is on), `remote` (where it pulls from or pushes to), `from` (what a merge brings in),
`base` (the branch a pull request would go to, for a push), `behind` (commits a pull brings, when known), `commits` (a push: `[{sha, subject}]`, at most `MAX_COMMITS`), `total` (all of them, up to `TOTAL_CAP`), `why` (why it is held, in a line),
`protected` (the patterns the push was checked against).
"""

from __future__ import annotations

from typing import Any, Dict, List

from . import messages

SYSTEM = "git"
MAX_COMMITS = 30  # kept in the entry; the card shows `SHOWN` and folds the rest
SHOWN = 5
TOTAL_CAP = 100  # a push of more commits says so (`total` is then this number and `capped` is true)
SUBJECT_CHARS = 160


def is_git(entry: Dict[str, Any]) -> bool:
    return str((entry or {}).get("system") or "") == SYSTEM


_ONE = {"desk.git.title.pull": "desk.git.title.pull.one", "desk.git.title.push": "desk.git.title.push.one"}  # literal keys: the unused-message test reads the source


def _count(key: str, n: int, **values: Any) -> str:
    return messages.text(_ONE[key] if n == 1 else key, n=n, **values)


def title(entry: Dict[str, Any]) -> str:
    """What the call does, in a line: "Pull 2 commits into feature/x", "Push 3 commits to origin/feature/x", "Merge origin/main into feature/x", else the plain verb and the branch."""
    verb = str(entry.get("verb") or "git")
    branch, remote = str(entry.get("branch") or ""), str(entry.get("remote") or "")
    behind = entry.get("behind")
    total = entry.get("total")
    if verb == "pull" and branch:
        if isinstance(behind, int) and behind > 0:
            return _count("desk.git.title.pull", behind, branch=branch)
        return messages.text("desk.git.title.pull.plain", branch=branch)
    if verb == "push" and remote and branch:
        where = f"{remote}/{branch}"
        if isinstance(total, int) and total > 0:
            return _count("desk.git.title.push", total, where=where) if not entry.get("capped") else messages.text("desk.git.title.push.many", n=total, where=where)
        return messages.text("desk.git.title.push.plain", where=where)
    source = str(entry.get("from") or "")
    if verb == "merge" and source:
        return messages.text("desk.git.title.merge", **{"from": source}, branch=branch) if branch else messages.text("desk.git.title.merge.nobranch", **{"from": source})
    return messages.text("desk.git.title.other", verb=verb, branch=branch) if branch else messages.text("desk.git.title.other.nobranch", verb=verb)


def line(entry: Dict[str, Any]) -> str:
    """The row of a list (the super view): what it does (the card's title), the repository, the branch; a part the title already says is not said twice, and one that is not known is left out."""
    said = title(entry)
    parts = [said]
    for part in (str(entry.get("repo") or ""), str(entry.get("branch") or "")):
        if part and part not in said and part not in parts:
            parts.append(part)
    return " \u00b7 ".join(parts)


def view(entry: Dict[str, Any]) -> Dict[str, Any]:
    """What the page draws of a git call, beyond the common fields of a card: `{title, verb, repo, branch, remote, from, why, base, push, commits, more, total, capped, patterns, line}`. Plain data, no markup."""
    commits = [{"sha": str(one.get("sha") or "")[:12], "subject": str(one.get("subject") or "")[:SUBJECT_CHARS]} for one in entry.get("commits") or [] if isinstance(one, dict)]
    total = entry.get("total") if isinstance(entry.get("total"), int) else len(commits)
    return {"title": title(entry), "line": line(entry), "verb": str(entry.get("verb") or ""), "repo": str(entry.get("repo") or ""), "branch": str(entry.get("branch") or ""), "remote": str(entry.get("remote") or ""),
            "from": str(entry.get("from") or ""), "why": messages.respoken(str(entry.get("why") or "")).replace("`", ""), "base": str(entry.get("base") or ""), "push": str(entry.get("verb") or "") == "push",
            "commits": commits[:SHOWN], "more": max(0, total - min(len(commits), SHOWN)), "folded": commits[SHOWN:], "total": total, "capped": bool(entry.get("capped")),
            "patterns": [str(one) for one in entry.get("protected") or []], "protected": entry.get("protected") is not None and str(entry.get("verb") or "") == "push"}
