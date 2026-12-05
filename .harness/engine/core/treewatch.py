"""Looking at the same watched files again without listing the folders (hook concurrency, C1). Standard library only: `integrity.py` loads it before any of the engine.

`integrity.changes()` (are the guardrail files what the person accepted?) and `hookserve.differs()` (is the code on disk the code this process loaded?) each took a list of the watched files by walking about 30 folders and
stat-ing about 350 files for every call. On a slow disk the folder listings are most of the time. A `Tree` remembers, in the memory of this process only, what the last full walk found: for every file its stat, for every
folder its stat (taken BEFORE the folder was listed), and the time the walk began. The next ask stats exactly those paths. When every one is the same as remembered, nothing was added, removed, renamed or changed
(adding, removing and renaming an entry changes the time of the folder that holds it; a new level of folders changes the time of the folder above it; a folder or a file that was not there is watched through the nearest folder
that was), so the remembered list is the answer and no folder is listed and no file is opened. When anything differs, a stat fails, or the memory is not to be trusted, the walk is done in full (the same walk as today) and the
memory is made again.

Nothing is cached by time: every ask stats everything. The only use of the clock is to refuse to trust a memory when a folder or file was changed within `RACY` seconds before its walk began (a time stamp can be coarse: a change in
the same tick as the walk would not show). Nothing is written to a file. The memory is only used after `enable()` (the board's judging service does it); a hook process of its own never calls it and walks as it always did.
A doubt of any kind (a folder that cannot be listed, a stat that fails, an error) is a full walk. Never raises.

1.9.2 (P3), the rest. Files that rarely change (the guardrail and engine code, the tool packs, the policy layers, the knowledge bases and the company folder, the host's settings) were still looked at for every hook call, every
policy read, every ask and every second of the Enter screen: some 20,000 looks a minute on an open Enter screen, 7,000 or more for a working task. The board's process may now REST them (`rest_on`, only the board's service turns it on):
what a check found stays the answer (`rested`, `rest_gen`) until the next generation, and a generation begins at the start of the board, every REST_S (4 hours), and at once when the harness itself changes one of them (`poke`: an
upgrade, a Settings save, a pack install, `doctor --accept`, a connection save). A process that is not the board's (a hook process of its own, a command) never rests: it looks as it always did. A change by hand takes effect at the
next generation or at a restart of the board. The gate's refusal of an agent's write under `.harness` is not part of this: it is made for every call, as before.
"""

from __future__ import annotations

import copy
import os
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import meter

RACY = 2.0  # seconds: a folder or a file changed this close before a walk began is not trusted to show its next change
Found = Dict[str, Tuple[int, int]]
Sig = Tuple[int, int, int, int, int]  # size, mtime ns, ctime ns, inode, device: what is compared for every path that is watched

_on = False


def enable() -> None:
    """Switch the memory on for this process (the board's service)."""
    global _on
    _on = True


def enabled() -> bool:
    return _on


def signature(path: str) -> Optional[Sig]:
    """The stat of `path`, or None when it is not there. Raises `OSError` for any other fault: the caller does the full walk."""
    try:
        meter.look("rest")  # 1.9.6 (D11): one look
        info = os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    return (info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino, info.st_dev)


class Spec:
    """What is watched. `trees`: folders walked all the way down (a folder in `skip_dirs` is not entered; a file ending in `skip_suffixes` is not listed). `files`: single files (`require_file`: only when it is a file).
    `flats`: `(folder, accepts(name))` pairs: the files of the folder itself. `key(path)` names a file in the answer (it may raise `ValueError`: the file is left out). Paths are `str`."""

    def __init__(self, trees: Tuple[str, ...], files: Tuple[str, ...] = (), flats: Tuple[Tuple[str, Callable[[str], bool]], ...] = (), skip_dirs: frozenset = frozenset(), skip_suffixes: Tuple[str, ...] = (),
                 key: Callable[[str], str] = str, require_file: bool = True) -> None:
        self.trees = trees
        self.files = files
        self.flats = flats
        self.skip_dirs = skip_dirs
        self.skip_suffixes = skip_suffixes
        self.key = key
        self.require_file = require_file


