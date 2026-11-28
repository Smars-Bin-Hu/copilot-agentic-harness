"""1.9.x, delivery 3a: commands that answer at once (interface 1.9 sections 3.4 and 7).

A call of the task page that carries a `cid` (the page sent it through `ACTIONS.run` with the hub core on) is not worked out while the HTTP request waits. The server answers `{"accepted": true,
"cid": ...}` in the same instant, works the call out on a thread of its own with the very code the call has without a `cid`, and tells what became of it as a numbered `acts` event of the hub:
`{"cid", "state": "done" | "failed", "result" | "why", "fallback", "changed"}`. The real state follows in the rows: after a call that changed a task, the task's row carries the `cid` in `cids`
(`stamp`), so the page's pending mark goes in the frame the real row comes.

What is here is the board's own bookkeeping, in memory: nothing here decides whether a call is allowed (the endpoints do that, as before), and hooks, the gate and the command line never read it.
A call that cannot be taken (too many at once, a repeat of a `cid` is no new work) is answered the old way, with the request held. With no hub (`board.core` = classic) nothing is accepted."""

from __future__ import annotations

import json
import threading
import time
from collections import OrderedDict
from typing import Any, Callable, Dict, List, Optional, Tuple

from core import meter

from . import vslink

ACT_ACTIONS = ("approve-action", "dismiss action", "task allow", "accept", "reopen",  # the `action` of `/api/act` that is worked out behind: a decision on a held call, Accept, Reopen,
               "pause", "resume", "confirm-req", "approve-plan", "approve-promote", "recover", "review extend", "review waive", "review dismiss", "review set", "task link",  # and (batch b) what the List's row buttons and the Super view's cards press
               "test runner", "offwork", "onwork")  # and (batch c) the test-runner switch of a task, and Off work / On work (they name no task: every task)
PATHS = ("/api/act", "/api/batch", "/api/confirm", "/api/answer", "/api/stop", "/api/steer", "/api/queue", "/api/draft",
         "/api/close", "/api/archive", "/api/send", "/api/super/send", "/api/super/history/act",  # batch b: Close, Archive, a message to the chat (`/api/send`), the Super view's direct message and its history panel
         "/api/compact", "/api/resume", "/api/title", "/api/bgstop", "/api/setting", "/api/chatconfig", "/api/tell", "/api/void", "/api/making", "/api/hook-ack",  # batch c: the buttons that change something and draw nothing from the answer
         "/api/autorun/on", "/api/autorun/stop", "/api/fileop", "/api/run", "/api/skill", "/api/setup", "/api/integrity")  # (`ONLY` names the steps and ops of seven of them that change something; the others of those paths read, preview or wait for their answer)
RAW_PATHS = ("/api/super/send", "/api/super/history/act", "/api/autorun/on", "/api/autorun/stop")  # these answer `{ok, why ...}` (not `{result}`) with status 200: an `ok: false` is the call's failure, and the whole answer goes in the event (`answer`) so the page's own code reads it as it always did
QUIET_PATHS = ("/api/super/history/act",)  # a change of the chat's old days, no task: no touch of the hub
DRAFT_OPS = ("add", "edit", "delete", "use")  # the notes the page saves from a panel (batch c: also a change of one note; the answer's list rides in the event, and a list over the cap is read again by the page); `list` is a read and stays as it was
ONLY = {"/api/autorun/on": ("step", ("act",), True), "/api/skill": ("step", ("act",), False), "/api/setup": ("step", ("save",), False), "/api/integrity": ("step", ("accept",), False),
        "/api/fileop": ("op", ("write", "file", "folder", "rename", "delete"), False), "/api/run": ("op", ("stop",), False), "/api/making": ("op", ("dismiss",), False)}  # path -> (key, the values that change something, a missing key counts as the first value): the other steps and ops read, preview or wait for their answer
RESULT_MAX = 12000  # the biggest `result` an event carries (as JSON text); a bigger one is left out and the page asks for what it needs
RUNNING_MAX = 12  # calls worked out at once; one more is answered the old way
SEEN_MAX = 400  # cids remembered, so a repeat of one is not worked out twice
STAMPS = 8  # cids kept for one task (`cids` of its row)
STAMPED_TASKS = 200  # tasks that keep their cids
WHY_MAX = 600


def _clip(text: Any) -> str:
    flat = str(text or "").strip()
    return flat if len(flat) <= WHY_MAX else flat[:WHY_MAX - 1].rstrip() + "…"


