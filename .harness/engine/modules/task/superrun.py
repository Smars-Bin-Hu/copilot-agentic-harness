"""Runs what `superexec.decide` allows for one finished turn of the super agent (1.9): the board presses the buttons, one `cid` each, and keeps the journal.

  Runner(root, press, rows, served=None, now=None, sleep=time.sleep).run(turn_id, kind, words, agent_text, picked=None, token=None) -> [result]
          `press`: `Board.press` (`press(token, path, body, cid) -> {status, code, body}`). `rows`: a callable giving the board's rows as `BoardServer.rows()` does, fresh at each call. `served`: a callable giving the served actions.
          `now`: a callable giving the local time (for the `at` of a result and the day of the journal). `sleep`: the pause between two looks at the rows.
  result  `{n, cid, kind, task, action, verdict, why, status, said, at}`, one for each raw item, in order. `status`: `done`, `failed`, `not-applied` (the board's own words for how a call ended), `skipped` (an earlier step of the same task did not end `done`),
          `unknown` (a `did` line of this `cid` has no end: the board stopped in between), or "" when nothing was pressed. `said`: for a failure, the board's reason in one line. `file` (only when a pressed call ended `done` and the board's answer names one: `save report`): the path of the file it wrote, up to 300 characters.
          `sent` (only for a pressed `send`, `reopen` or `steer`): the text the call carried, as the journal's start line holds it.

Rules: a `do` entry gets a `did` line with `state: "start"` before its first call and one with the end state after it (the journal is written first: if the start line cannot be written nothing is pressed); an entry whose `cid` has a `did` line in today's journal is never pressed again.
A failed step stops the later entries of the same task, not the others. After a `do` that ended `done`, an entry that was a `wait` is judged again against fresh rows (a few looks over at most WAIT_RULES seconds; only a `do` ends the waiting, because the rows may lag a moment behind a press). No token, or a board that does not take the call: a card.
Held (design section 15): `send`, `steer`, a `reopen` that carries text and `archive` are not pressed at once. `press_entry` writes a `did` line `state: "held"` with `due` (UTC, now + HOLD), the calls (`calls`, as `superundo.pack` makes them) and the text,
and the result has `status: "held"`. The calls and the pairing token wait in memory (`holds`; the token is never written); `release()` (the board's thread calls it) presses what is due: the same `cid`, `by: "super"`, a `start` line and the end line as always.
`undo(token, cid, op)` is the `/api/super/undo` endpoint: `undo` cancels a held press (nothing is pressed) or presses the reverse of a done one (`superundo.reverse`; a new `cid`, `by: "person"`, `undo_of`); `redo` presses the original again (`redo_of`; a held kind is held again). `expire()`, at the board's start, writes `expired` for every held line of today that has no end.
An undo or a redo of one press runs one at a time (`busy` for a second call). The exact calls of a press are kept in memory for the day (`kept`); the journal line carries a digest of them (`sha`, `wsha`), so that a line the journal redacted or cut is not pressed again as if it were whole (`not kept whole`).
A held press can be cancelled after midnight: the cancel looks in `holds` first and writes its line in the journal of the day it is cancelled.
Follow-ups (step 21): a `send`, `steer` or `reopen` with text that ends `done` and was pressed by the super agent opens a `reply` loop in the follow-up book (`superloops`); one that was taken back while held never reaches `go`, so it opens none.
A `follow` is code only: its call (`super:loop`) is not a board call, `go` runs it against the book (`local`), and its undo (`super:loop/off`) takes the loop away. `owns(cid)` says that a `cid` is a press of this runner (the board's own record of what the person pressed leaves those out).
`kind` `follow` (the turn a follow-up woke, `superfollow`): nothing the agent wrote is pressed but at most one `send` to each task named in `picked` (`{task: the board's own words, or None for the agent's}`); it is held with Undo like any send.
At most MAX_PRESSES calls in one run. `run` never raises, starts no thread and holds no lock of the chat; it may take up to a minute. A pairing token is never written anywhere.
The person's own decisions (1.9.2, N5): `hold_call` keeps a decision a paired page posted with a `cid` (the board's `hold`, see `boardacts.hold_for`) for its hold time in the same `holds`, with the same `held` line (`by: person`), the same gate and the same `release()`;
`cancel_held` (the page's Undo while it is held) and `extend_held` (the pointer rests on the card) work on it, `held_list` says what is held now and `expired` what the last start expired. Two held calls of one task queue: the later one's `due` is never before the earlier one's,
and cancelling the earlier one cancels the ones behind it. The board's events (`held`, `cancelled`, `failed` when nothing could be pressed) go through `on_event`. A call that ran has a `did` line chain like any press, so Today can offer its Undo (`superday`).
"""

from __future__ import annotations

import copy
import threading
import time
import uuid
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from core import pace, tasks

from . import superact, superexec, superfollow, superhome, superjournal, superlearn, superloops, superprompt, superundo, taskarchive, taskreview, vslink

MAX_PRESSES = 12
LOOK = 0.5  # seconds between two looks at the rows
WAIT_RULES = 10.0  # seconds a `wait` entry is judged again
WAIT_UNPAUSED = 15.0  # seconds a resumed task may take to show it is no longer paused
SAID_MAX = 300
FILE_MAX = 300  # characters of a `file` of a result
ENDS = ("done", "failed", "not-applied")
HOLD = 5.0  # seconds a `send`, `steer`, `reopen` with text and `archive` wait before the board presses them: the person can take them back (design section 15)
TEXT_ACTS = ("send", "reopen", "steer")  # their calls carry the text the person's words made; the start line holds it
MAX_HELD = 60  # 1.9.2 (N5): held calls of the person at most (one more is not held: it is pressed at once, as before the hold)
LIFE = 120.0  # 1.9.2 (N5): the longest `extend` may keep one held call, seconds from the press (the page asks while the pointer rests on the card)
EXTEND_MAX = 30.0  # and the most one `extend` adds, seconds from now
TOMBS = 400  # cancelled cids remembered, so a post that arrives after its own cancel is not held
EXPIRED_KEEP = 100  # cids the last start expired, for the page's line "Not sent"
JOURNAL_FAILED = "the journal could not be written"


def vslink_ok(cid: Any) -> bool:
    """A well-formed `cid` (the same rule as the page's calls: `vslink.clean_cid`)."""
    return isinstance(cid, str) and bool(vslink.clean_cid(cid))


def one_line(text: Any) -> str:
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= SAID_MAX else flat[:SAID_MAX - 1].rstrip() + "…"


