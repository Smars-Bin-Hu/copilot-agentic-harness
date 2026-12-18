"""autorun, the third layer and the pit stop (1.8, steps 7 and 8): the board wakes the agent, and ends a turn to compact the chat.

The board's link thread (`vslink`) calls `step` for every bound task whose autorun is on, about once a second. `step` reads the facts of the chat (`facts_of`), decides from them
(`decide`, which only changes the run state in `data`), and returns what the thread is to send. Nothing here sleeps: a wait is a time written in the run state (`relay.next_at`, `pit.at`).

  chat busy                     nothing; but past `compact_percent` the pit stop starts: `run.pit = {why: "compact", at}` (the next worker call is refused, the Stop hook lets the turn end)
  chat waits for the person     nothing
  idle, last turn cancelled     a person pressed stop: the run ends (`person`); no relay
  idle, pit set                 send `/compact` (when no message is queued: those go first), follow its turn (no clock: 1.9.6), then `pits + 1` and relay as below. A compaction that did not work (`chatctx.compaction_ok`) is
                                tried again at the next idle moment, twice in all (`COMPACT_TRIES`); then one line on the run card and no more tries, the run goes on
  idle, nothing can move, a question open   the run goes to `questions` (`autorun.to_questions`): no relay, the board does not wake the agent until the answers are in (`autorun.answer`)
  idle, last turn complete      after `relay.grace_seconds`, send the fixed relay text with the model of the chat (`message.model`); it counts in `steps` and `relay.count`
  idle, last turn in error      wait `relay.backoff[n]` seconds, send again; `relay.max_errors` errors in a row end the run (`error`, with the host's words). Progress or a complete turn resets the count

A `pit` not yet sent that is older than 10 minutes is cleared. Before anything is sent, the stop facts are checked again (`autorun.stop_reason`, and "nothing left to do"): a run that should end is ended instead.
The text sent is fixed (`autorun.relay.text`), never read from a file.
"""

from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from core import ahp, config, messages, tasks
from core.paths import utc_now

from . import autorun, chatctx, task as task_ops, taskreview, tasksub

PIT_MAX = 600  # seconds a pit may stay set before its `/compact` was sent
GATE_STOPS = ("nostart", "lost", "unjudged")  # the guard (`vslink._guard_act`) stopped the turn because the harness extension of the chat does not judge its calls: the gate of this chat is down
GATE_MOVES = 1  # times the board moves the task to a new chat for a gate that is down; then it waits
GATE_BACKOFF = (60, 120, 240, 600)  # seconds between two tries while no chat has a gate
COMPACT_TRIES = 2  # 1.9.6: a compaction that did not work is tried again once, then the run card says so and the run goes on
COMPACT_SETTLE = 10  # seconds after `/compact` was sent in which an idle chat is not yet taken for "compacted" unless it was seen busy
COMPACT_TEXT = chatctx.COMPACT_TEXT  # as chatsend.COMPACT_TEXT: the one control mark the board sends
RESULTS = {"complete": "complete", "cancelled": "cancelled", "error": "error"}


def parse(text: Any) -> Optional[datetime]:
    try:
        found = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    return found if found.tzinfo else found.replace(tzinfo=timezone.utc)


def age(text: Any, now: datetime) -> float:
    """Seconds since `text` (an ISO time); a time that cannot be read is very old."""
    found = parse(text)
    return (now - found).total_seconds() if found else float("inf")


def found_turn(state: Dict[str, Any]) -> str:
    turn = last_turn(state)
    return str((turn or {}).get("id") or "")


