"""1.9.x, delivery 3a: commands that answer at once (interface 1.9 sections 3.4 and 7).

A call of the task page that carries a `cid` (the page sent it through `ACTIONS.run` with the hub core on) is not worked out while the HTTP request waits. The server answers `{"accepted": true,
"cid": ...}` in the same instant, works the call out on a thread of its own with the very code the call has without a `cid`, and tells what became of it as a numbered `acts` event of the hub:
`{"cid", "state": "done" | "failed", "result" | "why", "fallback", "changed"}`. The real state follows in the rows: after a call that changed a task, the task's row carries the `cid` in `cids`
(`stamp`), so the page's pending mark goes in the frame the real row comes.

1.9.x, step 51: when a call is taken the board tells at once, as a numbered `acts` event with `state: "accepted"`, what a page needs to draw the intent without knowing the `cid`: `task`, `action` (the page's name for the
act), `class` (one of six: 1 make something new, 2 change my own thing, 3 ask a task to change state, 4 my decision, 5 remove something, 6 the answer is the result) and `by` ("page", or "super" for a caller that is no page and
holds a `cid` no page has). Another tab draws the same intent from it. A refusal because the state had already changed (`common.StateRefused`) ends as `not-applied`, not `failed`.

What is here is the board's own bookkeeping, in memory: nothing here decides whether a call is allowed (the endpoints do that, as before), and hooks, the gate and the command line never read it.
A call that cannot be taken (too many at once, a repeat of a `cid` is no new work) is answered the old way, with the request held.

1.9.2 (N5): a decision of the person (`HOLD_ACTS`, `HOLD_PATHS`, a `go` send) that carries `hold` is not worked out at once: the board keeps it for its hold time (`hold_for`: the page's `hold`, at most the policy `board.decision_hold_seconds`, default 5, 0 = off), tells every
page with an `acts` event `state: "held"` (`due`, `left`), and works it out at `due` with the same `cid` (`superrun.Runner`: the same journal, gate and release as the super agent's held presses). `cancelled` follows a cancel. `tell` builds those lines."""

from __future__ import annotations

import json
import threading
import time
from collections import OrderedDict
from typing import Any, Callable, Dict, List, Optional, Tuple

from core import config, meter

from . import common, vslink

ACT_ACTIONS = ("approve-action", "dismiss action", "task allow", "accept", "reopen",  # the `action` of `/api/act` that is worked out behind: a decision on a held call, Accept, Reopen,
               "pause", "resume", "confirm-req", "approve-plan", "approve-promote", "recover", "review extend", "review waive", "review dismiss", "review set", "task link",  # and (batch b) what the List's row buttons and the Super view's cards press
               "test runner", "offwork", "onwork")  # and (batch c) the test-runner switch of a task, and Off work / On work (they name no task: every task)
PATHS = ("/api/act", "/api/batch", "/api/confirm", "/api/answer", "/api/stop", "/api/steer", "/api/queue", "/api/draft",
         "/api/close", "/api/archive", "/api/send", "/api/super/send", "/api/super/history/act",  # batch b: Close, Archive, a message to the chat (`/api/send`), the Super view's direct message and its history panel
         "/api/compact", "/api/resume", "/api/title", "/api/bgstop", "/api/jobwatch", "/api/setting", "/api/chatconfig", "/api/guardon", "/api/retake", "/api/tell", "/api/void", "/api/making", "/api/hook-ack",  # batch c: the buttons that change something and draw nothing from the answer
         "/api/autorun/stop", "/api/autorun/answers", "/api/fileop", "/api/run", "/api/skill", "/api/setup", "/api/integrity", "/api/report/save", "/api/subagents", "/api/storage")  # (`ONLY` names the steps and ops of six of them that change something; the others of those paths read, preview or wait for their answer)
