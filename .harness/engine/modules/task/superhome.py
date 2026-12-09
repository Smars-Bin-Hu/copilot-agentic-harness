"""The home of the super agent: `.workspace/super/` (super agent rework, step 30).

Only data and .md live here, written only by the code of the board. Files are made on first write, never in advance: a new copy has `.gitkeep` only.
Every write of the home takes one lock (`lock`, shared with the journal) and is atomic. A file that cannot be read is that one file being bad, never an error for the caller.

Two zones, by path (`zone`): the free zone is what the agent may edit in a later step (`INSTRUCTIONS.md`, `memory/fact-*.md`, `skills/**/SKILL.md`, `skills/**/template.md`);
everything else is code-owned. The gate refuses an agent's write to the whole folder (`gate.json` `cli_owned_paths`).

`home.json` holds the format. Older than this code: migrated in order, the old files kept in `memory/archive/`. Newer: the home is neither read nor written (`why` is `newer`).
Nothing in the home holds an absolute path, a machine name or a chat id.

Fingerprints: after each write the hash of the file is kept in `.harness/runtime/super-home.json` (agents cannot write there), and the last written version of each free-zone file in
`.harness/runtime/super-home-last/`. `changes` tells what differs now (a person edited it, or a copy brought it); `accept` takes the present state as known. The journal and the archive are not fingerprinted.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, NamedTuple, Optional, Tuple

from core import messages, meter, state
from core.paths import runtime_dir

HOME = ".workspace/super"
FORMAT = 1
FINGERPRINTS = "super-home.json"  # in `.harness/runtime/`
LAST_DIR = "super-home-last"  # in `.harness/runtime/`: the last written version of each free-zone file
SWITCHES: Dict[str, bool] = {  # `settings.json`: the named switches and their defaults
    "stop_summary": False,  # staff mode: the super agent reads what waits for the person and hands over a draft (it costs Credits). The name is the first thing it did
    "staff_stopped": True, "staff_req": True, "staff_plan": True, "staff_promote": True, "staff_accept": True,  # what it reads in staff mode, one switch for each kind of wait
    "staff_confirm": False,  # a held command: a turn for each, while the agent waits. Off until the person wants it
}
STAFF = ("stopped", "req", "plan", "promote", "accept", "confirm")
TEMPLATE_DIR = ".harness/contracts/templates/super"
NOT_FINGERPRINTED = ("journal/", "memory/archive/")  # appended or archived by code; not acted on
BIG_FILE = 1024 * 1024  # a file over this is fingerprinted by its size only
ACTS = ("memory/names.json",)  # what changes what the board does (the other is `skills/**/steps.json`): not trusted when changed outside

# Bytes a file may hold. A file over its limit is bad when read and refused when written.
KB = 1024
LIMITS: Tuple[Tuple[str, int], ...] = (
    ("home.json", 1 * KB), ("settings.json", 4 * KB), ("README.md", 16 * KB), ("INSTRUCTIONS.md", 16 * KB), ("MEMORY.md", 16 * KB),
    ("memory/fact-*.md", 2 * KB), ("memory/names.json", 64 * KB), ("memory/archive/*", 64 * KB),
    ("skills/*/SKILL.md", 8 * KB), ("skills/*/template.md", 8 * KB), ("skills/*/steps.json", 16 * KB),
    ("loops.json", 64 * KB), ("orders.md", 32 * KB),
)
DEFAULT_LIMIT = 64 * KB

# format n -> (the files it rewrites, the function that rewrites them: it gets the home folder). There is only format 1 now.
MIGRATIONS: Dict[int, Tuple[Tuple[str, ...], Callable[[Path], None]]] = {}


class Outcome(NamedTuple):
    ok: bool
    why: str = ""  # a code: newer, bad, migrate, busy, big, outside, link, failed


class Read(NamedTuple):
    value: Any
    problem: str = ""  # "" when read; else missing, newer, bad, big, outside, link


def now() -> datetime:
    return datetime.now().astimezone()


def local_day(moment: Optional[datetime] = None) -> str:
    return (moment or now()).astimezone().strftime("%Y-%m-%d")


def home_dir(root: Path) -> Path:
    return root / HOME


# --- paths and zones ------------------------------------------------------------------------------

def clean(rel: Any) -> Optional[str]:
    """A home-relative path as `a/b`, or None when it is not one: empty, absolute, a drive, `..`, an empty part, NUL."""
    if not isinstance(rel, str):
        return None
    flat = rel.replace("\\", "/")
    if not flat or flat.startswith("/") or "\0" in flat or re.match(r"^[A-Za-z]:", flat):
        return None
    parts = flat.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None
    return "/".join(parts)


def _like(name: str, pattern: str) -> bool:
    """`*` matches any run of characters, case as written."""
    return re.fullmatch(".*".join(re.escape(part) for part in pattern.split("*")), name, re.S) is not None


def zone(rel: Any) -> str:
    """`free` (the agent may edit it), `code` (code writes it) or `outside` (not a path inside the home). Names are matched in their exact case: a name that differs in case is code-owned."""
    path = clean(rel)
    if path is None:
        return "outside"
    parts = path.split("/")
    if path == "INSTRUCTIONS.md":
        return "free"
    if len(parts) == 2 and parts[0] == "memory" and _like(parts[1], "fact-*.md"):
        return "free"
    if len(parts) >= 3 and parts[0] == "skills" and parts[-1] in ("SKILL.md", "template.md"):
        return "free"
    return "code"


def acts(rel: str) -> bool:
    """A file the board acts on (the names, the steps of a way of working). Compared without case: on a computer that ignores case, `Names.JSON` is the same file."""
    parts = rel.casefold().split("/")
    return rel.casefold() in ACTS or (len(parts) >= 3 and parts[0] == "skills" and parts[-1] == "steps.json")


def limit_of(rel: str) -> int:
    for pattern, size in LIMITS:
        if _like(rel, pattern):
            return size
    return DEFAULT_LIMIT


def path(root: Path, rel: Any) -> Optional[Path]:
    """The file for a home-relative path, or None when it is outside the home or goes through a link."""
    name = clean(rel)
    if name is None:
        return None
    base = home_dir(root)
    meter.look("super", force=True)  # 1.9.6 (D11): one look for each link check below
    if base.is_symlink():
        return None
    found = base
    for part in name.split("/"):
        found = found / part
        meter.look("super", force=True)
        if found.is_symlink():
            return None
    return found


def _refusal(root: Path, rel: Any) -> str:
    return "outside" if clean(rel) is None else ("link" if path(root, rel) is None else "")


# --- the lock -------------------------------------------------------------------------------------

_THREADS = threading.RLock()  # the threads of this process, one at a time; also what makes `lock` reentrant
_DEPTH = threading.local()


@contextmanager
def lock(root: Path) -> Iterator[None]:
    """One writer at a time for the whole home, across threads and processes. Reentrant. TimeoutError when it cannot be had."""
    with _THREADS:
        if getattr(_DEPTH, "n", 0):
            _DEPTH.n += 1
            try:
                yield
            finally:
                _DEPTH.n -= 1
            return
        with state.state_lock(home_dir(root) / "home.json"):
            _DEPTH.n = 1
            try:
                yield
            finally:
                _DEPTH.n = 0


# --- home.json and the format ---------------------------------------------------------------------

def _read_bytes(target: Path, limit: int) -> Tuple[Optional[bytes], str]:
    meter.look("super", force=True)
    try:
        with open(str(target), "rb") as handle:
            data = handle.read(limit + 1)
    except FileNotFoundError:
        return None, "missing"
    except (OSError, ValueError):
        return None, "bad"
    return (None, "big") if len(data) > limit else (data, "")


def status(root: Path) -> Dict[str, Any]:
    """`state`: `none` (no `home.json` yet), `ok`, `old` (to migrate), `newer` (this code does not know it), `bad` (cannot be read). Never raises."""
    data, problem = _read_bytes(home_dir(root) / "home.json", limit_of("home.json"))
    if problem == "missing":
        return {"state": "none", "format": None, "born": "", "made_by": ""}
    try:
        info = json.loads((data or b"").decode("utf-8-sig")) if not problem else None
    except (ValueError, UnicodeDecodeError):
        info = None
    found = info.get("format") if isinstance(info, dict) else None
    if not isinstance(found, int) or isinstance(found, bool) or found < 1:
        return {"state": "bad", "format": None, "born": "", "made_by": ""}
    shown = "newer" if found > FORMAT else ("old" if found < FORMAT else "ok")
    return {"state": shown, "format": found, "born": str(info.get("born") or ""), "made_by": str(info.get("made_by") or "")}


def _version(root: Path) -> str:
    try:
        from core.registry import harness_version

        return harness_version(root)
    except Exception:  # noqa: BLE001 - the home is made without it
        return ""


def _template(root: Path) -> str:
    for language in (messages.language(root), "en"):
        try:
            return (root / TEMPLATE_DIR / language / "home" / "README.md").read_text(encoding="utf-8")
        except (OSError, ValueError):
            continue
    return ""


def gate(root: Path) -> Outcome:
    """May the home be read or written? Migrates an older format first. Not ok: `newer`, `bad`, `migrate`, `busy`."""
    info = status(root)
    if info["state"] == "newer":
        return Outcome(False, "newer")
    if info["state"] == "bad":
        return Outcome(False, "bad")
    if info["state"] == "old":
        try:
            with lock(root):
                return _migrate(root, status(root))
        except TimeoutError:
            return Outcome(False, "busy")
    return Outcome(True)


def _migrate(root: Path, info: Dict[str, Any]) -> Outcome:
    found = info["format"]
    base = home_dir(root)
    if info["state"] != "old":  # another process migrated it meanwhile
        return Outcome(True) if info["state"] in ("ok", "none") else Outcome(False, info["state"])
    while found < FORMAT:
        step = MIGRATIONS.get(found)
        if step is None:
            return Outcome(False, "migrate")
        files, function = step
        try:
            for rel in files:
                source = base / rel
                if source.is_file():
                    archive = base / "memory" / "archive" / f"format-{found}-{rel.replace('/', '__')}"
                    archive.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(str(source), str(archive))
            function(base)
            found += 1
            _write_home_json(root, {"format": found, "born": info["born"], "made_by": info["made_by"]})
            for rel in files:
                if (base / rel).is_file():
                    _record(root, rel)
        except (OSError, ValueError, TypeError, KeyError):
            return Outcome(False, "migrate")
    return Outcome(True)


def _write_home_json(root: Path, value: Dict[str, Any]) -> None:
    put(home_dir(root) / "home.json", (json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8"))
    _record(root, "home.json")


def prepare(root: Path) -> Outcome:
    """Call inside `lock`, before a write: the gate, and on the first write `home.json` and `README.md`. Anything already there is kept."""
    opened = gate(root)
    if not opened.ok:
        return opened
    if home_dir(root).is_symlink():
        return Outcome(False, "link")
    _baseline(root)  # a home that was copied in, with no record kept here: its files are taken as they are
    if status(root)["state"] == "none":
        _write_home_json(root, {"format": FORMAT, "born": local_day(), "made_by": _version(root)})
    readme = home_dir(root) / "README.md"
    if not readme.exists() and not readme.is_symlink():
        text = _template(root)
        if text:
            put(readme, text.encode("utf-8"))
            _record(root, "README.md")
    return Outcome(True)


# --- writing --------------------------------------------------------------------------------------

def put(target: Path, data: bytes) -> None:
    """Atomic: a reader sees the old file or the new one."""
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=str(target.parent), prefix=".tmp-")
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
        state.replace_retrying(temporary, str(target))
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def write_bytes(root: Path, rel: str, data: bytes) -> Outcome:
    name = clean(rel)
    refused = _refusal(root, rel)
    if refused:
        return Outcome(False, refused)
    if len(data) > limit_of(name or ""):
        return Outcome(False, "big")
    try:
        with lock(root):
            opened = prepare(root)
            if not opened.ok:
                return opened
            target = path(root, rel)
            if target is None or target.is_dir():
                return Outcome(False, "link" if target is None else "failed")
            put(target, data)
            _record(root, str(name), data)
    except TimeoutError:
        return Outcome(False, "busy")
    except (OSError, ValueError):
        return Outcome(False, "failed")
    return Outcome(True)


def write_text(root: Path, rel: str, text: str) -> Outcome:
    return write_bytes(root, rel, text.encode("utf-8"))


def write_json(root: Path, rel: str, value: Any) -> Outcome:
    return write_text(root, rel, json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def delete(root: Path, rel: str) -> Outcome:
    """Remove a file. The last written version of a free-zone file stays in `runtime/`, so that it can be put back."""
    refused = _refusal(root, rel)
    if refused:
        return Outcome(False, refused)
    try:
        with lock(root):
            opened = gate(root)
            if not opened.ok:
                return opened
            target = path(root, rel)
            if target is None:
                return Outcome(False, "link")
            try:
                target.unlink()
            except FileNotFoundError:
                pass
            _forget(root, str(clean(rel)))
    except TimeoutError:
        return Outcome(False, "busy")
    except (OSError, ValueError):
        return Outcome(False, "failed")
    return Outcome(True)


# --- reading --------------------------------------------------------------------------------------

def read_text(root: Path, rel: str) -> Read:
    """`Read(text, problem)`. A file that cannot be read gives `Read(None, problem)`; nothing is raised."""
    refused = _refusal(root, rel)
    if refused:
        return Read(None, refused)
    opened = gate(root)
    if not opened.ok:
        return Read(None, opened.why)
    target = path(root, rel)
    data, problem = _read_bytes(target, limit_of(str(clean(rel)))) if target is not None else (None, "link")
    if problem:
        return Read(None, problem)
    try:
        return Read((data or b"").decode("utf-8"), "")
    except UnicodeDecodeError:
        return Read(None, "bad")


def read_json(root: Path, rel: str) -> Read:
    found = read_text(root, rel)
    if found.problem:
        return found
    try:
        return Read(json.loads(found.value), "")
    except (ValueError, RecursionError):
        return Read(None, "bad")


# --- settings -------------------------------------------------------------------------------------

def settings(root: Path) -> Dict[str, bool]:
    """Every switch with its value; a switch the file lacks, or holds wrongly, has its default."""
    found = read_json(root, "settings.json").value
    given = found if isinstance(found, dict) else {}
    return {name: (given[name] if isinstance(given.get(name), bool) else default) for name, default in SWITCHES.items()}


def setting(root: Path, name: str) -> bool:
    return settings(root).get(name, False)


def staff(root: Path, kind: str) -> bool:
    """Does the super agent read this kind of wait for the person: staff mode is on, and so is the switch of the kind."""
    found = settings(root)
    return kind in STAFF and found.get("stop_summary", False) and found.get("staff_" + kind, False)


def set_setting(root: Path, name: str, value: Any) -> Outcome:
    if name not in SWITCHES or not isinstance(value, bool):
        return Outcome(False, "outside")
    try:
        with lock(root):
            return write_json(root, "settings.json", {**settings(root), name: value})
    except TimeoutError:
        return Outcome(False, "busy")


# --- fingerprints ---------------------------------------------------------------------------------

def _digest(target: Path, data: Optional[bytes] = None) -> str:
    try:
        if data is None:
            if target.is_symlink():
                return "link"
            size = target.stat().st_size
            if size > BIG_FILE:
                return f"big:{size}"
            data = target.read_bytes()
        return hashlib.sha256(data).hexdigest()
    except OSError:
        return "unreadable"


def _kept(rel: str) -> bool:
    return not rel.startswith(NOT_FINGERPRINTED) and not rel.endswith(".gitkeep") and not rel.rsplit("/", 1)[-1].startswith(".tmp-")


def _scan(root: Path) -> Dict[str, str]:
    """Every file of the home that is fingerprinted, with its hash. Links are not followed."""
    base = home_dir(root)
    found: Dict[str, str] = {}
    stack = [""]
    while stack:
        folder = stack.pop()
        try:
            entries = list(os.scandir(str(base / folder) if folder else str(base)))
        except OSError:
            continue
        for entry in entries:
            rel = f"{folder}/{entry.name}" if folder else entry.name
            if entry.is_dir(follow_symlinks=False):
                if not (rel + "/").startswith(NOT_FINGERPRINTED):
                    stack.append(rel)
            elif _kept(rel):
                found[rel] = _digest(Path(entry.path))
    return found


def _fingerprint_path(root: Path) -> Path:
    return runtime_dir(root) / FINGERPRINTS


def _load(root: Path) -> Optional[Dict[str, Any]]:
    """The record, or None when there is none or it cannot be read (the home is then taken as it is, as when it was copied in)."""
    data, problem = _read_bytes(_fingerprint_path(root), 4 * 1024 * 1024)
    if problem:
        return None
    try:
        found = json.loads((data or b"").decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError, RecursionError):
        return None
    return found if isinstance(found, dict) and isinstance(found.get("files"), dict) else None


def _save(root: Path, record: Dict[str, Any]) -> None:
    state.atomic_write(_fingerprint_path(root), record)


def _keep_last(root: Path, rel: str, data: Optional[bytes]) -> None:
    if zone(rel) != "free" or data is None:
        return
    put(runtime_dir(root) / LAST_DIR / rel, data)


def _record(root: Path, rel: str, data: Optional[bytes] = None) -> None:
    """After a write: the file's hash, and for a free-zone file its content. Inside `lock`."""
    record = _load(root)
    if record is None:
        record = {"format": 1, "adopted": False, "files": {}}
    if data is None:
        data, problem = _read_bytes(home_dir(root) / rel, limit_of(rel))
        data = data if not problem else None
    if _kept(rel):
        record["files"][rel] = _digest(home_dir(root) / rel, data)
        _save(root, record)
        _keep_last(root, rel, data)


