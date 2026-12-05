"""The meter of the board process (1.9.x): for each name how many times, how long (wall) and how much CPU, and the same for the last minute.

Off by default. Only the board server turns it on (`enable()`), so a hook process and a command-line process pay nothing: while it is off every
function here returns at once. Names are short and fixed (`http GET /task/*`, `bg.sweep`): never a query, a body or a task name. At most MAX_NAMES
names are kept; more go to one row `other`. The meter never breaks its caller: any failure inside it is swallowed.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

MAX_NAMES = 300  # rows in a snapshot, `other` and the watched counters included
BUCKET_S = 10.0  # the last minute is six buckets of this many seconds
BUCKETS = 6
OTHER = "other"

_on = False
_since = 0.0
_lock = threading.Lock()
_rows: Dict[str, List[Any]] = {}  # name -> [n, wall_s, cpu_s, max_s, {bucket: [n, wall_s, cpu_s]}]
_watched: Dict[str, Tuple[Callable[[], int], List[Tuple[float, int]]]] = {}  # name -> (read, [(time, value)])
clock: Callable[[], float] = time.monotonic  # the tests drive it


def enabled() -> bool:
    return _on


def enable(on: bool = True) -> None:
    """On (the board server, at start) or off again; either way the numbers start from zero."""
    global _on, _since
    with _lock:
        _rows.clear()
        _watched.clear()
        _since = time.time()
        _on = bool(on)
    if on:
        try:
            from core import filecache  # another step adds `filecache.counts`; before it, nothing is watched

            counts = getattr(filecache, "counts", None)
            if isinstance(counts, dict):
                for key, label in (("stat", "fc.stat"), ("hit", "fc.hit"), ("miss", "fc.miss"), ("pass_hit", "fc.pass_hit")):
                    watch(label, lambda key=key: int(counts.get(key, 0)))
                used = getattr(filecache, "primed_used", None)
                if isinstance(used, list) and used:  # step 52: reads that took a text this process had just written
                    watch("fc.primed", lambda: int(used[0]))
        except Exception:  # noqa: BLE001 - the meter must not stop the server from starting
            pass


def add(name: str, seconds: float = 0.0, cpu: float = 0.0, n: int = 1, peak: Optional[float] = None) -> None:
    """`peak`: the longest single time in this call when `seconds` is the sum of `n` of them (a page report); `max_ms` is then the peak, not the sum."""
    if not _on:
        return
    try:
        top = seconds if peak is None else peak
        bucket = int(clock() // BUCKET_S)
        with _lock:
            row = _rows.get(name)
            if row is None:
                if len(_rows) >= MAX_NAMES - 1:  # one slot is left for `other`
                    name = OTHER
                    row = _rows.get(name)
                if row is None:
                    row = _rows[name] = [0, 0.0, 0.0, 0.0, {}]
            row[0] += n
            row[1] += seconds
            row[2] += cpu
            if top > row[3]:
                row[3] = top
            slots = row[4]
            slot = slots.get(bucket)
            if slot is None:
                for old in [key for key in slots if key <= bucket - BUCKETS]:
                    del slots[old]
                slot = slots[bucket] = [0, 0.0, 0.0]
            slot[0] += n
            slot[1] += seconds
            slot[2] += cpu
    except Exception:  # noqa: BLE001
        pass


FS_PREFIX = "fs."  # 1.9.6 (D11): the rows `fs.<bucket>`: how many file looks (a read, a stat, a folder listing) a part of the board made, by who made them
_where = threading.local()  # the bucket a block of this thread asked for (`looking`)


class _Looking:
    __slots__ = ("bucket", "before")

    def __init__(self, bucket: str) -> None:
        self.bucket = bucket
        self.before: Optional[str] = None

    def __enter__(self) -> "_Looking":
        self.before = getattr(_where, "bucket", None)
        _where.bucket = self.bucket
        return self

    def __exit__(self, *_exc: Any) -> None:
        _where.bucket = self.before


def looking(bucket: str) -> Any:
    """`with meter.looking("hoststale"):` every file look the low-level helpers (`look` without `force`) count in this thread, inside the block, goes to `fs.<bucket>`. Off: nothing is made."""
    return _Looking(bucket) if _on else _NOTHING


def look(bucket: str, n: int = 1, force: bool = False) -> None:
    """Count `n` file looks (a read, a stat, a listing). A helper that every part uses (the file cache, the tree watch) passes its own name (`cache`, `rest`), which a surrounding `looking` block replaces;
    a part that counts for itself (`super`, `version`, `request`) passes `force`. Only a count: no time, no path. Off: returns at once. Never raises."""
    if not _on or n <= 0:
        return
    try:
        add(FS_PREFIX + ((None if force else getattr(_where, "bucket", None)) or bucket), 0.0, 0.0, n)
    except Exception:  # noqa: BLE001
        pass


class _Timed:
    __slots__ = ("name", "wall", "cpu")

    def __init__(self, name: str) -> None:
        self.name = name
        self.wall = 0.0
        self.cpu = 0.0

    def __enter__(self) -> "_Timed":
        self.wall = time.perf_counter()
        self.cpu = time.thread_time()
        return self

    def __exit__(self, *_exc: Any) -> None:
        add(self.name, time.perf_counter() - self.wall, time.thread_time() - self.cpu)


class _Nothing:
    __slots__ = ()

    def __enter__(self) -> "_Nothing":
        return self

    def __exit__(self, *_exc: Any) -> None:
        return None


_NOTHING = _Nothing()


def timed(name: str) -> Any:
    """`with meter.timed("bg.sweep"):` records the wall time and the CPU time of this thread for the block. A block that raises is recorded too."""
    return _Timed(name) if _on else _NOTHING


def watch(name: str, read: Callable[[], int]) -> None:
    """A counter someone else owns: read when a snapshot is made. Its row has the total and the growth of the last minute."""
    if not _on:
        return
    try:
        first = int(read())
    except Exception:  # noqa: BLE001
        first = 0
    with _lock:
        _watched[name] = (read, [(clock(), first)])


def _ms(seconds: float) -> float:
    return round(seconds * 1000.0, 3)


def snapshot() -> Dict[str, Any]:
    if not _on:
        return {"on": False, "since": 0, "uptime_s": 0.0, "rows": []}
    now = clock()
    bucket = int(now // BUCKET_S)
    rows: List[Dict[str, Any]] = []
    with _lock:
        for name, (n, wall, cpu, top, slots) in _rows.items():
            live = [slot for key, slot in slots.items() if key > bucket - BUCKETS]
            rows.append({"name": name, "n": n, "wall_ms": _ms(wall), "cpu_ms": _ms(cpu), "max_ms": _ms(top),
                         "min1": {"n": sum(s[0] for s in live), "wall_ms": _ms(sum(s[1] for s in live)), "cpu_ms": _ms(sum(s[2] for s in live))}})
        watched = list(_watched.items())
    for name, (read, samples) in watched:
        try:
            value = int(read())
        except Exception:  # noqa: BLE001
            continue
        with _lock:
            samples.append((now, value))
            older = [item for item in samples if item[0] <= now - 60.0]
            if older:
                del samples[:samples.index(older[-1])]  # keep the newest sample that is a minute old or more, and what came after it
            if len(samples) > 20:  # many polls in a minute: keep the first and the latest
                del samples[1:-10]
            ref = samples[0][1]
        rows.append({"name": name, "n": value, "wall_ms": 0.0, "cpu_ms": 0.0, "max_ms": 0.0, "min1": {"n": max(0, value - ref), "wall_ms": 0.0, "cpu_ms": 0.0}})
    rows.sort(key=lambda row: (-row["min1"]["wall_ms"], -row["min1"]["n"], row["name"]))
    return {"on": True, "since": round(_since, 3), "uptime_s": round(time.time() - _since, 3), "rows": rows[:MAX_NAMES]}


def request_name(method: str, path: str, known_post: Optional[frozenset] = None) -> str:
    """`http GET /task/*`: the method and the path only, with the part that names a task, a file or an asset cut off."""
    method = method if method in ("GET", "POST", "HEAD", "PUT", "DELETE", "OPTIONS") else "other"
    if method == "other":
        return "http other"
    if method == "POST":
        return f"http POST {path}" if known_post is not None and path in known_post else "http POST other"
    if path in ("/", "/board.html"):
        return "http GET /"
    for prefix in ("/task/", "/asset/", "/file/", "/download/", "/snapshot/", "/report-save/"):
        if path.startswith(prefix):
            return f"http GET {prefix}*"
    if path in ("/setup", "/api/autorun"):
        return f"http GET {path}"
    if path.startswith("/tasks/") and path.count("/") == 3 and path.rsplit("/", 1)[1] in ("performance", "report.html"):
        return f"http GET /tasks/*/{path.rsplit('/', 1)[1]}"
    return "http GET other"
