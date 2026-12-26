"""1.9.x: the three paths of the board's change stream (`/api/stream`, `/api/state`, `/api/notice`). Each is a function the request handler calls.

They read the state hub (`statehub.Hub`) of the board: one place that works out the rows, many readers. A stream is a response that is not closed (the server answers HTTP/1.0: the end of the stream is the end of
the connection). Each stream has its own thread, so a slow or dead reader holds up no other reader and not the hub."""

from __future__ import annotations

import json
import re
import select
import socket
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from core import meter, tasks

from . import boardlook, boardtopics

BEAT = 15.0  # seconds without any other line, then a `beat` line (the page treats 30 s of silence as a dead stream)
LIVE_SLICE = 0.15  # the same with a Live tab followed: a chat changes between the hub's events, and the link's memory is looked at this often
TASK_SLICE = 0.25  # the same with only a task page's topic followed (boardtopics.TASK_GAP)
SLICE = 0.5  # seconds a stream waits on the hub at most: it then looks at the client and at the stop of the board
WRITE_LIMIT = 5.0  # seconds one write to a reader may take: a reader that does not read is dropped, not waited for
STATE_WAIT = 25.0  # the longest `/api/state` holds an answer
TOPICS = ("rows", "acts")  # the numbered topics: the hub's events
SIDE = ("super", "ready", "ready:live", "skillpins", "flows")  # 1.9.x: topics made for the reader and sent with no number (`boardtopics`); `live:<name>` is the other, one for each open Live tab. Others in a request are left out
PARTS = ("state", "files", "calls", "approvals", "log", "wait", "watch")  # what a notice may say changed (1.9: `wait` a watched job changed, `watch` one was handed over)
NAME = re.compile(r'[^\\/:*?"<>|\x00-\x1f]{1,200}')  # a task folder name: no path, no characters a folder cannot have
NOTICES_PER_SECOND = 50
LOCAL = ("127.0.0.1", "::1", "::ffff:127.0.0.1")


class Limit:
    """At most `count` calls in each second; the rest are dropped (the next reconcile finds what they meant). One lock, no disk."""

    def __init__(self, count: int = 0, clock: Callable[[], float] = time.monotonic) -> None:
        self.count = count or NOTICES_PER_SECOND  # read when made, so a test can change it
        self.clock = clock
        self.lock = threading.Lock()
        self.second = 0
        self.used = 0

    def take(self) -> bool:
        now = int(self.clock())
        with self.lock:
            if now != self.second:
                self.second, self.used = now, 0
            if self.used >= self.count:
                return False
            self.used += 1
            return True


def wanted(data: Dict[str, Any]) -> List[str]:
    """The topics the request asks for, only those this release knows (each once; at most `boardtopics.MAX_LIVE` Live topics)."""
    found = data.get("topics")
    out: List[str] = []
    for topic in found if isinstance(found, list) else []:
        if not isinstance(topic, str) or topic in out:
            continue
        if topic in TOPICS or topic in SIDE:
            out.append(topic)
        elif topic.startswith("task:") and NAME.fullmatch(topic[5:]) is not None and not topic.startswith("task:.") and sum(1 for one in out if one.startswith("task:")) < boardtopics.MAX_TASK:
            out.append(topic)  # 1.9.x: a task page asks to be told when its task changed
        elif topic.startswith("live:") and NAME.fullmatch(topic[5:]) is not None and not topic.startswith("live:.") and sum(1 for one in out if one.startswith("live:")) < boardtopics.MAX_LIVE:
            out.append(topic)
    return out


