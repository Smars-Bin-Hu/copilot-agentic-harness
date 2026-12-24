"""The mark of a session that runs unattended: nobody is at the screen to approve a call or to answer a question.

One file per Copilot session: `.harness/runtime/unattended/<session id>.json`. The runtime folder is a guardrail path, so the agent writes none. The board writes the mark before the first message of the chat;
the gate and the task module look for it by the session id at each call. A session with no file is an ordinary one and costs this one look, nothing else.

The record: `{session, event, task, started_at, deadline, limit, refusals, calls, ended, ended_at}`, times in seconds since 1970. A file that cannot be read counts as ended: every call is refused."""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import config
from .state import atomic_write, state_lock

FOLDER = Path(".harness") / "runtime" / "unattended"
KIND = "unattended"  # `facts.kind` of a refusal made because nobody is at the screen
KEEP_CALLS = 20  # the refused calls the record keeps, the first ones
WHAT_CHARS = 300
_SESSION = re.compile(r"[A-Za-z0-9_-]{1,80}")


def path(root: Path, session_id: str) -> Path:
    """The mark file of a session. An id that is not of the shape names a file that is never written."""
    name = str(session_id or "")
    if not _SESSION.fullmatch(name):
        return Path(root) / FOLDER / ".none" / "none"
    return Path(root) / FOLDER / (name + ".json")


def session_of(event: Any, parent: str = "") -> str:
    """The session whose mark judges a hook event. `parent` is `parent_session_id` of the session state: a subagent that runs in a session of its own (VS Code) is judged by the session that called it.
    Copilot CLI already names the parent's session on a subagent's call."""
    return str(parent or event.session_id or "")


_PATH_KEY = re.compile(r"path|uri|destination", re.IGNORECASE)  # an argument of a write tool that may name a file
_PATCH_LINE = re.compile(r"\*\*\* (?:(?:Add File|Update File|Delete File|Move to):[ \t]*(\S.*?)|Begin Patch|End Patch|End of File)[ \t]*")
_PATCH_MARK = re.compile(r"\s*\*\*\*")
TARGET_DEPTH = 4


def _patch_targets(text: str) -> Optional[List[str]]:
    """The files a patch adds, updates, deletes or moves to; None when a line looks like a header and is none that is known."""
    found: List[str] = []
    for line in text.splitlines():
        if _PATCH_MARK.match(line):
            header = _PATCH_LINE.fullmatch(line)
            if header is None:
                return None
            if header.group(1):
                found.append(header.group(1))
    return found


def write_targets(tool: str, arguments: Dict[str, Any], paths: List[str]) -> Optional[List[str]]:
    """Every file a write call names: the paths the adapter read, every argument that may name one (at any depth) and the headers of a patch. None when one of them cannot be read, or nothing is named."""
    found: List[str] = [str(item) for item in paths]
    patched = False

    def walk(value: Any, key: str, depth: int) -> bool:
        nonlocal patched
        if isinstance(value, (dict, list)):
            if depth > TARGET_DEPTH:
                return False
            items = value.items() if isinstance(value, dict) else ((key, item) for item in value)
            return all(walk(item, str(name), depth + 1) for name, item in items)
        if _PATH_KEY.search(key):
            if not isinstance(value, str) or not value:
                return False
            found.append(value)
        elif isinstance(value, str) and (value.lstrip().startswith("*** Begin Patch") or (key in ("input", "patch") and "***" in value)):
            named = _patch_targets(value.lstrip())
            if not named:
                return False
            patched = True
            found.extend(named)
        return True

    if not walk(arguments, "", 0) or (tool == "apply_patch" and not patched):
        return None
    return found or None


def plain_target(raw: str) -> bool:
    """A path that can be read one way only: no `..`, no variable or `~`, no control character, no spelling Windows reads as another name, no file name that a pattern would turn into an option."""
    if not raw or raw != raw.strip() or raw[0] in "\"'~" or any(mark in raw for mark in "$%`") or any(ord(char) < 32 for char in raw):
        return False
    text = raw.replace("\\", "/")
    if text.lower().startswith("file://"):
        text = text[7:].lstrip("/")
    parts = text.split("/")
    for index, part in enumerate(parts):
        if part in ("", "."):
            continue
        if re.fullmatch(r"[A-Za-z]:", part) and index <= 1:
            continue
        if part == ".." or part[-1] in ". " or ":" in part or part.startswith("-"):
            return False
    return True


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _load(target: Path) -> Optional[Dict[str, Any]]:
    value = config.read_json(target)
    if not isinstance(value, dict) or not _number(value.get("deadline")) or not _number(value.get("limit")) or not _number(value.get("refusals")) or not isinstance(value.get("calls"), list):
        return {"broken": True}
    return dict(value)


