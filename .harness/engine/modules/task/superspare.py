"""The two chats of the super agent, and when it leaves one (1.9.20): the chat it talks in and a standby that is made and warmed ahead, both on the model's large window. The harness decides with the
rules a task's chat has (`thinkroute.place`), given Super's own two lines:

  cold and the chat holds more than `super_switch_tokens` (70,000; policy `task.json`, `think`)   -> the next turn goes to the standby (the handover goes with it: the stable block and the last exchanges)
  warm and the chat holds the price-step line or more (`thinkroute.step_line`: 80,000 for Haiku)   -> `/compact`, AFTER the turn that got there ended (a message that is there goes first; one typed while a compaction runs waits for its end (4 to 8 s measured))
  anything else, and whatever is not known                                                         -> the chat goes on

  leave(brain, rec)   does the next turn open another chat? (what `supercontext.new_chat_due` was: the rule of 20 turns and 5 idle minutes is gone)
  take(brain)         the standby when it can take a turn now, else None: the turn then makes a chat as before (Super works without a standby)
  follow(brain, rec)  what `Brain.tick` does first: a compaction of ours that ended, or one of Copilot's own, is taken into the record. Never raises.
  step(brain)         what `Brain.tick` does last: send a compaction that is due, else make the next standby. Never raises.

After any compaction the next turn carries the stable block again (the chat's fingerprint is dropped). A compaction that did not work with the chat still over the line: the next turn leaves the chat,
warm or not (over 100,000 every call of Haiku costs five times). The seconds of a switch, of making a standby and of a compaction go to the journal (kind `chat`).
The standby is kept in `.harness/runtime/super-spare.json` (it outlives the day's record); the link keeps both chats subscribed, so chat-reclaim never lets them go.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

from core import copilot_events
from core.state import atomic_write
from core.paths import runtime_dir

from . import chatctx, superjournal, thinkfacts, thinkroute

SWITCH_TOKENS = 70000  # the default of `super_switch_tokens`
COMPACT_TOKENS = 80000  # where no price step is known for the model
FILE = "super-spare.json"
GONE = 120.0  # seconds a standby on file may stay unread by the link before it is forgotten (the host does not know it any more)
WARM_TEXT = "This chat is a standby: the person has asked nothing yet. Reply with the one word OK and use no tool."
RETRY = 120.0  # seconds before a standby that could not be made is tried again
TRIES = 3  # ... and how often in a row, before a rest
REST = 1800.0  # seconds of that rest
STUCK = 600.0  # seconds after which a standby whose warm-up turn still runs is forgotten
DROP_SHARE = 0.7  # a chat that holds less than this share of what it held was summed up
DROP_FROM = 30000  # ... when it held at least this much
COMPACT_LOST = 180.0  # a `/compact` whose turn is not seen after this long counts as not done


def file_of(root: Path) -> Path:
    return runtime_dir(root) / FILE


def load(root: Path) -> Optional[Dict[str, Any]]:
    try:
        found = json.loads(file_of(root).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) and isinstance(found.get("session"), str) and isinstance(found.get("chat"), str) and found["session"] and found["chat"] else None


def save(root: Path, found: Optional[Dict[str, Any]]) -> None:
    try:
        if found is None:
            file_of(root).unlink()
        else:
            atomic_write(file_of(root), found)
    except OSError:
        pass  # a standby that is not written down is made again


def lines(root: Path, model: str) -> Dict[str, float]:
    """Super's two lines, in tokens the chat holds: `{new, compact}`."""
    held = thinkfacts.rules(root)
    switch = held.get("super_switch_tokens")
    step = thinkroute.step_line(model, held)
    return {"new": float(switch) if isinstance(switch, (int, float)) and not isinstance(switch, bool) and switch > 0 else float(SWITCH_TOKENS), "compact": float(step) if step else float(COMPACT_TOKENS)}


def size_of(brain: Any, rec: Dict[str, Any]) -> Optional[int]:
    view = brain.link.super_view() if rec.get("chat") else None
    state = view.get("state") if view else None
    return chatctx.size_of(state) if isinstance(state, dict) else None