def number(value: Any, default: float = 0.0, high: float = 1e12) -> float:
    """A number of a request body as a float from 0 to `high`; the default for anything else (a huge integer, negative, nan, inf, a string, a bool, a list)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    try:
        found = float(value)
    except OverflowError:
        return default
    return found if 0.0 <= found <= high else default


def whole(value: Any) -> int:
    return int(number(value, 0.0, 9e15))


PAGE_MS_MAX = 3.6e6  # an hour: a page report with a longer time is not a measure
PAGE_COUNT_MAX = 1e6


def page_report(data: Dict[str, Any]) -> None:
    """1.9.x: what the page measured about itself since its last report, `pg` in the body of a stream, state or look request (memory only, never sent back or stored by name):
    `lt` long tasks (count), `ltsum` and `ltmax` their total and longest time in ms; `lag` stream events taken, `lagsum` and `lagmax` how late they came in ms (counted by the page against the first line of its connection,
    so the clock of the page and the clock of the board need not agree). Numbers only, each clamped; anything else is ignored. Never raises."""
    try:
        if not meter.enabled():
            return None
        found = data.get("pg")
        if not isinstance(found, dict):
            return None
        count, total, top = (number(found.get(key), 0.0, high) for key, high in (("lt", PAGE_COUNT_MAX), ("ltsum", PAGE_MS_MAX * 100), ("ltmax", PAGE_MS_MAX)))
        if count >= 1:
            meter.add("page.longtask", min(total, PAGE_MS_MAX * 100) / 1000.0, n=int(count), peak=top / 1000.0)  # n long tasks, their sum; max_ms is the longest one
        count, total, top = (number(found.get(key), 0.0, high) for key, high in (("lag", PAGE_COUNT_MAX), ("lagsum", PAGE_MS_MAX * 100), ("lagmax", PAGE_MS_MAX)))
        if count >= 1:
            meter.add("page.lag", total / 1000.0, n=int(count), peak=top / 1000.0)  # n events, their summed lateness; max_ms is the latest one
    except Exception:  # noqa: BLE001 - a note about the page never breaks a request
        return None


def snapshot(current: Dict[str, Any], topics: List[str]) -> Dict[str, Any]:
    """The snap (section 4.1) of the topics asked for."""
    snap: Dict[str, Any] = {}
    if "rows" in topics:
        extra = current.get("extra") or {}
        snap.update({"rows": current.get("rows") or {}, "order": current.get("order") or [], "hidden": extra.get("hidden", 0), "making": extra.get("making") or []})
    return snap


def catch_up(hub: Any, current: Dict[str, Any], since: Any, epoch: Any) -> Optional[List[Dict[str, Any]]]:
    """The events after `since` when the page's epoch is the hub's and the hub still has them all, else None (the page needs a snap)."""
    if since < 1 or epoch != current.get("epoch"):
        return None
    return hub.since(since, epoch)


def alive(connection: Any) -> bool:
    """False when the client closed its side. A readable socket with nothing to read is a closed one."""
    try:
        readable, _w, _x = select.select([connection], [], [], 0)
        return not (readable and connection.recv(1, socket.MSG_PEEK) == b"")
    except (OSError, ValueError):
        return False


def put(handler: Any, line: Dict[str, Any]) -> bool:
    """One line to the reader. False when it is gone or too slow."""
    try:
        handler.wfile.write(json.dumps(line, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n")
        handler.wfile.flush()
        return True
    except (OSError, ValueError):  # a timeout is an OSError too
        return False


def page_of(handler: Any, data: Dict[str, Any]) -> str:
    """The page's own name in the body (`page`), else one for this connection."""
    return boardlook.page_id(data.get("page")) or "conn-%x" % id(handler)


_NEWEST: Dict[str, int] = {}  # 1.9.x: a page's name -> the number of its newest stream
_NEWEST_LOCK = threading.Lock()
_NEWEST_MAX = 400  # names remembered: the pages with a stream open now (a name goes when its stream ends); past this many open at once the oldest goes


def newest(name: str) -> Callable[[], bool]:
    """1.9.x: one stream a page. A page that opens a stream again (other topics, a reconnect) has given up the one before; that one ends at its next look, even when nothing tells the board
    the client went away (a proxy between them keeps the connection open). Without this an abandoned stream that held `ready:live` kept the Enter checks worked out every two seconds."""
    with _NEWEST_LOCK:
        number = _NEWEST.pop(name, 0) + 1
        _NEWEST[name] = number
        while len(_NEWEST) > _NEWEST_MAX:
            _NEWEST.pop(next(iter(_NEWEST)))
    return lambda: _NEWEST.get(name) == number


def forget(name: str, current: Callable[[], bool]) -> None:
    """The stream of this page ended: its name is forgotten unless a newer stream of the page holds it, so a flood of other names never pushes out a page that is still connected."""
    with _NEWEST_LOCK:
        if current():
            _NEWEST.pop(name, None)


def stream(handler: Any, board: Any, data: Dict[str, Any]) -> None:
    """`POST /api/stream` (3.1). Returns when the client goes away, the board stops, a newer stream of the same page began, or the reader falls behind.
    1.9.x: the page that holds it is counted as one that looks (`boardlook`): `visible` in the body says whether it is in front (not said: it is)."""
    looks = getattr(board, "looks", None)
    if looks is None or getattr(board, "hub", None) is None:
        return serve(handler, board, data)
    name = page_of(handler, data)
    meter.add("stream.open")
    page_report(data)
    looks.seen(name, data.get("visible") is not False, stream=True, number=data.get("n"))
    current_one = newest(name) if boardlook.page_id(data.get("page")) else None
    try:
        return serve(handler, board, data, current_one)
    finally:
        if current_one is not None:
            forget(name, current_one)
        looks.gone(name)


def look(handler: Any, board: Any, data: Dict[str, Any]) -> None:
    """`POST /api/look` (1.9.x): a page says whether it is in front (the person left its tab or came back). `here` (1.9.21): the word of a page that holds no stream. No change of any task."""
    looks = board.looks
    page_report(data)
    here = data.get("here") is True  # 1.9.21: a page without a stream (the setup page) says it is here; it counts as a page that polls does, POLL_KEEP_S after each word
    looks.seen(page_of(handler, data), data.get("visible") is not False, poll=here, number=data.get("n"))  # a repeat of the same state is no new look: `seen` fires only when the page comes in front
    return handler.answer(200, {"ok": True})


