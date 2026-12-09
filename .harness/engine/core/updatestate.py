"""The state file of the self-update (`.harness/runtime/update/state.json`), shared by the check (`updatecheck.py`), the install (`updateapply.py`) and the board. Standard library only. Never raises.

`{"check": {...}, "apply": {...}}`; each part is replaced whole by its writer. The format is in `.harness/contracts/update/README.md`.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Dict

FOLDER = ".harness/runtime/update"
PARTS = ("check", "apply")
_lock = threading.Lock()


def folder(root: Path) -> Path:
    return Path(root) / FOLDER


def path(root: Path) -> Path:
    return folder(root) / "state.json"


def read(root: Path) -> Dict[str, Dict[str, Any]]:
    """Both parts, each a dict (empty when it was never written or the file cannot be read)."""
    try:
        data = json.loads(path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    return {part: data[part] if isinstance(data.get(part), dict) else {} for part in PARTS}


def write(root: Path, part: str, value: Dict[str, Any]) -> bool:
    """Replace one part. False when it could not be written."""
    if part not in PARTS:
        return False
    with _lock:
        data = read(root)
        data[part] = dict(value)
        try:
            folder(root).mkdir(parents=True, exist_ok=True)
            handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=str(folder(root)), delete=False, suffix=".tmp")
            with handle:
                json.dump(data, handle, sort_keys=True)
            os.replace(handle.name, str(path(root)))
            return True
        except (OSError, ValueError):
            return False
