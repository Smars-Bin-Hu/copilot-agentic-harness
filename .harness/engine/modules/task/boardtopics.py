"""1.9.x: the side topics of the change stream: `super` (the Super queue and the agent's talk) and `live:<name>` (the Live tab of one open task).

The rows are numbered events of the state hub. These two are not: they are made for the reader, from memory, and sent on its stream without a number (a line `ev` with `topic` and no `seq`),
so a page that is not looking at them is never told, the hub's list of events does not fill with them, and the numbers of the rows stay a line with no gap. Both are the answers the pages poll
today, sent when they changed; the endpoints stay (the fallback while the stream is down).

`super`: the view of `/api/super` (`super_view`, made from the hub's rows and the task folders as that endpoint always did) and the talk of `/api/super/talk`. One `Side` per board works them out
and keeps the last (`current`): the readers share it, so ten pages are one computation. It is worked out again when the hub's number or the chats' pulse moved (at most every MIN_GAP seconds), and every
VIEW_EVERY / TALK_EVERY seconds whatever happened (a task folder changes with no row changing). A change in time fields only (a wait that grew) is sent at most every TIME_EVERY seconds, as the rows do.
The talk goes as changes: the scalars that differ, and for the three lists (`messages`, `asks`, `says`) `{ids, put}`: all the ids in order and the entries that are new or changed. A list whose entries have no
unique id goes whole (an array).

`flows` (2.0): the dot of the Automation button and its words (`flowpage.entry`), once when a reader joins and each time a flow or an event moved; the page then asks `/api/flows` again.
`skillpins` (2.0): the names pinned for the `/ Skill` menu, sent as a line `{"t": "ev", "topic": "skillpins", "pins": [...]}` when they change (`skillsend.Pins.rev` moved) and once when a reader joins. From memory only: the pins file is not read here.

`ready` and `ready:live`: the answer of `/api/ready` (`Ready.latest`), sent when it changed, at most every READY_GAP seconds; `ready:live` asks as the Enter screen does (`live`), so the checks are kept fresh while it is held.

Nothing is worked out for a reader while no page is in front (`boardlook.Looks.watching()`): a page that is hidden is sent nothing and the board does no work for it; when a page comes in front the next look finds each topic due.

`live:<name>`: `VsLink.live` for the task, with the reader's own `rev` and `have`, so the answer is the one `/api/live` gives that page: whole at first, then only what changed (the items that did not change are stubs).
From the link's memory: no file, no call to the host. Only the tasks a reader named are looked at, at most LIVE_GAP apart.

`task:<name>`: the page of one task says it wants to be told when the task changed, so it asks for its parts only then (`Conn._task`). The line carries no data of the task, only what moved: `{"t": "ev", "topic": "task:<name>", "epoch", "mark"
(the hub's mark of the task), "v" (its row's version), "stream" (`[mtime_ns, size]` of `.task/stream.jsonl`, the one file the board's own chat link appends to with no mark), "any" (how many changes nobody could name the hub counted: they are part of every task's `mark`), "link" (a short digest of what the chat link
holds for the task, which the `core` part shows and no mark covers)}`. Sent once at subscribe and then when one of them differs from what that reader was last sent, looked at most every TASK_GAP seconds. From memory and one `os.stat`: no file is read.

This is what the board shows, never what decides whether a call is allowed: the gate and the hooks do not read it."""

from __future__ import annotations

import json
import threading
import time
from collections import deque
from typing import Any, Callable, Dict, List, Optional, Tuple

from core import meter
from core.paths import utc_now

from . import eventpage, flowpage, superaccounts, superadvice, superfacts, supernotes, superroute, superview, taskparts, tasklife