class Tree:
    """The memory of one `Spec`. `files()` answers `({key: (size, mtime ns)}, generation)`: the generation is a number that is the same for as long as the answer is the remembered one (so a caller may keep what it
    computed from it). `None` when it cannot answer: the caller walks as it did before. The answer must not be changed by the caller."""

    def __init__(self, spec: Spec) -> None:
        self.spec = spec
        self.lock = threading.Lock()
        self.found: Found = {}
        self.marks: Dict[str, Optional[Sig]] = {}
        self.trusted = False
        self.generation = 0

    def forget(self) -> None:
        with self.lock:
            self.trusted = False

    def files(self) -> Optional[Tuple[Found, int]]:
        try:
            with self.lock:
                if self.trusted and self._same():
                    return self.found, self.generation
                self._walk()
                return self.found, self.generation
        except Exception:  # noqa: BLE001 - a doubt is the caller's own full walk
            self.trusted = False
            return None

    def _same(self) -> bool:
        try:
            for path, mark in self.marks.items():
                if signature(path) != mark:
                    return False
        except OSError:
            return False
        return True

    def _walk(self) -> None:
        """The full walk, as `os.walk` and `os.scandir` give it, and the memory made from it."""
        spec = self.spec
        began = time.time_ns()
        found: Found = {}
        marks: Dict[str, Optional[Sig]] = {}
        sound = [True]

        def mark(path: str) -> Optional[Sig]:
            try:
                sig = signature(path)
            except OSError:
                sound[0] = False
                return None
            marks[path] = sig
            return sig

        def add(path: str) -> None:
            try:
                name = spec.key(path)
            except ValueError:
                return
            sig = mark(path)  # the stat of the file as the answer has it: a change after the walk differs from it
            if sig is not None:
                found[name] = (sig[0], sig[1])

        def listing(folder: str) -> Optional[List[os.DirEntry]]:
            """The entries of a folder, its stat taken first; None (and no trust in the memory) when it cannot be listed."""
            if mark(folder) is None:
                return None
            try:
                meter.look("rest")
                with os.scandir(folder) as handle:
                    return list(handle)
            except OSError:
                sound[0] = False
                return None

        pending: List[str] = list(spec.trees)
        while pending:
            folder = pending.pop()
            entries = listing(folder)
            if entries is None:
                continue
            for entry in entries:
                try:
                    is_dir = entry.is_dir()
                except OSError:
                    is_dir = False
                if is_dir:
                    try:
                        link = entry.is_symlink()
                    except OSError:
                        link = False
                    if entry.name not in spec.skip_dirs and not link:
                        pending.append(os.path.join(folder, entry.name))
                elif not entry.name.endswith(spec.skip_suffixes):
                    add(os.path.join(folder, entry.name))
        for path in spec.files:
            try:
                present = os.path.isfile(path) if spec.require_file else os.path.lexists(path)
            except OSError:
                present = False
            if present:
                add(path)
            else:
                mark(path)
        for folder, accepts in spec.flats:
            entries = listing(folder)
            if entries is None:
                continue
            for entry in entries:
                try:
                    is_file = entry.is_file()
                except OSError:
                    is_file = False
                if is_file and accepts(entry.name):
                    add(os.path.join(folder, entry.name))
        for path in list(marks):  # a path that was not there is watched through the nearest folder that is
            if marks[path] is None:
                parent = os.path.dirname(path)
                while parent and parent not in marks:
                    if mark(parent) is not None:
                        break
                    nearer = os.path.dirname(parent)
                    if nearer == parent:
                        break
                    parent = nearer
        for path in spec.trees + tuple(folder for folder, _accepts in spec.flats):
            if path not in marks:
                sound[0] = False
        limit = began - int(RACY * 1_000_000_000)
        recent = any(sig is not None and sig[1] >= limit for sig in marks.values())
        self.found = found
        self.marks = marks
        self.generation += 1
        self.trusted = sound[0] and not recent


# --- the rest (1.9.2, P3) --------------------------------------------------------------------------------------------------------------------------------

REST_S = 4 * 3600.0  # seconds between two looks at the files that rarely change
MARKER_EVERY = 5.0  # the most often the marker of another process's `poke` is looked at: one stat
MARKER = ("runtime", "rest-poke")  # under `.harness`: a writer in another process (`harness doctor --accept`, a pack install) replaces it; the board sees the new file at its next look at the marker
PROBLEM_S = 10.0  # an answer that says "something is wrong" is not rested for longer than this: a fix by hand shows soon (a clean answer is the one that rests)
_AREAS = ("/.harness/policies/", "/.harness/toolpacks/")  # a file under one of these, or one of the two files below, is what a write of the harness itself tells the board of
_FILES = ("/.harness/registry.json", "/.harness/runtime/toolpacks.json", "/.harness/.env", "/.harness/runtime/state/identities.json")


class _Rest:
    def __init__(self, root: str, seconds: float, clock: Callable[[], float]) -> None:
        self.root = root
        self.seconds = seconds
        self.clock = clock
        self.gen = 1
        self.began = clock()  # when this generation began
        self.looked = clock()  # when the marker was last looked at
        self.marker = _marker_stamp(root)
        self.memo: Dict[Any, Tuple[int, float, Any]] = {}
        self.lock = threading.Lock()
        self.prefixes: Tuple[str, ...] = tuple(os.path.normcase(os.path.join(root, ".harness", name)) + os.sep for name in ("policies", "toolpacks")) + (os.path.normcase(os.path.join(root, ".harness", "runtime", "toolpacks.json")),)  # not `registry.json`: the Enter screen says "restart" when it holds another version than the board started with, and a person who unzipped an upgrade should be told at the next look
        self.more: List[str] = []  # folders of knowledge bases and of the company's files, added by the code that finds them (`rest_add`)


_rest: Optional[_Rest] = None
_rest_lock = threading.Lock()
counts = {"rested": 0, "worked": 0, "poked": 0, "due": 0, "marker": 0, "file_hit": 0}  # what the rest did; only read by tests and measuring scripts


