"""The completion point of a task: where the harness opens the independent check by itself (2026-12-16).

That the agent stopped says nothing about the work: it stops after every answer. So the Stop hook asks for no check and for no second delivery; the work moves on only here:

  a task that writes back (dev, fix, kb)   `task promote --dry-run` (`before_promote`): the code standards (`standardscheck.py`), the self-test on DEV, then the check, then the promote plan
  every other task                         `task deliver` (`after_deliver`): the delivery goes through, and the check is opened with it
                                           (a task that writes back may be delivered before its promote: the same self-test is asked for)

A round opened here is `whole`: it judges the whole result though steps of TODO.md may still be open (the promote itself is often the last step); its package lists them.
A run of autorun checks by its own checkpoints: nothing is opened for it here.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List

from core import messages, tasks
from core.paths import cli_command

from . import common, reviewcheck, standardscheck, task as task_ops, taskreview
from .common import CommandError

ENV = "DEV"
SELF_TEST_KINDS = ("dev", "fix")  # a knowledge base has nothing to run on DEV
FILES_SHOWN = 5
# The plan's own line (message `task.step.plan`), in a list, a heading or in bold. [ \t]: the value is on the same line.
_LINE = re.compile(r"^[ \t>*`#0-9.\[\]x-]{0,16}self[- ]test on dev[ \t*`]{0,6}[:\uff1a]([^\n]{0,400})", re.IGNORECASE | re.MULTILINE)
_SKIPPED = ("skipped", "\u8df3\u8fc7")


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, command=cli_command(), **values)


def skipped(root: Path, task: str) -> bool:
    """Nothing is run on DEV: the plan says so, with its reason, or the user said so (`task deliver --skipped "DEV: <why>"`, `accept.skip_runs`)."""
    if ENV in reviewcheck.not_run(root, task):
        return True
    try:
        text = tasks.plan_file(root, task).read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return False
    found = _LINE.search(text)
    return bool(found) and found.group(1).strip("*_`( \t").lower().startswith(_SKIPPED)


def self_test(root: Path, task: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """`state`: `none` (no record under RUNS/DEV/), `old` (files of DEV/ were written after the newest record: `files`), `ok`, or "" (nothing to look for: another kind, or the plan says skipped).
    Only what files can show: that there is a record, and that it is not older than the code. Whether it shows the right thing is the reviewer's to judge."""
    if data.get("kind") not in SELF_TEST_KINDS or skipped(root, task):
        return {"state": "", "files": []}
    runs = tasks.task_dir(root, task) / reviewcheck.RUNS_DIR
    stamps = [path.stat().st_mtime for folder in (runs.iterdir() if runs.is_dir() else []) if folder.is_dir() and folder.name.upper() == ENV
              for path in folder.rglob("*") if path.is_file() and not path.is_symlink()]
    if not stamps:
        return {"state": "none", "files": []}
    base, newest = tasks.base_dir(root, task), max(stamps)
    later: List[str] = []
    for key, path in task_ops.dev_files(root, task):
        if path.stat().st_mtime <= newest:
            continue
        if (base / key).is_file() and common.sha256_file(base / key) == common.sha256_file(path):
            continue  # as fetched: not the task's work
        later.append(f"{tasks.DEV_NAME}/{key}")
    return {"state": "old" if later else "ok", "files": later}


def shown(files: List[str]) -> str:
    return ", ".join(f"`{name}`" for name in files[:FILES_SHOWN]) + (f" (+{len(files) - FILES_SHOWN})" if len(files) > FILES_SHOWN else "")


def self_test_text(task: str, found: Dict[str, Any]) -> str:
    """Why the check is not opened: no record (`none`), or one older than the code (`old`)."""
    return say("promote.selftest.none", task=task) if found["state"] == "none" else say("promote.selftest.old", task=task, files=shown(found["files"]))


def open_check(root: Path, task: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """Opens the check, or gives the one that is open. Refused: work for a repository with no verdicts on the company's code standards or no self-test on DEV of this code, whichever command opens the check; and whatever `taskreview.start` refuses."""
    if data.get("target_mode") and not taskreview.summary(root, task, data)["pending_round"]:
        standardscheck.require(root, task, data)  # before the self-test: what it finds changes the code
        found = self_test(root, task, data)
        if found["state"] in ("none", "old"):
            raise CommandError(self_test_text(task, found))
    return taskreview.start(root, task, whole=True)


def before_promote(root: Path, task: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """At the dry run. {}: the promote plan can be made (no check is asked for, it passed or was waived, or there is nothing to check). Else the check it opened, or the one that is open.
    Refused, with no check opened: no self-test on DEV, a run of the person that is not back, the checks used up, work that did not change since its FAIL."""
    if tasks.autorun_live(data) or not data.get("target_mode") or not taskreview.needs_check(root, task, data):
        return {}
    info = taskreview.summary(root, task, data)
    try:
        opened = open_check(root, task, data)
    except CommandError as error:
        raise CommandError(say("review.promote.refused", n=info["n"], passes=info["passes"], task=task) + str(error)) from error
    return {**opened, "dry_run": False, "next": say("promote.check_opened", round=opened["round"], next=opened["next"])}


def after_deliver(root: Path, task: str) -> str:
    """After a delivery: what the agent does now, or "" when nothing is to be checked. A delivery is never refused for its checks; when none can be opened, the words say why."""
    data = task_ops.read(root, task)
    if tasks.autorun_live(data) or not taskreview.needs_check(root, task, data):
        return ""
    early = taskreview.not_ready(root, task, data)
    try:
        if early:
            raise CommandError(early)
        opened = open_check(root, task, data)
    except CommandError as error:
        return say("accept.delivered.no_check", why=str(error))
    return say("accept.delivered.check", next=opened["next"])
