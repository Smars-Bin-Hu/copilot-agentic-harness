"""The integrity list of the guardrail files (1.7.38, C13 FR 17a). Standard library only: the hook reads it before it imports any of the engine.

The files that hold the guardrails' code and policy (`.harness/engine/**`, `.harness/bin/**`, `.github/hooks/**`, `.github/extensions/**`, `.harness/toolpacks/**`, `.harness/registry.json`, the shipped files of `.harness/policies/`) are
listed with their size, time and SHA-256 when the person accepts them: at the first start of the board, at the start of the board after an upgrade (another version in `registry.json`), with `harness doctor --accept`, and
when admin mode ends. The list is kept in the person's home, outside the workspace (`~/.copilot-harness/integrity/`), one file for each copy of the harness. The hook asks `problem()` before every call: size and time first,
the hash only of a file whose size or time changed. A file that is not what was accepted, a new file and a missing one are a problem; the hook then refuses commands and writes (hook.py) and says which files.

This stops a slip and plain tampering: a script of the agent that rewrites an engine file. It does not stop a process that runs as the same user and wants to break out: it can change the list as well. `docs/12` says so.
Never raises.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core import procenv, treewatch  # standard library only itself, so this file still needs none of the engine that can be broken

DIRS = (".harness/engine", ".harness/bin", ".github/hooks", ".github/extensions", ".harness/toolpacks")  # walked: every file, but the cache of Python
FILES = (".harness/registry.json",)
POLICIES = ".harness/policies"  # the files of the folder itself, but not the settings the person's tools write (`*.override.json`) and the company's (`*.company.json`)
SKIP_DIRS = frozenset(["__pycache__", ".pytest_cache", ".git"])
SKIP_SUFFIXES = (".pyc", ".pyo", ".lock", ".tmp")
SKIP_POLICY = re.compile(r"\.(?:override|company)\.json$")
SHOWN = 5  # files named in a message
VERSION = 1
_trees: Dict[str, treewatch.Tree] = {}  # the memory of the walk of each root, only in a process that asked for it (`treewatch.enable()`: the board's service); a hook process of its own has none and walks as it always did
_lists: Dict[str, Tuple[Any, Dict[str, Any]]] = {}  # the accepted list as it was read last, with the stat it had
_memo: Dict[str, Tuple[Any, int, List[str]]] = {}  # the last conclusion of `changes`, with the list and the walk it came from
_memory = threading.Lock()


def home_dir() -> Optional[Path]:
    """Where the lists are kept: `HARNESS_INTEGRITY_DIR`, else `~/.copilot-harness/integrity`. None when there is no home to keep them in."""
    custom = procenv.getenv("HARNESS_INTEGRITY_DIR")
    if custom:
        return Path(custom)
    try:
        return procenv.home() / ".copilot-harness" / "integrity"
    except (RuntimeError, KeyError):
        return None


def list_path(root: Path) -> Optional[Path]:
    base = home_dir()
    if base is None:
        return None
    return base / (hashlib.sha256(str(Path(root).resolve()).encode("utf-8")).hexdigest()[:16] + ".json")


def _skip_policy(name: str) -> bool:
    return bool(SKIP_POLICY.search(name)) or not name.endswith(".json")


def walk(root: Path) -> Dict[str, Tuple[int, int]]:
    """`{relative path: (size, mtime in ns)}` of every watched file now. A file that cannot be looked at is left out."""
    root = Path(root)
    found: Dict[str, Tuple[int, int]] = {}

    def add(path: Path) -> None:
        try:
            info = path.stat()
            found[path.relative_to(root).as_posix()] = (info.st_size, info.st_mtime_ns)
        except (OSError, ValueError):
            pass

    for relative in DIRS:
        for folder, names, files in os.walk(root / relative):
            names[:] = [name for name in names if name not in SKIP_DIRS]
            for name in files:
                if not name.endswith(SKIP_SUFFIXES):
                    add(Path(folder) / name)
    for relative in FILES:
        if (root / relative).is_file():
            add(root / relative)
    try:
        for entry in os.scandir(root / POLICIES):
            if entry.is_file() and not _skip_policy(entry.name):
                add(Path(entry.path))
    except OSError:
        pass
    return found


def _tree(root: Path) -> treewatch.Tree:
    root = Path(root)
    with _memory:
        tree = _trees.get(str(root))
        if tree is None:
            def key(path: str) -> str:
                return Path(path).relative_to(root).as_posix()

            spec = treewatch.Spec(trees=tuple(str(root / relative) for relative in DIRS), files=tuple(str(root / relative) for relative in FILES), flats=((str(root / POLICIES), lambda name: not _skip_policy(name)),),
                                  skip_dirs=SKIP_DIRS, skip_suffixes=SKIP_SUFFIXES, key=key)
            tree = _trees[str(root)] = treewatch.Tree(spec)
        return tree


def watched(root: Path) -> Tuple[Dict[str, Tuple[int, int]], int]:
    """`(walk(root), generation)`. In a process with the memory on (`treewatch.enable()`) the folders are not listed again when none of them changed (`core/treewatch.py`); the generation is then a number that stays the same
    for as long as the answer is the remembered one. 0 (and a walk, as always) in every other process and whenever the memory cannot answer."""
    if treewatch.enabled():
        try:
            got = _tree(root).files()
        except Exception:  # noqa: BLE001 - a doubt is a full walk
            got = None
        if got is not None:
            return got
    return walk(root), 0


def _listed(root: Path) -> Tuple[Optional[Dict[str, Any]], Optional[Tuple[str, Any]]]:
    """`(read(root), token)`. With the memory on, the list is not opened again while its stat is the one it was read with; the token names that stat (None: nothing may be built on it)."""
    if not treewatch.enabled():
        return read(root), None
    try:
        path = list_path(root)
        if path is None:
            return None, None
        sig = treewatch.signature(str(path))
    except Exception:  # noqa: BLE001
        return read(root), None
    if sig is None:
        return None, None
    hit = _lists.get(str(path))
    if hit is not None and hit[0] == sig:
        return hit[1], (str(path), sig)
    began = time.time_ns()
    listed = read(root)
    if listed is None or sig[1] >= began - int(treewatch.RACY * 1_000_000_000):
        return listed, None  # a list written this moment may be written again in the same tick of the clock: read it again next time
    _lists[str(path)] = (sig, listed)
    return listed, (str(path), sig)


def _digest(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 16), b""):
            hasher.update(block)
    return hasher.hexdigest()


def _registry_version(root: Path) -> str:
    try:
        return str(json.loads((Path(root) / ".harness" / "registry.json").read_text(encoding="utf-8-sig")).get("version") or "")
    except (OSError, ValueError, AttributeError):
        return ""


def read(root: Path) -> Optional[Dict[str, Any]]:
    """The accepted list of this copy, or None when there is none or it cannot be read."""
    path = list_path(root)
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path is not None else None
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("files"), dict) else None


def accept(root: Path) -> Dict[str, Any]:
    """The person accepts the watched files as they are now: write the list. `{files, path}`; raises `OSError` when it cannot be written (the caller says so)."""
    path = list_path(root)
    if path is None:
        raise OSError("no home folder to keep the list in")
    seen = walk(root)
    files = {}
    for relative, (size, stamp) in seen.items():
        try:
            files[relative] = [size, stamp, _digest(Path(root) / relative)]
        except OSError:
            continue
    data = {"version": VERSION, "root": str(Path(root).resolve()), "harness": _registry_version(root), "at": datetime.now(timezone.utc).isoformat(), "files": files}
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=str(path.parent), delete=False)
    with handle:
        json.dump(data, handle, indent=0, sort_keys=True)
    os.replace(handle.name, str(path))
    treewatch.poke(root)  # 1.9.2 (P3): the board rests its look at these files: it looks again now (`doctor --accept` is another process: the marker tells the board)
    return {"files": len(files), "path": str(path)}


def changes(root: Path, listed: Optional[Dict[str, Any]] = None) -> List[str]:
    """The files that are not as accepted: `<path> (changed | new | gone)`, in path order. Empty when all are, or when there is no list. Size and time first: only a file whose size or time differs is hashed.
    1.9.2 (P3): in the board's process (`treewatch.rest_on`) the answer of the last check stands until the next generation (start, every 4 hours, a write of the harness itself: `accept` pokes); a clean answer rests, a
    problem is looked at again after `treewatch.PROBLEM_S`. A caller that hands over its own list is asking about that list: it is looked at as always."""
    if listed is not None:
        return _changes(root, listed, None)
    return list(treewatch.rested(("integrity.changes", str(root)), lambda: _fresh_changes(root), clean=lambda value: not value))


def _fresh_changes(root: Path) -> List[str]:
    listed, token = _listed(root)
    return _changes(root, listed, token)


def _changes(root: Path, listed: Optional[Dict[str, Any]], token: Optional[Tuple[str, Any]]) -> List[str]:
    if not listed:
        return []
    files = listed.get("files") or {}
    now, generation = watched(root)
    memo = (token, generation) if token is not None and generation else None
    if memo is not None:
        hit = _memo.get(str(root))
        if hit is not None and hit[0] == memo[0] and hit[1] == memo[1]:
            return list(hit[2])  # the same list, the same walk: the same answer (a file whose stat is the same is not hashed again either)
    out: List[str] = []
    for relative in sorted(set(files) | set(now)):
        if relative not in now:
            out.append(f"{relative} (gone)")
        elif relative not in files:
            out.append(f"{relative} (new)")
        else:
            try:
                size, stamp, digest = files[relative]
            except (TypeError, ValueError):
                out.append(f"{relative} (changed)")
                continue
            if now[relative] == (size, stamp):
                continue
            try:
                if _digest(Path(root) / relative) != digest:
                    out.append(f"{relative} (changed)")
            except OSError:
                out.append(f"{relative} (changed)")
    if memo is not None:
        _memo[str(root)] = (memo[0], memo[1], list(out))
    return out


def problem(root: Path) -> str:
    """"" when the watched files are as accepted (or nothing was accepted yet); else the files that are not, `a (changed), b (new)`, at most `SHOWN` and how many more."""
    try:
        found = changes(root)
    except Exception:  # noqa: BLE001 - a check that fails itself says nothing: the hook has its own net for the engine
        return ""
    if not found:
        return ""
    return ", ".join(found[:SHOWN]) + (f" (+{len(found) - SHOWN} more)" if len(found) > SHOWN else "")


def status(root: Path) -> Tuple[str, str]:
    """`(the files that are not as accepted, as problem() words, and why)`: why is `upgrade` when the list was made for another version of the harness than the one in the folder now (a new version was unzipped, and the
    board has not been started since: starting it accepts the new version), `changed` when it is the same version (a file was changed by hand or a repackaged copy was put over it: the person accepts or puts it back). `("", "")` when
    all is as accepted (or nothing was accepted yet)."""
    try:
        return treewatch.rested(("integrity.status", str(root)), lambda: _fresh_status(root), clean=lambda value: not value[0])  # 1.9.2 (P3): see `changes`; an error is not kept (`rested` keeps what `make` gives)
    except Exception:  # noqa: BLE001 - a check that fails itself says nothing
        return "", ""


def _fresh_status(root: Path) -> Tuple[str, str]:
    listed, token = _listed(root)
    found = _changes(root, listed, token)
    if not found:
        return "", ""
    words = ", ".join(found[:SHOWN]) + (f" (+{len(found) - SHOWN} more)" if len(found) > SHOWN else "")
    return words, ("upgrade" if listed and str(listed.get("harness") or "") != _registry_version(root) else "changed")


def write_problem() -> str:
    """"" when the folder of the lists can be written; else the fault in a few words (a home folder that is read only, a path that is no folder). For doctor: a list that cannot be kept is no check at all."""
    base = home_dir()
    if base is None:
        return "there is no home folder"
    try:
        base.mkdir(parents=True, exist_ok=True)
        probe = tempfile.NamedTemporaryFile("w", dir=str(base), delete=True)
        probe.close()
        return ""
    except (OSError, ValueError) as error:
        return " ".join(f"{type(error).__name__}: {error}".split())[:200]


def retire_old_hooks(root: Path) -> None:
    """(hook extension, stage 2) A copy that is upgraded loses the command-hook file of the harness (`core/oldhooks.py`): the extension is the only path now. A file the person changed stays. Says what it did on stderr. Never raises."""
    try:
        import sys
        from core import oldhooks

        removed, kept = oldhooks.retire(root)
        for name in removed:
            print(f"harness: removed the old hook file {oldhooks.FOLDER}/{name} (the Copilot extension answers the hooks now)", file=sys.stderr)
        for name in kept:
            print(f"harness: {oldhooks.FOLDER}/{name} still starts the harness hook and was changed: not removed; remove it yourself (`harness doctor` says so)", file=sys.stderr)
    except Exception:  # noqa: BLE001 - the board must start
        pass


def accept_on_start(root: Path) -> str:
    """For the start of the board (the person's own action): make the list when there is none, or when the harness is another version than the list was made for (an upgrade by the documented steps).
    A list for this version that the files do not match is NOT replaced: that is a change nobody accepted, and `harness doctor` says which files. Returns `made`, `kept` (matches), `changed` (does not), `none` (could not write)."""
    try:
        listed = read(root)
        if listed is None or str(listed.get("harness") or "") != _registry_version(root):
            retire_old_hooks(root)  # before the list is made: it must not list a file that is about to go
            accept(root)
            return "made"
        return "changed" if changes(root, listed) else "kept"
    except Exception:  # noqa: BLE001 - the board must start
        return "none"


# --- admin mode: the person switched it on in this session, so its changes are theirs ------------------------------------------------------------------------

def safe_session_id(session_id: str) -> str:
    """The same name `core/state.py` gives a session's state file."""
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", session_id)
    if safe in {"", ".", ".."}:
        safe = "session-" + hashlib.sha256(session_id.encode()).hexdigest()[:16]
    return safe[:180]


def admin_session(root: Path, surface: str, session_id: str) -> bool:
    """Is admin mode on for this session (and it is no subagent's)? Read from the session state as plain JSON; any doubt says no."""
    try:
        data = json.loads((Path(root) / ".harness" / "runtime" / "state" / surface / f"{safe_session_id(session_id)}.json").read_text(encoding="utf-8"))
        return bool((data.get("admin") or {}).get("on")) and not data.get("parent_session_id")
    except (OSError, ValueError, AttributeError, TypeError):
        return False
