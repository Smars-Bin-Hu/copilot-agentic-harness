"""The notes of the super agent (super agent rework, step 6; design section 5): news about tasks, written by code, no model, no credits.

Each time the `super` topic is worked out (`boardtopics.Side`), `Notes.update` compares the waits of now (`superview.build`'s items) with the ones it knew. A new one of a kind in NOTED gives one note:
`wait` (the task waits for the person: an approval, a question, a held call, the end of a turn that waits for a reply), `error`, `stuck`, `delivery` (a delivery to accept). A turn the person cancelled gives none. A fifth, `answered`: a task the super agent sent a message to (a `did`
line of today's journal with `act: "send"`) has ended a turn since. The kinds are codes; the page puts words to them.

A note is one `note` line of the journal: `{id, task, why, since, said}` (plus the `at` the journal adds). `why` is the `superview` value (`plan`, `confirm`, `error`, `accept`...) or `answered`; `since` is the
time the wait began; `said` is one or two lines of the task's own words at that moment. It does not hold the task's present state, avatar or buttons: the page reads those live from the store, so a note never
disagrees with the list. Nothing here calls a model, sends to a chat or changes a task.

The same thing is noted once. Identity is task + `why` + `since` (the `since` of the item; for `answered`, the time of the send). An item with no `since` is the same as long as it stays; once it has been gone
a new one is a new note. After a restart the known set is read again from today's journal.

Handled is not written: the journal is append-only and a second line per note would double the writes. The topic computes it live: a note is handled when its wait is not among the items of now (`answered`: when the
task is no longer open or the stopped wait of that reply is gone, `answers_of`; the topic names that wait as `answers`). A wait that comes back with the same `since` is the same note, open again.

The journal is written by one thread behind a queue, so a slow disk never holds the hub (the append takes the home's lock and may wait). A note is in memory at once and in the topic in the same work. When the
journal cannot be written (the home is blocked, a newer format, a disk error, a full queue) the note stays in memory only and the topic says `memory_only`. The journal file is read again only when its size or
modification time changed.
"""

from __future__ import annotations

import hashlib
import queue
import re
import socket
import threading
import time
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from . import superhome, superjournal, superview

NOTED: Dict[str, str] = {}  # superview `why` -> kind, for the waits `superview` names; any other wait of the Super queue is a `wait` too (see `kind_of`)
for _why in superview.BLOCKS + superview.DECISIONS:
    NOTED[_why] = "error" if _why == "error" else "stuck" if _why == "stuck" else "delivery" if _why == "accept" else "wait"
NOTED["answered"] = "answered"
NOTED["propose"] = "propose"  # 1.9.10: a task the agent proposes is its own kind, so the page never pairs its card with the task's own wait (same task, same kind)
LOOP_KINDS = ("loop-reply", "loop-done", "loop-late", "loop-time", "loop-dropped")  # the centre lines of the follow-up book (`superloops`): the `why` is the kind
for _why in LOOP_KINDS:
    NOTED[_why] = _why
NOT_NOTED = ("cancelled",)  # the person stopped that turn themselves: no news
KINDS = ("wait", "error", "stuck", "delivery", "answered")  # the kinds the queue gives; the follow-up book adds LOOP_KINDS
MAX_NOTES = 200  # the topic holds this many of today's notes (the newest); older ones are left out and counted
LAG_LIMIT = 0.5  # seconds from the work that first sees an item to the push of the topic that holds its note
QUEUE_MAX = 256  # notes waiting for the writer; past this a note stays in memory only
WORKING = ("work", "start")  # `superview` mate states of a chat that runs
SAID_LINES = 2
SAID_CHARS = 160
REPLY_SLACK = 120  # H2: seconds a reply's stopped wait may begin after its `answered` note was written (the note is written when the board sees the wait; the hook may mark it a little later)

