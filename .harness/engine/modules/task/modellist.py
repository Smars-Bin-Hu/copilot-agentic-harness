"""1.9.6 (step 6, Q10): the host's model list as the board last read it, kept in one small file (`.harness/runtime/host-models.json`) so that a process with no link to the host (the hook that judges a
worker call) can work out the routing's pick for it. The board writes it when it reads the list (and only when the list changed); a reader takes it as it is: None when there is no file or it is broken,
and then nothing is picked.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from core import paths

FILE = "host-models.json"
MAX_BYTES = 256 * 1024


def path_of(root: Path) -> Path:
    return paths.runtime_dir(root) / FILE


def save(root: Path, models: List[Dict[str, Any]]) -> bool:
    """Write the list when it differs from the file. Never raises; True when a file was written."""
    try:
        text = json.dumps({"models": models}, sort_keys=True)
        target = path_of(root)
        try:
            if target.read_text(encoding="utf-8") == text:
                return False
        except OSError:
            pass
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(target)
        return True
    except (OSError, TypeError, ValueError):
        return False


def load(root: Path) -> Optional[List[Dict[str, Any]]]:
    """The list the board last saved, or None. A model without an id is left out; a file that is too large or not a list is no list."""
    try:
        target = path_of(root)
        if target.stat().st_size > MAX_BYTES:
            return None
        found = json.loads(target.read_text(encoding="utf-8")).get("models")
    except (OSError, ValueError, AttributeError):
        return None
    if not isinstance(found, list):
        return None
    return [item for item in found if isinstance(item, dict) and item.get("id")] or None
