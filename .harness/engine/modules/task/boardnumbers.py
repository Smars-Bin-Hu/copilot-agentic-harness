"""The board in numbers, over a period (1.9.2, U6): what the work of a day, a week or a month cost, closed tasks included. Code only, no model, no Credits. The window of the chart icon (`numbers.js`) asks for it when it opens
and when the person changes the period; nothing runs on a timer, and no board look reads a file for it (P3 cut those).

  window(root, period, brain, now=None)   `{ok, period, from, to, credits, agent_s, waited_s, tasks, delivered, split: {tasks, super, subagents}, top: [{task, name, model, credits}], more}`
                                          `period`: `today`, `week` (today and the six days before) or `month` (this calendar month). `ok: false, why: period` for any other.

Where each figure comes from (all of it exists already; only the sum by date is new):
  credits, agent_s, waited_s   `credits` is null when prompts ran in the period, none has Credits recorded and the super agent spent none: not known, never 0.
                               The task report's own numbers of every prompt (`taskinsight.of_task`: `aiu`, `active_s`, `approval_s` and `waited_after_s` waited). Credits and agent time count on the local day the prompt began; the wait after a prompt is cut at midnight
                               and counts on the days it ran (a prompt on Monday that the person answers on Thursday waited on each of the days between). The report and this window give the same figures; a wait that is still running is not in them.
  tasks                        tasks with a prompt in the period, closed ones too; `delivered` of them were closed in it (an event `close` of the task's own record).
  split.super                  the super agent's own spend of the days (`Brain.history` for the days that ended, today's record for today).
  split.subagents              what the subagents of the tasks spent on those days: the `session.usage_record` rows of the Copilot events file that carry an `agentId`, summed by the day of their time, the harness's own checker left out. The rest of the credits is the tasks'.
  top                          up to TOP tasks with the most credits in the period, with the model of their prompts that cost most.

Cost: a task is looked at only when it may have a prompt in the period (open, or touched since the period began). Its prompts are kept by the task's record and events files, so a second look is a dictionary read; a task that moved is
worked out again. Only the window asks, so a board nobody looks at does none of this. Never raises: a task that cannot be read is left out, and `skipped` counts them.
"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from core import copilot_events, tasks

from . import autorun_spend, taskinsight

PERIODS = ("today", "week", "month")
TOP = 5
KEEP = 400  # tasks the cache holds

_lock = threading.Lock()
_kept: Dict[Tuple[str, str], Tuple[Any, Dict[str, Any]]] = {}  # (root, task) -> (the signature of what it was made from, its figures)
_scanned: Dict[str, Tuple[int, int, Dict[str, float], Set[str]]] = {}  # events file -> (position, size, Credits by local day of the subagents' usage rows, the ids of the harness's own checks)


def day_of(moment: Optional[float]) -> str:
    return datetime.fromtimestamp(moment).strftime("%Y-%m-%d") if moment is not None else ""


def bounds(period: str, now: datetime) -> Optional[Tuple[str, str]]:
    """The first and the last local day (`yyyy-mm-dd`) of the period."""
    today = now.strftime("%Y-%m-%d")
    if period == "today":
        return today, today
    if period == "week":
        return (now - timedelta(days=6)).strftime("%Y-%m-%d"), today
    if period == "month":
        return now.strftime("%Y-%m-01"), today
    return None


def subagent_days(path: Path) -> Dict[str, float]:
    """The credits the subagents of one events file spent, by local day: only the new bytes are read after the first look."""
    key = str(path)
    try:
        size = path.stat().st_size
    except OSError:
        return {}
    with _lock:
        pos, seen, days, checkers = _scanned.get(key, (0, -1, {}, set()))
    if size == seen:
        return days
    got = autorun_spend.lines_of(path, pos if size >= seen else 0)
    if got is None:
        return days
    rows, end = got
    days, checkers = (dict(days), set(checkers)) if size >= seen else ({}, set())
    for row in rows:
        if copilot_events.is_checker(str(row.get("type") or ""), row["data"] if isinstance(row.get("data"), dict) else {}):
            checkers.add(str(row.get("agentId") or ""))
        if row.get("type") != "session.usage_record" or not row.get("agentId") or str(row["agentId"]) in checkers:
            continue
        at = copilot_events.seconds(row.get("timestamp"))
        if at is not None:
            days[day_of(at)] = days.get(day_of(at), 0.0) + autorun_spend.nano_of(row) / copilot_events.NANO
    with _lock:
        _scanned[key] = (end, size, days, checkers)
    return days


def wait_days(start: float, length: float) -> Dict[str, float]:
    """A wait of `length` seconds from `start`, cut at midnight: `{local day: seconds}`. A wait over a month long is cut to its last 400 days (the page never asks for more)."""
    out: Dict[str, float] = {}
    left, at = min(max(0.0, length), 400 * 86400.0), start
    while left > 0:
        moment = datetime.fromtimestamp(at)
        midnight = datetime(moment.year, moment.month, moment.day) + timedelta(days=1)
        part = min(left, max(1.0, (midnight - moment).total_seconds()))
        out[moment.strftime("%Y-%m-%d")] = out.get(moment.strftime("%Y-%m-%d"), 0.0) + part
        at += part
        left -= part
    return out


def figures_of(root: Path, task: str, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """`{name, days: {day: {n, aiu, active_s, waited_s, models: {model: aiu}}}, sub: {day: credits}, closed: [day]}` of one task, or None when it cannot be read."""
    attached = taskinsight.attaches(data)
    files = []
    for item in {one["session_id"]: one for one in attached}.values():  # a session that picked the task up twice is one file
        path = copilot_events.events_path(item["session_id"])
        if path is not None:
            try:
                files.append((item["session_id"], path, path.stat().st_size))
            except OSError:
                continue
    signature = (str(data.get("updated_at") or ""), len(data.get("events") or []), tuple((name, size) for name, _path, size in files))
    key = (str(root), task)
    with _lock:
        held = _kept.get(key)
    if held and held[0] == signature:
        return held[1]
    try:
        report = taskinsight.build(root, task, data, taskinsight.events_allowed(root))
    except Exception:  # noqa: BLE001 - a task whose numbers cannot be worked out is left out
        return None
    days: Dict[str, Dict[str, Any]] = {}
    for entry in report.get("prompts") or []:
        at = copilot_events.seconds(entry.get("at"))
        day = day_of(at)
        if not day:
            continue
        one = days.setdefault(day, {"aiu": 0.0, "active_s": 0.0, "waited_s": 0.0, "models": {}, "n": 0})
        one["n"] = one.get("n", 0) + 1
        one["priced"] = one.get("priced", 0) + (entry.get("aiu") is not None)  # prompts whose Credits Copilot recorded: with none, the day's Credits are not known
        one["aiu"] += float(entry.get("aiu") or 0.0)
        one["active_s"] += float(entry.get("active_s") or 0.0)
        one["waited_s"] += float(entry.get("approval_s") or 0.0)  # the wait for an answer or approval inside the prompt is the person's, as in the report's `waiting_s` (W9-03)
        for day_, seconds in wait_days(at + float(entry.get("active_s") or 0.0) + float(entry.get("approval_s") or 0.0), float(entry.get("waited_after_s") or 0.0)).items():  # the wait after the prompt, on the days it ran
            days.setdefault(day_, {"aiu": 0.0, "active_s": 0.0, "waited_s": 0.0, "models": {}, "n": 0})["waited_s"] += seconds
        names = [str(name) for name in entry.get("models") or [] if name]
        for name in names:
            one["models"][name] = one["models"].get(name, 0.0) + float(entry.get("aiu") or 0.0) / len(names)
    sub: Dict[str, float] = {}
    for _name, path, _size in files:
        for day, credits in subagent_days(path).items():
            sub[day] = sub.get(day, 0.0) + credits
    closed = [day_of(at) for at in taskinsight.closes(data)]
    found = {"name": str(data.get("name") or task.rsplit("/", 1)[-1]), "days": days, "sub": sub, "closed": [day for day in closed if day]}
    with _lock:
        if len(_kept) >= KEEP:
            _kept.pop(next(iter(_kept)))
        _kept[key] = (signature, found)
    return found


def candidate(data: Dict[str, Any], first: str) -> bool:
    """A task that may have a prompt on or after `first`: it is open, or its record moved since (its last change, or one of its events)."""
    if data.get("status") == "open":
        return True
    stamps = [data.get("updated_at")] + [event.get("at") for event in (data.get("events") or [])[-5:] if isinstance(event, dict)]
    last = max((copilot_events.seconds(stamp) or 0.0 for stamp in stamps), default=0.0)
    return last == 0.0 or day_of(last) >= first


def super_credits(brain: Any, first: str, last: str) -> float:
    """The super agent's own spend of the days `first` to `last`: today's record, and `Brain.history` for the days that ended. Anything unreadable counts as 0."""
    total = 0.0
    try:
        for one in brain.history().get("days") or []:
            if first <= str(one.get("day")) <= last:
                total += float(one.get("spent") or 0)
        rec = brain.load()
        if first <= str(rec.get("day")) <= last:
            total += brain.spent(rec)
    except Exception:  # noqa: BLE001 - a helper
        pass
    return total


def window(root: Path, period: Any, brain: Any = None, now: Optional[datetime] = None) -> Dict[str, Any]:
    found = bounds(str(period), now or datetime.now()) if period in PERIODS else None
    if found is None:
        return {"ok": False, "why": "period"}
    first, last = found
    rows: List[Dict[str, Any]] = []
    skipped = 0
    credits = agent_s = waited_s = subagents = 0.0
    delivered = priced = prompted = 0
    for task in tasks.folders(root):
        try:
            data = tasks.read(root, task)
        except Exception:  # noqa: BLE001
            data = None
        if not isinstance(data, dict) or data.get("status") not in ("open", "closed") or not candidate(data, first):
            continue
        one = figures_of(root, task, data)
        if one is None:
            skipped += 1
            continue
        inside = {day: item for day, item in one["days"].items() if first <= day <= last}
        sub = sum(value for day, value in one["sub"].items() if first <= day <= last)
        closed = any(first <= day <= last for day in one["closed"])
        if not any(item.get("n") for item in inside.values()) and not closed:
            continue  # no prompt began in the period (a wait that ran into it is not activity), and nothing was delivered in it
        spent = sum(item["aiu"] for item in inside.values())
        priced += sum(item.get("priced", 0) for item in inside.values())
        prompted += sum(item.get("n", 0) for item in inside.values())
        credits += spent
        agent_s += sum(item["active_s"] for item in inside.values())
        waited_s += sum(item["waited_s"] for item in inside.values())
        subagents += min(sub, spent)
        delivered += 1 if closed and data.get("status") == "closed" else 0
        models: Dict[str, float] = {}
        for item in inside.values():
            for name, value in item["models"].items():
                models[name] = models.get(name, 0.0) + value
        rows.append({"task": task.rsplit("/", 1)[-1], "name": one["name"], "model": max(models, key=models.get) if models else "", "credits": round(spent, 2)})
    mine = super_credits(brain, first, last) if brain is not None else 0.0
    if mine > 0:  # the super agent is one row of the list, as the window of the prototype draws it
        from . import superbrain

        rows.append({"task": "", "name": "", "super": True, "model": superbrain.MODEL_ID, "credits": round(mine, 2)})
    rows.sort(key=lambda item: -item["credits"])
    top = [item for item in rows if item["credits"] > 0][:TOP]
    known = priced > 0 or mine > 0 or not prompted  # the one rule of the board's Credits (`totals` in board.js, the same hover): prompts ran and none has Credits recorded: not known (null, the dash), never 0; no prompt: 0
    return {"ok": True, "period": period, "from": first, "to": last, "credits": round(credits + mine, 2) if known else None, "agent_s": round(agent_s, 1), "waited_s": round(waited_s, 1), "tasks": len([item for item in rows if not item.get("super")]), "delivered": delivered,
            "split": {"tasks": round(max(0.0, credits - subagents), 2) if priced or not prompted else None, "super": round(mine, 2), "subagents": round(subagents, 2)}, "top": top, "more": max(0, len([item for item in rows if item["credits"] > 0]) - TOP), "skipped": skipped}
