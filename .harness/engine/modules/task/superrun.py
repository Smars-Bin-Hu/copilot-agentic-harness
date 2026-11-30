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
At most MAX_PRESSES calls in one run. `run` never raises, starts no thread and holds no lock of the chat; it may take up to a minute. A pairing token is never written anywhere.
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

from core import tasks

from . import superact, superexec, superhome, superjournal, superlearn, superloops, superprompt, superundo, taskarchive, taskreview

MAX_PRESSES = 12
LOOK = 0.5  # seconds between two looks at the rows
WAIT_RULES = 10.0  # seconds a `wait` entry is judged again
WAIT_UNPAUSED = 15.0  # seconds a resumed task may take to show it is no longer paused
SAID_MAX = 300
FILE_MAX = 300  # characters of a `file` of a result
ENDS = ("done", "failed", "not-applied")
HOLD = 10.0  # seconds a `send`, `steer`, `reopen` with text and `archive` wait before the board presses them: the person can take them back (design section 15)
TEXT_ACTS = ("send", "reopen", "steer")  # their calls carry the text the person's words made; the start line holds it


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
        return found

    def compose(self, entry: Dict[str, Any], rows: List[Dict[str, Any]], words: str) -> None:
        """A `send` that came as `fields`: its call carries the message `superprompt` makes (the template of the task's kind, the fields, then the person's words pasted by code), as the card shows it.
        Not when the call carries the person's own words alone (a task that waits for an answer). A message that cannot be composed leaves the plain text."""
        proposal = entry.get("proposal") if isinstance(entry.get("proposal"), dict) else {}
        if proposal.get("kind") != "send" or not isinstance(proposal.get("fields"), dict):
            return
        row = superact.row_of(rows, proposal.get("task"))
        for call in entry.get("calls") or []:
            if call.get("path") == "/api/super/send" and row is not None and row.get("waiting_why") not in superexec.OWN_WORDS and call["body"].get("text") == proposal.get("text"):
                made = superprompt.compose(self.root, row, proposal["fields"], words)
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

    def again(self, kind: str, words: str, raw: List[Any], turn_id: Any, picked: Any, index: int, entry: Dict[str, Any], failed: Set[str]) -> Dict[str, Any]:
        """A `wait` entry: judged again against fresh rows, a few times, until it is no longer a `wait`. Not when an earlier step of its task did not end `done`."""
        if str(entry["proposal"].get("task") or "") in failed:
            return entry
        waited = 0.0
        last = dict(entry, verdict="no", why="after")
        while waited < WAIT_RULES:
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
            found["sent"] = job["text"]  # what the task was sent, as it went (the person's own words to a task that waits for an answer): the card shows this, not a text made again later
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
        with self.gate:
            self.holds[job["cid"]] = {"job": job, "token": token, "due": due, "day": superhome.local_day(self.now())}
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
        if path == superundo.LOOP_PATH:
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

    def release(self, now: Optional[datetime] = None) -> int:
        """Press every held press that is due; gives how many. Never raises. The press itself runs outside the gate, one after the other."""
        moment = (now or self.now()).astimezone(timezone.utc)
        count = 0
        while True:
            with self.gate:
                due = [(held["due"], cid) for cid, held in self.holds.items() if held["due"] <= moment]
                if not due:
                    return count
                cid = min(due)[1]
                held = self.holds.pop(cid)
            count += 1
            try:
                self.go(held["job"], held["token"])
            except Exception:  # noqa: BLE001 - a press that cannot be worked is a line less, never a thread less
                self.log(**dict(self.fields(held["job"]), state="failed", why="error"))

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
            with self.gate:
                self.holds[job["cid"]] = {"job": job, "token": token, "due": due, "day": superhome.local_day(self.now())}
            return {"ok": True, "state": "held", "due": line["due"]}
        return self.person_press(job, token, "done", info)

    def cancel(self, name: str) -> Dict[str, Any]:
        """Take back a held press (`name`: its key in `holds`): nothing is pressed. A press the timer took already is not held any more. A press held on an earlier day is written to the journal of today, with its calls and text, so that it can be redone."""
        with self.gate:
            held = self.holds.pop(name, None)
        if held is None:
            return {"ok": False, "why": "already pressed"}
        job = held["job"]
        if held.get("day") not in (None, superhome.local_day(self.now())):
            self.log(**dict(self.start_fields(job, "undone"), by="person"))
        else:
            self.log(**dict(self.fields(job), state="undone", by="person"))
        return {"ok": True, "state": "undone"}

    def person_press(self, job: Dict[str, Any], token: str, state: str, info: Dict[str, Any]) -> Dict[str, Any]:
        """Press the reverse or the repeat of a done press as the person's own: `{ok: true, state}` when it ended `done`, else the board's reason."""
        end, said, _wrote = self.go(job, token)
        if end == "done":
            return {"ok": True, "state": state}
        return {"ok": False, "why": said or ("unpaired" if end == "unpaired" else end)}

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
            if waited >= WAIT_UNPAUSED:
                return False
            self.sleep(LOOK)
            waited += LOOK
