"""Runs what `superexec.decide` allows for one finished turn of the super agent (1.9): the board presses the buttons, one `cid` each, and keeps the journal.

  Runner(root, press, rows, served=None, now=None, sleep=time.sleep).run(turn_id, kind, words, agent_text, picked=None, token=None) -> [result]
          `press`: `Board.press` (`press(token, path, body, cid) -> {status, code, body}`). `rows`: a callable giving the board's rows as `BoardServer.rows()` does, fresh at each call. `served`: a callable giving the served actions.
          `now`: a callable giving the local time (for the `at` of a result and the day of the journal). `sleep`: the pause between two looks at the rows.
  result  `{n, cid, kind, task, action, verdict, why, status, said, at}`, one for each raw item, in order. `status`: `done`, `failed`, `not-applied` (the board's own words for how a call ended), `skipped` (an earlier step of the same task did not end `done`),
          `unknown` (a `did` line of this `cid` has no end: the board stopped in between), or "" when nothing was pressed. `said`: for a failure, the board's reason in one line. `file` (only when a pressed call ended `done` and the board's answer names one: `save report`): the path of the file it wrote, up to 300 characters.
          `sent` (only for a pressed `send`, `reopen` or `steer`): the text the call carried, as the journal's start line holds it.

Rules: a `do` entry gets a `did` line with `state: "start"` before its first call and one with the end state after it (the journal is written first: if the start line cannot be written nothing is pressed); an entry whose `cid` has a `did` line in today's journal is never pressed again.
A failed step stops the later entries of the same task, not the others. After a `do` that ended `done`, an entry that was a `wait` is judged again against fresh rows (a few looks over at most WAIT_RULES seconds; only a `do` ends the waiting, because the rows may lag a moment behind a press). No token, or a board that does not take the call: a card.
At most MAX_PRESSES calls in one run. `run` never raises, starts no thread and holds no lock of the chat; it may take up to a minute. A pairing token is never written anywhere.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set

from . import superact, superexec, superhome, superjournal, superprompt, taskarchive, taskreview

MAX_PRESSES = 12
LOOK = 0.5  # seconds between two looks at the rows
WAIT_RULES = 10.0  # seconds a `wait` entry is judged again
WAIT_UNPAUSED = 15.0  # seconds a resumed task may take to show it is no longer paused
SAID_MAX = 300
FILE_MAX = 300  # characters of a `file` of a result
ENDS = ("done", "failed", "not-applied")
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
    def __init__(self, root: Path, press: Callable[..., Dict[str, Any]], rows: Callable[[], Any], served: Optional[Callable[[], Any]] = None, now: Optional[Callable[[], datetime]] = None, sleep: Callable[[float], Any] = time.sleep) -> None:
        self.root = root
        self.press = press
        self.rows = rows
        self.served = served
        self.now = now or superhome.now
        self.sleep = sleep
        self.presses = 0
        self.unpaired = False  # the board said the token is not paired, in this run
        self.past: Optional[Dict[str, str]] = {}  # cid -> how an earlier run of the turn left it (today's journal)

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
                states[line["cid"]] = one if one in ENDS else states.get(line["cid"]) or "start"
        return states

    # ---- the run
    def run(self, turn_id: Any, kind: str, words: str, agent_text: str, picked: Optional[Dict[str, Any]] = None, token: Optional[str] = None) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        try:
            _shown, raw = superact.split(agent_text)
            if not raw:
                return []
            text = words if isinstance(words, str) else ""
            self.presses, self.unpaired = 0, False
            self.past = self.journaled()  # read once: the lines of an earlier run of this turn (this run's own lines are of other cids)
            current = self.judge(kind, text, raw, turn_id, picked, 0)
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
            if before != "done":  # as in that run: what did not end `done` stops the later steps of its task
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
        if found["status"] not in ("done", ""):  # "": the board did not take it, a card
            failed.add(task)
        return found

    def log(self, **fields: Any) -> bool:
        return superjournal.append(self.root, "did", moment=self.now(), **fields)

    def press_entry(self, turn_id: Any, entry: Dict[str, Any], token: str) -> Dict[str, Any]:
        task, cid, key = str(entry["proposal"].get("task") or ""), entry["cid"], superexec.key_of(entry["proposal"])
        start: Dict[str, Any] = {"state": "start", "by": "super", "task": task, "act": key, "cid": cid}
        if key in TEXT_ACTS:
            for call in entry["calls"]:
                if isinstance(call["body"].get("text"), str):
                    start["text"] = call["body"]["text"]
        if not self.log(**start):
            return self.result(entry, "failed", "the journal could not be written")  # no line, no press
        state, said, why, wrote = "done", "", "", ""
        for number, call in enumerate(entry["calls"]):
            call_cid = cid if number == 0 else superexec.cid_of(turn_id, f"{entry['n']}.{number}")
            self.presses += 1
            try:
                answer = self.press(token, call["path"], dict(call["body"]), call_cid)
                if not isinstance(answer, dict):
                    answer = {"status": "failed", "body": {}}
            except Exception as error:  # noqa: BLE001 - a press that raises is a failed press
                answer = {"status": "failed", "body": {"why": one_line(error) or "error"}}
            got = str(answer.get("status") or "")
            if number == 0 and got in ("unpaired", "busy"):  # nothing ran: the person's card
                self.unpaired = self.unpaired or got == "unpaired"  # the pairing is gone: the rest of the run is cards, with no line each
                self.log(state="not-applied", by="super", task=task, act=key, cid=cid, why=got)
                return self.result(entry, "", verdict="card", why=got)
            if got != "done":
                state = got if got in ENDS else "failed"
                said = reason_of(answer) or ("no answer in time" if got == "timeout" else got)
                break
            wrote = file_of(answer) or wrote
            if call.get("wait") == "unpaused" and not self.unpaused(task):
                state, said = "failed", "the task is still paused"
                break
        end: Dict[str, Any] = {"state": state, "by": "super", "task": task, "act": key, "cid": cid}
        if said:
            end["why"] = said
        self.log(**end)
        found = self.result(entry, state, said)
        if state == "done" and wrote:
            found["file"] = wrote
        if isinstance(start.get("text"), str):
            found["sent"] = start["text"]  # what the task was sent, as it went (the person's own words to a task that waits for an answer): the card shows this, not a text made again later
        return found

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
