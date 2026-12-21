"""The Subagents switches of a task and its one Credits limit (parallel-subagents goal, DESIGN section 7).

`data["subagents"]` = `{"workers", "credits", "at", "by", "cost", "reached"}`:
  workers  1 is off; 2 or 3 is the most workers at once (the top is the policy's `subagents.max_workers`). Stored and shown here; the worker rules of autorun.py use it.
  credits  the limit for the whole task (the main agent and every subagent), or None: no limit.
  cost     `{"session", "pos", "nano", "counted", "whole"}`: the task's own credits from the START of its session's events file (1.9.2, F9: it used to count from the first `set`, and the window said
           "0 used" on a task that had spent 39): every `session.usage_record`, the main agent's and the subagents', and what a checkpoint adds on top of the calls (`copilot_events.Credits`: the rule the
           task's head uses), plus what the task's earlier sessions spent. Only the new bytes are read. Changing the limit does not reset it. A `cost` without `whole` is an older count: it is made again from the start.
  reached  when a read found the spend at the limit, or None.
The independent checks stay in `data["review"]["n"]` (`taskreview.set_by_person`); `set` only calls it, so one command or one board call sets both.

A hook calls `over` inside the task lock (the new `cost` is saved with the block); a reader (`status`, the board's row) does not save. A limit that is reached refuses the next subagent call and ends autorun
(reason `budget`); it never blocks the person's own words. An events file that cannot be read gives no spend (`spent_known` false) and stops nothing: a helper fails open, the limit itself is strict once the spend is known.
"""

from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core import config, copilot_events, messages, tasks
from core.paths import cli_command, utc_now

from . import autorun_spend, task as task_ops, taskreview
from .common import CommandError

KEY = "subagents"
KEEP = object()  # `credits` was not given: the limit stays as it is (None is "no limit")
DEFAULTS = {"max_workers": 3}
MAX_CREDITS = 1_000_000_000


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, **values)


def settings(root: Path) -> Dict[str, int]:
    found = config.policy_or_empty(root, "task").get(KEY)
    found = found if isinstance(found, dict) else {}
    return {"max_workers": max(1, config.whole(found.get("max_workers"), DEFAULTS["max_workers"]))}


def whole_number(value: Any) -> Optional[int]:
    """An int, or a float / numeric string that is one; None for anything else (a bool is no number here)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    if isinstance(value, str) and re.fullmatch(r"-?[0-9]{1,18}", value.strip()):  # ASCII digits, bounded: "²" or 5,000 digits made int() raise (W4-01)
        return int(value.strip())
    return None


def state_of(data: Dict[str, Any]) -> Dict[str, Any]:
    """The switches as a reader sees them (nothing is stored): defaults for a task that never had them set. Never raises on a broken value."""
    found = data.get(KEY) if isinstance(data.get(KEY), dict) else {}
    workers = whole_number(found.get("workers"))
    credits = whole_number(found.get("credits"))
    cost = found.get("cost") if isinstance(found.get("cost"), dict) else {}
    return {
        "workers": workers if workers is not None and workers >= 1 else 1, "credits": credits if credits is not None and credits > 0 else None,
        "at": found.get("at") or "", "by": found.get("by") or "", "cost": cost, "reached": found.get("reached") or None, "counting": bool(found),
    }


def workers_of(data: Dict[str, Any]) -> int:
    return state_of(data)["workers"]


def inject_key(root: Path, task: str, data: Dict[str, Any]) -> str:
    """What the main agent is told on a prompt while workers is 2 or more, by what it can do now (the fix task of 2026-12-18 was told the call format in every stage, never that the steps come first and that the choice is its own):
    `subagents.inject`, the call format, while autorun is on (the main agent hands every step out: unchanged); `subagents.inject.plan`, one short line, while no step can go to a worker (no plan, a plan that waits for its approval, or no open step in TODO.md, also when every step is ticked;
    the plan facts are `autorun.needs`); `subagents.inject.choice` otherwise: who does a step is the agent's choice, then the call format."""
    from . import autorun  # it needs this module

    if autorun.is_on(data):
        return "subagents.inject"
    return "subagents.inject.plan" if {"plan", "approval"} & set(autorun.needs(root, task, data)) or not autorun.open_steps_of(autorun.steps_of(root, task)) else "subagents.inject.choice"