def last_turn(state: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    turns = [turn for turn in state.get("turns") or [] if isinstance(turn, dict)]
    return turns[-1] if turns else None


def turn_of(state: Dict[str, Any], text: str, skip: Any = ()) -> Optional[Dict[str, Any]]:
    """The newest turn (running or ended) whose message is `text`, and whose id is not in `skip` (the turns the chat had before the message was sent)."""
    turns = [turn for turn in state.get("turns") or [] if isinstance(turn, dict)]
    active = state.get("activeTurn")
    if isinstance(active, dict):
        turns.append(active)
    for turn in reversed(turns):
        message = turn.get("message") if isinstance(turn.get("message"), dict) else {}
        if str(message.get("text") or "").strip() == text and str(turn.get("id") or "") not in skip:
            return turn
    return None


def turn_ids(state: Dict[str, Any]) -> List[str]:
    """The ids of the turns the chat holds (the ended ones and the one that runs): what a message sent now is told apart from."""
    turns = [turn for turn in state.get("turns") or [] if isinstance(turn, dict)]
    if isinstance(state.get("activeTurn"), dict):
        turns.append(state["activeTurn"])
    return [str(turn.get("id") or "") for turn in turns]


def compaction_seen(state: Dict[str, Any], before: Any, size: Any) -> str:
    """Where the `/compact` the board sent stands, from the chat's turns (never a clock): `running`, `ok`, `failed`, or `unseen` (no turn of it is held, not yet or not any more)."""
    turn = turn_of(state, COMPACT_TEXT, before or ())
    if turn is None:
        return "unseen"
    active = state.get("activeTurn")
    if isinstance(active, dict) and active.get("id") == turn.get("id"):
        return "running"
    return "ok" if chatctx.compaction_ok(turn, size) else "failed"


def compact_note(run: Dict[str, Any], worked: bool) -> bool:
    """1.9.6: write the outcome of one compaction in the run. Worked: the count of failures starts again. Did not: one more failure; at `COMPACT_TRIES` the run card says so (`compact-failed`) and the board tries no more
    (`compact_given_up`). Returns whether the board may still try."""
    tries = run.get("compact_try") if isinstance(run.get("compact_try"), dict) else {}
    failed = 0 if worked else int(tries.get("failed", 0)) + 1
    run["compact_try"] = {"failed": failed}
    if failed >= COMPACT_TRIES:
        found = [str(item) for item in run.get("warnings") or []]
        if "compact-failed" not in found:
            found.append("compact-failed")
        run["warnings"] = found
    return failed < COMPACT_TRIES


def compact_open(run: Dict[str, Any]) -> bool:
    """May the board still ask for a compaction in this run? (Not after `COMPACT_TRIES` that did not work.)"""
    tries = run.get("compact_try") if isinstance(run.get("compact_try"), dict) else {}
    return int(tries.get("failed", 0)) < COMPACT_TRIES


def warn_set(run: Dict[str, Any], code: str, on: bool) -> None:
    """The run card's lines (`warnings`, drawn as `desk.autorun.warn.<code>`): add or take away one."""
    found = [str(item) for item in run.get("warnings") or [] if str(item) != code]
    run["warnings"] = found + [code] if on else found


def gate_down(guard: Any) -> bool:
    return isinstance(guard, dict) and str(guard.get("state") or "") in GATE_STOPS


def gate_noted(data: Dict[str, Any], turn: str) -> str:
    """1.9.6 (review round 1): why the guard stopped `turn`, from the line it wrote on the task (`vslink._guard_note`, facts `guard` and `turn`), or "". The guard's own record is in the board's memory only: after a
    board restart this line is what tells a gate stop from a person's Stop."""
    if not turn:
        return ""
    for event in reversed(data.get("events") or []):
        facts = event.get("facts") if isinstance(event, dict) and isinstance(event.get("facts"), dict) else {}
        if str(facts.get("turn") or "") == turn and str(facts.get("guard") or "") in GATE_STOPS:
            return str(facts["guard"])
    return ""


def error_text(turn: Optional[Dict[str, Any]]) -> str:
    """The words of the host for the error that ended the turn: the message of its last `error` part."""
    for part in reversed((turn or {}).get("responseParts") or []):
        if isinstance(part, dict) and part.get("kind") == "error":
            return autorun.one_line(str(part.get("message") or part.get("error") or ""), 300)
    return ""


def model_of(state: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The model the chat runs: the `message.model` of its newest message that names one (id and settings), else the model the last turn ran with. None: not known, and then no model is sent."""
    for message in chatctx.messages(state):
        chosen = message.get("model")
        if isinstance(chosen, dict) and chosen.get("id"):
            return copy.deepcopy(chosen)
    found = tasksub.facts(state)["model"]
    return {"id": found} if found else None


def percent_of(state: Dict[str, Any], windows: Dict[str, Dict[str, int]], skip: str = "", head: int = 0) -> Optional[float]:
    """How full the context is (`chatctx.meter`). The turns up to the one named `skip` are not read: after a compaction their usage is the old one. `head` (1.9.6, Q13): the chat's fixed start; the percent is then of the
    MESSAGE part only: (used - head) of (window - head). 0: of the whole window, as before."""
    if skip:
        turns = [turn for turn in state.get("turns") or [] if isinstance(turn, dict)]
        ids = [str(turn.get("id") or "") for turn in turns]
        if skip in ids:
            state = dict(state, turns=turns[ids.index(skip) + 1:])
    found = chatctx.meter(state, windows)
    if not found:
        return None
    if head and found["window"] > head:
        return round(max(0, found["used"] - head) * 100.0 / (found["window"] - head), 1)
    return found["percent"]


def facts_of(state: Dict[str, Any], status: str, windows: Dict[str, Dict[str, int]], skip: str = "", head: int = 0) -> Dict[str, Any]:
    turn = last_turn(state)
    return {
        "status": status, "turn": str((turn or {}).get("id") or ""), "result": RESULTS.get((turn or {}).get("state"), "none"), "started": (turn or {}).get("startedAt"),
        "error": error_text(turn), "model": model_of(state), "percent": percent_of(state, windows, skip, head),
    }


def iso(moment: datetime) -> str:
    return moment.isoformat()


def fresh_relay(run: Dict[str, Any]) -> Dict[str, Any]:
    relay = run.get("relay") if isinstance(run.get("relay"), dict) else {}
    relay.setdefault("count", 0)
    relay.setdefault("next_at", "")
    relay.setdefault("last", "")
    run["relay"] = relay
    return relay


def count_error(root: Path, task: str, data: Dict[str, Any], now: datetime, text: str, turn: str = "") -> str:
    """One more error in a row: the wait before the next try, or the end of the run. Progress since the last error starts the count again."""
    run, limits = autorun.state_of(data), autorun.settings(root)["relay"]
    relay = fresh_relay(run)
    moved = autorun.progress(root, task, data, taskreview.summary(root, task, data))
    if relay.get("moved") is not None and relay["moved"] != moved:
        run["errors"] = 0
    relay["moved"] = moved
    run["errors"] = int(run.get("errors", 0)) + 1
    relay["last"] = "error"
    if turn:
        relay["err_turn"] = turn
    if run["errors"] >= max(1, int(limits["max_errors"])):
        autorun.stop_in(data, "error", text)
        return "error"
    waits = limits["backoff"]
    relay["next_at"] = iso(now + timedelta(seconds=waits[min(run["errors"] - 1, len(waits) - 1)]))
    return "backoff"


def percent_of_run(root: Path, task: str) -> int:
    """At what percent of the window the run compacts the chat. `auto`: the routing's percent (`subpick.percent_of`, worked out when the run started), else the policy's; a number: as it is."""
    made = autorun.config_of(root, task)
    percent = made.get("compact_percent")
    if percent == autorun.AUTO:
        picked = (made.get("picked") or {}).get("compact_percent") if isinstance(made.get("picked"), dict) else None
        return config.whole(picked, 0) if picked else config.whole(autorun.settings(root).get("compact_percent"), 0)
    return config.whole(percent, 0)


def count_idle_round(root: Path, task: str, data: Dict[str, Any], info: Dict[str, Any], turn: str, dry: bool) -> None:
    """The chat is idle after a turn: count it as a round with nothing moved when the facts of `autorun.progress` are the same as at the last round, as the Stop hook does (`autorun.count_round`); `max_stalls` such rounds in a row
    park the step the run is on. This is the count that works when no hook runs (Credits at 0, a hook that fails), and it counts the rounds before a pit stop too. A turn is counted once (`relay.counted_turn`), and not
    when the Stop hook counted it already (`run.stop_counted`). `dry`: a first look at a copy: the count is made, no step is parked (the real look does it)."""
    run = autorun.state_of(data)
    relay = fresh_relay(run)
    if turn and relay.get("counted_turn") == turn:
        return
    relay["counted_turn"] = turn
    if run.pop("stop_counted", False):
        return
    autorun.count_round(root, task, data, info, park=not dry)


def decide(root: Path, task: str, data: Dict[str, Any], state: Dict[str, Any], status: str, windows: Dict[str, Dict[str, int]], now: datetime, dry: bool = False,
           guard: Optional[Dict[str, Any]] = None, head: int = 0) -> Dict[str, Any]:
    """Look at the chat and change the run state in `data` (the caller saves it). Returns `{"did": <what happened>}`, plus `send` (`{kind: relay | compact, text, model, turn}`) when the thread is to send a message.
    `dry`: `data` is a copy that is only compared (`step`): nothing is written to a file. `guard`: what the board's guard says of this chat (`vslink.guard_of`): a turn it stopped because no extension judged the chat is not a person's stop (1.9.6). `head`: the chat's fixed start: the pit's percent is a percent of the message part (1.9.6, Q13)."""
    run = autorun.state_of(data)
    if run.get("state") != "on":
        return {"did": "off"}
    relay = fresh_relay(run)
    pit = run.get("pit") if isinstance(run.get("pit"), dict) else None
    if pit and not pit.get("sent") and age(pit.get("at"), now) > PIT_MAX:
        run["pit"] = pit = None
    if pit and pit.get("sent"):  # 1.9.6: the compaction is followed by its turn, not by a clock: a message queued behind it makes the chat busy the moment it ends
        seen = compaction_seen(state, pit.get("before"), pit.get("size"))
        if seen == "running" or (seen == "unseen" and not (status in ("idle", "error") and age(pit["sent"], now) >= COMPACT_SETTLE)):
            pit["busy"] = True if seen == "running" else pit.get("busy", False)
            return {"did": "compacting"}
        done_turn = turn_of(state, COMPACT_TEXT, pit.get("before") or ()) or {}
        run["pit"], pit = None, None
        relay["counted_turn"] = str(done_turn.get("id") or found_turn(state))  # the compaction is no round of work: the round before it was counted when it was asked for
        if seen == "ok":
            run["pits"] = int(run.get("pits", 0)) + 1
            relay["pit_turn"] = str(done_turn.get("id") or "")  # its usage is from before the compaction
            compact_note(run, True)
        elif seen == "failed":
            compact_note(run, False)  # asked again at the next idle moment (the queue first), twice in all
        # unseen: the turn is not held any more (it came and went between two looks): the chat is given back, nothing is counted
    found = facts_of(state, status, windows, str(relay.get("pit_turn") or ""), head)
    percent_limit = percent_of_run(root, task)
    if status == "busy":
        if relay.get("next_at"):
            relay["next_at"] = ""  # something is running: a wait for a relay is void
        if not pit and percent_limit > 0 and compact_open(run) and found["percent"] is not None and found["percent"] >= percent_limit:
            run["pit"] = {"why": "compact", "at": iso(now)}
            return {"did": "pit"}
        return {"did": "busy"}
    if status == "input":
        return {"did": "input"}
    if status not in ("idle", "error"):
        return {"did": "unsure"}
    result = found["result"]
    started, began = parse(found["started"]), parse(run.get("started_at"))
    if result in ("cancelled", "error") and started and began and started < began:
        result = "complete"  # ended before this run began: not the run's to judge
    if result == "complete" and run.get("gate"):  # a turn ended well after a gate was down: the chat has its gate again
        run["gate"] = None
        warn_set(run, "waiting-gate", False)
    noted = gate_noted(data, found["turn"]) if result == "cancelled" and not gate_down(guard) else ""
    if noted:
        guard = {"state": noted}  # the board restarted after the guard stopped this turn
    if result == "cancelled" and gate_down(guard):
        # 1.9.6 (Q4): the board stopped this turn, not a person: the chat has no gate. The run stays on. First a new chat that has one, with the hand-over (once); when that is not possible or did not help, wait and try again on a timer
        gate = dict(run["gate"]) if isinstance(run.get("gate"), dict) else {}
        due = bool(gate.get("next_at")) and age(gate["next_at"], now) >= 0
        run["pit"] = None
        if gate.get("next_at") and not due:
            return {"did": "gate-wait"}
        if int(gate.get("moves", 0)) < GATE_MOVES:
            gate["moves"] = int(gate.get("moves", 0)) + 1
            run["gate"] = gate
            return {"did": "move", "move": {"why": str(guard.get("state"))}}
        if gate.get("state") == "probed" and gate.get("probed") == found["turn"]:
            result = "complete"  # the wake of this wait goes out (after the usual grace)
        elif gate.get("state") == "waiting" and due:
            gate.update(state="probed", probed=found["turn"])  # the wait is over: one wake on the chat as it is; a turn the guard stops again starts a longer wait
            run["gate"] = gate
            result = "complete"
        else:
            tries = int(gate.get("tries", 0))
            gate.update(state="waiting", tries=tries + 1, next_at=iso(now + timedelta(seconds=GATE_BACKOFF[min(tries, len(GATE_BACKOFF) - 1)])))
            run["gate"] = gate
            warn_set(run, "waiting-gate", True)
            return {"did": "gate-wait"}
    if result in ("cancelled", "error") and chatctx.is_compact(last_turn(state)):
        result = "complete"  # 1.9.6 (Q3, review round 1): a `/compact` that was cancelled or failed is neither a person's Stop nor an error of the run; a failed one is asked again (`compact_note`) and the run goes on
    if result == "cancelled":
        run["pit"] = None
        autorun.stop_in(data, "person")
        return {"did": "person"}
    if result == "error":
        if relay.get("err_turn") != found["turn"] or not found["turn"]:
            return {"did": count_error(root, task, data, now, found["error"], found["turn"])}
    else:
        run["errors"] = 0
        if not pit and not relay.get("next_at"):
            relay["next_at"] = iso(now + timedelta(seconds=int(autorun.settings(root)["relay"]["grace_seconds"])))
            relay["last"] = "idle"
            return {"did": "wait"}
    if not pit and age(relay.get("next_at"), now) < 0:
        return {"did": "wait"}  # grace or backoff has not run out
    info = taskreview.summary(root, task, data)
    why = autorun.stop_reason(root, task, data, info)
    if not why:
        count_idle_round(root, task, data, info, found["turn"], dry)  # a round with nothing moved counts here, hook or none; at `max_stalls` the step is parked (and the run waits when nothing can move)
    if not why and autorun.waiting(root, task, data, info):
        run["pit"] = None
        autorun.to_questions(data)  # no step can move and questions are open: the run waits for the answers, the agent is not woken
        return {"did": "questions"}
    if not why and autorun.ends_blocked(root, task, data, info):
        why = "blocked"  # (autorun fence) only steps that wait for calls the person was not given are left
    if not why and not autorun.next_text(root, task, data, info):
        why = "done"
    if why:
        run["pit"] = None
        autorun.stop_in(data, why)
        return {"did": why}
    if not pit and percent_limit > 0 and compact_open(run) and found["percent"] is not None and found["percent"] >= percent_limit:
        run["pit"] = pit = {"why": "compact", "at": iso(now)}  # compact first, then relay
    if pit:
        if ahp.queued(state):
            return {"did": "queued"}  # 1.9.6: what the person queued goes first; the host starts it, and the compaction is asked for at the next idle moment
        return {"did": "compact", "send": {"kind": "compact", "text": COMPACT_TEXT, "model": None, "turn": found["turn"], "before": turn_ids(state), "size": chatctx.size_of(state)}}
    return {"did": "relay", "send": {"kind": "relay", "text": autorun.relay_text(root, task), "model": found["model"], "turn": found["turn"]}}


def record(root: Path, task: str, action: Dict[str, Any], error: Optional[BaseException], now: datetime) -> str:
    """The thread tried to send. Done: count it. Refused (the chat changed, not idle): nothing, it looks again later. The host said no: an error in a row."""
    with task_ops.locked(root, task) as data:
        run = autorun.state_of(data)
        if run.get("state") != "on":
            return "off"
        relay = fresh_relay(run)
        if error is None:
            if not run.get("gate"):
                warn_set(run, "waiting-gate", False)  # a send went: the board is not waiting for a gate any more (after a probe it waits for the turn's end)
            if action["kind"] == "relay":
                run["steps"] = int(run.get("steps", 0)) + 1
                relay["count"] = int(relay.get("count", 0)) + 1
                relay["next_at"] = ""
                run["relay_wanted"] = ""
                run["in_row"] = 0
                return "relayed"
            pit = run.get("pit") if isinstance(run.get("pit"), dict) else {"why": "compact", "at": iso(now)}
            pit.update(sent=iso(now), busy=False, turn=action.get("turn", ""), before=action.get("before") or [], size=action.get("size"))
            run["pit"] = pit
            return "compacting"
        if hasattr(error, "why"):
            if getattr(error, "why", "") == "unguarded":  # 1.9.6: the board may not send to any chat now (the host's setting or the extension's files): the run stays on and the card says it waits for the gate; the thread tries again after RELAY_HOLD
                warn_set(run, "waiting-gate", True)
            return "refused"
        return count_error(root, task, data, now, str(error))


def record_move(root: Path, task: str, error: Any, now: datetime, why: str = "gate") -> str:
    """The thread tried to move the task to a new chat because the gate of its chat is down (`move`): `error` None: done (one line on the card: `moved-chat`; the new chat gets the Start order). Else the run waits for the gate
    and the move is tried again at the next time of `GATE_BACKOFF`."""
    with task_ops.locked(root, task) as data:
        run = autorun.state_of(data)
        if run.get("state") != "on":
            return "off"
        gate = dict(run["gate"]) if isinstance(run.get("gate"), dict) else {}
        relay = fresh_relay(run)
        if error is None and why == "cold":  # 1.9.6 (Q7): the chat was cold and long, not broken: nothing about the gate changes
            warn_set(run, "moved-cold", True)
            relay["next_at"] = ""
            task_ops.note(data, "autorun-moved", messages.text("autorun.note.moved.cold"))
            return "moved"
        if error is None:
            run["gate"] = {"moves": int(gate.get("moves", 1))}
            warn_set(run, "moved-chat", True)
            warn_set(run, "waiting-gate", False)
            relay["next_at"] = ""
            task_ops.note(data, "autorun-moved", say_moved())
            return "moved"
        tries = int(gate.get("tries", 0))
        gate.update(moves=max(0, int(gate.get("moves", 1)) - 1), state="waiting", tries=tries + 1, next_at=iso(now + timedelta(seconds=GATE_BACKOFF[min(tries, len(GATE_BACKOFF) - 1)])), why=autorun.one_line(str(error), 120))
        run["gate"] = gate
        warn_set(run, "waiting-gate", True)
        return "gate-wait"


def say_moved() -> str:
    return messages.text("autorun.note.moved")


def step(root: Path, task: str, state: Dict[str, Any], status: str, windows: Dict[str, Dict[str, int]], send: Callable[[str, Optional[Dict[str, Any]]], Optional[BaseException]],
         now: Optional[datetime] = None, guard: Optional[Dict[str, Any]] = None, move: Optional[Callable[[str], Any]] = None, head: int = 0,
         place: Optional[Callable[[], Dict[str, Any]]] = None) -> str:
    """One look at a bound chat of a task. `state` is a copy of the chat as the board holds it, `status` its status name, `windows` the context windows of the models (`vslink.limits`), `send(text, model)` sends a message to the chat and returns None, or the error.
    The run state is read fresh; the lock is held to change it, never while the message is sent. Returns what was done (for the tests and the log).
    `guard`: what the board's guard says of this chat (`vslink.guard_of`); `move(why)`: moves the task to a new chat that has a gate (returns None when it is being made, else the reason it cannot): 1.9.6, Q4.
    `head`: the chat's fixed start (the pit's line is on the message part). `place()`: where a wake of autorun should go now (`thinkfacts.place_of` with `wake`): a cold chat with a long message part and a fresh hand-over goes to a new
    chat (`move("cold")`), 1.9.6, Q7."""
    now = now or datetime.now(timezone.utc)
    seen = tasks.read(root, task)
    if seen is None or not autorun.is_on(seen):
        return "off"
    probe = copy.deepcopy(seen)
    outcome = decide(root, task, probe, state, status, windows, now, dry=True, guard=guard, head=head)
    if probe == seen and "send" not in outcome and "move" not in outcome:
        return outcome["did"]  # nothing to write: no lock, no churn
    with task_ops.locked(root, task) as data:
        outcome = decide(root, task, data, state, status, windows, now, guard=guard, head=head)
    if "move" in outcome:
        reason = move(outcome["move"]["why"]) if move is not None else "no-move"
        return record_move(root, task, reason, now)
    action = outcome.get("send")
    if action is None:
        return outcome["did"]
    if action["kind"] == "relay" and place is not None and move is not None:  # 1.9.6 (Q7): a cold wake on a chat whose message part is long: a new chat with the hand-over, not a whole rewrite of this one
        try:
            decided = place()
        except Exception:  # noqa: BLE001 - a helper: the wake goes to the chat as it is
            decided = {}
        if decided.get("chat") == "new" and move("cold") is None:
            return record_move(root, task, None, now, "cold")
    error = send(action["text"], action["model"])
    return record(root, task, action, error, now)
