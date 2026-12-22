"""autorun (beta): the default agent only schedules; a worker does one TODO step at a time, and a fact says when the run stops.

It is a mode of a task, not an agent. A person turns it on (`task autorun on`, or the board): the plan is approved, TODO.md has
open steps, and the person made three picks: the main model, the worker model and the compact percent (with Harness cost optimization on, a pick left out is "auto": the
model routing decides). No code is typed. Independent checks may be off (the checkpoints are then self-checks). The task's Credits limit is its own (or none). From then on the default agent calls the worker for each
open step. The Stop hook is the second layer: when the agent stops early it is pushed on (or lets the board relay it).

Everything is told from facts, by code; nothing here asks a model, and nothing uses the runtime's "ask". A run stops only for:

  done      no open step, the questions are answered, the checks passed, and the promote plan is made (or there is nothing to promote)
  budget    the Credits limit of the task was reached (`subagents.py`; a run switched on before that had its own limit in `.task/autorun.json`, still read)
  integrity a guardrail file is not what the person accepted (`integrity.py`; a check that cannot run counts), or PLAN.md is no longer the version the person approved
  person    a person turned it off (the board writes it too)
  agent     the agent said going on would do harm (`task autorun off --reason ...`)
  error     the board could not wake the agent several times in a row (the board writes it)

There is no time limit and no step limit. What used to stop a run now parks and asks: `max_stalls` rounds in a row with nothing moved park the step the run is on, a checkpoint whose checks are used up is
parked (`review.parked_at`), and a handoff parks the step it belongs to. Each writes a question in QUESTIONS.md and the run goes on. When no step can move and questions are open, the run is in the
questions state (`to_questions`): the agent may stop, the board does not wake it, and `answer` (the board's `POST /api/autorun/answers`, `harness task autorun answer`) writes the answers, opens the parked steps again and
puts the run back to `on` with the same picks. Steps that were done while a step they depend on was parked carry `(needs: N)` (`steps_of`); the harness never removes the note: once N is done or dropped, `next_text` tells the agent to check the step against N's
result and remove the note itself (one line in LOG.md). A dropped step (`- [-] ... (dropped: why)`, written after the person said so) is neither open, nor done, nor parked. The whole check waits while a step is `[?]` or a done step still carries `(needs:)`. The old words `plan`, `review`, `handoff`, `stalled`, `time` and `steps` stay in `REASONS` only to read old records.

Nothing is promoted on the way: at the end the agent makes the promote plan and stops; the person reads one diff and approves once.
The state is in the task (`autorun`), so another session that picks the task up goes on with the same count.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from core import approval, config, messages, tasks
from core.autorunfiles import (  # noqa: F401 - the file-level helpers live in core (the gate uses them too); kept here under the same names
    HELD_SHOWN, LEDGER_FILE, MODEL, PLACEHOLDER, QUESTION, QUESTIONS_FILE, STEP, STEP_SHOWN, TALLY_FILE,
    ANSWERED_KEY, answered_ids, append_question, call_row, counts_answered, ledger_append, ledger_read, loose_ticks, one_line, open_call, open_steps_of, park_held_call, park_step, questions_of, reopen_step, set_answers, state_dir, steps_of, tally_add, tally_name,
    tally_of, worker_call_of, asks_person, blocked_of, close_held, OTHER_WAY,
)
from core.paths import cli_command, utc_now
from core.state import atomic_write

from . import autorun_spend, readers, subagents, subcalls, subpick, task as task_ops, taskreview, tasksnap
from .common import CommandError, StateRefused

RELAY_DEFAULTS = {"grace_seconds": 15, "backoff": [60, 300, 900], "max_errors": 3}
DEFAULTS: Dict[str, Any] = {"max_stalls": 3, "stop_cap": 8, "compact_percent": 70, "stale_minutes": subcalls.STALE_MINUTES, "relay": RELAY_DEFAULTS}
STOPS = ("done", "budget", "integrity", "person", "agent", "error", "blocked")  # `blocked` (autorun fence): nothing can move and the steps left wait for calls only the person could approve  # the only reasons a run stops for now
OLD_REASONS = ("plan", "review", "handoff", "stalled", "time", "steps")  # old records only
REASONS = STOPS + OLD_REASONS
CONFIG_FILE = "autorun.json"
AUTO = "auto"  # a pick left to the model routing: stored when Harness cost optimization is on and the person gave none
PICKS = ("main_model", "worker_model", "compact_percent")  # the field names of AUTORUN-API section 2
COMPACT_LOW, COMPACT_HIGH = 1, 95
LIVE = tasks.AUTORUN_LIVE  # the run states of a run that has not ended: `questions` waits for the person's answers (`to_questions`); one definition, in core (the gate reads core only)


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, command=cli_command(), **values)


def settings(root: Path) -> Dict[str, Any]:
    found = config.policy_or_empty(root, "task").get("autorun") or {}
    if not isinstance(found, dict):
        found = {}
    result: Dict[str, Any] = {key: config.whole(found.get(key), value) for key, value in DEFAULTS.items() if key != "relay"}
    result["stale_minutes"] = max(1, result["stale_minutes"])
    relay = found.get("relay") if isinstance(found.get("relay"), dict) else {}
    backoff = relay.get("backoff")
    result["relay"] = {
        "grace_seconds": config.whole(relay.get("grace_seconds"), RELAY_DEFAULTS["grace_seconds"]),
        "backoff": [item for item in backoff if isinstance(item, int) and not isinstance(item, bool)] if isinstance(backoff, list) and backoff else list(RELAY_DEFAULTS["backoff"]),
        "max_errors": config.whole(relay.get("max_errors"), RELAY_DEFAULTS["max_errors"]),
    }
    return result


def config_of(root: Path, task: str) -> Dict[str, Any]:
    """`<task>/.task/autorun.json`. A missing or broken file is {}: no worker list, no spend limit, no pit stop."""
    try:
        found = json.loads((state_dir(root, task) / CONFIG_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def state_of(data: Dict[str, Any]) -> Dict[str, Any]:
    found = data.get("autorun")
    return found if isinstance(found, dict) else {}


def is_on(data: Dict[str, Any]) -> bool:
    return state_of(data).get("state") == "on"


def is_live(data: Dict[str, Any]) -> bool:
    """A run that has not ended: on, or waiting for answers."""
    return state_of(data).get("state") in LIVE


def wants_promote(root: Path, task: str, data: Dict[str, Any]) -> bool:
    """Is there a result that goes back into a target repository?"""
    if not data.get("target_mode"):
        return False
    return any("/" in key and not tasks.is_manual(key) for key, _path in task_ops.dev_files(root, task)) or bool(data.get("deletes"))  # DEV/_server/: a script run on a server


def progress(root: Path, task: str, data: Dict[str, Any], info: Dict[str, Any]) -> List[Any]:
    """What must move for a push to count: steps ticked or parked, checks used, passes, the promote state, the rounds of every checkpoint (an earlier checkpoint's check moves nothing in `info`), the checkpoints parked."""
    steps = steps_of(root, task)
    return [len([step for step in steps if step["done"]]), len([step for step in steps if step["parked"]]), len([step for step in steps if step.get("dropped")]), len([step for step in steps if step.get("needs")]), info["checks_used"], info["passes"], (data.get("promote") or {}).get("state", "none"),
            len(taskreview.state_of(data)["rounds"]), len(taskreview.parked_of(data))]


def credits_spent(root: Path, task: str, data: Dict[str, Any]) -> Optional[float]:
    """Credits this run has spent, read from the events of the session. None: cannot be read, so the limit does not stop the run.
    It moves `autorun.cost` forward in `data`: a hook holds the task lock, so it is saved there; `status` does not save it (it just reads again from the stored byte)."""
    return autorun_spend.credits_spent(data)


# --- the run ledger: one line when a worker call starts, one when it ends ---------------------------


# --- a person turns it on, anyone turns it off ----------------------------------------------------


NEED_WORDS = {  # the words of a need: the terminal's, the board's (no command; the round's has none in either)
    "plan": ("autorun.need.plan", "autorun.page.need.plan"), "approval": ("autorun.need.approval", "autorun.page.need.approval"),
    "todo": ("autorun.need.todo", "autorun.page.need.todo"), "round": ("autorun.need.round", "autorun.need.round"),
    "conn": ("autorun.need.conn", "autorun.page.need.conn"),
}
NEED_WORDS_LINE = ("autorun.need.conn.line", "autorun.page.need.conn.line")  # `conn` with no readable `Connections:` line: the plan does not say which connections it uses


def needs(root: Path, task: str, data: Dict[str, Any]) -> List[str]:
    """What is missing before autorun can be turned on, as codes (1.9.2, F4): `plan` (none written), `approval` (not approved, or changed since), `todo` (nothing to run: `has_work`), `round` (promoted already). Empty when it can."""
    found = []
    if not tasks.plan_digest(root, task):
        found.append("plan")
    elif not tasks.plan_approved(root, task, data):
        found.append("approval")
    if not has_work(root, task, data):
        found.append("todo")
    if (data.get("promote") or {}).get("state") in ("done", "partial"):
        found.append("round")
    from . import planconns  # noqa: PLC0415 - only a task that asks whether autorun can start reads its plan's connections (`task list` loads this module and stays light)

    if "plan" not in found and (planconns.read(root, task)["state"] not in ("ok", "none") or planconns.closed(root, task, data)):  # no readable `Connections:` line, or a name on it that is not open
        found.append("conn")
    return found


def has_work(root: Path, task: str, data: Dict[str, Any]) -> bool:
    """Would a run have something to do (`can_move`)? The files are walked only when no step is open; a promoted task's checks are history."""
    if open_steps_of(steps_of(root, task)):
        return True
    return (data.get("promote") or {}).get("state") not in ("done", "partial") and can_move(root, task, data, taskreview.summary(root, task, data))


def requirements(root: Path, task: str, data: Dict[str, Any], page: bool = False) -> List[str]:
    """Why autorun cannot be turned on now. Empty when it can. `page` (1.9.2, F4): the words for the board, which names no command (the agent writes the plan; the person approves it on the page); without it the
    words of the terminal, which do."""
    from . import planconns  # noqa: PLC0415 - see needs()

    name = task_ops.name_of(task)
    conns = ", ".join(planconns.closed(root, task, data))
    return [say((NEED_WORDS_LINE if code == "conn" and not conns else NEED_WORDS[code])[1 if page else 0], name=name, task=task, conns=conns) for code in needs(root, task, data)]


def refusal_of(root: Path, task: str, data: Dict[str, Any], page: bool = False) -> Optional[CommandError]:
    """The refusal of a switch-on that lacks something, or None. `needs` on it: the codes, for a page that offers the way (`ask_text`)."""
    found = needs(root, task, data)
    if not found:
        return None
    error = CommandError(say("autorun.cannot") + "\n" + "\n".join(f"- {text}" for text in requirements(root, task, data, page)))
    error.needs = found  # type: ignore[attr-defined]
    return error


def ask_text(found: List[str], line_missing: bool = False) -> str:
    """What the board's button says to the agent when autorun lacks a plan or a step (1.9.2, F4); "" when the agent cannot supply what is missing (the approval is the person's, a promoted round is a new round)."""
    if "plan" in found:
        return say("autorun.page.ask.plan")
    if "todo" in found:
        return say("autorun.page.ask.todo")
    if "conn" in found and line_missing:
        return say("autorun.page.ask.conn")  # the plan has no readable `Connections:` line: the agent writes it. A name that is not open is the person's to open ("Open connections")
    return ""


def pick_id(found: Any) -> str:
    """The model id of a pick: a string, or the dict of a `message.model` choice (`{"id": ...}`). "" when there is none."""
    return str(found.get("id") if isinstance(found, dict) else found or "").strip()


def picks_of(root: Path, options: Dict[str, Any]) -> Dict[str, Any]:
    """The `options` of `turn_on` with the three picks complete (AUTORUN-API section 2). Harness cost optimization on (`thinkfacts.mode` is `harness`): a pick left out is `auto`. Off (`me`):
    every pick left out is refused, with the names of all that are missing (`subagents.deny.picks`). `auto` given by hand counts as left out in mode `me`. The percent is 1 to 95."""
    cost_optimization = cost_optimization_on(root)
    made = dict(options)
    if isinstance(options.get("manager_model"), str) and options["manager_model"].strip():
        made["manager_model"] = {"id": options["manager_model"].strip()}  # the terminal gives an id; the board gives the `message.model` choice
    if isinstance(options.get("worker"), str) and options["worker"].strip():
        made["worker"] = {"default": options["worker"].strip()}
    options = made
    worker = options.get("worker") if isinstance(options.get("worker"), dict) else {}
    given = {"main_model": pick_id(options.get("manager_model")), "worker_model": pick_id(worker.get("default")), "compact_percent": options.get("compact_percent")}
    percent = given["compact_percent"]
    if percent is not None and percent != AUTO and (isinstance(percent, bool) or not isinstance(percent, int) or not COMPACT_LOW <= percent <= COMPACT_HIGH):
        raise CommandError(say("autorun.board.number", what=say("autorun.board.what.percent"), low=COMPACT_LOW, high=COMPACT_HIGH))
    if not cost_optimization:  # `auto` by hand is no pick when the person chooses
        given = {name: None if value == AUTO else value for name, value in given.items()}
    missing = [name for name in PICKS if given[name] in ("", None)]
    if missing and not cost_optimization:
        raise CommandError(say("subagents.deny.picks", missing=", ".join(missing)))
    if given["main_model"] in ("", None, AUTO):
        made["manager_model"] = {"id": AUTO}
    if given["worker_model"] in ("", None, AUTO):
        made["worker"] = {"default": AUTO}
    if given["compact_percent"] in ("", None, AUTO):
        made["compact_percent"] = AUTO
    return made


def subpick_rules(root: Path) -> Dict[str, Any]:
    from . import thinkfacts  # it imports the relay, which imports this module

    return thinkfacts.rules(root)


def workers_ran(root: Path, task: str, data: Dict[str, Any]) -> List[Any]:
    """The models of every worker of this run, ended ones too (the floor of a reviewer, `subpick.reviewer`)."""
    run = data.get("autorun") if isinstance(data.get("autorun"), dict) else {}
    since = str(run.get("started_at") or "")
    return [row.get("model") for row in ledger_read(root, task) if row.get("event") == "start" and row.get("model") and str(row.get("at") or "") >= since]


def model_for_step(root: Path, task: str, step: Optional[Dict[str, Any]]) -> str:
    """The model a worker call for this step has to name, or "": with `auto` the routing's pick for it (`subpick.for_step`), else the step's own `(model: x)`, else the person's own worker default. "" when no model is known."""
    made = config_of(root, task)
    worker = made.get("worker") if isinstance(made.get("worker"), dict) else {}
    default = str(worker.get("default") or "")
    picked = made.get("picked")
    if default == AUTO:
        return subpick.for_step(picked, step, subpick_rules(root))["model"] if isinstance(picked, dict) else ""
    named = str((step or {}).get("model") or "")  # the person's own picks: the step's own model wins over the worker default (`admit` allows it: the steps' models are in `allowed`)
    allowed = [str(item) for item in (worker.get("allowed") or [])]
    return named if named and (not allowed or named in allowed) else default


def model_for_first_step(root: Path, task: str) -> str:
    """The model the worker of the first open step has to name (`model_for_step`), or "": the line of every prompt of a run names it, so the first call of a turn the person started
    (before any push) passes it too. 2026-12-18: that call came before any push in five real runs, and three named no model."""
    found = open_steps_of(steps_of(root, task))
    return model_for_step(root, task, found[0]) if found else ""


def model_for_reviewer(root: Path, task: str, data: Dict[str, Any]) -> str:
    """The model a reviewer call has to run on at least while the routing's picks hold (`subpick.reviewer`), or "" (the person picked the models, or nothing was picked)."""
    made = config_of(root, task)
    picked = made.get("picked")
    if not isinstance(picked, dict) or str((made.get("worker") or {}).get("default") or "") != AUTO:
        return ""
    return subpick.reviewer(picked, workers_ran(root, task, data), subpick_rules(root))["model"]


def with_model(text: str, model: str, key: str) -> str:
    return text + say(key, model=model) if model else text


def reviewer_refusal(root: Path, task: str, data: Dict[str, Any], given: Dict[str, Any], filled: Dict[str, Any]) -> Optional[str]:
    """A reviewer is called: it names the strong model (`subpick.REVIEWER_TIER`) or a stronger one, and at least the model of every worker of the run (`subpick.reviewer`). 1.9.6 (Q10): this holds
    with autorun off too, and routing never lowers it (the person's own models, mode `me`, are not looked at). None: let it through. A call that names no model is let through with the model it
    has to run on put in `filled["model"]`: the hook fills it in (`modifiedArgs`), so the agent is never refused for leaving it out (before, three real runs of five were refused once at their first call)."""
    if is_on(data):
        made = config_of(root, task)
        picked = made.get("picked")
        if not isinstance(picked, dict) or str((made.get("worker") or {}).get("default") or "") != AUTO:
            return None
    else:
        from . import thinkfacts  # it needs this module

        picked = thinkfacts.live_picks(root, data)
        if not isinstance(picked, dict):
            return None
    held = subpick_rules(root)
    wanted = subpick.reviewer(picked, workers_ran(root, task, data) if is_on(data) else [], held)
    model = str((given or {}).get("model") or "")
    if wanted["model"] and not model:
        filled["model"] = model = wanted["model"]
    if not subpick.fits(model, wanted, held, True):
        return say("autorun.deny.reviewer_model", model=model, wanted=wanted["model"])
    return None


def picks_stored(made: Dict[str, Any], cost_optimization: bool) -> Dict[str, Any]:
    """The picks as the status shows them (AUTORUN-API section 2): `{main_model, worker_model, compact_percent, cost_optimization}` from what `.task/autorun.json` holds."""
    manager = made.get("manager_model") if isinstance(made.get("manager_model"), dict) else {}
    worker = made.get("worker") if isinstance(made.get("worker"), dict) else {}
    percent = made.get("compact_percent")
    return {"main_model": pick_id(manager) or None, "worker_model": str(worker.get("default") or "") or None, "compact_percent": percent if percent is not None else None, "cost_optimization": cost_optimization}


def config_for(options: Dict[str, Any], steps: List[Dict[str, Any]], limits: Dict[str, Any], budget: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """What `.task/autorun.json` holds. The allowed workers are the default and every `(model: x)` of the steps, so the person's picks are the approval. A worker pick of `auto` allows any model
    (the routing picks it), and a compact percent of `auto` is kept as it is."""
    worker = options.get("worker") if isinstance(options.get("worker"), dict) else {}
    default = str(worker.get("default") or "")
    allowed: List[str] = []
    for model in [] if default == AUTO else [default, *[str(item) for item in (worker.get("allowed") or [])], *[step["model"] for step in steps]]:
        if model and model not in allowed:
            allowed.append(model)
    manager = options.get("manager_model") if isinstance(options.get("manager_model"), dict) else {}
    percent = options.get("compact_percent")
    return {
        "schema_version": 1, "manager_model": manager, "worker": {"default": default, "allowed": allowed},
        "compact_percent": AUTO if percent == AUTO else config.whole(percent, limits["compact_percent"]) if percent is not None else limits["compact_percent"],
        "budget": budget,
        **({"picked": options["picked"]} if isinstance(options.get("picked"), dict) else {}),  # what the routing picked for the `auto` picks when the board started the run (`subpick.picks`)
    }


def turn_on(
    root: Path, raw_task: str = "", interactive: Optional[bool] = None, force: bool = False, options: Optional[Dict[str, Any]] = None, page: bool = False,
) -> Dict[str, Any]:
    """A person switches it on: three picks, no code (AUTORUN-API section 2). `options` (the board and the terminal): `manager_model` (a model id, or the `message.model` choice dict), `worker` (`{default}`),
    `compact_percent`. A pick left out is `auto` with Harness cost optimization on, a refusal naming it with the option off (`picks_of`). The spend limit is the task's (`subagents.py`): nothing is
    asked here. How many workers run at once is the task's switch too (`task subagents set --workers N`): this run reads it at every worker call. Independent review may be 0. A run that is live (`on`, `questions`) is refused: it is not started again."""
    task_ops.person("task autorun on", interactive, typed=False)
    task = task_ops.resolve(root, raw_task)
    data = task_ops.read(root, task)
    task_ops.require_open(data)
    if is_live(data):
        raise CommandError(say("autorun.on.live", name=task_ops.name_of(task)))  # a run that goes on is not started again: it would reset its counts and picks
    options = picks_of(root, options if isinstance(options, dict) else {})
    from . import tasklife  # it needs this module

    tasklife.require_idle(root, data, "task autorun on", force)
    refused = refusal_of(root, task, data, page)  # `page`: the board asks (F4): its words name no command
    if refused is not None:
        raise refused
    limits = settings(root)
    steps = steps_of(root, task)
    open_steps = open_steps_of(steps)
    workers = subagents.workers_of(data)
    made = config_for(options, steps, limits, None)
    limit = subagents.credits_of(data)  # the spend limit is the task's (`harness task subagents set --credits N`): autorun asks none of its own
    picks = picks_stored(made, cost_optimization_on(root))
    with task_ops.locked(root, task) as again:
        task_ops.require_open(again)
        if is_live(again):
            raise CommandError(say("autorun.on.live", name=task_ops.name_of(task)))
        if requirements(root, task, again):
            raise CommandError(say("autorun.changed"))
        if answered_ids(again) is None:  # an old task: the lines the person answered before the record was kept are written down now, while no run is live (a person is switching it on)
            again[ANSWERED_KEY] = [item["id"] for item in questions_of(root, task, again) if item["answered"]]
        now = datetime.now(timezone.utc)
        atomic_write(state_dir(root, task) / CONFIG_FILE, made)
        before = state_of(again)  # worker calls that run now (the workers switch, no autorun yet) go on, with their numbers and the files they hold
        kept_calls = {key: call for key, call in subcalls.valid(before.get("calls")).items()}
        kept_claims = dict(before.get("claims")) if kept_calls and isinstance(before.get("claims"), dict) else {}
        kept_number = int(before.get("worker_calls") or 0) if kept_calls else 0
        again["autorun"] = {
            "state": "on", "started_at": now.isoformat(),
            "steps": 0, "max_stalls": limits["max_stalls"],
            "stalls": 0, "progress": None, "stopped": None, "calls": kept_calls, "claims": kept_claims,
            "in_row": 0, "relay_wanted": "", "pit": None, "worker_calls": kept_number, "calls_since_tick": 0, "tick_progress": None, "errors": 0,
            "relay": {"count": 0, "next_at": "", "last": ""}, "cost": autorun_spend.fresh_cost(again), "pits": 0, "warnings": [],
            "picks": picks,
        }
        tasklife.resume_in(again)
        task_ops.note(again, "autorun-on", say("autorun.note.on", steps=len(open_steps)))
    return {
        "task": task, "autorun": "on", "open_steps": len(open_steps), "credits": limit, "workers": workers,
        "picks": picks, "next": say("autorun.on.next"),
    }


def warnings_of(run: Dict[str, Any]) -> List[str]:
    """The lines of the run card (`warnings`). 1.9.16 (work PC, 2026-12-08): a run the person switched off while its Start order waited for a busy chat went on saying "Waiting for the chat to be free ... the
    run starts when it is" under "Autorun stopped". A `waiting-...` line is true only while the run is on: any other run does not show it (a record written before this keeps it; it is not read)."""
    found = [str(item) for item in run.get("warnings") or []]
    return found if run.get("state") == "on" else [item for item in found if not item.startswith("waiting-")]


def stop_in(data: Dict[str, Any], why: str, detail: str = "") -> None:
    """The run ends with `why` (one of `STOPS`; the old words are refused for a new stop). A `detail` that `fact_reason` kept for this stop (the guardrail files) is used when none is given."""
    if why not in STOPS:
        raise ValueError(f"unknown autorun stop reason: {why}")
    run = state_of(data)
    kept = str(run.pop("why_detail", "") or "")
    detail = detail or kept
    run.update(state="off", stopped={"why": why, "detail": detail, "at": utc_now()})
    run["warnings"] = warnings_of(run)  # 1.9.16: a run that is off waits for nothing
    data["autorun"] = run
    task_ops.note(data, "autorun-off", say("note.detail", what=say(f"autorun.why.{why}"), detail=detail) if detail else say(f"autorun.why.{why}"))


HALT_AGENTS = 500  # ids of the subagents started after a halt was lifted


def halt(root: Path, task: str, on: bool = True) -> Any:
    """K1 (walk of 2026-12-21): the person pressed a Stop (the chat's, or the run card's). Copilot CLI stops the main chat's turn only: a worker that runs goes on. While the halt stands, every tool call of a
    subagent of the task is refused (`halted`) and the refusal asks the extension to cancel the session's running subagents; a worker that ends now is recorded `stopped`, not `done`. `on=False` lifts it (`lift`).
    Returns what the task held before (`restore` puts it back). A helper: it never raises."""
    try:
        with task_ops.locked(root, task) as data:
            before = data.get("halt")
            if on:
                data["halt"] = {"at": utc_now()}
            else:
                lift(data)
            return before
    except Exception:  # noqa: BLE001
        return None


def restore(root: Path, task: str, before: Any) -> None:
    """The stop did not go out: the halt is what it was before (`halt` returned it). A helper: it never raises."""
    try:
        with task_ops.locked(root, task) as data:
            if before is None:
                data.pop("halt", None)
            else:
                data["halt"] = before
    except Exception:  # noqa: BLE001
        pass


def lift(data: Dict[str, Any]) -> None:
    """The person started again (a new turn of the main chat, the task picked up in a chat): the subagents started from now on run. The ones that ran before the stop stay refused (`halted`): a worker still
    thinking when the person typed must not write once its next call comes."""
    found = data.get("halt")
    if not isinstance(found, dict):
        data.pop("halt", None)  # an old mark (a time): nothing to keep
        return
    if not found.get("lifted"):
        found["lifted"] = utc_now()
        found["fresh"] = []


def note_fresh(data: Dict[str, Any], agent_id: str) -> None:
    """A subagent started after the halt was lifted: it is not one the person stopped."""
    found = data.get("halt")
    if isinstance(found, dict) and found.get("lifted") and agent_id:
        found["fresh"] = ([item for item in found.get("fresh") or [] if item != agent_id] + [agent_id])[-HALT_AGENTS:]


def standing(data: Dict[str, Any]) -> bool:
    """The person stopped the run and has not started again."""
    found = data.get("halt")
    return bool(found) and not (isinstance(found, dict) and bool(found.get("lifted")))


def stopping(data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The person pressed Stop and a worker has not ended yet: `{"step"}`, the step of the oldest one (None: the call names none). None: nothing is ending."""
    ending = open_workers(data) if standing(data) else []
    return {"step": ending[0].get("step")} if ending else None


def halt_shown(data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The person's last Stop, for the task page: `at`, `lifted` (when they started again, or "") and `stopping`. A worker's card in Live that ended between the two was stopped by the person, it did not fail."""
    found = data.get("halt")
    if not isinstance(found, dict) or not found.get("at"):
        return None
    return {"at": str(found["at"]), "lifted": str(found.get("lifted") or ""), "stopping": stopping(data) is not None}


def halted(data: Dict[str, Any], agent_id: str = "") -> bool:
    """Is a subagent's call (`agent_id`: its id, when the host gives one) one the person stopped? A standing halt stops every one. A lifted one stops only a subagent with an id that did not start after it
    (a subagent with no id cannot be told apart: it runs), however long its last call took."""
    if standing(data):
        return True
    found = data.get("halt")
    return isinstance(found, dict) and bool(agent_id) and agent_id not in (found.get("fresh") or [])


def end_halted(root: Path, task: str) -> None:
    """The person stopped the run: its open worker and mapper calls are over (`stopped`). A subagent the extension cancels has no SubagentStop on Copilot CLI (rig, 2026-12-21), so without this its call stays
    open and the worker of the next run is refused as "still running". Called at the first refused call, and when the person starts again. A helper: it never raises."""
    from . import readers

    ended: List[Dict[str, Any]] = []
    try:
        seen = tasks.read(root, task)
        if not has_calls(seen) and not readers.open_count(seen):
            return
        with task_ops.locked(root, task) as data:
            run = data.get("autorun")
            if isinstance(run, dict):
                calls = calls_of(run)
                ended = [found for found in (subcalls.finish(calls, key, "halt", "stopped") for key in list(subcalls.valid(calls))) if found is not None]
                release(run, [call.get("n") for call in ended])
            if readers.open_count(data):
                readers.calls_in(data).clear()
    except Exception:  # noqa: BLE001
        return
    for call in ended:
        write_end(root, task, call, reply=False)


def stop_at_limit(root: Path, task: str) -> str:
    """The task's Credits limit is reached (`subagents.py`): a run that is on ends, with the reason `budget`. Returns what the agent is told of the blocked steps, "" when it ended nothing or none is blocked.
    A helper: it never raises into a hook."""
    try:
        seen = tasks.read(root, task)
        if seen is None or not is_on(seen):
            return ""
        with task_ops.locked(root, task) as data:
            if is_on(data):
                stop_in(data, "budget")
                return blocked_text(root, task, data)
    except Exception:  # noqa: BLE001
        pass
    return ""


def joined(*texts: str) -> str:
    return "\n\n".join(text for text in texts if text)


def turn_off(root: Path, raw_task: str = "", reason: str = "", interactive: Optional[bool] = None) -> Dict[str, Any]:
    """Anyone may turn it off. From a terminal it is the person; otherwise it is the agent saying that going on would do harm, and it must say why."""
    task = task_ops.resolve(root, raw_task)
    by_person = approval.is_person(interactive)
    if not by_person and not reason.strip():
        raise CommandError(say("autorun.off.reason"))
    with task_ops.locked(root, task) as data:
        if not is_live(data):
            raise CommandError(say("autorun.off.not_on", name=task_ops.name_of(task)))
        stop_in(data, "person" if by_person else "agent", reason.strip())
        left = "" if by_person else blocked_text(root, task, data)  # the person is at the board or the terminal, which lists them
    return {"task": task, "autorun": "off", "next": joined(say("autorun.off.next.person" if by_person else "autorun.off.next.agent"), left)}


def checked_answers(asked: List[Dict[str, Any]], answers: Any) -> List[Tuple[str, str]]:
    """`[(id, text)]` of the answers of a request: each `{id, option}` (the number of one of the question's options, counted from 0; the text is its label, or `<label>: <text>` when `text` is given too) or `{id, text}`. Raises CommandError for a body that is
    no list, an answer with no id or neither pick, an option the question does not have, an id twice. Whether the id exists and is still open is for `set_answers`."""
    if not isinstance(answers, list) or not answers:
        raise CommandError(say("autorun.answer.none"))
    by_id = {item["id"]: item for item in asked}
    picked: List[Tuple[str, str]] = []
    for found in answers:
        name = str(found.get("id") or "").strip() if isinstance(found, dict) else ""
        if not name:
            raise CommandError(say("autorun.answer.bad"))
        if any(name == other for other, _text in picked):
            raise CommandError(say("autorun.answer.twice", id=name))
        option, text = found.get("option"), found.get("text")
        if isinstance(option, int) and not isinstance(option, bool):
            options = (by_id.get(name) or {}).get("options") or []
            if not 0 <= option < len(options):
                if name in by_id:
                    raise CommandError(say("autorun.answer.option", id=name, option=option))
                picked.append((name, ""))  # an unknown id is refused with its own words below
                continue
            label = str(options[option]["label"])
            picked.append((name, f"{label}: {text.strip()}" if isinstance(text, str) and text.strip() else label))  # a pick with words of its own keeps both
        elif isinstance(text, str) and text.strip():
            picked.append((name, text.strip()))
        else:
            raise CommandError(say("autorun.answer.bad"))
    return picked


def reopen_answered(root: Path, task: str, data: Optional[Dict[str, Any]] = None) -> List[int]:
    """The steps of TODO.md that were parked (`[?]`) and whose questions are all answered (there is at least one: a step with no question has nothing to answer) go back to `[ ]`. Returns their numbers."""
    asked = questions_of(root, task, data)
    opened: List[int] = []
    for step in steps_of(root, task):
        own = [item for item in asked if item["step"] == step["n"] and item["checkpoint"] is None and not item["held"]]  # (autorun fence) a `[held: ...]` line is no question: alone it keeps the step parked (blocked)
        if step["parked"] and own and not any(item["open"] for item in own) and reopen_step(root, task, step["n"]):
            opened.append(step["n"])
    return opened


def asked_by_person(root: Path, data: Dict[str, Any]) -> bool:
    """1.9.13: did the person's own words start the turn the task's chat is in (the prompt `handler.on_user_prompt` kept)? A text of the board (an autorun relay, an approval, a Stop reason) is not. No record: False."""
    try:
        from core.state import read_state, state_path

        surface, session_id = str(data.get("surface") or "vscode"), str(data.get("session_id") or "")
        if not session_id:
            return False
        head = ((read_state(state_path(root, surface, session_id), surface, session_id).get("modules") or {}).get("task") or {}).get("prompt") or {}
        return head.get("by") == "person" and not head.get("pushed")  # `pushed` (1.9.15): a run pushed the agent on in this turn; what it does from there is its own
    except Exception:  # noqa: BLE001 - not known: not the person's
        return False


def answer(root: Path, raw_task: str = "", answers: Any = None, interactive: Optional[bool] = None) -> Dict[str, Any]:
    """The person answers questions of QUESTIONS.md (AUTORUN-API section 6; the board's `POST /api/autorun/answers`, the terminal's `task autorun answer`). Some answers may be sent; the rest stay open. Under the
    task lock, all or none of the answers are written (an unknown id is refused, a question that is answered already is `StateRefused`: the board says `not-applied`). Refused too: a task whose run is neither
    `questions` nor `on`. When no question is left open: every parked step whose questions are all answered is open again (`[?]` to `[ ]`), a run in `questions` goes back to `on` with the same picks and no new
    check, and `relay_wanted` is set (the board wakes the agent as it does for any run that is on). The ids answered are kept in task.json (`answered_questions`, written here under the task lock): a line ticked `[x]` in the file without its id there is still open (the agent writes the file too). An answered `(check N)` question takes checkpoint N off `review.parked_at` and gives it `review.extra_checks` more checks (`taskreview.unpark`). Returns `{task, autorun, answered, open, reopened}`."""
    person = approval.is_person(interactive)
    task = task_ops.resolve(root, raw_task)
    with task_ops.locked(root, task) as data:
        task_ops.require_open(data)
        if not person and not asked_by_person(root, data):  # 1.9.13: the agent writes the answers the person gave in the chat; a turn the board or autorun started is not the person's answer
            raise CommandError(say("autorun.answer.not_person", name=task_ops.name_of(task)))
        run = state_of(data)
        live = run.get("state") in LIVE
        if not live and not run.get("started_at"):  # 1.9.7 (walk C9): a run that is off after it ran (a Credits-limit stop, a person's stop) still takes the answers: they are kept for when it goes on
            raise CommandError(say("autorun.answer.not_run", name=task_ops.name_of(task)))
        picked = checked_answers(questions_of(root, task, data), answers)
        states = set_answers(root, task, picked, data)
        unknown = [name for name, got in states.items() if got == "unknown"]
        if unknown:
            raise CommandError(say("autorun.answer.unknown", id=", ".join(unknown)))
        taken = [name for name, got in states.items() if got == "answered"]
        if taken:
            raise StateRefused(say("autorun.answer.taken", id=", ".join(taken)))
        left, reopened = record_answered(root, task, data, [name for name, _text in picked])
        word = run_word(data)
    return {"task": task, "autorun": word, "answered": [name for name, _text in picked], "open": left, "reopened": reopened, "next": answer_next(live, left, reopened)}


def answer_next(live: bool, left: List[str], reopened: List[int]) -> str:
    return say("autorun.answer.next.off" if not live else "autorun.answer.next.on" if not left else "autorun.answer.next.left", count=len(left), steps=", ".join(str(number) for number in reopened))


def record_answered(root: Path, task: str, data: Dict[str, Any], names: List[str]) -> Tuple[List[str], List[int]]:
    """Inside the task lock: the questions `names` count as answered by the person from now on. Their ids go into the record of task.json (the only write of it besides the seed of `turn_on`: a `[x]` in the
    file alone answers nothing); an answered `(check N)` question has its checkpoint checked again; when no question is left open the parked steps open again and a live run goes back to `on`.
    Returns (the ids still open, the steps opened again)."""
    run = state_of(data)
    live = run.get("state") in LIVE
    answered_now = set(names)
    known = answered_ids(data)
    if known is None:
        known = [item["id"] for item in questions_of(root, task, data) if item["answered"]]  # a task from before the record: what counted until now (`counts_answered`) still counts once the record is there
    data[ANSWERED_KEY] = sorted({*known, *answered_now}, key=lambda name: (len(name), name))
    asked_now = questions_of(root, task, data)
    unparked = [item["checkpoint"] for item in asked_now if item["id"] in answered_now and item["checkpoint"] is not None and taskreview.unpark(root, data, item["checkpoint"])]  # a `(check N)` answer: that checkpoint is checked again
    left = [item["id"] for item in asked_now if asks_person(item)]  # a `[held: ...]` line is no question to answer (autorun fence)
    reopened: List[int] = []
    if not left:
        reopened = reopen_answered(root, task, data)
        if live and (run.get("state") == "questions" or reopened or unparked):  # a run that is off stays off: the person starts it
            run.update(state="on", relay_wanted=utc_now(), stalls=0, progress=None, in_row=0, errors=0, pit=None)
            if isinstance(run.get("relay"), dict):
                run["relay"].update(next_at="", last="")  # the grace of the relay starts again
            data["autorun"] = run
    task_ops.note(data, "autorun-answers", say("autorun.note.answers", ids=", ".join(names), left=len(left)))
    return left, reopened


def answer_ticked(root: Path, raw_task: str = "", interactive: Optional[bool] = None) -> Dict[str, Any]:
    """1.9.15, `task autorun answer --ticked`: every line of QUESTIONS.md that is ticked `[x]` by hand counts as answered by the person, with the answer its line holds. The person at a terminal, or the agent in a
    turn the person started with their own words (the same rule as `answer`): for lines the agent ticked in an earlier turn, which `adopt_ticks` leaves alone. Nothing ticked: a refusal."""
    person = approval.is_person(interactive)
    task = task_ops.resolve(root, raw_task)
    with task_ops.locked(root, task) as data:
        task_ops.require_open(data)
        if not person and not asked_by_person(root, data):
            raise CommandError(say("autorun.answer.not_person", name=task_ops.name_of(task)))
        run = state_of(data)
        live = run.get("state") in LIVE
        if not live and not run.get("started_at"):
            raise CommandError(say("autorun.answer.not_run", name=task_ops.name_of(task)))
        names = loose_ticks(root, task, data)
        if not names:
            raise CommandError(say("autorun.answer.ticked.none"))
        left, reopened = record_answered(root, task, data, names)
        word = run_word(data)
    return {"task": task, "autorun": word, "answered": names, "open": left, "reopened": reopened, "next": answer_next(live, left, reopened)}


def adopt_ticks(root: Path, task: str, before: Any) -> List[str]:
    """1.9.15: in a turn the person started with their own words, the lines of QUESTIONS.md the agent ticked `[x]` count as answered (the person said "update the questions with my answers" and the agent
    edited the file: the page went on asking all of them). Only the ticks of this turn: `before` holds the ids that were ticked and open when the turn began (`handler.on_user_prompt` kept them); those stay open,
    since the agent may have ticked them on its own during a run (`answer --ticked` takes them, on the person's word). Only while the run waits for answers (`questions`) or is off: while it is `on` the agent
    works the steps on its own, and no tick counts (it writes the person's answer with `task autorun answer`). `before` not a list (no record of the turn's start): nothing is taken.
    The caller knows the turn is the person's. Returns the ids taken. Never raises: it runs in a hook."""
    try:
        if not isinstance(before, list):
            return []
        fresh = [name for name in loose_ticks(root, task) if name not in before]
        if not fresh:
            return []  # the common case: one read of the file, no lock
        with task_ops.locked(root, task) as data:
            run = state_of(data)
            if data.get("status") != "open" or run.get("state") == "on" or (run.get("state") not in LIVE and not run.get("started_at")):
                return []  # a run that is on: the agent works on its own, and a tick of its own would skip a question or a check (`AnsweredRecordTests`). A task that never ran reads its file by the old rule (`counts_answered`)
            names = [name for name in loose_ticks(root, task, data) if name not in before]
            if names:
                record_answered(root, task, data, names)
        return names
    except Exception:  # noqa: BLE001
        return []


def run_word(data: Dict[str, Any]) -> str:
    """`autorun` of the status (AUTORUN-API section 2): "off", "on", or "questions" (the run did all it could and waits for the answers)."""
    state = state_of(data).get("state")
    return state if state in LIVE else "off"


def picks_shown(data: Dict[str, Any], root: Optional[Path] = None) -> Dict[str, Any]:
    """`picks` of the status (AUTORUN-API section 2): the three picks the last run was switched on with (`auto` stays `auto`), and whether Harness cost optimization was on then. A task that never ran has no picks (None),
    and `cost_optimization` is how it is now when `root` is given (else None). Read from the run state, so a reader that has only `data` (the board's row) can show it."""
    found = state_of(data).get("picks")
    if isinstance(found, dict):
        return {key: found.get(key) for key in (*PICKS, "cost_optimization")}
    return {"main_model": None, "worker_model": None, "compact_percent": None, "cost_optimization": cost_optimization_on(root) if root is not None else None}


def picked_of(root: Path, task: str, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """`picked` of the status: what the routing picked for the `auto` picks of the last run, and why (`subpick.picks`: `{level, main, worker, reader, reviewer, top, compact_percent,
    compact_reason}`). None: the task never ran, the person picked the models, or the host's list was not known when the run started."""
    if not isinstance(state_of(data).get("picks"), dict):
        return None
    found = config_of(root, task).get("picked")
    return {key: value for key, value in found.items() if key != "main_message"} if isinstance(found, dict) else None


def cost_optimization_on(root: Path) -> bool:
    from . import thinkfacts  # it needs this module

    return thinkfacts.mode(root) == "harness"


def status(root: Path, raw_task: str = "") -> Dict[str, Any]:
    task = task_ops.resolve(root, raw_task)
    data = task_ops.read(root, task)
    run = state_of(data)
    steps = steps_of(root, task)
    made = config_of(root, task)
    spent = credits_spent(root, task, data) if is_on(data) else None
    budget = made.get("budget") if isinstance(made.get("budget"), dict) else None
    notes = []
    if is_on(data) and not made:
        notes.append(say("autorun.config.missing"))
    if is_on(data) and budget and spent is None:
        notes.append(say("autorun.budget.unreadable"))
    if is_on(data) and subagents.credits_of(data) is None:
        notes.append(say("autorun.credits.none"))  # no limit: only the stalled rounds (`park_stalled`) and the person stop a run that moves nothing
    elif is_on(data) and spent is None:
        notes.append(say("autorun.credits.unreadable"))  # a limit is set but the spend cannot be read: the limit stops nothing
    result: Dict[str, Any] = {
        "task": task, "autorun": run_word(data), "picks": picks_shown(data, root), "picked": picked_of(root, task, data), "steps_done": len([step for step in steps if step["done"]]), "steps_total": len(steps),
        "dropped": len([step for step in steps if step.get("dropped")]), "parked": len([step for step in steps if step["parked"]]), "questions_open": len([item for item in questions_of(root, task, data) if asks_person(item)]),
        "pushed": run.get("steps", 0), "stopped": run.get("stopped"),
        "spent_credits": spent, "budget": budget, "task_credits": subagents.credits_of(data), "pits": run.get("pits", 0), "relay": run.get("relay"), "warnings": warnings_of(run),
        "cost_readable": spent is not None, "notes": notes, "parallel": workers_for(data), "running": len(open_workers(data)),
    }
    if not is_live(data):
        result["cannot_turn_on"] = requirements(root, task, data)
    return result


# --- the checkpoint and the Stop hook -------------------------------------------------------------


def integrity_problem(root: Path) -> str:
    """The guardrail files that are not what the person accepted, named (`integrity.status`), or words for a check that could not run (strict: that counts as a problem). "" when all is as accepted or nothing was accepted yet."""
    try:
        import integrity  # the engine's own file, next to `core`: the hook reads it the same way

        return str(integrity.status(root)[0] or "")
    except Exception as error:  # noqa: BLE001
        return say("autorun.integrity.cannot", error=type(error).__name__)


def own_budget(root: Path, task: str, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The limit a run switched on before 1.9.2 keeps in `.task/autorun.json`, or None. 1.9.7: once the task has a Credits limit of its own (the person set one in Subagents),
    that one counts and the old one is no longer read: raising the task's limit used to leave the old run stopped at its old number."""
    if subagents.credits_of(data) is not None:
        return None
    budget = config_of(root, task).get("budget")
    return budget if isinstance(budget, dict) else None


def facts(root: Path, task: str, data: Dict[str, Any], info: Dict[str, Any]) -> Tuple[str, str]:
    """`(why, detail)` of the facts that end a run at any call: a plan that is not the approved one or a guardrail file that changed (`integrity`), the Credits limit (`budget`). `("", "")` when none holds."""
    if not tasks.plan_approved(root, task, data):
        approved = (data.get("plan") or {}).get("approved_sha256")
        if approved and approved == tasks.plan_digest(root, task) and tasks.plan_req_changed(root, task, data):
            return "integrity", say("autorun.integrity.req", task=task)  # 1.9.7 (walk C6): PLAN.md is as approved; the requirement changed (it was confirmed again)
        return "integrity", say("autorun.integrity.plan", task=task)
    problem = integrity_problem(root)
    if problem:
        return "integrity", say("autorun.integrity.files", files=problem)
    budget = own_budget(root, task, data)
    add = budget.get("add_credits") if budget else None
    if isinstance(add, (int, float)) and not isinstance(add, bool):
        spent = credits_spent(root, task, data)
        if spent is not None and spent >= add:
            return "budget", ""
    if subagents.over(data) is not None:
        return "budget", ""  # the Credits limit of the task (main agent and every subagent) is reached
    return "", ""


def fact_reason(root: Path, task: str, data: Dict[str, Any], info: Dict[str, Any]) -> str:
    """Why the run ends now ("" when it goes on): `facts`. The detail (the files) is kept in the run state for `stop_in`, which every caller of a stop calls next."""
    why, detail = facts(root, task, data, info)
    if why and detail:
        run = state_of(data)
        run["why_detail"] = detail
        data["autorun"] = run
    return why


def stop_reason(root: Path, task: str, data: Dict[str, Any], info: Dict[str, Any]) -> str:
    """Why the run ends now ("" when it goes on). Told from facts only: integrity, budget. Nothing else stops a run (stalled rounds, used-up checks and handoffs park and ask: `settle`)."""
    return fact_reason(root, task, data, info)


# --- what used to stop a run now parks a step or a checkpoint and asks ---------------------------------


def running_step(data: Dict[str, Any], steps: List[Dict[str, Any]]) -> int:
    """The step the run is on: the step of an open worker call, else the first open step; 0 when none is open."""
    for call in open_workers(data):
        found = call.get("step")
        if any(step["n"] == found and not step["done"] and not step["parked"] and not step.get("dropped") for step in steps):
            return int(found)
    open_ones = open_steps_of(steps)
    return int(open_ones[0]["n"]) if open_ones else 0


def park_checkpoints(root: Path, task: str, data: Dict[str, Any], info: Dict[str, Any]) -> bool:
    """A checkpoint whose checks are used up (n + 2 and what the person allowed) is parked: its step goes into `review.parked_at` (the verdict `parked`, no barrier any more) and a question
    `(check N)` says what the last failed check found. True when one was parked. A checkpoint with a check running is not touched. Only under autorun: with it off the run stops as before (More checks / Waive checks)."""
    parked = False
    for _round in range(len(taskreview.marks_of(root, task)) + 1):
        cps = taskreview.checkpoints(root, task, data, info.get("digest") or None, walk=bool(info.get("digest")))
        here = taskreview.current(cps)
        if here is None or info.get("pending_round") or here["used"] < here["checks_max"]:
            break
        review = taskreview.state_of(data)
        review["parked_at"] = [*taskreview.parked_of(data), here["after"]]
        finding = taskreview.last_finding(root, task, data, here) or say("autorun.question.no_finding")
        append_question(root, task, here["after"], say("autorun.question.checks", after=here["after"], finding=finding), took="none", checkpoint=True)
        task_ops.note(data, "autorun-park", say("autorun.note.parked_check", after=here["after"]))
        parked = True
    return parked


def has_open_question(root: Path, task: str, number: int, checkpoint: bool, data: Optional[Dict[str, Any]] = None) -> bool:
    """Is a question of step `number` (or of the checkpoint after it, `checkpoint` True) open in QUESTIONS.md, written by anyone?"""
    return any(item["open"] and item["step"] == number and (item["checkpoint"] is not None) == checkpoint for item in questions_of(root, task, data))


def park_asked(root: Path, task: str, data: Dict[str, Any], info: Dict[str, Any]) -> bool:
    """An open `(check N)` question, written by the harness or by the agent, parks checkpoint N at once (as if its checks were used up): no check is spent on a result that a question says cannot pass. Its answer gives the
    checks back (`taskreview.unpark`). A checkpoint that has passed or is parked is left as it is. True when one was parked. Only under autorun."""
    asked = {item["checkpoint"] for item in questions_of(root, task, data) if item["open"] and item["checkpoint"] is not None}
    if not asked:
        return False
    parked = False
    for cp in taskreview.checkpoints(root, task, data, info.get("digest") or None, walk=bool(info.get("digest"))):
        if cp["after"] in asked and cp["verdict"] not in ("pass", "parked"):
            review = taskreview.state_of(data)
            review["parked_at"] = [*taskreview.parked_of(data), cp["after"]]
            task_ops.note(data, "autorun-park", say("autorun.note.parked_asked", after=cp["after"]))
            parked = True
    return parked


def park_handoff(root: Path, task: str, data: Dict[str, Any], steps: List[Dict[str, Any]]) -> bool:
    """The person is to run something outside the harness: the step the run is on is parked, with a question that names what to run; the run goes on. Once for each handoff. True when it parked."""
    handed = data.get("handoff")
    if not (isinstance(handed, dict) and handed.get("what")):
        return False
    run = state_of(data)
    mark = str(handed.get("since") or f"{handed.get('what')} {handed.get('env')}")
    if run.get("handoff_parked") == mark:
        return False
    number = running_step(data, steps)
    if number:
        park_step(root, task, number)
    what = str(handed.get("detail") or handed.get("what") or "")
    append_question(root, task, number, say("autorun.question.handoff", env=handed.get("env", ""), what=what), took="none")
    run["handoff_parked"] = mark
    data["autorun"] = run
    return True


def park_stalled(root: Path, task: str, data: Dict[str, Any], steps: List[Dict[str, Any]], info: Dict[str, Any]) -> None:
    """`max_stalls` rounds in a row moved nothing: the step the run is on is parked, with the question `(step N) No progress after K rounds: <step text>`, and the count starts again. With no open step the
    checkpoint that is checked now is parked the same way; with neither, the question is for step 0 and the run waits for it (`to_questions`)."""
    run = state_of(data)
    rounds = int(run.get("stalls", 0))
    run["stalls"] = 0
    number = running_step(data, steps)
    step = next((item for item in steps if item["n"] == number), None)
    if step is not None:
        park_step(root, task, number)
        if not has_open_question(root, task, number, False, data):  # a step that has a question open is parked without another line
            append_question(root, task, number, say("autorun.question.stalled", rounds=rounds, what=step["text"][:STEP_SHOWN]), took="none")
        return
    cps = taskreview.checkpoints(root, task, data, info.get("digest") or None, walk=bool(info.get("digest")))
    here = taskreview.current(cps)
    if here is not None:
        review = taskreview.state_of(data)
        review["parked_at"] = [*taskreview.parked_of(data), here["after"]]
        if not has_open_question(root, task, here["after"], True, data):
            append_question(root, task, here["after"], say("autorun.question.stalled_check", rounds=rounds, after=here["after"]), took="none", checkpoint=True)
        return
    if not has_open_question(root, task, 0, False, data):
        append_question(root, task, 0, say("autorun.question.stalled_end", rounds=rounds), took="none")
    to_questions(data)


def settle(root: Path, task: str, data: Dict[str, Any], info: Dict[str, Any]) -> None:
    """The facts that used to stop a run and now park and ask: a handoff, a checkpoint with an open `(check N)` question or with its checks used up. Inside the task lock, at the Stop hook and at a worker call."""
    park_handoff(root, task, data, steps_of(root, task))
    park_asked(root, task, data, info)
    park_checkpoints(root, task, data, info)


def needs_ready(steps: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The done steps that carry `(needs: N)` and whose every N has a result now (done or dropped, or no longer in the plan): the agent checks each against it and removes the note itself. The harness does not."""
    result = {step["n"]: step for step in steps}
    return [step for step in steps if step["done"] and step["needs"] and all(number not in result or result[number]["done"] or result[number].get("dropped") for number in step["needs"])]


def can_move(root: Path, task: str, data: Dict[str, Any], info: Dict[str, Any]) -> bool:
    """Can the run still do something? An open step, a done step to check against the result it waited for (`needs_ready`), or a checkpoint to check (not parked, not passed)."""
    steps = steps_of(root, task)
    if open_steps_of(steps) or needs_ready(steps):
        return True
    return taskreview.current(taskreview.checkpoints(root, task, data, info.get("digest") or None, walk=bool(info.get("digest")))) is not None


def waiting(root: Path, task: str, data: Dict[str, Any], info: Dict[str, Any]) -> bool:
    """Does the run wait for the person? No step can move and a question is open."""
    return not can_move(root, task, data, info) and any(asks_person(item) for item in questions_of(root, task, data))


def blocked_text(root: Path, task: str, data: Dict[str, Any]) -> str:
    """(autorun fence) What the agent is told when a run that is over leaves blocked steps: each with its command and reason, and how to say them to the person. "" when none is blocked.
    The run is marked `blocked_told`: the next prompt does not say it again (`blocked_later`). Call it inside the task lock."""
    lines = [say("autorun.blocked.step", n=item["step"], line=one_line(item["command"], 600), why=item["why"] or "-") for item in blocked_of(root, task, data)]
    if not lines:
        return ""
    state_of(data)["blocked_told"] = True
    return say("autorun.blocked.tell", steps="\n".join(lines))


def blocked_later(root: Path, task: str, data: Dict[str, Any], prompt: str) -> str:
    """At a prompt: the blocked steps of a run that ended with no words to the agent (the person's Stop, the board, a Stop hook), once. "" for the message of "Do it in the chat" (it carries the command): it is
    what the person asks for, and the text must not stand against it."""
    if state_of(data).get("state") != "off" or state_of(data).get("blocked_told"):
        return ""
    left = blocked_of(root, task, data)
    if not left or any(item["command"] in prompt for item in left):
        return ""
    with task_ops.locked(root, task) as again:
        run = state_of(again)
        if run.get("state") != "off" or run.get("blocked_told"):
            return ""
        text = blocked_text(root, task, again)
    return joined(say("autorun.blocked.later"), text) if text else ""


def ends_blocked(root: Path, task: str, data: Dict[str, Any], info: Dict[str, Any]) -> bool:
    """(autorun fence) Nothing can move, no question waits for the person, and a step is blocked (`blocked_of`): the run ends with `blocked` instead of waiting. The person comes back to a short list and goes on
    with the agent by hand, where the gate's cards are theirs to approve."""
    return not can_move(root, task, data, info) and not waiting(root, task, data, info) and bool(blocked_of(root, task, data))


def to_questions(data: Dict[str, Any]) -> None:
    """The run did all it could and waits for the person's answers: the run state is `questions` (AUTORUN-API section 2; `status` and the card say `questions`). The Stop hook lets the agent stop (`on_stop` has nothing to
    push), the board's relay does not wake it (`is_on` is false), and nothing is asked in the chat. `answer` takes it back to `on`."""
    run = state_of(data)
    if run.get("state") == "questions":
        return
    run.update(state="questions", questions_at=utc_now(), pit=None, in_row=0)
    data["autorun"] = run
    task_ops.note(data, "autorun-questions", say("autorun.note.questions"))


def skip_parked(steps: List[Dict[str, Any]], after: int) -> str:
    """(autorun fence) The words that keep a checkpoint's check off its parked steps, "" when it has none: a check that judged a parked step failed it, sent a worker back to it and used up the checks (a real run, 2026-12-18)."""
    parked = [str(step["n"]) for step in steps if step["parked"] and step["n"] <= after]
    return say("autorun.next.skip_parked", steps=", ".join(parked)) + " " if parked else ""


def next_text(root: Path, task: str, data: Dict[str, Any], info: Dict[str, Any]) -> str:
    """What the agent is pushed on to do, or "" when there is nothing left: the run is done.
    Order: an open step, the check, a `[?]` whose questions are answered, the promote plan. Open questions are no push: the caller looks at `waiting` first (the run goes to `questions` and the agent is not asked in the chat)."""
    steps = steps_of(root, task)
    open_steps = open_steps_of(steps)
    cps = taskreview.checkpoints(root, task, data, info.get("digest") or None, walk=bool(info.get("digest")))
    here = taskreview.current(cps)
    if here is not None and here is not cps[-1] and (not open_steps or open_steps[0]["n"] > here["after"]):
        text = say("autorun.next.checkpoint", after=here["after"], task=task, next=skip_parked(steps, here["after"]) + taskreview.checkpoint_next(root, task, data, here))  # a checkpoint is a barrier: before any step after it
        return with_model(text, model_for_reviewer(root, task, data) if here["kind"] == "review" else "", "autorun.next.reviewer_model")
    if open_steps:
        text = say("autorun.next.step", step=open_steps[0]["text"][:STEP_SHOWN], left=len(open_steps), task=task)
        before = [step["n"] for step in steps if step["parked"] and step["n"] < open_steps[0]["n"]]
        if before:  # the agent leans on a parked step without knowing it: remind it at this moment
            text += say("autorun.next.leans", steps=", ".join(str(number) for number in before))
        return with_model(text, model_for_step(root, task, open_steps[0]), "autorun.next.model")
    ready = needs_ready(steps)
    if ready:  # the result a step waited for is there: the agent judges what to do, then removes the note itself (the harness never does) and writes one line in LOG.md
        step = ready[0]
        return say("autorun.next.needs", step=step["n"], needs=", ".join(str(number) for number in step["needs"]), task=task)
    if here is not None:  # the last checkpoint (the whole check, due only when every step is `[x]` or `[-]` and no `(needs:)` is left): the reviewer, or a self-check when the checks are off
        again = taskreview.next_text(root, task, data) if here["kind"] == "review" else taskreview.checkpoint_next(root, task, data, here)
        text = say("autorun.next.review", next=again, after=here["after"])
        return with_model(text, model_for_reviewer(root, task, data) if here["kind"] == "review" else "", "autorun.next.reviewer_model")
    parked = [step for step in steps if step["parked"]]
    if parked:
        return say("autorun.next.parked", task=task, steps=", ".join(str(step["n"]) for step in parked))
    if wants_promote(root, task, data) and (data.get("promote") or {}).get("state", "none") == "none":
        return say("autorun.next.promote", task=task)
    return ""


def in_row_step(data: Dict[str, Any], active: bool) -> int:
    """The Stop hook's count of blocks in a row. A Stop that is not the answer to a block (`active` false) starts the count again."""
    run = state_of(data)
    if not active:
        run["in_row"] = 0
    data["autorun"] = run
    return int(run.get("in_row", 0))


def relay_text(root: Path, task: str) -> str:
    """What the board sends to wake the agent. Fixed words: nothing from a file."""
    return say("autorun.relay.text", task=task)


def count_round(root: Path, task: str, data: Dict[str, Any], info: Dict[str, Any], park: bool = True) -> bool:
    """One round of the agent ended (the Stop hook, or the board's relay when no hook ran): `run.stalls` is 0 when something moved since the last round (`progress`), else one more. `max_stalls` rounds in a row park
    the step the run is on (`park_stalled`). True when it parked. Inside the task lock. `park` false: only the count (the relay's first look at a copy of the state writes no file)."""
    run = state_of(data)
    moved = progress(root, task, data, info)
    run["stalls"] = 0 if run.get("progress") != moved else int(run.get("stalls", 0)) + 1
    run["progress"] = moved
    if park and run["stalls"] >= int(run.get("max_stalls", DEFAULTS["max_stalls"])):
        park_stalled(root, task, data, steps_of(root, task), info)
        return True
    return False


def on_stop(root: Path, task: str, stop_hook_active: bool = False) -> Optional[str]:
    """The agent of a task in autorun wants to stop. Returns the text that pushes it on, or None: it stops (the task says why), or it is let through while the run stays on
    (the cap of blocks in a row is reached: the board relays; a pit stop is wanted: the board compacts)."""
    seen = tasks.read(root, task)
    if seen is None or not is_on(seen):
        return None  # nothing is written for a task that is not in autorun
    with task_ops.locked(root, task) as data:
        if not is_on(data):
            return None
        run = state_of(data)
        in_row_step(data, stop_hook_active)
        if run.get("pit"):
            return None  # the turn is to end: no stall is counted
        info = taskreview.summary(root, task, data)
        why = fact_reason(root, task, data, info)
        if why:
            stop_in(data, why)
            return None
        settle(root, task, data, info)
        count_round(root, task, data, info)
        run["stop_counted"] = True  # the board's relay does not count this round again (`autorun_relay.decide`)
        if not is_on(data):
            return None
        if waiting(root, task, data, info):
            to_questions(data)  # nothing can move and questions are open: the run waits for the answers (nothing is pushed, nothing is asked in the chat)
            return None
        if ends_blocked(root, task, data, info):
            stop_in(data, "blocked")
            return joined(blocked_text(root, task, data), say("autorun.blocked.stop"))  # one last short turn: the agent tells the person what is left in the right words (a `[held:]` line is no question and has no card)
        text = next_text(root, task, data, info)
        if not text:
            stop_in(data, "done")
            return None
        if int(run.get("in_row", 0)) >= settings(root)["stop_cap"]:
            run["relay_wanted"] = utc_now()  # a block is dropped from here on: the board wakes the agent
            return None
        run["steps"] = int(run.get("steps", 0)) + 1
        run["in_row"] = int(run.get("in_row", 0)) + 1
        return say("autorun.push", step=run["steps"]) + text


# --- the worker calls: several at once (DESIGN section 3) -------------------------------------------


def workers_for(data: Optional[Dict[str, Any]]) -> int:
    """The most workers at once: the task's switch (`subagents.workers_of`, 1 is off). A run that was begun with the old `--parallel N` has it in `run["parallel"]`: it counts as that many while the run is on."""
    seen = data or {}
    found = subagents.workers_of(seen)
    legacy = state_of(seen).get("parallel")
    if found < 2 and is_on(seen) and isinstance(legacy, int) and not isinstance(legacy, bool) and legacy >= 2:
        return legacy
    return found


def cap_of(data: Optional[Dict[str, Any]]) -> int:
    """The most worker calls open at once: the workers switch when it is 2 or more, else one (autorun alone, as before)."""
    return max(1, workers_for(data))


def calls_of(run: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """The worker calls of the run, `run["calls"]` (made here when it is not there). A run that began before calls existed holds `worker_open`: it counts as one call without a subagent (`subcalls.adopt_legacy`)."""
    calls = run.get("calls")
    if not isinstance(calls, dict):
        calls = run["calls"] = {}
    legacy = run.pop("worker_open", None)
    if isinstance(legacy, dict):
        subcalls.adopt_legacy(calls, legacy, WORKER)
    return calls


def open_workers(data: Optional[Dict[str, Any]], stale_minutes: int = subcalls.STALE_MINUTES) -> List[Dict[str, Any]]:
    """The worker calls that are open (oldest first), as a reader sees them: the state is not changed. Each has `key`."""
    run = state_of(data or {})
    calls: Dict[str, Dict[str, Any]] = dict(subcalls.valid(run.get("calls")))
    if isinstance(run.get("worker_open"), dict):
        subcalls.adopt_legacy(calls, run["worker_open"], WORKER)
    return [{**call, "key": key} for key, call in subcalls.open_calls(calls, WORKER, stale_minutes)]


def release(run: Dict[str, Any], numbers: List[Any]) -> None:
    """The calls with these numbers have ended: the files they held are free."""
    claims = run.get("claims")
    if isinstance(claims, dict):
        for path in [path for path, owner in claims.items() if owner in numbers]:
            del claims[path]


def on_subagent_call(root: Path, task: str, tool_input: Dict[str, Any], tool_use_id: str = "", placed: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """A worker is called. Five checks in order; the text of the first that fails is returned (a refusal), None lets the call pass, and counts it (it opens a call: `calls[<tool_use_id>]`).
    `placed` (an empty dict) is filled with the `key` and the number `n` of the call that was opened, and with the `model` put in when the call named none (the caller gives it to Copilot as the call's model). A call that was open too long (`stale_minutes`) is taken as lost: it gets its `end` line here, so it holds nobody back."""
    lost: List[Dict[str, Any]] = []
    try:
        return admit(root, task, tool_input, tool_use_id, placed, lost)
    finally:
        for call in lost:
            write_end(root, task, call)


def step_for(root: Path, task: str, prompt: str) -> Optional[Dict[str, Any]]:
    """The step a call message is about: the step whose whole text is in the message (W4-10: steps may start alike), the longest when one step's text starts another's; None for a reader or a one-off job."""
    return max((step for step in steps_of(root, task) if step["text"] in prompt), key=lambda step: len(step["text"]), default=None)


def hold(run: Dict[str, Any], number: Any, paths: List[str]) -> None:
    """The call `number` holds these files (`run["claims"]`, keys lower case) until it ends."""
    claims = run.setdefault("claims", {})
    for path in paths:
        claims[path.lower()] = number


def deny_off(data: Optional[Dict[str, Any]]) -> str:
    """The refusal of a worker call when workers is 1 and autorun is not on. A run that STOPPED says why (1.9.6: the card of the run says the same words, `autorun.why.<why>` and its detail), so the agent and the person
    read one reason; a task that never ran autorun has the plain words."""
    stopped = (data or {}).get("autorun", {}).get("stopped") if isinstance((data or {}).get("autorun"), dict) else None
    if isinstance(stopped, dict) and stopped.get("why") in STOPS:
        words = say(f"autorun.why.{stopped['why']}")
        return say("subagents.deny.stopped", why=say("note.detail", what=words, detail=str(stopped.get("detail"))) if stopped.get("detail") else words)
    return say("subagents.deny.off")


PICK_WHY = {"level": "workers.pick.why.level", "step": "workers.pick.why.step", "worker_floor": "workers.pick.why.worker_floor"}  # the reasons of `subpick.for_step` that have words


def live_refusal(root: Path, task: str, data: Dict[str, Any], tool_input: Dict[str, Any], filled: Dict[str, Any]) -> Optional[str]:
    """1.9.6 (step 6, Q10): the model a worker call must name when the routing picks (mode `harness`), worked out now from the task's brain level, its kind and the host's list the board saved
    (`thinkfacts.live_picks`): another model than the pick is refused with the pick and the reason in the words; a call with no model gets the pick in `filled["model"]` (the hook fills it in).
    None: let it through (mode `me`, no list known, no pick, or the model is the pick). A step's own `(model: x)` wins (`subpick.for_step`). The worker is never capped by the model of the main chat."""
    from . import thinkfacts  # it needs this module

    picks = thinkfacts.live_picks(root, data)
    if not picks:
        return None
    held = subpick_rules(root)
    wanted = subpick.for_step(picks, step_for(root, task, str((tool_input or {}).get("prompt") or "")), held)
    if not wanted.get("model"):
        return None
    model = str((tool_input or {}).get("model") or "")
    if not model:
        filled["model"] = wanted["model"]
        return None
    why = say(PICK_WHY[wanted["reason"]]) if wanted.get("reason") in PICK_WHY else ""
    if not subpick.fits(model, wanted, held, False):
        return say("workers.deny.model", model=model, wanted=wanted["model"], why=why)
    return None


def admit(root: Path, task: str, tool_input: Dict[str, Any], tool_use_id: str, placed: Optional[Dict[str, Any]], lost: List[Dict[str, Any]]) -> Optional[str]:
    seen = tasks.read(root, task)
    if seen is None or not (is_on(seen) or workers_for(seen) >= 2):
        return deny_off(seen)  # the workers switch is off and so is autorun: nobody may call a worker (the text says how to switch it on, and why the run stopped when it did)
    limits = settings(root)
    with task_ops.locked(root, task) as data:
        on = is_on(data)
        cap = cap_of(data)
        if not on and cap < 2:
            return deny_off(data)
        run = data.get("autorun") if isinstance(data.get("autorun"), dict) else {}  # a task that never ran autorun has none: the calls live in it all the same
        calls = calls_of(run)
        gone = subcalls.expire(calls, limits["stale_minutes"])
        release(run, [call.get("n") for call in gone])
        lost.extend(gone)
        if gone:
            data["autorun"] = run
        info = taskreview.summary(root, task, data) if on else {}
        live: Dict[str, Any] = {}  # the model the routing picks now, for a call that names none (`live_refusal`)
        filled = ""  # the model put in for a call that names none: the hook gives it to Copilot as `modifiedArgs` (`placed["model"]`), so leaving it out is never a refusal
        if on:  # these checks are about a run: with autorun off a call has only what the gate decides
            why = fact_reason(root, task, data, info)
            if why:
                stop_in(data, why)
                return joined(say("autorun.deny.ended"), blocked_text(root, task, data))
            if run.get("pit"):
                return say("autorun.deny.pit")
            park_checkpoints(root, task, data, info)  # a checkpoint with its checks used up is parked here too: it is no barrier any more for the step this call is for
            found = config_of(root, task).get("worker")
            worker = found if isinstance(found, dict) else {}
            allowed = [str(item) for item in (worker.get("allowed") or [])]
            default = str(worker.get("default") or "")
            model = str((tool_input or {}).get("model") or "")
            picked = config_of(root, task).get("picked")
            if default == AUTO and isinstance(picked, dict):  # `auto`: the model the routing picked for this kind of step (`subpick.for_step`)
                wanted = subpick.for_step(picked, step_for(root, task, str((tool_input or {}).get("prompt") or "")), subpick_rules(root))
                if wanted["model"] and not model:
                    model = filled = wanted["model"]
                if not subpick.fits(model, wanted, subpick_rules(root), False):
                    return say("autorun.deny.model", model=model, allowed=wanted["model"])
            if default != AUTO:
                if not model:  # the step's own `(model: x)`, else the person's worker default ("" when none is known: the call stays as it is)
                    model = filled = model_for_step(root, task, step_for(root, task, str((tool_input or {}).get("prompt") or "")))
                if model and allowed and model not in allowed:
                    return say("autorun.deny.model", model=model, allowed=", ".join(allowed))
            elif not isinstance(picked, dict):  # `auto` with nothing stored (a run started from the terminal): the routing's pick for the task as it is now (1.9.6, Q10)
                refused = live_refusal(root, task, data, tool_input, live)
                if refused:
                    return refused
        else:  # 1.9.6 (Q10): workers on, autorun off: the routing's pick reaches this call too
            refused = live_refusal(root, task, data, tool_input, live)
            if refused:
                return refused
        filled = filled or str(live.get("model") or "")
        running = subcalls.open_calls(calls, WORKER, limits["stale_minutes"])
        reading = readers.open_count(data)  # 1.9.10: readers (mappers) and workers share the one limit
        if len(running) + reading >= cap:  # the workers that run now, counted from the calls that are open; only the end of a worker lets the next one in (the main chat's Stop and the return of a background call do not)
            return say("autorun.deny.busy") if cap == 1 else say("autorun.deny.busy_parallel", open=len(running) + reading, max=cap)
        prompt = str((tool_input or {}).get("prompt") or "")
        step = step_for(root, task, prompt)
        if on and step and step["parked"]:  # (autorun fence) a parked step waits for the person: a worker sent back to it meets the same refusal and wastes a round
            return say("autorun.deny.parked", step=step["n"])
        if on and step:  # a checkpoint is a barrier: no step after a checkpoint that has not passed (or is not parked) is handed out
            cps = taskreview.checkpoints(root, task, data, info.get("digest") or None, walk=bool(info.get("digest")))
            here = taskreview.current(cps)
            if here is not None and step["n"] > here["after"]:
                return say("autorun.deny.checkpoint", after=here["after"], step=step["n"], task=task, next=taskreview.checkpoint_next(root, task, data, here))
        scope = list(step.get("files") or []) if step else []
        claims = run.get("claims") if isinstance(run.get("claims"), dict) else {}
        open_numbers = {call.get("n"): call for _key, call in running}
        for path in scope:  # the files of this step may not be held by a step that runs now
            owner = claims.get(path.lower())
            if owner is not None and owner in open_numbers:
                return say("subagents.deny.overlap", step=open_numbers[owner].get("step") or "-", shown=path, text=str(open_numbers[owner].get("text") or "")[:STEP_SHOWN])
        if on:
            moved = progress(root, task, data, info)
            if run.get("tick_progress") != moved:
                run["tick_progress"] = moved
                run["calls_since_tick"] = 0
            if int(run.get("calls_since_tick", 0)) >= int(run.get("max_stalls", DEFAULTS["max_stalls"])):
                data["autorun"] = run
                return say("autorun.deny.stalled", task=task)
            run["calls_since_tick"] = int(run.get("calls_since_tick", 0)) + 1
        run["worker_calls"] = int(run.get("worker_calls", 0)) + 1
        key = subcalls.register(calls, WORKER, tool_use_id, prompt, run["worker_calls"])  # set here, under the lock, so a second call made at the same moment is counted after this one, before any ledger line is written
        calls[key].update(step=step["n"] if step else None, text=step["text"][:STEP_SHOWN] if step else "", files=scope, model=filled or str((tool_input or {}).get("model") or ""))
        hold(run, run["worker_calls"], scope)
        if placed is not None:
            placed.update(key=key, n=run["worker_calls"], **({"model": filled} if filled else {}))
        data["autorun"] = run
        return None


def end_with(root: Path, task: str, work: Callable[[Dict[str, Dict[str, Any]]], Optional[Dict[str, Any]]], message: str = "", stop_reason: str = "", reply: bool = True) -> Optional[Dict[str, Any]]:
    """Take one call out of the run's calls (`work` says which, under the task lock), free its files, and write its `end` line. The call is taken out once: the first of the ends that name it writes the line,
    the others find nothing. Returns the ended call, or None. Never raises."""
    ended: Optional[Dict[str, Any]] = None
    try:
        with task_ops.locked(root, task) as data:
            run = data.get("autorun")
            if not isinstance(run, dict):
                return None
            ended = work(calls_of(run))
            if ended is not None:
                release(run, [ended.get("n")])
    except Exception:  # noqa: BLE001
        return None
    if ended is not None:
        write_end(root, task, ended, message, stop_reason, reply)
    return ended


def has_calls(data: Optional[Dict[str, Any]]) -> bool:
    run = state_of(data or {})
    return bool(subcalls.valid(run.get("calls"))) or isinstance(run.get("worker_open"), dict)


def bind_writer(root: Path, task: str, session: str, kind: str = "") -> Optional[int]:
    """The number of the worker call a subagent session is, or None. A session that is not bound to a call yet is bound when exactly one open call has no subagent (a guess that cannot be wrong
    when it is the only choice; `bound_by: order`), and only when the session is known to be a worker (`kind`, the agent type the parent recorded): a reviewer or a session of unknown type is never bound by order. Never raises."""
    try:
        data = tasks.read(root, task)
        found = worker_call_of(data, session)
        if found is not None or not session or not has_calls(data):
            return found
        with task_ops.locked(root, task) as again:
            calls = calls_of(state_of(again))
            if subcalls.call_of_agent(calls, session):
                return worker_call_of(again, session)
            if bind_events(again, calls, session):
                return worker_call_of(again, session)
            if kind != WORKER:
                return None
            loose = [key for key, call in subcalls.open_calls(calls, WORKER) if not subcalls.bound(call)]
            if len(loose) == 1 and subcalls.bind(calls, loose[0], session, subcalls.BY_ORDER):
                return int(calls[loose[0]].get("n") or 0) or None
    except Exception:  # noqa: BLE001
        pass
    return None


def bind_events(data: Dict[str, Any], calls: Dict[str, Dict[str, Any]], session: str) -> bool:
    """Bind the subagent session to its call by Copilot's own record (`subagent.started`: the subagent and the tool call that started it), the exact way when the result of the call says nothing (`mode: sync`).
    Reads the events file only when an open call has no subagent yet. Inside the caller's lock. A helper: False when nothing could be bound."""
    try:
        if not session or not any(not subcalls.bound(call) for _key, call in subcalls.open_calls(calls, WORKER)):
            return False
        tool = autorun_spend.subagent_starts(data).get(session)
        return bool(tool) and bool(subcalls.bind_pair(calls, session, tool))
    except Exception:  # noqa: BLE001
        return False


def on_child_prompt(root: Path, task: str, session: str, prompt: str) -> None:
    """The first prompt of a subagent session is its call message: bind the session to the worker call that sent it. Never raises."""
    try:
        if not has_calls(tasks.read(root, task)):
            return
        with task_ops.locked(root, task) as data:
            calls = calls_of(state_of(data))
            if not subcalls.call_of_agent(calls, session) and not bind_events(data, calls, session):
                subcalls.bind_prompt(calls, session, prompt, WORKER)
    except Exception:  # noqa: BLE001
        pass


def on_agent_start(root: Path, task: str, agent_id: str) -> None:
    """The main chat's SubagentStart of a worker names the subagent: bound to the one open call that has none. Never raises."""
    try:
        if not agent_id or not has_calls(tasks.read(root, task)):
            return
        with task_ops.locked(root, task) as data:
            calls = calls_of(state_of(data))
            loose = [key for key, call in subcalls.open_calls(calls, WORKER) if not subcalls.bound(call)]
            if len(loose) == 1 and not subcalls.call_of_agent(calls, agent_id):
                subcalls.bind(calls, loose[0], agent_id, subcalls.BY_ORDER)
    except Exception:  # noqa: BLE001
        pass


def on_child_stop(root: Path, task: str, session: str, message: str = "", stop_reason: str = "") -> Optional[Dict[str, Any]]:
    """The worker's own Stop: its call is over (the first of the ends). The reply is what the Stop carries; without one the `end` line says `reply: false`."""
    if worker_call_of(tasks.read(root, task), session) is None:
        return None  # this session is no worker of the run (a reviewer, a mapper)
    return end_with(root, task, lambda calls: subcalls.end_by_agent(calls, session, "stop"), message, stop_reason, bool(message))


def on_call_return(root: Path, task: str, tool_use_id: str = "", prompt: str = "", result: Any = "", failed: bool = False) -> Optional[Dict[str, Any]]:
    """The `Agent` tool call of a worker came back in the main chat. "Started in background" (Copilot CLI) only names the subagent: nothing ends. Anything else is the reply of a subagent that ran
    inside the call (VS Code), or the failure of a call that never ran: the call ends."""
    ended = None
    if has_calls(tasks.read(root, task)):
        ended = end_with(root, task, lambda calls: subcalls.end_by_return(calls, tool_use_id, prompt, result, failed, WORKER)["ended"], str(result or ""), "failed" if failed else "")
    if ended is None and not failed and tool_use_id and not subcalls.is_background(result):
        late_reply(root, task, str(result or ""), tool_use_id=tool_use_id)  # the call ended already (the subagent's own Stop came first): the reply of `mode: sync` arrives here
    return ended


def guards_writes(data: Optional[Dict[str, Any]]) -> bool:
    """Do the writes of workers need judging? With several workers at once (the switch is 2 or more, or two calls are open): yes. With one at a time nothing is looked at."""
    return bool(data) and (workers_for(data) >= 2 or len(open_workers(data)) >= 2)


def in_work(data: Optional[Dict[str, Any]]) -> bool:
    """Is there a run, or a worker call that is open (the workers switch without autorun)? Then the subagent sessions of the task are workers."""
    return bool(data) and (is_on(data) or has_calls(data))


def on_writes(root: Path, task: str, session: str, paths: List[str], kind: str = "") -> Optional[str]:
    """A worker is about to write these files (paths below the task folder). With several workers at once a file belongs to the call that holds it (its step's `files`, or the first worker that writes it)
    until that call ends: another worker is refused (the text says which step holds it). A file nobody holds is let through and held. So is the write of a session that is bound to no call
    (`autorun.deny.unbound`) refused. When one worker runs at a time nothing is looked at. Returns the refusal, or None."""
    seen = tasks.read(root, task)
    if not guards_writes(seen) or not paths or not open_workers(seen):
        return None  # nobody is called: a subagent that writes here is no worker (a reviewer)
    number = bind_writer(root, task, session, kind)
    if number is None and kind and kind != WORKER:
        return None  # a subagent the parent named as another kind (a reviewer, a mapper) is no worker: nothing is claimed for it
    if number is None:  # a guard passes nothing it cannot judge: with several workers at once, a write whose worker is not known is refused
        tally_add(root, task, "denied")
        return say("autorun.deny.unbound", shown=paths[0])
    with task_ops.locked(root, task) as data:
        run = data.get("autorun") if isinstance(data.get("autorun"), dict) else {}
        calls = calls_of(run)
        open_numbers = {call.get("n"): call for _key, call in subcalls.open_calls(calls, WORKER, settings(root)["stale_minutes"])}
        claims = run.setdefault("claims", {})
        if number not in open_numbers:
            return None
        refused = ""
        for path in paths:
            owner = claims.get(path.lower())
            if owner is not None and owner != number and owner in open_numbers:
                refused = say("autorun.deny.claimed", shown=path, step=open_numbers[owner].get("step") or (call_row(root, task, owner) or {}).get("step") or "-", call=owner)
                break
        if not refused:
            hold(run, number, paths)
            data["autorun"] = run
    if refused:
        tally_add(root, task, "denied", call=number)
        return refused
    return None


# --- step 3 (hook and gate): the worker's ledger lines, the held calls, the time of a question -------

WORKER = "worker"
FAILED_STOPS = ("error", "failed", "failure", "aborted", "cancelled", "canceled", "timeout")
REPLY_DONE = re.compile(r"^\s*DONE:\s*(.*)$", re.MULTILINE)
SUMMARY_SHOWN = 300
REPLY_QUESTION = re.compile(r"^\s*QUESTION:\s*(.*)$", re.MULTILINE)
REPLY_REFUSED = re.compile(r"^\s*REFUSED:\s*(.*)$", re.MULTILINE)
NO_WAY = re.compile(r"^(?:none)?\s*(?:[.;,:!]|$)", re.IGNORECASE)  # `took: none`, also `took: none. I changed no files`; not `took: none of the columns`
ASK_WAIT_MAX = 24 * 3600  # a wait longer than this is not a person answering: it is a stale mark


def ledger_start(root: Path, task: str, tool_input: Dict[str, Any], session: str = "", call: Optional[int] = None, key: str = "") -> None:
    """A worker call was let through (`on_subagent_call` counted it as call number `call`, key `key`): the `start` line, and a fresh tally of its own (`autorun-call-<n>.json`). Never raises."""
    try:
        data = tasks.read(root, task) or {}
        run = state_of(data)
        call = call if isinstance(call, int) and not isinstance(call, bool) else int(run.get("worker_calls", 0))
        prompt = str((tool_input or {}).get("prompt") or "")
        found = step_for(root, task, prompt)
        ledger_append(root, task, {
            "event": "start", "call": call, "at": utc_now(), "step": found["n"] if found else None, "text": found["text"][:STEP_SHOWN] if found else "",
            "model": str((tool_input or {}).get("model") or ""), "session": session, "agent_id": "", "tool_use_id": key,
        })
        tally: Dict[str, Any] = {"call": call, "files": [], "denied": 0, "held": 0, "pos": autorun_spend.position(data)}
        if workers_for(data) < 2 and len(open_workers(data)) < 2:
            tally["before"] = hashes_of(root, task)  # one worker at a time: whatever changed in the folder is this call's
        else:
            tally["hook_only"] = True  # several at once: a file written through the terminal cannot be told from another worker's
        atomic_write(state_dir(root, task) / tally_name(call), tally)
    except Exception:  # noqa: BLE001
        pass


def hashes_of(root: Path, task: str) -> Dict[str, str]:
    """path -> sha256 of the result files now. A write through the terminal (`cat >> file`) fires no write hook, so the `end` line compares the files, not only the hooks."""
    try:
        return {item["path"]: item["sha256"] for item in tasksnap.listing(root, task)}
    except Exception:  # noqa: BLE001
        return {}


def changed_files(root: Path, task: str, tally: Dict[str, Any]) -> List[str]:
    """What the call changed: the paths the write hooks saw, plus every result file added, changed or removed since the `start` line (the terminal writes)."""
    found = [str(item) for item in (tally.get("files") or [])]
    before = tally.get("before")
    if isinstance(before, dict):
        now = hashes_of(root, task)
        found += [path for path in sorted(set(before) | set(now)) if before.get(path) != now.get(path) and path not in found]
    return found


def reply_result(message: str, stop_reason: str = "") -> str:
    """`done`, `parked` (a `QUESTION:` line without a way taken: `took: none`, or no `took:`) or `failed` (the engine says the call ended in error)."""
    lines = [line.strip() for line in str(message or "").splitlines() if line.strip()]
    if str(stop_reason or "").strip().lower() == "stopped" or (lines and lines[-1] == "STOPPED"):
        return "stopped"  # K1: the person stopped the run while this call ran (`halt`); a refused worker ends its reply with `STOPPED`
    if str(stop_reason or "").strip().lower() in FAILED_STOPS:
        return "failed"
    found = REPLY_QUESTION.search(str(message or ""))
    if not found:
        return "parked" if REPLY_REFUSED.search(str(message or "")) and not REPLY_DONE.search(str(message or "")) else "done"  # (autorun fence) `REFUSED:` with no `DONE:`: the step was not done
    _asked, sep, took = found.group(1).rpartition("| took:")
    return "parked" if not sep or NO_WAY.match(took.strip()) else "done"


def summary_of(message: str) -> str:
    """The worker's `DONE:` line (the last one), white space squeezed, at most `SUMMARY_SHOWN` characters; "" when the reply has none. The main agent reads only this."""
    found = REPLY_DONE.findall(str(message or ""))
    return " ".join(found[-1].split())[:SUMMARY_SHOWN] if found else ""


def call_credits(root: Path, task: str, tally: Dict[str, Any], agent: str = "") -> Dict[str, Any]:
    """`credits` of one worker call. With the subagent known: its own usage rows in the events file (`agentId`), exact whatever else runs. Else the usage in the events file between the `start` byte and now
    (`approx` when a usage row could not be named, or when other workers ran at the same time). {} when it cannot be read."""
    start = tally.get("pos")
    if not isinstance(start, int) or isinstance(start, bool):
        return {}
    data = tasks.read(root, task) or {}
    if agent:
        own = autorun_spend.credits_of_agent(data, agent, start)
        if own is not None:
            return {"credits": round(float(own), 4)}
    stop = autorun_spend.position(data)
    got = autorun_spend.credits_between(data, start, stop) if isinstance(stop, int) else None
    if not got:
        return {}
    found: Dict[str, Any] = {"credits": round(float(got["credits"]), 4)}
    if got.get("approx") or tally.get("hook_only"):
        found["approx"] = True
    return found


def write_end(root: Path, task: str, call: Dict[str, Any], message: str = "", stop_reason: str = "", reply: bool = True) -> None:
    """The `end` line of an ended call (`subcalls` returns it with its `result`): the files, the refused and held calls and the Credits of this call alone. Never raises."""
    try:
        number = call.get("n")
        tally = tally_of(root, task, number)
        same = tally.get("call") == number
        result = str(call.get("result") or "done")
        parked = same and park_if_refused(root, task, number, tally, message)
        row = {
            "event": "end", "call": number, "at": utc_now(), "result": "parked" if parked else reply_result(message, stop_reason) if result == "done" else result, "credits": None,
            "files": changed_files(root, task, tally) if same else [], "denied": int(tally.get("denied", 0)) if same else 0, "held": int(tally.get("held", 0)) if same else 0,
            "summary": summary_of(message),
        }
        if same and tally.get("hook_only"):
            row["files_hook_only"] = True
        if call.get("agent"):
            row["agent_id"] = call["agent"]
        if not reply:
            row["reply"] = False
        row.update(call_credits(root, task, tally, str(call.get("agent") or "")) if same else {})
        ledger_append(root, task, row)
        if row["result"] == "done":
            went_round(root, task, number, message)
    except Exception:  # noqa: BLE001
        pass


def said_done(tally: Dict[str, Any], message: str) -> bool:
    """Does the reply say the step is done? Not when a write to an outside system was refused (`outside` in the tally) and the reply still names a refusal or a question with no way taken: there is no other way
    to that write, so it was not made."""
    text = str(message or "")
    return bool(REPLY_DONE.search(text)) and not (int(tally.get("outside", 0) or 0) and (REPLY_REFUSED.search(text) or reply_result(text) == "parked"))


def went_round(root: Path, task: str, number: Any, message: str) -> None:
    """A worker answered `DONE:`: what call `number` or an earlier call of this run was refused for its step is not needed any more; those held lines are ticked."""
    started = call_row(root, task, number) if number is not None else None
    step = started.get("step") if started else None
    if not said_done(tally_of(root, task, number), message) or not isinstance(step, int) or step < 1:
        return
    with task_ops.locked(root, task) as data:
        close_held(root, task, data, OTHER_WAY, step=step, since=str(state_of(data).get("started_at") or ""))


def park_if_refused(root: Path, task: str, number: Any, tally: Dict[str, Any], message: str) -> bool:
    """(autorun fence) A worker call ends that was refused a call only the person could approve (`worker_held` in its tally) and whose reply has no `DONE:` (a `REFUSED:`, no reply, a lost call):
    its step is parked, so the run goes on with other steps and ends `blocked` when only such steps are left. A worker that found another way and said `DONE:` leaves its step to the agent as usual.
    Returns whether a step was parked."""
    if not int(tally.get("worker_held", 0) or 0) or said_done(tally, message):
        return False
    started = call_row(root, task, number) if number is not None else None
    step = started.get("step") if started else None
    return isinstance(step, int) and step > 0 and bool(park_step(root, task, step))


def ledger_end(root: Path, task: str, message: str = "", stop_reason: str = "", agent_id: str = "") -> None:
    """The main chat's SubagentStop of a worker: the `end` line of the call it ends, if that call is still open (its own Stop may have ended it already). With the subagent's id: that call. Without it
    (VS Code): the call, when only one is open; with several open and no id nobody can tell which one it is, and the return of each call ends it. Never raises."""

    def work(calls: Dict[str, Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        open_ones = subcalls.open_calls(calls, WORKER, subcalls.STALE_MINUTES * 1000)
        if agent_id:
            found = subcalls.end_by_agent(calls, agent_id, "subagent_stop")
            if found is not None or subcalls.call_of_agent(calls, agent_id):
                return found
        if len(open_ones) == 1 and (not agent_id or not subcalls.bound(open_ones[0][1])):  # an id that is no call's: the one call that has no subagent yet; a call bound to another subagent is not this one's
            return subcalls.finish(calls, open_ones[0][0], "subagent_stop")
        if not calls and not agent_id:  # a run begun before calls were kept: the ledger knows the call that is open
            started = open_call(root, task)
            if started is not None:
                return {"kind": WORKER, "n": started.get("call"), "agent": "", "result": "done", "ended_by": "subagent_stop", "key": ""}
        return None

    if end_with(root, task, work, message, stop_reason, True) is None and message and agent_id:
        late_reply(root, task, message, agent=agent_id, stop_reason=stop_reason)


def late_reply(root: Path, task: str, message: str, tool_use_id: str = "", agent: str = "", stop_reason: str = "") -> None:
    """The reply of a worker came after its call ended (the subagent's own Stop is first on Copilot CLI; with `mode: sync` the reply is in the main chat's PostToolUse of the `Agent` call and in the main
    chat's SubagentStop). The call is not ended twice: a `reply` line says what the worker said (`summary`, `result`), once, for a call whose `end` line has no summary; the card and the view merge it. Never raises."""
    try:
        summary = summary_of(message)
        number: Any = None
        state: Dict[Any, Dict[str, Any]] = {}
        for row in ledger_read(root, task):
            call = row.get("call")
            if row.get("event") == "start":
                state[call] = {"tool": row.get("tool_use_id"), "end": None, "reply": False}
            elif call in state and row.get("event") == "end":
                state[call]["end"] = row
            elif call in state and row.get("event") == "reply":
                state[call]["reply"] = True
        for call, found in state.items():
            if found["end"] is not None and not found["reply"] and not found["end"].get("summary") and ((tool_use_id and found["tool"] == tool_use_id) or (agent and found["end"].get("agent_id") == agent)):
                number = call
        if number is None or (not summary and reply_result(message, stop_reason) == "done"):
            return
        left = bool(summary) and not said_done(tally_of(root, task, number), message)  # a write outside was refused and not made: the step stays parked
        result = "parked" if left else reply_result(message, stop_reason)
        ledger_append(root, task, {"event": "reply", "call": number, "at": utc_now(), "summary": summary, "result": result})
        if result == "done":
            went_round(root, task, number, message)
        if summary and not left and state[number]["end"].get("result") == "parked":  # (autorun fence) the end came before the reply and parked the refused step; the worker found another way: the agent checks and ticks it
            started = call_row(root, task, number)
            if started and isinstance(started.get("step"), int):
                reopen_step(root, task, started["step"])
    except Exception:  # noqa: BLE001
        pass