def read(root: Path, session_id: str) -> Optional[Dict[str, Any]]:
    """The record; None when there is no file; `{"broken": True}` when it is there and cannot be read."""
    target = path(root, session_id)
    try:
        try:
            return _load(target)
        except (FileNotFoundError, NotADirectoryError):
            return None
        except OSError:  # a writer may be replacing the file (Windows): read once more while no writer can be at it
            with state_lock(target):
                return _load(target)
    except Exception:  # noqa: BLE001 - a mark that cannot be read is not freer: the run has ended
        return {"broken": True}


def state(root: Path, session_id: str, now: Optional[float] = None) -> str:
    """"" (an ordinary session), "on" (unattended) or "ended" (unattended, and every call is refused)."""
    record = read(root, session_id)
    if record is None:
        return ""
    if record.get("broken") or record.get("ended") or (time.time() if now is None else now) >= record["deadline"] or record["refusals"] >= record["limit"]:
        return "ended"
    return "on"


def mark(root: Path, session_id: str, event: str, deadline: float, limit: int, task: str = "", now: Optional[float] = None) -> bool:
    """Write the mark of a session. A record that is there only gets its empty fields filled: the refusals counted stay. False when it was not written (the caller then does not send the first message)."""
    if not _SESSION.fullmatch(str(session_id or "")):
        return False
    target = path(root, session_id)
    try:
        with state_lock(target):
            record = read(root, session_id)
            if record is not None and record.get("broken"):
                return False
            given = {"session": session_id, "event": event, "task": task, "deadline": deadline, "limit": limit}
            if record is None:
                record = dict(given, started_at=time.time() if now is None else now, refusals=0, calls=[], ended="", ended_at=0)
            else:
                record.update({key: value for key, value in given.items() if not record.get(key)})
            atomic_write(target, record)
        return True
    except Exception:  # noqa: BLE001 - see above
        return False


def refused(root: Path, session_id: str, call: Dict[str, Any], now: Optional[float] = None) -> Dict[str, Any]:
    """Count one refusal of `call` (`{tool, what, why}`); at the limit the run is recorded as ended. Returns the record ({} with no readable one). A write that fails raises: the caller refuses the call all the same."""
    stamp = time.time() if now is None else now
    with state_lock(path(root, session_id)):
        record = read(root, session_id)
        if record is None or record.get("broken"):
            return {}
        record["refusals"] += 1
        if len(record["calls"]) < KEEP_CALLS:
            record["calls"].append({"at": stamp, "tool": str(call.get("tool") or ""), "what": str(call.get("what") or "")[:WHAT_CHARS], "why": str(call.get("why") or "")[:WHAT_CHARS]})
        if record["refusals"] >= record["limit"] and not record.get("ended"):
            record["ended"], record["ended_at"] = "refusals", stamp
        atomic_write(path(root, session_id), record)
    return record


def end(root: Path, session_id: str, why: str, now: Optional[float] = None) -> bool:
    """Record that the run has ended: `deadline`, `refusals`, `no_task`, `stopped` or `restart`. The first reason stays. True when it was written."""
    if read(root, session_id) is None:
        return False
    try:
        with state_lock(path(root, session_id)):
            record = read(root, session_id)
            if record is None or record.get("broken") or record.get("ended"):
                return False
            record["ended"], record["ended_at"] = why, time.time() if now is None else now
            atomic_write(path(root, session_id), record)
        return True
    except Exception:  # noqa: BLE001 - the deadline and the limit still end it
        return False


def clear(root: Path, session_id: str) -> bool:
    """A person takes the chat over: the mark goes. True when there was one."""
    target = path(root, session_id)
    if read(root, session_id) is None:
        return False
    try:
        with state_lock(target):
            target.unlink()
        return True
    except OSError:
        return False
