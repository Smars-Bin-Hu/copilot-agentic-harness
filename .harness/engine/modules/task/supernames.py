"""The names the person uses for tasks (super agent rework, delivery 2; DESIGN-memory section 0 item 1 and section 2). Material for the agent, not a code decision: code never decides which task the words name.

`memory/names.json` of the home holds `{"<ref>": {"task": "<task>", "picked": 2, "since": "<time>"}}`. Code writes it, from the candidate buttons the person presses: the same `ref` pressed twice for the same task is recorded.
At most MAX_NAMES. Every turn that carries the stable block shows them to the agent as "Names the person uses: '<ref>' = <task>" (`supercontext`); the agent decides what they mean.

  pick(root, ref, task, open_tasks, moment)   one press. `{ref, task}` when this press recorded a name, else None. A press for a task that is not open counts nothing. A `ref` that was pressed for two tasks is never recorded (ambiguous).
  unname(root, ref)                           the undo of the "noted" line: the name is removed, and that ref for that task is never counted again (`removed` in the record; `pick` skips the pair).
  tidy(root, open_tasks)                      the names of tasks that are not open any more are removed; returns what went.
  shown(root)                                 `{ref: task}` for the agent: nothing unless the file is the one code wrote (see below).
  trust(root)                                 the person says the file as it is now is fine.

The presses that did not make a name yet (and which tasks they named), and the pairs the person removed (`removed`: ref -> tasks), are kept in `.harness/runtime/super-names.json` with the hash of the names file as code wrote it. A names file that differs from that hash was changed by hand or copied in:
it is not shown to the agent (`trusted` False) until `trust`. A home copied in from elsewhere has no hash, so its names file is not trusted either.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from core import state
from core.paths import runtime_dir

from . import superhome, superjournal

FILE = "memory/names.json"
RECORD = "super-names.json"  # in `.harness/runtime/`
MAX_NAMES = 100
NEEDED = 2  # presses of the same ref for the same task
MAX_PENDING = 200  # refs with presses that are not a name yet
MAX_REMOVED = 200  # refs kept in the removed list
REF_CHARS, TASK_CHARS = 80, 120


def _path(root: Path) -> Path:
    return runtime_dir(Path(root)) / RECORD


def _record(root: Path) -> Dict[str, Any]:
    try:
        found = json.loads(_path(root).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        found = None
    found = found if isinstance(found, dict) else {}
    picks = found.get("picks")
    removed = found.get("removed")
    return {"hash": str(found.get("hash") or ""), "picks": picks if isinstance(picks, dict) else {}, "removed": removed if isinstance(removed, dict) else {}}


def _save(root: Path, record: Dict[str, Any]) -> None:
    try:
        state.atomic_write(_path(root), record)
    except OSError:
        pass  # a press that is not kept is a press that does not count: a name is not made by mistake


def _digest(root: Path) -> str:
    """The hash of the names file as it is on disk; '' when there is none."""
    target = superhome.path(root, FILE)
    try:
        return hashlib.sha256(target.read_bytes()).hexdigest() if target is not None and target.is_file() and not target.is_symlink() else ""
    except OSError:
        return "unreadable"


def key_of(ref: Any) -> str:
    return " ".join(str(ref or "").split())[:REF_CHARS]


def _read(root: Path) -> Dict[str, Dict[str, Any]]:
    found = superhome.read_json(Path(root), FILE).value
    out: Dict[str, Dict[str, Any]] = {}
    for ref, one in (found.items() if isinstance(found, dict) else []):
        if isinstance(ref, str) and ref.strip() and isinstance(one, dict) and isinstance(one.get("task"), str) and one["task"].strip():
            out[ref] = {"task": one["task"].strip()[:TASK_CHARS], "picked": int(one["picked"]) if isinstance(one.get("picked"), int) and not isinstance(one.get("picked"), bool) else NEEDED, "since": str(one.get("since") or "")}
    return out


def trusted(root: Path) -> bool:
    """The names file is the one code wrote (or there is none)."""
    digest = _digest(Path(root))
    return digest == "" or digest == _record(Path(root))["hash"]


def read(root: Path) -> Dict[str, Any]:
    """`{names: {ref: {task, picked, since}}, trusted}`; the names are what the file holds whether or not it is trusted (the page may show them)."""
    return {"names": _read(root), "trusted": trusted(root)}


def shown(root: Path) -> Dict[str, str]:
    """`{ref: task}` for the agent: empty while the file is not trusted."""
    found = read(root)
    return {ref: one["task"] for ref, one in found["names"].items()} if found["trusted"] else {}


def _write(root: Path, names: Dict[str, Dict[str, Any]], record: Dict[str, Any]) -> bool:
    if not names and superhome.path(root, FILE) is not None and not superhome.path(root, FILE).exists():
        record["hash"] = ""
        _save(root, record)
        return True
    done = superhome.write_json(root, FILE, names)
    if not done.ok:
        return False
    record["hash"] = _digest(root)
    _save(root, record)
    return True


def _log(root: Path, ops: str, moment: Optional[datetime] = None) -> None:
    superjournal.append(root, "home", moment=moment, via="names", ops=ops)


def pick(root: Path, ref: Any, task: Any, open_tasks: Set[str], moment: Optional[datetime] = None) -> Optional[Dict[str, str]]:
    """One press of a candidate button. Never raises."""
    root = Path(root)
    try:
        ref_key, name = key_of(ref), str(task or "").strip()
        if not ref_key or not name or name not in open_tasks:
            return None
        if not trusted(root):
            return None  # the file is not the one code wrote: no new name goes into it
        names = _read(root)
        if ref_key in names:
            return None
        record = _record(root)
        if name in (record["removed"].get(ref_key) or []):
            return None  # the person removed this name: pressing again does not bring it back
        picks = record["picks"]
        mine = picks.get(ref_key) if isinstance(picks.get(ref_key), dict) else {}
        mine[name] = int(mine.get(name) or 0) + 1
        picks[ref_key] = mine
        while len(picks) > MAX_PENDING:
            picks.pop(next(iter(picks)))
        if len(mine) != 1 or mine[name] < NEEDED or len(names) >= MAX_NAMES:
            _save(root, record)  # not yet, or two tasks for one ref, or no room
            return None
        names[ref_key] = {"task": name, "picked": mine[name], "since": (moment or superhome.now()).strftime("%Y-%m-%dT%H:%M:%S%z")}
        picks.pop(ref_key, None)
        if not _write(root, names, record):
            return None
        _log(root, f"name '{ref_key}' = {name}", moment)
        return {"ref": ref_key, "task": name}
    except Exception:  # noqa: BLE001 - a helper: the chat does not depend on it
        return None


def unname(root: Path, ref: Any) -> Dict[str, Any]:
    """Remove one name. `{ok: true}` or `{ok: false, why: gone | failed}`."""
    root = Path(root)
    try:
        names = _read(root)
        key = key_of(ref)
        if key not in names:
            return {"ok": False, "why": "gone"}
        task = names.pop(key)["task"]
        record = _record(root)
        gone = [one for one in record["removed"].get(key) or [] if isinstance(one, str)]  # kept in the record, not in names.json: the agent never sees it
        record["removed"][key] = (gone if task in gone else gone + [task])[-10:]
        record["picks"].pop(key, None)  # the old presses are not carried over to a later name
        while len(record["removed"]) > MAX_REMOVED:
            record["removed"].pop(next(iter(record["removed"])))
        if not _write(root, names, record):
            return {"ok": False, "why": "failed"}
        _log(root, f"unname '{key}' = {task}")
        return {"ok": True}
    except Exception:  # noqa: BLE001
        return {"ok": False, "why": "failed"}


def tidy(root: Path, open_tasks: Set[str]) -> List[str]:
    """Remove the names of tasks that are not open (closed or archived). Only a trusted file is touched. Returns the refs that went."""
    root = Path(root)
    try:
        if not trusted(root):
            return []
        names = _read(root)
        gone = [ref for ref, one in names.items() if one["task"] not in open_tasks]
        if not gone:
            return []
        for ref in gone:
            names.pop(ref)
        if not _write(root, names, _record(root)):
            return []
        for ref in gone:
            _log(root, f"name '{ref}' removed: its task is not open")
        return gone
    except Exception:  # noqa: BLE001
        return []


def trust(root: Path) -> Dict[str, Any]:
    """The person says the names file as it is now is fine."""
    root = Path(root)
    try:
        record = _record(root)
        record["hash"] = _digest(root)
        _save(root, record)
        return {"ok": True}
    except Exception:  # noqa: BLE001
        return {"ok": False, "why": "failed"}
