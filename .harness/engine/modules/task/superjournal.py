"""The journal of the super agent: one JSON line per event in `journal/<local day>.jsonl` of its home (super agent rework, step 30; design section 8).

Kinds: `turn` (one turn), `did` (what it pressed: a line at the start and one at the end), `pressed` (what the person pressed), `note` (a task's news), `loop` (a follow-up changed),
`home` (it changed its home), `chat` (1.9.20, `superspare`: a switch to another chat, a standby made, a compaction, each with its seconds), `over` (written by this module: the day got too big). Only code writes here.

Limits: a line is 2 KB; the words of a person (`said`, `you`, `words`) are cut to 300 characters; a `did` line may carry the text it sent (`text`) up to 12 KB on top.
After 5 MB in a day no more lines are written; the last line says how many were left out (`{"kind": "over", "n": 3}`). Every text has the home folder name replaced (`redact.home`) before it is written; nothing else is masked.
Appends go through the lock of the home (`superhome.lock`). Reading is one pass: a line that is not JSON, or has no `kind`, is that one line bad.
Days older than 30 are merged into `journal/<yyyy-mm>.jsonl` (`merge_old`); the caller runs it (the board at its start).
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from core import redact

from . import superhome

KINDS = ("turn", "did", "pressed", "note", "loop", "home", "advice", "chat", "clean", "over")  # advice (1.9.20): one line for each advice on a requirement or plan, with its seconds (`superadvice.read`)
LINE_BYTES = 2048
QUOTE_CHARS = 300
QUOTED = ("said", "you", "words")
TEXT_BYTES = 12 * 1024  # what a `did` line may carry of the text it sent
DAY_BYTES = 5 * 1024 * 1024
MERGE_DAYS = 30
READ_BYTES = DAY_BYTES + 1024 * 1024  # a day file is read up to this; a month is merged from many days, so it is read to a larger cap
KEY = re.compile(r"^\d{4}-\d{2}(?:-\d{2})?$")
PROTECTED = ("at", "kind")  # the `text` of a `did` line is kept apart and cut to TEXT_BYTES; a `text` of any other line is cut like any field (a long one passed whole while long runs were masked)


def _plain(value: Any) -> Any:
    """A field value as the journal keeps it: text, a number, a flag or nothing. Anything else is written as its JSON text."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return redact.home(value)
    try:
        return redact.home(json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str))
    except (TypeError, ValueError, RecursionError):
        return redact.home(str(value))


def _cut_chars(text: str, size: int) -> str:
    return text if len(text) <= size else text[: max(0, size - 1)] + "…"


def _cut_bytes(text: str, size: int) -> str:
    data = text.encode("utf-8")
    return text if len(data) <= size else data[: max(0, size - 3)].decode("utf-8", "ignore") + "…"


