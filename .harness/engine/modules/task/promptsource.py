"""Who said a prompt of a chat (1.9.3): `person`, `board`, `agent` or (1.9.9) `super`.

A text enters a chat as a user message in three ways: the person types it; the board sends it (a template of `chatsend`, an approval, an autorun relay, a first message) or a hook of the harness blocks
the agent's Stop and Copilot feeds the reason back as the next prompt; the main agent calls a subagent and its call message is the subagent's first prompt. The page used to tell them apart by a hand-typed
list of openings (`web/live.js`); here is the one table, and the server says the source with each prompt (`/api/live`, `/api/rounds`).

  MESSAGE_KEYS   the keys of the message tables (`core/messages.<lang>.json`) that can enter a chat as a user prompt, each with its source. Every block reason of the Stop hook (`handler.py`) and every
                 text the board sends is listed (a test walks the table and the sources of both).
  FIXED          the texts that are Python constants (`chatsend.TEMPLATES`, the compact mark, the first message of a new chat, a command to run) and the call messages of an agent to its subagents.
  origin_of      the one answer to "who said this prompt": what the board recorded when it sent it (`.task/sent.jsonl`, `sends`: the same opening, near in time), else the template its text begins
                 with, in both languages (a `{placeholder}` is a wildcard), else the person's. One word of ORIGINS; `SOURCE_OF` gives the face of each (`source_of`).

1.9.9 (the person): two texts the board sends are the person's: the first message of a task made with New task (`chatnew.first`; the page shows only the words after
`What to do:`, `shown`), and the go-on words of "Go on in a new chat" (`board.go.words`), unless the board moved the task by itself (the words then carry the head start of `superbrief.handover`).
A message the super agent sent is `super`: `.task/sent.jsonl` says `by: super`.

One answer (2026-12-20): the performance report matched the record with its own rule and never read the templates, the rounds and the Live stream read the templates and the record only for `super`,
and the three disagreed on the same prompt (an autorun relay was "typed in the editor" in the report). They all ask `origin_of` now. A turn id is not used: a first message, a steer and an autorun
relay carry none in the record, and Copilot's own record has none at all (measured on 81 turns of real chats: 32 with an id, all of them found by opening and time as well).

The match is bounded (the text is cut at `MAX_TEXT` characters, the pieces of a template are looked for one after the other with `str.find`, no backtracking) and any problem answers `person`.
A template is matched from the start of the prompt: a block that joins several reasons begins with one of them. `cut`: the text is a head cut at some length (the list of rounds): the pieces that fit are enough
once a long enough opening matched.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterator, List, Optional, Tuple

from core import messages, redact

from . import chatsend

PERSON = "person"
BOARD = "board"
AGENT = "agent"
SUPER = "super"
SOURCES = (PERSON, BOARD, AGENT, SUPER)
# The one vocabulary. person: typed on the board. editor: the person's too, on no line of the record. create: the board's opening of a task, the person's words in it. relay: the board passed something on
# (an approval, autorun). wake: the board woke the agent with a decision. harness: a Stop hook kept the agent going. agent: the main agent's call of a subagent.
SOURCE_OF = {"person": PERSON, "editor": PERSON, "create": PERSON, "relay": BOARD, "wake": BOARD, "compact": BOARD, "harness": BOARD, "super": SUPER, "agent": AGENT}
ORIGINS = tuple(SOURCE_OF)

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
    "ticket.notes.head": {"source": BOARD},  # the Stop reminder of a note owed on a linked item (`handler.ticket_notes_owed`)
    "autorun.push": {"source": BOARD},
    # 1.9.19: the Stop hook's file reminder (filesstop.py): the block joins these, one line each
    "files.req.template": {"source": BOARD},
    "files.lapsed.req": {"source": BOARD},
    "files.lapsed.plan": {"source": BOARD},
    "files.guide.part": {"source": BOARD},
    "files.promote.stale": {"source": BOARD},
    "files.autorun.need": {"source": BOARD},
    # what the board sends itself
    "autorun.relay.text": {"source": BOARD, "origin": "relay"},
    "job.wake.head": {"source": BOARD, "origin": "wake"},
    "job.lost.head": {"source": BOARD, "origin": "wake"},
    "desk.outbox.tell.body": {"source": BOARD, "origin": "wake"},
    "desk.outbox.opened.body": {"source": BOARD, "origin": "wake"},
    "board.go.words": {"source": PERSON, "skill": True},  # 1.9.9: "Go on in a new chat"; the board's own move to a new chat carries the handover and is the board's (`source_of`)
    "board.reopen.words": {"source": BOARD, "origin": "relay", "skill": True},
    "board.after.words": {"source": BOARD, "origin": "relay", "skill": True},
    "board.close.words": {"source": BOARD, "origin": "relay", "skill": True},
    # the main agent's call message to a subagent (the reviewer)
    "review.start.next": {"source": AGENT, "quoted": True},
    "review.after.start.next": {"source": AGENT, "quoted": True},
}

# Texts that are not in a message table. `exact`: the whole prompt is this text. Both languages use the same text (they are fixed English).
FIXED: Dict[str, Dict[str, Any]] = {
    "chatsend.go-req": {"source": BOARD, "origin": "relay", "text": chatsend.TEMPLATES["go-req"]},
    "chatsend.go-plan": {"source": BOARD, "origin": "relay", "text": chatsend.TEMPLATES["go-plan"]},
    "chatsend.go-promote": {"source": BOARD, "origin": "relay", "text": chatsend.TEMPLATES["go-promote"]},
    "chatsend.go-recover": {"source": BOARD, "origin": "relay", "text": chatsend.PLAIN["go-recover"]},
    "chatsend.go-review": {"source": BOARD, "origin": "relay", "text": chatsend.PLAIN["go-review"]},
    "chatsend.compact": {"source": BOARD, "origin": "compact", "text": chatsend.COMPACT_TEXT, "exact": True},
    "autorun.start": {"source": BOARD, "origin": "relay", "text": "/harness-autorun", "exact": True},  # `autorun_start.START_TEXT`: the Start order the board sends when autorun is switched on (1.9.3, D1: it showed as the person's); a test keeps the two equal
    "chatsend.command": {"source": BOARD, "origin": "relay", "text": "Run this command and report the output:"},
    "chatnew.first": {"source": PERSON, "origin": "create", "text": "This task is made from the board."},  # 1.9.9: New task: the person made it; the page shows the words after `What to do:`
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
    __slots__ = ("key", "source", "origin", "pieces", "exact", "skill", "language")

    def __init__(self, key: str, source: str, template: str, language: str, exact: bool = False, skill: bool = False, origin: str = "") -> None:
        self.key, self.source, self.language, self.exact, self.skill = key, source, language, exact, skill
        self.origin = origin or {BOARD: "harness", AGENT: "agent"}.get(source, "editor")  # a text of the board with no origin of its own is a Stop hook's reason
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
        found.append(Entry(key, source, template, language, exact=bool(meta.get("exact")), skill=bool(meta.get("skill")), origin=str(meta.get("origin") or "")))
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


WINDOW = (-60.0, 900.0)  # seconds from the record of a send to the prompt it became: the record is written after the host answered (a new chat takes seconds), a queued message starts late
OPENING = 160  # characters of the opening compared
MAX_WHOLE = 65536  # characters of a prompt looked through for the handover head
WHAT = "\nWhat to do:\n"  # `chatnew.first_message`: the person's words follow it
NO_PROMPT = ("question", "confirm")  # answers to the agent's own questions: no prompt of the chat
_held_sends: Dict[str, Tuple[Tuple[float, int], List[Dict[str, Any]]]] = {}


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
    bare = _MARK.sub("", _flat(redact.home(str(text or "")[:OPENING * 4])))  # the board's stream keeps a text with the home folder taken out, the record keeps it whole
    return _SKILL.sub("", bare, count=1).rstrip("\u2026").strip()[:OPENING]


EVENT_HEAD = "This task was started by the board from an event."  # `eventbox.first_message`: its first words (a test keeps the two equal)


def from_event(text: Any, cut_of_event_task: bool = False) -> bool:
    """Is this the first message of an event's task, sent by the board for the event and by no person? `cut_of_event_task`: `text` is a head cut before the words that say so, of a task an event started."""
    if not isinstance(text, str):
        return False
    return text.startswith(FIXED["chatnew.first"]["text"]) if cut_of_event_task else shown(text).startswith(EVENT_HEAD)