MIN_GAP = 0.25  # the least time between two works of the same kind, when only the hub's number or the pulse moved
VIEW_EVERY = 20.0  # the queue is worked out at least this often: the net under the signals (the hub's number, the chats' pulse) for a task folder that changes with no row changing (step 52: it was 5 s, and each look reads a file or more for every open task)
TALK_EVERY = 20.0  # the talk too: it is worked out at once when a signal moves, and TALK_THINKING while the agent thinks
TALK_THINKING = 1.5  # while the agent thinks the talk grows
TIME_EVERY = 30.0  # a change in time fields only
LIVE_GAP = 0.2  # the least time between two answers of one Live topic
READY_GAP = 1.0  # the least time between two looks at the Enter checks for one reader (`ready`, `ready:live`)
READY_TOPICS = ("ready", "ready:live")  # the answer of `/api/ready`, sent when it changed: `ready` is the kept answer (a quiet reader), `ready:live` keeps the checks fresh while it is asked (the Enter screen, the wizard)
MAX_LIVE = 8  # Live topics one reader may have
TASK_GAP = 0.25  # the least time between two looks at one `task:<name>` topic
STREAM_EVERY = 2.0  # the least often the stream file of a task is stat-ed when nothing else about the task moved (step 52: it was every look, up to 4 a second); a mark, a row version or the chat link's digest that moved asks for the stat at once
MAX_TASK = 4  # task topics one reader may have
TIME_KEYS = ("as_of", "waited_s", "waiting_s", "unheld_s", "idle_s", "oldest_s")  # change with the clock
LISTS = ("messages", "asks", "says")


def trouble(what: str) -> None:
    from . import statehub  # the hub's way of saying it (a traceback on the board's terminal); loaded when a board runs the hub
    statehub.trouble(what)


def super_view(board: Any) -> Dict[str, Any]:
    """What `/api/super` answers: the open tasks' waits, from the board's rows (the hub's, with the hub), and what the caller adds to them. Raises what it raises (the endpoint says 500)."""
    result = board.rows()
    superfacts.put(board.root, result.get("rows") or [])  # 1.8.4: held calls, the question, the delivery, an error or a stuck chat: put on the rows, so `build` stays a pure function
    view = superview.build(result, tasklife.age_up_limit(board.root))  # 1.8.4: an old wait moves up one group
    paths = {superview.name_of(row): str(row["task"]) for row in result.get("rows") or []}
    says = []
    for item in view["items"]:
        if item["why"] in ("stopped", "accept", "cancelled") and item["task"] in paths:
            said = superroute.said_of(board.link, paths[item["task"]], superroute.MAX_SAY)  # the agent's last words, from what the link holds
            if said:
                item["said"] = superroute.cut(said, superroute.MAX_SAID)  # the card's two lines
                item["said_blocks"] = superroute.blocks_of(item["said"])  # a reply opened on its card is drawn from them
                says.append({"id": item["id"], "task": item["task"], "why": item["why"], "text": said, "at": str(item.get("since") or "") or utc_now()})
    board.brain.note_waits([item for item in view["items"] if item["why"] in superadvice.WHYS])  # 1.9.20: a requirement, a plan, a write-back, a delivery or a held command that waits gets the super agent's reading (the card does not wait for it)
    board.brain.note_says(says)  # 1.8.43: the whole words go to the task's thread in the chat, once per wait
    view["closed"] = superview.closed_of(result.get("rows") or [])  # 1.8.17: the closed tasks the board lists (the newest `closed_shown`), to open again with `/api/super/send`
    view["closed_more"] = int(result.get("hidden") or 0)  # the older closed tasks the board does not list: the Closed button says "N+"
    view["making"] = (result.get("making") or []) + superview.handed_of(result.get("rows") or [])  # 1.8.5: chats the board made whose task is not there yet; 1.8.50: and closed tasks just handed to an agent
    box = getattr(board, "eventbox", None)
    if box is not None:
        view["events"] = box.brief()  # the event inbox's small object: the poll and the stream both carry it
        try:
            marks = eventpage.marks(box)  # the chip and the notes of the Super page: only while events are on
        except Exception:  # noqa: BLE001 - the queue goes without them
            trouble("super topic: the event marks failed")
            marks = None
        if marks is not None:
            view["eventui"] = marks
    return view