def credits_of(data: Dict[str, Any]) -> Optional[int]:
    return state_of(data)["credits"]


# --- the spend ------------------------------------------------------------------------------------


def whole_cost(data: Dict[str, Any]) -> Dict[str, Any]:
    """The `cost` a task starts to be counted with (1.9.2, F9): from the first byte of its session's events file, with what its earlier sessions (`sessions`) spent before. The limit is on the task's own credits,
    the number its head shows, not on what was spent since somebody set a limit."""
    session = data.get("session_id") if isinstance(data.get("session_id"), str) else ""
    prior = 0.0
    seen = {session}
    for item in data.get("sessions") or []:
        other = str(item.get("session_id") or "") if isinstance(item, dict) else ""
        if not other or other in seen:
            continue
        seen.add(other)
        try:
            path = copilot_events.events_path(other)
            got = autorun_spend.lines_of(path, 0) if path is not None else None
        except Exception:  # noqa: BLE001 - a helper: an earlier session that cannot be read is not counted
            got = None
        prior += counted_in(got[0], copilot_events.Credits())[0] if got else 0.0
    return {"session": session, "pos": 0, "nano": prior * autorun_spend.NANO, "counted": 0.0, "whole": True}


def counted_in(rows: List[Dict[str, Any]], credits: Any) -> Tuple[float, float]:
    """(credits the rows add, the calls' sum so far) by the one rule of the head (`copilot_events.Credits`): each model call, and what a checkpoint says on top of the calls."""
    added = 0.0
    for row in rows:
        kind = str(row.get("type") or "")
        if kind not in ("session.usage_record", "session.usage_checkpoint") or not isinstance(row.get("data"), dict):
            continue
        got = credits.row(kind, row["data"])
        if got is not None:
            added += got[0]
    return added, credits.counted


