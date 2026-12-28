"""`task archive`: move closed tasks out of `.workspace/sandbox/tasks/` into a folder of the person's choosing (M15-6).

  task archive                                    which tasks can be archived, and the folder last used
  task archive <name>... | --all  [--to DIR]      what would move where (nothing moves)
  task archive <name>... | --all  [--to DIR] --apply [--remember]   move them

One way only: there is no command that brings a task back. Only closed tasks move; an open one is refused, and so is
one whose promote stopped halfway or whose autorun is on. All are checked before the first one moves.

Each task folder moves whole to `DIR/<name>/`, its report folder (`.workspace/reports/tasks/<name>/`) to
`DIR/<name>/_report/`. 1.9.15: the name of an archived task is free again; a later task of the same name moves to
`DIR/<name>-2/` (the first folder that is free) and its entry says so (`folder`). `DIR/ARCHIVE.md` (for people) and `DIR/archive.json` (for scripts) get one entry per task.
The saved chat of a task (`.task/transcript.jsonl`) is deleted `transcript.keep_days` after its archive; nothing else in DIR is.
`--remember` keeps DIR in `user.override.json` (`archive_to`), a file of this computer only, that git does not keep.
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from core import config, copilot_events, logs, messages, render, state, tasks
from core.paths import long_path, utc_now
from core.registry import harness_version

from . import autorun, chatrounds, chatstream, common, streamindex, task as task_ops, taskpublish
from .common import CommandError

INDEX_MD = "ARCHIVE.md"
INDEX_JSON = "archive.json"
REPORT_FOLDER = "_report"
SETTING = "archive_to"
KEEP_DAYS = 30  # `transcript.keep_days` of task.json


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, **values)


def remembered(root: Path) -> str:
    value = config.policy_or_empty(root, "user").get(SETTING, "")  # a broken policy is doctor's to report
    return value if isinstance(value, str) else ""


def remember(root: Path, folder: Path) -> None:
    """Keep the folder in user.override.json, next to what the person already keeps there."""
    path = root / ".harness" / "policies" / f"user{config.OVERRIDE_SUFFIX}"
    data: Dict[str, Any] = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except ValueError as error:
            raise CommandError(say("archive.override_broken", file=str(path), error=error)) from None
    data[SETTING] = str(folder)
    state.atomic_write(path, data)


def closed_at(data: Dict[str, Any]) -> str:
    return next((event.get("at", "") for event in reversed(data.get("events") or []) if event.get("what") == "close"), data.get("updated_at", ""))


def why_not(data: Optional[Dict[str, Any]]) -> str:
    """Why a task cannot be archived, or an empty string."""
    if data is None:
        return say("archive.why.new")
    if data.get("status") != "closed":
        return say("archive.why.open")
    if (data.get("promote") or {}).get("state") == "partial":
        return say("archive.why.partial")
    if autorun.is_live(data):
        return say("archive.why.autorun")
    return ""


def candidates(root: Path) -> List[Dict[str, Any]]:
    rows = []
    for task in tasks.folders(root):
        data = tasks.read(root, task)
        rows.append({
            "name": task_ops.name_of(task), "task": task, "kind": (data or {}).get("kind", ""), "closed_at": closed_at(data) if data else "",
            "why_not": why_not(data),
        })
    return rows


def target_folder(root: Path, raw: str) -> Path:
    value = raw or remembered(root)
    if not value:
        raise CommandError(say("archive.to.missing"))
    folder = Path(value).expanduser()
    if not folder.is_absolute():
        raise CommandError(say("archive.to.relative", to=value))
    folder = folder.resolve()
    tasks_root = (root / tasks.TASKS_DIR).resolve()
    if folder == tasks_root or tasks_root in folder.parents:
        raise CommandError(say("archive.to.inside", to=str(folder)))
    if folder.exists() and not folder.is_dir():
        raise CommandError(say("archive.to.file", to=str(folder)))
    return folder


def archive(root: Path, names: List[str], everything: bool = False, to: str = "", apply: bool = False, keep: bool = False) -> Dict[str, Any]:
    rows = candidates(root)
    if not names and not everything:
        ready = [row for row in rows if not row["why_not"]]
        return {
            "can_archive": [{"name": row["name"], "kind": row["kind"], "closed_at": row["closed_at"]} for row in ready],
            "cannot": [{"name": row["name"], "why": row["why_not"]} for row in rows if row["why_not"]],
            "archive_to": remembered(root),
            "next": say("archive.next.list" if ready else "archive.next.none"),
            "_next_person": say("archive.person.list" if ready else "archive.next.none"),
        }
    folder = target_folder(root, to)
    by_name = {row["name"]: row for row in rows}
    if everything:
        chosen = [row for row in rows if not row["why_not"]]
    else:
        unknown = [name for name in names if task_ops.name_of(name) not in by_name]
        if unknown:
            raise CommandError(say("archive.unknown", names=", ".join(unknown)))
        chosen = [by_name[task_ops.name_of(name)] for name in dict.fromkeys(names)]
    refused = [{"name": row["name"], "why": row["why_not"]} for row in chosen if row["why_not"]]
    if refused:
        raise CommandError(say("archive.refused", refused="; ".join(f"{item['name']}: {item['why']}" for item in refused)))
    if not chosen:
        raise CommandError(say("archive.next.none"))
    plan = [{"name": row["name"], "from": row["task"], "to": str(folder / free_folder(folder, row["name"])), "report": (root / common.TASK_REPORTS_DIR / row["name"]).is_dir()} for row in chosen]
    if not apply:
        return {"to": str(folder), "folder_exists": folder.is_dir(), "would_move": plan, "next": say("archive.next.dry", count=len(plan)),
                "_next_person": say("archive.person.dry", count=len(plan))}
    known = read_index(folder)  # before anything moves: a broken index stops the run, it is never overwritten
    again = {row["name"] for row in chosen}
    known = [item for item in known if item.get("name") not in again or (folder / place_of(item)).is_dir()]  # a task moved back by hand and archived again: one entry, where it is now. An entry whose folder is still there is another task of that name (1.9.15): it stays
    folder.mkdir(parents=True, exist_ok=True)
    entries = []
    for row, step in zip(chosen, plan):
        data = tasks.read(root, row["task"]) or {}
        source, report = root / row["task"], root / common.TASK_REPORTS_DIR / row["name"]
        with taskpublish.moving(root, row["task"]) as moved:
            logs.keep_task_logs(root, source, data)  # 1.9.8: the hook logs of its sessions go with it
            shutil.move(long_path(source), long_path(step["to"]))  # to another drive it is a copy: a file deeper than 260 characters on Windows moves too
            if report.is_dir():
                shutil.move(long_path(report), long_path(Path(step["to"]) / REPORT_FOLDER))
            entry = {
                "name": row["name"], "kind": data.get("kind", ""), "tier": data.get("tier", ""), "closed_at": closed_at(data), "archived_at": utc_now(),
                "from": row["task"], "harness": harness_version(root),
            }
            if Path(step["to"]).name != row["name"]:
                entry["folder"] = Path(step["to"]).name  # 1.9.15: an older task of this name is archived here already
            entries.append(entry)
            moved(Path(step["to"]), row["name"], entry["archived_at"])
        write_index(folder, known + entries, [entry])  # after each move: a later failure leaves no task out of the index
    if keep:
        remember(root, folder)
    prune_transcripts(root, str(folder))
    taskpublish.clean(root)
    return {"archived": [entry["name"] for entry in entries], "to": str(folder), "remembered": keep, "next": say("archive.next.done", index=str(folder / INDEX_MD))}


def prune_transcripts(root: Path, folder: str, now: Optional[float] = None) -> List[str]:
    """Delete the saved chat (`transcript.jsonl`) and the stream the board kept (`stream.jsonl`) of the tasks archived in `folder` more than `transcript.keep_days` ago (0: never). The audit files stay. Never raises: it must not stop an archive or the board."""
    removed: List[str] = []
    try:
        days = float((config.policy_or_empty(root, "task").get("transcript") or {}).get("keep_days", KEEP_DAYS))
        if not folder or days <= 0:
            return removed
        limit = (time.time() if now is None else now) - days * 86400
        place = Path(folder)
        for entry in read_index(place):
            at = copilot_events.seconds(entry.get("archived_at"))
            name = place_of(entry)
            if not (at and at < limit and name and "/" not in name and "\\" not in name and name != ".."):
                continue
            gone = False
            for file_name in (chatrounds.FILE_NAME, chatstream.FILE_NAME, streamindex.FILE_NAME):  # the closing transcript, the stream the board kept while the chats ran, and its position index
                path = place / name / tasks.STATE_DIR / file_name
                if path.is_file():
                    path.unlink()
                    gone = True
            if gone:
                removed.append(name)
    except (OSError, ValueError, TypeError, CommandError):
        pass
    return removed


def place_of(entry: Dict[str, Any]) -> str:
    """The folder of an archived task inside the archive: its name, or `folder` when an older task of that name was there already (1.9.15)."""
    return str(entry.get("folder") or entry.get("name") or "")


def free_folder(folder: Path, name: str) -> str:
    """1.9.15: `<name>`, or the first of `<name>-2`, `<name>-3`, ... that is not in the archive folder yet. The name of an archived task is free for a new task, so two tasks of one name can end here."""
    if not (folder / name).exists():
        return name
    number = 2
    while (folder / f"{name}-{number}").exists():
        number += 1
    return f"{name}-{number}"


def read_index(folder: Path) -> List[Dict[str, Any]]:
    """The tasks archive.json already lists. A file that is not readable stops the archive: its entries must not be lost."""
    path = folder / INDEX_JSON
    if not path.exists():
        return []
    try:
        known = json.loads(path.read_text(encoding="utf-8")).get("tasks", [])
    except (ValueError, AttributeError) as error:
        raise CommandError(say("archive.index_broken", file=str(path), error=error)) from None
    return known if isinstance(known, list) else []


def write_index(folder: Path, everything: List[Dict[str, Any]], new: List[Dict[str, Any]]) -> None:
    """archive.json with every entry; ARCHIVE.md with the new ones added. The entries of other archive runs stay in both:
    ARCHIVE.md is a log, so a task archived twice has two rows there."""
    state.atomic_write(folder / INDEX_JSON, {"tasks": everything})
    page = folder / INDEX_MD
    lines = [] if page.exists() else [say("archive.index.head"), "", say("archive.index.columns"), "| --- | --- | --- | --- | --- | --- |"]
    lines += [f"| {entry['name']}{' (' + entry['folder'] + ')' if entry.get('folder') else ''} | {entry['kind']} | {entry['tier']} | {render.local_time(entry['closed_at'])} | {render.local_time(entry['archived_at'])} | {entry['from']} |" for entry in new]
    with page.open("a", encoding="utf-8") as out:
        out.write("\n".join(lines) + "\n")
