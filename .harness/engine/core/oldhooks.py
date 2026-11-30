"""The command-hook file that harness versions before the extension shipped (`.github/hooks/harness.json`). Stage 2 of the hook extension: the Copilot extension is the only path, so a copy that still has the file
loses it, and `harness doctor` says when one is still there. Standard library only (integrity.py, which the hook loads first, calls `retire`). Never raises.

Only a file that is the harness's own is removed: every hook entry in it starts a file of `.harness/engine/` and has no other key than the ones an entry of the harness ever had. A file the person changed (another
command, a key of their own) stays, and doctor warns about it: it still starts the launcher, which is the slow path.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, List, Tuple

FOLDER = ".github/hooks"
ENGINE = ".harness/engine/"
KEYS = frozenset(("type", "exec", "args", "cwd", "timeout", "timeoutSec", "matcher", "command", "windows", "linux", "osx", "bash", "powershell", "env"))  # every key an entry of the harness had in any version
COMMAND_KEYS = ("exec", "args", "command", "windows", "linux", "osx", "bash", "powershell")


def entries(data: Any) -> List[Any]:
    """Every entry of every event of a hook configuration, whatever the shape: [] when it has no `hooks` object."""
    hooks = data.get("hooks") if isinstance(data, dict) else None
    out: List[Any] = []
    for value in hooks.values() if isinstance(hooks, dict) else []:
        out.extend(value if isinstance(value, list) else [value])
    return out


def starts_harness(entry: Any) -> bool:
    """The entry runs a file of the harness engine."""
    return isinstance(entry, dict) and any(ENGINE in json.dumps(entry.get(key)) for key in COMMAND_KEYS if key in entry)


def is_ours(data: Any) -> bool:
    """Every entry is the harness's own, and there is at least one."""
    found = entries(data)
    return bool(found) and all(starts_harness(entry) and set(entry) <= KEYS for entry in found)


def read(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def found(root: Path) -> Tuple[List[str], List[str]]:
    """`(ours, changed)`: the configuration files of `.github/hooks/` that start the harness engine, those that are the harness's own and those the person changed. A file that cannot be read is left out."""
    ours: List[str] = []
    changed: List[str] = []
    folder = root / FOLDER
    try:
        paths = sorted(folder.glob("*.json")) if folder.is_dir() else []
    except OSError:
        paths = []
    for path in paths:
        data = read(path)
        if data is None or not any(starts_harness(entry) for entry in entries(data)):
            continue
        (ours if is_ours(data) else changed).append(path.name)
    return ours, changed


def retire(root: Path) -> Tuple[List[str], List[str]]:
    """Remove the harness's own command-hook files. `(removed, kept)`: the names removed, and the names that start the harness but are not its own (not touched, or could not be removed)."""
    ours, kept = found(root)
    removed: List[str] = []
    for name in ours:
        try:
            (root / FOLDER / name).unlink()
            removed.append(name)
        except OSError:
            kept.append(name)
    try:
        (root / FOLDER).rmdir()  # only when empty
    except OSError:
        pass
    return removed, sorted(kept)
