"""The company's code standards before the promote (2026-12-17).

The skill `generic-code-standards` goes through the rules of the company (`core/standards.py`) and writes a verdict for each into STANDARDS-CHECK.md. Here the harness makes sure that it ran: with rules plugged in,
`task promote --dry-run` gives no plan, and no check opens, without a verdict for every rule that is not older than the code. With the checks off and in an autorun too.
Only what files can show. Whether a verdict is right is for the one who checks: the author, or the reviewer when the person switched the checks on (the review package names the rules).
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

from core import messages, standards, tasks
from core.paths import cli_command

from . import common, task as task_ops
from .common import CommandError

FILE = standards.CHECK_FILE
RULES_SHOWN = 10


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, command=cli_command(), **values)


def titles(root: Path, data: Dict[str, Any]) -> List[str]:
    """The rules this task is checked against; [] when it changes no code of a repository, or the company has none."""
    return [rule["title"] for rule in standards.rules(root)] if data.get("target_mode") and data.get("kind") in standards.KINDS else []


def changed_files(root: Path, task: str) -> Dict[str, float]:
    """{key: its time} of the files under DEV/ that are not as fetched."""
    base = tasks.base_dir(root, task)
    return {key: path.stat().st_mtime for key, path in task_ops.dev_files(root, task)
            if not ((base / key).is_file() and common.sha256_file(base / key) == common.sha256_file(path))}


def deleted_at(data: Dict[str, Any]) -> float:
    """When a file was last marked to be deleted: nothing under DEV/ shows it."""
    if not data.get("deletes"):
        return 0.0
    stamps = [item["at"] for item in data.get("events") or [] if item.get("what") == "delete" and item.get("round") == data.get("round")]
    return datetime.fromisoformat(stamps[-1]).timestamp() if stamps else 0.0


def read(root: Path, task: str, names: List[str]) -> Dict[str, str]:
    try:
        with open(tasks.task_dir(root, task) / FILE, encoding="utf-8-sig", errors="replace") as handle:
            return standards.verdicts(handle.read(standards.READ_LIMIT), names)
    except OSError:
        return {}


def shown(names: List[str]) -> str:
    return "; ".join(names[:RULES_SHOWN]) + (f" (+{len(names) - RULES_SHOWN})" if len(names) > RULES_SHOWN else "")


def require(root: Path, task: str, data: Dict[str, Any]) -> None:
    """Raises CommandError, with what to do, when a rule has no verdict or the verdicts are older than the code. A task with nothing to write back is let through: the promote plan says so itself."""
    names = titles(root, data)
    if not names:
        return
    changed = changed_files(root, task)
    if not data.get("deletes") and not any("/" in key and not tasks.is_manual(key) for key in changed):
        return
    table = f"{task}/{FILE}"
    path = tasks.task_dir(root, task) / FILE
    if not path.is_file():
        why = say("promote.standards.none", table=table, file=standards.shown(root), count=len(names))
    else:
        found = read(root, task, names)
        missing = [name for name in names if name not in found]
        written = path.stat().st_mtime
        later = [f"{tasks.DEV_NAME}/{key}" for key, at in changed.items() if at > written] + ([f"{key} (deleted)" for key in data["deletes"]] if deleted_at(data) > written else [])
        if missing:
            why = say("promote.standards.missing", table=table, rules=shown(missing))
        elif later:
            why = say("promote.standards.old", table=table, files=shown(later))
        else:
            return
    raise CommandError(why + say("promote.standards.do") + (say("promote.standards.autorun", file=FILE) if tasks.autorun_live(data) else ""))


def failed_text(root: Path, task: str, data: Dict[str, Any]) -> str:
    """For the answer of a dry run that went through: the rules still marked fail, which the person hears of before they approve. "" when there is none."""
    names = titles(root, data)
    failed = [name for name, result in read(root, task, names).items() if result == standards.FAIL] if names else []
    return " " + say("promote.standards.failed", table=f"{task}/{FILE}", rules=shown(failed)) if failed else ""


def package_lines(root: Path, task: str, data: Dict[str, Any]) -> List[str]:
    """For the review package: the rules the reviewer judges, and the author's table as a claim."""
    names = titles(root, data)
    if not names:
        return []
    table = f"{task}/{FILE}"
    there = (root / table).is_file()
    return ["", say("review.package.standards", file=standards.shown(root), count=len(names)), "",
            say("review.package.standards.table", table=table) if there else say("review.package.standards.none")]