def sends(root: Any, task: str) -> List[Dict[str, Any]]:
    """`{at, kind, by, opening}` of every message the board sent to the chat of the task (`.task/sent.jsonl`), kept while the file does not change. Never raises: [] when it cannot be read."""
    import json
    from datetime import datetime

    try:
        path = chatsend.sent_file(root, task)
        stat = path.stat()
        key, sign = str(path), (stat.st_mtime, stat.st_size)
        held = _held_sends.get(key)
        if held is not None and held[0] == sign:
            return held[1]
        found: List[Dict[str, Any]] = []
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                try:
                    entry = json.loads(line)
                    opening = _opening(entry.get("text"))
                    if entry.get("kind") in NO_PROMPT or not opening:
                        continue
                    found.append({"at": datetime.fromisoformat(str(entry["at"]).replace("Z", "+00:00")).timestamp(), "kind": str(entry.get("kind") or ""), "by": str(entry.get("by") or ""), "opening": opening})
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue
        _held_sends[key] = (sign, found)
        return found
    except (OSError, ValueError):
        return []


def _sent_as(text: Any, at: Optional[float], sent: List[Dict[str, Any]], used: Optional[set]) -> Optional[Dict[str, Any]]:
    """The line of the record this prompt was sent with: the same opening (at least `MIN_OPENING` characters as far as both go, or both whole and equal), the nearest in time inside WINDOW.
    `used`: the lines a caller that walks every prompt has given out; a line is given once."""
    if not sent or at is None:
        return None
    mine = _opening(text)
    best: Optional[Tuple[float, int]] = None
    for index, item in enumerate(sent):
        gap = at - item["at"]
        if (used is not None and index in used) or not WINDOW[0] <= gap <= WINDOW[1]:
            continue
        theirs = item["opening"]
        size = min(len(mine), len(theirs))
        if size and mine[:size] == theirs[:size] and (size >= MIN_OPENING or len(mine) == len(theirs)) and (best is None or abs(gap) < best[0]):
            best = (abs(gap), index)
    if best is None:
        return None
    if used is not None:
        used.add(best[1])
    return sent[best[1]]


