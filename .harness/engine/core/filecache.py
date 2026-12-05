"""Files the board server read before, kept while they do not change (1.8.25).

A task page read some 360 files each time it was drawn, and drew again every 3 s; on a computer whose virus check looks at every file that is opened, that took 10-20 s.
In the board server, a file whose (modification time, size, inode, change time) is the same as at the last read is not opened again: a `stat` is enough. A write by `state.atomic_write`
puts a new file in place (a new inode), so a change is always seen. A file changed in the last FRESH_NS is never kept (as git does with a "racy" file): two writes of the same size within
one tick of a coarse clock (Windows: about 15 ms; there `st_ctime` is the creation time, so it does not move on a write) would look the same, and the second would never be read.

1.9.x (step 52): `prime(path, text)`. A file that this process has just written by putting a new file in place (`state.atomic_write`) is younger than FRESH_NS, so it was never kept, and the drawing of the board that follows
opened it again. The writer says what it wrote; the stamp of the file as it is then (the same four numbers) is kept for PRIME_S, and a read of `text:utf-8:strict` INSIDE A DRAWING OF THE BOARD (`one_pass`) takes it when the file's stamp
is still that one, as it takes a kept text: every use is checked with a stat. A read outside a drawing (the gate, a hook judged in this process, the command line) never looks at what was primed: the judging path reads as before.

Off by default: only the board server turns it on (`enable`). A hook, the gate and the command line are short processes and read the file every time, as before.
What is kept is the text (or the sha256); a JSON value is parsed again for each caller (a caller may change what it gets). At most MAX_FILES entries; a text is kept up to MAX_BYTES.

Inside `one_pass` (one drawing of the board) a file is checked once: the first read stats it, a later read of the same (kind, path) gets the pass's value with no stat (1.9.x).
A write made by this process (`forget`, called by `state.atomic_write`) drops the file from the pass, so the next read looks again. A change made by another process is seen in the next pass.
`counts` says what the cache did (stat, hit, miss, pass_hit); it is only read by tests and measuring scripts.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import sys
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable, Iterator, List, Tuple, Union

from . import meter


def watching() -> Any:
    """1.9.2 (P3): `core.treewatch` when this process has loaded it, else None. Only the board's process (and a test) turns the rest on, and it imports the module to do so: a process that has not loaded it rests
    nothing, so the readers below work as they always did and a command does not open the file (`task list` stays under the bound of `test_cli_imports`). A write needs the module and imports it (`forget`)."""
    return sys.modules.get((__package__ or "core") + ".treewatch")


def rested(key: Any, make: Callable[[], Any], clean: Callable[[Any], bool] = lambda value: True, deep: bool = False) -> Any:
    """`treewatch.rested` where the module is loaded, else `make()` (a process that does not rest)."""
    watch = watching()
    return make() if watch is None else watch.rested(key, make, clean, deep)


def rest_add(folder: Any) -> None:
    """`treewatch.rest_add` where the module is loaded (nothing rests in a process that has not loaded it)."""
    watch = watching()
    if watch is not None:
        watch.rest_add(folder)


MAX_FILES = 2000
MAX_TOTAL = 64 * 1024 * 1024  # all the texts kept together, at most
FRESH_NS = 2_000_000_000  # a file younger than this is read every time
MAX_BYTES = 2 * 1024 * 1024

_on = False
_lock = threading.Lock()
_size = 0  # the characters of the texts kept now
_pass = threading.local()  # one_pass(): what this thread read in the pass, fresh files too
MAX_LISTINGS = 500
_listed: "OrderedDict[str, Tuple[Tuple[int, int, int], Tuple[Tuple[str, bool], ...]]]" = OrderedDict()
_kept: "OrderedDict[str, Tuple[Tuple[int, int, int, int], Any]]" = OrderedDict()
MAX_PRIMED = 256
primed_used = [0]  # how many reads took a primed text (tests and measuring scripts)
PRIME_S = FRESH_NS / 1e9  # a primed text is used for no longer than a read would be refused for freshness: after that the plain rule keeps the file itself
_primed: "OrderedDict[str, Tuple[Tuple[int, int, int, int], str, float]]" = OrderedDict()
_rested: "OrderedDict[str, int]" = OrderedDict()  # 1.9.2 (P3): (kind, path) -> the generation of `treewatch.rest_gen` in which the file was last checked: a policy, a tool pack file or a knowledge base file is not stat-ed again in the same generation
_missing: "OrderedDict[str, int]" = OrderedDict()  # 1.9.2 (P3): (kind, path) of a file that rests and was not there when it was checked, with the generation: a file that is not there (most policy layers are not) is not asked for again in the same generation
def _stat(path: Any, **kwargs: Any) -> Any:
    """`os.stat`, counted for the meter (1.9.6, D11: `fs.cache`, or the bucket of the block that asked)."""
    meter.look("cache")
    return os.stat(path, **kwargs)


counts = {"stat": 0, "hit": 0, "miss": 0, "pass_hit": 0}  # stat: an os.stat made by the cache; hit: served from the kept store after a stat; miss: read from disk; pass_hit: served from the pass with no stat. Plain `+=`: a lost count under threads is fine


def enable(on: bool = True) -> None:
    """The board server keeps what it read (`on`); off: every read opens the file again, and what was kept is dropped."""
    global _on, _size
    _on = on
    if not on:
        with _lock:
            _listed.clear()
            _kept.clear()
            _rested.clear()
            _missing.clear()
            _primed.clear()
            _size = 0


def enabled() -> bool:
    return _on


@contextlib.contextmanager
def one_pass() -> Iterator[None]:
    """One drawing of the board (every task's row, or a task page): a file is checked once in it, even a file that changes all the time (`action-approvals.json` gets the beat of every
    `harness wait` every few seconds, and each task's row asked for it). The first read of a (kind, path) stats the file; the later reads of the pass get that value with no stat. A write by this process
    (`forget`) drops the file, so the next read looks again; a change by another process is seen in the next pass. Forgotten when the pass ends. Only while the cache is on."""
    outer = getattr(_pass, "kept", None)
    if outer is None:
        _pass.kept = {}
        _pass.late_keys = set()
    try:
        yield
    finally:
        if outer is None:
            _pass.kept = None
            _pass.late_keys = set()


def in_pass(key: str, make: Callable[[], Any]) -> Any:
    """`make()`, run once per `one_pass` for `key` (what a listing of a folder gave). Outside a pass (the command line, a hook, a task page's own draw) `make` runs every time, so what it gives is current.
    What `make` gives is shared by the callers of the pass: they must not change it (give a caller that changes it a copy)."""
    store = getattr(_pass, "kept", None)
    if store is None:
        return make()
    marked = "pass\0" + key
    if marked not in store:
        store[marked] = (None, make())
    return store[marked][1]


_keep_s = 0.0  # 1.9: how long `held` keeps a value across passes; 0: not at all (a hook, the command line)
_held: "OrderedDict[str, Tuple[float, Any]]" = OrderedDict()
_drop_seq = 0  # 1.9.x: counts every drop of kept values; a value made while a drop that concerns it happened is not kept (its walk may have begun before the change)
_drop_log: List[Tuple[int, str, str]] = []  # the last drops: (number, "all" | "word" | "path", what); a drop that concerns another task must not stop this task's walk from being kept
MAX_HELD = 400
MAX_DROP_LOG = 256
STALE_MAX_S = 600.0  # 1.9.x: how long after it was made a walk that was dropped or expired may still answer a `lenient` caller (the task page's core), while a new walk is made in the background
_stale: "OrderedDict[str, Tuple[float, Any]]" = OrderedDict()  # key -> (born, value) of the last value `held` kept for a key, whatever happened to it since: what a lenient caller may be given instead of waiting for a walk


def _log_drop(kind: str, what: str = "") -> None:
    """Note a drop (caller holds `_lock`)."""
    global _drop_seq
    _drop_seq += 1
    _drop_log.append((_drop_seq, kind, what))
    if len(_drop_log) > MAX_DROP_LOG:
        del _drop_log[0]


def _last_part(key: str) -> str:
    return key.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def _path_hits(key: str, where: str) -> bool:
    """Can a write at `where` (a normalised absolute path) change the walk `key` is about? The key is `<what>`, root and task joined by a NUL character; the task folder is root/task. Yes when `where` is in the folder, or is a
    folder above it; a key in another form, or a folder that cannot be placed: yes (the safe side). The root the board knows and the path a writer gives may differ by a link, so the task's own path
    (`.../tasks/<name>`) found anywhere in `where` counts too: more drops, never fewer."""
    parts = key.split("\0")
    if len(parts) < 3 or not parts[2]:
        return True
    sep = os.sep
    folder = os.path.normcase(os.path.normpath(os.path.join(parts[1], parts[2])))
    task = os.path.normcase(os.path.normpath(parts[2]))
    inside, outside = where + sep, folder + sep
    return inside.startswith(outside) or outside.startswith(inside) or (sep + task + sep) in inside


def _dropped_since(key: str, seq: int) -> bool:
    """Did a drop that concerns `key` happen after drop number `seq`? (caller holds `_lock`)"""
    if seq == _drop_seq:
        return False
    if not _drop_log or _drop_log[0][0] > seq + 1:  # the note of some drops is gone: assume the worst
        return True
    for number, kind, what in _drop_log:
        if number <= seq:
            continue
        if kind == "all" or (kind == "word" and _last_part(key) == what) or (kind == "path" and _path_hits(key, what)):
            return True
    return False


def keep(seconds: float) -> None:
    """The board with the hub core keeps what `held` made for `seconds` across its drawings (0: off, and what was kept is dropped)."""
    global _keep_s
    _keep_s = max(0.0, float(seconds))
    if not _keep_s:
        with _lock:
            _log_drop("all")
            _held.clear()
            _stale.clear()
            _dirs.clear()


def keeping() -> bool:
    """True when `held` keeps values across drawings and this thread is inside a pass: exactly where a walk of a task folder is kept, so the board may take the cheaper walk by directory entries.
    False in the command line, a hook and the gate: there the folder is walked as always."""
    return bool(_keep_s) and getattr(_pass, "kept", None) is not None


def held(key: str, make: Callable[[], Any], late: bool = False) -> Any:
    """`in_pass`, and with `keep` on the value also serves the later drawings of the board for that long (the walk of a task folder: on a task of 700 files it is
    some 2,000 file checks, and a page that is open asked for it every 3 s). Only inside a pass: the command line, a hook and the gate always get `make()`.
    What is kept is dropped by `unhold` (the hub was told of a change), by a write of this process inside that task's folder (`forget`), and when the time is over. The callers must not change it.
    The key is `<what>`, root and task joined by a NUL character (task: the repository-relative folder).
    `late` (1.9.x): inside `lenient()` a value that is not kept now but was, at most STALE_MAX_S ago, is given as it was and `(key, make)` is noted for the caller of `lenient` to make again in the background;
    a value made from such an old one is not kept for the later drawings (the pass keeps it). Without `lenient`, `late` changes nothing."""
    store = getattr(_pass, "kept", None)
    if store is None:
        return make()
    if not _keep_s:
        return in_pass(key, make)
    marked = "pass\0" + key
    ages = _pass.__dict__.setdefault("ages", [])  # 1.9.x: the age of each kept value being made now, innermost last
    if marked in store:
        born, value = store[marked]
        if ages and born is not None:
            ages[-1] = min(ages[-1], born)
        if marked in _pass.__dict__.get("late_keys", ()):  # what the pass has is a stale value: whatever is made from it again is made from a stale value
            _pass.late_n = getattr(_pass, "late_n", 0) + 1
        return value
    now = time.monotonic()
    with _lock:
        got = _held.get(key)
        seq = _drop_seq
        old = _stale.get(key) if late and getattr(_pass, "lenient", None) is not None else None
    if got is not None and now - got[0] < _keep_s:
        born, value = got
        counts["held_hit"] = counts.get("held_hit", 0) + 1
    elif old is not None and now - old[0] < STALE_MAX_S:
        born, value = old
        _pass.lenient.append((key, make))
        _pass.late_n = getattr(_pass, "late_n", 0) + 1
        _pass.__dict__.setdefault("late_keys", set()).add(marked)
    else:
        ages.append(now)
        before = getattr(_pass, "late_n", 0)
        try:
            value = make()
        finally:
            born = ages.pop()  # a value made from another kept value is as old as the oldest it used: it must not keep a file's old content past the time of that one (seen: 230 s)
        with _lock:
            if getattr(_pass, "late_n", 0) == before:  # it rests on no stale value
                if not _dropped_since(key, seq):  # nobody said "changed" for this task while it was made; its age counts from before the walk
                    _store_held(key, born, value)
                else:  # a change came while it was made: not kept, but it is newer than what a lenient caller would be given otherwise
                    _remember(key, born, value)
    if ages:
        ages[-1] = min(ages[-1], born)
    store[marked] = (born, value)
    return value


def _store_held(key: str, born: float, value: Any) -> None:
    """Keep a value (caller holds `_lock`), and remember it as what a lenient caller may be given when it is gone."""
    _held[key] = (born, value)
    _held.move_to_end(key)
    while len(_held) > MAX_HELD:
        _held.popitem(last=False)
    _remember(key, born, value)


def _remember(key: str, born: float, value: Any) -> None:
    """The newest value made for `key`, kept or not (caller holds `_lock`): what a lenient caller is given when nothing is kept. A task whose files change at every call never keeps its walk, but its
    last walk is then only as old as one walk takes, not STALE_MAX_S."""
    got = _stale.get(key)
    if got is not None and got[0] > born:
        return
    _stale[key] = (born, value)
    _stale.move_to_end(key)
    while len(_stale) > MAX_HELD:
        _stale.popitem(last=False)


@contextlib.contextmanager
def lenient() -> Iterator[List[Tuple[str, Callable[[], Any]]]]:
    """Inside a pass: a `held(..., late=True)` that has nothing fresh gives the walk it had before (at most STALE_MAX_S old) and does not wait for a new one. Yields the list of `(key, make)` it did that for:
    the caller makes them again in the background (`refresh`) and tells the readers. The task page's `core` is built so: it is the part that must be fast. Outside a pass nothing is lenient."""
    outer = getattr(_pass, "lenient", None)
    late: List[Tuple[str, Callable[[], Any]]] = [] if outer is None else outer
    _pass.lenient = late
    try:
        yield late
    finally:
        if outer is None:
            _pass.lenient = None


def refresh(key: str, make: Callable[[], Any]) -> None:
    """Make again, now and here, the value `held` gave stale for `key` and keep it (a new walk; the caller runs this off the page's path). Run it in a pass of its own, not in `lenient`. A drop that came while it was made
    is respected as in `held`."""
    with one_pass():
        _pass.lenient = None
        with _lock:
            seq = _drop_seq
        began = time.monotonic()
        value = make()
        with _lock:
            if _keep_s and not _dropped_since(key, seq):
                _store_held(key, began, value)
            elif _keep_s:
                _remember(key, began, value)  # changed meanwhile: not kept, but the newest walk there is


MAX_DIRS = 64
_dirs: "OrderedDict[str, Tuple[Tuple[int, int, int], float, Any]]" = OrderedDict()  # folder -> (stamp of the folder, born, value)


def dir_held(folder: Union[str, Path], make: Callable[[], Any]) -> Any:
    """`held` for what is made from the entries of one folder that many tasks share (the session logs of a surface: a file in it per chat, hundreds after a few weeks). In a pass of a board that keeps (`keeping()`)
    the value serves the later drawings for as long as the folder's own stamp (modification time, inode, change time) is the same and `keep` has not run out: one check of the folder instead of one for each
    entry. A file added or removed moves the stamp; what is read from inside a file does not, so the caller may use this only for what a late view of a file's content does not harm. A folder changed in the last
    FRESH_NS is never kept (a coarse clock). Dropped by `unhold("")`, `keep(0)` and a write of this process into the folder (`forget`). Outside a keeping pass (the command line, a hook, the gate): `make()` as the caller
    does it, only `in_pass` inside a plain pass. The caller must not change what it gets."""
    key = os.path.abspath(os.fspath(folder))
    if not keeping():
        return in_pass("dir\0" + key, make)
    marked = "pass\0dir\0" + key
    store = _pass.kept
    if marked in store:
        return store[marked][1]
    try:
        info = _stat(key)
    except OSError:
        return in_pass("dir\0" + key, make)
    counts["stat"] += 1
    stamp = (info.st_mtime_ns, info.st_ino, info.st_ctime_ns)
    now = time.monotonic()
    with _lock:
        got = _dirs.get(key)
        seq = _drop_seq
    if got is not None and got[0] == stamp and now - got[1] < _keep_s:
        counts["held_hit"] = counts.get("held_hit", 0) + 1
        value = got[2]
    else:
        value = make()
        if time.time_ns() - info.st_mtime_ns > FRESH_NS:
            with _lock:
                if not _dropped_since("dir\0" + key, seq):
                    _dirs[key] = (stamp, now, value)
                    _dirs.move_to_end(key)
                    while len(_dirs) > MAX_DIRS:
                        _dirs.popitem(last=False)
    store[marked] = (now, value)
    return value


def unhold(word: str = "") -> None:
    """Drop what `held` keeps for the task called `word` (the last part of the path in the key); `word` empty: everything (somebody changed something and cannot say what). A name that
    names nothing kept drops nothing (1.9.x): the walks that are kept are of other tasks, and the time limit still ends them."""
    with _lock:
        if not word:
            _log_drop("all")
            _held.clear()
            _dirs.clear()
            return
        _log_drop("word", word)
        for key in [key for key in _held if _last_part(key) == word]:
            del _held[key]


def passing() -> bool:
    """True while this thread is inside a `one_pass`."""
    return getattr(_pass, "kept", None) is not None


def forget(path: Union[str, Path]) -> None:
    """This process wrote `path` (or made it, or moved it): the pass forgets what it read of that file, of the folder it is in, and every value `in_pass` made (it may rest on the file), so the next read looks again.
    Outside a pass: nothing to do (every read stats). Never raises."""
    if _keep_s:  # 1.9.x: a write by the board itself drops what is kept for the task folder it is in, not the walks of the other tasks (a hook call writes session state all the time)
        try:
            raw = os.fspath(path)
            if not os.path.isabs(raw):
                raise ValueError("a path that cannot be placed")
            where = os.path.normcase(os.path.normpath(raw))
            with _lock:
                _log_drop("path", where)
                for key in [key for key in _held if _path_hits(key, where)]:
                    del _held[key]
                folder_of = os.path.dirname(where)
                for key in [key for key in _dirs if os.path.normcase(key) == folder_of or os.path.normcase(key) == where]:
                    del _dirs[key]
        except Exception:  # noqa: BLE001 - cannot place it: drop everything, and never stop a write
            with _lock:
                _log_drop("all")
                _held.clear()
    try:
        from . import treewatch  # a write may be one of the files that rest: the marker for the board's process is written by whoever wrote it
        treewatch.touched(path)  # 1.9.2 (P3): a policy, a tool pack file or the registry was written by the harness: what rests of them is looked at again
        if _rested or _missing:
            tail = "\0" + os.path.abspath(os.fspath(path))
            with _lock:
                for table in (_rested, _missing):
                    for key in [key for key in table if key.endswith(tail)]:
                        del table[key]
    except Exception:  # noqa: BLE001 - a note to the cache must never stop a write
        pass
    store = getattr(_pass, "kept", None)
    if not store:
        return
    try:
        where = os.path.abspath(os.fspath(path))
        folder = os.path.dirname(where)
        for key in [key for key in store if key.startswith("pass\0") or key.endswith("\0" + where) or key.endswith("\0" + folder)]:
            store.pop(key, None)
    except Exception:  # noqa: BLE001 - a note to the cache must never stop a write
        return


def _kept_or(target: Path, kind: str, make: Callable[[Path], Any], size_limit: int = MAX_BYTES, info: Any = None) -> Any:
    """What `make(target)` gives, kept under (kind, path) while the file does not change. In a pass: stat once, then the pass's value.
    `info`: the stat of the file the caller already has (1.9.x, the walk by directory entries); then the file is not stat-ed again. The same stamp, so the same rule for reuse."""
    key = f"{kind}\0{os.path.abspath(target)}"
    in_pass = getattr(_pass, "kept", None)
    if in_pass is not None:
        seen = in_pass.get(key)
        if seen is not None:
            counts["pass_hit"] += 1
            return seen[1]
    treewatch = watching()
    gen = treewatch.rest_gen() if treewatch is not None and info is None and treewatch.rest_path(target) else None  # 1.9.2 (P3): a file that rests is checked once for each generation
    if gen is not None:
        with _lock:
            if _missing.get(key) == gen:
                treewatch.counts["file_hit"] += 1
                raise FileNotFoundError(2, "No such file or directory", os.fspath(target))
            found = _kept.get(key)
            if found is not None and _rested.get(key) == gen:
                _kept.move_to_end(key)
                treewatch.counts["file_hit"] += 1
                if in_pass is not None:
                    in_pass[key] = (found[0], found[1])
                return found[1]
    if info is None:
        try:
            info = _stat(target)
        except FileNotFoundError:
            if gen is not None:
                with _lock:
                    _missing[key] = gen
                    _missing.move_to_end(key)
                    while len(_missing) > MAX_FILES:
                        _missing.popitem(last=False)
            raise
        counts["stat"] += 1
    stamp = (info.st_mtime_ns, info.st_size, info.st_ino, info.st_ctime_ns)
    with _lock:
        found = _kept.get(key)
        if found is not None and found[0] == stamp:
            _kept.move_to_end(key)
            counts["hit"] += 1
            if gen is not None:
                _note_rested(key, gen)
            if in_pass is not None:
                in_pass[key] = (stamp, found[1])
            return found[1]
    if in_pass is not None and kind == "text:utf-8:strict":  # a board drawing only: what this process wrote a moment ago, while the file still has the stamp it had then
        with _lock:
            primed = _primed.get(key)
        if primed is not None and primed[0] == stamp and time.monotonic() - primed[2] < PRIME_S:
            primed_used[0] += 1
            in_pass[key] = (stamp, primed[1])
            return primed[1]
    global _size
    value = make(target)
    counts["miss"] += 1
    meter.look("cache")  # 1.9.6 (D11): the file was read
    if in_pass is not None and info.st_size <= size_limit:
        in_pass[key] = (stamp, value)
    if info.st_size <= size_limit and time.time_ns() - info.st_mtime_ns > FRESH_NS:
        with _lock:
            old = _kept.pop(key, None)
            _size -= len(old[1]) if old is not None else 0
            _kept[key] = (stamp, value)
            _size += len(value)
            if gen is not None:
                _note_rested(key, gen)
            while len(_kept) > MAX_FILES or _size > MAX_TOTAL:
                _gone, (_stamp, dropped) = _kept.popitem(last=False)
                _size -= len(dropped)
    return value


def _note_rested(key: str, gen: int) -> None:
    """(caller holds `_lock`) `key` was checked in generation `gen`."""
    _rested[key] = gen
    _rested.move_to_end(key)
    while len(_rested) > MAX_FILES:
        _rested.popitem(last=False)


def prime(path: Union[str, Path], text: str) -> None:
    """This process has just put `path` in place with exactly `text` (`state.atomic_write`): keep it, for PRIME_S, for a read of `text:utf-8:strict` in a drawing of the board whose stamp is the one the file has now. One stat. Off, or a text over
    MAX_BYTES: nothing. Never raises."""
    if not _on or len(text) > MAX_BYTES:
        return
    try:
        target = Path(path)
        info = _stat(target)
        key = f"text:utf-8:strict\0{os.path.abspath(target)}"
        with _lock:
            _primed[key] = ((info.st_mtime_ns, info.st_size, info.st_ino, info.st_ctime_ns), text, time.monotonic())
            _primed.move_to_end(key)
            while len(_primed) > MAX_PRIMED:
                _primed.popitem(last=False)
    except Exception:  # noqa: BLE001 - a note to the cache must never stop a write
        return


def kept(path: Union[str, Path], kind: str, make: Callable[[Path], Any]) -> Any:
    """`make(path)`, kept under `kind` while the file does not change (what `make` gives must not be changed by the caller: give back text or a tuple). Off: `make` every time."""
    target = Path(path)
    return _kept_or(target, kind, make) if _on else make(target)


def read_text(path: Union[str, Path], encoding: str = "utf-8", errors: str = "strict") -> str:
    """`Path.read_text`, kept while the file does not change. Raises as `read_text` does (a file that is gone raises, it is never served from what was kept)."""
    target = Path(path)
    if not _on:
        return target.read_text(encoding=encoding, errors=errors)
    return _kept_or(target, f"text:{encoding}:{errors}", lambda where: where.read_text(encoding=encoding, errors=errors))


def _digest(where: Path) -> str:
    found = hashlib.sha256()
    with where.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            found.update(block)
    return found.hexdigest()


def sha256(path: Union[str, Path]) -> str:
    """The sha256 of the file (hex), kept while the file does not change; any size (only the digest is kept). Raises OSError as reading would."""
    target = Path(path)
    return _kept_or(target, "sha256", _digest, size_limit=1 << 62) if _on else _digest(target)


def sha256_known(path: Union[str, Path], info: Any) -> str:
    """`sha256`, for a file whose stat the caller has just made (`walk_files`): the same store and the same stamp (mtime, size, inode, change time), so a file that changed is hashed again and one that did not
    is not; the file is not stat-ed a second time. Off: hashed every time."""
    target = Path(path)
    return _kept_or(target, "sha256", _digest, size_limit=1 << 62, info=info) if _on else _digest(target)


def walk_files(folder: Union[str, Path]) -> List[Tuple[str, Path, int, int, Any]]:
    """1.9.x: every regular file under `folder` as `(path from the folder with "/", the file as a Path, size, mtime_ns, stat)`, read from the directory entries (one stat per file on POSIX, none
    for the listing itself): the walk the board keeps for a few seconds. It gives the files `sorted(folder.rglob("*"))` gives when filtered by `is_file() and not is_symlink()`, in that order
    (the order of `Path` objects, part by part: it is the order a check's digest was made in, so the paths are sorted as Paths, not as text). Python 3.9 and 3.12 agree on what that is:
    a link to a file is left out (`is_symlink`), a link to a folder is not entered and is no file, a broken link is no file; a folder that cannot be read, or has gone, gives nothing (3.12 does the same;
    3.9 raises for a folder that went in the middle of the walk, here it is skipped). Used only where `keeping()`: a hook, the gate and the command line walk with `rglob` as before."""
    base = Path(folder)
    found: List[Tuple[str, Path, int, int, Any]] = []
    stack: List[Tuple[str, Tuple[str, ...]]] = [(os.fspath(base), ())]
    while stack:
        where, parts = stack.pop()
        try:
            meter.look("cache")
            with os.scandir(where) as scanned:
                entries = list(scanned)
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    stack.append((entry.path, parts + (entry.name,)))
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
                # Windows: the listing's own stat has no inode number, the stamp of `sha256` has one: stat it as before there
                info = os.stat(entry.path, follow_symlinks=False) if os.name == "nt" else entry.stat(follow_symlinks=False)
            except OSError:
                continue
            names = parts + (entry.name,)
            found.append(("/".join(names), base.joinpath(*names), info.st_size, info.st_mtime_ns, info))
    found.sort(key=lambda item: item[1])
    return found


def names(path: Union[str, Path]) -> List[Tuple[str, bool]]:
    """`[(name, is_dir)]` of the entries of a folder, in the order of the file system (sort them as the caller needs). Raises OSError as listing it would (the folder is gone, or not one).
    In the board server a folder is listed again only when its modification time, inode or entry count moved: a stat is enough to see that an entry was added, removed or renamed (a change inside a
    file moves nothing and the callers only ask for names). A folder changed in the last FRESH_NS is never kept (a coarse clock could hide a second change). Off, or in a hook or the command line: a listing every time."""
    target = os.fspath(path)

    def listing() -> List[Tuple[str, bool]]:
        with os.scandir(target) as entries:
            found = []
            for entry in entries:
                try:
                    found.append((entry.name, entry.is_dir()))
                except OSError:
                    found.append((entry.name, False))
            return found

    if not _on:
        return listing()
    in_pass = getattr(_pass, "kept", None)
    key = "names\0" + os.path.abspath(target)
    if in_pass is not None and key in in_pass:  # 1.9.x: a folder is looked at once in a pass
        counts["pass_hit"] += 1
        return list(in_pass[key][1])
    info = _stat(target)
    counts["stat"] += 1
    stamp = (info.st_mtime_ns, info.st_ino, info.st_ctime_ns)
    with _lock:
        found_before = _listed.get(target)
        if found_before is not None and found_before[0] == stamp:
            _listed.move_to_end(target)
            counts["hit"] += 1
            if in_pass is not None:
                in_pass[key] = (stamp, found_before[1])
            return list(found_before[1])
    found = listing()
    counts["miss"] += 1
    meter.look("cache")  # the folder was listed
    if in_pass is not None:
        in_pass[key] = (stamp, tuple(found))
    if time.time_ns() - info.st_mtime_ns > FRESH_NS:
        with _lock:
            _listed[target] = (stamp, tuple(found))
            while len(_listed) > MAX_LISTINGS:
                _listed.popitem(last=False)
    return found