class Acts:
    """The accepted calls of one board: who runs, which `cid` a task's row carries."""

    def __init__(self, board: Any) -> None:
        self.board = board
        self.lock = threading.Lock()
        self.running = 0
        self.seen: "OrderedDict[str, bool]" = OrderedDict()
        self.stamps: "OrderedDict[str, List[str]]" = OrderedDict()
        self.locks: Dict[str, threading.Lock] = {}  # one call of a task at a time (as the requests of one page were in order), others of other tasks go on
        self.on = True  # a test or an operator may switch it off

    # ---- what is taken
    def cid_for(self, path: str, data: Dict[str, Any]) -> str:
        """The `cid` of this call when it is to be worked out behind, else "". Only with the hub core, only a well-formed `cid`, only a call that changes something (never a preview or a read)."""
        if not self.on or getattr(self.board, "hub", None) is None or path not in PATHS:
            return ""
        cid = vslink.clean_cid(data.get("cid"))
        if not cid:
            return ""
        if path in ("/api/act", "/api/batch", "/api/close", "/api/archive", "/api/send"):
            if str(data.get("step", "act")) != "act":  # a preview, the steps of the close dialog: a read
                return ""
            if path == "/api/act" and str(data.get("action", "")) not in ACT_ACTIONS:
                return ""
        elif path == "/api/draft" and str(data.get("op", "add")) not in DRAFT_OPS:
            return ""
        elif path in ONLY:
            key, values, missing = ONLY[path]
            got = data.get(key)
            if not (got in values if got is not None else missing):
                return ""
        return cid

    def start(self, cid: str, data: Dict[str, Any], work: Callable[[], Tuple[int, Dict[str, Any], List[str], bool]], raw: bool = False, path: str = "") -> bool:
        """Take the call: True when it is answered "accepted" (worked out now, or it was before); False when the caller must work it out itself."""
        since = time.monotonic() if meter.enabled() else 0.0  # no clock read while the meter is off
        with self.lock:
            if cid in self.seen:
                return True  # the same call again (a page that sent it twice): the first one's outcome is the answer
            if self.running >= RUNNING_MAX:
                meter.add("acts.fallback")
                return False
            self.seen[cid] = True
            while len(self.seen) > SEEN_MAX:
                self.seen.popitem(last=False)
            self.running += 1
        try:
            threading.Thread(target=self._run, args=(cid, (str(data.get("task") or "")[:200] if isinstance(data.get("task"), str) and data.get("task") else "path:" + path), work, raw, since), name="board-act", daemon=True).start()
        except Exception:  # noqa: BLE001 - no thread to be had: the caller works it out itself
            with self.lock:
                self.running -= 1
                self.seen.pop(cid, None)
            meter.add("acts.fallback")
            return False
        return True

    # ---- the work
    def _gate(self, name: str) -> threading.Lock:
        with self.lock:
            return self.locks.setdefault(name, threading.Lock())

    def _run(self, cid: str, key: str, work: Callable[[], Tuple[int, Dict[str, Any], List[str], bool]], raw: bool = False, since: float = 0.0) -> None:
        names: List[str] = []
        line: Dict[str, Any]
        try:
            with self._gate(key):
                status, body, names, touch = work()
            if raw and isinstance(body, dict):  # the answer of a call of the Super view: `{ok, ...}`; `ok: false` is a refusal with a `why` the card shows (batch b)
                try:
                    answer = body if len(json.dumps(body, ensure_ascii=False)) <= RESULT_MAX else None
                except (TypeError, ValueError):
                    answer = None
                if status == 200 and body.get("ok") is not False:
                    line = {"state": "done", "result": None, "answer": answer}
                else:
                    line = {"state": "failed", "why": _clip(body.get("why") or body.get("error")), "status": status, "answer": answer}
                    if body.get("unpaired"):
                        line["unpaired"] = True
            elif status == 200:
                result = body.get("result") if isinstance(body, dict) else None
                try:
                    kept = result if result is None or len(json.dumps(result, ensure_ascii=False)) <= RESULT_MAX else None
                except (TypeError, ValueError):
                    kept = None
                line = {"state": "done", "result": kept}
            else:
                line = {"state": "failed", "why": _clip(body.get("error") if isinstance(body, dict) else ""), "status": status}
                for key in ("fallback", "changed", "unpaired"):
                    if isinstance(body, dict) and body.get(key):
                        line[key] = body[key]
            if touch and names and line["state"] == "done":
                self.stamp(names, cid)  # the row built after this touch says which call it answers
            hub = getattr(self.board, "hub", None)
            if hub is not None and touch:
                for name in dict.fromkeys(names or [""]):
                    hub.touch(name)
        except Exception as error:  # noqa: BLE001 - whatever went wrong is the call's failure, told to the page
            line = {"state": "failed", "why": _clip(error) or "The board could not carry this out."}
        finally:
            with self.lock:
                self.running -= 1
        if since:
            meter.add("acts." + ("done" if line.get("state") == "done" else "failed"), max(0.0, time.monotonic() - since))  # from accepted to outcome (the thread's wait for its task's gate is in it)
        hub = getattr(self.board, "hub", None)
        if hub is not None:
            try:
                hub.announce(dict(line, cid=cid))
            except Exception:  # noqa: BLE001 - the page's own timeout tells it that no word came
                pass

    # ---- the rows
    def stamp(self, names: List[str], cid: str) -> None:
        with self.lock:
            for name in names:
                found = [one for one in self.stamps.pop(name, []) if one != cid] + [cid]
                self.stamps[name] = found[-STAMPS:]
            while len(self.stamps) > STAMPED_TASKS:
                self.stamps.popitem(last=False)

    def cids_of(self, name: str) -> List[str]:
        """The cids of the calls that changed task `name` (the last few), for its row."""
        with self.lock:
            return list(self.stamps.get(name, ()))