def origin_of(text: Any, at: Optional[float] = None, sent: Optional[List[Dict[str, Any]]] = None, used: Optional[set] = None, blocks: Any = (), cut: bool = False) -> str:
    """Who said a prompt: one word of ORIGINS. `at` (seconds) and `sent` (`sends`): the record is asked first; without them only the text is. `blocks`: the reasons a Stop hook gave in this chat.
    `cut`: the text is a head that ends where it was cut. A text that matches nothing, or anything that goes wrong, is the person's (`editor`)."""
    try:
        if not isinstance(text, str) or not text.strip():
            return "editor"
        flat = _flat(_MARK.sub("", text[:MAX_TEXT]))
        if flat and any(_flat(str(reason))[:200] == flat[:200] for reason in blocks or ()):
            return "harness"
        line = _sent_as(text, at, sent or [], used)
        if line is not None:
            if line["by"] == "super":
                return "super"
            return {"create": "create", "go": "relay", "compact": "compact"}.get(line["kind"]) or ("wake" if line["by"] == "board" else "person")  # `by: board`: the board's own words (`tell_chat`), not what the person typed
        for language in LANGUAGES if flat else ():
            for entry in entries(language):
                if _fits(entry, flat, cut):
                    if entry.key == "board.go.words":
                        return "relay" if _handover() in text[:MAX_WHOLE] else "person"  # with the handover the board moved the task to a new chat by itself (`brief`)
                    return entry.origin
        return "editor"
    except Exception:  # noqa: BLE001 - a face is not worth an error: unsure is the person's
        return "editor"


def source_of(text: Any, cut: bool = False, at: Optional[float] = None, sent: Optional[List[Dict[str, Any]]] = None) -> str:
    """`person`, `board`, `agent` or `super`: the face of `origin_of`."""
    return SOURCE_OF[origin_of(text, at, sent, cut=cut)]


def of_turn(turn: Any, text: Any, cut: bool = False) -> str:
    """The source of the prompt that started a turn of the stream: a subagent's turn (`sub`) was started by the main agent's call; any other by its text."""
    if isinstance(turn, dict) and turn.get("sub"):
        return AGENT
    return source_of(text, cut)