_PATH = re.compile(r"(?:[A-Za-z]:\\|\\\\|(?<![\w.:/-])/)(?:[^\s\"'`<>|*?\\/]+[\\/])*([^\s\"'`<>|*?\\/]+)")
_UUID = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
_CID = re.compile(r"\bc-[0-9a-f]{16}\b")


def kind_of(why: str) -> str:
    """The kind of note a wait gives, "" for none. Every item of the Super queue waits for the person (also `stopped`: the task ended its turn and waits for a reply; `commit`; a hand-off), so one that is not named is a `wait`."""
    if not why or why in NOT_NOTED:
        return ""
    return NOTED.get(why, "wait")


def host_names() -> Tuple[str, ...]:
    """The names of this machine (full and short), longest first."""
    try:
        found = socket.gethostname()
    except OSError:
        return ()
    names = {found, found.split(".")[0]}
    return tuple(sorted((name for name in names if len(name) >= 3), key=len, reverse=True))


def scrub(text: str) -> str:
    """The words with no absolute path (only its last part stays), no machine name and no chat id."""
    text = _PATH.sub(lambda match: match.group(1) or "", text)
    text = _UUID.sub("", _CID.sub("", text))
    for name in host_names():
        text = re.sub(re.escape(name), "", text, flags=re.IGNORECASE)
    return re.sub(r"[ \t]{2,}", " ", text).strip()


def words_of(item: Dict[str, Any]) -> str:
    """One or two lines of the task's own words in the item at this moment (the question, its last words, the title, the detail)."""
    asked = item.get("question") if isinstance(item.get("question"), dict) else {}
    parts: List[str] = []
    for raw in (asked.get("message"), item.get("said"), item.get("title"), item.get("detail")):
        for line in str(raw or "").splitlines():
            line = scrub(line)
            if line and line not in parts:
                parts.append(line[:SAID_CHARS])
    return "\n".join(parts[:SAID_LINES])


def stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def when(text: Any) -> Optional[datetime]:
    """A time as the board writes it (ISO, `Z` or an offset); None when it is not one."""
    try:
        found = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return found if found.tzinfo else found.replace(tzinfo=timezone.utc)


CLEAN_IDS = 60  # ids in one `clean` line of the journal (a line holds 2048 bytes)


def note_id(task: str, why: str, since: str, at: str) -> str:
    """Stable for one note. With no `since` the time of the note joins in, so that a wait that came back is not the old one."""
    return "n" + hashlib.sha1("|".join((task, why, since or at)).encode("utf-8")).hexdigest()[:10]