def reason_of(answer: Dict[str, Any]) -> str:
    """The board's own words for a call that did not end `done`."""
    body = answer.get("body") if isinstance(answer.get("body"), dict) else {}
    return one_line(body.get("why") or body.get("error") or body.get("reason") or answer.get("status") or "")


def file_of(answer: Dict[str, Any]) -> str:
    """The `file` a done call's answer names (`{result: {file}}`): a string of 1 to FILE_MAX characters, else ''."""
    body = answer.get("body") if isinstance(answer.get("body"), dict) else {}
    found = body.get("result") if isinstance(body.get("result"), dict) else {}
    name = found.get("file")
    return name if isinstance(name, str) and 0 < len(name) <= FILE_MAX else ""


FOLLOW_MAY = ("", "stopped", "accept")  # why a task waits, when the turn of a follow-up may send to it by itself


class Runner:
    def __init__(self, root: Path, press: Callable[..., Dict[str, Any]], rows: Callable[[], Any], served: Optional[Callable[[], Any]] = None, now: Optional[Callable[[], datetime]] = None, sleep: Callable[[float], Any] = time.sleep, hold: float = HOLD,
                 loops: Optional[superloops.Loops] = None) -> None:
        self.root = root
        self.loops = loops  # the follow-up book; None: no loop is opened and a `follow` fails
        self.mine: "OrderedDict[str, bool]" = OrderedDict()  # the cids of the calls this runner pressed (bounded): `owns`
        self.press = press
        self.rows = rows
        self.served = served
        self.now = now or superhome.now
        self.sleep = sleep
        self.presses = 0
        self.unpaired = False  # the board said the token is not paired, in this run
        self.past: Optional[Dict[str, str]] = {}  # cid -> how an earlier run of the turn left it (today's journal)
        self.hold = hold
        self.holds: Dict[str, Dict[str, Any]] = {}  # cid -> a held press: {job, token, due} (memory only: the token is never written, and a restart expires them)
        self.serial = threading.Lock()  # one `run` at a time: the chat's thread and the page's routine button both call it
        self.gate = threading.Lock()  # the timer's press and a cancel never both take the same held press
        self.busy: Set[str] = set()  # the press an undo or a redo is working on now: a second call for it is refused (`busy`)
        self.kept: Dict[str, Dict[str, Any]] = {}  # cid -> the exact calls, text and old value of a press, as it was made, of today: the journal redacts and cuts, so a redo or an undo uses this when it has it
        self.releasing = threading.Lock()  # 1.9.2: one `release` at a time (the board's hold thread and the chat's thread both call it): the held calls of one task run in order, one after the other
        self.pressing: Dict[str, Dict[str, Any]] = {}  # cid -> the job `release` took out of `holds` and is pressing now (a cancel for it is too late: `running`)
        self.tombs: "OrderedDict[str, bool]" = OrderedDict()  # cids cancelled (bounded): a post of one that comes after its cancel is not held and not pressed
        self.count = 0  # the order the holds were made in (`n`): the tie-break of two holds due together
        self.expired: List[Dict[str, Any]] = []  # what the last `expire` expired: `{cid, task, act, by}`
        self.on_event: Optional[Callable[..., Any]] = None  # `on_event(state, job, **more)`: the board tells every page (`held`, `cancelled`, `failed`); a helper, never raises into the press
        self.state_of: Optional[Callable[[str], str]] = None  # `state_of(cid)`: how the board's acts layer knows a call (`running`, `done`, `failed`, `not-applied`, or "" when unknown)
        self.wake: Optional[Callable[[], Any]] = None  # `wake()`: the board's hold thread looks again (a hold was made, moved or taken back)

    # ---- what is read
    def board(self) -> List[Dict[str, Any]]:
        found = self.rows()
        listed = found.get("rows") if isinstance(found, dict) else None
        if not isinstance(listed, list):
            raise ValueError("no rows")
        return listed

    def judge(self, kind: str, words: str, raw: List[Any], turn_id: Any, picked: Any, offset: int) -> List[Dict[str, Any]]:
        """`decide` for `raw[offset:]` against fresh rows (the numbers and cids stay those of the whole turn)."""
        served = self.served() if callable(self.served) else None
        facts = {"archive_to": taskarchive.remembered(self.root)}
        rows = self.board()
        found = superexec.decide(kind, words, raw[offset:], rows, list(served) if served is not None else None, turn_id, picked=picked, facts=facts,
                                 max_checks=taskreview.settings(self.root)["max_n"], offset=offset)
        for entry in found:
            self.compose(entry, rows, words)
            superfollow.press_outside(kind, entry)
        return found

    def compose(self, entry: Dict[str, Any], rows: List[Dict[str, Any]], words: str) -> None:
        """A `send` that came as `fields`: its call carries the message `superprompt` makes (the template of the task's kind with the fields; nothing of the person's words, 1.10), as the card shows it.
        Not for a task that waits for an answer (`superexec.OWN_WORDS`): its answer is the plain text the card shows, not the kind's work template. A message that cannot be composed leaves the plain text."""
        proposal = entry.get("proposal") if isinstance(entry.get("proposal"), dict) else {}
        if proposal.get("kind") != "send" or not isinstance(proposal.get("fields"), dict):
            return
        row = superact.row_of(rows, proposal.get("task"))
        for call in entry.get("calls") or []:
            if call.get("path") == "/api/super/send" and row is not None and row.get("waiting_why") not in superexec.OWN_WORDS and call["body"].get("text") == proposal.get("text"):
                made = superprompt.compose(self.root, row, proposal["fields"])
                if made.get("text"):
                    call["body"]["text"] = made["text"]

    def journaled(self) -> Optional[Dict[str, str]]:
        """What today's journal says of each `cid` it has a `did` line for: an end state, or `start` (no end). None: the journal cannot be read (then nothing is pressed: never on doubt)."""
        found = superjournal.read(self.root, superhome.local_day(self.now()))
        if found.get("problem") not in ("", "missing"):
            return None
        states: Dict[str, str] = {}
        for line in found["lines"]:
            if line.get("kind") == "did" and isinstance(line.get("cid"), str):
                one = str(line.get("state") or "")
                states[line["cid"]] = one if one in ENDS + ("held", "undone", "expired") else "start"  # the last line of a cid says how it stands: held, start, an end, undone, expired
        return states

    # ---- the run
    def run(self, turn_id: Any, kind: str, words: str, agent_text: str, picked: Optional[Dict[str, Any]] = None, token: Optional[str] = None) -> List[Dict[str, Any]]:
        with self.serial:
            if kind == superfollow.KIND:
                return self.follow_run(turn_id, agent_text, picked or {}, token)
            return self.run_one(turn_id, kind, words, agent_text, picked, token)

    def run_one(self, turn_id: Any, kind: str, words: str, agent_text: str, picked: Optional[Dict[str, Any]] = None, token: Optional[str] = None) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        try:
            _shown, raw = superact.split(agent_text)
            if not raw:
                return []
            raw, used = superlearn.expand(self.root, raw)  # a routine of the agent's: its stored steps (one item each, one cid each, so each can be taken back), or a card in trial
            text = words if isinstance(words, str) else ""
            self.presses, self.unpaired = 0, False
            self.past = self.journaled()  # read once: the lines of an earlier run of this turn (this run's own lines are of other cids)
            current = self.judge(kind, text, raw, turn_id, picked, 0)
            for entry in current:  # a trial card is kept, so that one nobody presses is counted as a miss
                found = entry.get("proposal") if isinstance(entry.get("proposal"), dict) else {}
                if found.get("kind") == "routine" and found.get("ok"):
                    superlearn.card_made(self.root, str(found.get("name")), str(found.get("task")), str(entry["cid"]))
            failed: Set[str] = set()
            for index, entry in enumerate(current):
                try:
                    if entry["verdict"] == "wait" and not (self.past or {}).get(entry["cid"]):
                        entry = self.again(kind, text, raw, turn_id, picked, index, entry, failed)
                    out.append(self.work(turn_id, entry, token, failed))
                except Exception as error:  # noqa: BLE001 - one entry that cannot be worked is a failed entry, never a press on doubt
                    out.append(self.result(entry, "failed", one_line(error) or "error"))
                    failed.add(str(entry["proposal"].get("task") or ""))
                if out[-1]["status"] == "done" and entry["verdict"] == "do":
                    try:  # an entry that was a `wait` may be valid now
                        later = self.judge(kind, text, raw, turn_id, picked, index + 1) if index + 1 < len(current) else []
                        for number, found in enumerate(later, index + 1):
                            if current[number]["verdict"] == "wait" and found["verdict"] == "do":
                                current[number] = found
                    except Exception:  # noqa: BLE001 - not judged again: they are judged when their turn comes
                        pass
        except Exception:  # noqa: BLE001 - nothing readable: no result, nothing pressed
            return out
        if used and any(one.get("status") in ("done", "held") for one in out):
            for name in used:
                superlearn.note_use(self.root, name)
        return out

    def follow_run(self, turn_id: Any, agent_text: str, allowed: Dict[str, Optional[str]], token: Optional[str]) -> List[Dict[str, Any]]:
        """The one `send` for each task in `allowed` (see the head). Everything else gets no result: the page draws it as a card. A send whose words are the board's own carries them on its result (`sent`), so that a card of it shows and sends them too."""
        out: List[Dict[str, Any]] = []
        try:
            raw = superact.split(agent_text)[1]
            if not raw:
                return []
            raw = superlearn.expand(self.root, raw)[0]
            self.presses, self.unpaired = 0, False
            self.past = self.journaled()
            used: Set[str] = set()
            for index, item in enumerate(raw[:superact.MAX_ITEMS]):
                task = item.get("task") if isinstance(item, dict) and item.get("kind") == "send" else None
                if not isinstance(task, str) or task not in allowed:
                    continue
                fixed = allowed[task]
                if task in used:
                    if fixed is not None:  # its own words may not go out by a second card either
                        entry = {"n": index, "cid": superexec.cid_of(turn_id, index), "proposal": {"kind": "send", "task": task}, "verdict": "no", "why": "dup"}
                        out.append(dict(self.result(entry, ""), sent=fixed))
                    continue
                used.add(task)
                words = {key: item[key] for key in ("text", "fields") if key in item} if fixed is None else {"text": fixed}
                entry: Dict[str, Any] = {"n": index, "cid": superexec.cid_of(turn_id, index), "proposal": {"kind": "send", "task": task}, "verdict": "card", "why": "doubt", "calls": []}
                try:
                    entry = self.judge("ask", "", [{}] * index + [dict({"kind": "send", "task": task}, **words)], turn_id, None, index)[0]
                    row = superact.row_of(self.board(), task)
                    waits = str((row or {}).get("waiting_why") or "")
                    if row is None or row.get("paused_since") or not (waits in FOLLOW_MAY or waits.startswith("go-")):  # put aside or stopped by the person, or it waits for their answer (the text would be that answer): theirs
                        entry = dict(entry, verdict="card", why="paused", calls=[])
                    found = self.work(turn_id, entry, token, set())
                except Exception as error:  # noqa: BLE001 - never a press on doubt
                    found = self.result(entry, "failed", one_line(error) or "error")
                if fixed is not None:
                    found["sent"] = fixed
                out.append(found)
        except Exception:  # noqa: BLE001 - nothing readable: nothing pressed
            return out
        return out

    def again(self, kind: str, words: str, raw: List[Any], turn_id: Any, picked: Any, index: int, entry: Dict[str, Any], failed: Set[str]) -> Dict[str, Any]:
        """A `wait` entry: judged again against fresh rows, a few times, until it is no longer a `wait`. Not when an earlier step of its task did not end `done`."""
        if str(entry["proposal"].get("task") or "") in failed:
            return entry
        waited = 0.0
        last = dict(entry, verdict="no", why="after")
        while waited < pace.scaled(WAIT_RULES):
            self.sleep(LOOK)
            waited += LOOK
            try:
                found = self.judge(kind, words, raw, turn_id, picked, index)[0]
            except Exception:  # noqa: BLE001 - rows not readable now: look again
                continue
            if found["verdict"] == "do":
                return found
            last = found  # alone, the item is no longer a `wait`: a `no` or a card now may be only the rows that lag; the last look is what is told when time is up
        return last

    def result(self, entry: Dict[str, Any], status: str, said: str = "", verdict: str = "", why: str = "") -> Dict[str, Any]:
        proposal = entry.get("proposal") if isinstance(entry.get("proposal"), dict) else {}
        return {"n": entry.get("n"), "cid": entry.get("cid"), "kind": proposal.get("kind"), "task": str(proposal.get("task") or ""), "action": superexec.key_of(proposal),
                "verdict": verdict or entry.get("verdict"), "why": "" if why == "-" else why or entry.get("why") or "", "status": status, "said": said, "at": self.now().astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}

    def work(self, turn_id: Any, entry: Dict[str, Any], token: Optional[str], failed: Set[str]) -> Dict[str, Any]:
        task = str(entry["proposal"].get("task") or "")
        before = (self.past or {}).get(entry["cid"], "")
        if before:  # an earlier run of this turn pressed it: told as it ended then, whatever the rows say now, and never pressed again
            if before not in ("done", "held"):  # as in that run: what did not end `done` stops the later steps of its task
                failed.add(task)
            return self.result(entry, "unknown" if before == "start" else before, "the board stopped before this ended" if before == "start" else "", verdict="do", why="-")
        if entry["verdict"] != "do":
            if entry["verdict"] in ("wait", "no") and task in failed:
                return self.result(entry, "skipped", "an earlier step of this task did not end done")
            return self.result(entry, "")
        if task in failed:
            return self.result(entry, "skipped", "an earlier step of this task did not end done")
        if self.past is None:
            return self.result(entry, "unknown", "the journal could not be read")
        if not isinstance(token, str) or not token or self.unpaired:
            return self.result(entry, "", verdict="card", why="unpaired")
        if self.presses + len(entry["calls"]) > MAX_PRESSES:
            return self.result(entry, "", verdict="card", why="limit")
        found = self.press_entry(turn_id, entry, token)
        if found["status"] not in ("done", "held", ""):  # "": the board did not take it, a card
            failed.add(task)
        return found

    def log(self, **fields: Any) -> bool:
        return superjournal.append(self.root, "did", moment=self.now(), **fields)

    def press_entry(self, turn_id: Any, entry: Dict[str, Any], token: str) -> Dict[str, Any]:
        task, cid, key = str(entry["proposal"].get("task") or ""), entry["cid"], superexec.key_of(entry["proposal"])
        calls = entry["calls"]
        job: Dict[str, Any] = {"task": task, "cid": cid, "key": key, "calls": calls, "by": "super", "extra": {},
                               "ids": [cid if number == 0 else superexec.cid_of(turn_id, f"{entry['n']}.{number}") for number in range(len(calls))]}
        if key in TEXT_ACTS:
            for call in calls:
                if isinstance(call["body"].get("text"), str):
                    job["text"] = call["body"]["text"]
        self.was_before(job)
        self.keep(job)
        if self.holds_it(key, calls):
            return self.hold_job(entry, job, token)
        state, said, wrote = self.go(job, token)
        self.presses += len(calls)
        if state == "unpaired":  # nothing ran: the person's card
            self.unpaired = True  # the pairing is gone: the rest of the run is cards, with no line each
            return self.result(entry, "", verdict="card", why="unpaired")
        if state == "busy":
            return self.result(entry, "", verdict="card", why="busy")
        found = self.result(entry, state, said)
        if state == "done" and wrote:
            found["file"] = wrote
        if isinstance(job.get("text"), str):
            found["sent"] = job["text"]  # what the task was sent, as it went: the card shows this, not a text made again later
        return found

    def holds_it(self, key: str, calls: List[Dict[str, Any]]) -> bool:
        """A `send`, `steer`, `archive`, and a `reopen` that carries text, wait before they are pressed (`hold` 0: they are pressed at once)."""
        if key not in superundo.HOLD_ACTS or self.hold <= 0:
            return False
        return key != "reopen" or any(isinstance(call["body"].get("text"), str) and call["body"]["text"].strip() for call in calls)

    def was_before(self, job: Dict[str, Any]) -> None:
        """What a reverse needs and only the board's rows tell before the press: the old title of a `rename`, and what a reopen would be after a `close` or `accept` (`reopen`). (The old number of a `review set` comes in the board's answer.)"""
        if job["key"] not in ("rename", "close", "accept"):
            return
        try:
            row = superact.row_of(self.board(), job["task"])
        except Exception:  # noqa: BLE001 - not read: the press has no undo
            return
        if row is None:
            return
        if job["key"] == "rename":
            if isinstance(row.get("title"), str):
                job["was"] = row["title"]
            return
        job["reopen"] = self.reopen_of(row, job["task"])

    def reopen_of(self, row: Dict[str, Any], task: str) -> str:
        """What a reopen of this task would be once it is closed: `same`, `new` (it was promoted: a new round, DEV/ moves aside), `refused`, or "" when not known. The row says it when it carries `reopen`; else the task's own file does."""
        found = row.get("reopen")
        if isinstance(found, dict) and found.get("mode") in ("same", "new", "refused"):
            return str(found["mode"])
        try:
            data = tasks.read(self.root, str(row.get("task") or task))  # the row's `task` is the folder's path from the root, which `tasks.read` wants; the short name is not (lab run 2026-11-30)
        except Exception:  # noqa: BLE001 - not read: not known
            return ""
        if not isinstance(data, dict):
            return ""
        promote = data.get("promote")
        state = str(promote.get("state") or "none") if isinstance(promote, dict) else "none"
        return "new" if state == "done" else "refused" if state == "partial" else "same"

    def keep(self, job: Dict[str, Any]) -> None:
        """Keep the exact calls, text and old title of a press in memory for the day (never written, never the token)."""
        day = superhome.local_day(self.now())
        with self.gate:
            for old in [name for name, one in self.kept.items() if one.get("day") != day]:
                del self.kept[old]
            one: Dict[str, Any] = {"day": day, "calls": copy.deepcopy(job["calls"])}
            for name in ("text", "was"):
                if name in job:
                    one[name] = job[name]
            self.kept[job["cid"]] = one

    def remember(self, cid: str, **more: Any) -> None:
        with self.gate:
            if cid in self.kept:
                self.kept[cid].update(more)

    def recalled(self, info: Dict[str, Any]) -> None:
        """Put what memory has of the press into what the journal told (the exact text and calls; the journal may have redacted or cut them)."""
        one = self.kept.get(str(info.get("cid")))
        if not one or one.get("day") != superhome.local_day(self.now()):
            return
        info["calls"], info["calls_whole"] = copy.deepcopy(one["calls"]), True
        if "text" in one:
            info["text"] = one["text"]
        if "was" in one:
            info["was"], info["has_was"], info["was_whole"] = one["was"], True, True
        if isinstance(one.get("changed"), bool):
            info["changed"] = one["changed"]

    def fields(self, job: Dict[str, Any]) -> Dict[str, Any]:
        """The fields every `did` line of a press has: the person or the agent, the task, the act, the `cid`, and `undo_of` / `redo_of` when it is the reverse or the repeat of an earlier press."""
        return {"by": job["by"], "task": job["task"], "act": job["key"], "cid": job["cid"], **job["extra"]}

    def start_fields(self, job: Dict[str, Any], state: str) -> Dict[str, Any]:
        """The line a press begins with (`start`, or `held` with its `due`): the text it sends, the old title, and the calls when a redo may need them."""
        line = dict(self.fields(job), state=state)
        if isinstance(job.get("text"), str):
            line["text"] = job["text"]
        if "was" in job:
            line["was"] = job["was"]
            if isinstance(job["was"], str):
                line["wsha"] = superundo.digest(job["was"])
        if "reopen" in job:
            line["reopen"] = job["reopen"]
        packed = superundo.pack(job["calls"], job.get("text")) if job["key"] in superundo.REDO_ACTS else ""
        if packed:
            line["calls"] = packed
            line["sha"] = superundo.calls_digest(job["calls"], job.get("text"))
        return line

    def hold_job(self, entry: Dict[str, Any], job: Dict[str, Any], token: str) -> Dict[str, Any]:
        """Keep a press for HOLD seconds: a `held` line with its due time, the calls and the token in memory. Nothing is pressed."""
        due = self.now().astimezone(timezone.utc) + timedelta(seconds=self.hold)
        line = self.start_fields(job, "held")
        line["due"] = due.strftime("%Y-%m-%dT%H:%M:%SZ")
        if not self.log(**line):
            return self.result(entry, "failed", "the journal could not be written")  # no line, no hold
        self.put_hold(job, token, due)
        self.presses += len(job["calls"])
        found = self.result(entry, "held")
        if isinstance(job.get("text"), str):
            found["sent"] = job["text"]
        return found

    def go(self, job: Dict[str, Any], token: str) -> Tuple[str, str, str]:
        """Press the calls of a job: a `start` line, the calls through `press`, the end line. Gives `(state, said, wrote)`; `state` is also `unpaired` or `busy` when the board did not take the first call (a `not-applied` line says why)."""
        cid, task, key = job["cid"], job["task"], job["key"]
        if not self.log(**self.start_fields(job, "start")):
            return "failed", "the journal could not be written", ""  # no line, no press
        state, said, wrote, was, changed = "done", "", "", None, None
        for number, call in enumerate(job["calls"]):
            call_cid = job["ids"][number]
            self.own(call_cid)
            try:
                if call["path"].startswith("super:"):
                    answer = self.local(call["path"], call["body"], str(job["extra"].get("redo_of") or call_cid))  # a redo opens the loop under the cid of the press it repeats, so that the press can be taken back again
                elif job["by"] == "super":
                    answer = self.press(token, call["path"], dict(call["body"]), call_cid)
                else:
                    answer = self.press(token, call["path"], dict(call["body"]), call_cid, by="page")  # the person pressed this: the board's event says so
                if not isinstance(answer, dict):
                    answer = {"status": "failed", "body": {}}
            except Exception as error:  # noqa: BLE001 - a press that raises is a failed press
                answer = {"status": "failed", "body": {"why": one_line(error) or "error"}}
            got = str(answer.get("status") or "")
            if number == 0 and got in ("unpaired", "busy"):  # nothing ran
                self.log(**dict(self.fields(job), state="not-applied", why=got))
                return got, "", ""
            if got != "done":
                state = got if got in ENDS else "failed"
                said = reason_of(answer) or ("no answer in time" if got == "timeout" else got)
                break
            wrote = file_of(answer) or wrote
            body = answer.get("body") if isinstance(answer.get("body"), dict) else {}
            found = body.get("result") if isinstance(body.get("result"), dict) else {}
            if key == "review set" and isinstance(found.get("was"), int) and not isinstance(found.get("was"), bool):
                was = found["was"]
            if key == "task link" and isinstance(found.get("changed"), bool):
                changed = found["changed"]
            if call.get("wait") == "unpaused" and not self.unpaused(task):
                state, said = "failed", "the task is still paused"
                break
        end = dict(self.fields(job), state=state)
        if said:
            end["why"] = said
        if was is not None:
            end["was"] = was
            self.remember(cid, was=was)
        if changed is not None:
            end["changed"] = changed
            self.remember(cid, changed=changed)
        self.log(**end)
        if state == "done" and job["by"] == "super" and key in TEXT_ACTS and isinstance(job.get("text"), str) and job["text"].strip() and self.loops is not None:
            try:  # the message went out: wait for the task's reply (a book that fails is no failed press)
                self.loops.open_reply(task, cid, self.now())
            except Exception:  # noqa: BLE001 - a helper
                pass
        return state, said, wrote

    def own(self, cid: str) -> None:
        with self.gate:
            self.mine[cid] = True
            while len(self.mine) > 400:
                self.mine.popitem(last=False)

    def owns(self, cid: Any) -> bool:
        """This runner pressed (or is pressing) the call `cid`: a press of the super agent, or the person's undo or redo of one."""
        with self.gate:
            return cid in self.mine

    def local(self, path: str, body: Dict[str, Any], cid: str) -> Dict[str, Any]:
        """The calls of a `follow` (no board call): open the loop, or take it away. Answers as `press` does."""
        if self.loops is None:
            return {"status": "failed", "body": {"why": "no follow-up book"}}
        if path == superundo.LOOP_PATH and body.get("wait") == "outside":
            found = superfollow.open_outside(self.root, self.loops, body, cid)
        elif path == superundo.LOOP_PATH:
            found = self.loops.open_follow(str(body.get("task") or ""), str(body.get("wait") or ""), str(body.get("at") or ""), cid)
        elif path == superundo.LOOP_OFF:
            found = self.loops.remove_cid(body.get("cid"), str(body.get("task") or ""))
        else:
            found = {"ok": False, "why": "path"}
        return {"status": "done", "body": {"result": {}}} if found.get("ok") else {"status": "failed", "body": {"why": str(found.get("why") or "failed")}}

    # ---- the hold, its timer, and the endpoint of undo and redo
    def waiting(self) -> bool:
        """Something is held (the board's thread looks again until it is pressed or taken back)."""
        with self.gate:
            return bool(self.holds)

    def put_hold(self, job: Dict[str, Any], token: str, due: datetime, **more: Any) -> None:
        """Keep a held press in memory (the `held` line is written first by the caller). `n` is the order of the holds: two due together run in it."""
        with self.gate:
            self.count += 1
            self.holds[job["cid"]] = dict({"job": job, "token": token, "due": due, "day": superhome.local_day(self.now()), "n": self.count, "at": self.now().astimezone(timezone.utc)}, **more)
        self.nudge()

    def nudge(self) -> None:
        """Tell the board's hold thread to look again (a helper)."""
        if callable(self.wake):
            try:
                self.wake()
            except Exception:  # noqa: BLE001 - a helper
                pass

    def tell(self, state: str, job: Dict[str, Any], **more: Any) -> None:
        """One event to every page about a press of the person (`held`, `cancelled`, `failed`); never for the super agent's own presses, which the pages learn from the journal. A helper."""
        if job.get("by") != "person" or not callable(self.on_event):
            return
        try:
            self.on_event(state, job, **more)
        except Exception:  # noqa: BLE001 - the page's own timers and the next look find out
            pass

    def next_in(self, now: Optional[datetime] = None) -> Optional[float]:
        """Seconds until the earliest held press is due (0 when it is), or None when nothing is held."""
        moment = (now or self.now()).astimezone(timezone.utc)
        with self.gate:
            if not self.holds:
                return None
            return max(0.0, min((held["due"] - moment).total_seconds() for held in self.holds.values()))

    def release(self, now: Optional[datetime] = None) -> int:
        """Press every held press that is due, the earliest first (the order they were made in when due together); gives how many. Never raises. The press itself runs outside the gate, one after the other, and one `release` at a time:
        a second caller leaves what is due to the first (it looks again until nothing is due), so the held calls of one task never run side by side."""
        if not self.releasing.acquire(False):
            return 0
        try:
            return self.release_all(now)
        finally:
            self.releasing.release()

    def release_all(self, now: Optional[datetime]) -> int:
        moment = (now or self.now()).astimezone(timezone.utc)
        count = 0
        while True:
            with self.gate:
                due = [(held["due"], held.get("n", 0), cid) for cid, held in self.holds.items() if held["due"] <= moment]
                if not due:
                    return count
                cid = min(due)[2]
                held = self.holds.pop(cid)
                self.pressing[cid] = held["job"]  # in the same gate as the pop: a cancel that comes now finds the press neither held nor unknown, it is running
            count += 1
            job = held["job"]
            try:
                state, said, _wrote = self.go(job, held["token"])
                if job["by"] == "person" and (state in ("unpaired", "busy") or said == JOURNAL_FAILED):  # the board never took it: no `acts` event will come, so the page is told here
                    self.tell("failed", job, why="unpaired" if state == "unpaired" else "busy" if state == "busy" else "journal")
            except Exception:  # noqa: BLE001 - a press that cannot be worked is a line less, never a thread less
                self.log(**dict(self.fields(job), state="failed", why="error"))
                self.tell("failed", job, why="error")
            finally:
                with self.gate:
                    self.pressing.pop(cid, None)

    def expire(self) -> int:
        """At the board's start: every `held` line of today that has no end is `expired` (`why: "board restarted"`); nothing is pressed. Gives how many."""
        found = superjournal.read(self.root, superhome.local_day(self.now()))
        if found.get("problem") not in ("", "missing"):
            return 0
        last: Dict[str, Dict[str, Any]] = {}
        for line in found["lines"]:
            if line.get("kind") == "did" and isinstance(line.get("cid"), str):
                last[line["cid"]] = line
        count = 0
        for cid, line in last.items():
            if line.get("state") == "held":
                extra = {name: line[name] for name in ("undo_of", "redo_of") if isinstance(line.get(name), str)}
                if self.log(state="expired", by=str(line.get("by") or "super"), task=str(line.get("task") or ""), act=str(line.get("act") or ""), cid=cid, why="board restarted", **extra):
                    count += 1
                    self.expired = (self.expired + [{"cid": cid, "task": str(line.get("task") or ""), "act": str(line.get("act") or ""), "by": str(line.get("by") or "super")}])[-EXPIRED_KEEP:]  # 1.9.2: what a page that was waiting for it is told ("Not sent")
        return count

    @staticmethod
    def fresh() -> str:
        return "c-" + uuid.uuid4().hex[:16]

    def undo(self, token: Any, cid: Any, op: Any) -> Dict[str, Any]:
        """`{cid, op}` of `/api/super/undo` (the caller has checked that the browser is paired). `{ok: true, state, due?}` or `{ok: false, why}` with a short plain reason. One call at a time for one press: a second one gets `busy`."""
        if op not in ("undo", "redo"):
            return {"ok": False, "why": "op"}
        if not isinstance(token, str) or not token:
            return {"ok": False, "why": "unpaired"}
        if not isinstance(cid, str) or not cid:
            return {"ok": False, "why": "unknown"}
        with self.gate:
            if cid in self.busy:
                return {"ok": False, "why": "busy"}
            self.busy.add(cid)
        try:
            return self.undo_one(token, cid, op)
        finally:
            with self.gate:
                self.busy.discard(cid)

    def held_of(self, cid: str) -> Optional[str]:
        """The key in `holds` of the held press the person means by `cid`: the press itself, or the redo of it that is held now."""
        with self.gate:
            if cid in self.holds:
                return cid
            for name, held in self.holds.items():
                if held["job"]["extra"].get("redo_of") == cid:
                    return name
        return None

    def undo_one(self, token: str, cid: str, op: str) -> Dict[str, Any]:
        if op == "undo":
            name = self.held_of(cid)  # memory first: a press held before midnight is in yesterday's journal, not today's
            if name is not None:
                return self.cancel(name)
        found = superjournal.read(self.root, superhome.local_day(self.now()))
        if found.get("problem") not in ("", "missing"):
            return {"ok": False, "why": "the journal cannot be read"}
        info = superundo.trace(found["lines"], cid)
        if info is None or info.get("derived"):  # a reverse or a repeat is not a press to take back: the person redoes the original
            return {"ok": False, "why": "unknown"}
        self.recalled(info)
        state, key = info["state"], info["act"]
        if state == "start":
            return {"ok": False, "why": "busy"}
        if op == "undo":
            if state == "held":
                return self.cancel(info["cur"])
            if state == "undone":
                return {"ok": False, "why": "already undone"}
            if state != "done":
                return {"ok": False, "why": "none"}
            back = superundo.reverse(info)
            if back is None:
                if (key == "rename" and not info.get("was_whole", True)) or (key == "task link" and not info.get("calls_whole", True)):
                    return {"ok": False, "why": "not kept whole"}
                return {"ok": False, "why": "already pressed" if key in superundo.HOLD_ACTS else "none"}
            name, path, body = back
            job = {"task": info["task"], "cid": self.fresh(), "key": name, "calls": [{"path": path, "body": body}], "by": "person", "extra": {"undo_of": info["cid"]}}
            job["ids"] = [job["cid"]]
            return self.person_press(job, token, "undone", info)
        if state != "undone":
            return {"ok": False, "why": "held" if state == "held" else "not undone"}
        if not info.get("calls"):
            return {"ok": False, "why": "none"}
        if not info.get("calls_whole", True):
            return {"ok": False, "why": "not kept whole"}  # the journal redacted or cut what it kept: not pressed again as if it were the original
        job = {"task": info["task"], "cid": self.fresh(), "key": key, "calls": copy.deepcopy(info["calls"]), "by": "person", "extra": {"redo_of": info["cid"]}}
        if isinstance(info.get("text"), str):
            job["text"] = info["text"]
        job["ids"] = [job["cid"]] + [self.fresh() for _ in info["calls"][1:]]
        if self.holds_it(key, info["calls"]):
            due = self.now().astimezone(timezone.utc) + timedelta(seconds=self.hold)
            line = self.start_fields(job, "held")
            line["due"] = due.strftime("%Y-%m-%dT%H:%M:%SZ")
            if not self.log(**line):
                return {"ok": False, "why": "the journal cannot be written"}
            self.put_hold(job, token, due)
            return {"ok": True, "state": "held", "due": line["due"]}
        return self.person_press(job, token, "done", info)

    def cancel(self, name: str) -> Dict[str, Any]:
        """Take back a held press (`name`: its key in `holds`): nothing is pressed. A press the timer took already is not held any more. A press held on an earlier day is written to the journal of today, with its calls and text, so that it can be redone.
        The held calls of the same task that were queued behind it (`behind`, and those behind them) are taken back with it, each with its own line and event; `queued` lists them (only when there are some)."""
        with self.gate:
            held = self.holds.pop(name, None)
            behind = self.pull_behind(name) if held is not None else []
        if held is None:
            return {"ok": False, "why": "already pressed"}
        self.untake(held, "")
        for one in behind:
            self.untake(one, name)
        self.nudge()
        out: Dict[str, Any] = {"ok": True, "state": "undone"}
        if behind:
            out["queued"] = [one["job"]["cid"] for one in behind]
        return out

    def pull_behind(self, name: str) -> List[Dict[str, Any]]:
        """(Inside the gate.) Take out of `holds` every call queued behind `name`, and every call behind those, in the order they were made."""
        gone, out = {name}, []
        found = True
        while found:
            found = False
            for cid, held in list(self.holds.items()):
                if held.get("behind") in gone:
                    gone.add(cid)
                    out.append(self.holds.pop(cid))
                    found = True
        return sorted(out, key=lambda one: one.get("n", 0))

    def untake(self, held: Dict[str, Any], queue_of: str) -> None:
        """The journal line and the event of a held press that was taken back (`queue_of`: the cid whose cancel took it, for one queued behind it)."""
        job = held["job"]
        extra = {"why": "queue"} if queue_of else {}
        if held.get("day") not in (None, superhome.local_day(self.now())):
            self.log(**dict(self.start_fields(job, "undone"), by="person", **extra))
        else:
            self.log(**dict(self.fields(job), state="undone", by="person", **extra))
        with self.gate:
            self.tombs[job["cid"]] = True
            while len(self.tombs) > TOMBS:
                self.tombs.popitem(last=False)
        self.tell("cancelled", job, **({"queue_of": queue_of} if queue_of else {}))

    def person_press(self, job: Dict[str, Any], token: str, state: str, info: Dict[str, Any]) -> Dict[str, Any]:
        """Press the reverse or the repeat of a done press as the person's own: `{ok: true, state}` when it ended `done`, else the board's reason."""
        end, said, _wrote = self.go(job, token)
        if end == "done":
            return {"ok": True, "state": state}
        return {"ok": False, "why": said or ("unpaired" if end == "unpaired" else end)}

    # ---- the person's own decisions, held (1.9.2, N5)
    @staticmethod
    def stamp_of(moment: datetime) -> str:
        return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def view_of(self, held: Dict[str, Any], now: Optional[datetime] = None) -> Dict[str, Any]:
        """What a page needs to draw the countdown of a held call: `due` (UTC, as the journal writes it) and `left` (seconds from now, so a page counts on its own clock)."""
        moment = (now or self.now()).astimezone(timezone.utc)
        out: Dict[str, Any] = {"due": self.stamp_of(held["due"]), "left": round(max(0.0, (held["due"] - moment).total_seconds()), 1)}
        if held.get("behind"):
            out["behind"] = held["behind"]
        return out

    def repeat(self, cid: str) -> Optional[Dict[str, Any]]:
        """A post of a `cid` this runner knows already (a page that sent it twice, or a cancel that arrived before its post): the answer the first one got, or None when it is new."""
        with self.gate:
            held = self.holds.get(cid)
            if held is not None:
                return dict({"accepted": True, "cid": cid}, **self.view_of(held))
            if cid in self.tombs:
                return {"accepted": True, "cid": cid, "cancelled": True}
            if cid in self.pressing:
                return {"accepted": True, "cid": cid}
        return None

    def hold_call(self, token: Any, key: str, path: str, body: Dict[str, Any], cid: str, seconds: float) -> Optional[Dict[str, Any]]:
        """Keep a decision of the person for `seconds` before it is pressed. `{accepted, cid, due, left, behind?}` when it is held (a `held` line in the journal, the call in memory, an event to every page), None when it is not: the caller then
        presses it at once, as before (no token, `seconds` 0, too many held, the journal cannot be written: never a refusal of the person's own press for that). The call keeps its `cid`, so the `acts` events that follow are the ones it always had."""
        if not isinstance(token, str) or not token or seconds <= 0 or not vslink_ok(cid):
            return None
        task = str(body.get("task") or "") if isinstance(body.get("task"), str) else ""
        call = {"path": path, "body": {name: value for name, value in body.items() if name not in ("cid", "hold")}}
        job: Dict[str, Any] = {"task": task, "cid": cid, "key": key, "calls": [call], "by": "person", "extra": {}, "ids": [cid]}
        with self.gate:
            if len(self.holds) >= MAX_HELD:
                return None
        if key in superundo.REDO_ACTS:
            self.was_before(job)
            self.keep(job)
        moment = self.now().astimezone(timezone.utc)
        due = moment + timedelta(seconds=seconds)
        behind = ""
        with self.gate:
            ahead = [(held["due"], held.get("n", 0), name) for name, held in self.holds.items() if task and held["job"]["by"] == "person" and held["job"]["task"] == task]
            if ahead:
                latest = max(ahead)
                due, behind = max(due, latest[0]), latest[2]  # queued behind the last held call of the task: never earlier than it
        line = self.start_fields(job, "held")
        line["due"] = self.stamp_of(due)
        if not self.log(**line):
            return None
        self.put_hold(job, token, due, **({"behind": behind} if behind else {}), seconds=seconds)
        found = {"accepted": True, "cid": cid, "hold": seconds, **self.view_of(self.holds.get(cid) or {"due": due, "behind": behind}, moment)}
        self.tell("held", job, **{name: found[name] for name in ("due", "left", "behind") if name in found})
        return found

    def cancel_held(self, cid: Any) -> Dict[str, Any]:
        """The page's Undo of a held decision. `{ok: true, state: "cancelled", queued?}` when it was held (nothing ran). Else `{ok: false, why: "too-late", state, reverse, via}`: it ran or is running (`state`: running, done, failed, not-applied;
        `reverse`: the press has a reverse the person finds in Today, `via` names it), or `{ok: false, why: "expired" | "cid"}`. A `cid` nothing knows is remembered as cancelled, so that a post that comes after it is not run."""
        if not isinstance(cid, str) or not vslink_ok(cid):
            return {"ok": False, "why": "cid"}
        found = self.cancel(cid)
        if found.get("ok"):
            return dict(found, state="cancelled", cid=cid)
        with self.gate:
            running = cid in self.pressing
            again = cid in self.tombs
        if again:
            return {"ok": True, "state": "cancelled", "cid": cid, "again": True}
        state = "running" if running else (self.state_of(cid) if callable(self.state_of) else "")
        info = None
        try:
            journal = superjournal.read(self.root, superhome.local_day(self.now()))
            if journal.get("problem") in ("", "missing"):
                info = superundo.trace(journal["lines"], cid)
        except Exception:  # noqa: BLE001 - not read: no reverse is offered
            info = None
        if info is not None:
            self.recalled(info)
        if not state and info is not None:
            state = {"start": "running", "undone": "cancelled", "expired": "expired", "failed": info.get("end") or "failed"}.get(info["state"], info["state"])
        if state == "expired":
            return {"ok": False, "why": "expired", "cid": cid}
        if state == "cancelled":
            return {"ok": True, "state": "cancelled", "cid": cid, "again": True}
        if not state:
            with self.gate:  # nothing has this call yet: its post is on the way (or lost); it will not be run
                self.tombs[cid] = True
                while len(self.tombs) > TOMBS:
                    self.tombs.popitem(last=False)
            return {"ok": True, "state": "cancelled", "cid": cid, "early": True}
        can = superundo.can_of(info) if info is not None else {"can": "none", "via": ""}
        return {"ok": False, "why": "too-late", "cid": cid, "state": state, "reverse": can["can"] == "undo", "via": can.get("via", ""), "task": str(info.get("task") or "") if info else ""}

    def extend_held(self, cid: Any, seconds: Any = None, exact: Any = False) -> Dict[str, Any]:
        """The pointer rests on the card: move the due time of a held call to `seconds` from now (at most EXTEND_MAX; the call's own hold time when missing), never earlier than it was and never later than LIFE seconds after the press. The calls queued behind it
        keep their order (their due is raised to this one's). `{ok: true, cid, due, left}`, or `{ok: false, why: "too-late"}` when it is not held (it ran, or was taken back), `cid` when the id is no id."""
        if not isinstance(cid, str) or not vslink_ok(cid):
            return {"ok": False, "why": "cid"}
        moment = self.now().astimezone(timezone.utc)
        with self.gate:
            held = self.holds.get(cid)
            if held is None or held["job"]["by"] != "person":
                return {"ok": False, "why": "too-late", "cid": cid}
            asked = float(held.get("seconds") or HOLD)
            if isinstance(seconds, (int, float)) and not isinstance(seconds, bool) and 0 < seconds < float("inf"):
                asked = float(seconds)
            wanted = min(moment + timedelta(seconds=min(asked, EXTEND_MAX)), held["at"] + timedelta(seconds=LIFE))
            front = self.holds.get(held.get("behind") or "")
            if front is not None:
                wanted = max(wanted, front["due"])  # queued behind another call: never before it
            if wanted > held["due"] or (exact is True and wanted < held["due"]):  # 1.9.5 (U-b): `exact`, the pointer left: the due time comes back to `seconds` from now (the margin kept while it rested is taken off); never before the call's own press
                held["due"] = wanted
            moved = [held]  # this call, then the ones queued behind it (and behind those), each never earlier than the one it waits for
            for other in sorted(self.holds.values(), key=lambda one: one.get("n", 0)):
                if other is not held and other.get("behind") in {one["job"]["cid"] for one in moved}:
                    other["due"] = max(other["due"], self.holds[other["behind"]]["due"])
                    moved.append(other)
            told = [(one["job"], self.view_of(one, moment)) for one in moved]
        self.nudge()
        for job, shown in told:
            self.tell("held", job, **shown)
        return dict({"ok": True, "cid": cid}, **told[0][1])

    def held_list(self) -> List[Dict[str, Any]]:
        """What the person has held now, oldest first: `{cid, task, act, due, left, behind?}` (a page that was reloaded draws its cards from it)."""
        moment = self.now().astimezone(timezone.utc)
        with self.gate:
            found = sorted((one for one in self.holds.values() if one["job"]["by"] == "person"), key=lambda one: one.get("n", 0))
            return [dict({"cid": one["job"]["cid"], "task": one["job"]["task"], "act": one["job"]["key"]}, **self.view_of(one, moment)) for one in found]

    def unpaused(self, task: str) -> bool:
        """Wait (at most WAIT_UNPAUSED seconds) until the task's row says it is no longer paused."""
        waited = 0.0
        while True:
            try:
                row = superact.row_of(self.board(), task)
                if row is not None and not row.get("paused_since"):
                    return True
            except Exception:  # noqa: BLE001 - rows not readable now: look again
                pass
            if waited >= pace.scaled(WAIT_UNPAUSED):
                return False
            self.sleep(LOOK)
            waited += LOOK
