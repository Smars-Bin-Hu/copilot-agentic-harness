"""The state hub (1.9.x): the board's rows are computed in one place, kept in memory, and told to readers as numbered events.

One refresher thread is the only writer. It calls `build()` (the dict `Board.rows()` gives today) when something is marked dirty (`touch`), when a
watched file changed without a notice (`hub.missed`), or every IDLE_EVERY seconds (state changes with time). Then it compares row by row: a row that
changed gets `v + 1` and goes into one event; a row that did not change keeps its object and its `v`. Readers get a snapshot that is never changed
afterwards: the refresher builds new dicts and swaps one reference, so nobody sees half a snapshot.

The hub knows nothing about HTTP, the board class or the browser. This is what the board shows, never what decides whether a call is allowed:
the gate and the hooks must not read it. A touch is a flag and a wake-up: no disk, no long lock.
"""

from __future__ import annotations

import os
import secrets
import sys
import threading
import time
import traceback
from typing import Any, Callable, Dict, List, Optional, Tuple

from core import meter

TIME_FIELDS = ("as_of", "waited_s", "waiting_s", "unheld_s")  # change with the clock: sent now and then, never raise `v`
TIME_EVERY = 30.0  # the most often a change in time fields only is sent
COALESCE = 0.2  # touches inside this time make one build
IDLE_EVERY = 30.0  # a build even with no touch (state changes with time)
MARKS_EVERY = 0.25  # how often `marks` is read (memory only, so cheap)
WATCH_EVERY = 3.0  # how often the watched files are checked
KEEP_EVENTS = 500  # events kept for `since`
BUILD_GAP_MAX = 5.0  # after a build the next one waits as long as the last took (at least COALESCE), but never longer than this
RETRY_EVERY = 2.0  # after a build that raised
COMPARE_MIN, COMPARE_MAX = 5.0, 3600.0  # HARNESS_HUB_COMPARE: seconds between two checks
LOOK_GAP = 2.0  # the least wait between the two looks of a check
LOOK_MAX = 10.0  # the most it waits for the hub to build again
NAMED = 10  # pairs named in the log line


def trouble(what: str) -> None:
    """A step that failed: one line and the traceback on the board's terminal. Called inside an `except` only. Not the logging module: the engine keeps to a short list of the standard library (doctor checks it)."""
    try:
        sys.stderr.write(what + "\n" + traceback.format_exc())
    except Exception:  # noqa: BLE001 - a closed terminal must not stop the refresher
        pass


def _paths(a: Any, b: Any, path: str = "", skip: Tuple[str, ...] = ()) -> List[str]:
    """The deepest paths where two values differ. A key of TIME_FIELDS is ignored at any depth (and `skip` at the top)."""
    if isinstance(a, dict) and isinstance(b, dict):
        found: List[str] = []
        for key in sorted((set(a) | set(b)) - set(TIME_FIELDS) - set(skip), key=str):
            if key not in a or key not in b:
                found.append("%s.%s" % (path, key) if path else str(key))
            else:
                found.extend(_paths(a[key], b[key], "%s.%s" % (path, key) if path else str(key)))
        return found
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        found = []
        for index, (x, y) in enumerate(zip(a, b)):
            found.extend(_paths(x, y, "%s[%d]" % (path, index)))
        return found
    return [] if a == b else [path]


def _same(a: Dict[str, Any], b: Dict[str, Any], skip: Tuple[str, ...]) -> bool:
    """Equal when time fields are ignored at any depth; `skip` names top-level keys to ignore as well."""
    return not _paths(a, b, "", skip)


