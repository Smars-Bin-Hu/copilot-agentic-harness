"""Write passes: the last check before a tool pack's own program writes (checkpoint 2, 1.9.43).

The gate reads a command line before it runs. When it lets a write or a run of a pack's program through (a write the person approved, a connection opened for the task, a linked item),
it leaves one pass here: the program, its words as the line wrote them, and a time limit. The program (`ado`) takes the pass right before it writes. With no pass it does not write:
the write came from a script, another program or a spelling the gate did not judge as this write, or a model approved it in the gate's place. The program says so, and the agent runs the
write on its own line, where the gate judges it.

File: .harness/runtime/write-passes.json (the runtime folder is a guardrail path). A pass is used once. Standard library only: the program imports this module from its harness copy.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from . import config
from .paths import runtime_dir
from .state import atomic_write, state_lock

FILE = "write-passes.json"
MAX_ENTRIES = 200  # older passes are dropped first; a pass is taken within seconds of being left
DEFAULT_MINUTES = 10  # the same time an approval of a command lives (`approvals.DEFAULT_MINUTES`)
MAX_WORDS = 400  # a longer command keeps no pass: the program then refuses, and the agent splits the write
LOCK_SECONDS = 5.0


class Unreadable(Exception):
    """The passes cannot be read or written: the program does not write (a check that cannot be made does not pass)."""


def path(root: Path) -> Path:
    return runtime_dir(root) / FILE


def _read(root: Path) -> List[Dict[str, Any]]:
    file = path(root)
    if not file.exists():
        return []
    value = config.read_json(file)  # a file that is there and cannot be read raises: the caller decides
    if not isinstance(value, dict) or not isinstance(value.get("passes"), list):
        raise ValueError(f"{file} is not a list of passes")
    return [item for item in value["passes"] if isinstance(item, dict)]


def _alive(item: Dict[str, Any], now: float) -> bool:
    try:
        return not item.get("used") and float(item.get("until", 0)) > now
    except (TypeError, ValueError):
        return False


def leave(root: Path, program: str, words: Sequence[str], how: str, task: str = "", minutes: int = DEFAULT_MINUTES) -> bool:
    """One pass for this write of `program` (its words after the program name, as the gate read them). Never raises: the gate's answer does not depend on it, and a pass that
    could not be left only means the program refuses and the agent is told how to go on. True when it was left."""
    try:
        words = [str(word) for word in words]
        if not program or not words or sum(len(word) for word in words) > MAX_WORDS * 20 or len(words) > MAX_WORDS:
            return False
        now = time.time()
        with state_lock(path(root), LOCK_SECONDS):
            try:
                items = [item for item in _read(root) if _alive(item, now)]
            except Exception:  # noqa: BLE001 - a broken file is replaced by a good one: the passes in it are lost, and each of their writes is refused once
                items = []
            items.append({"program": program, "words": words, "how": how, "task": task, "at": now, "until": now + max(1, int(minutes)) * 60})
            atomic_write(path(root), {"passes": items[-MAX_ENTRIES:]})
        return True
    except Exception:  # noqa: BLE001 - see above
        return False


def take(root: Path, program: str, words: Sequence[str]) -> Optional[Dict[str, Any]]:
    """The pass for exactly this write, used up; None when there is none. Raises Unreadable when the passes cannot be read or the used one cannot be written:
    the program then does not write."""
    words = [str(word) for word in words]
    now = time.time()
    try:
        with state_lock(path(root), LOCK_SECONDS):
            items = _read(root)
            for item in items:
                if _alive(item, now) and item.get("program") == program and item.get("words") == words:
                    item["used"] = now
                    atomic_write(path(root), {"passes": [one for one in items if _alive(one, now) or one is item][-MAX_ENTRIES:]})
                    return item
            return None
    except Exception as error:  # noqa: BLE001 - see the docstring
        raise Unreadable(str(error)) from error
