"""What the tasks' chats said, for the super agent (1.9.20): when the person's words name a task, code puts the text of that task's last turn into the turn's message, so the agent reads it without a tool.

  source   the link's cache of each chat (`superroute.chat_state`): no call to the host, no read of `says`. The whole text of the turn (`superroute.text_of`), not only its final message.
  which    the newest ended turn that has text. While a turn runs: the text of that turn so far, marked as not ended, and nothing when it has none yet (never the turn before: its words are old, 1.8.47).
           A task with no chat the link knows gets no block (its brief says `chat: none`).
  cut      the end of the text, `TAIL` characters for a task; the head is left out and the block says how many characters and where the whole text is. Over `TOTAL` characters in all, every task is
           shortened by the same share: no task is dropped.
  once     a turn's text goes into one super chat once (`key_of`: the turn id; a running turn also its length). Named again with no change, the block is one line.
  let go   a chat the board let go after its idle minutes: the text of the cache the link kept of it (`rested`). A board that started since holds no text of an idle chat: the text of the task's file, with the
           time it was kept.
  memory   the link keeps the last `ahp.PARTS_KEEP` parts of a turn. When earlier parts fell out, the block says so; no session file is read for them.
  file     `keep(brain)`: each time a task's turn ended, its whole text (as memory holds it) is written to `.harness/runtime/super-chats/<task>.md`, one file a task, written over. The agent opens it with
           its read tool when the cut text does not answer.
  words    `MANY`: the line that allows `MANY_WORDS` words for each task when the words name more than one.
"""

from __future__ import annotations

import hashlib
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.paths import runtime_dir

from . import superroute, superstops

TAIL = 3000  # characters of one task's turn that go into the message: its end
TOTAL = 40000  # characters of all tasks' text in one message; over it every task is shortened by the same share
FLOOR = 200  # a shortened task keeps at least this much
DIR = "super-chats"  # in `.harness/runtime/`
MANY_WORDS = 40
MANY = f"The person names more than one task: answer in at most {MANY_WORDS} words for each task named (this takes the place of the 100 words for this answer)."
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]")


def safe(name: str) -> str:
    """The file name of a task: its name; a name with other characters than letters, digits, `.`, `_`, `-` has them replaced and gets a short hash of the name, so two names never share a file."""
    plain = _UNSAFE.sub("_", name)
    return plain if plain == name else plain + "-" + hashlib.sha1(name.encode("utf-8", "replace")).hexdigest()[:8]


def file_of(root: Path, name: str) -> Path:
    return runtime_dir(Path(root)) / DIR / (safe(name) + ".md")


def shown_path(name: str) -> str:
    """The path of a task's file as the agent reads it (from the repository root)."""
    return f".harness/runtime/{DIR}/" + safe(name) + ".md"


