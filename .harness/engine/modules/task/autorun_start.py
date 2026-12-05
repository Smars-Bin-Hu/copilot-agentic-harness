"""autorun, the Start order of the board (1.8, step 9; design §9). After `autorun.turn_on` the board does, on the link thread and with no sleep:

  config   (nothing to set: the chat is not put on Allow all, the harness extension judges its calls) only decides the next stage
  compact  the chat has history and the line says it is worth it (1.9.6): send `/compact`, and follow its turn until it ends (no clock: a message queued behind it makes the chat busy the moment it ends)
  send     send `/harness-autorun` with `message.model` = the scheduler model the person chose (a changed agent file is not read by a chat that exists, so the chat is the task's own, as it is)
  verify   the first turn's `usage.model` is the chosen one; if not, the warning `model-not-switched` goes on the run card and the run goes on

A chat that is busy when the order wants to send (the person's message runs) is waited for with no limit; the run card says "waiting for the chat to be free" (`waiting-chat` in the warnings) until it is free.
`step` looks at the chat once and does the next thing that can be done now; the thread calls it about once a second (`vslink._starts`). The order lives in the memory of the thread: after a restart of the board a run
that is on is woken by the relay (`autorun_relay`), which sends the fixed relay text with the model of the chat. While the order is before `verify`, the relay leaves the task alone.
`do(kind, text, model, plan)` sends one job to the chat on the thread (`config` or `relay`) and returns None, or the error.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from core import tasks
from core.paths import utc_now

from . import autorun, autorun_relay, chatctx, task as task_ops

START_TEXT = "/harness-autorun"
COMPACT_TEXT = autorun_relay.COMPACT_TEXT
COMPACT_SETTLE = autorun_relay.COMPACT_SETTLE
WAITING = "waiting-chat"  # the run card's line while the order waits for a busy chat
VERIFY_WAIT = 3600  # seconds the first turn may take to show which model ran it
BEFORE_VERIFY = ("config", "compact", "send")
GATE_RETRY = 20  # seconds the order waits before it tries to send again after the board refused (no gate: the host's setting or the extension's files)

Do = Callable[[str, str, Optional[Dict[str, Any]], Optional[Dict[str, Any]]], Optional[BaseException]]


def new_order(model: Dict[str, Any], now: datetime) -> Dict[str, Any]:
    """`model`: the `message.model` of the scheduler."""
    return {"stage": "config", "model": model, "at": utc_now(), "stage_at": now.isoformat(), "sent": "", "busy": False}


turn_of = autorun_relay.turn_of


def usage_model(turn: Optional[Dict[str, Any]]) -> str:
    usage = (turn or {}).get("usage")
    return str(usage.get("model") or "") if isinstance(usage, dict) else ""


def same_model(wanted: str, seen: str) -> bool:
    """The host names a model by its id; a version tag may follow it (`claude-haiku-5.5-20261101`)."""
    one, two = wanted.lower().strip(), seen.lower().strip()
    return bool(one) and bool(two) and (one == two or two.startswith(one) or one.startswith(two))


def warn(root: Path, task: str, code: str, **fields: Any) -> None:
    """The run card shows the warnings of `run.warnings` (strings); `run.start` keeps the words behind them."""
    with task_ops.locked(root, task) as data:
        run = autorun.state_of(data)
        if run.get("state") != "on" and code != "start-failed":
            return
        found: List[str] = [str(item) for item in run.get("warnings") or []]
        if code not in found:
            found.append(code)
        run["warnings"] = found
        run["start"] = {**(run.get("start") if isinstance(run.get("start"), dict) else {}), **fields}
        data["autorun"] = run


def waiting(root: Path, task: str, order: Dict[str, Any], on: bool, force: bool = False) -> None:
    """The run card says the order waits for the chat while `on` (one line, `waiting-chat`), and does not when it does not. Written when it changes."""
    if bool(order.get("waiting")) == on and not force:
        return
    order["waiting"] = on
    with task_ops.locked(root, task) as data:
        run = autorun.state_of(data)
        if run.get("state") != "on":
            return
        found: List[str] = [str(item) for item in run.get("warnings") or [] if str(item) != WAITING]
        run["warnings"] = found + [WAITING] if on else found
        data["autorun"] = run


def gate_wait(root: Path, task: str, order: Dict[str, Any], now: datetime, on: bool) -> None:
    """1.9.6 (Q4): the board refused to send because no chat can be guarded now (the host's setting or the extension's files): the run is not ended and nothing is sent; the card says it waits for the gate and the order tries
    again after `GATE_RETRY` seconds. `on` false: a send went, the line goes."""
    order["gate_next"] = (now + timedelta(seconds=GATE_RETRY)).isoformat() if on else ""
    if bool(order.get("gating")) == on:
        return
    order["gating"] = on
    with task_ops.locked(root, task) as data:
        run = autorun.state_of(data)
        if run.get("state") != "on":
            return
        autorun_relay.warn_set(run, "waiting-gate", on)
        data["autorun"] = run


def compacted(root: Path, task: str, worked: bool) -> None:
    """1.9.6: the compaction of the Start order ended: worked or not, in the run (a second try, if the line still says so, is the relay's, at the next idle moment)."""
    with task_ops.locked(root, task) as data:
        run = autorun.state_of(data)
        if run.get("state") == "on":
            autorun_relay.compact_note(run, worked)
            data["autorun"] = run


def fail(root: Path, task: str, why: str) -> str:
    """The order cannot be done: the run ends (`error`) with the reason in its words, so nobody waits for an agent that was never woken."""
    with task_ops.locked(root, task) as data:
        if autorun.is_on(data):
            run = autorun.state_of(data)
            run["warnings"] = [item for item in run.get("warnings") or [] if str(item) != WAITING]
            data["autorun"] = run
            autorun.stop_in(data, "error", why)
    return "failed"


def seconds_since(text: str, now: datetime) -> float:
    return autorun_relay.age(text, now)


def step(root: Path, task: str, order: Dict[str, Any], state: Dict[str, Any], status: str, do: Do, now: Optional[datetime] = None, place: Optional[Callable[[], Dict[str, Any]]] = None,
         move: Optional[Callable[[str], Any]] = None) -> str:
    """One look at the chat for the order of `task`. Changes `order`. Returns what happened: `off` (the run is not on any more: the order is over), `done` (over), `failed`, or the stage it is in."""
    now = now or datetime.now(timezone.utc)
    seen = tasks.read(root, task)
    if seen is None or not autorun.is_on(seen):
        order["stage"] = "over"
        return "off"
    stage = order["stage"]
    if order.get("gate_next") and seconds_since(order["gate_next"], now) < 0:
        return "wait-gate"
    waited = seconds_since(order["stage_at"], now)
    if stage == "config":
        # 1.9.6 (Q1, Q7): the chat is compacted only when the routing line says it is worth it (warm and over the line); a cold chat with a long message part and a fresh hand-over goes to a new chat; any other chat,
        # small or cold, is left as it is. Not known (no place): not compacted.
        decided: Dict[str, Any] = {}
        if place is not None and state.get("turns"):
            try:
                decided = place() or {}
            except Exception:  # noqa: BLE001 - a helper: not known, not compacted
                decided = {}
        if decided.get("chat") == "new" and move is not None and move("cold") is None:
            order["stage"] = "over"  # the new chat has its own order (`vslink._move_chat`)
            return autorun_relay.record_move(root, task, None, now, "cold")
        order.update(stage="compact" if decided.get("chat") == "compact" else "send", stage_at=now.isoformat())
        return "config"
    if stage == "compact":
        if not order["sent"]:
            if status not in ("idle", "error"):
                waiting(root, task, order, True)
                return "wait"  # no limit: the person's message runs, or a queued one; the order goes on when the chat is free
            waiting(root, task, order, False)
            before, size = autorun_relay.turn_ids(state), chatctx.size_of(state)
            error = do("relay", COMPACT_TEXT, None, None)
            if getattr(error, "why", "") == "unguarded":
                gate_wait(root, task, order, now, True)
                return "wait-gate"
            if error is None:
                gate_wait(root, task, order, now, False)
                order.update(sent=now.isoformat(), busy=False, stage_at=now.isoformat(), compact_before=before, compact_size=size)
            elif not hasattr(error, "why"):
                order["stage"] = "over"
                return fail(root, task, str(error)[:200])
            return "compact"
        seen = autorun_relay.compaction_seen(state, order.get("compact_before"), order.get("compact_size"))  # 1.9.6: by the turn of the `/compact`, not by a clock
        if seen == "running":
            order["busy"] = True
            return "compacting"
        if seen == "unseen":  # the turn is not held (yet, or it came and went between two looks): the status is all there is; no clock ends the wait of a busy chat
            if status == "busy":
                order["busy"] = True
                return "compacting"
            if not (status in ("idle", "error") and (order["busy"] or seconds_since(order["sent"], now) >= COMPACT_SETTLE)):
                return "compacting"
        if seen in ("ok", "failed"):
            compacted(root, task, seen == "ok")
        order.update(stage="send", stage_at=now.isoformat())
        return "compacted"
    if stage == "send":
        if status not in ("idle", "error"):
            waiting(root, task, order, True)
            return "wait"  # no limit (1.9.6): after the compaction the host runs what was queued behind it; the order goes on when that is over
        waiting(root, task, order, False)
        before = [str(turn.get("id") or "") for turn in state.get("turns") or [] if isinstance(turn, dict)]
        error = do("relay", START_TEXT, order["model"], None)
        if getattr(error, "why", "") == "unguarded":
            gate_wait(root, task, order, now, True)
            return "wait-gate"
        if error is None:
            gate_wait(root, task, order, now, False)
            waiting(root, task, order, False, force=True)  # the order leaves the stages that wait for the chat: the line goes whatever the order remembers (lab, 2026-12-05: it stayed once)
            order.update(stage="verify", stage_at=now.isoformat(), sent=now.isoformat(), before=before)
            return "sent"
        if not hasattr(error, "why"):
            order["stage"] = "over"
            return fail(root, task, str(error)[:200])
        return "wait"
    turn = turn_of(state, START_TEXT, order.get("before") or ()) if stage == "verify" else None
    seen_model = usage_model(turn)
    if seen_model:
        wanted = str((order["model"] or {}).get("id") or "")
        if wanted and wanted != "auto" and not same_model(wanted, seen_model):  # no model asked (the routing picks): nothing to compare
            warn(root, task, "model-not-switched", model_wanted=wanted, model_seen=seen_model)
        order["stage"] = "over"
        return "done"
    if waited > VERIFY_WAIT:
        order["stage"] = "over"
        return "done"
    return "verify"