RAW_PATHS = ("/api/super/send", "/api/super/history/act", "/api/autorun/stop")  # these answer `{ok, why ...}` (not `{result}`) with status 200: an `ok: false` is the call's failure, and the whole answer goes in the event (`answer`) so the page's own code reads it as it always did
QUIET_PATHS = ("/api/super/history/act",)  # a change of the chat's old days, no task: no touch of the hub
DRAFT_OPS = ("add", "edit", "delete", "use")  # the notes the page saves from a panel (batch c: also a change of one note; the answer's list rides in the event, and a list over the cap is read again by the page); `list` is a read and stays as it was
ONLY = {"/api/skill": ("step", ("act",), False), "/api/setup": ("step", ("save",), False), "/api/storage": ("do", ("save", "team"), False), "/api/integrity": ("step", ("accept",), False),
        "/api/fileop": ("op", ("write", "file", "folder", "rename", "delete"), False), "/api/run": ("op", ("stop",), False), "/api/making": ("op", ("dismiss",), False)}  # path -> (key, the values that change something, a missing key counts as the first value): the other steps and ops read, preview or wait for their answer
# 1.9.x, step 51: the six classes of an action (one table: the page's table in actions.js says the same, a test compares them). `describe` gives the page's name of the act and its class.
#   1 make something new  2 change my own thing  3 ask a task to change state  4 my decision  5 remove something  6 the answer is the result
CLASS_OF_ACT = {"approve-action": ("approve", 4), "dismiss action": ("dismiss", 4), "task allow": ("allow", 2), "accept": ("accept", 3), "reopen": ("reopen", 3), "pause": ("pause", 3), "resume": ("resume", 3),
                "confirm-req": ("confirm-req", 4), "approve-plan": ("approve-plan", 4), "approve-promote": ("approve-promote", 4), "recover": ("recover", 4), "review extend": ("review extend", 4),
                "review waive": ("review waive", 4), "review dismiss": ("review dismiss", 4), "review set": ("review set", 2), "task link": ("task link", 2), "test runner": ("test runner", 2),
                "offwork": ("offwork", 3), "onwork": ("onwork", 3)}  # the `action` of `/api/act`
CLASS_OF_PATH = {"/api/batch": ("approve", 4), "/api/confirm": ("confirm", 4), "/api/answer": ("answer", 4), "/api/stop": ("stop", 3), "/api/steer": ("steer", 1), "/api/queue": ("queue", 1),
                 "/api/close": ("close", 3), "/api/archive": ("archive", 5), "/api/send": ("send", 1), "/api/super/send": ("direct", 1), "/api/super/history/act": ("history", 5), "/api/compact": ("compact", 3),
                 "/api/resume": ("retry", 3), "/api/title": ("title", 2), "/api/bgstop": ("bgstop", 3), "/api/jobwatch": ("jobwatch", 2), "/api/setting": ("setting", 2), "/api/chatconfig": ("chatconfig", 2), "/api/guardon": ("guardon", 3), "/api/retake": ("retake", 3), "/api/tell": ("tell", 4),
                 "/api/void": ("void", 5), "/api/making": ("making", 5), "/api/hook-ack": ("hook-ack", 4), "/api/autorun/stop": ("autorun", 3), "/api/autorun/answers": ("autorun answers", 4),
                 "/api/run": ("run", 3), "/api/skill": ("skill", 1), "/api/setup": ("setup", 2), "/api/integrity": ("integrity", 4), "/api/report/save": ("report", 1), "/api/subagents": ("subagents", 2), "/api/storage": ("setup", 2)}
CLASS_OF_DRAFT = {"add": 1, "edit": 2, "use": 2, "delete": 5}
CLASS_OF_FILEOP = {"write": 1, "file": 1, "folder": 1, "rename": 2, "delete": 5}


def describe(path: str, data: Dict[str, Any]) -> Tuple[str, int]:
    """The page's name of the act a call is and its class (1 to 6). A path this table does not know is class 3 under the last word of the path: drawn as a state change, never as a confirmed thing."""
    if path == "/api/act":
        found = CLASS_OF_ACT.get(str(data.get("action", "")))
        if found:
            return found
        return str(data.get("action", "")) or "act", 3
    if path == "/api/draft":
        return "draft", CLASS_OF_DRAFT.get(str(data.get("op", "add")), 2)
    if path == "/api/fileop":
        return "file", CLASS_OF_FILEOP.get(str(data.get("op", "")), 2)
    return CLASS_OF_PATH.get(path) or (path.rsplit("/", 1)[-1] or "act", 3)