def pick(snapshot: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The turn whose text is given: `{turn, text, running, dropped}`, or None (no chat, or no text). See the head."""
    if not snapshot:
        return None
    active = snapshot.get("activeTurn")
    if active:
        text = superroute.text_of(active)
        return {"turn": str(active.get("id") or ""), "text": text, "running": True, "dropped": int(active.get("dropped") or 0)} if text else None
    for turn in reversed(snapshot.get("turns") or []):
        text = superroute.text_of(turn)
        if text:
            return {"turn": str(turn.get("id") or ""), "text": text, "running": False, "dropped": int(turn.get("dropped") or 0)}
    return None


def rested_state(link: Any, task: str) -> Optional[Dict[str, Any]]:
    """The chat of a task the board let go after its idle minutes (chat-reclaim): the link keeps its cache as it was (`rested`). None when it has none."""
    try:
        with link.lock:
            binding = link.bound.get(task) if link.ready else None
            held = link.rested.get(binding["chat"]) if binding else None
            state = held.get("state") if held else None
            return {"turns": [dict(turn) for turn in state.get("turns") or [] if isinstance(turn, dict)], "activeTurn": None} if isinstance(state, dict) else None
    except (AttributeError, TypeError, KeyError):
        return None


def from_file(link: Any, name: str, task: str) -> Optional[Dict[str, Any]]:
    """A task that has a chat the link holds no text of (a board that started since: the chat is not read until it is used): the text of the file the board kept of its last ended turn, with the time it was kept.
    Its key is the file's time, so the text goes into a chat once. None when the task has no chat, or no file."""
    try:
        with link.lock:
            if not link.ready or not link.bound.get(task):
                return None
        path = file_of(Path(link.root), name)
        body = path.read_text(encoding="utf-8").split("\n\n", 1)
        stamp = path.stat().st_mtime
    except (AttributeError, TypeError, KeyError, OSError, ValueError):
        return None
    if len(body) < 2 or not body[1].strip():
        return None
    return {"turn": f"file:{int(stamp)}", "text": body[1].strip(), "running": False, "dropped": 0, "kept": time.strftime("%Y-%m-%d %H:%M", time.localtime(stamp))}


def key_of(found: Dict[str, Any]) -> str:
    """What says "this text was given": the turn's id; for a turn that runs also how long its text is (it grows)."""
    return f"{found['turn']}:{len(found['text'])}" if found["running"] else found["turn"]


def limits(sizes: List[int]) -> List[int]:
    """How many characters each task gets: `TAIL` at most, and when the sum is over `TOTAL`, the same share of each (at least `FLOOR`)."""
    wanted = [min(size, TAIL) for size in sizes]
    total = sum(wanted)
    if total <= TOTAL:
        return wanted
    return [max(min(size, FLOOR), size * TOTAL // total) for size in wanted]


def one(name: str, found: Dict[str, Any], limit: int) -> str:
    """The block of one task."""
    text = found["text"]
    cut = len(text) - limit
    notes = []
    if cut > 0:
        notes.append(f"the first {cut} characters are left out")
    if found["dropped"]:
        notes.append(f"{found['dropped']} earlier parts of this turn are no longer in memory and are in no file")
    if not found["running"]:
        notes.append(f"whole text: {shown_path(name)}")
    head = f"Chat of {name}, the turn that runs now (NOT ended yet; its text so far):" if found["running"] else f"Chat of {name}, its last turn (ended):"
    if found.get("kept"):
        head = f"Chat of {name}, its last turn as the board kept it at {found['kept']} (the chat is not read now; a turn since then would not be here):"
    # between the marks every text of a task gets: with no end to it, the person's words that come next were read as the task's, and a line of the task could pass for the person's
    return head + ("\n(" + "; ".join(notes) + ")" if notes else "") + f"\n<<<\n{superstops.fenced(text[-limit:] if cut > 0 else text)}\n>>>"


def blocks(link: Any, tasks: List[Tuple[str, str]], seen: Dict[str, str]) -> Tuple[str, Dict[str, str]]:
    """The text for the tasks named (`(name, path)`, in the order named) and what it gives: `{name: key}`. `seen`: what this super chat was given before, `{name: key}`."""
    found: List[Tuple[str, Dict[str, Any]]] = []
    for name, path in tasks:
        state = superroute.chat_state(link, path)
        # the link holds the chat: what it says counts, and a turn that runs with no text gets nothing (never the turn before). Only a chat the link holds no text of falls back
        picked = pick(state) if state is not None else pick(rested_state(link, path)) or from_file(link, name, path)
        if picked is not None and picked["turn"]:
            found.append((name, picked))
    fresh = [(name, picked) for name, picked in found if seen.get(name) != key_of(picked)]
    room = dict(zip([name for name, _ in fresh], limits([len(picked["text"]) for _, picked in fresh])))
    parts = []
    for name, picked in found:
        if name in room:
            parts.append(one(name, picked, room[name]))
        else:
            parts.append(f"Chat of {name}: its last turn was given to you earlier in this chat; nothing new since.")
    return "\n\n".join(parts), {name: key_of(picked) for name, picked in found}


def seen_of(rec: Dict[str, Any]) -> Dict[str, str]:
    """What the chat of `rec` was given: the `chats` of its exchanges, the newest key of each task."""
    out: Dict[str, str] = {}
    for item in rec.get("exchanges") or []:
        if isinstance(item, dict) and item.get("chat") == rec.get("chat") and isinstance(item.get("chats"), dict):
            out.update({str(name): str(key) for name, key in item["chats"].items()})
    return out


# --- the whole text, in a file ----------------------------------------------------------------------------------------

def last_ended(link: Any) -> Dict[str, Dict[str, Any]]:
    """`{task path: last ended turn}` of every chat the link holds, a shallow copy taken under its lock (an ended turn does not change any more)."""
    out: Dict[str, Dict[str, Any]] = {}
    try:
        with link.lock:
            if not link.ready:
                return out
            for task, binding in link.bound.items():
                held = link.chats.get(binding["chat"]) if isinstance(binding, dict) else None
                state = held.get("state") if isinstance(held, dict) else None
                turns = state.get("turns") if isinstance(state, dict) else None
                if turns and isinstance(turns[-1], dict):
                    out[str(task)] = dict(turns[-1])
    except (AttributeError, TypeError, KeyError):
        return {}
    return out


def write(root: Path, name: str, turn: Dict[str, Any]) -> bool:
    """Write the whole text of an ended turn to the task's file (written over; a temporary file first). False when it has no text or cannot be written."""
    text = superroute.text_of(turn)
    if not text:
        return False
    dropped = int(turn.get("dropped") or 0)
    head = f"Task {name}: the whole text of its last turn ({turn.get('state') or 'complete'}), written by the board." + (f" {dropped} earlier parts of the turn were not in memory any more and are missing here." if dropped else "")
    path = file_of(root, name)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
        temp.write_text(head + "\n\n" + text + "\n", encoding="utf-8")
        os.replace(temp, path)
        return True
    except OSError:
        return False


def keep(brain: Any) -> int:
    """Write the file of every task whose last ended turn is not the one written (`brain.kept`: `{task path: turn id}`). How many were written. Never raises: a helper."""
    done = 0
    try:
        kept: Dict[str, str] = brain.kept
        for task, turn in last_ended(brain.link).items():
            ident = str(turn.get("id") or "")
            if ident and kept.get(task) != ident:
                kept[task] = ident  # also when it has no text: it is looked at once
                done += 1 if write(brain.root, superroute.short(task), turn) else 0
    except Exception:  # noqa: BLE001 - a helper
        pass
    return done