def _marker_stamp(root: str) -> Optional[Sig]:
    try:
        return signature(os.path.join(root, ".harness", *MARKER))
    except OSError:
        return None


def rest_on(root: Any, seconds: Optional[float] = None, clock: Callable[[], float] = time.monotonic) -> None:
    """The board's process rests what rarely changes (see above). `seconds`: the length of a generation (default REST_S)."""
    global _rest
    with _rest_lock:
        _rest = _Rest(os.fspath(root), float(seconds) if seconds else REST_S, clock)


def rest_off() -> None:
    global _rest
    with _rest_lock:
        _rest = None


def resting() -> bool:
    return _rest is not None


def rest_gen() -> Optional[int]:
    """The number of the generation now, or None when this process does not rest (the caller looks as it always did). It moves when REST_S has passed since the generation began, and when the marker of a `poke` by another
    process is another file than the one seen (one stat, at most every MARKER_EVERY seconds)."""
    rest = _rest
    if rest is None:
        return None
    try:
        now = rest.clock()
        if now - rest.began >= rest.seconds:
            counts["due"] += 1
            _begin(rest, now)
        elif now - rest.looked >= MARKER_EVERY:
            rest.looked = now
            seen = _marker_stamp(rest.root)
            if seen != rest.marker:
                rest.marker = seen
                counts["marker"] += 1
                _begin(rest, now)
        return rest.gen
    except Exception:  # noqa: BLE001 - a doubt is a look
        return None


def _begin(rest: _Rest, now: float) -> None:
    with rest.lock:
        rest.gen += 1
        rest.began = now
        rest.looked = now
        rest.memo.clear()


def rest_add(folder: Any) -> None:
    """A folder (a knowledge base, its company files) whose files are rested too: `rest_path` says yes for what is under it."""
    rest = _rest
    if rest is None:
        return
    mark = os.path.normcase(os.fspath(folder)).rstrip("\\/") + os.sep
    if mark not in rest.more:
        rest.more.append(mark)


def rest_path(path: Any) -> bool:
    """Is `path` one of the files that rest (a policy, a tool pack, a registered knowledge base)? False when this process does not rest."""
    rest = _rest
    if rest is None:
        return False
    where = os.path.normcase(os.fspath(path))
    return where.startswith(rest.prefixes[:2]) or where in rest.prefixes[2:] or where.startswith(tuple(rest.more))


def rested(key: Any, make: Callable[[], Any], clean: Callable[[Any], bool] = lambda value: True, deep: bool = False) -> Any:
    """`make()` once for each generation, under `key`. A process that does not rest: `make()` every time. What `make` raises is raised and kept for no one. `clean(value)` False: the answer is "something is wrong" and it rests only
    PROBLEM_S. `deep`: each caller gets a copy (it may change what it gets). The generation is taken before `make` runs: a `poke` during it keeps the answer from being kept."""
    gen = rest_gen()
    rest = _rest
    if gen is None or rest is None:
        return make()
    hit = rest.memo.get(key)
    if hit is not None and hit[0] == gen and (clean(hit[2]) or rest.clock() - hit[1] < PROBLEM_S):
        counts["rested"] += 1
        return copy.deepcopy(hit[2]) if deep else hit[2]
    value = make()
    counts["worked"] += 1
    if rest_gen() == gen:
        rest.memo[key] = (gen, rest.clock(), value)
    return copy.deepcopy(value) if deep else value


def poke(root: Any = None) -> None:
    """The harness itself changed a file that rests (a pack installed, a Settings save, `doctor --accept`, a connection saved): the next generation begins now, in this process at once and in the board's by the marker."""
    counts["poked"] += 1
    rest = _rest
    base = os.fspath(root) if root is not None else (rest.root if rest is not None else "")
    same = rest is not None and bool(base) and os.path.normcase(base) == os.path.normcase(rest.root)
    if rest is not None and (same or not base):
        _begin(rest, rest.clock())
    if not base:
        return
    try:
        folder = os.path.join(base, ".harness", MARKER[0])
        if not os.path.isdir(folder):
            return
        part = os.path.join(folder, MARKER[1] + ".%d.tmp" % os.getpid())
        with open(part, "w", encoding="utf-8") as handle:
            handle.write("%d %d\n" % (os.getpid(), time.time_ns()))
        os.replace(part, os.path.join(folder, MARKER[1]))  # a new file each time: its inode and time are never the ones before
        if rest is not None and same:
            rest.marker = _marker_stamp(rest.root)  # this process knows already
    except OSError:
        pass


def touched(path: Any) -> None:
    """A file was written (`filecache.forget`, called by every `state.atomic_write`): when it is one of the files that rest, `poke`. Cheap for any other file: one test of the text."""
    try:
        where = os.path.normcase(os.fspath(path)).replace("\\", "/")
        at = where.find("/.harness/")
        if at < 0:
            return
        tail = where[at:]
        if tail.startswith(_AREAS) or tail in _FILES:
            poke(os.fspath(path)[:at])
    except Exception:  # noqa: BLE001 - a note must never stop a write
        pass