# 1.9.2 (N5): the decisions that are held before they are worked out (the table of N5-ARCH, "Which actions hold"). Reply, steer and queue have their own way back (Withdraw, Take back); a rename or a setting comes back with the control; Withdraw and
# "Void them and close" keep their confirm dialogs and are never held. `task allow` is "Open to the agent"; `send` of kind `go` is "Send to agent / Go on"; `tell` is "Tell the agent".
HOLD_ACTS = ("accept", "confirm-req", "approve-plan", "approve-promote", "recover", "review waive", "approve-action", "dismiss action")  # the `action` of `/api/act`
HOLD_PATHS = ("/api/batch", "/api/confirm", "/api/answer", "/api/close", "/api/archive", "/api/tell", "/api/autorun/answers")
HOLD_SEND_KINDS = ("go",)  # the `kind` of `/api/send` that is held: the others are messages (Withdraw)
HOLD_KEY = "decision_hold_seconds"  # `board.decision_hold_seconds` in task.json
HOLD_DEFAULT = 5
HOLD_MAX = 60


def hold_policy(root: Any) -> int:
    """`board.decision_hold_seconds`: the most seconds a decision is held, and the default (a whole number 0 to HOLD_MAX; 0 = no decision is held; anything else is the default)."""
    value = config.whole((config.policy_or_empty(root, "task").get("board") or {}).get(HOLD_KEY), HOLD_DEFAULT)
    return value if 0 <= value <= HOLD_MAX else HOLD_DEFAULT


def holdable(path: str, data: Dict[str, Any]) -> bool:
    """Is this call a decision that is held when the page asks for it?"""
    if path == "/api/act":
        return str(data.get("action", "")) in HOLD_ACTS and str(data.get("step", "act")) == "act"
    if path == "/api/send":
        return str(data.get("kind", "")) in HOLD_SEND_KINDS and str(data.get("step", "act")) == "act"
    if path == "/api/super/send":
        return data.get("relay") is True  # the Send of a relay card of the Super view (words the person asked the super agent to pass on): the other sends of that path are not held
    return path in HOLD_PATHS and str(data.get("step", "act")) == "act"


