"""What a task's chat said, as the super agent view reads it from the link's cache, and the questions of old records.

  The 1.8.2 call that sent the person's question to one task's chat (`/api/super/route`, `ask`) and read its answer back (`read`) is gone: the Super view has not called it since 1.8.4.
  A day's record may still hold `asks`; `valid` and `public` read them for the talk and the history. The `/harness-ask` marker (`core/askmark.py`) is still honoured for a message a person types.
  An ask is `{id, task, text, at, state, turn, answer, answer_at, end}` (+ `why` on `failed`). `path` (the task folder; older records hold it in `task`), `sent` and `sent_ts` are kept in the record only. The page gets `task` as the short name.
"""

from __future__ import annotations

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


def spoken(turn: Dict[str, Any]) -> List[str]:
    """What the agent wrote in a turn, block by block: a tool call, a thought or a question ends a block. An empty last block: the turn has ended one and written nothing after it yet."""
    blocks: List[List[str]] = [[]]
    for part in turn.get("responseParts") or []:
        if not isinstance(part, dict):
            continue
        if part.get("kind") in BREAKS:
            if blocks[-1]:
                blocks.append([])
        elif part.get("kind") == "markdown" and str(part.get("content") or "").strip():
            blocks[-1].append(str(part["content"]).strip())
    return ["\n".join(block) for block in blocks]


def last_text_of(turn: Dict[str, Any]) -> str:
    """The agent's final message in a turn: the text parts after its last tool call, thought or question (the progress lines before them are not the reply)."""
    return next((block for block in reversed(spoken(turn)) if block), "")


def begun(turn: Dict[str, Any]) -> bool:
    """Whether the agent gave anything in this turn: a thought, a call or a word. An error of the host is none of them."""
    return any(isinstance(part, dict) and part.get("kind") in ("markdown", "reasoning", "toolCall", "inputRequest") for part in turn.get("responseParts") or [])


def notes_of(turn: Dict[str, Any], running: bool = False) -> List[str]:
    """What it said on the way to its reply. A block that holds a form for the board (a fenced block) belongs to the reply, and so does all that follows it. `running`: words a tool call has already
    followed are on the way, whatever comes next; the block being written may be the reply."""
    blocks = spoken(turn)
    found = [block for block in (blocks[:-1] if running else [one for one in blocks if one][:-1]) if block]
    return found[: next((at for at, block in enumerate(found) if "```" in block), len(found))]


MAX_SAID = 1200  # characters of the agent's last words on a card (the card shows two lines of them)
MAX_SAY = 20000  # characters of the agent's last words kept in the task's thread
MAX_SAYS = 200  # entries of `says` a day keeps
SAY_KEYS = ("id", "task", "why", "text", "at")


def valid_say(entry: Any) -> bool:
    """An entry of `says`: what a task said when it stopped, `{id, task, why, text, at}` (`id`: the wait's item id; `task`: the short name)."""
    return isinstance(entry, dict) and all(isinstance(entry.get(key), str) for key in SAY_KEYS) and bool(entry["id"]) and bool(entry["text"])


def cut(words: str, limit: int) -> str:
    return words if len(words) <= limit else words[: limit - 1].rstrip() + "…"


blocks_of, drawn = mdtree.blocks_of, mdtree.drawn  # the tree of a text, as the page draws it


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
