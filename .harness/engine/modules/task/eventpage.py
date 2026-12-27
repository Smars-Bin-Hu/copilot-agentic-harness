"""What the pages draw of the event inbox (`eventbox.py`): every word and number, ready to show. The page computes nothing.

`row_mark` and `desk_mark` are for a task an event started (`unattended` of its task.json): the board's row and the task page. An ordinary task gets None from both.

`full(box)` is the answer of `GET /api/events`: `EventBox.page` with the words of the list added under `view`. `marks(box)` rides on the Super view (`boardtopics.super_view`) while events are on:
the chip in Super's head and the notes of its stream. A job name, an error text or a connection name came from outside: the page shows them as plain text only."""

from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from core import connections, readyitems, sources, targets, unattended
from core.messages import text as say

from . import supernotes
from .eventbox import Watches, _file

NOTE_STATES = ("claimed", "started", "done", "held", "notify", "dismissed")
ACT_ON = ("held", "notify")  # the rows that carry Start and Dismiss
CALL_CHARS = 120


def _clock(stamp: float, today: str) -> str:
    """HH:MM, with the month and day in front when it is not of today."""
    moment = datetime.fromtimestamp(stamp)
    return moment.strftime("%H:%M" if moment.date().isoformat() == today else "%m-%d %H:%M")


def _failed_at(event: Dict[str, Any], today: str) -> str:
    """When the run failed, as the server said it (its own clock)."""
    at = str(event.get("at") or "")
    if len(at) < 16:
        return at or (_clock(event["seen_at"], today) if event.get("seen_at") else "")
    return at[11:16] if at[:10] == today else f"{at[5:10]} {at[11:16]}"


def _why(key: str, detail: str = "") -> str:
    words = say(key) if key else ""
    return f"{words} {detail}".strip() if detail else words


def _acts(view: Dict[str, Any]) -> List[Dict[str, str]]:
    """Start and Dismiss: on a row that is held or "told you only", and on a new one that says Super could not be opened (its words send the person to Start)."""
    if view["state"] not in ACT_ON and view.get("why") != "events.why.super_closed":
        return []
    return [{"op": op, "label": say(f"desk.propose.{op}"), "tip": say(f"events.ui.{op}.tip")} for op in ("start", "dismiss") if op in view["acts"]]


def _row(view: Dict[str, Any], today: str) -> Dict[str, Any]:
    tip: List[List[str]] = []

    def add(label: str, value: str) -> None:
        if value:
            tip.append([say(f"events.ui.tip.{label}"), value])

    add("step", str(view["step"]) if view.get("step") else "")
    add("error", str(view.get("message") or ""))
    choice = view.get("choice") or ""
    add("chose", " · ".join(part for part in (say(f"events.ui.choice.{choice}") if choice else "", str(view.get("playbook") or "")) if part))
    add("reason", str(view.get("reason") or ""))
    add("queued" if view["out"] == "events.out.queued" else "held", _why(view.get("why") or "", str(view.get("error") or "")))
    more = view.get("more") or 0
    add("again", say("events.ui.again", n=more) if more > 0 else "")
    if view.get("task"):
        add("task", view["task"] + (" · " + say("events.ui.refused", n=view["refused"]) if view.get("refused") else ""))
    elif view.get("refused"):
        add("refused", say("events.ui.refused", n=view["refused"]))
        for call in view.get("calls") or []:
            tip.append(["", " · ".join(part for part in (str(call.get("what") or call.get("tool") or "")[:CALL_CHARS], str(call.get("why") or "")[:CALL_CHARS]) if part)])
    return {"job": view["job"], "more": f"+{more}" if more > 0 else "", "more_tip": say("events.ui.more.tip", n=more) if more > 0 else "", "at": _failed_at(view, today),
            "connection": view["connection"], "env": str(view["env"]).upper(), "out": say(view["out"]), "tip": tip, "acts": _acts(view)}