def cache_of(brain: Any, rec: Dict[str, Any], model: str) -> Optional[str]:
    """`warm`, `cold` or None, as a task's chat is judged (`thinkfacts.cache_of`): Copilot's own record of the chat, else the end of its last turn plus the cache life of the model."""
    held = thinkfacts.rules(brain.root)
    seen = None
    try:
        seen = thinkfacts.record(copilot_events.events_path(rec["sdk"])) if rec.get("sdk") else None
    except Exception:  # noqa: BLE001 - the record is a help
        seen = None
    if not seen:
        ended = [item.get("end_ts") for item in rec.get("exchanges") or [] if isinstance(item, dict) and item.get("chat", rec.get("chat")) == rec.get("chat") and isinstance(item.get("end_ts"), (int, float))]
        seen = {"at": ended[-1]} if ended else None  # the newest turn of the chat
    return thinkfacts.cache_of({"state": "idle"}, seen, time.time(), held, model)


def place(brain: Any, rec: Dict[str, Any]) -> Dict[str, Any]:
    """`thinkroute.place` for Super's chat: `{chat: keep | compact | new, reason, size, cache, new_line, compact_line}`. Fails open: the chat is kept."""
    from . import superbrain  # the model lives there; it imports this module
    out: Dict[str, Any] = {"chat": "keep", "reason": "unknown", "size": None, "cache": None}
    try:
        if not rec.get("chat"):
            return dict(out, reason="no_chat")
        model = brain.model_id() if callable(getattr(brain, "model_id", None)) else superbrain.MODEL_ID
        line = lines(brain.root, model)
        size, cache = size_of(brain, rec), cache_of(brain, rec, model)
        out.update(size=size, cache=cache, new_line=line["new"], compact_line=line["compact"])
        if rec.get("switch") and size is not None and size >= line["compact"]:
            return dict(out, chat="new", reason="compact_failed")
        facts = {"bound": True, "state": "idle", "making": False, "cache": cache, "history": size, "fixed": 0, "reread": 0, "handoff": "fresh", "autorun": False}  # the handover is made by code at the switch: always fresh
        found = thinkroute.place(facts, {"compact_times": 0, "compact_plus": line["compact"], "new_times": 0, "new_floor": line["new"]})
        return dict(out, chat=found["chat"], reason=found["reason"])
    except Exception:  # noqa: BLE001 - a helper
        return out


def leave(brain: Any, rec: Dict[str, Any]) -> bool:
    """Does the next turn leave the chat of `rec` (for the standby, or a new one)? A turn that has not ended is never left behind."""
    if not rec.get("chat") or any(isinstance(item, dict) and not item.get("end") for item in rec.get("exchanges") or []) or rec.get("compact"):
        return False
    return place(brain, rec)["chat"] == "new"


def take(brain: Any, current: str = "") -> Optional[Dict[str, Any]]:
    """The standby when a turn can go to it now: it is on file, the link holds it, and its warm-up turn ended. Else None. `current`: the chat Super talks in now."""
    found = load(brain.root)
    look = getattr(brain.link, "super_spare_view", None)
    if found is None or not callable(look):
        return None
    if current and found["chat"] == current:  # a board that stopped between the switch and the write of the file: the file names the chat in use, never a standby
        save(brain.root, None)
        return None
    try:
        view = look()
        if view is None:  # a board that started since: the link is told to hold it, and it can be used from the next look
            brain.link.super_spare_watch(found["session"], found["chat"])
            return None
        state = view.get("state")
        if not isinstance(state, dict) or state.get("activeTurn") or view.get("status") in ("busy", "input"):
            return None
    except Exception:  # noqa: BLE001 - no standby
        return None
    return found


def journal(brain: Any, what: str, **fields: Any) -> None:
    try:
        superjournal.append(brain.root, "chat", what=what, **fields)
    except Exception:  # noqa: BLE001 - the journal is a help
        pass


def switched(brain: Any, spare: Optional[Dict[str, Any]], done: Dict[str, Any], secs: float, why: Dict[str, Any]) -> float:
    """A turn opened another chat (`Brain.send`): the standby is used up, and the journal says how long the switch took. `spare`: what `take` gave.
    Returns the Credits (nano) of the standby's warm-up that the day has counted already: the caller takes them off, the events file of the new chat has them."""
    used = bool(spare and done.get("chat") == spare.get("chat"))
    now = load(brain.root) if used else None  # read again: `count` may have written the warm-up's Credits since `take` gave `spare`
    out = float((now if now and now.get("chat") == spare.get("chat") else spare).get("counted") or 0) if used and spare else 0.0
    if spare is not None:
        save(brain.root, None)  # used, or the host did not know it any more: the next one is made
    if why.get("had_chat"):
        journal(brain, "switch", secs=round(secs, 2), standby=used, reason=str(why.get("reason") or ""), size=why.get("size"), cache=why.get("cache"))
    return out


