"""autorun on the board (1.8, step 9): what the Start form offers, the checks of a Start request, and the run card. Python computes; the page (`web/autorun.js`) only draws.

  form(...)      the open steps, the models the host lists (the scheduler list is Claude models only), the four spend choices, the defaults of the policy
  options_of()   the picks of a body (`POST /api/autorun/on` act, `POST /api/subagents` with `autorun: true`) checked again, in the shape `autorun.turn_on(options=...)` takes; a pick left out stays out
                 (`autorun.picks_of` makes it `auto` with Harness cost optimization on, and refuses it with the option off)
  card(...)      `autorun.status` plus the run ledger paired by `call`, the steps by state and the questions, for `GET /api/autorun?task=`

The scheduler model is checked here, on the server: with a GPT model (Copilot Fusion may pick one) the worker cannot write files, and a page can send anything.
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from core import ahp, messages
from core.autorunfiles import STEP_SHOWN, blocked_of, ledger_read, open_steps_of, other_way_of, question_row, questions_of, step_row, steps_of

from . import autorun, autorun_spend, task as task_ops, taskreview
from .common import CommandError

CLAUDE = "claude"
MANAGER_FIRST = ("haiku-5.5", "haiku")  # the scheduler is cheap: Claude Haiku 5.5 when the host offers it
WORKER_FIRST = ("sonnet",)
MANAGER_LEVEL = "low"
MANAGER_CONTEXT = "100000"  # the context size the design names for the scheduler (§9); only used when the model offers it
RECENT_S = 24 * 3600  # a stopped run is shown on the task page for a day
ROWS_SHOWN = 300  # the newest rows of the ledger the card lists
TEXT_SHOWN = STEP_SHOWN


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, **values)


def is_claude(model: Dict[str, Any]) -> bool:
    """By the name after the provider: a model of the person's own API key is listed as `anthropic/claude-...` (1.10, Copilot CLI way)."""
    return str(model.get("id") or "").lower().rsplit("/", 1)[-1].startswith(CLAUDE)


