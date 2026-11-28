"""A position index for a task's stream (`chatstream`), so that one round is read from its own bytes and the round list needs no parse of the whole file (board 1.9, step 39).

The stream (`.task/stream.jsonl`) is append-only and, on a long task, many MB. Opening an old round used to read and parse all of it (`chatstream.read`). The index, kept beside the stream in
`.task/stream.idx.json`, holds for each turn (in the order `chatstream.read` gives them): the chat and id, the time and the first 40 characters of its text (what `chatstream.fit_entries`
needs to find the turn of a round), whether it is a subagent's, the byte ranges of its lines in the stream, and a short summary the caller computes from the whole turn (`summarize`: for
the round list). A turn's lines are not one block (the replace rule: a later record of the same part wins; other chats write in between), so a turn has a list of ranges, neighbouring lines
joined into one range. One turn is read by reading its ranges and giving the lines to the same `chatstream.Turns` the full read uses: the same turn comes out.

It is a cache and nothing else. `load` gives the index or None, and None means "read the whole file as before": a missing, empty or longer-than-`HARD_BYTES` stream, a line cut in the middle
at the end (a write in flight), an index that is not understood or does not fit the file, any error. Staleness: the index records the size it covers, the inode, and a hash of the first and
of the last 4 KB before that size. A stream that only grew has the same inode and the same hashes: only the new tail is read (a turn that got new lines is rebuilt from its own lines). A
stream that is smaller than the index, or whose hashes or inode differ, is indexed again from the start. A change in the middle that keeps the size and both ends is not seen: the stream is
written by appending only. Hooks, the gate and the command line do not read it.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from . import chatstream

FILE_NAME = "stream.idx.json"
VERSION = 1
EDGE = 4096  # bytes at the start and before the indexed end that are hashed
Summarize = Callable[[Dict[str, Any]], Any]

_lock = threading.Lock()
_places: Dict[str, threading.Lock] = {}
_kept: Dict[str, Tuple[Tuple[int, int], "Index"]] = {}  # stream path -> (stamp of the index file, the index): the parse of a big index is not repeated per call


class _Fallback(Exception):
    """The index cannot give a sure answer now: the caller reads the file."""


class Index:
    def __init__(self, label: str, entries: List[Dict[str, Any]], size: int, ino: int, head: str, tail: str) -> None:
        self.label = label  # what the caller's summary is made of: another label is another index
        self.entries = entries  # in the order of `chatstream.read`: {c, i, at, lead, sub, r: [[offset, length], ...], s: summary or None}
        self.size = size  # bytes covered: the end of the last complete line indexed
        self.ino = ino
        self.head = head
        self.tail = tail
        self.by_key = {(item["c"], item["i"]): item for item in entries}


def index_file(root: Path, task: str) -> Path:
    return chatstream.stream_file(root, task).parent / FILE_NAME


def _edges(handle: Any, size: int) -> Tuple[str, str]:
    handle.seek(0)
    head = hashlib.sha1(handle.read(min(EDGE, size))).hexdigest()
    handle.seek(max(0, size - EDGE))
    return head, hashlib.sha1(handle.read(min(EDGE, size))).hexdigest()


def _spans(handle: Any, start: int) -> Iterator[Tuple[int, int, Optional[bytes]]]:
    """`(offset, length, line)` for each line from `start` (the start of a line), as `chatstream._lines` cuts the file: at most `HARD_BYTES`, and a line longer than `LINE_MAX` is None. A last line with no
    newline comes as it is; the caller decides."""
    handle.seek(start)
    total = start
    while total < chatstream.HARD_BYTES:
        offset = total
        line = handle.readline(chatstream.LINE_MAX + 1)
        if not line:
            return
        total += len(line)
        if len(line) > chatstream.LINE_MAX and not line.endswith(b"\n"):
            while total < chatstream.HARD_BYTES:
                rest = handle.readline(chatstream.LINE_MAX)
                total += len(rest)
                if not rest or rest.endswith(b"\n"):
                    break
            yield offset, total - offset, None
            continue
        yield offset, len(line), line


def _parse(line: bytes) -> Any:
    try:
        return json.loads(line.decode("utf-8", errors="replace"))
    except ValueError:
        return None


def _lines_of(handle: Any, ranges: List[List[int]]) -> Iterator[bytes]:
    for offset, length in ranges:
        handle.seek(offset)
        chunk = handle.read(length)
        if len(chunk) != length or not chunk.endswith(b"\n"):
            raise _Fallback()
        for line in chunk.splitlines(True):
            yield line


def _turn_from(handle: Any, key: Tuple[str, str], ranges: List[List[int]], more: List[Tuple[str, Dict[str, Any]]]) -> Dict[str, Any]:
    """The turn `key` as `chatstream.read` makes it: from its lines on disk (`ranges`), then the records `more` that are already parsed."""
    acc = chatstream.Turns()
    for line in _lines_of(handle, ranges):
        record = _parse(line)
        found = chatstream.classify(record)
        if found is None or found[0] == "cut" or (found[1], found[2]) != key:
            raise _Fallback()  # the file is not what the index says
        acc.feed(found[0], found[1], found[2] or "", record)
    for kind, record in more:
        acc.feed(kind, key[0], key[1], record)
    return acc.turn(key)


def _add(ranges: List[List[int]], offset: int, length: int) -> None:
    if ranges and ranges[-1][0] + ranges[-1][1] == offset:
        ranges[-1][1] += length
    else:
        ranges.append([offset, length])


def _extend(path: Path, old: Optional[Index], size: int, ino: int, label: str, summarize: Summarize) -> Index:
    """The index of the file as far as its complete lines go: `old` and the lines after `old.size`, or all of it when `old` is None. Raises `_Fallback` when the last line is not complete."""
    entries = [dict(item, r=[list(each) for each in item["r"]]) for item in old.entries] if old is not None else []
    by_key = {(item["c"], item["i"]): item for item in entries}
    start = old.size if old is not None else 0
    dirty: Dict[Tuple[str, str], Tuple[List[List[int]], List[Tuple[str, Dict[str, Any]]]]] = {}  # key -> (its ranges before this pass, the records read in this pass)
    end = start
    with open(path, "rb") as handle:
        for offset, length, line in _spans(handle, start):
            if line is not None and not line.endswith(b"\n"):
                raise _Fallback()  # a line being written, or cut: today's reader would read it as it is
            end = offset + length
            if line is None:
                continue
            record = _parse(line)
            found = chatstream.classify(record)
            if found is None:
                continue
            kind, where, ident = found
            if kind == "cut":
                mine = [item for item in entries if item["c"] == where]
                names = [item["i"] for item in mine]
                gone = mine if ident is None else mine[names.index(ident) + 1:] if ident in names else []
                for item in gone:
                    entries.remove(item)
                    by_key.pop((item["c"], item["i"]), None)
                    dirty.pop((item["c"], item["i"]), None)
                continue
            key = (where, ident or "")
            item = by_key.get(key)
            if item is None:
                item = by_key[key] = {"c": where, "i": ident, "at": "", "lead": "", "sub": False, "r": [], "s": None}
                entries.append(item)
            if key not in dirty:
                dirty[key] = ([list(each) for each in item["r"]], [])
            _add(item["r"], offset, length)
            dirty[key][1].append((kind, record))
        for key, (before, records) in dirty.items():
            item = by_key[key]
            turn = _turn_from(handle, key, before, records)
            item["at"] = turn["at"]
            item["lead"] = chatstream.lead_of(turn["text"])
            item["sub"] = bool(turn["sub"])
            item["s"] = None if item["sub"] else summarize(turn)
        head, tail = _edges(handle, end)
    return Index(label, entries, end, ino, head, tail)


def _dump(index: Index) -> str:
    return json.dumps({"v": VERSION, "label": index.label, "size": index.size, "ino": index.ino, "head": index.head, "tail": index.tail, "turns": index.entries}, ensure_ascii=False, separators=(",", ":"))


def _restore(text: str) -> Optional[Index]:
    data = json.loads(text)
    if not isinstance(data, dict) or data.get("v") != VERSION or not isinstance(data.get("turns"), list):
        return None
    for field in ("size", "ino"):
        if not isinstance(data.get(field), int) or isinstance(data.get(field), bool):
            return None
    if not isinstance(data.get("label"), str) or not isinstance(data.get("head"), str) or not isinstance(data.get("tail"), str):
        return None
    entries = []
    for item in data["turns"]:
        if (not isinstance(item, dict) or not isinstance(item.get("c"), str) or not isinstance(item.get("i"), str) or not isinstance(item.get("at"), str)
                or not isinstance(item.get("lead"), str) or not isinstance(item.get("sub"), bool) or not isinstance(item.get("r"), list) or not item["r"] or "s" not in item):
            return None
        for each in item["r"]:
            if (not isinstance(each, list) or len(each) != 2 or not all(isinstance(number, int) and not isinstance(number, bool) and number >= 0 for number in each)
                    or each[0] + each[1] > data["size"]):
                return None
        entries.append(item)
    return Index(data["label"], entries, data["size"], data["ino"], data["head"], data["tail"])


def _stamp(info: os.stat_result) -> Tuple[int, int]:
    return (info.st_size, info.st_mtime_ns)


def _recalled(path: Path, where: Path) -> Optional[Index]:
    """The index kept in memory or on disk for the stream `path`, or None."""
    try:
        stamp = _stamp(where.stat())
    except OSError:
        return None
    with _lock:
        kept = _kept.get(str(path))
    if kept is not None and kept[0] == stamp:
        return kept[1]
    try:
        index = _restore(where.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, KeyError):
        return None
    if index is not None:
        with _lock:
            _kept[str(path)] = (stamp, index)
    return index


def _written(path: Path, where: Path, index: Index) -> None:
    """Keep the index on disk (a copy beside the file, then a rename: a reader sees the old or the new, never a half) and in memory. A failed write is no failure: the next call builds again."""
    part = where.with_name("%s.%d.%d.tmp" % (where.name, os.getpid(), threading.get_ident()))
    try:
        part.write_text(_dump(index), encoding="utf-8")
        os.replace(str(part), str(where))
        stamp = _stamp(where.stat())
    except OSError:
        try:
            part.unlink()
        except OSError:
            pass
        with _lock:
            _kept.pop(str(path), None)
        return
    with _lock:
        _kept[str(path)] = (stamp, index)


def load(root: Path, task: str, label: str, summarize: Summarize) -> Optional[Index]:
    """The index of the task's stream, brought up to the end of the file (only the new lines are read); None when the caller must read the file itself. Never raises."""
    path = chatstream.stream_file(root, task)
    try:
        with _lock:
            place = _places.setdefault(str(path), threading.Lock())
        with place:
            return _load(path, index_file(root, task), label, summarize)
    except Exception:  # noqa: BLE001 - a cache: whatever goes wrong, the file is read as before
        return None


