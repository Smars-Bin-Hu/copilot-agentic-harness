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
"""

from __future__ import annotations

import os
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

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