def _source(view: Dict[str, Any], read_only: bool, today: str) -> Dict[str, Any]:
    tip: List[List[str]] = []

    def add(label: str, value: str) -> None:
        tip.append([say(f"events.ui.tip.{label}"), value])

    add("source", " · ".join(part for part in (view["label"], str(view["env"]).upper()) if part))
    add("watches", say("events.ui.jobs", n=view["names"]))
    if view["fails"] and view["failing_since"]:
        add("look", say("events.ui.look.failed", n=view["fails"], at=_clock(view["failing_since"], today)))
    else:
        add("look", _clock(view["looked_at"], today) if view["looked_at"] else say("events.ui.look.never"))
    if view["why"]:
        add("why", _why(view["why"], view["detail"]))
    if view["good_at"] and view["good_at"] != view["looked_at"]:
        add("good", _clock(view["good_at"], today))
    add("seen", say("events.ui.seen.v", seen=view["seen_today"], dropped=view["dropped"]))
    add("account", say("events.ui.account.read_only" if read_only else "events.ui.account.open"))
    state = "bad" if view["dot"] == "bad" else "ok" if view["dot"] == "ok" else "none"
    return {"name": view["connection"] or view["key"], "tip": tip, "word": say(f"events.ui.src.{state}")}


def _read_only(box: Any) -> Dict[str, bool]:
    try:
        return {alias: str(server.get("access") or "").lower() == "read-only" for alias, server in connections.listed(box.root).items()}
    except Exception:  # noqa: BLE001 - a list that cannot be read declares nothing
        return {}


# The reasons the switch cannot go on, with the page of Settings that fixes them. `events.switch.no_super` has none: no page of the board turns chats on or sets Super's daily Credits.
SWITCH_FIX = {"events.switch.no_kb": "kb", "events.switch.no_row": "kb"}


def _switch(page: Dict[str, Any]) -> Dict[str, Any]:
    """The pick of Settings (Events on / off) and the one line under it: what is watched, or why it cannot be switched on."""
    watched = [view for view in page["sources"] if view["names"] and not view["own_watch"]]  # this pick is the shared switch
    on, why = page["on"], "" if page["on"] else page["why"]
    if why:
        line = say("events.switch.not_ready", why=say(why))
    else:
        jobs = readyitems.count(sum(view["names"] for view in watched), "events.ui.jobs")
        conns = readyitems.count(len({view["connection"] for view in watched}), "events.switch.conns")
        line = say("events.switch.line" if on else "events.switch.line.off", jobs=jobs, connections=conns)
    hours = page["hours"]
    sec = SWITCH_FIX.get(why)
    return {"label": say("events.ui.title"), "on": on, "can": on or not why, "line": line, "hot": bool(why),
            "hours": {"label": say("events.ui.hours"), "from": hours["from"], "to": hours["to"], "from_label": say("events.ui.hours.from"), "to_label": say("events.ui.hours.to"), "hint": say("events.ui.hours.hint")},
            "fix": {"sec": sec, "label": say("settings.p.packs")} if sec else None}


def _watching(hours: Dict[str, Any]) -> str:
    """Whether the board looks now, and until or from when."""
    if hours["from"] == hours["to"]:
        return say("events.ui.watching.always")
    return say("events.ui.watching.on", at=hours["to"]) if hours["open"] else say("events.ui.watching.off", at=hours["from"])


def full(box: Any) -> Dict[str, Any]:
    page = box.page()
    today = datetime.fromtimestamp(box.clock()).date().isoformat()
    read_only = _read_only(box)
    for view in page["events"]:
        view["view"] = _row(view, today)
    for view in page["sources"]:
        view["view"] = _source(view, read_only.get(view["connection"], False), today)
    caps = page["caps"]
    kept = len(page["events"])
    page["view"] = {
        "title": say("events.ui.title"),
        "switch": _switch(page),
        "caps": [{"icon": "list", "value": f"{caps['today']}/{caps['per_day']}", "tip": say("events.ui.cap.day")}, {"icon": "play", "value": f"{caps['running']}/{caps['at_once']}", "tip": say("events.ui.cap.running")}],
        "empty": "" if kept else say("events.ui.empty"),
        "foot": " ".join([_watching(page["hours"]), *([say("events.ui.foot", n=kept, keep=page["list_keep"])] if kept >= page["list_keep"] else [])]) if page["on"] else "",
    }
    return page


def refusal(answer: Dict[str, Any]) -> Dict[str, Any]:
    """An answer of Start or Dismiss with the words of its refusal."""
    why = str(answer.get("why") or "")
    return dict(answer, text=say(why)) if why.startswith("events.") else answer