def step(brain: Any) -> None:
    try:
        _step(brain)
    except Exception:  # noqa: BLE001 - the chat goes on without it
        return


def follow(brain: Any, rec: Dict[str, Any]) -> None:
    """(under the brain's lock, in `tick`, before queued words go out) Take into `rec` what the chat shows of a compaction: one of ours that ended, or one of Copilot's own (the chat holds much less than it did).
    Either way the next turn carries the stable block again. Saves `rec` when it changed. Never raises."""
    try:
        _follow(brain, rec)
    except Exception:  # noqa: BLE001 - the chat goes on without it
        return


def count(brain: Any, rec: Dict[str, Any]) -> None:
    """The warm-up turn of the standby ended: its Credits go to the day now (`warm_nano` of the record), not only once the standby becomes the chat. The file keeps the amount (`counted`),
    and `Brain.send` takes it off again when the standby becomes the chat, whose events file holds the warm-up too."""
    kept, look = load(brain.root), getattr(brain.link, "super_spare_view", None)
    if kept is None or "counted" in kept or not callable(look):
        return
    from . import superbrain
    view = look()
    state = view.get("state") if view else None
    turn = next((item for item in (state.get("turns") or []) if isinstance(item, dict) and str(item.get("id")) == kept.get("turn")), None) if isinstance(state, dict) else None
    nano = superbrain.turn_nano(turn) if turn is not None else None
    if nano is None:
        return
    kept["counted"] = float(nano)
    save(brain.root, kept)
    rec["warm_nano"] = float(rec.get("warm_nano") or 0) + float(nano)
    brain.save(rec)


def forget(rec: Dict[str, Any]) -> None:
    """The chat was summed up: what it was given word for word may be gone. The stable block goes again, and so does the text of a task's chat (`superchats.seen_of` reads `chats` of the exchanges)."""
    rec["stable"] = {**(rec.get("stable") or {}), "fp": ""}  # `owed` (`Brain.context`) stays
    for item in rec.get("exchanges") or []:
        if isinstance(item, dict):
            item.pop("chats", None)


def _compact_line(brain: Any) -> float:
    from . import superbrain
    return lines(brain.root, brain.model_id() if callable(getattr(brain, "model_id", None)) else superbrain.MODEL_ID)["compact"]  # 1.10: the model of this board's way, as `place`


def _follow(brain: Any, rec: Dict[str, Any]) -> None:
    now = time.time()
    try:
        count(brain, rec)
    except Exception:  # noqa: BLE001 - counted when the standby becomes the chat, as before
        pass
    view = brain.link.super_view() if rec.get("chat") else None
    state = view.get("state") if view else None
    size = chatctx.size_of(state) if isinstance(state, dict) else None
    running = rec.get("compact")
    if isinstance(running, dict):  # a `/compact` of ours: follow its turn
        turn = next((item for item in state.get("turns") or [] if isinstance(item, dict) and str(item.get("id")) == running.get("turn")), None) if isinstance(state, dict) else None
        active = isinstance(state, dict) and isinstance(state.get("activeTurn"), dict) and str(state["activeTurn"].get("id")) == running.get("turn")
        if turn is None and (active or now - float(running.get("sent_ts") or 0) < COMPACT_LOST):
            return
        worked = chatctx.compaction_ok(turn, running.get("before")) if turn is not None else False
        after = chatctx.size_of({"turns": [turn]}) if turn is not None else None
        rec["compact"] = None
        forget(rec)  # the next turn carries the stable block again, and a task named again gets its chat's text again
        rec["size"] = after if after is not None else size
        if not worked or (after is not None and after >= _compact_line(brain)):
            rec["switch"] = True  # still over the line: `place` leaves the chat at the next turn (and no second `/compact` goes out: Copilot answers "nothing to compact")
        journal(brain, "compact", by="harness", ok=worked, secs=round(now - float(running.get("sent_ts") or now), 1), before=running.get("before"), after=after)
        brain.save(rec)
        return
    if size is None or rec.get("size") == size:
        return
    last = rec.get("size")
    if isinstance(last, (int, float)) and last >= DROP_FROM and size < DROP_SHARE * last:  # Copilot summed the chat up by itself
        forget(rec)
        journal(brain, "compact", by="copilot", before=int(last), after=size)
    rec["size"] = size
    brain.save(rec)