class Notes:
    """The notes of today of one board. `update` is called by the work of the `super` topic; `topic` is what the topic carries."""

    def __init__(self, root: Path, threaded: bool = True, local_day: Callable[[], str] = superhome.local_day) -> None:
        self.root, self.threaded, self.local_day = root, threaded, local_day
        self.lock = threading.RLock()
        self.version = 0  # up when what the topic says changed outside an update (the writer failed)
        self.reads = 0  # how many times the journal was read (the tests count)
        self.lost = 0  # notes the journal did not take
        self.notes: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()  # today's notes, oldest first
        self.known: Set[Tuple[str, str, str]] = set()  # (task, why, since) noted
        self.cleaned: Set[str] = set()  # 1.9.27: ids of the handled notes the person cleaned up (`clean`): out of the topic, still in the journal (Today reads that)
        self.loop_open: Optional[Callable[[str], bool]] = None  # `superloops.Loops.is_open`: a `loop-late` line is handled when its loop is no longer open
        self.sent: Dict[str, str] = {}  # task -> time of the last send of the super agent (from the journal)
        self.worked: Set[str] = set()  # sent-to tasks seen to work since
        self._day = ""
        self._sig: Any = None
        self._queue: "queue.Queue[Tuple[datetime, Dict[str, Any], str]]" = queue.Queue(QUEUE_MAX)
        self._thread: Optional[threading.Thread] = None

    # --- the journal ---------------------------------------------------------------------------------

    def _sync(self) -> None:
        """Read today's journal when it is not the one last read (the first time, a new day, or its size or time changed)."""
        day = self.local_day()
        target = superjournal.file_of(self.root, day)
        try:
            stat = target.stat() if target is not None else None
            sig: Any = (stat.st_size, stat.st_mtime_ns) if stat is not None else None
        except OSError:
            sig = None
        if day == self._day and sig == self._sig:
            return
        if day != self._day:
            self.cleaned.clear()
            self.notes.clear()  # today's notes only; `known` stays, so that a wait that spans midnight is not noted again
            self.sent.clear()
        self._day, self._sig = day, sig
        self.reads += 1
        found = superjournal.read(self.root, day)
        for line in found["lines"]:
            task, at = str(line.get("task") or ""), str(line.get("at") or "")
            if line.get("kind") == "clean":  # `ids`: the ids with a space between (a journal line holds plain values, no list)
                self.cleaned.update(str(line.get("ids") or "").split())
                continue
            if not task:
                continue
            if line.get("kind") == "note" and kind_of(str(line.get("why") or "")):
                why, since = str(line["why"]), str(line.get("since") or "")
                self.known.add((task, why, since))
                ident = str(line.get("id") or note_id(task, why, since, at))
                if ident not in self.notes:
                    self.notes[ident] = {"id": ident, "task": task, "why": why, "since": since, "said": str(line.get("said") or ""), "at": at}
            elif line.get("kind") == "did" and line.get("act") == "send" and line.get("state") == "done" and (at >= self.sent.get(task, "")):  # the end line of a send that went out (`superrun`); a start line, or a send that failed, is no message to the task
                self.sent[task] = at

    # --- the work ------------------------------------------------------------------------------------

    def update(self, view: Dict[str, Any]) -> List[str]:
        """Note what is new in `view` (`superview.build`'s answer, with the `said` words `super_view` adds). Returns the ids of the new notes. Never raises."""
        try:
            with self.lock:
                self._sync()
                items = [item for item in view.get("items") or [] if isinstance(item, dict)]
                fresh = self._items(items) + self._answered(view, items)
                return fresh
        except Exception:  # noqa: BLE001 - the notes must not stop the topic
            return []

    def _items(self, items: List[Dict[str, Any]]) -> List[str]:
        out: List[str] = []
        present: Set[Tuple[str, str, str]] = set()
        for item in items:
            task, why, since = str(item.get("task") or ""), str(item.get("why") or ""), str(item.get("since") or "")
            if not task or not kind_of(why):
                continue
            key = (task, why, since)
            present.add(key)
            if why == "stopped" and self._covered(task, since):
                continue  # the end of the turn the super agent's message started: the `answered` note says it, not a second one
            if key not in self.known:
                out.append(self._add(task, why, since, words_of(item)))
        for key in [key for key in self.known if key[2] == "" and key not in present and key[1] != "answered"]:
            self.known.discard(key)  # a wait with no time that went away: the next one is new
        return out

    def _covered(self, task: str, since: str) -> bool:
        """A `stopped` wait that began at or after the last message the super agent sent to the task (or has no time)."""
        after = when(self.sent.get(task)) if self.sent.get(task) else None
        if after is None:
            return False
        began = when(since) if since else None
        return began is None or began >= after

    def _answered(self, view: Dict[str, Any], items: List[Dict[str, Any]]) -> List[str]:
        """A task the super agent sent to has worked and stopped working, or waits as `stopped` since after the send: it answered."""
        out: List[str] = []
        state = {str(mate.get("task")): str(mate.get("state")) for mate in view.get("mates") or [] if isinstance(mate, dict)}
        stopped = {str(item.get("task")): item for item in items if item.get("why") == "stopped"}
        for task, sent in list(self.sent.items()):
            if (task, "answered", sent) in self.known:
                continue
            if task not in state:
                continue  # not open: nothing to answer to
            if state[task] in WORKING:
                self.worked.add(task)
                continue
            back, after = stopped.get(task), when(sent)
            late = back is not None and after is not None and (when(back.get("since")) or after) >= after
            if task in self.worked or late:
                self.worked.discard(task)
                out.append(self._add(task, "answered", sent, words_of(back) if back else ""))
        return out

    def add_loop(self, task: str, why: str, since: str, said: str = "") -> str:
        """A centre line of the follow-up book (`superloops`): `why` is one of LOOP_KINDS, `since` the loop (`L17`, or `L17:1` for the second reminder). Returns the id of the note, "" for a `why` that is not one."""
        if why not in LOOP_KINDS:
            return ""
        with self.lock:
            self._sync()
            if (task, why, since) in self.known:
                return ""
            return self._add(task, why, since, said)

    def _add(self, task: str, why: str, since: str, said: str) -> str:
        moment = superhome.now()
        at = stamp(moment)
        ident = note_id(task, why, since, at)
        self.known.add((task, why, since))
        self.notes[ident] = {"id": ident, "task": task, "why": why, "since": since, "said": said, "at": at}
        self._write(moment, {"id": ident, "task": task, "why": why, "since": since, "said": said})
        return ident

    def clean(self, view: Dict[str, Any]) -> int:
        """1.9.27: the person cleans up: every note that is handled now leaves the topic. Returns how many went. A `clean` line of the journal keeps their ids (CLEAN_IDS a line), so a restart does not
        bring them back; the notes themselves stay in the journal. A note whose wait comes back (the same `since`) is shown again: only a handled one is left out."""
        with self.lock:
            self._sync()
            gone = [item["id"] for item in self._items_of(view) if item["handled"] and item["id"] not in self.cleaned]
            if not gone:
                return 0
            self.cleaned.update(gone)
            moment = superhome.now()
            for at in range(0, len(gone), CLEAN_IDS):
                self._write(moment, {"ids": " ".join(gone[at:at + CLEAN_IDS])}, "clean")
            self.version += 1
            return len(gone)

    # --- the writer ----------------------------------------------------------------------------------

    def _write(self, moment: datetime, fields: Dict[str, Any], kind: str = "note") -> None:
        if not self.threaded:
            self._append(moment, fields, kind)
            return
        try:
            self._queue.put_nowait((moment, fields, kind))
        except queue.Full:
            self._failed()
            return
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run, name="super-notes", daemon=True)
            self._thread.start()

    def _run(self) -> None:
        while True:
            moment, fields, kind = self._queue.get()
            try:
                self._append(moment, fields, kind)
            finally:
                self._queue.task_done()

    def _append(self, moment: datetime, fields: Dict[str, Any], kind: str = "note") -> None:
        try:
            done = superjournal.append(self.root, kind, moment=moment, **fields)
        except Exception:  # noqa: BLE001 - `append` does not raise; a fault in it is the same as a refusal
            done = False
        if not done:
            self._failed()

    def _failed(self) -> None:
        with self.lock:
            self.lost += 1
            self.version += 1

    def flush(self, timeout: float = 5.0) -> bool:
        """Wait until the writer has taken what was queued (the tests). True when it did."""
        end = time.monotonic() + timeout
        while self._queue.unfinished_tasks and time.monotonic() < end:
            time.sleep(0.005)
        return not self._queue.unfinished_tasks

    def today(self) -> int:
        """How many notes were written today (those of today's journal read at the start, and the new ones)."""
        with self.lock:
            return len(self.notes)

    def _handled(self, note: Dict[str, Any], waits: Set[Tuple[str, str, str]], open_tasks: Set[str], waiting: Dict[str, List[Tuple[datetime, str]]]) -> bool:
        why = note["why"]
        if why == "answered":  # open while its task waits as `stopped` (the wait this note stands for: `_answered`). 1.10: a task that waits for something else has that wait's own note and card; the answer said "handled" on the page and Clean up could not take it
            return note["task"] not in open_tasks or not answers_of(note, waiting)  # H2 (2026-12-11): only the stopped wait of THIS reply keeps it open; a later wait of the task (the person replied on the card, or a second send) left it as a grey "moved" line that Clean up could not take
        if why == "loop-late":  # handled when the loop it reminds of is closed or gone
            return not (callable(self.loop_open) and self.loop_open(str(note["since"]).split(":")[0]))
        if why in LOOP_KINDS:
            return True  # news, nothing to do
        return (note["task"], why, note["since"]) not in waits

    # --- the topic -----------------------------------------------------------------------------------

    def topic(self, view: Dict[str, Any]) -> Dict[str, Any]:
        """`{items: [{id, task, kind, said, at, handled, since (proposals only)}], more, memory_only}`: today's notes, oldest first, the newest MAX_NOTES of them (`more`: how many older ones are left out)."""
        with self.lock:
            shown = [item for item in self._items_of(view) if not (item["handled"] and item["id"] in self.cleaned)]  # 1.9.27: without what the person cleaned up
            return {"items": shown[-MAX_NOTES:], "more": max(0, len(shown) - MAX_NOTES), "memory_only": self.lost > 0}

    def _items_of(self, view: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Every note of today as the topic carries it, oldest first (the lock is held)."""
        items = [item for item in view.get("items") or [] if isinstance(item, dict)]
        waits = {(str(item.get("task")), str(item.get("why")), str(item.get("since") or "")) for item in items}
        open_tasks = {str(mate.get("task")) for mate in view.get("mates") or [] if isinstance(mate, dict)}
        waiting = stopped_waits(items)  # an answer is open while its task still waits, stopped, for the person's word
        out: List[Dict[str, Any]] = []
        for note in self.notes.values():
            one = {"id": note["id"], "task": note["task"], "kind": kind_of(note["why"]), "why": note["why"], "said": note["said"], "at": note["at"],  # 1.9.30: `why` too: a handled line keeps the name of what it was (Requirement), not the word of its kind
                   "handled": self._handled(note, waits, open_tasks, waiting), **({"since": note["since"]} if note["why"] in ("propose", "answered") else {})}  # 1.9.10: a proposal's note says when it was made (a task may have several, the page pairs each with its own card); H2: an answer's `since` is the time of the send
            if note["why"] == "answered":
                answers = answers_of(note, waiting) if note["task"] in open_tasks else ""
                if answers:
                    one["answers"] = answers  # H2: the id of the stopped wait this reply is (the page shows the reply on that card)
            out.append(one)
        return out


def stopped_waits(items: List[Dict[str, Any]]) -> Dict[str, List[Tuple[datetime, str]]]:
    """task -> [(since, item id)] of its `stopped` waits, in one pass. A wait with no readable `since` or id is left out (one bad item, never an error)."""
    found: Dict[str, List[Tuple[datetime, str]]] = {}
    for item in items:
        if not isinstance(item, dict) or item.get("why") != "stopped" or not isinstance(item.get("id"), str):
            continue
        began = when(item.get("since")) if item.get("since") else None
        if began is not None:
            found.setdefault(str(item.get("task")), []).append((began, item["id"]))
    return found


def answers_of(note: Dict[str, Any], waiting: Dict[str, List[Tuple[datetime, str]]]) -> str:
    """H2: the id of the stopped wait an `answered` note stands for: one of its task that began at or after the send (`since`) and no later than REPLY_SLACK seconds after the note was written
    (the board notes the answer when it sees that wait). A later wait (the person replied on the card, or the super agent sent again) is not this reply. "" for none, or a time that cannot be read."""
    sent, noted = when(note.get("since")) if note.get("since") else None, when(note.get("at")) if note.get("at") else None
    if sent is None or noted is None:
        return ""
    for began, ident in waiting.get(str(note.get("task")), []):
        if sent <= began and (began - noted).total_seconds() <= REPLY_SLACK:
            return ident
    return ""