def _note(box: Any, event: Dict[str, Any], view: Dict[str, Any], today: str) -> Optional[Dict[str, Any]]:
    state = view["state"]
    if state == "dismissed" and event.get("choice") == "ignore":
        return None
    started = state in ("claimed", "started", "done")
    kind = "started" if started else "held" if state == "held" else "told" if state == "notify" else "started" if view["task"] else "held" if event.get("why") else "told"
    what = say("events.ui.note.job", job=view["job"], connection=view["connection"], env=str(view["env"]).upper())
    if kind == "started":
        rest = say("events.ui.note.looking") if view["out"] in ("events.out.working", "events.out.opening") else say("events.ui.note.started", out=say(view["out"]))
    elif kind == "held":
        rest = say("events.ui.note.held", why=_why(view["why"], str(view.get("error") or ""))) if view["why"] else ""
    else:
        rest = say("events.ui.note.told")
    if state == "dismissed":
        rest = f"{rest} {say('events.out.dismissed')}.".strip()
    stamp = float((event.get("claimed_at") if kind == "started" else None) or event.get("changed_at") or event.get("seen_at") or 0)
    choice = view.get("choice") or ""
    reason = " · ".join(part for part in (say(f"events.ui.choice.{choice}") if choice else "", str(view.get("reason") or "")) if part)
    return {"id": view["id"], "job": view["job"], "task": view["task"] if started else "", "label": say(f"events.ui.note.label.{kind}"), "text": f"{what} {rest}".strip(), "reason": say("events.ui.note.super", words=reason) if reason else "",
            "ms": int(stamp * 1000), "at": _clock(stamp, today), "at_full": datetime.fromtimestamp(stamp).strftime("%Y-%m-%d %H:%M:%S"),
            "dot": view["dot"], "settled": bool(view["dim"]), "acts": _acts(view), "open": say("super.open") if started and view["task"] else ""}


def _notes(box: Any, today: str) -> List[Dict[str, Any]]:
    """The newest notes of the stream, oldest first: the events of the day of their source (for the shared hours, since they last began), and older ones that still want the person. `EventBox.page` is not used: it runs `follow`, which may open a chat."""
    with box._mutex:  # noqa: SLF001 - this is the inbox's page side
        events = [dict(one) for one in box._data["events"]]  # noqa: SLF001
    watches, now = Watches(box.root), box.clock()
    events = [one for one in events if one["state"] in NOTE_STATES and (one["state"] in ACT_ON or one.get("day") == box._day(now, one.get("source", ""), watches))]  # noqa: SLF001
    events.sort(key=lambda one: one.get("changed_at") or one.get("seen_at") or 0)
    events = events[-supernotes.MAX_NOTES:]
    busy = {one.get("key") for one in events if one["state"] in ACT_ON}
    if busy:  # a job with a task open or on its way has no second Start
        with box._mutex:  # noqa: SLF001
            rows = [dict(one) for one in box._data["events"] if one.get("key") in busy]  # noqa: SLF001
        busy = {one.get("key") for one in rows if box._busy(one)}  # noqa: SLF001
    on = sources.settings(box.root)["on"]
    found = (_note(box, event, box._row_view(dict(event), busy, on, False), today) for event in events)  # noqa: SLF001
    return sorted((one for one in found if one), key=lambda one: one["ms"])


def marks(box: Any) -> Optional[Dict[str, Any]]:
    """The chip and the notes; None while events are off, so that the Super page then holds nothing of them."""
    brief = box.brief()
    if not brief["on"]:
        return None
    today = datetime.fromtimestamp(box.clock()).date().isoformat()
    settings = sources.settings(box.root)
    with box._mutex:  # noqa: SLF001
        data = {"rows": {key: dict(value) for key, value in box._data["rows"].items()}}  # noqa: SLF001
    rows = sources.watch_rows(box.root) if targets.company_folder(box.root) is not None else []
    night = box._day(box.clock())  # noqa: SLF001
    seen = [(row, box._source_view(row, data, settings, night, "")) for row in rows]  # noqa: SLF001
    words = [say("events.ui.chip.today", n=brief["today"])]
    words += [f"{view['connection'] or view['key']}: {say('events.ui.src.' + ('bad' if view['dot'] == 'bad' else 'ok' if view['dot'] == 'ok' else 'none'))}" for _row_, view in seen]
    failing = any(view["dot"] == "bad" for _row_, view in seen)
    dot = "hot" if brief["need"] else "bad" if failing else ""
    state = "\n".join([*([say("events.ui.chip.need", n=brief["need"])] if brief["need"] else [say("events.ui.chip.failing")] if failing else [])])
    chip = {"n": str(brief["today"]), "quiet": not brief["today"], "dot": dot, "tip": "\n".join([*words, *([state] if state else []), say("events.ui.chip.click")]),
            "label": " ".join(part for part in (say("events.ui.chip.today", n=brief["today"]), state) if part)}
    return {"rev": box.version, "chip": chip, "notes": _notes(box, today)}


