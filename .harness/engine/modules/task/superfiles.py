"""Files the person attached, on their way into a new task (1.9.11).

The super agent's chat keeps what the person attached under `.harness/runtime/super-files/<day>/` (`superbrain.keep_files`, kept FILES_KEEP_DAYS) and gives the agent the paths. A `new`
proposal names the files that belong to the new task (`files`: those paths); a proposal that names none takes every file of the person's words its turn answered. The card shows them, the New task
form takes them by reference (`super_files`: the same paths, never their bytes), and the files of the form itself (attached there by the person) come along the same way.

When the task is made, the board cannot write into it yet: the agent makes it (`task new`). So the board copies the files into a folder of its own runtime (`stash`), and `task new` moves them into
`REF/attached/` of the new task (`take`, through `tasklife.apply_start`). The first message names each file by its path in the task (`chatnew.first_message`): the agent opens a picture with its read
tool and sees it (measured 2026-12-06 on a GitHub-hosted Haiku, the goal's test/SPIKE.md). A copy in the task outlives the super agent's 7 days and a compaction, and a new chat, a worker or a reviewer
reads it in the same place.
"""

from __future__ import annotations

import os
import re
import shutil
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from core import tasks
from core.paths import runtime_dir

FILES_DIR = "super-files"  # in `.harness/runtime/`: the super agent's chat keeps the person's files here (superbrain.FILES_DIR is this name)
STASH_DIR = "newtask"  # in `.harness/runtime/`: the files of a task that does not exist yet (`<name>.files/`), next to tasklife.start_file
ATTACHED = "REF/attached"
MAX_REFS = 10  # the most files of one proposal or one New task (chatsend.MAX_FILES)
MAX_REF = 300  # characters of one path
KEEP = 3600.0  # seconds a stash waits for its task (tasklife.START_KEEP)
PREFIX = re.compile(r"^[0-9a-f]{6}-")  # superbrain.keep_files puts six hex characters before a name: two files of the same name never meet
SAFE = re.compile(r"[^\w. -]")  # letters of any language stay (a Chinese name stays readable); what Windows forbids in a name (<>:"/\\|?* and control characters) goes
RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{n}" for n in range(1, 10)), *(f"LPT{n}" for n in range(1, 10))}  # Windows device names: `con.png` would write to the device


def base(root: Path) -> Path:
    return runtime_dir(root) / FILES_DIR


def name_of(ref: str) -> str:
    """The name the person gave the file, from a kept path (`.../20261206/a1b2c3-screen.png` -> `screen.png`)."""
    last = str(ref).replace("\\", "/").rsplit("/", 1)[-1]
    return PREFIX.sub("", last) or last


def safe_name(name: Any) -> str:
    """A file name that works on every system: the person's name with the characters a file system forbids as `_`, a Windows device name with `_` before it, at most 80 characters, never empty."""
    last = re.split(r"[\\/]", str(name or "").strip())[-1]
    clean = SAFE.sub("_", last)[-80:].strip(" .") or "file"
    return "_" + clean if clean.split(".", 1)[0].upper() in RESERVED else clean


def unique_names(names: Iterable[str]) -> List[str]:
    """Safe names, each once (`screen.png`, `screen-2.png`), without telling case apart (Windows and the Mac do not)."""
    out: List[str] = []
    seen = set()
    for name in names:
        clean = safe_name(name)
        stem, dot, ext = clean.rpartition(".")
        stem, ext = (stem, "." + ext) if dot and stem else (clean, "")
        candidate, n = clean, 2
        while candidate.lower() in seen:
            candidate, n = f"{stem}-{n}{ext}", n + 1
        seen.add(candidate.lower())
        out.append(candidate)
    return out


def refs_of(raw: Any) -> List[str]:
    """The paths a proposal or a request names: strings only, `/` as the separator, each once, at most MAX_REFS. Nothing is checked on disk here (`check`)."""
    if not isinstance(raw, list):
        return []
    out: List[str] = []
    for item in raw:
        if isinstance(item, str) and 0 < len(item.strip()) <= MAX_REF:
            path = item.strip().replace("\\", "/")
            if path not in out:
                out.append(path)
    return out[:MAX_REFS]


def resolve(root: Path, ref: str) -> Tuple[Optional[Path], str]:
    """(the file, "") for a path inside the super agent's files folder that is a file now; else (None, why): `bad` (outside the folder, or not a path of it) or `gone` (deleted: kept 7 days)."""
    if not isinstance(ref, str) or not ref.strip() or len(ref) > MAX_REF or "\x00" in ref:
        return None, "bad"
    try:
        folder = base(root).resolve()
        found = (Path(root) / ref.strip().replace("\\", "/")).resolve()
    except (OSError, ValueError, RuntimeError):
        return None, "bad"
    if folder not in found.parents:
        return None, "bad"
    if not found.is_file():
        return None, "gone"
    return found, ""


