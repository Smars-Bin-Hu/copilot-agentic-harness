"""The follow-up book of the super agent (super agent rework, step 21; design section 8 and DESIGN-memory section 5): what the person waits for, kept by code. No model, no credits.

  Loops(root, now=None).open_reply(task, cid, moment)    the board pressed a message (`send`, `steer`, `reopen` with text) for the person and it went out: wait for the task's reply.
  Loops.open_follow(task, wait, at, cid)                 the `follow` proposal: `done` (tell me when the task finishes or stops) or `time` (tell me at `at`). `{ok, id}` or `{ok: false, why}` (`wait`, `at`, `past`).
  Loops.remove_cid(cid, task)                            the undo of a `follow`: the loop that press opened is taken away. `{ok}` or `{ok: false, why: gone}`.
  Loops.check(view, notify, moment)                      called by the work of the `super` topic (`boardtopics.Side`) each time the queue is worked out; closes, clears and reminds. Gives how many loops changed.
  Loops.summary()                                        `{open, overdue, items: [{id, task, wait, opened, due, overdue}]}` for the tray (`superbrain.talk`).

The file is `loops.json` of the home (code-owned; only open loops are kept, closed ones live in the journal): `{format, next, loops: [loop]}`; a loop is
`{id, task, wait: reply | done | time, why: sent | follow, opened, due, n, worked, cid, state: open}`. `due` is the time of the next reminder (`reply`), the time to remind (`time`), "" for `done`; `n` counts the reminders given;
`worked` is true once the task was seen to work after the loop opened.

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

from . import superhome, superjournal, supernotes

FILE = "loops.json"
FORMAT = 1
MAX_OPEN = 50
LATE = 30 * 60  # seconds: a reply that takes this long is late; then again each time the wait doubles
WAITS = ("reply", "done", "time")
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
    """`[{id, task, wait, opened, due}]` of the open loops as the file holds them, oldest first (read only, no lock: `supercontext` tells a new chat). Never raises."""
    try:
        found = superhome.read_json(Path(root), FILE).value
        loops = found.get("loops") if isinstance(found, dict) else None
        return [{"id": str(one["id"]), "task": one["task"], "wait": one["wait"], "opened": str(one["opened"]), "due": str(one.get("due") or "")} for one in loops or []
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
                self.items.append({"id": one["id"], "task": one["task"], "wait": one["wait"], "why": str(one.get("why") or ""), "opened": str(one["opened"]), "due": str(one.get("due") or ""),
                                   "n": int(one["n"]) if isinstance(one.get("n"), int) else 0, "worked": one.get("worked") is True, "cid": str(one.get("cid") or ""), "state": "open"})
        number = found.get("next")
        self.next = number if isinstance(number, int) and number > 0 else 1
        for one in self.items:  # a number never goes back, whatever the file says
            if re.fullmatch(r"L\d+", one["id"]):
                self.next = max(self.next, int(one["id"][1:]) + 1)

    def _save(self) -> None:
        self.version += 1
        done = superhome.write_json(self.root, FILE, {"format": FORMAT, "next": self.next, "loops": self.items})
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
            self._notice("dropped", oldest["task"], oldest["id"])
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
                changed = self._judge(view, moment or self.now()) if self.items and isinstance(view.get("mates"), list) else 0
                if changed:
                    self._save()
                if notify is not None:
                    while self.outbox:
                        one = self.outbox.pop(0)
                        notify(one["task"], one["why"], one["since"], one["said"])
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
            if task not in state:
                self._end(loop, moment, "cleared", why="closed")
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
            if not cancelled:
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
                out.append({"id": one["id"], "task": one["task"], "wait": one["wait"], "opened": one["opened"], "due": one["due"], "overdue": late})
            return {"open": len(out), "overdue": sum(1 for one in out if one["overdue"]), "items": out}
