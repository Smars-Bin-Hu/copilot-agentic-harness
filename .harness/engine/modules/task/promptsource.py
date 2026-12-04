"""Who said a prompt of a chat (1.9.3): `person`, `board` or `agent`.

A text enters a chat as a user message in three ways: the person types it; the board sends it (a template of `chatsend`, an approval, an autorun relay, a first message) or a hook of the harness blocks
the agent's Stop and Copilot feeds the reason back as the next prompt; the main agent calls a subagent and its call message is the subagent's first prompt. The page used to tell them apart by a hand-typed
list of openings (`web/live.js`); here is the one table, and the server says the source with each prompt (`/api/live`, `/api/rounds`).

  MESSAGE_KEYS   the keys of the message tables (`core/messages.<lang>.json`) that can enter a chat as a user prompt, each with its source. Every block reason of the Stop hook (`handler.py`) and every
                 text the board sends is listed (a test walks the table and the sources of both).
  FIXED          the texts that are Python constants (`chatsend.TEMPLATES`, the compact mark, the first message of a new chat, a command to run) and the call messages of an agent to its subagents.
  source_of      the source of one prompt: its text is matched, in both languages, with the templates (a `{placeholder}` is a wildcard); a text that matches nothing is the person's.

The match is bounded (the text is cut at `MAX_TEXT` characters, the pieces of a template are looked for one after the other with `str.find`, no backtracking) and any problem answers `person`.
A template is matched from the start of the prompt: a block that joins several reasons begins with one of them. `cut`: the text is a head cut at some length (the list of rounds): the pieces that fit are enough
once a long enough opening matched.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterator, List, Optional, Tuple

from core import messages

from . import chatsend

PERSON = "person"
BOARD = "board"
AGENT = "agent"
SOURCES = (PERSON, BOARD, AGENT)

MAX_TEXT = 4000  # characters of a prompt that are looked at
MIN_OPENING = 12  # literal characters a cut text must have matched before the cut for the match to count
LANGUAGES = ("en", "zh")

# The message keys that can enter a chat as a user prompt. `skill`: the text may begin with `/<skill> ` (a first message that calls a skill). `quoted`: the template is a sentence that tells the agent what to
# say in a call, the call message is the quoted part holding `{package}` (its source is the agent's).
MESSAGE_KEYS: Dict[str, Dict[str, Any]] = {
    # the Stop hook's block reasons (handler.py): Copilot feeds the reason back as a user message
    "review.stop": {"source": BOARD},
    "task.relay.reminder": {"source": BOARD},
    "task.redeliver": {"source": BOARD},
    "task.done.todo": {"source": BOARD},
    "task.done.commit": {"source": BOARD},
    "task.wait.reminder": {"source": BOARD},
    "job.stop.note": {"source": BOARD},
    "kbstatus.stop": {"source": BOARD},
    "autorun.push": {"source": BOARD},
    # what the board sends itself
    "autorun.relay.text": {"source": BOARD},
    "job.wake.head": {"source": BOARD},
    "desk.outbox.tell.body": {"source": BOARD},
    "desk.outbox.opened.body": {"source": BOARD},
    "board.go.words": {"source": BOARD, "skill": True},
    "board.reopen.words": {"source": BOARD, "skill": True},
    "board.after.words": {"source": BOARD, "skill": True},
    "board.close.words": {"source": BOARD, "skill": True},
    # the main agent's call message to a subagent (the reviewer)
    "review.start.next": {"source": AGENT, "quoted": True},
    "review.after.start.next": {"source": AGENT, "quoted": True},
}

# Texts that are not in a message table. `exact`: the whole prompt is this text. Both languages use the same text (they are fixed English).
FIXED: Dict[str, Dict[str, Any]] = {
    "chatsend.go-req": {"source": BOARD, "text": chatsend.TEMPLATES["go-req"]},
    "chatsend.go-plan": {"source": BOARD, "text": chatsend.TEMPLATES["go-plan"]},
    "chatsend.go-promote": {"source": BOARD, "text": chatsend.TEMPLATES["go-promote"]},
    "chatsend.go-recover": {"source": BOARD, "text": chatsend.PLAIN["go-recover"]},
    "chatsend.go-review": {"source": BOARD, "text": chatsend.PLAIN["go-review"]},
    "chatsend.compact": {"source": BOARD, "text": chatsend.COMPACT_TEXT, "exact": True},
    "autorun.start": {"source": BOARD, "text": "/harness-autorun", "exact": True},  # `autorun_start.START_TEXT`: the Start order the board sends when autorun is switched on (1.9.3, D1: it showed as the person's); a test keeps the two equal
    "chatsend.command": {"source": BOARD, "text": "Run this command and report the output:"},
    "chatnew.first": {"source": BOARD, "text": "This task is made from the board."},
    # the agent's call messages to the worker (the skill tells the agent to start one with the task folder and the step) and to the reviewer
    "worker.call.step": {"source": AGENT, "text": "You are doing one step of the task {task} (kind: {kind}). Task folder: {folder}"},
    "worker.call.folder": {"source": AGENT, "text": "Task folder: {folder}"},
}

_PLACEHOLDER = re.compile(r"\{[^{}]*\}")
_MARK = re.compile(r"^\s*\[(?:ZH|EN)\]\s*")
_SKILL = re.compile(r"^/[A-Za-z0-9][A-Za-z0-9_-]{0,80} ")
_QUOTED = re.compile(r"[\"“「]([^\"”」]*\{package\}[^\"”」]*)[\"”」]")
_WILD = "\x00"


def _flat(text: str) -> str:
    return " ".join(text.split())


def pieces_of(template: str) -> List[str]:
    """The literal pieces of a template between its placeholders, whitespace collapsed as `_flat` does it (the text is matched the same way). `a {x} b {y}` gives `["a ", " b ", ""]`."""
    marked = template.replace("{{", "\x01").replace("}}", "\x02")
    marked = _PLACEHOLDER.sub(_WILD, marked)
    return [_flat_piece(part).replace("\x01", "{").replace("\x02", "}") for part in marked.split(_WILD)]


def _flat_piece(part: str) -> str:
    lead, tail = part[:1].isspace(), part[-1:].isspace()
    core = _flat(part)
    return (" " if lead and core else "") + core + (" " if tail and core else "")


class Entry:
    __slots__ = ("key", "source", "pieces", "exact", "skill", "language")

    def __init__(self, key: str, source: str, template: str, language: str, exact: bool = False, skill: bool = False) -> None:
        self.key, self.source, self.language, self.exact, self.skill = key, source, language, exact, skill
        self.pieces = pieces_of(template)

    def literal(self) -> int:
        return sum(len(part) for part in self.pieces)


def _call_message(template: str) -> str:
    """The sentence the agent is told to say to the subagent: the quoted part of the template that holds `{package}`; empty when there is none."""
    found = _QUOTED.search(template)
    return found.group(1) if found else ""


def templates(language: str) -> Iterator[Tuple[str, str, str]]:
    """`(id, template, source)` of every text of the table in the language: the message keys (a key missing in the language is read from the other one, as `messages` does) and the fixed texts. For the tests and `entries`."""
    words = messages.table(language)
    other = messages.table("en" if language != "en" else "zh")
    for key, meta in MESSAGE_KEYS.items():
        template = words.get(key) or other.get(key) or ""
        if meta.get("quoted"):
            template = _call_message(template)
        if template:
            yield key, template, meta["source"]
    for key, meta in FIXED.items():
        yield key, meta["text"], meta["source"]


_cache: Dict[str, Tuple[Any, List[Entry]]] = {}


def entries(language: str) -> List[Entry]:
    words = messages.table(language)
    held = _cache.get(language)
    if held is not None and held[0] is words:
        return held[1]
    found: List[Entry] = []
    for key, template, source in templates(language):
        meta = MESSAGE_KEYS.get(key) or FIXED.get(key) or {}
        found.append(Entry(key, source, template, language, exact=bool(meta.get("exact")), skill=bool(meta.get("skill"))))
    _cache[language] = (words, found)
    return found


def _fits(entry: Entry, text: str, cut: bool) -> bool:
    """Does `text` (flat, the opening mark taken off) begin as the template does? The first piece is anchored at the start, the others follow in order, anything may come after the last one."""
    parts = entry.pieces
    if entry.skill:
        text = _SKILL.sub("", text, count=1)
    if entry.exact:
        return text.strip() == parts[0]
    position, matched = 0, 0
    for index, part in enumerate(parts):
        if not part:
            continue
        if index == 0:
            at = 0 if text.startswith(part) else -1
        else:
            at = text.find(part, position)
        if at < 0:
            if not cut:
                return False
            if matched >= MIN_OPENING:
                return True
            rest = text[position:]  # the head ended inside this piece: its end is the start of the piece
            return any(rest.endswith(part[:size]) for size in range(min(len(part) - 1, len(rest)), MIN_OPENING - 1, -1)) and matched + MIN_OPENING <= len(text)
        position = at + len(part)
        matched += len(part)
    return matched >= MIN_OPENING or not cut


def source_of(text: Any, cut: bool = False) -> str:
    """`person`, `board` or `agent` for the text of a prompt. `cut`: the text is a head that ends where it was cut. A text that matches nothing, or anything that goes wrong, is the person's."""
    try:
        if not isinstance(text, str) or not text.strip():
            return PERSON
        flat = _flat(_MARK.sub("", text[:MAX_TEXT]))
        if not flat:
            return PERSON
        for language in LANGUAGES:
            for entry in entries(language):
                if _fits(entry, flat, cut):
                    return entry.source
        return PERSON
    except Exception:  # noqa: BLE001 - a face is not worth an error: unsure is the person's
        return PERSON


def of_turn(turn: Any, text: Any, cut: bool = False) -> str:
    """The source of the prompt that started a turn of the stream: a subagent's turn (`sub`) was started by the main agent's call; any other by its text."""
    if isinstance(turn, dict) and turn.get("sub"):
        return AGENT
    return source_of(text, cut)