def serve(handler: Any, board: Any, data: Dict[str, Any], current_one: Optional[Callable[[], bool]] = None) -> None:
    hub = board.hub
    topics, since, epoch = wanted(data), whole(data.get("since")), data.get("epoch")
    current = hub.current()
    missed = catch_up(hub, current, since, epoch)
    handler.send_response(200)
    handler.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("X-Accel-Buffering", "no")
    handler.end_headers()
    handler.close_connection = True
    try:
        handler.connection.settimeout(WRITE_LIMIT)
    except OSError:
        return None
    if missed is None:
        last = current["seq"]
        first: Dict[str, Any] = {"t": "hello", "epoch": current["epoch"], "seq": last, "snap": snapshot(current, topics)}
    else:
        last = since
        first = {"t": "hello", "epoch": current["epoch"], "seq": last}
    if not put(handler, first):
        return None
    spoke = time.monotonic()
    epoch = current["epoch"]
    side = boardtopics.Conn(board, topics)
    while not (board.sweeping.is_set() or board.stop_asked.is_set()):
        if not alive(handler.connection):
            return None
        if current_one is not None and not current_one():  # the page opened another stream: this one is given up
            meter.add("stream.superseded")
            return None
        news = hub.since(last, epoch)
        if news is None:  # more happened than the hub keeps: the page connects again from nothing
            put(handler, {"t": "resync"})
            return None
        for event in news:  # every event goes out, whatever the topics: a page that skipped one would see a gap in the numbers
            if not put(handler, {**event, "t": "ev", "ts": int(time.time() * 1000)}):  # `ts`: when it was sent, for the page's lateness measure (it compares its own clock to itself, see `page_report`)
                return None
            last = max(last, whole(event.get("seq")))
            spoke = time.monotonic()
        more = side.lines() if side.wants() else []  # 1.9.x: the Super queue and the open Live tabs, after the rows of the same round
        for line in more:
            if not put(handler, line):
                return None
            spoke = time.monotonic()
        if news or more:
            continue
        hub.wait(last, min(LIVE_SLICE if side.fast() else TASK_SLICE if side.slow() else SLICE, max(0.01, BEAT - (time.monotonic() - spoke))))
        if time.monotonic() - spoke >= BEAT:
            if not put(handler, {"t": "beat", "seq": last}):
                return None
            spoke = time.monotonic()
    return None


def state(handler: Any, board: Any, data: Dict[str, Any]) -> None:
    """`POST /api/state` (3.2): the long poll. At once when something newer is there, else it holds up to `wait` seconds."""
    hub = board.hub
    meter.add("stream.poll")
    page_report(data)
    looks = getattr(board, "looks", None)
    if looks is not None:
        looks.seen(page_of(handler, data), data.get("visible") is not False, poll=True, number=data.get("n"))
    topics, since, epoch = wanted(data), whole(data.get("since")), data.get("epoch")
    limit = min(STATE_WAIT, number(data.get("wait"), 0.0))
    current = hub.current()
    missed = catch_up(hub, current, since, epoch)
    if missed is None:
        return handler.answer(200, {"epoch": current["epoch"], "seq": current["seq"], "snap": snapshot(current, topics)})
    end = time.monotonic() + limit
    while not missed and time.monotonic() < end and not (board.sweeping.is_set() or board.stop_asked.is_set()):
        hub.wait(since, min(SLICE, max(0.01, end - time.monotonic())))
        missed = hub.since(since, current["epoch"])
        if missed is None:
            current = hub.current()
            return handler.answer(200, {"epoch": current["epoch"], "seq": current["seq"], "snap": snapshot(current, topics)})
    seq = max([since] + [whole(event.get("seq")) for event in missed])
    return handler.answer(200, {"epoch": current["epoch"], "seq": seq, "events": [{**event, "t": "ev"} for event in missed]})


def notice(handler: Any, board: Any, data: Dict[str, Any]) -> None:
    """`POST /api/notice` (3.6): no pairing, because the `harness` command has none. It can do one thing: tell the hub that a task is worth a new look.
    The input is never sent back and never logged. The answer is always `ok`: it must not tell a person on this computer which tasks exist. Order inside: the shape (memory),
    the rate limit, then the one look at the disk (does the task exist)."""
    hub = board.hub
    name, part = data.get("task"), data.get("part")
    if name is None and part == "skills":  # 2.0: `harness skill pin` wrote the pins file (INTERFACE 6b): not about a task; the board reads the file once and tells the pages that follow `skillpins`. It tells the caller nothing
        if handler.client_address[0] in LOCAL and board.notices.take() and getattr(board, "pins", None) is not None and board.pins.heard():
            hub.touch()
        return handler.answer(200, {"ok": True})
    shaped = handler.client_address[0] in LOCAL and isinstance(name, str) and isinstance(part, str) and part in PARTS and NAME.fullmatch(name) is not None and not name.startswith(".")
    if not shaped or not board.notices.take() or not tasks.find(board.root, name):
        return handler.answer(200, {"ok": True})
    hub.touch(name, part)
    heard = getattr(board, "watch_heard", None)
    if part == "watch" and callable(heard):
        heard(name, part)  # 1.9: a job was handed over: the watcher looks now (LJ-2)
    return handler.answer(200, {"ok": True})
