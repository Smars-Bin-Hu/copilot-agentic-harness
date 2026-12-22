"""Write passes: the last check before a tool pack's own program writes (checkpoint 2, 1.9.43).

The gate reads a command line before it runs. When it lets a write or a run of a pack's program through (a write the person approved, a connection opened for the task, a linked item),
it leaves one pass here: the program, its words as the gate read them (a variable it could not put in stays as written; on a line the person approved it matches any one word), and a time limit. The program (`ado`) takes the pass right before it writes. With no pass it does not write:
the write came from a script, another program or a spelling the gate did not judge as this write, or a model approved it in the gate's place. The program says so, and the agent runs the
write on its own line, where the gate judges it.

File: .harness/runtime/write-passes.json (the runtime folder is a guardrail path). A pass is used once. Standard library only: the program imports this module from its harness copy.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import config
from .paths import runtime_dir
from .state import atomic_write, state_lock

FILE = "write-passes.json"
TAKERS = ("ado",)  # the programs that take a pass before they write: only of these does a pass left unused say that the write was not made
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


def _current(item: Dict[str, Any], now: float) -> bool:
    """Is the pass within its time? Kept in the file that long, used or not (`settle`)."""
    try:
        return float(item.get("until", 0)) > now
    except (TypeError, ValueError):
        return False


def _alive(item: Dict[str, Any], now: float) -> bool:
    return not item.get("used") and _current(item, now)


def leave(root: Path, program: str, words: Sequence[str], how: str, task: str = "", minutes: int = DEFAULT_MINUTES, code: str = "") -> bool:
    """One pass for this write of `program` (its words after the program name, as the gate read them). `code`: the approval of the person that let the line through, "" when a rule or the checker did. Never raises: the gate's answer does not depend on it, and a pass that
    could not be left only means the program refuses and the agent is told how to go on. True when it was left."""
    try:
        words = [str(word) for word in words]
        if not program or not words or sum(len(word) for word in words) > MAX_WORDS * 20 or len(words) > MAX_WORDS:
            return False
        now = time.time()
        with state_lock(path(root), LOCK_SECONDS):
            try:
                items = [item for item in _read(root) if _current(item, now)]
            except Exception:  # noqa: BLE001 - a broken file is replaced by a good one: the passes in it are lost, and each of their writes is refused once
                items = []
            items.append({"program": program, "words": words, "how": how, "task": task, "code": code, "at": now, "until": now + max(1, int(minutes)) * 60})
            atomic_write(path(root), {"passes": items[-MAX_ENTRIES:]})
        return True
    except Exception:  # noqa: BLE001 - see above
        return False


def fits(item: Dict[str, Any], words: List[str]) -> bool:
    """The same number of words, each equal. On a line the person approved (`code`), a held word with `$` or a backtick stands for any one word: the shell filled it in after the gate read the line.
    Not on a line a rule let through: with `link 123 --to $id` the rule of the linked items saw only 123, and the write would reach an item nobody opened."""
    held, code = item.get("words"), item.get("code")
    return isinstance(held, list) and len(held) == len(words) and all(one == word or (code and ("$" in str(one) or "`" in str(one))) for one, word in zip(held, words))


def take(root: Path, program: str, words: Sequence[str]) -> Optional[Dict[str, Any]]:
    """The pass for this write (`fits`; an exactly equal one first), used up; None when there is none. Raises Unreadable when the passes cannot be read or the used one cannot be written:
    the program then does not write."""
    words = [str(word) for word in words]
    now = time.time()
    try:
        with state_lock(path(root), LOCK_SECONDS):
            items = _read(root)
            found = [item for item in items if _alive(item, now) and item.get("program") == program and fits(item, words)]
            if not found:
                return None
            item = min(found, key=lambda one: one.get("words") != words)  # an equal pass before one with a variable; else the oldest
            item["used"] = now
            atomic_write(path(root), {"passes": [one for one in items if _current(one, now)][-MAX_ENTRIES:]})
            return item
    except Exception as error:  # noqa: BLE001 - see the docstring
        raise Unreadable(str(error)) from error


def settle(root: Path, names: Sequence[str]) -> Tuple[List[List[str]], List[List[str]]]:
    """The command of an approval (`names`: its code and its handle; a pass has either) finished. The words of the (unused, used) passes it left for a program that takes them (`TAKERS`); the unused ones go: left for
    their ten minutes, one with a variable would let another write through. Nothing when none, or when the passes cannot be read or written."""
    now = time.time()
    try:
        with state_lock(path(root), LOCK_SECONDS):
            items = _read(root)
            mine = [item for item in items if item.get("code") and item["code"] in names and item.get("program") in TAKERS and _current(item, now)]
            missed = [item for item in mine if not item.get("used")]
            if missed:
                atomic_write(path(root), {"passes": [item for item in items if item not in missed]})
    except Exception:  # noqa: BLE001 - what cannot be read is not said to have failed
        return [], []
    return [item["words"] for item in missed], [item["words"] for item in mine if item.get("used")]
