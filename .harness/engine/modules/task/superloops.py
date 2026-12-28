"""The follow-up book of the super agent (super agent rework, step 21; design section 8 and DESIGN-memory section 5): what the person waits for, kept by code. No model, no credits.

  Loops(root, now=None).open_reply(task, cid, moment)    the board pressed a message (`send`, `steer`, `reopen` with text) for the person and it went out: wait for the task's reply.
  Loops.open_follow(task, wait, at, cid)                 the `follow` proposal: `done` (tell me when the task finishes or stops) or `time` (tell me at `at`). `{ok, id}` or `{ok: false, why}` (`wait`, `at`, `past`).
  Loops.remove_cid(cid, task)                            the undo of a `follow`: the loop that press opened is taken away. `{ok}` or `{ok: false, why: gone}`.
  Loops.check(view, notify, moment)                      called by the work of the `super` topic (`boardtopics.Side`) each time the queue is worked out; closes, clears and reminds. Gives how many loops changed.
  Loops.summary()                                        `{open, overdue, items: [{id, task, wait, opened, due, overdue}]}` for the tray (`superbrain.talk`).

The file is `loops.json` of the home (code-owned; only open loops are kept, closed ones live in the journal): `{format, next, loops: [loop]}`; a loop is
`{id, task, wait: reply | done | time, why: sent | follow, opened, due, n, worked, cid, state: open}`. `due` is the time of the next reminder (`reply`), the time to remind (`time`), "" for `done`; `n` counts the reminders given;
`worked` is true once the task was seen to work after the loop opened.

A loop with `wait: outside` (something the board does not hold: `on` = `<form>:<number>`, `source`, `connection`) is looked at by `superfollow.Watcher`; it also has `seen` (the state of `sources.advance`), `next`, `ends`,
`looks` (good looks so far) and `failed` (the last look failed), and `task` may be "". The file may hold `wake`: follow-ups that ended and are still to be told (`superfollow.step` takes them, `drop_wakes` removes them),
and `told`: the things whose news ended a follow-up and when it happened, so that the event watch does not tell the same news a second time (`covers`).
With a `waker` set (the board's super agent) a `done` follow-up that ends goes there instead of giving its centre line.

Rules:
  reply   closed when the task ends a turn after `opened` (an item of the task began at or after `opened`, or the task was seen working and does not now). Reminder at 30 minutes, then each time the wait doubles (60, 120, ...): one centre line each.
  done    closed by the same sign; no reminder: the tray turns the loop `overdue` after 30 minutes.
  time    at `due` one centre line, then closed.
  A loop whose task is not an open task of the board (closed, archived) is cleared: a journal line, no centre line. A turn the person cancelled closes a loop with no centre line.
  At most MAX_OPEN open loops: a new one drops the oldest, with a journal line and a centre line.

Every change is a `loop` line of the journal `{id, state: opened | closed | overdue | cleared | dropped, task, wait, why, ...}`. A centre line is a `note` of `supernotes` (`Notes.add_loop`) with a `why` of NOTE below:
`loop-reply` / `loop-done` (the task answered; `said`: its own words, 120 characters), `loop-late` (`said`: the whole minutes waited; `since`: `<id>:<n>`), `loop-time` (the time came), `loop-dropped` (the book was full). They are made inside `check`
(notices wait in memory until `check` has somewhere to put them), so the writers of the book (the board's press thread) never touch the notes. Nothing here calls a model, presses a button or changes a task.
"""

from __future__ import annotations

import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from core import sources

from . import superhome, superjournal, supernotes

FILE = "loops.json"
FORMAT = 1
MAX_OPEN = 50
LATE = 30 * 60  # seconds: a reply that takes this long is late; then again each time the wait doubles
WAITS = ("reply", "done", "time", "outside")
ON_FORM = re.compile(r"^[a-z][a-z0-9-]{0,15}:\d{1,12}$")
OUTSIDE_KEYS = ("on", "source", "connection", "next", "ends")
FOLLOWS = ("done", "time")  # what the agent may ask for
NO_ANSWER = ("stuck", "propose")  # queue items that do not say the task ended or answered: a stuck chat still runs, and a new task it proposes is a card of its own while it goes on
NOTE = {"reply": "loop-reply", "done": "loop-done", "late": "loop-late", "time": "loop-time", "dropped": "loop-dropped"}
WORKING = ("work", "start")  # `superview` mate states of a chat that runs (a `stuck` one runs too: `_judge` adds it)
SAID_CHARS = 120
OUTBOX_MAX = 100
AT_FORM = re.compile(r"^(\d{1,2}):(\d{2})$")
AT_MAX = 40


def stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_at(text: Any, now: datetime) -> Optional[datetime]:
    """The time a `time` follow-up means, as an aware datetime: `HH:MM` is the next such time on the local clock (today, else tomorrow); an ISO time with no offset is local too. None when it is not a time."""
    flat = str(text or "").strip()
    if not flat or len(flat) > AT_MAX:
        return None
    clock = AT_FORM.match(flat)
    if clock:
        hour, minute = int(clock.group(1)), int(clock.group(2))
        if hour > 23 or minute > 59:
            return None
        found = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        return found if found > now else found + timedelta(days=1)
    try:
        found = datetime.fromisoformat(flat.replace("Z", "+00:00"))
    except ValueError:
        return None
    if not 2000 <= found.year <= 2999:
        return None  # a year near the end of the calendar overflows when the time is moved to the local zone (breaker, delivery 2-3)
    return found if found.tzinfo else found.replace(tzinfo=now.tzinfo)


def valid_at(text: Any) -> bool:
    """The form of `at` alone (the proposal check has no clock): `HH:MM` or an ISO time."""
    flat = str(text or "").strip()
    return parse_at(flat, datetime(2000, 1, 1, tzinfo=timezone.utc)) is not None


def open_items(root: Path) -> List[Dict[str, Any]]:
    """`[{id, task, wait, opened, due}]` (an outside one also `on`, `connection`, `ends`) of the open loops as the file holds them, oldest first (read only, no lock: `supercontext` tells a new chat). Never raises."""
    try:
        found = superhome.read_json(Path(root), FILE).value
        loops = found.get("loops") if isinstance(found, dict) else None
        return [{"id": str(one["id"]), "task": one["task"], "wait": one["wait"], "opened": str(one["opened"]), "due": str(one.get("due") or ""), **({"on": str(one.get("on") or ""), "connection": str(one.get("connection") or ""), "ends": str(one.get("ends") or "")} if one["wait"] == "outside" else {})} for one in loops or []
                if isinstance(one, dict) and one.get("wait") in WAITS and isinstance(one.get("task"), str) and isinstance(one.get("id"), str) and one.get("opened")]
    except Exception:  # noqa: BLE001 - a helper
        return []