def advanced(data: Dict[str, Any], cost: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """`cost` read forward to where the events file of the task's session ends now; None when it cannot be read (no session, no file). Another session than the one counted is read from its start and what was
    counted stays."""
    session = data.get("session_id")
    path = autorun_spend.events_file(data)
    if not isinstance(session, str) or not session or path is None:
        return None
    same = cost.get("session") == session
    pos = int(cost.get("pos") or 0) if same else 0
    credits = copilot_events.Credits()
    credits.counted = float(cost.get("counted") or 0) if same else 0.0
    got = autorun_spend.lines_of(path, pos)
    if got is None:
        return None
    rows, end = got
    added, counted = counted_in(rows, credits)
    return {"session": session, "pos": end, "nano": float(cost.get("nano") or 0) + added * autorun_spend.NANO, "counted": counted, "whole": True}


def spent_in(data: Dict[str, Any]) -> Optional[float]:
    """Credits the task has spent, from its start (F9; the number of its head). Moves `data["subagents"]["cost"]` forward in place; the caller saves it (inside the lock), or not.
    A task with no session has spent nothing. None: the events cannot be read. A task that has no count yet is read from the start of the file (nothing is stored); so is one whose count is an older kind."""
    found = data.get(KEY) if isinstance(data.get(KEY), dict) else None
    session = data.get("session_id")
    if not isinstance(session, str) or not session:
        return 0.0
    cost = found.get("cost") if found is not None and isinstance(found.get("cost"), dict) else None
    if cost is None or not cost.get("whole"):
        cost = whole_cost(data)
    moved = advanced(data, cost)
    if moved is None:
        return None
    if found is not None:
        found["cost"] = moved
    return float(moved["nano"]) / autorun_spend.NANO


def over(data: Dict[str, Any]) -> Optional[Tuple[float, int]]:
    """`(spent, limit)` when the spend has reached the limit, else None (no limit, not reached, or the spend cannot be read). Keeps `reached` true to the last read: a limit raised clears it.
    A limit is looked at only for a task that stores the switches (no state: nothing is read). Inside the caller's lock, like `spent_in`."""
    found = data.get(KEY) if isinstance(data.get(KEY), dict) else None
    limit = credits_of(data)
    if found is None or limit is None:
        return None
    spent = spent_in(data)
    if spent is None:
        return None
    if spent >= limit:
        found["reached"] = found.get("reached") or utc_now()
        return spent, limit
    found["reached"] = None
    return None


def shown(number: float) -> str:
    return f"{number:.1f}".rstrip("0").rstrip(".") if number != int(number) else str(int(number))


def refusal_of(data: Dict[str, Any]) -> str:
    """The refusal of a subagent call at the limit, or "" (inside the lock)."""
    found = over(data)
    return say("subagents.deny.limit", spent=shown(found[0]), limit=found[1], command=cli_command()) if found else ""


def call_refusal(root: Path, task: str) -> str:
    """The text that refuses a subagent call (worker, reviewer, mapper) because the task's Credits limit is reached, or "" to let it go on. A helper: it never raises into a hook.
    The task is read first; the lock is taken only when a limit is set."""
    try:
        seen = tasks.read(root, task)
        if not isinstance(seen, dict) or credits_of(seen) is None or not isinstance(seen.get(KEY), dict):
            return ""
        with task_ops.locked(root, task) as data:
            return refusal_of(data)
    except Exception:  # noqa: BLE001
        return ""


def limit_text(root: Path, task: str) -> str:
    """The line the main agent's context gets while the limit is reached (UserPromptSubmit and Stop), or ""."""
    try:
        seen = tasks.read(root, task)
        if not isinstance(seen, dict) or credits_of(seen) is None or not isinstance(seen.get(KEY), dict):
            return ""
        with task_ops.locked(root, task) as data:
            found = over(data)
        return say("subagents.limit.reached", spent=shown(found[0]), limit=found[1], command=cli_command()) if found else ""
    except Exception:  # noqa: BLE001
        return ""


# --- status ---------------------------------------------------------------------------------------


def status_of(data: Dict[str, Any], read: bool = True, running: Optional[List[Dict[str, Any]]] = None, root: Optional[Path] = None, task: str = "") -> Dict[str, Any]:
    """The status of SUBAGENTS-API section 2 (and `running`, the open worker calls, for the commands). Nothing is saved. `read=False`: the stored spend only (the board's row asks often and reads no file).
    `autorun` is "off" or "on" (AUTORUN-API section 2); `picks` are the three picks of the run, kept in the run state; `root` only tells `picks.cost_optimization` of a task that never ran.
    `picked` is what the routing chose for the `auto` picks (`autorun.picked_of`: one small file, read only for a task that has picks); None when it is not known, or without `root` and `task`."""
    from . import autorun

    state = state_of(data)
    if read:
        spent = spent_in(copy.deepcopy({key: data.get(key) for key in (KEY, "session_id", "sessions")}))  # a copy of what `spent_in` looks at: a reader saves nothing
    else:
        cost = state["cost"]
        spent = float(cost.get("nano") or 0) / autorun_spend.NANO if state["counting"] and cost.get("whole") else None  # the row reads no file: a task that has no count yet (or an older one) says nothing, and the page uses the head's number
    limit = state["credits"]
    reached = bool(limit is not None and spent is not None and spent >= limit)
    result: Dict[str, Any] = {
        "review": whole_number((data.get("review") or {}).get("n")) or 0, "workers": state["workers"], "autorun": autorun.run_word(data), "picks": autorun.picks_shown(data, root), "picked": autorun.picked_of(root, task, data) if root is not None and task else None, "credits": limit,
        "spent": spent, "spent_known": spent is not None, "reached": reached,
    }
    if running is not None:
        result["running"] = running
    return result


def status(root: Path, raw_task: str = "") -> Dict[str, Any]:
    task = task_ops.resolve(root, raw_task)
    data = task_ops.read(root, task)
    from . import autorun

    found = status_of(data, running=autorun.open_workers(data), root=root, task=task)
    notes = [] if found["spent_known"] else [say("subagents.status.unknown")]
    return {"task": task, "subagents": found, "notes": notes}


def row_of(data: Dict[str, Any], root: Optional[Path] = None, task: str = "") -> Dict[str, Any]:
    """`agents.subagents` of a row of the board (no `running`; the stored spend, no session file read). `root` and `task`: see `status_of`."""
    return status_of(data, read=False, root=root, task=task)


# --- the person sets the switches ---------------------------------------------------------------


def checked_values(root: Path, review: Any, workers: Any, credits: Any) -> Tuple[Optional[int], Optional[int], Any]:
    """The values of one `set`, every one checked before anything is changed. Raises CommandError (the page shows it)."""
    top = settings(root)["max_workers"]
    number = None
    if review is not None:
        number = whole_number(review)
        high = taskreview.settings(root)["max_n"]
        if number is None or not 0 <= number <= high:
            raise CommandError(say("review.set.range", max=high))
    count = None
    if workers is not None:
        count = whole_number(workers)
        if count is not None and count == 0:
            count = 1  # 0 is taken as off
        if count is None or not 1 <= count <= top:
            raise CommandError(say("subagents.set.workers", max=top))
    limit: Any = KEEP
    if credits is not KEEP:
        if credits is not None:
            limit = whole_number(credits)
            if limit is None or not 0 < limit <= MAX_CREDITS:
                raise CommandError(say("subagents.set.credits", high=MAX_CREDITS))
        else:
            limit = None
    return number, count, limit


def set_by_person(root: Path, raw_task: str = "", review: Any = None, workers: Any = None, credits: Any = KEEP, by: str = "cli", interactive: Optional[bool] = None) -> Dict[str, Any]:
    """A person sets what was given (`review` n, `workers`, `credits`: a whole number, or None for no limit); what was left out stays. No code is typed: all of it can be changed back.
    A closed task is refused. The spend is the task's own, from its start (1.9.2, F9); a new limit does not reset it."""
    task_ops.person("task subagents set", interactive, typed=False)
    number, count, limit = checked_values(root, review, workers, credits)
    task = task_ops.resolve(root, raw_task)
    task_ops.require_open(task_ops.read(root, task))
    if number is not None:
        taskreview.set_by_person(root, task, number, interactive=True)
    if count is not None or limit is not KEEP:
        with task_ops.locked(root, task) as data:
            task_ops.require_open(data)
            found = data.get(KEY) if isinstance(data.get(KEY), dict) else None
            if found is None:
                found = data[KEY] = {"workers": 1, "credits": None, "at": "", "by": "", "cost": whole_cost(data), "reached": None}
            before = state_of(data)
            if count is not None:
                found["workers"] = count
            if limit is not KEEP:
                found["credits"] = limit
            found["at"], found["by"] = utc_now(), "board" if by == "board" else "cli"
            over(data)  # the limit moved: `reached` is true to it now
            after = state_of(data)
            if (before["workers"], before["credits"]) != (after["workers"], after["credits"]):
                task_ops.note(data, "subagents-set", say("subagents.note.set", workers=after["workers"], credits=after["credits"] if after["credits"] is not None else say("subagents.limit.none")))
    data = task_ops.read(root, task)
    from . import autorun

    return {"task": task, "subagents": status_of(data, running=autorun.open_workers(data), root=root, task=task), "next": say("subagents.set.next", command=cli_command())}


def view(root: Path, task: str) -> Dict[str, Any]:
    """`GET /api/subagents?task=T` (SUBAGENTS-API section 4): the steps of the plan with their files, their state (`done`, `running`, `parked`, `not_verified`, `todo`: AUTORUN-API section 3), whether a checkpoint follows each (`check`) and the call that runs each, the checkpoints (AUTORUN-API section 4), the questions (section 5), the worker calls of the run ledger (paired, with their summaries), and the status.
    The ledger is the one the worker calls write; a task that never ran a worker has no calls. A read: nothing is saved."""
    from core.autorunfiles import question_row, questions_of, step_row, steps_of

    from . import autorun, autorun_board

    data = task_ops.read(root, task)
    calls = autorun_board.pairs(root, task)
    for call in calls:
        call.setdefault("summary", "")
        call.setdefault("files_hook_only", False)
    running = {row.get("step"): row.get("call") for row in calls if row.get("result") == "running"}
    steps = [step_row(step, running.get(step["n"])) for step in steps_of(root, task)]
    return {"steps": steps, "checkpoints": taskreview.checkpoints(root, task, data), "questions": [question_row(item) for item in questions_of(root, task) if not item["held"]], "calls": calls, "status": status_of(data, running=autorun.open_workers(data), root=root, task=task)}
