"""The mark of a session that runs unattended: nobody is at the screen to approve a call or to answer a question.

One file per Copilot session: `.harness/runtime/unattended/<session id>.json`. The runtime folder is a guardrail path, so the agent writes none. The board writes the mark before the first message of the chat;
the gate and the task module look for it by the session id at each call. A session with no file is an ordinary one and costs this one look, nothing else.

The record: `{session, event, task, started_at, deadline, limit, refusals, calls, ended, ended_at}`, times in seconds since 1970. A file that cannot be read counts as ended: every call is refused."""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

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


# The file tools a marked session may use: per tool, the arguments that hold a path (or a pattern of paths) and those that hold a text. A tool that is not here is refused, and so is an argument that
# is on neither side and holds a text: a place a tool is given under a name this table does not know would be judged by nobody. The names are those a hook payload carries (`tool_kinds.json`, `tools`);
# Copilot's own names (`view`, `rg`, `create`...) have no kind there, so the gate refuses them before it looks here. `multi_replace_string_in_file` names its files in `replacements`. A number or a
# true/false says nothing about where.
Table = Dict[str, Tuple[Tuple[str, ...], Tuple[str, ...]]]
_ONE = ("path", "file_path")
_EDITS = ("old_str", "new_str", "old_string", "new_string")
WRITE_TOOLS: Table = {
    "Write": (_ONE, ("file_text", "content")),
    "Edit": (_ONE, _EDITS),
    "create_file": (("filePath",), ("content",)),
    "replace_string_in_file": (("filePath",), ("oldString", "newString", "explanation")),
    "multi_replace_string_in_file": ((), ("explanation",)),
    "apply_patch": ((), ()),
}
PATCH_TOOLS = ("apply_patch", "Edit")  # a patch is one text under `input`; it reaches the hook under either name
_SEARCH = (("paths", "path", "glob"), ("pattern", "output_mode", "type"))
_GLOB = (("pattern", "paths", "path"), ())
READ_TOOLS: Table = {
    "Read": (("path", "file_path", "filePath"), ()),
    "read_file": (("filePath", "path"), ()),
    "list_dir": (("path",), ()),
    "Grep": _SEARCH,
    "Glob": _GLOB,
    "grep_search": (("includePattern",), ("query", "explanation")),
    "file_search": (("query",), ("explanation",)),  # the query is a pattern of paths
    "semantic_search": ((), ("query", "explanation")),
}
_PATCH_LINE = re.compile(r"\*\*\* (?:(?:Add File|Update File|Delete File|Move to):[ \t]*(\S.*?)|Begin Patch|End Patch|End of File)[ \t]*")
_PATCH_MARK = re.compile(r"\s*\*\*\*")
_BRACES = re.compile(r"\{([^{}]*)\}")
_NAME_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")
PATTERN_ARGS = ("pattern", "glob", "includePattern", "query")  # of the arguments that hold a path in `READ_TOOLS`, those that hold a pattern of paths
_PATTERN_MARKS = frozenset("_.-/*? :@+=~")  # what a pattern holds besides letters, digits and `{a,b}` of names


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


def _says_no_place(value: Any) -> bool:
    return all(_says_no_place(item) for item in value) if isinstance(value, list) else value is None or isinstance(value, (bool, int, float))


def write_targets(tool: str, arguments: Dict[str, Any], paths: List[str]) -> Optional[List[str]]:
    """Every file a write call names: the paths the adapter read, the path arguments of `WRITE_TOOLS` and the headers of a patch. None when the tool or an argument is not on the table, one of them
    cannot be read, or nothing is named."""
    if tool not in WRITE_TOOLS:
        return None
    keys, texts = WRITE_TOOLS[tool]
    found: List[str] = [str(item) for item in paths]
    patched = False
    for name, value in arguments.items():
        if name in keys:
            if not isinstance(value, str) or not value:
                return None
            found.append(value)
        elif name == "input" and tool in PATCH_TOOLS:
            named = _patch_targets(value.lstrip()) if isinstance(value, str) else None
            if not named:
                return None
            patched = True
            found.extend(named)
        elif name == "replacements" and tool == "multi_replace_string_in_file":
            for item in value if isinstance(value, list) else [None]:
                if not isinstance(item, dict) or set(item) - {"filePath", "oldString", "newString", "explanation"} or not isinstance(item.get("filePath"), str) or not item["filePath"]:
                    return None
                found.append(item["filePath"])
        elif not (name in texts and isinstance(value, str) or _says_no_place(value)):
            return None
    if tool == "apply_patch" and not patched:
        return None
    return found or None


def read_targets(tool: str, arguments: Dict[str, Any]) -> Tuple[Optional[List[str]], str]:
    """(every path and pattern of paths a read or search call of `READ_TOOLS` names, ""), or (None, the argument that is not on the table or cannot be read)."""
    keys, texts = READ_TOOLS[tool]
    found: List[str] = []
    for name, value in arguments.items():
        if name in keys:
            values = value if isinstance(value, list) else [value]
            if not all(isinstance(item, str) for item in values):
                return None, str(name)
            found.extend(values)
        elif not (name in texts and isinstance(value, str) or _says_no_place(value)):
            return None, str(name)
    return found, ""


def plain_pattern(text: str, pattern: bool = False) -> bool:
    """Does a path or a pattern of paths say what it says? No `~` in front (the home folder), and a `{...}` holds names only: `{.,x}./` would be `../` once the tool has taken the braces away.
    A `pattern` holds nothing else than letters, digits and `_PATTERN_MARKS`: a `\\.`, a `[.]` or a `@(.)` is another way to write a dot."""
    def names(found: Any) -> str:
        parts = found.group(1).split(",")
        return "" if all(_NAME_CHARS.intersection(part) and all(char in _NAME_CHARS or char in "*?.-" for char in part) for part in parts) else "{"

    rest = _BRACES.sub(names, text)
    if pattern and not all(char.isalnum() or char in _PATTERN_MARKS for char in rest):
        return False
    return not text.startswith("~") and "{" not in rest and "}" not in rest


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


def over(record: Dict[str, Any], now: Optional[float] = None) -> str:
    """"" while the run of this record is on; else why it is over: "broken", what `end` recorded, "refusals" or "deadline"."""
    if record.get("broken"):
        return "broken"
    if record.get("ended"):
        return str(record["ended"])
    if record["refusals"] >= record["limit"]:
        return "refusals"
    return "deadline" if (time.time() if now is None else now) >= record["deadline"] else ""


def state(root: Path, session_id: str, now: Optional[float] = None) -> str:
    """"" (an ordinary session), "on" (unattended) or "ended" (unattended, and every call is refused)."""
    record = read(root, session_id)
    if record is None:
        return ""
    return "ended" if over(record, now) else "on"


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