def _same_exact(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    """Equal in every key but `v` (time fields count)."""
    return all(a.get(key) == b.get(key) for key in (set(a) | set(b)) - {"v"})


class Hub:
    def __init__(self, build: Callable[[], Dict[str, Any]], watch: Optional[Callable[[], Optional[List[str]]]] = None, marks: Optional[Callable[[], Any]] = None, clock: Callable[[], float] = time.monotonic) -> None:
        self._build = build
        self._watch = watch
        self.on_touch: Optional[Callable[[str], None]] = None  # told of every touch (the task's name, or "" for "something"): the board drops what it kept of that task's folder
        self._marks = marks  # something cheap and comparable made from memory only: what changes in the board with no file and no notice
        self._mark_seen: Any = None
        self._last_marks = 0.0
        self._clock = clock
        self.epoch = secrets.token_hex(8)
        self._state: Optional[Tuple[Dict[str, Any], List[Dict[str, Any]]]] = None  # (snapshot, events): one reference, swapped whole
        self._cond = threading.Condition()
        self._step_lock = threading.RLock()  # the refresher and the first build in `current` do not overlap
        self._build_lock = threading.Lock()  # `build` never runs twice at once (the refresher and `compare`); readers never take it
        self._built = 0  # builds that gave an answer
        self._dirty = False
        self._dirty_at = 0.0
        self._retry_at = 0.0
        self._gap_until = 0.0  # no build before this time: the disk gets a pause as long as the last build took
        self._last_try = 0.0
        self._last_watch = 0.0
        self._time_at = 0.0
        self._sigs: Optional[Dict[str, Any]] = None
        self._wake = threading.Event()
        self._stopping = False
        self._thread: Optional[threading.Thread] = None

    # ---- life
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stopping = False
        self._thread = threading.Thread(target=self._loop, name="statehub", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stopping = True
        self._wake.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(2.0)
        self._thread = None

    def _loop(self) -> None:
        while not self._stopping:
            try:
                delay = self.step()
            except Exception:  # noqa: BLE001 - the refresher must not die
                trouble("statehub step failed")
                delay = RETRY_EVERY
            self._wake.wait(max(0.01, delay))
            self._wake.clear()

    def touch(self, task: str = "", part: str = "state") -> None:
        """Mark dirty and wake the refresher. No disk, no lock."""
        self._tell(task)
        if not self._dirty:
            self._dirty_at = self._clock()
            self._dirty = True
        self._wake.set()
        meter.add("hub.touch")

    def _tell(self, task: str) -> None:
        if self.on_touch is not None:
            try:
                self.on_touch(str(task or ""))
            except Exception:  # noqa: BLE001 - a helper of the board: it never stops a touch
                pass

    # ---- the one cycle
    def step(self) -> float:
        """One cycle of the refresher: build if due, check the watched files. Returns the seconds until the next thing is due."""
        with self._step_lock:
            now = self._clock()
            if self._state is None:
                self._refresh(now)
                return self._next(now)
            if self._marks is not None and now - self._last_marks >= MARKS_EVERY:
                self._last_marks = now
                seen = self._mark_seen
                if self._read_marks() != seen and not self._dirty:
                    meter.add("hub.marks")
                    self._dirty = True
                    self._dirty_at = now
            if self._watch is not None and now - self._last_watch >= WATCH_EVERY:
                self._last_watch = now
                moved = self._files_changed()
                if moved:
                    self._tell("")  # a watched file moved and nobody said which task
                if moved and not self._dirty:
                    meter.add("hub.missed")
                    self._dirty = True
                    self._dirty_at = now - COALESCE  # no one is going to add more: build now
            if (self._dirty and now >= self._dirty_at + COALESCE and now >= self._retry_at and now >= self._gap_until) or now - self._last_try >= IDLE_EVERY:
                self._refresh(now)
            return self._next(now)

    def _next(self, now: float) -> float:
        due = [self._last_try + IDLE_EVERY - now]
        if self._watch is not None:
            due.append(self._last_watch + WATCH_EVERY - now)
        if self._marks is not None:
            due.append(self._last_marks + MARKS_EVERY - now)
        if self._dirty:
            due.append(max(self._dirty_at + COALESCE, self._retry_at, self._gap_until) - now)
        return max(0.0, min(due))

    def _read_marks(self) -> Any:
        """The marks now; a `marks` that raises changes nothing this round (the last mark stays)."""
        try:
            found = self._marks()  # type: ignore[misc]
        except Exception:  # noqa: BLE001
            return self._mark_seen
        self._mark_seen = found
        return found

    def _signatures(self) -> Dict[str, Any]:
        sigs: Dict[str, Any] = {}
        try:
            paths = self._watch() if self._watch is not None else None
        except Exception:  # noqa: BLE001
            paths = None
        for path in paths or []:
            try:
                info = os.stat(path)
                sigs[str(path)] = (info.st_mtime_ns, info.st_size)
            except OSError:
                sigs[str(path)] = None
        return sigs

    def _files_changed(self) -> bool:
        now_sigs = self._signatures()
        changed = self._sigs is not None and now_sigs != self._sigs
        self._sigs = now_sigs
        return changed

    def _refresh(self, now: float) -> None:
        self._dirty = False  # a touch during the build sets it again
        self._last_try = now
        if self._marks is not None:
            self._read_marks()  # before the build: a change during it is seen at the next look
        if self._watch is not None:
            self._sigs = self._signatures()  # taken before the build: a change during it is seen at the next check
        try:
            with meter.timed("hub.build"), self._build_lock:
                data = self._build()
            self._built += 1
        except Exception:  # noqa: BLE001 - keep the last snapshot, try again later
            trouble("statehub build failed")
            self._dirty = True
            self._dirty_at = now
            self._retry_at = now + RETRY_EVERY
            if self._state is None:
                raise
            return
        self._retry_at = 0.0
        ended = self._clock()
        self._last_try = ended  # the idle time counts from the end of a build
        self._gap_until = ended + min(max(COALESCE, ended - now), BUILD_GAP_MAX)
        with meter.timed("hub.diff"):
            self._publish(data, now)

    # ---- diff and publish
    def _publish(self, data: Dict[str, Any], now: float) -> None:
        new_rows = [dict(row) for row in (data.get("rows") or []) if isinstance(row, dict) and row.get("name") is not None]
        new_order = [str(row["name"]) for row in new_rows]
        new_extra = {key: value for key, value in data.items() if key != "rows"}
        if self._state is None:
            rows = {str(row["name"]): dict(row, v=1) for row in new_rows}
            snap = {"epoch": self.epoch, "seq": 0, "rows": rows, "order": new_order, "extra": new_extra, "built_at": now}
            self._time_at = now
            with self._cond:
                self._state = (snap, [])
                self._cond.notify_all()
            return
        old, events = self._state
        time_due = now - self._time_at >= TIME_EVERY
        rows = dict(old["rows"])
        put: Dict[str, Any] = {}
        timed = False
        for row in new_rows:
            name = str(row["name"])
            before = old["rows"].get(name)
            if before is None:
                rows[name] = put[name] = dict(row, v=1)
            elif not _same(before, row, ("v",)):
                rows[name] = put[name] = dict(row, v=int(before.get("v", 0)) + 1)
            elif time_due and not _same_exact(before, row):
                rows[name] = put[name] = dict(row, v=before.get("v", 1))
                timed = True
        gone = [name for name in old["order"] if name not in rows or name not in new_order]
        for name in gone:
            rows.pop(name, None)
        extra = dict(old["extra"])
        extra_put: Dict[str, Any] = {}
        for key, value in new_extra.items():
            if key in old["extra"] and old["extra"][key] == value:
                continue
            if key in TIME_FIELDS and key in old["extra"]:
                if not time_due:
                    continue
                timed = True
            extra[key] = extra_put[key] = value
        for key in [key for key in old["extra"] if key not in new_extra]:
            del extra[key]
            extra_put[key] = None
        order = new_order if new_order != old["order"] else old["order"]
        event: Dict[str, Any] = {"t": "ev", "seq": old["seq"] + 1, "topic": "rows"}
        if put:
            event["put"] = put
        if gone:
            event["del"] = gone
        if order is not old["order"]:
            event["order"] = list(order)
        if extra_put:
            event["extra"] = extra_put
        if len(event) == 3:
            return
        if timed:
            self._time_at = now
        snap = {"epoch": self.epoch, "seq": event["seq"], "rows": rows, "order": list(order), "extra": extra, "built_at": now}
        with self._cond:
            self._state = (snap, (events + [event])[-KEEP_EVENTS:])
            self._cond.notify_all()
        meter.add("hub.events")

    # ---- readers
    def current(self) -> Dict[str, Any]:
        """The snapshot as it is. Treat it as read-only. Before the first build, builds one here."""
        state = self._state
        if state is None:
            with self._step_lock:
                if self._state is None:
                    self._refresh(self._clock())
            state = self._state
        assert state is not None
        return state[0]

    def answer(self) -> Dict[str, Any]:
        """What `Board.rows()` gives today, from memory: the rows in order, each with its `v`; and `epoch` and `seq` of the very snapshot they come from (read once)."""
        snap = self.current()
        out = dict(snap["extra"])
        out["epoch"], out["seq"] = snap["epoch"], snap["seq"]
        out["rows"] = [dict(snap["rows"][name]) for name in snap["order"] if name in snap["rows"]]
        return out

    def since(self, seq: int, epoch: str) -> Optional[List[Dict[str, Any]]]:
        """The events after `seq`; `[]` when there are none; None when they cannot be given (other epoch, too old)."""
        state = self._state
        if state is None or epoch != self.epoch:
            return None
        snap, events = state
        if seq > snap["seq"]:
            return None
        if seq == snap["seq"]:
            return []
        if not events or seq < events[0]["seq"] - 1:
            return None
        return [event for event in events if event["seq"] > seq]

    def wait(self, seq: int, timeout: float) -> bool:
        """True as soon as there is something newer than `seq`; False at the timeout."""
        def newer() -> bool:
            state = self._state
            return state is not None and state[0]["seq"] > seq

        with self._cond:
            return self._cond.wait_for(newer, timeout=max(0.0, timeout))

    def builds(self) -> int:
        """How many builds have given an answer (the check waits for this to grow)."""
        return self._built

    def compare(self) -> List[Dict[str, str]]:
        """Build from the start now and list what differs from memory (the time fields do not count)."""
        snap = self.current()
        self._tell("")  # from the start means from the files: nothing the board kept of a task's folder serves this build
        with self._build_lock:
            data = self._build()
        fresh = {str(row["name"]): row for row in (data.get("rows") or []) if isinstance(row, dict) and row.get("name") is not None}
        found: List[Dict[str, str]] = []
        for name, row in fresh.items():
            before = snap["rows"].get(name)
            if before is None:
                found.append({"task": name, "field": "(missing)"})
                continue
            for field in _paths(before, row, "", ("v",)):
                found.append({"task": name, "field": field})
        for name in snap["rows"]:
            if name not in fresh:
                found.append({"task": name, "field": "(gone)"})
        if [str(row["name"]) for row in (data.get("rows") or []) if isinstance(row, dict) and row.get("name") is not None] != snap["order"]:
            found.append({"task": "", "field": "order"})
        for key in sorted((set(data) | set(snap["extra"])) - {"rows"} - set(TIME_FIELDS)):
            if data.get(key) != snap["extra"].get(key):
                found.append({"task": "", "field": key})
        return found


def compare_every(value: Any) -> Optional[float]:
    """HARNESS_HUB_COMPARE: seconds from 5 to 3600; anything else means the check is off."""
    try:
        seconds = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return seconds if COMPARE_MIN <= seconds <= COMPARE_MAX else None


def two_looks(hub: Any, sleep: Callable[[float], Any] = time.sleep, clock: Callable[[], float] = time.monotonic, stop: Callable[[], bool] = lambda: False) -> List[Dict[str, str]]:
    """Compare; when something differs, wait for the hub to build again (at least LOOK_GAP, at most LOOK_MAX seconds) and compare once more.
    A difference counts only when it is in both looks: a task may really change between the snapshot and the rebuild."""
    seen = hub.builds()
    first = hub.compare()
    if not first:
        return []
    began = clock()
    while not stop():
        spent = clock() - began
        if spent >= LOOK_MAX or (spent >= LOOK_GAP and hub.builds() > seen):
            break
        sleep(min(0.1, LOOK_MAX - spent))
    if stop():
        return []
    again = {(item["task"], item["field"]) for item in hub.compare()}
    return [item for item in first if (item["task"], item["field"]) in again]


def mismatch_line(found: List[Dict[str, str]]) -> str:
    """The log line: names of tasks and fields only."""
    named = ", ".join(f"{item['task']}:{item['field']}" for item in found[:NAMED])
    more = f" (+{len(found) - NAMED} more)" if len(found) > NAMED else ""
    return f"hub compare: {len(found)} fields differ: {named}{more}"


class Checker:
    """Runs `two_looks` every `every` seconds in a daemon thread until `stop`. A helper: nothing it does may reach a request."""

    def __init__(self, hub: Any, every: float, log: Callable[[str], Any] = lambda text: None) -> None:
        self._hub, self._every, self._log = hub, every, log
        self._halt = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._info: Dict[str, Any] = {"rounds": 0, "mismatch_rounds": 0, "last": [], "at": 0.0}

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="hubcompare", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._halt.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(3.0)

    def info(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._info, last=[dict(item) for item in self._info["last"]])

    def _loop(self) -> None:
        while not self._halt.wait(self._every):
            self.round()

    def round(self) -> List[Dict[str, str]]:
        try:
            with meter.timed("hub.compare"):
                found = two_looks(self._hub, sleep=self._halt.wait, stop=self._halt.is_set)
        except Exception:  # noqa: BLE001 - the check must not break anything
            trouble("hub compare failed")
            return []
        with self._lock:
            self._info["rounds"] += 1
            self._info["at"] = time.time()
            self._info["last"] = found[:NAMED]
            if found:
                self._info["mismatch_rounds"] += 1
        if found:
            meter.add("hub.mismatch", n=len(found))
            try:
                self._log(mismatch_line(found))
            except Exception:  # noqa: BLE001
                pass
        return found