def suggested(models: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The models a default is taken from: those of the person's own API key where the list holds any (`thinkfacts.own_key_first`), else all. What the person may pick is not narrowed."""
    from . import thinkfacts  # noqa: PLC0415

    return thinkfacts.own_key_first(models)


def claude_models(models: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [model for model in models if is_claude(model)]


def pick_first(models: List[Dict[str, Any]], words: Any) -> str:
    for word in words:
        for model in models:
            if word in str(model.get("id") or "").lower():
                return str(model["id"])
    return str(models[0]["id"]) if models else ""


def worker_suggestion(models: List[Dict[str, Any]], steps: List[Dict[str, Any]]) -> str:
    """The model the steps name most often (`(model: x)`), else a Claude Sonnet, else the first the host lists. Empty: the host lists none."""
    known = [str(model["id"]) for model in models]
    named = [step["model"] for step in steps if step["model"] in known]
    if named:
        return max(sorted(set(named)), key=named.count)
    return pick_first(claude_models(suggested(models)) or models, WORKER_FIRST)


def slim(model: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": str(model["id"]), "name": str(model.get("name") or model["id"]), "claude": is_claude(model)}


def form(root: Path, task: str, models: List[Dict[str, Any]]) -> Dict[str, Any]:
    """What the Start dialog draws. `problems`: why autorun cannot be switched on now (the dialog says so and offers nothing else)."""
    data = task_ops.read(root, task)
    steps = steps_of(root, task)
    open_steps = open_steps_of(steps)
    limits = autorun.settings(root)
    claude = claude_models(models)
    return {
        "task": task, "problems": autorun.requirements(root, task, data), "total": len(steps),
        "steps": [{"n": step["n"], "text": step["text"][:TEXT_SHOWN], "model": step["model"]} for step in open_steps],
        "models": [slim(model) for model in models], "manager_models": [slim(model) for model in claude],
        "manager_default": pick_first(suggested(claude), MANAGER_FIRST), "worker_default": worker_suggestion(models, steps),
        "compact_percent": limits["compact_percent"], "cost_optimization": autorun.cost_optimization_on(root),
    }


def whole_between(value: Any, low: int, high: int, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise CommandError(say("autorun.board.number", what=what, low=low, high=high))
    return value


def manager_choice(found: Dict[str, Any]) -> Dict[str, Any]:
    """The `message.model` of the scheduler: the thinking level `low` when the model has it, and the context size of the design when it offers one."""
    levels = (found.get("thinking") or {}).get("levels") or []
    level = MANAGER_LEVEL if MANAGER_LEVEL in levels else ""
    size = ahp.context_size(found, MANAGER_CONTEXT) or 0
    return ahp.model_choice(found, level, size)


def options_of(root: Path, body: Dict[str, Any], models: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The `options` of `autorun.turn_on`, from the picks of a body: `main_model` (or the old `manager_model`), `worker_model` (or the old `worker`), `compact_percent` (1 to 95). A pick that is given is
    checked: a main model that is not a Claude model the host lists, a worker model it does not list, a percent out of range raise CommandError (the page shows it). A pick that is left out, or is `auto`, stays out
    of the result: `turn_on` makes it `auto` (Harness cost optimization on) or refuses it by name (off). (The spend limit is the task's: `subagents.py`.)"""
    options: Dict[str, Any] = {}
    asked = body.get("main_model") if body.get("main_model") not in (None, "") else body.get("manager_model")
    wanted = str(asked.get("id") if isinstance(asked, dict) else asked or "").strip()
    if wanted and wanted != autorun.AUTO:
        found = next((model for model in models if model["id"] == wanted), None)
        if found is None:
            raise CommandError(say("autorun.board.model_unknown", model=wanted))
        if not is_claude(found):
            raise CommandError(say("autorun.board.model_claude", model=wanted))
        options["manager_model"] = manager_choice(found)
    asked = body.get("worker_model") if body.get("worker_model") not in (None, "") else body.get("worker")
    default = str(asked.get("default") if isinstance(asked, dict) else asked or "").strip()
    if default and default != autorun.AUTO:
        if default not in [str(model["id"]) for model in models]:
            raise CommandError(say("autorun.board.worker_unknown", model=default))
        options["worker"] = {"default": default}
    percent = body.get("compact_percent")
    if percent is not None and percent != autorun.AUTO:
        options["compact_percent"] = whole_between(percent, autorun.COMPACT_LOW, autorun.COMPACT_HIGH, say("autorun.board.what.percent"))
    return options


# --- the run card ---------------------------------------------------------------------------------------------------


def parse(text: Any) -> Optional[datetime]:
    try:
        found = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    return found if found.tzinfo else found.replace(tzinfo=timezone.utc)


def pairs(root: Path, task: str, since: str = "") -> List[Dict[str, Any]]:
    """The ledger as one row for each worker call: the `start` line and the `end` line with the same `call`, paired in order. A call with no `end` yet is `running`. Rows from before `since` (an earlier run
    of the task) are left out. Oldest first."""
    rows: List[Dict[str, Any]] = []
    open_ones: Dict[Any, Dict[str, Any]] = {}
    ended: Dict[Any, Dict[str, Any]] = {}  # the last row of each call whose `end` line is in: a `reply` line that follows is merged into it
    began = parse(since)
    for line in ledger_read(root, task):
        moment = parse(line.get("at"))
        if began and moment and moment < began:
            continue
        call = line.get("call")
        if line.get("event") == "start":
            row = {"call": call, "step": line.get("step"), "text": str(line.get("text") or "")[:TEXT_SHOWN], "model": str(line.get("model") or ""), "start": line.get("at"), "end": None,
                   "result": "running", "credits": None, "approx": False, "held": 0, "denied": 0, "files": [], "summary": "", "files_hook_only": False}
            open_ones[call] = row
            rows.append(row)
        elif line.get("event") == "end" and call in open_ones:
            row = open_ones.pop(call)
            ended[call] = row
            row.update(end=line.get("at"), result=str(line.get("result") or "done"), credits=line.get("credits"), approx=bool(line.get("approx")), held=int(line.get("held") or 0), denied=int(line.get("denied") or 0),
                       files=[str(item) for item in (line.get("files") or [])][:20], summary=str(line.get("summary") or "")[:300], files_hook_only=bool(line.get("files_hook_only")))
        elif line.get("event") == "reply" and call in ended:
            row = ended[call]
            if not row["summary"]:
                row["summary"] = str(line.get("summary") or "")[:300]
            if row["result"] == "done" and line.get("result") in ("parked", "failed"):
                row["result"] = str(line["result"])
    return rows


def spent_of(root: Path, task: str, data: Dict[str, Any], run: Dict[str, Any], now_spent: Optional[float]) -> Optional[float]:
    """While the run is on: the Credits read now (`status`). When it has stopped: the count the run kept (the nano AIU it had counted)."""
    if run.get("state") == "on":
        return now_spent
    cost = run.get("cost") if isinstance(run.get("cost"), dict) else None
    return float(cost.get("nano") or 0) / autorun_spend.NANO if cost and cost.get("session") else None


def card(root: Path, task: str) -> Dict[str, Any]:
    """The run card of the task page: `autorun.status`, the steps by state, the steps the ledger lists, the questions, and the words for the reason a run stopped. `show`: the page draws the card (on, or stopped in the last day)."""
    found = autorun.status(root, task)
    task = found["task"]
    data = task_ops.read(root, task)
    run = autorun.state_of(data)
    steps = steps_of(root, task)
    now = datetime.now(timezone.utc)
    rows = pairs(root, task, str(run.get("started_at") or ""))
    running = [row for row in rows if row["result"] == "running"]
    open_call = running[0] if running else None  # the first one that is open (`current`); `running` lists them all
    open_left = open_steps_of(steps)
    pick = next((step for step in steps if open_call and step["n"] == open_call["step"]), None) or (open_left[0] if open_left else None)
    asked = questions_of(root, task)
    questions = [item for item in asked if not item["held"]]  # (autorun fence) a `[held: ...]` line is no question to answer: the blocked steps are listed on their own
    opened = data.get("status") == "open"
    blocked = [dict(item, ask=say("autorun.blocked.ask", n=item["step"], tool=item["tool"], command=item["command"]) if item["whole"] and opened else "") for item in blocked_of(root, task, data)]
    stopped = copy.deepcopy(run.get("stopped")) if isinstance(run.get("stopped"), dict) else None
    if stopped:
        stopped["text"] = say(f"autorun.why.{stopped.get('why') or 'done'}")
        stopped.setdefault("detail", "")  # `text` (plain words) and `detail` stand beside `why` (AUTORUN-API section 7)
    ended = parse((stopped or {}).get("at"))
    on = found["autorun"] in autorun.LIVE  # `questions` counts as on for the page
    calls = {row["step"]: row["call"] for row in running}
    budget = found["budget"]
    cps = taskreview.checkpoints(root, task, data)
    here = taskreview.current(cps)
    checkpoint = dict(here, review=here["n"] if here["kind"] == "review" else 0) if here is not None else None  # `review` is what the page's check row reads: n, or 0 for a self-check
    return {
        "task": task, "autorun": found["autorun"], "has_run": bool(run.get("started_at")), "show": bool(run.get("started_at")) and (on or (opened and bool(blocked)) or (ended is not None and (now - ended).total_seconds() < RECENT_S)),
        "done": found["steps_done"], "parked": found["parked"], "dropped": found["dropped"], "left": len(open_left), "total": found["steps_total"],
        "current": {"n": pick["n"], "text": pick["text"][:TEXT_SHOWN], "model": pick["model"]} if pick and on else None,
        "parallel": found["parallel"], "running": [{"n": row["step"], "text": row["text"], "model": row["model"], "call": row["call"]} for row in running] if on else [],
        # 1.9.7: budget_add, an old run's own limit, stops counting once the task has a limit of its own (autorun.own_budget)
        "spent": spent_of(root, task, data, run, found["spent_credits"]), "budget_add": budget.get("add_credits") if budget and found["task_credits"] is None else None, "task_credits": found["task_credits"], "cost_readable": found["cost_readable"],
        "pushed": found["pushed"], "relay": (found["relay"] or {}).get("count", 0), "pits": found["pits"],
        "warnings": [str(item) for item in found["warnings"]], "start": run.get("start") if isinstance(run.get("start"), dict) else None, "notes": found["notes"],
        "steps": [dict(step_row(step, calls.get(step["n"]) if on else None), text=step["text"][:TEXT_SHOWN]) for step in steps], "questions": [question_row(item) for item in questions],
        "checkpoint": checkpoint, "questions_open": found["questions_open"], "questions_total": len(questions), "questions_file": "QUESTIONS.md" if questions else "",
        "stopped": stopped, "stopping": autorun.stopping(data), "blocked": blocked, "blocked_other": other_way_of(root, task, data, str(run.get("started_at") or "")), "rows": rows[-ROWS_SHOWN:], "rows_cut": max(0, len(rows) - ROWS_SHOWN), "as_of": now.isoformat(),
    }
