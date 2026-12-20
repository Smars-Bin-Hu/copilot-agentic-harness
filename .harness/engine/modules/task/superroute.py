"""What a task's chat said, as the super agent view reads it from the link's cache, and the questions of old records.

  The 1.8.2 call that sent the person's question to one task's chat (`/api/super/route`, `ask`) and read its answer back (`read`) is gone: the Super view has not called it since 1.8.4.
  A day's record may still hold `asks`; `valid` and `public` read them for the talk and the history. The `/harness-ask` marker (`core/askmark.py`) is still honoured for a message a person types.
  An ask is `{id, task, text, at, state, turn, answer, answer_at, end}` (+ `why` on `failed`). `path` (the task folder; older records hold it in `task`), `sent` and `sent_ts` are kept in the record only. The page gets `task` as the short name.
"""

from __future__ import annotations

import functools
from typing import Any, Dict, List, Optional

from . import mdtree

PUBLIC = ("id", "task", "text", "at", "state", "turn", "answer", "answer_at", "end", "why", "credits")


def short(task: str) -> str:
    """The short name (the folder name) of a task path; a name that has no folder part stays as it is."""
    return str(task).replace("\\", "/").rstrip("/").rsplit("/", 1)[-1] or str(task)


def public(entry: Dict[str, Any]) -> Dict[str, Any]:
    """The entry as the page and the history see it: `task` is the short name, as everywhere else in the super view."""
    out = {key: entry[key] for key in PUBLIC if key in entry}
    if "task" in out:
        out["task"] = short(out["task"])
    return out


def valid(entry: Any) -> bool:
    return isinstance(entry, dict) and bool(entry.get("id")) and isinstance(entry.get("task"), str) and isinstance(entry.get("text"), str)


# --- what a chat said -----------------------------------------------------------------------------------------------------

def chat_state(link: Any, task: str) -> Optional[Dict[str, Any]]:
    """The cached, trimmed snapshot of the chat the task is bound to; None when the link does not know it (not ready, not bound, not read yet). A copy of what is needed, taken under the lock of the link."""
    try:
        with link.lock:
            binding = link.bound.get(task) if link.ready else None
            held = link.chats.get(binding["chat"]) if binding else None
            state = held.get("state") if held else None
            if not isinstance(state, dict):
                return None
            return {"turns": [dict(turn) for turn in state.get("turns") or [] if isinstance(turn, dict)],
                    "activeTurn": dict(state["activeTurn"]) if isinstance(state.get("activeTurn"), dict) else None,
                    "queued": [str(item.get("text") or "") for item in state.get("queuedMessages") or [] if isinstance(item, dict)]}
    except (AttributeError, TypeError, KeyError):
        return None


def text_of(turn: Dict[str, Any]) -> str:
    """What the agent wrote in a turn: its text parts, in order."""
    return "\n".join(str(part.get("content") or "").strip() for part in turn.get("responseParts") or [] if isinstance(part, dict) and part.get("kind") == "markdown" and str(part.get("content") or "").strip())


BREAKS = ("toolCall", "reasoning", "inputRequest")  # parts that end a text block on the task page; the last block is the reply the person reads


def last_text_of(turn: Dict[str, Any]) -> str:
    """The agent's final message in a turn: the text parts after its last tool call, thought or question (the progress lines before them are not the reply)."""
    blocks: List[List[str]] = [[]]
    for part in turn.get("responseParts") or []:
        if not isinstance(part, dict):
            continue
        if part.get("kind") in BREAKS:
            if blocks[-1]:
                blocks.append([])
        elif part.get("kind") == "markdown" and str(part.get("content") or "").strip():
            blocks[-1].append(str(part["content"]).strip())
    return "\n".join(next((block for block in reversed(blocks) if block), []))


MAX_SAID = 1200  # characters of the agent's last words on a card (the card shows two lines of them)
MAX_SAY = 20000  # characters of the agent's last words kept in the task's thread
MAX_SAYS = 200  # entries of `says` a day keeps
SAY_KEYS = ("id", "task", "why", "text", "at")


def valid_say(entry: Any) -> bool:
    """An entry of `says`: what a task said when it stopped, `{id, task, why, text, at}` (`id`: the wait's item id; `task`: the short name)."""
    return isinstance(entry, dict) and all(isinstance(entry.get(key), str) for key in SAY_KEYS) and bool(entry["id"]) and bool(entry["text"])


def cut(words: str, limit: int) -> str:
    return words if len(words) <= limit else words[: limit - 1].rstrip() + "…"


@functools.lru_cache(maxsize=512)
def _blocks(text: str) -> List[Dict[str, Any]]:
    found = mdtree.parse(text)["blocks"]
    while found and found[-1].get("t") == "code" and not str(found[-1].get("text") or "").strip():
        found.pop()  # a code fence left empty at the end: what stays when the proposals block was cut out of it
    return found


def blocks_of(text: Any) -> List[Dict[str, Any]]:
    """The words as the tree the page draws (mdtree, as the Live tab of a task gets it), so the super view draws headings, lists, code and tables. Parsed once per text: the talk is read every few seconds and its
    words rarely change. The list is shared: read it, never change it."""
    return _blocks(text) if isinstance(text, str) and text.strip() else []


def drawn(entry: Dict[str, Any], key: str = "text", into: str = "blocks") -> Dict[str, Any]:
    """A copy of the entry with the tree of its words under `into`; the entry itself when it has no words."""
    found = blocks_of(entry.get(key))
    return {**entry, into: found} if found else entry


def said_of(link: Any, task: str, limit: int = MAX_SAID) -> str:
    """The agent's last words in the task's chat: the final message of the last ended turn (as the task page shows it), from what the link holds (no call to the host), cut to `limit`; an empty string when the link does not know the chat.
    1.8.47: also empty while a turn runs. The Stop hook marks the wait before the host ends the turn (3-13 s on a slow computer), and the last ended turn is then the one before: its words were shown as new."""
    snapshot = chat_state(link, task)
    if not snapshot or snapshot["activeTurn"]:
        return ""
    for turn in reversed(snapshot["turns"]):
        words = last_text_of(turn)
        if words:
            return cut(words, limit)
    return ""