def _step(brain: Any) -> None:
    from . import superbrain
    now = time.time()
    power = getattr(brain, "power", None)
    if power is not None and not power.is_on():
        return  # 1.10: Super is closed: no compaction, no standby (opening makes it: `superpower`)
    with brain.lock:
        rec = brain.load_round()
        if rec.get("compact"):
            return
        if not rec.get("chat") or rec.get("queued") or brain.running(rec) or brain.pending_but_running(rec) or not brain.link.status().get("ready"):
            return
        if brain.spent(rec) >= superbrain.limit_of(brain.root) + brain.extra_of(rec):
            return
        kept, look = load(brain.root), getattr(brain.link, "super_spare_view", None)
        if kept is not None and kept["chat"] == rec.get("chat"):
            save(brain.root, None)  # the file names the chat in use (see `take`): the next round makes a standby
            return
        seen = look() if kept is not None and callable(look) else None
        if kept is not None and callable(look) and (seen is None or not isinstance(seen.get("state"), dict)):  # the link does not hold it, or holds it and has no state of it
            if seen is None:
                brain.link.super_spare_watch(kept["session"], kept["chat"])  # a board that started since: the link holds the standby again
            brain.spare_gone = brain.spare_gone or time.monotonic()
            if time.monotonic() - brain.spare_gone >= GONE:  # the host does not give it (deleted there): forgotten, so the next round makes one
                save(brain.root, None)
                brain.spare_gone = 0.0
            return
        brain.spare_gone = 0.0
        if kept is not None and isinstance(seen, dict) and seen["state"].get("activeTurn") and now - float(kept.get("made_ts") or now) >= STUCK:
            save(brain.root, None)  # its warm-up turn never ended: it can take no turn, so it is forgotten and the next round makes one
            return
        found = place(brain, rec)
        plan = brain.plan_of(rec)
        compact = found["chat"] == "compact" and not rec.get("switch")
        spare = not compact and callable(look) and kept is None and not brain.spare_making and brain.spare_tries < TRIES and time.monotonic() >= brain.spare_hold
        if spare:
            brain.spare_making = True
    if compact:  # outside the lock, as every send: the link's thread tells the host
        try:
            done = brain.link.super_send(dict(plan, model=None), chatctx.COMPACT_TEXT)  # no model: the chat keeps its own
        except Exception:  # noqa: BLE001 - not sent: the next round looks again; the chat is as usable as before
            return
        with brain.lock:
            rec = brain.load()
            if rec.get("chat") == plan["chat"]:
                rec["compact"] = {"turn": str(done.get("turn") or ""), "before": found["size"], "sent_ts": now}
                brain.save(rec)
                brain.poke(rec)
    elif spare:
        threading.Thread(target=make, args=(brain, plan), name="super-standby", daemon=True).start()  # its own thread: a host that is slow to make a chat holds nothing of Super up


def make(brain: Any, plan: Dict[str, Any]) -> None:
    """Make the standby chat and send its warm-up turn (the chat's extension process starts with its first turn). Never raises."""
    began = time.monotonic()
    try:
        done = brain.link.super_send(dict(plan, session="", chat="", spare=True), WARM_TEXT)
        save(brain.root, {"session": str(done["session"]), "chat": str(done["chat"]), "turn": str(done.get("turn") or ""), "made_ts": time.time()})
        journal(brain, "standby", secs=round(time.monotonic() - began, 2))
        brain.spare_tries = 0
    except Exception:  # noqa: BLE001 - no standby now: Super works without one
        brain.spare_tries += 1
        brain.spare_hold = time.monotonic() + RETRY
        if brain.spare_tries >= TRIES:  # a rest, then it is tried again: a host that was slow in the morning is not a day without a standby
            brain.spare_tries, brain.spare_hold = 0, time.monotonic() + REST
    finally:
        brain.spare_making = False