class Loops:
    """The open loops of one board. One lock; the file is read once and written on each change."""

    def __init__(self, root: Path, now: Optional[Callable[[], datetime]] = None) -> None:
        self.root = Path(root)
        self.now = now or superhome.now
        self.lock = threading.RLock()
        self.version = 0  # up at each change: the talk is worked out again
        self.lost = 0  # changes the file did not take (the loops stay in memory)
        self.items: List[Dict[str, Any]] = []  # open loops, oldest first
        self.next = 1
        self.outbox: List[Dict[str, str]] = []  # centre lines waiting for `check`: {task, why, since, said}
        self.woke: List[Dict[str, Any]] = []  # follow-ups that ended and are not told yet (see the head)
        self.told: Dict[str, str] = {}  # the outside things whose news ended a follow-up, and when that news happened: `covers`
        self.waker: Optional[Callable[[], Any]] = None  # the super agent: called (with no lock) when `woke` grows
        self.watcher: Optional[Callable[[], Any]] = None  # called (with no lock) when an outside follow-up opens
        self._loaded = False

    # --- the file ------------------------------------------------------------------------------------

    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        found = superhome.read_json(self.root, FILE).value
        if not isinstance(found, dict):
            return
        loops = found.get("loops")
        for one in loops if isinstance(loops, list) else []:
            if isinstance(one, dict) and one.get("wait") in WAITS and isinstance(one.get("task"), str) and isinstance(one.get("id"), str) and one.get("opened"):
                loop = {"id": one["id"], "task": one["task"], "wait": one["wait"], "why": str(one.get("why") or ""), "opened": str(one["opened"]), "due": str(one.get("due") or ""),
                        "n": int(one["n"]) if isinstance(one.get("n"), int) else 0, "worked": one.get("worked") is True, "cid": str(one.get("cid") or ""), "state": "open"}
                if one["wait"] == "outside":
                    if not all(isinstance(one.get(key), str) and one[key] for key in OUTSIDE_KEYS):
                        continue
                    loop.update({key: one[key] for key in OUTSIDE_KEYS}, seen=one["seen"] if isinstance(one.get("seen"), dict) else {},
                                looks=one["looks"] if isinstance(one.get("looks"), int) else 0, failed=one.get("failed") is True)
                self.items.append(loop)
        woke = found.get("wake")
        self.woke = [dict(one) for one in woke if isinstance(one, dict) and isinstance(one.get("id"), str) and isinstance(one.get("end"), str)] if isinstance(woke, list) else []
        told = found.get("told")
        self.told = {key: one for key, one in told.items() if isinstance(one, str)} if isinstance(told, dict) else {}
        kept = found.get("notices")
        self.outbox = [dict(one) for one in kept if isinstance(one, dict) and all(isinstance(one.get(key), str) for key in ("task", "why", "since", "said"))] if isinstance(kept, list) else []
        number = found.get("next")
        self.next = number if isinstance(number, int) and number > 0 else 1
        for one in self.items:  # a number never goes back, whatever the file says
            if re.fullmatch(r"L\d+", one["id"]):
                self.next = max(self.next, int(one["id"][1:]) + 1)

    def _save(self) -> None:
        self.version += 1
        done = superhome.write_json(self.root, FILE, {"format": FORMAT, "next": self.next, "loops": self.items, **({"wake": self.woke} if self.woke else {}), **({"told": self.told} if self.told else {}), **({"notices": self.outbox} if self.outbox else {})})
        if not done.ok:
            self.lost += 1

    def _log(self, moment: datetime, loop: Dict[str, Any], state: str, **more: Any) -> None:
        superjournal.append(self.root, "loop", moment=moment, id=loop["id"], state=state, task=loop["task"], wait=loop["wait"], **more)

    def _notice(self, kind: str, task: str, since: str, said: str = "") -> None:
        self.outbox.append({"task": task, "why": NOTE[kind], "since": since, "said": said})
        del self.outbox[:-OUTBOX_MAX]

    # --- opening and closing -------------------------------------------------------------------------

    def _new(self, moment: datetime, task: str, wait: str, why: str, due: str, cid: str) -> Dict[str, Any]:
        while len(self.items) >= MAX_OPEN:
            oldest = self.items[0]
            self._end(oldest, moment, "dropped", why="full")
            if oldest["task"]:
                self._notice("dropped", oldest["task"], oldest["id"])
            else:
                self._wake(oldest, moment, "dropped")
        loop = {"id": f"L{self.next}", "task": task, "wait": wait, "why": why, "opened": stamp(moment), "due": due, "n": 0, "worked": False, "cid": cid, "state": "open"}
        self.next += 1
        self.items.append(loop)
        self._log(moment, loop, "opened", why=why, due=due, cid=cid)
        return loop

    def _end(self, loop: Dict[str, Any], moment: datetime, state: str, **more: Any) -> None:
        if loop in self.items:
            self.items.remove(loop)
        self._log(moment, loop, state, **more)

    def open_reply(self, task: str, cid: str = "", moment: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
        """Wait for the reply of a task the board sent a message to. A task has one such loop: a second message starts its wait again. None when `task` is empty."""
        if not task:
            return None
        with self.lock:
            self._load()
            when = moment or self.now()
            due = stamp(when + timedelta(seconds=LATE))
            old = next((one for one in self.items if one["task"] == task and one["wait"] == "reply"), None)
            if old is not None:
                old.update(opened=stamp(when), due=due, n=0, worked=False, cid=cid)
                self._log(when, old, "opened", why="sent", due=due, cid=cid, again=True)
                self._save()
                return old
            loop = self._new(when, task, "reply", "sent", due, cid)
            self._save()
            return loop

    def open_follow(self, task: str, wait: str, at: str = "", cid: str = "") -> Dict[str, Any]:
        """The `follow` proposal pressed: `{ok: true, id}` or `{ok: false, why}` (`wait`: not a wait the agent may ask for, `at`: not a time, `past`: a time that has gone, `task`)."""
        if not task:
            return {"ok": False, "why": "task"}
        if wait not in FOLLOWS:
            return {"ok": False, "why": "wait"}
        with self.lock:
            self._load()
            when = self.now()
            due = ""
            if wait == "time":
                found = parse_at(at, when)
                if found is None:
                    return {"ok": False, "why": "at"}
                if found <= when:
                    return {"ok": False, "why": "past"}
                due = stamp(found)
            old = next((one for one in self.items if one["task"] == task and one["wait"] == wait and one["due"] == due and wait != "reply"), None)
            if old is not None:  # the same thing asked twice is one loop
                old["cid"] = cid
                self._save()
                return {"ok": True, "id": old["id"], "again": True}
            loop = self._new(when, task, wait, "follow", due, cid)
            self._save()
            return {"ok": True, "id": loop["id"]}

    # --- outside follow-ups and what ended ------------------------------------------------------------

    def open_outside(self, task: str, on: str, source: str, connection: str, cid: str = "") -> Dict[str, Any]:
        """Follow something the board does not hold (`source` and `connection` as `superfollow.resolve` found them). One open follow-up for one thing: the same again is the same loop. `{ok, id}`."""
        with self.lock:
            self._load()
            when = self.now()
            old = next((one for one in self.items if one["wait"] == "outside" and (one["source"], one["connection"], one["on"]) == (source, connection, on)), None)
            if old is not None:
                old["cid"], old["task"] = cid, task or old["task"]
                self._save()
                return {"ok": True, "id": old["id"], "again": True}
            found = sources.settings(self.root)
            loop = self._new(when, task, "outside", "follow", "", cid)
            loop.update(on=on, source=source, connection=connection, next=stamp(when), ends=stamp(when + timedelta(days=found["follow_days"])), seen={}, looks=0, failed=False)
            self._save()
        self._call(self.watcher)
        return {"ok": True, "id": loop["id"]}

    def outside(self) -> List[Dict[str, Any]]:
        """Copies of the open outside follow-ups."""
        with self.lock:
            self._load()
            return [dict(one, seen=dict(one["seen"])) for one in self.items if one["wait"] == "outside"]

    def looked(self, loop_id: str, seen: Dict[str, Any], moment: datetime, ok: bool) -> None:
        """One look that brought nothing: the next one is at the normal time. A follow-up the person ended meanwhile is left alone."""
        with self.lock:
            self._load()
            loop = next((one for one in self.items if one["id"] == loop_id and one["wait"] == "outside"), None)
            if loop is None:
                return
            every = sources.settings(self.root)["follow_every_seconds"]
            loop.update(seen=seen, failed=not ok, looks=loop["looks"] + (1 if ok else 0), next=stamp(moment + timedelta(seconds=every)))
            self._save()

    def finish(self, loop_id: str, moment: datetime, end: str, **facts: Any) -> bool:
        """An outside follow-up is over (`end`: `news` or `expired`): it goes to `woke` with its facts."""
        with self.lock:
            self._load()
            loop = next((one for one in self.items if one["id"] == loop_id), None)
            if loop is None:
                return False
            self._end(loop, moment, "closed", why=end)
            self._wake(loop, moment, end, **facts)
            if end == "news" and loop["wait"] == "outside":
                key = "|".join((loop["source"], loop["connection"], loop["on"]))
                self.told.pop(key, None)
                self.told[key] = str(facts.get("happened") or stamp(moment))
                for old in list(self.told)[:-MAX_OPEN]:
                    del self.told[old]
            self._save()
        self._call(self.waker)
        return True

    def covers(self, source: str, connection: str, on: str, at: str) -> Optional[str]:
        """Is this news of an outside thing (seen by the event watch) told by a follow-up? The id of the open one it ends, "" when one that has ended told it already, None: no. News from before the follow-up is not its news."""
        when = supernotes.when(at)
        if when is None:
            return None
        with self.lock:
            self._load()
            for one in self.items:
                if one["wait"] == "outside" and (one["source"], one["connection"], one["on"]) == (source, connection, on):
                    opened = supernotes.when(one["opened"])
                    return one["id"] if opened is not None and when >= opened else None
            told = supernotes.when(self.told.get("|".join((source, connection, on)), ""))
            return "" if told is not None and when <= told else None

    def _wake(self, loop: Dict[str, Any], moment: datetime, end: str, **facts: Any) -> None:
        entry = {"id": loop["id"], "wait": loop["wait"], "task": loop["task"], "end": end, "at": stamp(moment), "turn": ""}
        entry.update({key: loop[key] for key in ("on", "source", "connection", "looks", "failed") if key in loop})
        entry.update(facts)
        self.woke.append(entry)
        del self.woke[:-MAX_OPEN]

    def wakes(self) -> List[Dict[str, Any]]:
        with self.lock:
            self._load()
            return [dict(one) for one in self.woke]

    def mark_wakes(self, ids: List[str], turn: str) -> None:
        """These are asked in the turn `turn`: not asked again."""
        with self.lock:
            self._load()
            found = [one for one in self.woke if one["id"] in ids and one.get("turn") != turn]
            for one in found:
                one["turn"] = turn
            if found:
                self._save()

    def drop_wakes(self, ids: List[str]) -> None:
        with self.lock:
            self._load()
            kept = [one for one in self.woke if one["id"] not in ids]
            if len(kept) != len(self.woke):
                self.woke = kept
                self._save()

    def tell_done(self, entry: Dict[str, Any]) -> None:
        """The centre line a `done` follow-up gives when the super agent does not tell it (the next `check` puts it)."""
        with self.lock:
            self._notice("done", str(entry.get("task") or ""), str(entry.get("id")), str(entry.get("said") or ""))
            self._save()  # it may wait for the next page: a restart before that must not lose it

    @staticmethod
    def _call(found: Optional[Callable[[], Any]]) -> None:
        if found is not None:
            try:
                found()
            except Exception:  # noqa: BLE001 - a helper
                pass

    def remove_cid(self, cid: Any, task: Any = "") -> Dict[str, Any]:
        """The undo of a `follow`: the loop its press opened goes (a journal line, no centre line)."""
        if not isinstance(cid, str) or not cid:
            return {"ok": False, "why": "gone"}
        with self.lock:
            self._load()
            found = next((one for one in self.items if one["cid"] == cid and (not task or one["task"] == task)), None)
            if found is None:
                return {"ok": False, "why": "gone"}
            self._end(found, self.now(), "cleared", why="undone")
            self._save()
            return {"ok": True}

    def drop(self, loop_id: Any) -> Dict[str, Any]:
        """The person stops waiting (the tray's "stop waiting"): the loop goes, a journal line `dropped` (`why: person`), no centre line. `{ok}` or `{ok: false, why: gone}`."""
        if not isinstance(loop_id, str) or not loop_id:
            return {"ok": False, "why": "gone"}
        with self.lock:
            self._load()
            found = next((one for one in self.items if one["id"] == loop_id), None)
            if found is None:
                return {"ok": False, "why": "gone"}
            self._end(found, self.now(), "dropped", why="person")
            self._save()
            return {"ok": True}

    # --- the check -----------------------------------------------------------------------------------

    def check(self, view: Dict[str, Any], notify: Optional[Callable[[str, str, str, str], Any]] = None, moment: Optional[datetime] = None) -> int:
        """Look at the queue (`superview.build`'s answer): close what the tasks answered, clear what has no task, remind what is late. Centre lines go to `notify(task, why, since, said)`. Never raises.
        A view with no list of mates says nothing about the tasks: nothing is judged then."""
        try:
            with self.lock:
                self._load()
                before = len(self.woke)
                changed = self._judge(view, moment or self.now()) if self.items and isinstance(view.get("mates"), list) else 0
                if changed:
                    self._save()
                if notify is not None and self.outbox:
                    while self.outbox:
                        one = self.outbox[0]
                        notify(one["task"], one["why"], one["since"], one["said"])
                        self.outbox.pop(0)
                    self._save()
                grew = len(self.woke) > before
            if grew:
                self._call(self.waker)
            return changed
        except Exception:  # noqa: BLE001 - the book must not stop the topic
            return 0

    def _judge(self, view: Dict[str, Any], moment: datetime) -> int:
        utc = moment.astimezone(timezone.utc)
        state = {str(mate.get("task")): str(mate.get("state")) for mate in view.get("mates") or [] if isinstance(mate, dict)}
        items = [item for item in view.get("items") or [] if isinstance(item, dict)]
        changed = 0
        for loop in list(self.items):
            task = loop["task"]
            if loop["wait"] == "outside":  # the thing is followed whatever its task does; a task that is gone is not written to
                if task and task not in state:
                    loop["task"] = ""
                    changed += 1
            elif task not in state:
                self._end(loop, moment, "cleared", why="closed")
                if self.waker is not None and loop["wait"] == "done" and loop["why"] == "follow":
                    self._wake(loop, moment, "closed")
                changed += 1
            elif loop["wait"] == "time":
                due = supernotes.when(loop["due"])
                if due is not None and utc >= due:
                    self._end(loop, moment, "closed", why="time")
                    self._notice("time", task, loop["id"])
                    changed += 1
            else:
                changed += self._wait(loop, state[task] in WORKING + ("stuck",), [item for item in items if item.get("task") == task and item.get("why") not in NO_ANSWER], moment, utc)
        return changed

    def _wait(self, loop: Dict[str, Any], working: bool, mine: List[Dict[str, Any]], moment: datetime, utc: datetime) -> int:
        opened = supernotes.when(loop["opened"])
        seen = False
        if working and not loop["worked"]:
            loop["worked"], seen = True, True
        ended: Optional[Dict[str, Any]] = None
        for item in mine:
            began = supernotes.when(item.get("since")) if item.get("since") else None
            if began is not None and opened is not None and began >= opened:
                ended = item
                break
        if ended is None and loop["worked"] and not working:
            ended = mine[0] if mine else {}
        if ended is not None:
            cancelled = ended.get("why") == "cancelled"
            self._end(loop, moment, "closed", why="cancelled" if cancelled else "answered")
            if not cancelled and self.waker is not None and loop["wait"] == "done" and loop["why"] == "follow":
                why = str(ended.get("why") or "stopped")
                self._wake(loop, moment, {"accept": "delivered", "error": "error", "stopped": "stopped"}.get(why, "asks"), said=supernotes.words_of(ended)[:SAID_CHARS] if ended else "")
            elif not cancelled:
                self._notice("reply" if loop["wait"] == "reply" else "done", loop["task"], loop["id"], supernotes.words_of(ended)[:SAID_CHARS] if ended else "")
            return 1
        if loop["wait"] != "reply":
            return 1 if seen else 0
        due = supernotes.when(loop["due"])
        if due is None or utc < due or opened is None:
            return 1 if seen else 0
        count = loop["n"]
        while due <= utc:  # one reminder, however long the board was away: the next is the next doubling
            count += 1
            due = opened + timedelta(seconds=LATE * (2 ** count))
        loop["n"], loop["due"] = count, stamp(due)
        minutes = int((utc - opened).total_seconds() // 60)
        self._log(moment, loop, "overdue", n=count, minutes=minutes)
        self._notice("late", loop["task"], f"{loop['id']}:{count}", str(minutes))
        return 1

    # --- what the page reads -------------------------------------------------------------------------

    def is_open(self, loop_id: str) -> bool:
        with self.lock:
            self._load()
            return any(one["id"] == loop_id for one in self.items)

    def summary(self) -> Dict[str, Any]:
        """`{open, overdue, items}` for the tray. A `reply` loop is overdue once a reminder was given; a `done` loop after LATE seconds; a `time` loop never (it is closed at its time)."""
        with self.lock:
            self._load()
            utc = self.now().astimezone(timezone.utc)
            out: List[Dict[str, Any]] = []
            for one in self.items:
                opened = supernotes.when(one["opened"])
                late = one["n"] > 0 if one["wait"] == "reply" else bool(one["wait"] == "done" and opened is not None and (utc - opened).total_seconds() >= LATE)
                out.append({"id": one["id"], "task": one["task"], "wait": one["wait"], "opened": one["opened"], "due": one["due"], "overdue": late,
                            **({key: one[key] for key in ("on", "source", "connection", "next", "ends", "looks", "failed")} if one["wait"] == "outside" else {})})
            return {"open": len(out), "overdue": sum(1 for one in out if one["overdue"]), "items": out}