def _size(record: Dict[str, Any]) -> int:
    return len(json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def line_of(kind: str, fields: Dict[str, Any], moment: datetime) -> str:
    """The line for one event, within the limits. The text a `did` line sent is cut to TEXT_BYTES; the other fields together to LINE_BYTES."""
    record: Dict[str, Any] = {"at": moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "kind": kind}
    text: Optional[str] = None
    for name, value in fields.items():
        if name in ("at", "kind"):
            continue
        value = _plain(value)
        if name == "text" and kind == "did" and isinstance(value, str):
            text = _cut_bytes(value, TEXT_BYTES)
            continue
        if name in QUOTED and isinstance(value, str):
            value = _cut_chars(value, QUOTE_CHARS)
        record[str(name)] = value
    while _size(record) > LINE_BYTES:  # shrink the longest text; a field that is short already goes
        longest = max((name for name, value in record.items() if name not in PROTECTED and isinstance(value, str)), key=lambda name: len(record[name]), default="")
        if longest and len(record[longest]) > 24:
            record[longest] = _cut_chars(record[longest], len(record[longest]) // 2)
            continue
        loose = [name for name in record if name not in PROTECTED]
        if not loose:
            break
        del record[loose[-1]]
    if text is not None:
        record["text"] = text
    return json.dumps(record, ensure_ascii=False, separators=(",", ":"))


def file_of(root: Path, key: str) -> Optional[Path]:
    return superhome.path(root, f"journal/{key}.jsonl") if KEY.match(key) else None


def append(root: Path, kind: str, moment: Optional[datetime] = None, **fields: Any) -> bool:
    """Add one line to the journal of the day. True when it was written. Never raises: a journal that cannot be written must not stop a turn."""
    if kind not in KINDS or kind == "over":
        return False
    try:
        moment = moment or superhome.now()
        line = line_of(kind, fields, moment).encode("utf-8") + b"\n"
        target = file_of(root, superhome.local_day(moment))
        if target is None:
            return False
        with superhome.lock(root):
            if not superhome.prepare(root).ok:
                return False
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                size = target.stat().st_size
            except FileNotFoundError:
                size = 0
            if size >= DAY_BYTES:
                _over(target)
                return False
            with open(str(target), "ab") as handle:
                handle.write((b"\n" if _torn(target, size) else b"") + line)
        return True
    except (OSError, TimeoutError, ValueError):
        return False


def _torn(target: Path, size: int) -> bool:
    """The file does not end with a newline (a write was cut): the next line starts on its own, so that only the cut line is bad."""
    if size == 0:
        return False
    try:
        with open(str(target), "rb") as handle:
            handle.seek(size - 1)
            return handle.read(1) != b"\n"
    except OSError:
        return False


def _over(target: Path) -> None:
    """One more line left out: the last line counts up when it is the `over` line; else one is added."""
    with open(str(target), "r+b") as handle:
        size = handle.seek(0, 2)
        handle.seek(max(0, size - 256))
        tail = handle.read()
        body = tail.rstrip(b"\n")
        edge = body.rfind(b"\n")
        try:
            found = json.loads(body[edge + 1:].decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            found = None
        if isinstance(found, dict) and found.get("kind") == "over" and isinstance(found.get("n"), int):
            count, start, prefix = found["n"] + 1, size - len(tail) + edge + 1, b""
        else:
            count, start, prefix = 1, size, b"" if tail.endswith(b"\n") else b"\n"
        line = {"at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "kind": "over", "n": count}
        handle.seek(start)
        handle.truncate()
        handle.write(prefix + json.dumps(line, separators=(",", ":")).encode("utf-8") + b"\n")


def read(root: Path, key: str) -> Dict[str, Any]:
    """A day (`2026-11-29`) or a month (`2026-10`) in one pass: `{lines: [dict], bad: n, problem: str}`. A line that is not JSON, not an object, or has no `kind` is counted in `bad` and nothing else is lost."""
    target = file_of(root, key)
    out: Dict[str, Any] = {"lines": [], "bad": 0, "problem": ""}
    if target is None:
        out["problem"] = "outside"
        return out
    opened = superhome.gate(root)  # a newer format is not read
    if not opened.ok:
        out["problem"] = opened.why
        return out
    taken = 0
    try:
        with open(str(target), "rb") as handle:
            for raw in handle:
                taken += len(raw)
                if taken > (READ_BYTES if len(key) == 10 else 32 * READ_BYTES):
                    out["problem"] = "big"
                    break
                if len(raw) > TEXT_BYTES + 2 * LINE_BYTES:
                    out["bad"] += 1
                    continue
                try:
                    found = json.loads(raw.decode("utf-8"))
                except (ValueError, UnicodeDecodeError, RecursionError):
                    out["bad"] += 1
                    continue
                if isinstance(found, dict) and isinstance(found.get("kind"), str):
                    out["lines"].append(found)
                else:
                    out["bad"] += 1
    except FileNotFoundError:
        out["problem"] = "missing"
    except OSError:
        out["problem"] = "bad"
    return out


def days(root: Path) -> List[str]:
    """The day files there are, oldest first."""
    folder = superhome.path(root, "journal")
    if folder is None or not folder.is_dir():
        return []
    return sorted(item.name[:-6] for item in folder.iterdir() if re.fullmatch(r"\d{4}-\d{2}-\d{2}\.jsonl", item.name) and item.is_file() and not item.is_symlink())


def merge_old(root: Path, today: Optional[date] = None) -> int:
    """Merge each day older than MERGE_DAYS into the file of its month; returns the days merged. A day whose bytes are in the month file already (a merge that stopped half way) is only removed. Never raises."""
    merged = 0
    try:
        limit = (today or date.fromisoformat(superhome.local_day())) - timedelta(days=MERGE_DAYS)
        old = [day for day in days(root) if date.fromisoformat(day) < limit]
        if not old:
            return 0
        with superhome.lock(root):
            if not superhome.prepare(root).ok:
                return 0
            for day in old:
                source, month = file_of(root, day), file_of(root, day[:7])
                if source is None or month is None:
                    continue
                data = source.read_bytes()
                before = month.read_bytes() if month.exists() else b""
                if data and data not in before:
                    if data and not data.endswith(b"\n"):
                        data += b"\n"
                    superhome.put(month, before + (b"\n" if before and not before.endswith(b"\n") else b"") + data)
                source.unlink()
                merged += 1
    except (OSError, TimeoutError, ValueError):
        pass
    return merged