def _load(path: Path, where: Path, label: str, summarize: Summarize) -> Optional[Index]:
    try:
        info = path.stat()
    except OSError:
        return None
    if info.st_size <= 0 or info.st_size > chatstream.HARD_BYTES:
        return None  # nothing to find in an empty file, and a file over the bound has the reader's own rule
    index = _recalled(path, where)
    if index is not None:
        try:
            with open(path, "rb") as handle:
                fits = (index.label == label and index.ino == info.st_ino and index.size <= info.st_size and _edges(handle, index.size) == (index.head, index.tail))
        except OSError:
            fits = False
        if not fits:
            index = None  # stale: from the start
    try:
        if index is not None and index.size == info.st_size:
            return index
        built = _extend(path, index, info.st_size, info.st_ino, label, summarize)
    except _Fallback:
        return None
    _written(path, where, built)
    return built


def read_turn(root: Path, task: str, index: Index, entry: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The turn of `entry` as `chatstream.read` gives it, read from its own byte ranges; None when the file is not what the index says (the caller reads the whole file). Never raises."""
    try:
        with open(chatstream.stream_file(root, task), "rb") as handle:
            return _turn_from(handle, (entry["c"], entry["i"]), entry["r"], [])
    except Exception:  # noqa: BLE001 - a cache
        return None


def forget() -> None:
    """For tests: the indexes kept in memory."""
    with _lock:
        _kept.clear()


__all__ = ["FILE_NAME", "Index", "forget", "index_file", "load", "read_turn"]
