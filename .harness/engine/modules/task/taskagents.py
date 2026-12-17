"""What an open task runs right now, for the Agents running screen (1.8.25): the subagents of its session, the autorun worker step, an independent check, the readers (mappers) running.

Only files the engine already writes are read: the session state (`subagents.active`), task.json `readers`, the autorun ledger (only while the run is on) and task.json (`review`, already loaded).
Never raises: a file that is gone or broken gives empty values.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from core import copilot_events, filecache
from core.autorunfiles import LEDGER_FILE, STEP_SHOWN, state_dir, steps_of
from core.logs import read_tail, reading_path
from core.state import SUBAGENT_ACTIVE_TTL_SECONDS

from . import autorun, common, readers, subagents, tasklife
from .tasksub import TAIL_BYTES
from .autorun_board import parse


def iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def subs_of(state: Dict[str, Any], now: float) -> List[Dict[str, Any]]:
    """The running subagents by type: how many, and since when the oldest of them. An entry older than core keeps it is not believed."""
    groups: Dict[str, List[float]] = {}
    for entry in (state.get("subagents") or {}).get("active") or []:
        try:
            if entry.get("checker"):
                continue  # the harness's own checker
            at = float(entry["at"])
            if now - at <= SUBAGENT_ACTIVE_TTL_SECONDS:
                groups.setdefault(str(entry.get("agent_type") or ""), []).append(at)
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return [{"type": name, "n": len(times), "since": iso(min(times))} for name, times in sorted(groups.items())]


def mapper_of(data: Dict[str, Any]) -> Optional[Dict[str, int]]:
    """The readers (mappers) running now and the most that may run at once (1.9.10: readers and workers share the Parallel subagents switch); None when none runs."""
    try:
        running = readers.open_count(data)
        return {"started": running, "limit": autorun.cap_of(data)} if running else None
    except Exception:  # noqa: BLE001
        return None


def review_of(data: Dict[str, Any]) -> Optional[Dict[str, int]]:
    """The round of an independent check that has no verdict yet (the task's own checks, not the ones after the close). Read from task.json as loaded; nothing is set in it."""
    try:
        rounds = [item for item in data["review"]["rounds"] if item.get("task_round") == data["round"] and not item.get("after") and not item.get("verdict")]
        return {"round": int(rounds[-1]["number"])} if rounds else None
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        return None


def autorun_of(root: Any, task: str, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The step of the worker call that has a `start` line and no `end` line in the ledger, only while the run is on."""
    run = autorun.state_of(data)
    if run.get("state") != "on":
        return None
    began = parse(run.get("started_at"))
    open_ones: Dict[Any, Dict[str, Any]] = {}
    for line in filecache.read_text(state_dir(root, task) / LEDGER_FILE, encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        moment = parse(row.get("at"))
        if began and moment and moment < began:  # a line of an earlier run
            continue
        if row.get("event") == "start":
            open_ones[row.get("call")] = row
        elif row.get("event") == "end":
            open_ones.pop(row.get("call"), None)
    if not open_ones:
        return None
    last = list(open_ones.values())[-1]
    return {
        "step": int(last.get("step") or 0), "total": len(steps_of(root, task)), "text": str(last.get("text") or "")[:STEP_SHOWN],
        "parallel": autorun.workers_for(data), "running": [int(row.get("step") or 0) for row in open_ones.values()],
    }


def workers_of(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every open worker call, with autorun or without (SUBAGENTS-API section 3): `{call, step, text, files, model, since}`, oldest first. A reader: nothing is saved."""
    return [
        {"call": call.get("n"), "step": call.get("step"), "text": str(call.get("text") or "")[:STEP_SHOWN], "files": [str(item) for item in (call.get("files") or [])], "model": str(call.get("model") or ""), "since": str(call.get("at") or "")}
        for call in autorun.open_workers(data)
    ]


GATE_MINUTES = 10


def gate_of(root: Any, data: Dict[str, Any], now: Optional[float] = None) -> Dict[str, int]:
    """How many calls of the session the gate refused in the last `GATE_MINUTES`. A call held for the person is not a refusal. Reads the cached tail of the hook log (the same bytes `tasksub.from_hooklog` reads)."""
    found = {"n": 0, "minutes": GATE_MINUTES}
    session = str(data.get("session_id") or "")
    if not session:
        return found
    since = (time.time() if now is None else now) - GATE_MINUTES * 60
    for row in read_tail(reading_path(root, str(data.get("surface") or "vscode"), session), TAIL_BYTES):
        if row.get("event") != "PreToolUse" or row.get("decision") != "deny" or common.is_held(row):
            continue
        at = copilot_events.seconds(row.get("at"))
        if at is not None and at >= since:
            found["n"] += 1
    return found


def gate_oldest(root: Any, data: Dict[str, Any]) -> Optional[float]:
    """When the oldest refusal that `gate_of` counts was made (seconds since the epoch), or None: the count falls by one when `GATE_MINUTES` have passed since then."""
    session = str(data.get("session_id") or "")
    if not session:
        return None
    since = time.time() - GATE_MINUTES * 60
    oldest: Optional[float] = None
    for row in read_tail(reading_path(root, str(data.get("surface") or "vscode"), session), TAIL_BYTES):
        if row.get("event") != "PreToolUse" or row.get("decision") != "deny" or common.is_held(row):
            continue
        at = copilot_events.seconds(row.get("at"))
        if at is not None and at >= since and (oldest is None or at < oldest):
            oldest = at
    return oldest


def of(root: Any, task: str, data: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The `agents` of a row of the board: `{subs, autorun, review, mapper, subagents, gate}`; None when task.json is not known. The caller asks only for an open task."""
    if not isinstance(data, dict) or not data:
        return None
    found: Dict[str, Any] = {"subs": [], "autorun": None, "workers": [], "review": None, "mapper": None, "subagents": None, "gate": {"n": 0, "minutes": GATE_MINUTES}}
    try:
        state = tasklife.session_state(root, data)
        found["subs"] = subs_of(state, time.time())
    except Exception:  # noqa: BLE001 - a broken state file: empty values
        pass
    for key, make in (("gate", lambda: gate_of(root, data)), ("mapper", lambda: mapper_of(data)), ("review", lambda: review_of(data)), ("subagents", lambda: subagents.row_of(data, root, task)), ("workers", lambda: workers_of(data)), ("autorun", lambda: autorun_of(root, task, data))):
        try:
            found[key] = make()
        except Exception:  # noqa: BLE001
            pass
    return found