# --- a task an event started: the board's row and the task page ----------------------------------------------------------------------------------------

def _event_of(data: Dict[str, Any]) -> str:
    run = data.get("unattended")
    return str(run.get("event") or "") if isinstance(run, dict) else ""


def _kept(root: Path, ident: str) -> Dict[str, Any]:
    """The event as the list on disk holds it; raises when the list cannot be read or the row left it."""
    events = json.loads(_file(root).read_text(encoding="utf-8"))["events"]
    return next(one for one in events if one.get("id") == ident)


def head(root: Path, data: Dict[str, Any]) -> str:
    """The sentence in front of the first message of an event's task and on its round: "Event: job ... failed on ...". "" for an ordinary task and once the list no longer holds the event."""
    ident = _event_of(data)
    if not ident:
        return ""
    try:
        event = _kept(root, ident)
        return say("events.run.head", job=str(event.get("name") or ""), connection=str(event.get("connection") or ""), env=str(event.get("env") or "").upper())
    except Exception:  # noqa: BLE001 - the whole message is then shown, as for any task
        return ""


def _started(root: Path, ident: str, today: str) -> str:
    """"Started by an event: job ... failed on ..."; without the job when the list no longer holds the event."""
    try:
        event = _kept(root, ident)
        return say("events.run.started", job=str(event.get("name") or ""), connection=str(event.get("connection") or ""), env=str(event.get("env") or "").upper(), at=_failed_at(event, today))
    except Exception:  # noqa: BLE001 - a list that cannot be read, or a row that left it: the mark stays, with fewer words
        return say("events.run.started.bare")


def _counted(key: str, n: int) -> str:
    return readyitems.count(n, key) if n else say(f"{key}.none")


def _mark_of(root: Path, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The mark of the task's session; None once a person has taken the task over."""
    session = str(data.get("session_id") or "")
    return unattended.read(root, session) if session else None


def row_mark(root: Path, data: Dict[str, Any], now: Optional[float] = None) -> Optional[Dict[str, str]]:
    """The bolt of a board row: `{words}` for its status hover."""
    ident = _event_of(data)
    if not ident:
        return None
    today = datetime.fromtimestamp(time.time() if now is None else now).date().isoformat()
    words = [_started(root, ident, today)]
    if _mark_of(root, data) is not None:
        words.append(say("events.run.alone"))
    return {"words": "\n".join(words)}


def desk_mark(root: Path, data: Dict[str, Any], now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """The task page of a run nobody watches: `{chip, tip, sentence, stopped}`; `sentence` is for the card that waits for the person, `stopped` (`{title, text}`) stands in its place when the run
    ended with nothing delivered. None for an ordinary task, and once a person has taken the task over."""
    ident = _event_of(data)
    record = _mark_of(root, data) if ident else None
    if record is None:
        return None
    now = time.time() if now is None else now
    today = datetime.fromtimestamp(now).date().isoformat()
    n = 0 if record.get("broken") else int(record["refusals"])
    delivered = bool(data.get("deliver"))
    why = "" if delivered or data.get("status") != "open" else unattended.over(record, now)
    stopped = None
    if why:
        own = why in ("refusals", "deadline")
        text = _counted("events.run.limit", n) if why == "refusals" else say("events.run.ended", why=say(f"unattended.why.{why}"))
        stopped = {"title": say("events.run.title.self" if own else "events.run.title.ended"), "text": text}
    sentence = "" if why else _counted("events.run.delivered" if delivered else "events.run.waits", n)
    return {"chip": say("events.run.chip"), "tip": [_started(root, ident, today), *say("events.run.alone").split("\n")], "sentence": sentence, "stopped": stopped}
