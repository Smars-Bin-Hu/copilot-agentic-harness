"""The state hub (1.9.x): the board's rows are computed in one place, kept in memory, and told to readers as numbered events.

One refresher thread is the only writer. It calls `build()` (the dict `Board.rows()` gives today) when something is marked dirty (`touch`), when a
watched file changed without a notice (`hub.missed`), or by the safety-net scan (below; state also changes with time, which the light build covers). Then it compares row by row: a row that
changed gets `v + 1` and goes into one event; a row that did not change keeps its object and its `v`. Readers get a snapshot that is never changed
afterwards: the refresher builds new dicts and swaps one reference, so nobody sees half a snapshot.

The hub knows nothing about HTTP, the board class or the browser. This is what the board shows, never what decides whether a call is allowed:
the gate and the hooks must not read it. A touch is a flag, a mark and a wake-up: no disk, no long lock.

1.9.x: the hub also remembers WHICH task changed. Each task has a mark (`mark(task)`, memory only) that grows whenever that task may have changed: a touch that names it,
a watched file of it that moved, a key of `marks` that changed, or any change that nobody can name (counted for every task). The names touched since the last build started
are kept too (`_building` tells what the running build was started for).

1.9.x: with a `part` (the board gives one) a build that was started for named tasks only builds those rows: `part(names, tick, snapshot, aux)` gives the same answer `build` would, or None when it cannot be sure,
and then the whole table is built. A build of everything is made when anything unnamed changed, at the first build and after a `part` that gave nothing. `aux`: what `build` or
`part` left with the answer under the key `_aux` (the hub takes it out and keeps it for the next `part`; nobody else sees it).

1.9.x, the timers and the scan: the file watch, the light build and the scan run only while a page looks (`looking`: connected and in front, `boardlook`); what the board is told (a touch, a mark) is built whatever. The scan is the
insurance for what nobody tells the board of (a file edited by hand, a hook call a hook process judged itself, a notice not wired): every SCAN_LADDER interval it builds again the rows `scan_set` names (open tasks that are
not paused) and counts as a difference a row that changed in a field that is not a time field and that no mark explains. After the ladder's count of scans with no difference the interval goes up (15 min, 30 min, 1 h, 2 h);
a difference sends it back to 15 min. A page that connects or comes to the front asks for one scan (`look_again`): after a time of AWAY_MIN or more when no page looked, else at most one in WAKE_GAP seconds. While no page looks the file signatures are kept, so the first look after one comes back sees what moved meanwhile. In memory only: a restart starts at 15 min.

1.9.x, two tiers (step 52): a touch is urgent unless the caller says it is routine (`touch(..., urgent=False)`: a read-only call of a task already at work). An urgent change of a named task (and a task the hub does not hold yet: a
created one) is built at once, that row only, after COALESCE and not held back by the pause after the last build; a routine one is gathered and built at most every ROUTINE_EVERY seconds with the rest. A change nobody can name
(and the first build) waits for the pause as before. The scan builds the rows it covers SLICE at a time and lets urgent work go first between two slices; its difference count is made when the whole round has ended.

1.9.2 (P3), dormant tasks. A task nobody touched for `dormant_after` seconds (the board's `chat_idle_minutes`: no turn, no hook call, no board action, no file change seen, nothing due, no held call, no autorun) is dormant: the board
looks at none of its files except the sweep (`SWEEP`: its five key files, every 15 minutes, for a hand edit), builds none of its rows in the scan or by the clock, and holds its row as it is (a page counts a wait from `waiting_from` by itself; only
Pause stops that count). It wakes by whatever names it: a touch (the hook service's `judged`, a board action, a `harness` command's notice), a change of its chat in the board's marks (the host says it is busy), a watched file that moved,
the tasks folder moving (every task), `wake()` (a page opened it, once), the sweep. Dormant is the board's own looking, never a state of the task: nothing the person sees about it changes.
"""

from __future__ import annotations

import datetime
import os
import secrets
import sys
import threading
import time
import traceback
from typing import Any, Callable, Dict, FrozenSet, Iterable, List, Optional, Set, Tuple

from core import meter

TIME_FIELDS = ("as_of", "waited_s", "waiting_s", "unheld_s", "idle_s")  # change with the clock: sent now and then, never raise `v`
TIME_EVERY = 30.0  # the most often a change in time fields only is sent
COALESCE = 0.2  # touches inside this time make one build
ROUTINE_EVERY = 5.0  # 1.9.x: the most often the routine touches (a read-only call of a task at work) are built
URGENT_STREAK = 3  # urgent-only builds in a row before routine or unnamed work that is due goes first
SLICE = 4  # 1.9.x: rows a scan builds in one piece; between two pieces the urgent work goes first
SCAN_LADDER = ((900.0, 10), (1800.0, 5), (3600.0, 2), (7200.0, 0))  # 1.9.x: the safety-net scan: (seconds between two scans, scans in a row with no difference before the next step); the last step stays. A scan that finds a difference goes back to the first step
IDLE_EVERY = SCAN_LADDER[0][0]  # the first step of the ladder (it was 120 s, then a build of everything; the scan checks the open tasks that are not paused)
WAKE_GAP = 10.0  # a page that comes to the front asks for one scan; a scan that ended less than this ago is enough, unless nobody looked for AWAY_MIN or more since
AWAY_MIN = 3.0  # an absence of every page this long asks for a scan whatever the time since the last one (shorter: switching tabs; the kept file signatures cover the watched files)
IDLE_SLEEP = 30.0  # what the refresher sleeps when no page looks and nothing else is due
LIGHT_EVERY = 30.0  # 1.9.x: with a `part`, a build with no touch behind it builds only the rows a clock can change (state changes with time), and puts the time fields of the others forward
MARKS_EVERY = 0.25  # how often `marks` is read (memory only, so cheap)
WATCH_EVERY = 3.0  # how often the watched files are checked
WATCH_SLOW_EVERY = 15.0  # how often a path the watch calls slow is looked at (a stat costs on a slow disk; what changes these paths also moves a fast one)
SLOW = "slow"
SWEEP = "sweep"  # 1.9.2 (P3): a path looked at every WATCH_SWEEP_EVERY seconds: the net for a hand edit of a task whose changes the board is told of (the hook service is up) or that rests (dormant)
OFF = "off"  # 1.9.2 (P3): a path kept in the list that is not looked at at all (the last signature stands): a task that rests keeps its hook log and state file here, so their leaving the fast list is no move of the task
WATCH_SWEEP_EVERY = 900.0  # 1.9.2 (P3): `HARNESS_HUB_SWEEP` (seconds) shortens it for a test of the wake by a hand edit
DORMANT_ENV = "HARNESS_DORMANT_SECONDS"  # 1.9.2 (P3): a lab shortens the 30 minutes of the dormant rule with it (the policy `board.chat_idle_minutes` is the setting)
KEEP_EVENTS = 500  # events kept for `since`
BUILD_GAP_MAX = 5.0  # after a build the next one waits as long as the last took (at least COALESCE), but never longer than this
RETRY_EVERY = 2.0  # after a build that raised
INCOMPLETE_MAX_S = 120.0  # how long the check leaves a partial first snapshot alone: after this it compares anyway (and reports the closed tasks that are still missing)
COMPARE_MIN, COMPARE_MAX = 5.0, 3600.0  # HARNESS_HUB_COMPARE: seconds between two checks
LOOK_GAP = 2.0  # the least wait between the two looks of a check
LOOK_MAX = 10.0  # the most it waits for the hub to build again
TAIL = "\0tail"  # the name `part` gets when only what the answer holds besides the rows moved
NAMED = 10  # pairs named in the log line