def live_key(board: Any, name: str) -> str:
    """The key the link holds a task's chat under (the row's `task`, which the page sends to `/api/live`), from the hub's rows; the name itself when the hub does not hold it."""
    hub = getattr(board, "hub", None)
    try:
        snap = hub.peek() if hub is not None and hasattr(hub, "peek") else hub.current() if hub is not None else None
        row = ((snap or {}).get("rows") or {}).get(name)
    except Exception:  # noqa: BLE001 - the name stands
        row = None
    return str(row.get("task") or name) if isinstance(row, dict) else name


def plain(value: Any) -> Any:
    """The value without the keys that change with the clock, at any depth."""
    if isinstance(value, dict):
        return {key: plain(item) for key, item in value.items() if key not in TIME_KEYS}
    if isinstance(value, list):
        return [plain(item) for item in value]
    return value


def signature(value: Any, strip: bool) -> str:
    return json.dumps(plain(value) if strip else value, sort_keys=True, default=str, separators=(",", ":"))


def talk_delta(prev: Optional[Dict[str, Any]], cur: Dict[str, Any]) -> Dict[str, Any]:
    """What the talk is now, as changes on `prev` (None: all of it). Empty when nothing differs."""
    out: Dict[str, Any] = {}
    for key, value in cur.items():
        if key not in LISTS and (prev is None or prev.get(key) != value):
            out[key] = value
    for key in LISTS:
        new = cur.get(key)
        if not isinstance(new, list):
            continue
        old = prev.get(key) if prev is not None and isinstance(prev.get(key), list) else None
        if old is not None and old == new:
            continue
        ids = [item.get("id") if isinstance(item, dict) else None for item in new]
        keys = [json.dumps(one, sort_keys=True, default=str) for one in ids]
        if any(one is None for one in ids) or len(set(keys)) != len(keys):
            out[key] = new  # no ids to go by: the page takes the list whole
            continue
        had = {json.dumps(item.get("id"), sort_keys=True, default=str): item for item in old or [] if isinstance(item, dict) and item.get("id") is not None}
        out[key] = {"ids": ids, "put": [item for item, one in zip(new, keys) if had.get(one) != item]}
    return out


