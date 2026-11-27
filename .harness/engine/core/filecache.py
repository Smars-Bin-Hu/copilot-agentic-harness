"""Files the board server read before, kept while they do not change (1.8.25).

A task page read some 360 files each time it was drawn, and drew again every 3 s; on a computer whose virus check looks at every file that is opened, that took 10-20 s.
In the board server, a file whose (modification time, size, inode, change time) is the same as at the last read is not opened again: a `stat` is enough. A write by `state.atomic_write`
puts a new file in place (a new inode), so a change is always seen. A file changed in the last FRESH_NS is never kept (as git does with a "racy" file): two writes of the same size within
one tick of a coarse clock (Windows: about 15 ms; there `st_ctime` is the creation time, so it does not move on a write) would look the same, and the second would never be read.

Off by default: only the board server turns it on (`enable`). A hook, the gate and the command line are short processes and read the file every time, as before.
What is kept is the text (or the sha256); a JSON value is parsed again for each caller (a caller may change what it gets). At most MAX_FILES entries; a text is kept up to MAX_BYTES.

Inside `one_pass` (one drawing of the board) a file is checked once: the first read stats it, a later read of the same (kind, path) gets the pass's value with no stat (1.8.60).
A write made by this process (`forget`, called by `state.atomic_write`) drops the file from the pass, so the next read looks again. A change made by another process is seen in the next pass.
`counts` says what the cache did (stat, hit, miss, pass_hit); it is only read by tests and measuring scripts.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable, Iterator, List, Tuple, Union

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
counts = {"stat": 0, "hit": 0, "miss": 0, "pass_hit": 0}  # stat: an os.stat made by the cache; hit: served from the kept store after a stat; miss: read from disk; pass_hit: served from the pass with no stat. Plain `+=`: a lost count under threads is fine


def enable(on: bool = True) -> None:
    """The board server keeps what it read (`on`); off: every read opens the file again, and what was kept is dropped."""
    global _on, _size
    _on = on
    if not on:
        with _lock:
            _listed.clear()
            _kept.clear()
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
    try:
        yield
    finally:
        if outer is None:
            _pass.kept = None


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


_keep_s = 0.0  # 1.9: how long `held` keeps a value across passes; 0: not at all (the classic board, a hook, the command line)
_held: "OrderedDict[str, Tuple[float, Any]]" = OrderedDict()
_drops = 0  # counts every drop of kept values: a value made while a drop happened is not kept (its walk may have begun before the change)
MAX_HELD = 400


def keep(seconds: float) -> None:
    """The board with the hub core keeps what `held` made for `seconds` across its drawings (0: off, and what was kept is dropped)."""
    global _keep_s, _drops
    _keep_s = max(0.0, float(seconds))
    if not _keep_s:
        with _lock:
            _drops += 1
            _held.clear()


def held(key: str, make: Callable[[], Any]) -> Any:
    """`in_pass`, and with `keep` on the value also serves the later drawings of the board for that long (the walk of a task folder: on a task of 700 files it is
    some 2,000 file checks, and a page that is open asked for it every 3 s). Only inside a pass: the command line, a hook and the gate always get `make()`.
    What is kept is dropped by `unhold` (the hub was told of a change), by a write of this process (`forget`), and when the time is over. The callers must not change it."""
    store = getattr(_pass, "kept", None)
    if store is None:
        return make()
    if not _keep_s:
        return in_pass(key, make)
    marked = "pass\0" + key
    if marked in store:
        return store[marked][1]
    now = time.monotonic()
    with _lock:
        got = _held.get(key)
        drops = _drops
    if got is not None and now - got[0] < _keep_s:
        value = got[1]
        counts["held_hit"] = counts.get("held_hit", 0) + 1
    else:
        value = make()
        with _lock:
            if drops == _drops:  # nobody said "changed" while it was made; its age counts from before the walk
                _held[key] = (now, value)
                _held.move_to_end(key)
                while len(_held) > MAX_HELD:
                    _held.popitem(last=False)
    store[marked] = (None, value)
    return value


def unhold(word: str = "") -> None:
    """Drop what `held` keeps for the task called `word` (the last part of the path in the key), or everything when `word` is empty or names nothing kept:
    somebody said the task changed, so the next drawing walks again."""
    global _drops
    with _lock:
        _drops += 1
        if not _held:
            return
        mine = [key for key in _held if word and key.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1] == word]
        if not mine:
            _held.clear()
            return
        for key in mine:
            del _held[key]


def passing() -> bool:
    """True while this thread is inside a `one_pass`."""
    return getattr(_pass, "kept", None) is not None


def forget(path: Union[str, Path]) -> None:
    """This process wrote `path` (or made it, or moved it): the pass forgets what it read of that file, of the folder it is in, and every value `in_pass` made (it may rest on the file), so the next read looks again.
    Outside a pass: nothing to do (every read stats). Never raises."""
    global _drops
    if _keep_s:  # a write by the board itself: nothing kept across drawings is trusted any more, nor what a walk that runs now will give
        with _lock:
            _drops += 1
            _held.clear()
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


def _kept_or(target: Path, kind: str, make: Callable[[Path], Any], size_limit: int = MAX_BYTES) -> Any:
    """What `make(target)` gives, kept under (kind, path) while the file does not change. In a pass: stat once, then the pass's value."""
    key = f"{kind}\0{os.path.abspath(target)}"
    in_pass = getattr(_pass, "kept", None)
    if in_pass is not None:
        seen = in_pass.get(key)
        if seen is not None:
            counts["pass_hit"] += 1
            return seen[1]
    info = os.stat(target)
    counts["stat"] += 1
    stamp = (info.st_mtime_ns, info.st_size, info.st_ino, info.st_ctime_ns)
    with _lock:
        found = _kept.get(key)
        if found is not None and found[0] == stamp:
            _kept.move_to_end(key)
            counts["hit"] += 1
            if in_pass is not None:
                in_pass[key] = (stamp, found[1])
            return found[1]
    global _size
    value = make(target)
    counts["miss"] += 1
    if in_pass is not None and info.st_size <= size_limit:
        in_pass[key] = (stamp, value)
    if info.st_size <= size_limit and time.time_ns() - info.st_mtime_ns > FRESH_NS:
        with _lock:
            old = _kept.pop(key, None)
            _size -= len(old[1]) if old is not None else 0
            _kept[key] = (stamp, value)
            _size += len(value)
            while len(_kept) > MAX_FILES or _size > MAX_TOTAL:
                _gone, (_stamp, dropped) = _kept.popitem(last=False)
                _size -= len(dropped)
    return value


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


def sha256(path: Union[str, Path]) -> str:
    """The sha256 of the file (hex), kept while the file does not change; any size (only the digest is kept). Raises OSError as reading would."""
    target = Path(path)

    def digest(where: Path) -> str:
        found = hashlib.sha256()
        with where.open("rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                found.update(block)
        return found.hexdigest()

    return _kept_or(target, "sha256", digest, size_limit=1 << 62) if _on else digest(target)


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
    if in_pass is not None and key in in_pass:  # 1.8.60: a folder is looked at once in a pass
        counts["pass_hit"] += 1
        return list(in_pass[key][1])
    info = os.stat(target)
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
    if in_pass is not None:
        in_pass[key] = (stamp, tuple(found))
    if time.time_ns() - info.st_mtime_ns > FRESH_NS:
        with _lock:
            _listed[target] = (stamp, tuple(found))
            while len(_listed) > MAX_LISTINGS:
                _listed.popitem(last=False)
    return found
