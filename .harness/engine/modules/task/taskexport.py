"""The published copy of one task, in this copy's own folder of the team folder (`core/teamfolder.py`):

  index.json            one summary row for each of this person's tasks
  <task>/card.json      the state card, written last
  <task>/files/         TASK.md REQ.md PLAN.md TODO.md
  <task>/chat.jsonl     one round a line: the prompt, the agent's text, the names of its tools
  <task>/dev/           the files of DEV/, same paths

Nothing else of the task goes: not `.task/` (approvals, connections, watched jobs), `READ/`, `RUNS/`, `REF/`, tool output or a subagent's text. Text goes through `redact.text`; a `DEV/`
file is not changed: one line that looks like a secret keeps the whole file back. What is kept back is named in `left_out`.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core import copilot_events, redact, tasks, teamfolder
from core.paths import long_path

from . import chatrounds, promptsource, tasklife, taskarchive

CARD = "card.json"
INDEX = "index.json"
CHAT = "chat.jsonl"
FILES = "files"
DEV = "dev"
FILE_CAP = 1024 * 1024
TASK_CAP = 20 * 1024 * 1024
TEXT_FILES = (tasks.TASK_FILE, tasks.REQ_FILE, tasks.PLAN_NAME, tasks.TODO_FILE)
EVENTS = ("create", "start", "close", "reopen", "new-round", "deliver", "promote", "recover", "pause", "unpause")  # not the approvals, the connections opened or the calls
ROW_KEYS = ("task", "kind", "status", "state", "domains", "links", "updated_at", "closed_at", "archived_at", "detail")

SECRET = "looks like a secret"
LINK = "a link"
BIG = "over 1 MB"
FULL = "over 20 MB for the task"
UNREADABLE = "could not be read"
OLD_ROUNDS = "the oldest rounds: over 1 MB"


def read_json(path: Path) -> Dict[str, Any]:
    try:
        with open(long_path(path), encoding="utf-8") as handle:
            found = json.load(handle)
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _place(own: Path, name: str, created: str) -> str:
    """`<name>`, or the first of `<name>-2`, `-3`, ... that is free or already holds this task (by `created_at`): an older task of the same name keeps its own."""
    number = 1
    while True:
        place = name if number == 1 else f"{name}-{number}"
        folder = own / place
        if not os.path.lexists(long_path(folder)):
            return place
        if not teamfolder.is_link(long_path(folder)):
            card = read_json(folder / CARD)
            if not card or card.get("created_at") == created:  # no card: an export of ours that stopped halfway
                return place
        number += 1


def _chat(root: Path, task: str, left: List[Dict[str, str]]) -> bytes:
    rounds = chatrounds.rounds_of(root, task)
    lines: List[str] = []
    size = 0
    for number in range(len(rounds) - 1, -1, -1):  # newest first: what does not fit is the oldest
        item = rounds[number]
        prompt = str(item.get("prompt") or "")
        row = {"n": number, "at": item.get("at", ""), "end": item.get("end", ""), "prompt": redact.text(promptsource.shown(prompt) or prompt),
               "text": redact.text("\n\n".join(item.get("texts") or [])), "tools": list(item.get("tools") or [])}
        line = json.dumps(row, ensure_ascii=False) + "\n"
        if not lines and len(line.encode("utf-8", "replace")) > FILE_CAP:
            row.update(prompt=row["prompt"][:FILE_CAP // 16], text=row["text"][:FILE_CAP // 16], tools=row["tools"][:200])
            line = json.dumps(row, ensure_ascii=False) + "\n"
        size += len(line.encode("utf-8", "replace"))
        if size > FILE_CAP:
            left.append({"file": CHAT, "why": OLD_ROUNDS})
            break
        lines.append(line)
    return "".join(reversed(lines)).encode("utf-8", "replace")


def _read(path: str) -> Tuple[Optional[bytes], str]:
    if teamfolder.is_link(path):
        return None, LINK
    try:
        if os.path.getsize(path) > FILE_CAP:
            return None, BIG
        with open(path, "rb") as handle:
            return handle.read(), ""
    except OSError:
        return None, UNREADABLE


def _dev_files(folder: Path) -> List[Tuple[str, str]]:
    """[(path under DEV/, full path)], sorted; a linked folder is listed as one entry and not walked."""
    base = long_path(folder)
    if teamfolder.is_link(base):
        return [("", base)] if os.path.lexists(base) else []
    found: List[Tuple[str, str]] = []
    for here, dirs, files in os.walk(base):
        linked = [name for name in dirs if teamfolder.is_link(os.path.join(here, name))]
        dirs[:] = [name for name in dirs if name not in linked]
        for name in files + linked:
            full = os.path.join(here, name)
            found.append((os.path.relpath(full, base).replace(os.sep, "/"), full))
    return sorted(found)


def _collect(root: Path, task: str) -> Tuple[Dict[str, bytes], List[Dict[str, str]]]:
    """(path in the copy -> bytes, what was left out), in the order the room of the task goes: files/, the chat, dev/."""
    folder = tasks.task_dir(root, task)
    out: Dict[str, bytes] = {}
    left: List[Dict[str, str]] = []
    total = 0

    def add(name: str, content: bytes) -> None:
        nonlocal total
        if len(content) > FILE_CAP:
            left.append({"file": name, "why": BIG})
        elif total + len(content) > TASK_CAP:
            left.append({"file": name, "why": FULL})
        else:
            out[name] = content
            total += len(content)

    for name in TEXT_FILES:
        path = long_path(folder / name)
        if os.path.lexists(path):
            content, why = _read(path)
            if content is None:
                left.append({"file": f"{FILES}/{name}", "why": why})
            else:
                add(f"{FILES}/{name}", redact.text(content.decode("utf-8", "replace")).encode("utf-8"))
    chat = _chat(root, task, left)
    if chat:
        add(CHAT, chat)
    for relative, full in _dev_files(tasks.dev_dir(root, task)):
        name = f"{DEV}/{relative}".rstrip("/")
        content, why = _read(full)
        if content is not None and any(redact.suspicious(line) for line in content.decode("utf-8", "replace").splitlines()):
            content, why = None, SECRET
        if content is None:
            left.append({"file": name, "why": why})
        else:
            add(name, content)
    return out, left


def _latest(data: Dict[str, Any]) -> str:
    """The later of `updated_at` and the time the task began to wait: the end of a turn writes only `waiting` (`tasklife.set_waiting`)."""
    updated = str(data.get("updated_at") or "")
    waiting = data.get("waiting") if isinstance(data.get("waiting"), dict) else {}
    since = str(waiting.get("since") or "")
    return since if (copilot_events.seconds(since) or 0.0) > (copilot_events.seconds(updated) or 0.0) else updated


def _card(root: Path, task: str, data: Dict[str, Any], person: str, code: str, place: str, archived_at: str, left: List[Dict[str, str]]) -> Dict[str, Any]:
    status = str(data.get("status") or "")
    return {
        "v": 1, "person": person, "code": code, "task": place, "kind": data.get("kind", ""), "status": status,
        "state": tasklife.task_row(root, task, data)["state"],  # the harness's own word, as the board's list has it
        "domains": [str(name) for name in data.get("domains") or []],
        "links": [str(item["ref"]) for item in data.get("links") or [] if isinstance(item, dict) and item.get("ref")],
        "created_at": data.get("created_at", ""), "updated_at": _latest(data),
        "closed_at": taskarchive.closed_at(data) if status == "closed" else "", "archived_at": archived_at,
        "events": [{"at": event.get("at", ""), "what": event["what"]} for event in data.get("events") or [] if isinstance(event, dict) and event.get("what") in EVENTS],
        "base": {name: str(item.get("base_commit") or "")[:10] for name, item in (data.get("targets") or {}).items() if isinstance(item, dict)},
        "left_out": left, "detail": True,
    }


def read_index(own: Path) -> List[Dict[str, Any]]:
    """The rows of index.json; when it cannot be read, made again from the cards of the folder: no task is dropped by a half-synced file."""
    rows = read_json(own / INDEX).get("tasks")
    if isinstance(rows, list):
        return [row for row in rows if isinstance(row, dict)]
    try:
        with os.scandir(long_path(own)) as found:
            names = sorted(entry.name for entry in found if entry.is_dir(follow_symlinks=False))
    except OSError:
        return []
    cards = [read_json(own / name / CARD) for name in names]
    return [{key: card.get(key, "") for key in ROW_KEYS} for card in cards if card]


def write_row(own: Path, row: Dict[str, Any]) -> None:
    rows = read_index(own)
    at = next((place for place, old in enumerate(rows) if old.get("task") == row["task"]), len(rows))
    rows[at:at + 1] = [row]
    teamfolder.write_json(own / INDEX, {"v": 1, "tasks": rows})


def _remove_gone(target: Path, keep: Dict[str, bytes]) -> None:
    """Take out of the copy what the task no longer has. No link is followed."""
    base = long_path(target)
    for top in (FILES, DEV):
        folder = os.path.join(base, top)
        if os.path.lexists(folder) and teamfolder.is_link(folder):
            raise OSError(f"a link in the team folder: {target / top}")
        for here, dirs, files in os.walk(folder, topdown=False):
            for name in files + [name for name in dirs if os.path.islink(os.path.join(here, name))]:
                full = os.path.join(here, name)
                if os.path.relpath(full, base).replace(os.sep, "/") not in keep:
                    os.unlink(full)
            if not os.listdir(here):
                os.rmdir(here)
    chat = os.path.join(base, CHAT)
    if CHAT not in keep and os.path.lexists(chat):
        os.unlink(chat)


def export(root: Path, task: str, team: Path, name: str = "", archived_at: str = "", sent: Optional[Dict[str, str]] = None) -> Optional[Tuple[str, str]]:
    """Write the copy of one task (`task`: its folder, in the repository or in the archive; `name`: the task's name, for one in the archive) into the team folder `team`.
    `sent`: folder -> hash of what was last written; the same content writes nothing. (folder, hash), or None for a task that is not published. Raises OSError."""
    name = name or Path(task).name
    if Path(task).name.startswith(".") or name.startswith("."):  # the tasks of the harness itself
        return None
    data = tasks.read(root, task)
    if data is None:
        return None
    if not team.is_dir():
        raise OSError(f"no such folder: {team}")
    person, code, folder = teamfolder.identity(root)
    own = team / folder
    place = _place(own, name, str(data.get("created_at") or ""))
    content, left = _collect(root, task)
    card = _card(root, task, data, person, code, place, archived_at, left)
    digest = hashlib.sha256(json.dumps([card, {path: hashlib.sha256(found).hexdigest() for path, found in content.items()}], sort_keys=True).encode("utf-8")).hexdigest()
    target = own / place
    if (sent or {}).get(place) == digest and os.path.isfile(long_path(target / CARD)):
        return place, digest
    os.makedirs(long_path(target), exist_ok=True)
    _remove_gone(target, content)
    for path, found in content.items():
        os.makedirs(long_path((target / path).parent), exist_ok=True)
        teamfolder.write_bytes(target / path, found)
    teamfolder.write_json(target / CARD, card)
    write_row(own, {key: card[key] for key in ROW_KEYS})
    return place, digest