class Side:
    """The queue and the talk of the Super view, worked out once for every reader (`current`)."""

    def __init__(self, board: Any, clock: Callable[[], float] = time.monotonic) -> None:
        self.board, self.clock = board, clock
        self.lock = threading.Lock()
        self.view: Optional[Dict[str, Any]] = None
        self.talk: Optional[Dict[str, Any]] = None
        self.vrev = self.trev = 0  # change numbers of the two; a reader sends what it has not got
        self._vsig = self._tsig = ""
        self._vexact = self._texact = ""
        self._vtime = self._ttime = -1e9
        self._mark: Any = None
        self._view_at = self._talk_at = self._last = -1e9
        root = getattr(board, "root", None)
        self.notes: Optional[supernotes.Notes] = supernotes.Notes(root) if root is not None else None  # step 6: the news of the tasks, written by code (a board with no root, a unit test of the hub, has none)
        self._nversion = 0
        self._lversion = 0  # the follow-up book's number the talk was last worked out with (`superloops`)
        self._ncode = 0  # the notes of today the talk's `accounts` counted
        self._aversion = 0  # the number of `brain.advice` the notes were last joined with
        self._sums: Dict[Any, str] = {}  # the stop summaries the notes were last joined with (by the `says` id)
        self.lags: "deque[Dict[str, Any]]" = deque(maxlen=64)  # per new note: when the work saw the item, when its topic was ready, when a reader was sent it (`lag`)

    def mark(self) -> Tuple[Any, str, int]:
        """(the hub's number, the chats' pulse, the numbers of the event inbox and of the words that went to the super agent): all from memory."""
        hub = getattr(self.board, "hub", None)
        seq = hub.current()["seq"] if hub is not None else 0
        try:
            pulse = self.board.link.pulse()
        except Exception:  # noqa: BLE001
            pulse = ""
        return seq, pulse, tuple(getattr(getattr(self.board, one, None), "version", 0) for one in ("eventbox", "brain"))

    def current(self) -> Tuple[int, int, Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
        """(the queue's number, the talk's number, the queue, the talk). Worked out here when due; the readers that come together share one work."""
        with self.lock:
            now = self.clock()
            mark = self.mark()
            moved = mark != self._mark and now - self._last >= MIN_GAP
            thinking = isinstance(self.talk, dict) and self.talk.get("state") == "thinking"
            if self.view is None or moved or now - self._view_at >= VIEW_EVERY:
                self._work_view(now)
            elif self.notes is not None and (self.notes.version != self._nversion or self._advised()):
                self._refresh_notes(now)  # the writer could not take a note: the topic says `memory_only` at once
            if self.talk is None or moved or self._noted() or self._looped() or now - self._talk_at >= (TALK_THINKING if thinking else TALK_EVERY):
                self._work_talk(now)
            if moved:
                self._mark, self._last = mark, now
            return self.vrev, self.trev, self.view, self.talk

    def _work_view(self, now: float) -> None:
        self._view_at = now
        try:
            found = super_view(self.board)
        except Exception:  # noqa: BLE001 - the readers keep the last queue
            trouble("super topic: the queue failed")
            return
        fresh: List[str] = []
        if self.notes is not None:
            try:
                fresh = self.notes.update(found)
                found["notes"] = self.notes.topic(found)
                self._join(found["notes"])
                self._nversion = self.notes.version
            except Exception:  # noqa: BLE001 - the queue goes without notes
                trouble("super topic: the notes failed")
        loops = getattr(self.board, "loops", None)
        if loops is not None:  # step 21: the follow-up book looks at the queue each time it is worked out (no thread of its own); its centre lines are notes
            try:
                if self.notes is not None:
                    self.notes.loop_open = loops.is_open
                if loops.check(found, self.notes.add_loop if self.notes is not None else None):
                    if self.notes is not None:
                        found["notes"] = self.notes.topic(found)
                        self._join(found["notes"])
                        self._nversion = self.notes.version
            except Exception:  # noqa: BLE001 - the queue goes without the book's news
                trouble("super topic: the follow-up book failed")
        self.view, self.vrev, self._vsig, self._vexact, self._vtime = self._put(found, self.vrev, self._vsig, self._vexact, self._vtime, now)
        for ident in fresh:
            self.lags.append({"id": ident, "seen": now, "ready": self.clock(), "rev": self.vrev, "pushed": None, "lag": None})

    def _refresh_notes(self, now: float) -> None:
        """The notes changed outside a work (the journal failed to take one): the same queue with the new `notes`."""
        try:
            found = dict(self.view or {}, notes=self.notes.topic(self.view or {}))  # type: ignore[union-attr]
            self._join(found["notes"])
            self._nversion = self.notes.version  # type: ignore[union-attr]
        except Exception:  # noqa: BLE001
            trouble("super topic: the notes failed")
            return
        self.view, self.vrev, self._vsig, self._vexact, self._vtime = self._put(found, self.vrev, self._vsig, self._vexact, self._vtime, now)

    def _advised(self) -> bool:
        """1.9.20: an advice of the super agent began or came in since the notes were last joined (a number in memory: no file is read to know)."""
        waits = getattr(getattr(self.board, "brain", None), "advice", None)
        return waits is not None and getattr(waits, "version", 0) != self._aversion

    def _join(self, topic: Dict[str, Any]) -> None:
        """The stop summary of the super agent hangs under the note of its wait: the note items get `summary` (the brain's sentences, by task, why and since of the note)."""
        found = getattr(getattr(self.board, "brain", None), "summaries", None)
        sums = found() if callable(found) and self.notes is not None else {}
        for item in topic.get("items") or []:
            note = self.notes.notes.get(item.get("id")) if sums and self.notes is not None else None
            if note is not None and (note["task"], note["why"], note["since"]) in sums:
                item["summary"] = sums[(note["task"], note["why"], note["since"])]
        found = getattr(getattr(self.board, "brain", None), "relays", None)
        told = found() if callable(found) and sums and self.notes is not None else {}
        for item in topic.get("items") or []:
            note = self.notes.notes.get(item.get("id")) if told and self.notes is not None else None
            if note is not None and (note["task"], note["why"], note["since"]) in told:
                item["relay"] = told[(note["task"], note["why"], note["since"])]
        waits = getattr(getattr(self.board, "brain", None), "advice", None)
        self._aversion = getattr(waits, "version", 0)
        found = getattr(getattr(self.board, "brain", None), "advices", None)
        advice = found() if callable(found) and self.notes is not None else {}
        for item in topic.get("items") or []:
            note = self.notes.notes.get(item.get("id")) if advice and self.notes is not None else None
            if note is not None and (note["task"], note["why"], note["since"]) in advice:
                item["advice"] = dict(advice[(note["task"], note["why"], note["since"])], why=note["why"])  # why: the page words the document (requirement or plan)

    def sent(self, rev: int) -> None:
        """A reader was sent the queue of number `rev`: the notes new up to it have been pushed; their `lag` is the time since the work that first saw their item (the hub's own clock)."""
        with self.lock:
            now = self.clock()
            for record in self.lags:
                if record["pushed"] is None and record["rev"] <= rev:
                    record["pushed"], record["lag"] = now, now - record["seen"]
                    meter.add("super.note.lag", record["lag"])

    def _looped(self) -> bool:
        """The follow-up book changed since the talk was worked out: the talk's `loops` (the tray) changes."""
        loops = getattr(self.board, "loops", None)
        return loops is not None and loops.version != self._lversion

    def _noted(self) -> bool:
        """A note was written since the talk was worked out: its `accounts` count changes."""
        return self.notes is not None and isinstance(self.talk, dict) and isinstance(self.talk.get("accounts"), dict) and self.notes.today() != self._ncode

    def _work_talk(self, now: float) -> None:
        self._talk_at = now
        try:
            found = self.board.brain.talk()
        except Exception:  # noqa: BLE001 - the readers keep the last talk
            trouble("super topic: the talk failed")
            return
        if self.notes is not None and isinstance(found.get("accounts"), dict):  # the chat does not know the notes: code does
            self._ncode = self.notes.today()
            found = dict(found, accounts=superaccounts.with_notes(found["accounts"], self._ncode))
        loops = getattr(self.board, "loops", None)
        if loops is not None:
            self._lversion = loops.version
        self.talk, self.trev, self._tsig, self._texact, self._ttime = self._put(found, self.trev, self._tsig, self._texact, self._ttime, now)
        sums = {item["id"]: item["summary"] for item in found.get("says") or [] if isinstance(item, dict) and item.get("summary")}
        if sums != self._sums:
            self._sums = sums
            if self.notes is not None and self.view is not None and self.view.get("notes"):
                self._refresh_notes(now)  # a sentence came in: the notes carry it at once

    @staticmethod
    def _put(found: Dict[str, Any], rev: int, sig: str, exact: str, at: float, now: float) -> Tuple[Dict[str, Any], int, str, str, float]:
        """The new number: up when the value differs beyond the time fields, or when only those differ and TIME_EVERY has passed since the last number."""
        new_sig, new_exact = signature(found, True), signature(found, False)
        if new_sig != sig:
            return found, rev + 1, new_sig, new_exact, now
        if new_exact != exact and now - at >= TIME_EVERY:
            return found, rev + 1, new_sig, new_exact, now
        return found, rev, sig, exact, at


class Conn:
    """What one reader of the stream has been sent of the side topics. `lines()` gives the lines that are due."""

    def __init__(self, board: Any, topics: List[str], clock: Callable[[], float] = time.monotonic) -> None:
        self.board, self.clock = board, clock
        self.side = getattr(board, "side", None)
        self.looks = getattr(board, "looks", None)
        self.super = "super" in topics and self.side is not None
        self.ready: Dict[str, Dict[str, Any]] = {name: {"sig": "", "at": -1e9} for name in READY_TOPICS if name in topics and getattr(board, "ready", None) is not None}
        self.pins: Optional[Dict[str, Any]] = {"rev": None} if "skillpins" in topics and getattr(board, "pins", None) is not None else None
        self.flows: Optional[Dict[str, Any]] = {"rev": None} if "flows" in topics and getattr(board, "flowbox", None) is not None else None
        self.live: Dict[str, Dict[str, Any]] = {}
        for topic in topics:
            if topic.startswith("live:") and len(self.live) < MAX_LIVE and getattr(board, "link", None) is not None:
                self.live[topic[5:]] = {"rev": "", "have": -1, "at": -1e9}
        self.tasks: Dict[str, Dict[str, Any]] = {}
        for topic in topics:
            if topic.startswith("task:") and len(self.tasks) < MAX_TASK and getattr(board, "hub", None) is not None:
                self.tasks[topic[5:]] = {"sig": None, "at": -1e9}
        self.vrev = self.trev = 0
        self.prev_talk: Optional[Dict[str, Any]] = None

    def wants(self) -> bool:
        return self.super or bool(self.live) or bool(self.tasks) or bool(self.ready) or self.pins is not None or self.flows is not None

    def watching(self) -> bool:
        """1.9.x: a page looks (is connected and in front). With no looks (a board without the hub, a test) it counts as looking."""
        return self.looks is None or self.looks.watching()

    def fast(self) -> bool:
        """True when a Live topic is followed and a page looks: the chat changes between the hub's events, so the stream looks at the link more often."""
        return bool(self.live) and self.watching()

    def slow(self) -> bool:
        """True when only task topics are followed: the stream looks at the hub's marks and one stat at the TASK_GAP pace (a hook changes a task between the hub's events)."""
        return bool(self.tasks) and not self.live and self.watching()

    def lines(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        if not self.watching():
            return out  # no page in front: nothing is worked out for a page that is not looking; the first look after one comes back finds each topic due (the gaps have long passed)
        if self.super and self.side is not None:
            try:
                out.extend(self._super())
            except Exception:  # noqa: BLE001 - a fault here must not end the stream
                trouble("super topic failed")
        for name, held in self.live.items():
            try:
                found = self._live(name, held)
            except Exception:  # noqa: BLE001
                trouble("live topic failed")
                continue
            if found is not None:
                out.append(found)
        for name, held in self.tasks.items():
            try:
                found = self._task(name, held)
            except Exception:  # noqa: BLE001
                trouble("task topic failed")
                continue
            if found is not None:
                out.append(found)
        if self.pins is not None:
            rev, names = self.board.pins.snapshot()
            if rev != self.pins["rev"]:
                self.pins["rev"] = rev
                out.append({"t": "ev", "topic": "skillpins", "pins": names})
        rev = (self.board.flowbox.version, getattr(getattr(self.board, "eventbox", None), "version", 0)) if self.flows is not None else None  # the page's blocks of watched sources move with the inbox
        if self.flows is not None and rev != self.flows["rev"]:
            self.flows["rev"] = rev
            try:
                out.append({"t": "ev", "topic": "flows", "flows": flowpage.entry(self.board.flowbox)})
            except Exception:  # noqa: BLE001
                trouble("flows topic failed")
        for name, held in self.ready.items():
            try:
                found = self._ready(name, held)
            except Exception:  # noqa: BLE001
                trouble("ready topic failed")
                continue
            if found is not None:
                out.append(found)
        return out

    def _ready(self, name: str, held: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """The answer of `/api/ready` for this reader (the stream is paired), sent when it differs from the last one sent. `ready:live` asks as the Enter screen does, so the checks are kept fresh while it is held."""
        now = self.clock()
        if now - held["at"] < READY_GAP:
            return None
        held["at"] = now
        answer = self.board.ready.latest(True, name == "ready:live", block=False)
        sig = json.dumps(answer, sort_keys=True, default=str, separators=(",", ":"))
        if sig == held["sig"]:
            return None
        held["sig"] = sig
        return {"t": "ev", "topic": name, "ready": answer}

    def _super(self) -> List[Dict[str, Any]]:
        vrev, trev, view, talk = self.side.current()  # type: ignore[union-attr]
        line: Dict[str, Any] = {"t": "ev", "topic": "super"}
        if view is not None and vrev != self.vrev:
            line["queue"] = view
            self.vrev = vrev
            self.side.sent(vrev)  # type: ignore[union-attr]
        if talk is not None and trev != self.trev:
            delta = talk_delta(self.prev_talk, talk)
            if delta:
                line["talk"] = delta
            self.prev_talk, self.trev = talk, trev
        return [line] if len(line) > 2 else []

    def _live(self, name: str, held: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        now = self.clock()
        if now - held["at"] < LIVE_GAP:
            return None
        ask = getattr(self.board, "live_answer", None) or self.board.link.live  # 1.9.2 (U8): with the task's state as the rows say it (`Board.live_answer`)
        answer = ask(live_key(self.board, name), held["rev"], held["have"])
        if not isinstance(answer, dict) or answer.get("same") or "rev" not in answer:
            return None
        held["at"] = now
        held["rev"] = str(answer["rev"])
        number = answer.get("n")
        held["have"] = number if isinstance(number, int) and not isinstance(number, bool) else -1
        return {"t": "ev", "topic": "live:" + name, "live": answer}

    def _task(self, name: str, held: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        now = self.clock()
        if now - held["at"] < TASK_GAP:
            return None
        held["at"] = now
        hub = self.board.hub
        if held["sig"] is None and hasattr(hub, "wake"):
            hub.wake(name)  # 1.9.2 (P3): the page opened this task: a task that rests is read once, and counts as heard of (it is no keep-alive: a page that stays open does nothing more)
        snap = hub.peek() if hasattr(hub, "peek") else hub.current()
        row = ((snap or {}).get("rows") or {}).get(name)
        row = row if isinstance(row, dict) else {}
        task = str(row.get("task") or "")
        stream = link = None
        if task and getattr(self.board, "root", None) is not None:
            view = getattr(self.board, "part_link_view", None)
            if view is not None:
                link = taskparts.digest(view(task, name))[:16]
            moved = [str(getattr(hub, "epoch", "")), hub.mark(name), row.get("v"), link, hub.mark("")]
            resting = held["sig"] is not None and hasattr(hub, "dormant") and name in hub.dormant()  # 1.9.2 (P3): a task that rests writes nothing to its stream file (a turn, a hook call, a message would wake it first): the last stat stands
            if held["sig"] is not None and (resting or (held.get("moved") == moved and now - held.get("stat_at", -1e9) < STREAM_EVERY)):
                stream = held["sig"][3]  # nothing the board knows of moved and the stat was taken lately: the last one stands
                meter.add("topic.task.stat.kept")
            else:
                stat = taskparts._stat_of(taskparts.chatstream.stream_file(self.board.root, task))
                stream = list(stat) if stat is not None else None
                held["moved"], held["stat_at"] = moved, now
                meter.add("topic.task.stat")
        sig = [str(getattr(hub, "epoch", "")), hub.mark(name), row.get("v"), stream, link, hub.mark("")]  # `hub.mark("")`: the changes nobody could name (they are in every task's mark)
        if held["sig"] == sig:
            return None
        held["sig"] = sig
        return {"t": "ev", "topic": "task:" + name, "epoch": sig[0], "mark": sig[1], "v": sig[2], "stream": sig[3], "link": sig[4], "any": sig[5]}