def view(root: Path, refs: List[str]) -> List[Dict[str, Any]]:
    """What a card shows of its files: `{path, name, ok, why?}` each, in the order named."""
    out: List[Dict[str, Any]] = []
    for ref in refs[:MAX_REFS]:
        found, why = resolve(root, ref)
        out.append({"path": ref, "name": name_of(ref), "ok": found is not None, **({"why": why} if why else {})})
    return out


def of_turn(extra: str) -> List[str]:
    """The paths `superbrain.ask` named for the agent in a sentence's `extra` (the line that starts with ATTACHED_LINE), in order. Empty when the words had no file."""
    out: List[str] = []
    for line in str(extra or "").splitlines():
        if line.startswith(ATTACHED_LINE):
            for part in line[len(ATTACHED_LINE):].split("; "):
                path = part.rsplit(" (", 1)[0].strip()
                if path and path not in out:
                    out.append(path)
    return out[:MAX_REFS]


ATTACHED_LINE = "The person attached these files (read them from the board's folder): "  # superbrain.ask writes it; `of_turn` reads it back


def stash_folder(root: Path, name: str) -> Path:
    return runtime_dir(root) / STASH_DIR / (str(name).lower() + ".files")


def stash(root: Path, name: str, files: List[Tuple[str, bytes]]) -> None:
    """Keep the files of the task `name` until `task new` makes it: (name in the task, bytes) each, the names already `unique_names`. No files: an earlier try's folder goes. Old folders are cleaned here.
    OSError goes up: the board then makes no chat (a task told of files it does not get would look for them)."""
    parent = runtime_dir(root) / STASH_DIR
    now = time.time()
    try:
        for old in parent.glob("*.files"):
            if old.is_dir() and now - old.stat().st_mtime > KEEP:
                shutil.rmtree(old, ignore_errors=True)
    except OSError:
        pass
    folder = stash_folder(root, name)
    shutil.rmtree(folder, ignore_errors=True)
    if not files:
        return
    folder.mkdir(parents=True, exist_ok=True)
    for filename, data in files:
        (folder / filename).write_bytes(data)


def drop(root: Path, name: str) -> None:
    shutil.rmtree(stash_folder(root, name), ignore_errors=True)


def take(root: Path, task: str, name: str) -> List[str]:
    """Move the stashed files of `name` into `REF/attached/` of the task (a file of the same name there is kept, the new one gets `-2`). Returns the names moved; nothing stashed: []."""
    folder = stash_folder(root, name)
    if not folder.is_dir():
        return []
    target = tasks.task_dir(root, task) / ATTACHED
    target.mkdir(parents=True, exist_ok=True)
    moved: List[str] = []
    for item in sorted(folder.iterdir()):
        if not item.is_file():
            continue
        final = item.name
        if (target / final).exists():
            final = unique_names([entry.name for entry in target.iterdir()] + [final])[-1]
        shutil.move(str(item), str(target / final))
        moved.append(final)
    shutil.rmtree(folder, ignore_errors=True)
    return moved


def task_paths(name: str, names: List[str]) -> List[str]:
    """Where each file will be, from the folder the agent works in: `.workspace/sandbox/tasks/<name>/REF/attached/<file>`."""
    return [f"{tasks.TASKS_DIR}/{name}/{ATTACHED}/{one}" for one in names]


def first_line(name: str, names: List[str]) -> str:
    """The end of a new task's first message: where its files are. Empty without files."""
    if not names:
        return ""
    return "\n\nAttached files (in the task folder; open each with your read tool, pictures too):\n" + "\n".join(f"- {path}" for path in task_paths(name, names))


def read(root: Path, refs: List[str], limit: int) -> List[Tuple[str, bytes]]:
    """The bytes of each kept file named (name as the person gave it, bytes). ValueError: `file-bad` (a path not of the folder or gone), `file-big` (one over `limit`)."""
    out: List[Tuple[str, bytes]] = []
    for ref in refs:
        found, why = resolve(root, ref)
        if found is None:
            raise ValueError("file-gone" if why == "gone" else "file-bad")
        if found.stat().st_size > limit:
            raise ValueError("file-big")
        out.append((name_of(ref), found.read_bytes()))
    return out


def content_type(path: Path) -> str:
    """For `/api/super/file`: a picture's type by its ending; anything else is not served (the page shows only a name for it)."""
    return {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}.get(os.path.splitext(path.name)[1].lower(), "")