def _forget(root: Path, rel: str) -> None:
    record = _load(root)
    if record is not None and rel in record["files"]:
        del record["files"][rel]
        _save(root, record)


def _baseline(root: Path) -> None:
    """No record, a home with files: take them all as they are, and say so at the next `changes`. No files: nothing to take."""
    if _load(root) is not None:
        return
    found = _scan(root)
    _save(root, {"format": 1, "adopted": bool(found), "files": found})
    for rel in found:
        data, problem = _read_bytes(home_dir(root) / rel, limit_of(rel))
        _keep_last(root, rel, None if problem else data)


def changes(root: Path) -> Dict[str, Any]:
    """What differs from the record, to call before a turn. `adopted`: there was no record (the home came from elsewhere); the files are then taken as they are.
    `items`: `{path, kind, what, old}`: `kind` is `free` (the free zone), `acts` (`memory/names.json`, `skills/**/steps.json`: what the board acts on) or `other`;
    `what` is `changed`, `new` or `gone`; `old` is the last written text of a free-zone file (None for a new one or when none was kept). Reads only; `accept` takes the state as known."""
    info = status(root)
    if info["state"] in ("newer", "bad"):
        return {"adopted": False, "items": [], "blocked": "newer" if info["state"] == "newer" else "bad"}
    if info["state"] == "none" and not _scan(root):
        return {"adopted": False, "items": []}
    record = _load(root)
    if record is None:
        return {"adopted": True, "items": []}
    known: Dict[str, str] = {str(key): str(value) for key, value in record["files"].items()}
    now_files = _scan(root)
    items: List[Dict[str, Any]] = []
    for rel in sorted(set(known) | set(now_files)):
        if known.get(rel) == now_files.get(rel):
            continue
        what = "new" if rel not in known else ("gone" if rel not in now_files else "changed")
        kind = "acts" if acts(rel) else ("free" if zone(rel) == "free" else "other")
        old = None
        if kind == "free" and what != "new":
            last, problem = _read_bytes(runtime_dir(root) / LAST_DIR / rel, limit_of(rel))
            old = last.decode("utf-8", "replace") if last is not None and not problem else None
        items.append({"path": rel, "kind": kind, "what": what, "old": old})
    return {"adopted": bool(record.get("adopted")), "items": items}


def last_written(root: Path, rel: str) -> Optional[str]:
    """The last version the code wrote of a free-zone file, to put back with `write_text`."""
    if zone(rel) != "free":
        return None
    data, problem = _read_bytes(runtime_dir(root) / LAST_DIR / str(clean(rel)), limit_of(str(clean(rel))))
    return data.decode("utf-8", "replace") if data is not None and not problem else None


def accept(root: Path) -> Outcome:
    """Take the files as they are now as known: the person was told. Clears `adopted`."""
    try:
        with lock(root):
            found = _scan(root)
            _save(root, {"format": 1, "adopted": False, "files": found})
            for rel in found:
                data, problem = _read_bytes(home_dir(root) / rel, limit_of(rel))
                _keep_last(root, rel, None if problem else data)
    except TimeoutError:
        return Outcome(False, "busy")
    except (OSError, ValueError):
        return Outcome(False, "failed")
    return Outcome(True)
