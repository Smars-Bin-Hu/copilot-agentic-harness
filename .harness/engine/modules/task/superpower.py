"""Super is closed until the person opens it (1.10): the switch that binds its two chats and lets them go.

A board that starts has Super closed: no chat of it is subscribed, no turn of it is sent (no answer, no advice, no stop summary, no standby, no daily tidy), so it holds no session
of the agent host and no extension process. What waits for the person is still collected (that is the board's own work, no model).

  open()    the person opens Super: the agent is waited for, the model is named, the chat of today is bound again (subscribed; a day with none gets its chat with the first words),
            the standby is bound again or made and warmed. Then `on`.
  close()   the person closes Super: an answer that is being written is stopped, both chats are unbound (the link unsubscribes them, the host then lets the sessions and their
            extension processes go, as it does for a task's chat that rests), and the board waits until the link holds neither. Then `off`. The chats stay on file: the next
            open binds the same two.
  view()    what the page draws: `{state: off | opening | on | closing, steps: [{key, state: todo | doing | done | skip | failed, note}], percent, why, model}`.

One change at a time, on its own thread; `open` while opening and `close` while closing answer the view as it is. Never raises: a step that fails is said in its `note`,
and only an agent that never comes leaves Super closed (`why: asleep`).
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, List, Optional

from core import pace

from . import superspare

OFF, OPENING, ON, CLOSING = "off", "opening", "on", "closing"
OPEN_STEPS = ("agent", "model", "chat", "spare")
CLOSE_STEPS = ("turn", "unbind", "release")
AGENT_WAIT = 90.0  # seconds the agent may take to be ready (a board that just started signs in first)
BIND_WAIT = 30.0  # seconds a chat that is bound again may take to be read
WARM_WAIT = 20.0  # seconds the open waits for the standby's warm-up turn; a slower one (or one the model refuses: no quota) goes on behind an open Super, as it did before the switch
STOP_WAIT = 15.0  # seconds a stopped answer may take to end
RELEASE_WAIT = 20.0  # seconds the link may take to let both chats go
POLL = 0.25


class Power:
    def __init__(self, brain: Any, opened: bool = False, sleep: Optional[Callable[[float], None]] = None, threaded: bool = True) -> None:
        self.brain = brain
        self.lock = threading.Lock()
        self.state = ON if opened else OFF
        self.steps: List[Dict[str, str]] = []
        self.why = ""
        self.model = ""
        self.sleep = sleep or time.sleep
        self.threaded = threaded
        self.thread: Optional[threading.Thread] = None

    # -- what others ask --

    def is_on(self) -> bool:
        return self.state == ON

    def binds(self) -> bool:
        """May the brain keep its chat subscribed now? While Super opens and while it is open."""
        return self.state in (ON, OPENING)

    def view(self) -> Dict[str, Any]:
        with self.lock:
            steps = [dict(item) for item in self.steps]
            done = sum(1 for item in steps if item["state"] in ("done", "skip", "failed"))
            half = sum(1 for item in steps if item["state"] == "doing")
            percent = 100 if self.state == ON and not steps else int(round(100.0 * (done + 0.5 * half) / len(steps))) if steps else 0
            return {"state": self.state, "steps": steps, "percent": min(100, percent), "why": self.why, "model": self.model}

    def open(self) -> Dict[str, Any]:
        with self.lock:
            go = self.state == OFF
            if go:
                self.state, self.why = OPENING, ""
                self.steps = [{"key": key, "state": "todo", "note": ""} for key in OPEN_STEPS]
        if go:
            self._start(self._open)
        return self.view()

    def close(self) -> Dict[str, Any]:
        with self.lock:
            go = self.state == ON
            if go:
                self.state, self.why = CLOSING, ""
                self.steps = [{"key": key, "state": "todo", "note": ""} for key in CLOSE_STEPS]
        if go:
            self._start(self._close)
        return self.view()

    # -- the work --

    def _start(self, work: Callable[[], None]) -> None:
        def run() -> None:
            try:
                work()
            except Exception:  # noqa: BLE001 - the switch never stays between two states
                with self.lock:
                    self.state, self.why = OFF, "error"
                    for item in self.steps:
                        if item["state"] in ("todo", "doing"):
                            item["state"] = "failed"
                self._unbind()
        if not self.threaded:  # the tests: the change is done before the call returns
            run()
            return
        self.thread = threading.Thread(target=run, name="super-power", daemon=True)
        self.thread.start()

    def _mark(self, key: str, state: str, note: str = "") -> None:
        with self.lock:
            for item in self.steps:
                if item["key"] == key:
                    item["state"] = state
                    if note or state == "doing":
                        item["note"] = note

    def _wait(self, done: Callable[[], bool], limit: float) -> bool:
        end = time.monotonic() + limit
        while True:
            try:
                if done():
                    return True
            except Exception:  # noqa: BLE001 - a look that fails is looked at again
                pass
            if time.monotonic() >= end:
                return False
            self.sleep(POLL)

    def _ready(self) -> bool:
        return bool(self.brain.link.status().get("ready"))

    def _open(self) -> None:
        brain = self.brain
        self._mark("agent", "doing")
        if not self._wait(self._ready, pace.scaled(AGENT_WAIT)):
            self._mark("agent", "failed")
            for key in OPEN_STEPS[1:]:
                self._mark(key, "skip")
            with self.lock:
                self.state, self.why = OFF, "asleep"
            return
        self._mark("agent", "done")
        self._mark("model", "doing")
        name = ""
        try:
            name = brain.model_name()
        except Exception:  # noqa: BLE001 - the name is a help
            name = ""
        with self.lock:
            self.model = name
        self._mark("model", "done", name)
        self._mark("chat", "doing")
        with brain.lock:
            rec = brain.load()
        if rec.get("chat"):
            brain.link.super_watch(rec["session"], rec["chat"])
            brain.watched = rec["chat"]
            read = self._wait(lambda: isinstance((brain.link.super_view() or {}).get("state"), dict), pace.scaled(BIND_WAIT))
            self._mark("chat", "done", "bound" if read else "late")
        else:
            self._mark("chat", "skip", "first")
        self._mark("spare", "doing")
        self._mark("spare", *self._spare(rec))
        with self.lock:
            self.state = ON
        brain.wake.set()

    def _spare(self, rec: Dict[str, Any]) -> tuple:
        """Bind the standby on file again, or make and warm one. `(state, note)` of the step."""
        brain = self.brain
        look = getattr(brain.link, "super_spare_view", None)
        if not callable(look):
            return ("skip", "none")
        kept = superspare.load(brain.root)
        if kept is not None and kept["chat"] == rec.get("chat"):
            superspare.save(brain.root, None)
            kept = None
        if kept is not None:
            brain.link.super_spare_watch(kept["session"], kept["chat"])
            if self._wait(lambda: isinstance((look() or {}).get("state"), dict), pace.scaled(BIND_WAIT)):
                return ("done", "bound")
            superspare.save(brain.root, None)  # the host does not give it any more: a new one is made
        try:
            from . import superbrain
            with brain.lock:
                over = brain.spent(rec) >= superbrain.limit_of(brain.root) + brain.extra_of(rec)
            if over:
                return ("skip", "limit")
            if brain.spare_making:
                return ("done", "made")
            brain.spare_making = True
            superspare.make(brain, brain.plan_of(rec))  # it clears `spare_making` itself, and never raises
        except Exception:  # noqa: BLE001 - Super works without a standby
            brain.spare_making = False
            return ("failed", "none")
        if superspare.load(brain.root) is None:
            return ("failed", "none")
        warm = self._wait(lambda: superspare.take(brain, str(rec.get("chat") or "")) is not None, WARM_WAIT)
        return ("done", "made" if warm else "warming")

    def _unbind(self) -> List[str]:
        brain = self.brain
        brain.watched = ""
        try:
            let_go = getattr(brain.link, "super_let_go", None)
            if callable(let_go):
                return [str(chat) for chat in let_go()]
            brain.link.super_watch("", "")
            if callable(getattr(brain.link, "super_spare_watch", None)):
                brain.link.super_spare_watch("", "")
        except Exception:  # noqa: BLE001 - a link that is down holds nothing
            pass
        return []

    def _close(self) -> None:
        brain = self.brain
        self._mark("turn", "doing")
        with brain.lock:
            rec = brain.load()
            runs = brain.running(rec)
        if runs:
            try:
                brain.halt(False)  # as the person's Stop: the answer ends, what it wrote stays
            except Exception:  # noqa: BLE001 - no turn to stop, or the link is down: the unbind goes on
                pass

            def ended() -> bool:
                with brain.lock:
                    now = brain.load()
                    if brain.sync(now):
                        brain.save(now)
                    return not brain.running(now)
            self._mark("turn", "done", "stopped" if self._wait(ended, STOP_WAIT) else "late")
        else:
            self._mark("turn", "skip", "idle")
        self._mark("unbind", "doing")
        chats = self._unbind()
        self._mark("unbind", "done", str(len(chats)) if chats else "")
        self._mark("release", "doing")
        holds = getattr(brain.link, "holds", None)
        gone = self._wait(lambda: not any(holds(chat) for chat in chats), RELEASE_WAIT) if callable(holds) and chats else True
        self._mark("release", "done", "gone" if gone else "late")
        with self.lock:
            self.state = OFF
