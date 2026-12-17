"""Who said a prompt of a chat (1.9.3): `person`, `board`, `agent` or (1.9.9) `super`.

A text enters a chat as a user message in three ways: the person types it; the board sends it (a template of `chatsend`, an approval, an autorun relay, a first message) or a hook of the harness blocks
the agent's Stop and Copilot feeds the reason back as the next prompt; the main agent calls a subagent and its call message is the subagent's first prompt. The page used to tell them apart by a hand-typed
list of openings (`web/live.js`); here is the one table, and the server says the source with each prompt (`/api/live`, `/api/rounds`).

  MESSAGE_KEYS   the keys of the message tables (`core/messages.<lang>.json`) that can enter a chat as a user prompt, each with its source. Every block reason of the Stop hook (`handler.py`) and every
                 text the board sends is listed (a test walks the table and the sources of both).
  FIXED          the texts that are Python constants (`chatsend.TEMPLATES`, the compact mark, the first message of a new chat, a command to run) and the call messages of an agent to its subagents.
  source_of      the source of one prompt: its text is matched, in both languages, with the templates (a `{placeholder}` is a wildcard); a text that matches nothing is the person's.

1.9.9 (the person): two texts the board sends are the person's: the first message of a task made with New task (`chatnew.first`; the page shows only the words after
`What to do:`, `shown`), and the go-on words of "Go on in a new chat" (`board.go.words`), unless the board moved the task by itself (the words then carry the head start of `superbrief.handover`).
A message the super agent sent is `super`: `.task/sent.jsonl` says `by: super` (`super_sends`, `by_super`: the same opening, sent within `SUPER_WINDOW` seconds of the turn).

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
SUPER = "super"
SOURCES = (PERSON, BOARD, AGENT, SUPER)

MAX_TEXT = 4000  # characters of a prompt that are looked at
MIN_OPENING = 12  # literal characters a cut text must have matched before the cut for the match to count
LANGUAGES = ("en", "zh")

# The message keys that can enter a chat as a user prompt. `skill`: the text may begin with `/<skill> ` (a first message that calls a skill). `quoted`: the template is a sentence that tells the agent what to
# say in a call, the call message is the quoted part holding `{package}` (its source is the agent's).
MESSAGE_KEYS: Dict[str, Dict[str, Any]] = {
    # the Stop hook's block reasons (handler.py): Copilot feeds the reason back as a user message
    "review.stop": {"source": BOARD},  # this and `task.redeliver` are said no more (2026-12-16): kept, because chats of before hold them
    "task.relay.reminder": {"source": BOARD},  # until 2026-12-16; chats of before hold it
    "task.relay.update": {"source": BOARD},
    "task.redeliver": {"source": BOARD},
    "task.done.todo": {"source": BOARD},
    "task.done.commit": {"source": BOARD},
    "task.wait.reminder": {"source": BOARD},
    "job.stop.note": {"source": BOARD},
    "job.stop.note.lost": {"source": BOARD},
    "kbstatus.stop": {"source": BOARD},
    "autorun.push": {"source": BOARD},
    # 1.9.19: the Stop hook's file reminder (filesstop.py): the block joins these, one line each
    "files.req.template": {"source": BOARD},
    "files.lapsed.req": {"source": BOARD},
    "files.lapsed.plan": {"source": BOARD},
    "files.guide.part": {"source": BOARD},
    "files.promote.stale": {"source": BOARD},
    "files.autorun.need": {"source": BOARD},
    # what the board sends itself
    "autorun.relay.text": {"source": BOARD},
    "job.wake.head": {"source": BOARD},
    "job.lost.head": {"source": BOARD},
    "desk.outbox.tell.body": {"source": BOARD},
    "desk.outbox.opened.body": {"source": BOARD},
    "board.go.words": {"source": PERSON, "skill": True},  # 1.9.9: "Go on in a new chat"; the board's own move to a new chat carries the handover and is the board's (`source_of`)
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
    "chatnew.first": {"source": PERSON, "text": "This task is made from the board."},  # 1.9.9: New task: the person made it; the page shows the words after `What to do:`
    # the agent's call messages to the worker (the skill tells the agent to start one with the task folder and the step) and to the reviewer
    "worker.call.step": {"source": AGENT, "text": "You are doing one step of the task {task} (kind: {kind}). Task folder: {folder}"},
    "worker.call.folder": {"source": AGENT, "text": "Task folder: {folder}"},
}

_PLACEHOLDER = re.compile(r"\{[^{}]*\}")
_MARK = re.compile(r"^\s*\[(?:ZH|EN)\]\s*")
_SKILL = re.compile(r"^(?:/[A-Za-z0-9][A-Za-z0-9_-]{0,80} |Use the skill [A-Za-z0-9][A-Za-z0-9_-]{0,80}: read `[^`\n]{1,200}` and follow it\.(?: |$))")  # `/name`, or the words for a skill kept in .harness/skills/ (`kindskills.call`)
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
                    if entry.key == "board.go.words" and _handover() in text[:MAX_WHOLE]:
                        return BOARD  # the board moved the task to a new chat by itself (`brief`)
                    return entry.source
        return PERSON
    except Exception:  # noqa: BLE001 - a face is not worth an error: unsure is the person's
        return PERSON


MAX_WHOLE = 65536  # characters of a prompt looked through for the handover head
WHAT = "\nWhat to do:\n"  # `chatnew.first_message`: the person's words follow it
SUPER_WINDOW = 180.0  # seconds between the record of a send and the turn it started
SUPER_OPENING = 160  # characters of the opening compared
_held_sends: Dict[str, Tuple[Tuple[float, int], List[Tuple[float, str]]]] = {}


def _handover() -> str:
    from . import superbrief  # loaded when a go-on text is met

    return superbrief.HANDOVER_HEAD


def shown(text: Any) -> str:
    """The words of a prompt the page shows when they are not the whole text (1.9.9): the person's words of a New task first message (after `What to do:`, empty when there are none), and a
    first message without its `/skill ` call. "" when the text is shown as it is."""
    if not isinstance(text, str):
        return ""
    bare = _MARK.sub("", text[:MAX_WHOLE])
    if bare.startswith(FIXED["chatnew.first"]["text"]):
        at = bare.find(WHAT)
        return bare[at + len(WHAT):].strip() if at >= 0 else ""
    called = _SKILL.match(bare)
    return bare[called.end():].strip() if called else ""


def _opening(text: Any) -> str:
    bare = _MARK.sub("", _flat(str(text or "")[:SUPER_OPENING * 4]))
    return _SKILL.sub("", bare, count=1).rstrip("\u2026").strip()[:SUPER_OPENING]


def super_sends(root: Any, task: str) -> List[Tuple[float, str]]:
    """`(time, opening)` of every message the super agent sent to the task (`.task/sent.jsonl`, `by: super`), kept while the file does not change. Never raises: [] when it cannot be read."""
    import json
    from datetime import datetime

    try:
        path = chatsend.sent_file(root, task)
        stat = path.stat()
        key, sign = str(path), (stat.st_mtime, stat.st_size)
        held = _held_sends.get(key)
        if held is not None and held[0] == sign:
            return held[1]
        found: List[Tuple[float, str]] = []
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                if '"super"' not in line:
                    continue
                try:
                    entry = json.loads(line)
                    if entry.get("by") != "super":
                        continue
                    found.append((datetime.fromisoformat(str(entry["at"]).replace("Z", "+00:00")).timestamp(), _opening(entry.get("text"))))
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue
        _held_sends[key] = (sign, found)
        return found
    except (OSError, ValueError):
        return []


def by_super(sends: List[Tuple[float, str]], text: Any, at: Optional[float]) -> bool:
    """Did the super agent send this prompt? A record with the same opening (at least `MIN_OPENING` characters, as far as both go) sent within `SUPER_WINDOW` seconds before `at` (seconds)."""
    if not sends or at is None:
        return False
    mine = _opening(text)
    for when, opening in sends:
        size = min(len(mine), len(opening))
        if size >= MIN_OPENING and mine[:size] == opening[:size] and -5.0 <= at - when <= SUPER_WINDOW:
            return True
    return False


def of_turn(turn: Any, text: Any, cut: bool = False) -> str:
    """The source of the prompt that started a turn of the stream: a subagent's turn (`sub`) was started by the main agent's call; any other by its text."""
    if isinstance(turn, dict) and turn.get("sub"):
        return AGENT
    return source_of(text, cut)