def hold_seconds(root: Any, path: str, data: Dict[str, Any]) -> float:
    """How long the board holds this call: 0 when it is not held. The page's `hold` is `true` (the policy's seconds) or a number of seconds (at most the policy's); missing, false, 0, or anything else: not held (a page that does not ask, a call of the
    super agent, a test: the call is worked out at once as before)."""
    wanted = data.get("hold")
    if not holdable(path, data) or wanted is None or wanted is False:
        return 0.0
    limit = float(hold_policy(root))
    if wanted is True:
        return limit
    if isinstance(wanted, (int, float)) and not isinstance(wanted, bool) and wanted == wanted and wanted > 0:
        return min(float(wanted), limit)
    return 0.0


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
        self.pressed: Optional[Callable[[str, str, Dict[str, Any], str], Any]] = None  # step 21: `pressed(cid, path, data, state)` is told when a call a page made ends (the journal of the super agent keeps "you pressed this"); a helper: it never raises into the call
        self.ended: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()  # cid -> how it ended (`state`, HTTP `status`, `body`): what `Board.press` waits for; bounded like `seen`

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

    def start(self, cid: str, data: Dict[str, Any], work: Callable[[], Tuple[int, Dict[str, Any], List[str], bool]], raw: bool = False, path: str = "", by: str = "page") -> bool:
        """Take the call: True when it is answered "accepted" (worked out now, or it was before); False when the caller must work it out itself. `by`: "page" (a press in a page) or "super" (the super agent's own
        server-side call: the `cid` is one no page holds, and every page draws the intent from the `accepted` event alone)."""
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
            told = threading.Event()  # the thread waits for it: "accepted" is announced only once the thread is really running, and always before the outcome in the numbering
            threading.Thread(target=self._run, args=(cid, (str(data.get("task") or "")[:200] if isinstance(data.get("task"), str) and data.get("task") else "path:" + path), work, raw, since, told, by, path, data), name="board-act", daemon=True).start()
        except Exception:  # noqa: BLE001 - no thread to be had: the caller works it out itself
            with self.lock:
                self.running -= 1
                self.seen.pop(cid, None)
            meter.add("acts.fallback")
            return False
        try:
            self.accepted(cid, path, data, by)
        finally:
            told.set()
        return True

    def accepted(self, cid: str, path: str, data: Dict[str, Any], by: str = "page") -> None:
        """Tell every page, as one numbered `acts` event, that the call is taken and what it is (memory only: no file is read)."""
        self.tell("accepted", cid, path, data, by)

    def tell(self, state: str, cid: str, path: str, data: Dict[str, Any], by: str = "page", **more: Any) -> None:
        """One numbered `acts` event about a call: the page's name of the act, its class, its task(s), and what the state adds (`due` and `left` of a `held` one; `queue_of` of a `cancelled` one behind another)."""
        hub = getattr(self.board, "hub", None)
        if hub is None:
            return
        action, cls = describe(path, data)
        task = str(data.get("task") or "")[:200] if isinstance(data.get("task"), str) else ""
        tasks = [str(one)[:200] for one in data.get("tasks", [])[:50] if isinstance(one, str)] if isinstance(data.get("tasks"), list) else []
        line: Dict[str, Any] = {"state": state, "cid": cid, "task": task, "action": action, "class": cls, "by": "super" if by == "super" else "page"}
        if tasks:
            line["tasks"] = tasks
        line.update(more)
        try:
            hub.announce(line)
        except Exception:  # noqa: BLE001 - the page's own press already drew the intent; the outcome still comes
            pass

    def hold_for(self, path: str, data: Dict[str, Any]) -> float:
        """Seconds the call is held (see `hold_seconds`); 0 with no hub (no `cid` is taken then either)."""
        if not self.on or getattr(self.board, "hub", None) is None:
            return 0.0
        return hold_seconds(getattr(self.board, "root", None), path, data)

    def state_of(self, cid: str) -> str:
        """How this layer knows a call: `running`, how it ended (`done`, `failed`, `not-applied`), or "" when it never saw the `cid`."""
        with self.lock:
            found = self.ended.get(cid)
            if found is not None:
                return str(found.get("state") or "done")
            return "running" if cid in self.seen else ""

    # ---- the work
    def _gate(self, name: str) -> threading.Lock:
        with self.lock:
            return self.locks.setdefault(name, threading.Lock())

    def _run(self, cid: str, key: str, work: Callable[[], Tuple[int, Dict[str, Any], List[str], bool]], raw: bool = False, since: float = 0.0, told: Optional[threading.Event] = None, by: str = "page", path: str = "", data: Optional[Dict[str, Any]] = None) -> None:
        if told is not None:
            told.wait(5.0)  # never longer: a missing "accepted" must not hold the work
        names: List[str] = []
        line: Dict[str, Any]
        status, body = 0, {}  # what the work answered (0: it raised)
        try:
            with self._gate(key):
                common.state_refusal_clear()  # `work` runs on this thread: a refusal that says the state had already changed leaves its mark here (common.StateRefused)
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
            elif status == 409 and common.state_refusal_taken(str(body.get("error") or "") if isinstance(body, dict) else ""):  # the rule refused because the state had already changed: not an error, the page says so in a neutral line
                line = {"state": "not-applied", "why": _clip(body.get("error") if isinstance(body, dict) else ""), "status": status}
                if isinstance(body, dict) and body.get("fallback"):
                    line["fallback"] = body["fallback"]  # the words a send that did not apply gives back, as for a failure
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
            meter.add("acts." + {"done": "done", "not-applied": "notapplied"}.get(str(line.get("state")), "failed"), max(0.0, time.monotonic() - since))  # from accepted to outcome (the thread's wait for its task's gate is in it)
        hub = getattr(self.board, "hub", None)
        if hub is not None:
            try:
                hub.announce(dict(line, cid=cid))
            except Exception:  # noqa: BLE001 - the page's own timeout tells it that no word came
                pass
        if by == "page" and callable(self.pressed):
            try:
                self.pressed(cid, path, data or {}, str(line.get("state") or ""))
            except Exception:  # noqa: BLE001 - the journal of the super agent is a helper
                pass
        with self.lock:  # after the event, so a caller that sees the outcome here finds the event told
            self.ended[cid] = {"state": line.get("state"), "status": status, "body": body if isinstance(body, dict) else {}, "why": line.get("why", "")}
            while len(self.ended) > SEEN_MAX:
                self.ended.popitem(last=False)

    def outcome(self, cid: str) -> Optional[Dict[str, Any]]:
        """How the call `cid` ended (`{state, status, body, why}`), or None while it runs or when it is not known."""
        with self.lock:
            return self.ended.get(cid)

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
