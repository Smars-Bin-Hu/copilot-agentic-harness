"""JSONL logs under .harness/runtime/logs/. Logging must never raise.

  hook-errors.jsonl                 what went wrong inside the hook (one file)
  <surface>/<session id>.jsonl      one line per hook call of that session (written by the observe module)

1.9.8: a task keeps its own copy of the logs of its sessions (`<task>/.task/hooklogs/<surface>/<session id>.jsonl`, `keep_task_logs`), made when it is closed, before it is
archived and before the cleanup deletes a log. Writers use `session_log_path`; a reader of one task's log uses `reading_path` (the runtime log, else the task's copy).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import traceback
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Set, Tuple

from . import filecache
from .paths import logs_dir, utc_now

_UNSAFE = re.compile(r"[^A-Za-z0-9._-]")


def _append(root: Path, relative: str, record: Dict[str, Any]) -> None:
    try:
        path = logs_dir(root) / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, sort_keys=True, ensure_ascii=False) + "\n")
    except Exception:
        pass


def safe_name(value: str) -> str:
    """A session id as a file name. Ids are uuids; anything else is made safe, not rejected."""
    return _UNSAFE.sub("_", value).replace("..", "_").lstrip(".")[:120] or "unknown"


def session_log_path(root: Path, surface: str, session_id: str) -> Path:
    return logs_dir(root) / safe_name(surface) / (safe_name(session_id) + ".jsonl")


def log_error(root: Path, where: str, error: BaseException, sample: str = "") -> None:
    """`sample` is the start of the raw hook input. It shows the shape of a payload the engine could not read."""
    entry = {
        "at": utc_now(),
        "where": where,
        "error": f"{type(error).__name__}: {error}",
        "traceback": "".join(traceback.format_exception(type(error), error, error.__traceback__))[-2000:],
    }
    if sample:
        entry["sample"] = sample[:1500]
    _append(root, "hook-errors.jsonl", entry)


def log_call(root: Path, record: Dict[str, Any]) -> None:
    """One line per hook.py call, in the log of its session. A call with no session (the input was unreadable) is in hook-errors."""
    if not record.get("session_id"):
        return
    record = dict(record)
    record["at"] = utc_now()
    _append(root, f"{safe_name(str(record.get('surface') or 'unknown'))}/{safe_name(str(record['session_id']))}.jsonl", record)


def read_lines(path: Path) -> List[Dict[str, Any]]:
    """The lines of a JSONL file that parse. A half-written last line is skipped."""
    rows: List[Dict[str, Any]] = []
    try:
        for line in filecache.read_text(path).split("\n"):  # 1.8.25: the board server reads a log again only when it grew. Not splitlines(): a JSON text may hold U+2028
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                rows.append(row)
    except OSError:
        pass
    return rows


TAIL_SHARED = 768 * 1024  # the most a hook log's tail is asked for (`tasktrace.TAIL_BYTES`); in a board drawing one read of this size serves every caller


def _raw_tail(where: Path) -> bytes:
    """The size of the file (8 bytes) and its last TAIL_SHARED bytes."""
    with where.open("rb") as handle:
        size = handle.seek(0, 2)
        handle.seek(max(0, size - TAIL_SHARED))
        return size.to_bytes(8, "big") + handle.read()


def _tail_of(path: Path, max_bytes: int) -> Tuple[bool, str]:
    """(whether the file is longer than `max_bytes`, the text of its last `max_bytes` bytes). In a board drawing (a `one_pass`, with the file cache on) the file is read once for the pass, whatever the sizes the callers ask for
    (step 52: three callers asked three sizes and each opened the file; the log of a task at work is always younger than the cache's freshness rule, so none of it was kept); the pass's bytes are cut for each caller."""
    def tail(where: Path) -> Tuple[bool, str]:
        with where.open("rb") as handle:
            size = handle.seek(0, 2)
            handle.seek(max(0, size - max_bytes))
            return size > max_bytes, handle.read().decode("utf-8", errors="replace")

    if max_bytes > TAIL_SHARED or max_bytes <= 0 or not (filecache.enabled() and filecache.passing()):
        return filecache.kept(path, f"tail:{max_bytes}", tail)  # 1.8.25: the board server reads a log again only when it grew
    shared = filecache.in_pass("logtail\0" + os.fspath(path), lambda: filecache.kept(path, "tail:shared", _raw_tail))
    size, data = int.from_bytes(shared[:8], "big"), shared[8:]
    return size > max_bytes, (data if max_bytes >= len(data) else data[len(data) - max_bytes:]).decode("utf-8", errors="replace")


def read_tail(path: Path, max_bytes: int) -> List[Dict[str, Any]]:
    """The lines of a JSONL file that parse, from its last `max_bytes` only (the first line of a cut is dropped: it is half). Never raises.
    The board asks for every open task every few seconds: it must not read a whole log."""
    try:
        cut, text = _tail_of(path, max_bytes)
    except OSError:
        return []
    lines = text.splitlines()
    rows: List[Dict[str, Any]] = []
    for line in lines[1 if cut else 0:]:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


END_BYTES = 64 * 1024  # `ends` reads the start and the end of a log: a line longer than this sends it to the whole file
END_LINES = 20
_ends: Dict[str, Tuple[Tuple[int, int], Dict[str, Any], Dict[str, Any]]] = {}  # file -> (mtime and size, its first row, its last row)


def _row(line: bytes) -> Optional[Dict[str, Any]]:
    try:
        row = json.loads(line.decode("utf-8", errors="replace"))
    except ValueError:
        return None
    return row if isinstance(row, dict) else None


def ends(path: Path, info: Any) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """The first and the last row of a JSONL file that parse (`{}` when it has none), as `read_lines` would give them. `info`: its stat.
    The board asks which logs are a session's children for every open task every few seconds, and logs pile up until `harness logs prune`:
    reading each whole log each time made the board slower every day (1.6.109). A file is looked at again only when its time or size changed."""
    stamp = (info.st_mtime_ns, info.st_size)
    kept = _ends.get(str(path))
    if kept and kept[0] == stamp:
        return kept[1], kept[2]
    first: Optional[Dict[str, Any]] = None
    last: Optional[Dict[str, Any]] = None
    try:
        with path.open("rb") as handle:
            for _ in range(END_LINES):
                line = handle.readline()
                if not line:
                    break
                first = _row(line)
                if first is not None:
                    break
            size = handle.seek(0, 2)
            handle.seek(max(0, size - END_BYTES))
            lines = handle.read().splitlines()[1 if size > END_BYTES else 0:]  # the first line of a cut is half
        last = next((row for row in (_row(line) for line in reversed(lines)) if row is not None), None)
    except OSError:
        return {}, {}
    if first is None or last is None:  # no row near an end: the whole file says
        rows = read_lines(path)
        first, last = (rows[0], rows[-1]) if rows else ({}, {})
    _ends[str(path)] = (stamp, first, last)
    return first, last


TASK_COPY = ".task/hooklogs"  # 1.9.8: in a task folder, its copy of the hook logs of its sessions


def task_copy_path(task_dir: Path, surface: str, session_id: str) -> Path:
    return task_dir / TASK_COPY / safe_name(surface) / (safe_name(session_id) + ".jsonl")


def _copies(root: Path) -> Dict[str, Path]:
    from .tasks import TASKS_DIR  # local: tasks is the bigger module
    found: Dict[str, Path] = {}
    try:
        for path in sorted((root / TASKS_DIR).glob("*/" + TASK_COPY + "/*/*.jsonl")):
            found.setdefault(f"{path.parent.name}/{path.name}", path)
    except OSError:
        pass
    return found


def task_copies(root: Path, surface: str) -> Dict[str, Path]:
    """The copies the tasks kept of the logs of one surface, by file name (once per board drawing)."""
    prefix = safe_name(surface) + "/"
    held = filecache.in_pass(f"hooklog_copies\0{root}", lambda: _copies(root))
    return {key[len(prefix):]: path for key, path in held.items() if key.startswith(prefix)}


def reading_path(root: Path, surface: str, session_id: str) -> Path:
    """The file to read the hook log of a session from: the runtime log while it is there, else the copy a task kept of it (the cleanup deleted the runtime one); the runtime path
    (missing) when neither is there. The copies are listed once per board drawing (`filecache.in_pass`)."""
    live = session_log_path(root, surface, session_id)
    if live.is_file():
        return live
    copy = filecache.in_pass(f"hooklog_copies\0{root}", lambda: _copies(root)).get(f"{safe_name(surface)}/{safe_name(session_id)}.jsonl")
    return copy if copy is not None else live


def read_session(root: Path, surface: str, session_id: str) -> List[Dict[str, Any]]:
    return read_lines(reading_path(root, surface, session_id))


def sessions_of(data: Dict[str, Any]) -> List[Tuple[str, str]]:
    """(surface, session id) of every session a task's state names: its list of sessions and its current one."""
    found: List[Tuple[str, str]] = []
    for item in list(data.get("sessions") or []) + [{"session_id": data.get("session_id"), "surface": data.get("surface")}]:
        if isinstance(item, dict) and item.get("session_id"):
            pair = (str(item.get("surface") or "vscode"), str(item["session_id"]))
            if pair not in found:
                found.append(pair)
    return found


def _copy_one(source: Path, target: Path) -> bool:
    if not source.is_file() or (target.is_file() and target.stat().st_size == source.stat().st_size):
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(str(source), str(target))  # its time too: "last written" reads the same from the copy
    return True


def keep_task_logs(root: Path, task_dir: Path, data: Dict[str, Any]) -> int:
    """Copy the runtime hook log of each session of the task into the task folder (`task_copy_path`), and the logs of the subagents those sessions started (a log whose first
    row names one of them as `parent_session_id`). A copy the same size as its log is left. The number copied. Never raises: it must not stop a close, an archive or the cleanup."""
    copied = 0
    pairs = sessions_of(data)
    parents = {session for _surface, session in pairs}
    for surface, session in pairs:
        try:
            copied += _copy_one(session_log_path(root, surface, session), task_copy_path(task_dir, surface, session))
        except OSError:
            continue
    for surface in sorted({surface for surface, _session in pairs}):
        try:
            logged = sorted((logs_dir(root) / safe_name(surface)).glob("*.jsonl"))
        except OSError:
            continue
        for path in logged:
            try:
                if path.stem in parents or ends(path, path.stat())[0].get("parent_session_id") not in parents:
                    continue
                copied += _copy_one(path, task_copy_path(task_dir, surface, path.stem))
            except OSError:
                continue
    return copied


# --- 1.10: what a task's chats on the CLI way cost, kept when their Copilot record goes ---------------------------------------------

TASK_USAGE = ".task/cli-usage"  # in a task folder: the model calls of its Copilot CLI sessions, one file per session
USAGE_MARK = b'"session.usage_record"'  # the kind of the lines of Copilot's `events.jsonl` that record one model call (tokens, model, time)


def task_usage_path(task_dir: Path, session_id: str) -> Path:
    return task_dir / TASK_USAGE / (safe_name(session_id) + ".jsonl")


def keep_usage(events: Path, target: Path) -> bool:
    """Copy the model-call lines of a Copilot record (`events.jsonl`) to `target`, as they are: the estimate of what the calls cost (`core.byokcost`) reads either file.
    True: the target holds them now, or the record has none. False: they could not be read or written, so the record must not be deleted yet."""
    try:
        with open(events, "rb") as handle:
            lines = [raw if raw.endswith(b"\n") else raw + b"\n" for raw in handle if USAGE_MARK in raw]
        if not lines:
            return True
        data = b"".join(lines)
        if target.is_file() and target.stat().st_size >= len(data):  # the record only grows: a copy this long holds them all
            return True
        target.parent.mkdir(parents=True, exist_ok=True)
        spare = target.with_name(target.name + ".tmp")
        spare.write_bytes(data)
        os.replace(str(spare), str(target))
        return True
    except OSError:
        return False


def keep_task_usage(home: Path, task_dir: Path, data: Dict[str, Any]) -> Set[str]:
    """Before the Copilot CLI sessions of a closed task are deleted (`home`: the board's Copilot home): keep each one's model calls in the task folder (`task_usage_path`),
    so the task's report still says what it cost. The sessions whose calls could NOT be kept: their folders stay. Never raises."""
    failed: Set[str] = set()
    for _surface, session in sessions_of(data):
        if safe_name(session) != session:
            continue
        events = home / "session-state" / session / "events.jsonl"
        try:
            there = events.is_file()
        except OSError:
            there = True
        if there and not keep_usage(events, task_usage_path(task_dir, session)):
            failed.add(session)
    return failed


def session_files(root: Path) -> Iterator[Tuple[str, Path]]:
    """(surface, file) for every session log, oldest first by modification time."""
    base = logs_dir(root)
    if not base.is_dir():
        return iter(())
    found = [(path.parent.name, path) for path in base.glob("*/*.jsonl")]
    found.sort(key=lambda item: (item[1].stat().st_mtime, item[1].name))
    return iter(found)