def sweep_every() -> float:
    """WATCH_SWEEP_EVERY, or `HARNESS_HUB_SWEEP` when a test sets it (at least one second)."""
    try:
        return max(1.0, float(os.environ.get("HARNESS_HUB_SWEEP") or WATCH_SWEEP_EVERY))
    except ValueError:
        return WATCH_SWEEP_EVERY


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
    def __init__(self, build: Callable[[], Dict[str, Any]], watch: Optional[Callable[[], Any]] = None, marks: Optional[Callable[[], Any]] = None, clock: Callable[[], float] = time.monotonic, wall: Callable[[], float] = time.time) -> None:
        self._build = build
        self._wall = wall  # the wall clock the board's deadlines are in
        self._watch = watch
        self.explain: Optional[Callable[[str], Optional[Iterable[str]]]] = None  # a watched path that belongs to no task moved: which tasks does it concern? None = all. Supplied by the board; the hub knows nothing of what is in the file
        self.part: Optional[Callable[[FrozenSet[str], bool, Dict[str, Any], Any], Optional[Dict[str, Any]]]] = None  # 1.9.x: the rows of the named tasks only (and, with `tick`, of the rows a clock can change); None = build all. Supplied by the board
        self._aux: Any = None  # what the last build that was published left for `part`
        self._last_full = 0.0  # when the last build of every row ended
        self._last_light = 0.0  # when the rows a clock can change were last built
        self.on_touch: Optional[Callable[[str], None]] = None  # told of every touch (the task's name, or "" for "something"): the board drops what it kept of that task's folder
        self._marks = marks  # something cheap and comparable made from memory only: what changes in the board with no file and no notice
        self._mark_seen: Any = None
        self._mlock = threading.Lock()  # guards the five fields below, for a few operations only: no disk, no call out under it
        self._all = 0  # something changed and nobody can say which task
        self._named: Dict[str, int] = {}  # task name -> how many times that task was named as changed
        self._pend_all = True  # for the next build: the first build is a build of everything
        self._pend_names: Set[str] = set()
        self._urg_names: Set[str] = set()  # 1.9.x: the part of `_pend_names` that is urgent (it is built at once, alone)
        self._pend_new: Set[str] = set()  # 1.9.x: names touched that the hub does not hold (a task just made): urgent, built alone when `part` can
        self._urgent_at = 0.0  # when the first urgent name of the pending ones arrived
        self._routine_at = 0.0  # no routine build before this time
        self.deadlines: Optional[Callable[[Any], Dict[str, float]]] = None  # 1.9.x: from what the last build left (`_aux`), the wall-clock time each row next changes by the clock alone (a quiet limit, a window the gate counts in). Supplied by the board
        self.first_build: Optional[Callable[[], Dict[str, Any]]] = None  # 1.9.x: the first build in two steps: this gives the rows that matter first (the open tasks), the build of everything follows at once. Supplied by the board
        self.incomplete_skips = 0  # checks that found the snapshot partial and compared nothing (the checker's report says how many)
        self._incomplete_at = 0.0  # when the partial first snapshot was made
        self._incomplete = False  # the snapshot held is the first, partial one: the check has nothing to compare yet
        self._fired: Dict[str, float] = {}  # name -> wall time a deadline last made a touch of it
        self._pend_tail = False  # 1.9.x: only what the answer holds besides the rows moved (the last part of the board's general mark): built as a part build of no row
        self._urg_since: Dict[str, float] = {}  # name -> when the oldest urgent touch still to build arrived (for the meter: `hub.urgent.waited`, `hub.urgent.lag`)
        self._streak = 0  # urgent-only builds in a row (so routine and unnamed work is not starved by a stream of them)
        self._how = "full"  # how the last build was made (full or part)
        self._building: Tuple[bool, FrozenSet[str]] = (True, frozenset())  # what the last build that began was started for (all, names)
        self._last_marks = 0.0
        self.looking: Optional[Callable[[], bool]] = None  # 1.9.x: does a page look (connected and in front)? None: always. The timers (the file watch, the light build, the scan) run only while it says yes; a told change is always built
        self.scan_set: Optional[Callable[[Dict[str, Any]], Optional[Set[str]]]] = None  # 1.9.x: from the snapshot, the names of the rows a scan builds again (open, not paused, and paused ones that are no more); None: all. Supplied by the board
        self.clock_set: Optional[Callable[[Dict[str, Any]], Iterable[str]]] = None  # 1.9.x: from the snapshot, the names of the rows a clock can change (the light build builds them a few at a time). Supplied by the board
        self.can_slice: Optional[Callable[[Any], bool]] = None  # 1.9.x: given what the last build of everything left (`_aux`): are the task folders still the ones it saw? Then a build of everything may be made in pieces. Supplied by the board
        self.on_scan_every: Optional[Callable[[float], None]] = None  # told the new interval whenever it changes (the board's own insurance caches follow it)
        self._level = 0  # the step of SCAN_LADDER
        self._quiet = 0  # scans in a row with no difference at this step
        self._last_scan = 0.0  # when the last scan (or the first build) ended
        self._wake_full = False  # a page came to the front: one scan at the next step
        self._away_since: Optional[float] = None  # 1.9.x: when `step` first saw no page look; a page that comes after AWAY_MIN of that asks a scan whatever the time since the last one
        self._scan_stats: Dict[str, Any] = {"scans": 0, "diffs": 0, "wakes": 0, "last_diff": []}
        self._clock = clock
        self.dormant_after: Any = 0.0  # 1.9.2 (P3): seconds of nothing after which an open task is dormant (the board sets it from its policy, a number or a function that gives it; 0: no task is)
        self.awake: Optional[Callable[[Dict[str, Any]], Iterable[str]]] = None  # 1.9.2 (P3): from the snapshot, the names of the rows that must not rest: a turn runs, a clock is on, a held call, an ask, autorun. Supplied by the board
        self._moon: Dict[str, str] = {}  # 1.9.2 (P3 moon): resting task name -> the stamp its row carries (`_dormant_flags`); memory only
        self._active: Dict[str, float] = {}  # 1.9.2 (P3): task name -> when the hub last heard of it (a touch, a mark, a file that moved); memory only
        self._all_at: Optional[float] = None  # when the hub last heard of a change nobody could name (counts for every task); None: not since it began
        self._born: Optional[float] = None  # the clock when the hub first looked at it (a clock the caller supplies may not be ready when the hub is made)
        self.epoch = secrets.token_hex(8)
        self._state: Optional[Tuple[Dict[str, Any], List[Dict[str, Any]]]] = None  # (snapshot, events): one reference, swapped whole
        self._cond = threading.Condition()
        self._pub_lock = threading.Lock()  # one writer of the numbered events at a time: the refresher's `_publish` and `announce` (an `acts` line takes the next number)
        self._step_lock = threading.RLock()  # the refresher and the first build in `current` do not overlap
        self._build_lock = threading.Lock()  # `build` never runs twice at once (the refresher and `compare`); readers never take it
        self._built = 0  # builds that gave an answer
        self._dirty = False
        self._dirty_at = 0.0
        self._retry_at = 0.0
        self._gap_until = 0.0  # no build before this time: the disk gets a pause as long as the last build took
        self._last_try = 0.0
        self._last_watch = 0.0
        self._slow_at = -WATCH_SLOW_EVERY  # when the slow paths were last looked at
        self._sweep_at = -1e9  # 1.9.2 (P3): when the sweep paths were last looked at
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

    def touch(self, task: str = "", part: str = "state", walk: bool = True, urgent: bool = True) -> None:
        """Mark the task (or everything, when no task is named), mark dirty and wake the refresher. No disk, a lock held for a few operations.
        `walk=False`: the caller knows no file of the task's folder was changed (a read-only tool call), so `on_touch` is not told and what the board kept of the folder stays.
        `urgent=False` (1.9.x): the change is routine, it may wait and be built with the others at most every ROUTINE_EVERY seconds. The default is urgent: what nobody sorted is never held back."""
        kind = self._count(task if isinstance(task, str) else "", urgent)
        if walk:
            self._tell(task)
        if not self._dirty:
            self._dirty_at = self._clock()
            self._dirty = True
        self._wake.set()
        meter.add("hub.touch")
        meter.add("hub.touch." + kind)
        meter.add("hub.touch.urgent" if urgent else "hub.touch.routine")

    def mark(self, task: str) -> int:
        """A number that grows every time this task may have changed (a touch that names it, a watched file of it that moved, a changed key of `marks`) and every time anything
        changed that nobody could name. Memory only. A name the hub does not hold gives the count of the changes nobody could name."""
        with self._mlock:
            return self._all + self._named.get(task, 0)

    def dormant(self) -> FrozenSet[str]:
        """1.9.2 (P3): the names of the open tasks that rest: the hub has heard nothing of them for `dormant_after` seconds, nothing of the board's says they are at work or due (`awake`, the clock deadlines), and no change of theirs
        waits to be built. Memory only (the snapshot held, the marks, the clock): cheap enough for each look of the watch. Empty when `dormant_after` is 0."""
        return frozenset(self._dormant_map())

    def _dormant_map(self) -> Dict[str, float]:
        """`dormant()` with the moment each task began to rest, on the hub's clock (the last time it was heard of plus `dormant_after`)."""
        after, state = self.dormant_after, self._state
        if callable(after):  # the board's setting, read as it is now
            try:
                after = after()
            except Exception:  # noqa: BLE001 - a setting that cannot be read: no task rests
                after = 0.0
        if not after or state is None:
            return {}
        now = self._clock()
        rows = state[0]["rows"]
        if self._born is None:
            self._born = now
        try:
            keep = {str(name) for name in (self.awake(state[0]) if self.awake is not None else ())}
        except Exception:  # noqa: BLE001 - what cannot be told is awake
            return {}
        keep |= set(self._deadline_list())
        with self._mlock:
            keep |= self._pend_names | self._urg_names | self._pend_new
            floor = self._born if self._all_at is None else self._all_at
            heard = {name: max(self._active.get(name, self._born), floor) for name in rows}
        return {name: heard[name] + after for name, row in rows.items() if row.get("status") == "open" and not row.get("paused_since") and name not in keep and now - heard[name] >= after}

    def _dormant_flags(self) -> Dict[str, str]:
        """1.9.2 (P3 moon): what the rows say of resting: task name -> the time it began to rest (ISO, UTC). Worked out outside the publish lock, from memory only (no file is read). A helper: any failure is no flag.
        The stamp is worked out once, when the task begins to rest, and kept until it wakes: the row does not change at every look."""
        try:
            found = self._dormant_map()
            with self._mlock:
                for name in [name for name in self._moon if name not in found]:
                    del self._moon[name]
                if not found:
                    return {}
                now_mono, now_wall = self._clock(), self._wall()
                for name, at in found.items():
                    if name not in self._moon:
                        self._moon[name] = datetime.datetime.fromtimestamp(now_wall - max(0.0, now_mono - at), datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                return dict(self._moon)
        except Exception:  # noqa: BLE001 - the moon is a help
            return {}

    def wake(self, name: str) -> bool:
        """1.9.2 (P3): somebody opened this task's page: the hub has heard of it (30 minutes more before it rests), and a dormant task is built once (its files may have been edited by hand). True when it was dormant."""
        if not name:
            return False
        was = name in self.dormant()
        with self._mlock:
            self._active[name] = self._clock()
        if was:
            meter.add("hub.dormant.woken")
            self.touch(name, urgent=False)
        return was

    def _count(self, name: str, urgent: bool = True, wake: bool = True) -> str:
        """Count one change under the task's name when the hub holds that task, else under 'all'. Returns 'named' or 'all'.
        1.9.x: a name the hub does not hold counts for every task's mark as before, but with a board that can build part of the table it does not ask for a build of everything: the name is kept (`_pend_new`) for a build of that row alone
        (a task just made); if the board cannot, that build gives nothing and all is built. An urgent name is built at once.
        1.9.2 (P3): the hub has heard of the task (`_active`); a change nobody could name has heard of every task, unless `wake` is False (the board's general mark: the link's status, the size measure: nothing of a task)."""
        state = self._state
        held = state is not None and name in state[0]["rows"]
        with self._mlock:
            if name:
                self._active[name] = self._clock()
            elif wake:
                self._all_at = self._clock()
            if self._born is None:
                self._born = self._clock()
            first = not (self._urg_names or self._pend_new or self._pend_all)
            if name and held:
                self._named[name] = self._named.get(name, 0) + 1
                self._pend_names.add(name)
                if urgent:
                    self._urg_names.add(name)
                    self._urg_since.setdefault(name, self._clock())
                    if first:
                        self._urgent_at = self._clock()
                return "named"
            self._all += 1
            meter.add("hub.touch.all." + ("unnamed" if not name else "new" if state is not None and self.part is not None else "unheld"))  # who is naming nobody: no name at all, or a name the hub holds no row of
            if name and state is not None and self.part is not None:
                self._pend_new.add(name)
                self._urg_since.setdefault(name, self._clock())
                if first:
                    self._urgent_at = self._clock()
                return "all"
            self._pend_all = True
            if first:
                self._urgent_at = self._clock()
            return "all"

    def _drop_gone(self) -> None:
        """Names of tasks that left the rows go from the marks and the pending names: the memory stays as small as the table."""
        state = self._state
        if state is None:
            return
        rows = state[0]["rows"]
        with self._mlock:
            gone = [name for name in self._named if name not in rows]
            if gone:  # a task that comes back must not start below a mark a reader may still hold: every mark moves up once, past the largest count dropped
                self._all += max(self._named.pop(name) for name in gone)
            self._pend_names = {name for name in self._pend_names if name in rows}
            for name in [name for name in self._active if name not in rows]:
                del self._active[name]

    def _tell(self, task: str) -> None:
        if self.on_touch is not None:
            try:
                self.on_touch(str(task or ""))
            except Exception:  # noqa: BLE001 - a helper of the board: it never stops a touch
                pass

    # ---- the one cycle
    def step(self) -> float:
        """One cycle of the refresher: build if due, check the watched files. Returns the seconds until the next thing is due.
        1.9.x: the timers (the watch of files, the light build, the scan) run only while a page looks (`looking`). What the board was told (a touch, a mark) is built whatever."""
        with self._step_lock:
            now = self._clock()
            if self._born is None:
                self._born = now
            if self._state is None:
                self._refresh(now)
                return self._next(now)
            looking = self._looking()
            if not looking:
                if self._away_since is None:  # nobody looks: the files are not looked at; the signatures of the last look stay, so the first look after a page comes back sees what moved meanwhile
                    self._away_since = now
            if self._marks is not None and now - self._last_marks >= MARKS_EVERY:
                self._last_marks = now
                if self._look_marks() and not self._dirty:
                    meter.add("hub.marks")
                    self._dirty = True
                    self._dirty_at = now
            if looking and self._watch is not None and now - self._last_watch >= WATCH_EVERY:
                self._last_watch = now
                if self._look_files(now) and not self._dirty:
                    meter.add("hub.missed")
                    self._dirty = True
                    self._dirty_at = now - COALESCE  # no one is going to add more: build now
                    self._urgent_at = min(self._urgent_at, now - COALESCE)
            if looking and self.deadlines is not None:
                self._fire_deadlines()
            mode = self._due(now)
            if looking and self.part is not None and now - self._light_base() >= LIGHT_EVERY:  # the clock rows: not starved by a stream of urgent or routine builds (with `clock_set` they are built only here, a few at a time, so only this counts)
                self._light(now)
            elif mode is not None:
                if mode is False and self._pend_all and self._sliceable():
                    self._full_sliced(now)
                else:
                    self._refresh(now, only_urgent=mode, small=mode is False and not self._pend_all)
            if looking and self._scan_due(now):
                self._scan(self._clock())
            return self._next(now, looking)

    def _due(self, now: float) -> Optional[bool]:
        """What the refresher builds now because of what was told: None (nothing is due), True (the urgent rows only: they are not held back by the pause after the last build) or False (everything pending: a change nobody could name,
        or the routine ones whose time has come, and the urgent ones with them)."""
        if now < self._retry_at or not self._dirty:
            return None
        settled, quiet = now >= self._dirty_at + COALESCE, now >= self._gap_until
        urgent = bool(self._urg_names or self._pend_new or self._pend_tail)
        urgent_ready = urgent and now >= self._urgent_at + COALESCE and self.part is not None  # a hub with no `part` builds everything every time: the pause applies
        if self.part is None or self._pend_all or not (self._pend_names or urgent):  # a change nobody could name, or a flag with nothing named: doubtful, all
            normal = settled and quiet
        else:  # routine names: their own wait, not the pause urgent builds make
            normal = settled and now >= self._routine_at and bool(self._pend_names - self._urg_names)
        if urgent_ready and not (normal and self._streak >= URGENT_STREAK):  # urgent first; after a few in a row the others get their turn
            return True
        return False if normal else None

    def _due_in(self, now: float) -> float:
        """Seconds until `_due` says something, for the refresher's sleep."""
        if not self._dirty:
            return IDLE_SLEEP
        base = max(self._dirty_at + COALESCE, self._retry_at)
        routine = bool(self._pend_names - self._urg_names)
        times = []
        if self.part is None or self._pend_all or not (self._pend_names or self._urg_names or self._pend_new or self._pend_tail):
            times.append(max(base, self._gap_until))
        elif routine:
            times.append(max(base, self._routine_at))
        if (self._urg_names or self._pend_new or self._pend_tail) and self.part is not None:
            times.append(max(self._urgent_at + COALESCE, self._retry_at))
        return min(times) - now if times else COALESCE

    def _looking(self) -> bool:
        if self.looking is None:
            return True
        try:
            return bool(self.looking())
        except Exception:  # noqa: BLE001 - a page that cannot be counted is a page that looks: the board is late, never blind
            return True

    def _scan_every(self) -> float:
        return SCAN_LADDER[self._level][0]

    def _scan_due(self, now: float) -> bool:
        return now >= self._retry_at and (self._wake_full or now - self._last_scan >= self._scan_every())

    def look_again(self) -> bool:
        """A page connected or came to the front: one scan at the next step (point 5 of the plan). A scan that ended less than WAKE_GAP ago is enough, and a request already waiting is the same request, so many pages
        or quick switches make one scan. True when a scan was asked for."""
        now = self._clock()
        with self._mlock:
            away = self._away_since is not None and now - self._away_since >= AWAY_MIN
            self._away_since = None  # a page is here again
            if self._wake_full or (self._state is not None and not away and now - self._last_scan < WAKE_GAP):  # no long absence since the last scan, and it is recent: nothing to catch up
                return False
            self._wake_full = True
        meter.add("hub.look")
        self._wake.set()
        return True

    def scan_info(self) -> Dict[str, Any]:
        """Where the safety-net scan stands: the interval now, the step, the scans with no difference in a row at this step, and the totals. For the meter."""
        stats = self._scan_stats
        return {"dormant": len(self.dormant()), "every_s": self._scan_every(), "step": self._level, "quiet": self._quiet, "scans": stats["scans"], "diffs": stats["diffs"], "wakes": stats["wakes"], "last_diff": list(stats["last_diff"]), "looking": self._looking()}

    def _scan_done(self, found: List[str], wake: bool) -> None:
        """Count one scan: a difference sends the interval back to the first step; a scan with no difference moves it up after the step's count (a scan a page's coming asked for does not count towards that)."""
        stats = self._scan_stats
        before = self._scan_every()
        stats["scans"] += 1
        meter.add("hub.scan")
        if wake:
            stats["wakes"] += 1
            meter.add("hub.scan.wake")
        if found:
            stats["diffs"] += 1
            stats["last_diff"] = sorted(found)[:NAMED]
            self._level, self._quiet = 0, 0
            meter.add("hub.scan.diff")
        elif not wake:
            self._quiet += 1
            limit = SCAN_LADDER[self._level][1]
            if limit and self._quiet >= limit:
                self._level, self._quiet = self._level + 1, 0
        if self._scan_every() != before and self.on_scan_every is not None:
            try:
                self.on_scan_every(self._scan_every())
            except Exception:  # noqa: BLE001 - a helper of the board
                pass

    def _scan(self, now: float) -> None:
        """The safety net: a light build first (so a change of the clock alone is in the rows held), then the rows of the open tasks that are not paused are built again and compared with the rows held.
        A difference is a row that changed in a field that is not a time field and that nobody marked (no pending mark when the scan began, none moved during it); see `_refresh`. The light build
        counts too when it had to build everything (its `part` gave nothing): that build is a look at every row."""
        with self._mlock:
            wake, self._wake_full = self._wake_full, False
        if wake:
            self._tell("")  # a page came back: what the board kept of the task folders (their walks) is not trusted
        covered = self._covered()
        found: Set[str] = set()
        if self.part is not None and self.scan_set is not None:
            found |= set(self._refresh(now, light=True, covered=covered) or ())
            now = self._clock()
        built = self._built
        whole = True
        if covered is not None and self.part is not None and len(covered) > SLICE:  # 1.9.x: a few rows at a time; the urgent work goes first between two pieces
            names = sorted(covered)
            for at in range(0, len(names), SLICE):
                if at:
                    self._let_urgent_go()
                    meter.add("hub.scan.slice")
                    now = self._clock()
                before = self._built
                got = self._refresh(now, scan=True, covered=set(names[at:at + SLICE]), count_in=covered, slice_of_scan=at > 0)
                if self._built == before:  # a piece failed: the round is not over, it is tried again after RETRY_EVERY
                    whole = False
                    break
                found |= set(got or ())
                if self._how == "full":  # the piece had to build everything: every row was looked at
                    break
        else:
            found |= set(self._refresh(now, scan=True, covered=covered) or ())
        if self._built > built and whole:  # the difference is counted when the whole round has ended
            self._scan_done(sorted(found), wake)
        elif wake:  # the build failed: the page's request stays, and it is tried again after RETRY_EVERY
            self._wake_full = True

    def _light(self, now: float) -> None:
        """The build of the rows a clock can change (and what was told), a few rows at a time when the board says which they are (`clock_set`): an urgent touch that comes meanwhile waits for one small build, not for all of the clock rows.
        Without `clock_set`, or with few rows, it is one build as before."""
        names: Optional[List[str]] = None
        state = self._state
        if self.clock_set is not None and self.part is not None and state is not None:
            try:
                names = sorted(str(name) for name in self.clock_set(state[0]))
            except Exception:  # noqa: BLE001 - what cannot be told is built in one piece
                names = None
        if names is None or len(names) <= SLICE:
            self._refresh(now, light_tick=True)
            self._last_light = self._clock()
            return
        for at in range(0, len(names), SLICE):
            if at:
                self._let_urgent_go()
                meter.add("hub.light.slice")
            before, now = self._built, self._clock() if at else now
            self._refresh(now, extra=set(names[at:at + SLICE]))
            if self._built == before or self._how == "full":  # a piece failed or had to build everything: the rest is for the next time
                break
        else:
            self._last_light = self._clock()

    def _deadline_list(self) -> Dict[str, float]:
        aux = self._aux
        if self.deadlines is None or aux is None:
            return {}
        try:
            return {str(name): float(at) for name, at in self.deadlines(aux).items()}
        except Exception:  # noqa: BLE001 - what cannot be told is left to the light build
            return {}

    def _fire_deadlines(self) -> None:
        """A row whose time by the clock alone has come is touched (urgent, one row, no walk: no file of it moved), so it is built at that moment and not at the next light build. A row is not fired twice within 2 s."""
        wall = self._wall()
        for name, at in self._deadline_list().items():
            if at <= wall and wall - self._fired.get(name, -1e9) >= 2.0:
                self._fired[name] = wall
                meter.add("hub.deadline")
                self.touch(name, walk=False)
        if len(self._fired) > 1000:
            self._fired.clear()

    def _light_base(self) -> float:
        """When the light build is counted from: the last time any build looked at the clock rows (`_last_light`) when the board says which they are, else the last try."""
        return self._last_light if self.clock_set is not None else self._last_try

    def _sliceable(self) -> bool:
        """May a build of everything (a change nobody could name) be made as part builds of the rows held, a few at a time? Only when the board says the folders are the ones the last build of everything saw (`can_slice`), and there are rows enough to matter."""
        state = self._state
        if self.part is None or self.can_slice is None or state is None or self._aux is None or len(state[0]["rows"]) <= SLICE:
            return False
        try:
            return bool(self.can_slice(self._aux))
        except Exception:  # noqa: BLE001 - what cannot be told is built in one piece
            return False

    def _full_sliced(self, now: float) -> None:
        """A build of everything made as part builds over the rows held, SLICE at a time, with the urgent work built between the pieces; a piece that gives nothing (a row that came, went or changed status where the board cannot place it alone) builds everything in one."""
        state = self._state
        names = sorted(state[0]["rows"]) if state is not None else []
        for at in range(0, len(names), SLICE):
            if at:
                self._let_urgent_go()
                meter.add("hub.full.slice")
                now = self._clock()
            before = self._built
            self._refresh(now, extra=set(names[at:at + SLICE]), sliced_all=True)
            if self._built == before or self._how == "full":
                break
        else:
            self._last_light = self._clock()

    def _let_urgent_go(self) -> None:
        """Between two pieces of a scan: build what is due because of what was told (urgent rows first; a routine or unnamed change whose time has come too)."""
        now = self._clock()
        mode = self._due(now)
        if mode is None and (self._urg_names or self._pend_new) and now >= self._retry_at:
            mode = True  # nobody is going to add more to a scan that waits: no coalescing here
        if mode is not None:
            self._refresh(now, only_urgent=mode)

    def _covered(self) -> Optional[Set[str]]:
        """The names a scan builds again (`scan_set` of the snapshot held), None for all."""
        if self.part is None or self.scan_set is None or self._state is None:
            return None
        try:
            found = self.scan_set(self._state[0])
            return None if found is None else {str(name) for name in found}
        except Exception:  # noqa: BLE001 - what cannot be told is looked at in full
            trouble("statehub scan set failed")
            return None

    def _look_marks(self) -> bool:
        """Read `marks`, compare with the last read, count what moved (per task, or all) and remember the new read. True when something moved. Shared by a look in `step` and by `_refresh`
        (a change seen only there must move the marks too). It never sets the dirty flag: the caller decides."""
        seen = self._mark_seen
        every, names = self._marks_moved(seen, self._read_marks())
        if not (every or names):
            return False
        if every and not names and self.part is not None and self._state is not None and isinstance(seen, dict) and isinstance(self._mark_seen, dict):
            old, new = seen.get(""), self._mark_seen.get("")
            if isinstance(old, tuple) and isinstance(new, tuple) and len(old) == len(new) > 1 and old[:-1] == new[:-1]:  # only the last part moved: what the board shows besides the rows (the link's counts, the size measure)
                with self._mlock:
                    if not (self._urg_names or self._pend_new or self._pend_tail or self._pend_all):
                        self._urgent_at = self._clock()
                    self._pend_tail = True
                meter.add("hub.marks.tail")
                return True
        if every and isinstance(seen, dict) and isinstance(self._mark_seen, dict):  # which part of the general mark moved (the board's `marks`: 0 the reason chats are not ready, 1 the link's status, 2 the tasks being made, 3 the size measure)
            old, new = seen.get(""), self._mark_seen.get("")
            if isinstance(old, tuple) and isinstance(new, tuple) and len(old) == len(new):
                for at, (before, after) in enumerate(zip(old, new)):
                    if before != after:
                        meter.add("hub.marks.all.%d" % at)
        for name in sorted(names):
            self._count(name)
        if every:
            self._count("", wake=False)  # the general mark is the link's status and the like: no task heard of anything
        meter.add("hub.marks.all" if every else "hub.marks.named")
        return True

    def _look_files(self, now: float) -> bool:
        """Stat the watched paths, compare with the last signatures, count and tell what moved, remember the new signatures. True when something moved. Shared like `_look_marks`."""
        names, every = self._files_changed(now)
        for name in sorted(names):
            self._count(name)
            self._tell(name)
        if every:
            self._count("")
            self._tell("")  # a watched file moved and nobody said which task
        if names or every:
            meter.add("hub.missed.all" if every else "hub.missed.named")
            return True
        return False

    def _next(self, now: float, looking: Optional[bool] = None) -> float:
        looking = self._looking() if looking is None else looking
        due = [IDLE_SLEEP]
        if looking:
            if self.part is not None:
                due.append(self._light_base() + LIGHT_EVERY - now)
            due.append(0.0 if self._wake_full else max(self._last_scan + self._scan_every() - now, self._retry_at - now))
            if self._watch is not None:
                due.append(self._last_watch + WATCH_EVERY - now)
        if looking and self.deadlines is not None:
            found = self._deadline_list()
            if found:
                due.append(min(found.values()) - self._wall() + 0.05)
        if self._marks is not None:
            due.append(self._last_marks + MARKS_EVERY - now)
        if self._dirty:
            due.append(self._due_in(now))
        return max(0.0, min(due))

    def _read_marks(self) -> Any:
        """The marks now; a `marks` that raises changes nothing this round (the last mark stays)."""
        try:
            found = self._marks()  # type: ignore[misc]
        except Exception:  # noqa: BLE001
            return self._mark_seen
        self._mark_seen = found
        return found

    @staticmethod
    def _marks_moved(seen: Any, found: Any) -> Tuple[bool, Set[str]]:
        """What differs between two reads of `marks`. Two dicts compare key by key (the key "" is general, any other key is a task name: a changed, new or gone key marks that task);
        anything else is one value that either differs (everything) or not."""
        if isinstance(seen, dict) and isinstance(found, dict):
            gone = object()
            names = {key for key in (set(seen) | set(found)) if key != "" and seen.get(key, gone) != found.get(key, gone)}
            return seen.get("", gone) != found.get("", gone), names
        return seen != found, set()

    def _signatures(self, now: float, before: Optional[Dict[str, Tuple[str, Any, bool]]]) -> Dict[str, Tuple[str, Any, bool]]:
        """path -> (the task it belongs to or "", (mtime, size) or None, slow). `watch` gives a list of paths (all fast, none belongs to a task) or a dict path -> value, where the value
        is a task name (fast) or `(name, "slow")` or (1.9.2, P3) `(name, "sweep")` or `(name, "off")`. A slow path is stat-ed only when its turn has come (WATCH_SLOW_EVERY, a sweep path's is WATCH_SWEEP_EVERY); between its looks the signature
        of the last look is kept, so a change is seen at the next turn. A slow path that is new to the watch is stat-ed at once: there is nothing to compare with, so it is a baseline, never a move."""
        sigs: Dict[str, Tuple[str, Any, bool]] = {}
        try:
            paths = self._watch() if self._watch is not None else None
        except Exception:  # noqa: BLE001
            paths = None
        owners = paths if isinstance(paths, dict) else {path: "" for path in (paths or [])}
        slow_due = now - self._slow_at >= WATCH_SLOW_EVERY
        sweep_due = now - self._sweep_at >= sweep_every()
        looked = 0
        any_slow = any_sweep = False
        for path, value in owners.items():
            owner, tier = value if isinstance(value, tuple) and len(value) == 2 else (value, "")
            owner, slow, sweep = str(owner or ""), tier == SLOW, tier == SWEEP
            key = str(path)
            if tier == OFF:
                sigs[key] = (owner, before[key][1] if before is not None and key in before else None, True)  # not looked at: what was seen last stands, and a path new to the list is a baseline
                continue
            any_slow, any_sweep = any_slow or slow, any_sweep or sweep
            if (slow or sweep) and not (slow_due if slow else sweep_due) and before is not None and key in before and before[key][2]:
                sigs[key] = (owner, before[key][1], True)  # not its turn: what was seen last time stands
                continue
            looked += 1
            try:
                meter.look("tasks")  # 1.9.6 (D11): one look
                info = os.stat(path)
                sigs[key] = (owner, (info.st_mtime_ns, info.st_size), slow or sweep)
            except OSError:
                sigs[key] = (owner, None, slow or sweep)
        if slow_due and any_slow:
            self._slow_at = now
        if sweep_due and any_sweep:
            self._sweep_at = now
        if looked:
            meter.add("hub.watch.paths", n=looked)
        return sigs

    def _files_changed(self, now: float) -> Tuple[Set[str], bool]:
        """(the tasks with a watched file that moved, whether a file that belongs to no single task moved). A path that appeared or went counts as moved for its task, except a slow path that
        is new to the list (a baseline). A moved path with no task goes to `explain` (the board says which tasks it concerns); no `explain`, an error or None means every task."""
        before = self._sigs
        now_sigs = self._signatures(now, before)
        self._sigs = now_sigs
        names: Set[str] = set()
        every = False
        if before is None:
            return names, every
        for path in set(before) | set(now_sigs):
            old, new = before.get(path), now_sigs.get(path)
            if old is None and new is not None and new[2]:
                continue  # a slow path that was not in the list before: first look is a baseline
            if (old[1] if old else "absent") == (new[1] if new else "absent"):
                continue
            owner = (new or old)[0]  # type: ignore[index]
            if owner:
                names.add(owner)
                continue
            found = self._explained(path)
            if found is None:
                every = True
            else:
                names |= found
        return names, every

    def _explained(self, path: str) -> Optional[Set[str]]:
        """The task names a moved path with no owner concerns, or None for all. Called only for a path that moved."""
        if self.explain is None:
            return None
        try:
            found = self.explain(path)
            return None if found is None else {str(name) for name in found if name}
        except Exception:  # noqa: BLE001 - what cannot be explained concerns everyone
            return None

    def _refresh(self, now: float, scan: bool = False, light: bool = False, covered: Optional[Set[str]] = None, only_urgent: bool = False, count_in: Optional[Set[str]] = None, slice_of_scan: bool = False, small: bool = False, extra: Optional[Set[str]] = None, light_tick: bool = False, sliced_all: bool = False) -> Optional[List[str]]:
        """One build. `scan`: the safety net (see `_scan`): the rows of `covered` (`scan_set`) are built again. Returns the names of the rows that differ from the rows held, in a field that is not a time field,
        that nobody marked (no pending mark when the build began, none moved during it): for a scan, and for the build of everything that a light build falls back to; else None. `light`: a build with no
        touch behind it that builds the rows a clock can change (the scan's first step).
        1.9.x: `only_urgent`: build only the urgent names told (and the names of a task just made); the routine ones and a change nobody could name stay pending. `slice_of_scan` (with `scan` and `covered`): one piece of a scan; `count_in`:
        the rows the whole scan covers (a piece that had to build everything counts a difference in any of them)."""
        idle = (not self._dirty or light) and not (only_urgent or slice_of_scan or extra is not None)  # a build with no touch behind it is a build of everything (or, with `part`, of the rows a clock can change)
        self._dirty = False  # a touch during the build sets it again
        # What moved since the last look is counted now, before the pending names are taken: this build is for it, and the signatures and marks taken here are what a change DURING the
        # build is compared with at the next look. (Replacing them without a compare would swallow a move that happened between the last look and this build.) The first build has nothing to compare.
        first = self._state is None
        if self._marks is not None:
            if first:
                self._read_marks()
            else:
                self._look_marks()
        if self._watch is not None and (first or scan or self._looking()):
            if first:
                self._sigs = self._signatures(now, self._sigs)
            else:
                self._look_files(now)
        part = self.part
        with self._mlock:
            pending_all = self._pend_all and not only_urgent and not sliced_all  # `sliced_all`: the piece of a build of everything made in parts: what was unnamed is cleared here and the rows are built a few at a time
            tail, self._pend_tail = self._pend_tail, False
            if only_urgent:  # the urgent names alone: what is routine, and a change nobody could name, waits for its own time
                pending = frozenset(self._urg_names | self._pend_new | ({TAIL} if tail else set()))
                self._pend_names -= pending
                self._urg_names, self._pend_new = set(), set()
            elif small and len(self._pend_names | self._pend_new) > SLICE:  # a few rows, urgent ones first: an urgent change that comes meanwhile waits for one small build, not for all of them
                chosen = set(self._urg_names | self._pend_new | ({TAIL} if tail else set()))
                chosen |= set(sorted(self._pend_names - chosen)[:max(0, SLICE - len(chosen))])
                pending = frozenset(chosen)
                self._pend_names -= pending
                self._urg_names -= pending
                self._pend_new = set()
            else:
                pending = frozenset(self._pend_names | self._pend_new | ({TAIL} if tail else set()))
                self._pend_names, self._urg_names, self._pend_new = set(), set(), set()
            stamps = {name: self._urg_since.pop(name) for name in pending if name in self._urg_since}  # the urgent names taken by this build, and when each was told
            if part is None:
                took_all = pending_all or idle or scan
            else:  # a build of everything for what nobody could name and for the first build; the safety net is the scan, which builds the rows of the open tasks that are not paused
                took_all = pending_all or self._state is None or self._aux is None or (scan and covered is None)
            took_names = pending | (covered if scan and covered else frozenset()) | (frozenset(extra) if extra else frozenset())  # the light step of a scan builds no more than a light build does: `covered` is what a scan builds, and what its differences are counted for
            tick = (scan and not slice_of_scan) or idle or light_tick or (self.clock_set is None and now - self._last_light >= LIGHT_EVERY and self._looking() and not only_urgent and extra is None)  # no page looks: the clock is not looked at for a told change
            cheap = part is not None and not took_all and bool(took_names or tick)  # no name and no clock to look at: doubtful, build all
            took_all = took_all or (part is not None and not cheap)
            if not only_urgent:
                self._pend_all = False
            if self._pend_names or self._pend_all or self._urg_names or self._pend_new or self._pend_tail:
                self._dirty = True  # what was left (routine names, a change nobody could name) is still to build
            all0, named0 = self._all, dict(self._named)
        self._building = (took_all, took_names)
        for told in stamps.values():
            meter.add("hub.urgent.waited", seconds=max(0.0, now - told))  # from the touch to the start of the build that takes it (a build already running, the coalescing)
        if not only_urgent:
            self._last_try = now
        try:
            with meter.timed("hub.build"), self._build_lock:
                data, how = None, "full"
                if cheap:
                    data = self._part_data(took_names, tick)
                    how = "part"
                    if data is None:
                        meter.add("hub.build.fallback")
                if data is None and only_urgent and not took_all:  # a name the board cannot place alone must not make a full build outside the pause: it waits as a change nobody could name
                    with self._mlock:
                        self._pend_all = True
                        self._urg_since.update(stamps)
                    self._dirty = True
                    self._dirty_at = now
                    self._streak = 0
                    return None
                if data is None and first and self.first_build is not None:  # the rows that matter first; the build of everything follows at once
                    try:
                        data, how = self.first_build(), "full"
                        self._incomplete = True
                        self._incomplete_at = self._clock()
                    except Exception:  # noqa: BLE001 - what cannot be given in two steps is built in one
                        trouble("statehub first build failed")
                        data = None
                if data is None:
                    data, how = self._build(), "full"
            data, aux = self._strip(data)
            self._built += 1
        except Exception:  # noqa: BLE001 - keep the last snapshot, try again later
            trouble("statehub build failed")
            with self._mlock:  # what this build was for is still to do, with what came meanwhile
                self._pend_all = self._pend_all or took_all
                self._pend_names |= pending - {TAIL}
                self._urg_names |= pending - {TAIL}  # a retry is not a reason to wait longer
                self._pend_tail = self._pend_tail or TAIL in pending
                self._urg_since.update(stamps)
            self._dirty = True
            self._dirty_at = now
            self._retry_at = now + RETRY_EVERY
            if self._state is None:
                raise
            return None
        self._retry_at = 0.0
        ended = self._clock()
        self._aux = aux
        self._how = how
        if self._incomplete:
            if first:
                with self._mlock:
                    self._pend_all = True  # the rest: everything, as soon as the pause allows
                self._dirty, self._dirty_at = True, now
                aux = None  # nothing for a partial build to rest on yet
                self._aux = None
            elif took_all and how == "full":
                self._incomplete = False
        if not only_urgent:
            self._streak = 0
            with self._mlock:
                more = bool(self._pend_names - self._urg_names)
            self._routine_at = now if (small and more) else now + ROUTINE_EVERY  # the routine names were built with this one; the ones left from a small build follow at once
        else:
            self._streak += 1
            meter.add("hub.build.urgent")
        if how == "full":
            self._last_full = ended
        if how == "full" or tick:
            self._last_light = ended
        if scan or first:
            self._last_scan = ended
        done = aux.get("computed") if isinstance(aux, dict) and isinstance(aux.get("computed"), int) else len(data.get("rows") or [])
        meter.add("hub.build." + how)
        meter.add("hub.build.%s.rows" % how, n=done if how == "part" else len(data.get("rows") or []))
        if not only_urgent:  # an urgent build is one row: it neither delays the light build nor makes the pause the others wait for
            self._last_try = ended  # the idle time counts from the end of a build
            self._gap_until = ended + min(max(COALESCE, ended - now), BUILD_GAP_MAX)
        with meter.timed("hub.diff"):
            changed, structural = self._publish(data, now)
        published = self._clock()
        for told in stamps.values():
            meter.add("hub.urgent.lag", seconds=max(0.0, published - told))  # from the touch to the publish of the build that carries the row
        found_diff: Optional[List[str]] = None
        if scan or (light and how == "full"):
            with self._mlock:
                moved_all = self._all != all0
                moved = {name for name, count in self._named.items() if count != named0.get(name, 0)}
            if pending_all or moved_all:
                found_diff = []  # something nobody could name was told: every row may differ for that
            else:
                marked = set(pending) | moved
                counted = count_in if (count_in is not None and how == "full") else covered
                seen_by_scan = set(changed) if counted is None else {name for name in changed if name in counted}
                found_diff = sorted(((seen_by_scan | structural) - marked))
        self._drop_gone()
        kind = "urgent" if only_urgent else "scan" if (scan or slice_of_scan) else "full" if how == "full" else "light" if (light or idle or light_tick or extra is not None) else "routine"
        meter.add("hub.time." + kind, seconds=max(0.0, self._clock() - now))  # the wall time of a build of each kind, with its publish
        return found_diff

    def _part_data(self, names: FrozenSet[str], tick: bool) -> Optional[Dict[str, Any]]:
        """The answer of `part` for the snapshot the hub holds, or None (it said so, it raised, or there is no snapshot): the caller builds all."""
        state = self._state
        if state is None or self.part is None:
            return None
        try:
            return self.part(names, tick, state[0], self._aux)
        except Exception:  # noqa: BLE001 - a build of part of the table that fails is no reason to keep the old table: build all
            trouble("statehub partial build failed")
            return None

    @staticmethod
    def _strip(data: Dict[str, Any]) -> Tuple[Dict[str, Any], Any]:
        """The answer without the `_aux` a build may leave in it, and that `_aux`."""
        if "_aux" not in data:
            return data, None
        data = dict(data)
        return data, data.pop("_aux")

    # ---- diff and publish
    def _publish(self, data: Dict[str, Any], now: float) -> Tuple[Set[str], Set[str]]:
        """Publish what differs from the snapshot held. Returns (the rows that differ in a field that is not a time field, the rows that appeared or went): what the scan counts as a difference."""
        resting = self._dormant_flags()  # 1.9.2 (P3 moon): worked out before the lock: `awake` is the board's
        with self._pub_lock:
            return self._publish_locked(data, now, resting)

    def _publish_locked(self, data: Dict[str, Any], now: float, resting: Optional[Dict[str, str]] = None) -> Tuple[Set[str], Set[str]]:
        new_rows = [dict(row) for row in (data.get("rows") or []) if isinstance(row, dict) and row.get("name") is not None]
        for row in new_rows:  # 1.9.2 (P3 moon): a resting task's row says so (`dormant`, `dormant_since`); the state and the wait count are not touched. A row that does not rest carries neither key
            since = (resting or {}).get(str(row["name"]), "")
            row.pop("dormant", None); row.pop("dormant_since", None)
            if since:
                row["dormant"], row["dormant_since"] = True, since
        new_order = [str(row["name"]) for row in new_rows]
        new_extra = {key: value for key, value in data.items() if key != "rows"}
        if self._incomplete:
            new_extra["partial"] = True  # what the page gets while the first snapshot holds the open tasks only: it may say the closed ones are still loading. Gone (sent as null) when the build of everything lands
        if self._state is None:
            rows = {str(row["name"]): dict(row, v=1) for row in new_rows}
            snap = {"epoch": self.epoch, "seq": 0, "rows": rows, "order": new_order, "extra": new_extra, "built_at": now}
            self._time_at = now
            with self._cond:
                self._state = (snap, [])
                self._cond.notify_all()
            return set(), set()
        old, events = self._state
        time_due = now - self._time_at >= TIME_EVERY
        rows = dict(old["rows"])
        put: Dict[str, Any] = {}
        timed = False
        raised: Set[str] = set()
        structural: Set[str] = set()
        for row in new_rows:
            name = str(row["name"])
            before = old["rows"].get(name)
            if before is None:
                rows[name] = put[name] = dict(row, v=1)
                structural.add(name)
            elif not _same(before, row, ("v",)):
                rows[name] = put[name] = dict(row, v=int(before.get("v", 0)) + 1)
                if not _same(before, row, ("v", "dormant", "dormant_since")):  # a task that began to rest or woke is no difference the scan counts
                    raised.add(name)
            elif time_due and not _same_exact(before, row):
                rows[name] = put[name] = dict(row, v=before.get("v", 1))
                timed = True
        gone = [name for name in old["order"] if name not in rows or name not in new_order]
        for name in gone:
            rows.pop(name, None)
            structural.add(name)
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
            return raised, structural
        if timed:
            self._time_at = now
        snap = {"epoch": self.epoch, "seq": event["seq"], "rows": rows, "order": list(order), "extra": extra, "built_at": now}
        with self._cond:
            self._state = (snap, (events + [event])[-KEEP_EVENTS:])
            self._cond.notify_all()
        meter.add("hub.events")
        return raised, structural

    def announce(self, line: Dict[str, Any]) -> Optional[int]:
        """1.9.x: one numbered `acts` event (interface 1.9 section 3.4): what became of a command the page sent with a `cid`. `line` holds `cid`, `state` (done or failed) and what the page needs
        (`result`, `why`, `fallback`). It takes the next number like a rows event, so a page that missed it gets it from `since`. Returns the number, or None when there is no first snapshot yet."""
        if self._state is None:
            try:
                self.current()
            except Exception:  # noqa: BLE001 - no first build: nothing is numbered yet, the page learns from its HTTP answer
                return None
        with self._pub_lock:
            state = self._state
            if state is None:
                return None
            snap, events = state
            event: Dict[str, Any] = dict(line, t="ev", seq=snap["seq"] + 1, topic="acts")
            snap = dict(snap, seq=event["seq"])
            with self._cond:
                self._state = (snap, (events + [event])[-KEEP_EVENTS:])
                self._cond.notify_all()
        meter.add("hub.events.acts")
        return int(event["seq"])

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

    def peek(self) -> Optional[Dict[str, Any]]:
        """The snapshot the hub holds now, or None before the first build. Never builds, never waits: for a helper that runs inside a build and must not start one."""
        state = self._state
        return state[0] if state is not None else None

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
        if self._incomplete and self._clock() - self._incomplete_at < INCOMPLETE_MAX_S:
            self.incomplete_skips += 1
            return []  # the first snapshot holds the open tasks only: the build of everything is on its way. After INCOMPLETE_MAX_S it is not: the closed tasks still missing are a difference
        self._tell("")  # from the start means from the files: nothing the board kept of a task's folder serves this build
        with self._build_lock:
            began = self._clock()
            data, _aux = self._strip(self._build())
            spent = max(0.0, self._clock() - began)
        fresh = {str(row["name"]): row for row in (data.get("rows") or []) if isinstance(row, dict) and row.get("name") is not None}
        found: List[Dict[str, str]] = []
        for name, row in fresh.items():
            before = snap["rows"].get(name)
            if before is None:
                found.append({"task": name, "field": "(missing)"})
                continue
            for field in _paths(before, row, "", ("v", "dormant", "dormant_since")):  # the moon is the hub's own mark: a build from the files does not carry it
                found.append({"task": name, "field": field})
        for name in snap["rows"]:
            if name not in fresh:
                found.append({"task": name, "field": "(gone)"})
        broken = order_break([str(row["name"]) for row in (data.get("rows") or []) if isinstance(row, dict) and row.get("name") is not None], snap["order"], fresh, 1 + int(spent + 0.999))
        if broken is not None:
            def told(name: str) -> str:
                now_row, held_row = fresh.get(name) or {}, snap["rows"].get(name) or {}
                return f"{name} {now_row.get('state')}/{now_row.get('waited_s')} held {held_row.get('state')}/{held_row.get('waited_s')} at {snap['order'].index(name) if name in snap['order'] else '-'}"
            found.append({"task": "", "field": "order" + (f"({told(broken[0])} <> {told(broken[1])})" if broken[0] else "")})  # the first pair out of place, with the state and wait each has in the build and in memory
        for key in sorted((set(data) | set(snap["extra"])) - {"rows"} - set(TIME_FIELDS)):
            if data.get(key) != snap["extra"].get(key):
                found.append({"task": "", "field": key})
        return found


def order_break(fresh_order: List[str], held_order: List[str], fresh: Dict[str, Dict[str, Any]], slack: int = 1) -> Optional[Tuple[str, str]]:
    """1.9.x: the checker's test of the list's order: None when the held order is the order of a build from the start, else the first pair of rows out of place (("", "") when the rows
    are not the same ones). The order is made of the state and of the wait in whole seconds, so two rows of one state whose waits are less than a second apart change places from one
    second to the next: two builds from the start a moment apart disagree on them (seen: 2 pairs in 12 on a lab copy). A build reads the rows one after the other, so under load (a build of
    several seconds) a row read later has waited that much longer: `slack` is 1 s plus the time the checker's own build took. Two rows of one state whose waits are that close may be in
    either order; any other pair out of place is a difference (seen under a replay: the same pair, its waits starting 1.4 s apart, out of place in 4 rounds; 14 rounds with full builds only)."""
    if fresh_order == held_order:
        return None
    if sorted(fresh_order) != sorted(held_order):
        return ("", "")
    place = {name: at for at, name in enumerate(held_order)}
    for at, first in enumerate(fresh_order):
        for second in fresh_order[at + 1:]:
            if place[first] < place[second]:
                continue
            a, b = fresh.get(first) or {}, fresh.get(second) or {}
            near = a.get("state") == b.get("state") and isinstance(a.get("waited_s"), int) and isinstance(b.get("waited_s"), int) and abs(a["waited_s"] - b["waited_s"]) <= slack
            if not near:
                return (first, second)
    return None


def same_order(fresh_order: List[str], held_order: List[str], fresh: Dict[str, Dict[str, Any]], slack: int = 1) -> bool:
    return order_break(fresh_order, held_order, fresh, slack) is None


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
        self._info: Dict[str, Any] = {"rounds": 0, "mismatch_rounds": 0, "skipped": 0, "last": [], "at": 0.0}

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
            self._info["skipped"] = int(getattr(self._hub, "incomplete_skips", 0) or 0)  # rounds that found the first snapshot partial and compared nothing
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
