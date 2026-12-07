"""Where a task's time and usage went (M12-1, M6-6): the numbers behind `task report` and the board.

It reads three things and writes nothing:
  .task/task.json               the task's events: which session picked it up, approvals, checks, promote, close
  the hook log of each session  which prompts were the task's; refusals, confirmations, blocked stops
  Copilot's own session record  per prompt: model time, tool time, time a permission waited, subagents, usage

Copilot's record may be missing (another machine, a cleaned folder, a format this code does not know). Then the hook
log alone gives the time of each prompt and the tool calls, and there is no usage: `source` says which it was.

Nothing here copies a prompt, a tool argument or a result. Every number is a fact from a log; `findings` puts the
largest ones into sentences and judges nothing.
"""

from __future__ import annotations

import bisect
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core import copilot_events, messages, render, tasks
from core.logs import read_session
from core.paths import utc_now

from . import common, taskstages

ATTACH_EVENTS = ("start", "resume", "new-round")
SESSION_IN_DETAIL = re.compile(r"(?:会话|session) (\S+)")  # the note of either language (`task.note.session`)
MATCH_SECONDS = 5.0  # a user message in Copilot's record and its UserPromptSubmit in the hook log are the same prompt
HOOK_EARLY_SECONDS = 30.0  # the hook may log a prompt this much before Copilot writes its message: 6 s on a work PC (2026-11-17), and the second prompt was taken for a queued one
TOP = 5
FINDINGS_KEPT = 8
CACHE_CALLS_KEPT = 500  # the model calls the cache chart draws: the latest ones
CACHE_COLD_WRITE_MIN = 20000  # tokens written again after a cache ran out: fewer is not worth a finding
SUBAGENT_TOOLS = ("task", "runSubagent", "agent")  # the tool that starts a subagent, as the engines name it
# The stages of a prompt are the steps of the task's ribbon (taskstages), and the independent check between developing and the
# write-back. The event that moves a task that writes back into a stage; a prompt is in the stage of the last such event before its end.
CHECK = "check"
STAGE_OF_EVENT = {
    "confirm-req": "plan", "approve-plan": "developing", "review-start": CHECK, "promote-dry-run": "writeback", "approve-promote": "writeback",
    "promote-partial": "writeback", "promote": "done", "new-round": "requirement",
}
ENV_STAGE = "env:"  # a test task's environment: `env:DEV`
WAIT_OF_EVENT = {"approve-plan": "plan", "approve-promote": "promote", "review-extend": "review", "review-waive": "review", "recover": "recover"}
SOURCE_EVENTS, SOURCE_LOG, SOURCE_NONE = "copilot-events", "hook-log", "none"
PROMPT_CHARS = 300


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, **values)


clock = render.duration  # a length of time in words; the sentences and the cards must agree


def share(part: Optional[float], whole: Optional[float]) -> float:
    return round(part / whole, 4) if part and whole else 0.0


def percent(value: float) -> str:
    return f"{value * 100:.0f}%"


def amount(value: Optional[float]) -> str:
    """A usage number without noise: 66.6, 9, 31,104."""
    if value is None:
        return "-"
    if abs(value - round(value)) < 0.05:
        return f"{int(round(value)):,}"
    return f"{value:,.1f}"


# --- which sessions, which prompts ---------------------------------------------------------------


def attaches(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every time a session picked the task up: (session, surface, when). From `sessions`; tasks older than that list only have events."""
    found: Dict[Tuple[str, int], Dict[str, Any]] = {}
    for item in data.get("sessions") or []:
        at = copilot_events.seconds(item.get("at"))
        if item.get("session_id") and at is not None:
            found[(item["session_id"], int(at))] = {"session_id": item["session_id"], "surface": item.get("surface") or "vscode", "at": at}
    for event in data.get("events") or []:
        at = copilot_events.seconds(event.get("at"))
        match = SESSION_IN_DETAIL.search(str(event.get("detail", ""))) if event.get("what") in ATTACH_EVENTS else None
        if match and at is not None:
            found.setdefault((match.group(1), int(at)), {"session_id": match.group(1), "surface": data.get("surface") or "vscode", "at": at})
    if not found and data.get("session_id"):
        at = copilot_events.seconds(data.get("created_at")) or 0.0
        found[(data["session_id"], int(at))] = {"session_id": data["session_id"], "surface": data.get("surface") or "vscode", "at": at}
    return sorted(found.values(), key=lambda item: item["at"])


def closes(data: Dict[str, Any]) -> List[float]:
    return [at for at in (copilot_events.seconds(event.get("at")) for event in data.get("events") or [] if event.get("what") == "close") if at is not None]


def user_prompts(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The user's prompts in a hook log, in order."""
    found = []
    for row in rows:
        at = copilot_events.seconds(row.get("at"))
        if row.get("event") == "UserPromptSubmit" and not row.get("from_subagent") and not row.get("continuation") and at is not None:
            found.append({"at": at, "row": row})
    return found


def mark_owned(task: str, prompts: List[Dict[str, Any]], picked_up: List[float], closed: List[float]) -> None:
    """Set `mine` on each hook prompt: was it a prompt of this task.

    The log names the task of a prompt (since 1.2.0). A prompt that has no name is the task's when the session picked
    the task up during it, or, in an older log, when the session held a task then and this task was its last pick.
    """
    for index, prompt in enumerate(prompts):
        row, at = prompt["row"], prompt["at"]
        until = prompts[index + 1]["at"] if index + 1 < len(prompts) else float("inf")
        opened_here = any(at <= moment < until for moment in picked_up)
        if "task" in row:
            prompt["mine"] = row["task"] == task or opened_here
            continue
        before = [moment for moment in picked_up if moment <= at]
        held = bool(before) and not any(before[-1] < moment <= at for moment in closed)
        prompt["mine"] = opened_here or (row.get("kind") == "task" and held)


def merge(into: Dict[str, Any], other: Dict[str, Any]) -> None:
    """A message Copilot queued by itself (the reason of a blocked Stop) goes on with the prompt before it."""
    into["end"] = max(into["end"], other["end"])
    for key in ("turns", "model_s", "turn_s", "approval_s", "hook_s", "subagent_s"):
        into[key] += other[key]
    for key in ("tools", "subagents", "skills", "compactions", "cache_calls", "thinks", "spends", "docs", "calls"):
        into[key].extend(other.get(key) or [])
    for name in other["models"]:
        if name not in into["models"]:
            into["models"].append(name)
    for key in ("aiu", "premium_requests", "input_tokens", "output_tokens"):
        if other.get(key) is not None:
            into[key] = (into.get(key) or 0) + other[key]
    if other["context_tokens"] is not None:
        into["context_tokens"] = other["context_tokens"]


RUNS_KEPT = 40  # model runs one prompt sends to the page, the first ones: a prompt with more is cut and says how many were left out


def model_runs(calls: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The model calls of one prompt as runs (1.7.38, F3 M): calls in a row with the same model and effort are one run. `{runs: [{model, effort, calls, reasoning_tokens}], calls, more}`.
    `reasoning_tokens` is None when no call of the run gave a number. Nothing is made up: a prompt the record gave no call for has no runs, and the page shows no mark."""
    runs: List[Dict[str, Any]] = []
    for call in calls:
        if runs and (runs[-1]["model"], runs[-1]["effort"]) == (call["model"], call["effort"]):
            runs[-1]["calls"] += 1
            if call["reasoning"] is not None:
                runs[-1]["reasoning_tokens"] = (runs[-1]["reasoning_tokens"] or 0) + call["reasoning"]
        else:
            runs.append({"model": call["model"], "effort": call["effort"], "calls": 1, "reasoning_tokens": call["reasoning"]})
    return {"runs": runs[:RUNS_KEPT], "calls": len(calls), "more": max(0, len(runs) - RUNS_KEPT)}


def from_events(record: Dict[str, Any], hook_prompts: List[Dict[str, Any]], picked_up: List[float]) -> List[Dict[str, Any]]:
    """Copilot's record cut into the user's prompts, each with `mine`."""
    found: List[Dict[str, Any]] = []
    used: set = set()  # each prompt of the hook log is one message of the record
    for prompt in record["prompts"]:
        if prompt.get("compact"):  # no hook runs for /compact: it belongs where the prompt before it does (1.6.113)
            prompt["mine"] = bool(found[-1]["mine"]) if found else bool(picked_up) and prompt["at"] >= picked_up[0]
            found.append(prompt)
            continue
        near = sorted((item for index, item in enumerate(hook_prompts) if index not in used and -HOOK_EARLY_SECONDS <= item["at"] - prompt["at"] <= MATCH_SECONDS),
                      key=lambda item: abs(item["at"] - prompt["at"]))
        if near:
            used.add(next(index for index, item in enumerate(hook_prompts) if item is near[0]))
        before = next((item for item in reversed(found) if not item.get("compact")), None)  # a queued message goes on with a message, never with a /compact
        if hook_prompts and not near and before is not None:
            merge(before, prompt)
            continue
        if not hook_prompts and prompt["queued"] and before is not None:
            merge(before, prompt)
            continue
        if near:
            prompt["mine"] = bool(near[0]["mine"])
        elif hook_prompts:
            earlier = [item for item in hook_prompts if item["at"] <= prompt["at"] + MATCH_SECONDS]
            prompt["mine"] = bool(earlier and earlier[-1]["mine"])
        else:
            prompt["mine"] = bool(picked_up) and prompt["end"] >= picked_up[0]
        found.append(prompt)
    return found


def from_hook_log(rows: List[Dict[str, Any]], hook_prompts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Without Copilot's record: each prompt runs until the last hook call before the next one. No model time, no usage."""
    found = []
    for index, item in enumerate(hook_prompts):
        until = hook_prompts[index + 1]["at"] if index + 1 < len(hook_prompts) else float("inf")
        prompt = copilot_events.new_prompt(item["at"])
        prompt["mine"] = item["mine"]
        prompt["model_s"] = prompt["turn_s"] = None
        started: Dict[str, List[float]] = {}
        for row in rows:
            at = copilot_events.seconds(row.get("at"))
            if at is None or not item["at"] <= at < until:
                continue
            prompt["end"] = max(prompt["end"], at)
            name = row.get("tool_name") or ""
            if row.get("event") == "PreToolUse":
                started.setdefault(name, []).append(at)
                if row.get("skill"):
                    prompt["skills"].append(row["skill"])
            elif row.get("event") in ("PostToolUse", "PostToolUseFailure") and started.get(name):
                prompt["tools"].append({"name": name, "seconds": max(0.0, at - started[name].pop(0)), "ok": row["event"] == "PostToolUse", "result_tokens": None})
        for name, times in started.items():  # refused, or its end was not logged (a tool the PostToolUse hook is not started for, `core/postmatch.py`, never has one: its time is unknown, and counts as none)
            prompt["tools"].extend({"name": name, "seconds": 0.0, "ok": True, "result_tokens": None} for _at in times)
        found.append(prompt)
    return found


def prompt_chars(root: Path) -> int:
    """Policy task.json `report.prompt_chars`: how much of what the user typed the page shows for a prompt. 0: nothing."""
    value = (common.config.policy_or_empty(root, common.POLICY_NAME).get("report") or {}).get("prompt_chars")
    return max(0, common.config.whole(value, PROMPT_CHARS))


def session_prompts(root: Path, task: str, session_id: str, surface: str, picked_up: List[float], closed: List[float], use_events: bool) -> Dict[str, Any]:
    rows = read_session(root, surface, session_id)
    hook_prompts = user_prompts(rows)
    mark_owned(task, hook_prompts, picked_up, closed)
    hint = next((row["transcript"] for row in rows if row.get("transcript")), "")
    path = copilot_events.events_path(session_id, hint) if use_events else None
    record = copilot_events.read(path, prompt_chars(root)) if path is not None else None
    if record is not None:
        prompts, source = from_events(record, hook_prompts, picked_up), SOURCE_EVENTS
    elif hook_prompts:
        prompts, source = from_hook_log(rows, hook_prompts), SOURCE_LOG
    else:
        prompts, source = [], SOURCE_NONE
    for index, prompt in enumerate(prompts):
        prompt["session_id"] = session_id
        prompt["next_at"] = prompts[index + 1]["at"] if index + 1 < len(prompts) else None
    children = common.child_sessions(root, surface, session_id, "")
    return {"session_id": session_id, "surface": surface, "source": source, "prompts": prompts, "rows": rows + [row for child in children for row in child["rows"]]}


# --- numbers -------------------------------------------------------------------------------------


def stage_at(events: List[Tuple[float, str, str]], moment: float, kind: str = "dev", envs: Tuple[str, ...] = ()) -> str:
    """The stage of the task at `moment`, from its events `(at, what, detail)`. `envs`: a test task's environments, in the guide's order.

    A check that does not pass sends the task back to developing (the fixes are developing). A test task is at the environment it
    handed to the person or recorded last; a pass moves it to the next one."""
    if kind == "test":
        return test_stage_at(events, moment, envs)
    if kind not in taskstages.WRITES_BACK:
        return "doing"
    stage = "requirement"
    for at, what, detail in events:
        if at > moment:
            break
        if what == "review" and detail.startswith("round-"):
            words = detail.split()
            if len(words) > 1 and words[1] != "PASS" and "invalid" not in words:
                stage = "developing"
            continue
        stage = STAGE_OF_EVENT.get(what, stage)
    return stage


def prompt_stage(events: List[Tuple[float, str, str]], prompt: Dict[str, Any], kind: str, envs: Tuple[str, ...]) -> str:
    """The stage at the end of the prompt; but the prompt that made the write-back (or the last test pass) is still that work, not done."""
    found = stage_at(events, prompt["end"], kind, envs)
    if found == "done":
        before = stage_at(events, prompt["at"], kind, envs)
        if before != "done":
            return before
    return found


# The stages of a task that writes back, from its events and from when REQ.md and PLAN.md were written (1.6.109). A prompt often runs through several stages:
# the agent drafts the requirement and goes on to the plan in one turn, or the person confirms REQ.md while the turn runs, or a turn of developing ends with the
# dry run. So a prompt is cut at each change and every part counts in its own stage (`shares`).
#   requirement: the start, a new round, and REQ.md changed again after it was confirmed, or after the plan was written in an earlier prompt
#   plan:        the first write of PLAN.md in the requirement, or the person confirms REQ.md
#   developing:  the person approves the plan; a check that does not pass sends the task back to it
REOPENS = ("plan", "developing", CHECK, "writeback")


def task_doc_writes(data: Dict[str, Any], prompts: List[Dict[str, Any]], name: str) -> List[Tuple[float, str]]:
    """When REQ.md (`req`) and PLAN.md (`plan`) were written: what the hook noted (`doc_writes`), and for an older task what Copilot's record shows of the
    task's own folder. The same write seen twice (within 2 s) counts once."""
    found = [(at, str(item.get("doc"))) for item, at in ((item, copilot_events.seconds(item.get("at"))) for item in data.get("doc_writes") or [] if isinstance(item, dict)) if at is not None]
    found += [(item["at"], item["doc"]) for prompt in prompts for item in prompt.get("docs") or [] if str(item.get("task", "")).lower() == name.lower()]
    kept: List[Tuple[float, str]] = []
    for at, doc in sorted(found):
        if doc in ("req", "plan") and not any(other == doc and abs(at - when) <= 2.0 for when, other in kept[-4:]):
            kept.append((at, doc))
    return kept


def timeline(marked: List[Tuple[float, str, str]], docs: List[Tuple[float, str]], starts: List[float]) -> List[Tuple[float, str]]:
    """The stage of a task that writes back from each moment on: `[(at, stage)]`. `starts`: when each of the task's prompts began (a write is in the prompt that began last before it)."""
    moments = sorted([(at, 0, what, detail) for at, what, detail in marked] + [(at, 1, "doc:" + doc, "") for at, doc in docs], key=lambda item: (item[0], item[1]))
    stage, confirmed, plan_prompt = "requirement", False, None
    points: List[Tuple[float, str]] = []
    for at, _order, what, detail in moments:
        prompt = bisect.bisect_right(starts, at)
        if what == "doc:plan":
            if stage == "requirement":
                stage = "plan"
            if stage == "plan" and plan_prompt is None:
                plan_prompt = prompt
        elif what == "doc:req":
            if stage in REOPENS and (confirmed or (plan_prompt is not None and prompt > plan_prompt)):
                stage, confirmed, plan_prompt = "requirement", False, None  # the requirement changed: back to it, and the plan is made again after it
        elif what in ("start", "new-round"):
            stage, confirmed, plan_prompt = "requirement", False, None
        elif what == "confirm-req":
            stage, confirmed = "plan", True
        elif what == "review" and detail.startswith("round-"):
            words = detail.split()
            if len(words) > 1 and words[1] != "PASS" and "invalid" not in words:
                stage = "developing"
        elif what in STAGE_OF_EVENT:
            stage = STAGE_OF_EVENT[what]
            if what == "approve-plan":
                confirmed, plan_prompt = True, None  # a plan is approved only on a confirmed requirement
        else:
            continue
        points.append((at, stage))
    return points


def stage_of_point(points: List[Tuple[float, str]], moment: float) -> str:
    found = bisect.bisect_right([at for at, _stage in points], moment)
    return points[found - 1][1] if found else "requirement"


def prompt_parts(prompt: Dict[str, Any], stage_now: Any, cuts: List[float]) -> List[Tuple[str, float, float]]:
    """The parts of a prompt by stage: `[(stage, from, to)]`, cut at the moments the stage may change (`cuts`). A part after the write-back (done) is still
    that work when the prompt began before it, and a prompt that begins at done and opens a new round is that round's work from its start; consecutive parts
    of one stage are one."""
    begin, end = prompt["at"], max(prompt["at"], prompt["end"])
    edges = [begin] + sorted(at for at in set(cuts) if begin < at < end) + [end]
    parts: List[Tuple[str, float, float]] = []
    for start, stop in zip(edges, edges[1:] or [end]):
        stage = stage_now(start)
        if stage == "done" and parts:
            stage = parts[-1][0]
        if parts and parts[-1][0] == stage:
            parts[-1] = (stage, parts[-1][1], stop)
        else:
            parts.append((stage, start, stop))
    if len(parts) > 1 and parts[0][0] == "done":
        parts[1] = (parts[1][0], parts[0][1], parts[1][2])
        del parts[0]
    return parts or [(stage_now(begin), begin, end)]


def shares(prompt: Dict[str, Any], entry: Dict[str, Any], parts: List[Tuple[str, float, float]]) -> List[Dict[str, Any]]:
    """The prompt's numbers given to its parts by when each thing happened: the model's thinking, the tool calls, the subagents and the usage by their own
    moment; what has no moment (the hook log alone) by the part's share of the time."""
    whole = sum(stop - start for _stage, start, stop in parts)
    def index(moment: Any) -> Optional[int]:
        if not isinstance(moment, (int, float)):
            return None
        for number, (_stage, start, stop) in enumerate(parts):
            if moment < stop or number == len(parts) - 1:
                return number
        return None
    biggest = max(range(len(parts)), key=lambda number: parts[number][2] - parts[number][1])
    fraction = [((stop - start) / whole) if whole > 0 else (1.0 if number == biggest else 0.0) for number, (_stage, start, stop) in enumerate(parts)]
    out = [{"n": entry["n"], "stage": stage, "active_s": (entry["active_s"] or 0.0) * fraction[number], "tool_calls": 0, "failed_tool_calls": 0, "subagents": 0,
            "model_s": None, "subagent_s": None, "aiu": None, "input_tokens": None, "output_tokens": None} for number, (stage, _start, _stop) in enumerate(parts)]
    def spread(key: str, total: Optional[float], marks: List[Tuple[Any, float]]) -> None:
        if total is None:
            return
        timed = [(index(at), value) for at, value in marks if index(at) is not None]
        weight = sum(value for _at, value in timed)
        for number, share in enumerate(out):
            mine = sum(value for at, value in timed if at == number)
            share[key] = total * (mine / weight if weight > 0 else fraction[number])
    spread("model_s", entry.get("model_s"), [(think["at"], think["seconds"]) for think in prompt.get("thinks") or []])
    spread("subagent_s", entry.get("subagent_s"), [(run["at"], run["seconds"]) for run in prompt.get("subagents") or []])
    calls = [(mark["at"], (mark.get("input_tokens") or 0) + (mark.get("output_tokens") or 0)) for mark in prompt.get("spends") or [] if "input_tokens" in mark or "output_tokens" in mark]
    credits = [(mark["at"], mark["aiu"]) for mark in prompt.get("spends") or [] if mark.get("aiu") is not None]
    exact = any(not mark.get("rest") for mark in prompt.get("spends") or [] if mark.get("aiu") is not None)  # each model call's own credits (copilot_events CREDITS)
    spread("aiu", prompt.get("aiu"), credits if exact else (calls or credits))  # an older record has only the checkpoints, at the end of a turn: the tokens of the calls say when
    for key in ("input_tokens", "output_tokens"):
        spread(key, prompt.get(key), [(mark["at"], mark[key]) for mark in prompt.get("spends") or [] if mark.get(key) is not None])
    for tool in prompt.get("tools") or []:
        share = out[index(tool.get("at")) if index(tool.get("at")) is not None else biggest]
        share["tool_calls"] += 1
        share["failed_tool_calls"] += 0 if tool["ok"] else 1
    for run in prompt.get("subagents") or []:
        out[index(run.get("at")) if index(run.get("at")) is not None else biggest]["subagents"] += 1
    for share in out:
        for key in ("input_tokens", "output_tokens"):
            if share[key] is not None:
                share[key] = int(round(share[key]))
    return out


def test_stage_at(events: List[Tuple[float, str, str]], moment: float, envs: Tuple[str, ...]) -> str:
    stage = "guide"
    order = [env.upper() for env in envs]
    for at, what, detail in events:
        if at > moment:
            break
        words = detail.replace(":", " ").split()
        if what == "handoff" and len(words) > 1 and words[0] == "tests":
            stage = ENV_STAGE + words[1].upper()
        elif what == "test-record" and len(words) > 3:
            env = words[0].upper()
            stage = ENV_STAGE + env
            if words[-1].upper() == "PASS" and env in order:
                after = order.index(env) + 1
                stage = ENV_STAGE + order[after] if after < len(order) else "done"
        elif what == "close":
            stage = "done"
    return stage


def stage_label(stage: str) -> str:
    if stage.startswith(ENV_STAGE):
        return stage[len(ENV_STAGE):]
    return say(f"stage.{stage}")


def pauses(events: List[Tuple[float, str]]) -> List[Tuple[float, float]]:
    """When the person had the task put aside (`task pause` to `task resume`, or to now)."""
    found: List[Tuple[float, float]] = []
    began: Optional[float] = None
    for at, what in events:
        if what == "pause" and began is None:
            began = at
        elif what in ("unpause", "close") and began is not None:
            found.append((began, at))
            began = None
    if began is not None:
        found.append((began, float("inf")))
    return found


def aside(spans: List[Tuple[float, float]], start: float, end: float) -> float:
    """How much of start..end the task was put aside."""
    return sum(max(0.0, min(end, right) - max(start, left)) for left, right in spans)


def wait_reason(events: List[Tuple[float, str]], start: float, end: float) -> str:
    for at, what in events:
        if start <= at <= end and what in WAIT_OF_EVENT:
            return WAIT_OF_EVENT[what]
    return "reply"


def split(prompt: Dict[str, Any]) -> Dict[str, Optional[float]]:
    """One prompt's time by what it went to. The parts add up to `active_s`."""
    active = max(0.0, prompt["end"] - prompt["at"])
    if prompt["model_s"] is None:
        return {"active_s": active, "model_s": None, "tool_s": None, "approval_s": None, "subagent_s": None, "other_s": None}
    turns = min(prompt["turn_s"], active)
    model = min(prompt["model_s"], turns)
    approval = min(prompt["approval_s"], turns - model)
    subagent = min(prompt["subagent_s"], turns - model - approval)
    return {"active_s": active, "model_s": model, "tool_s": turns - model - approval - subagent, "approval_s": approval, "subagent_s": subagent, "other_s": active - turns}


HELD_DECISIONS = common.HELD_DECISIONS


def count_rows(rows: List[Dict[str, Any]], start: float, end: float) -> Dict[str, int]:
    found = {"denied": 0, "held": 0, "asked": 0, "stop_blocks": 0, "external_calls": 0, "external_denied": 0}
    for row in rows:
        at = copilot_events.seconds(row.get("at"))
        if at is None or not start <= at < end:
            continue
        decision = row.get("decision")
        held = common.is_held(row)  # a call that waits for the person is held, not refused (C12 RB-N6)
        if row.get("external") and row.get("event") == "PreToolUse":  # a call to an outside system the company listed (M43-3)
            found["external_calls"] += 1
            found["external_denied"] += 1 if decision == "deny" and not held else 0
        if held:
            found["held"] += 1
        elif decision == "deny":
            found["denied"] += 1
        elif decision == "ask":
            found["asked"] += 1
        elif decision == "block":
            found["stop_blocks"] += 1
    return found


def add(total: Dict[str, Any], key: str, value: Optional[float]) -> None:
    if value is not None:
        total[key] = (total.get(key) or 0.0) + value


def tool_table(prompts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    table: Dict[str, Dict[str, Any]] = {}
    for prompt in prompts:
        for tool in prompt["tools"]:
            entry = table.setdefault(tool["name"] or "?", {"name": tool["name"] or "?", "calls": 0, "total_s": 0.0, "max_s": 0.0, "failed": 0, "result_tokens": None})
            entry["calls"] += 1
            entry["total_s"] += tool["seconds"]
            entry["max_s"] = max(entry["max_s"], tool["seconds"])
            entry["failed"] += 0 if tool["ok"] else 1
            add(entry, "result_tokens", tool["result_tokens"])
    rows = sorted(table.values(), key=lambda item: (-item["total_s"], -item["calls"], item["name"]))
    for entry in rows:
        entry["total_s"], entry["max_s"] = round(entry["total_s"], 1), round(entry["max_s"], 1)
    return rows


def review_rounds(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    found = []
    for item in (data.get("review") or {}).get("rounds") or []:
        if item.get("after"):
            continue  # a check after the close (1.8.18) is not the task's own: not in its report's checks
        started, finished = copilot_events.seconds(item.get("started_at")), copilot_events.seconds(item.get("finished_at"))
        found.append({
            "number": item.get("number"), "task_round": item.get("task_round"), "verdict": item.get("verdict") or "", "started_at": item.get("started_at", ""),
            "at": started, "seconds": round(finished - started, 1) if started is not None and finished is not None else None, "tokens": None, "model": "",
        })
    return found


def env_names(root: Path, task: str) -> List[str]:
    try:
        return list(taskstages.test_results(root, task)[1])
    except Exception:  # noqa: BLE001 - a guide that cannot be read leaves the stages at the guide
        return []


def stage_table(parts: List[Dict[str, Any]], totals: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The parts of the prompts (`shares`) summed by stage, in the order the task first reached each stage. `prompts`: how many prompts worked in the stage
    (a prompt that ran through two stages counts in both)."""
    order: List[str] = []
    for part in parts:
        if part["stage"] not in order:
            order.append(part["stage"])
    out = []
    for name in order:
        inside = [part for part in parts if part["stage"] == name]
        time_spent = sum(part["active_s"] for part in inside)
        usage = sum(part["aiu"] for part in inside if part["aiu"] is not None) if totals["aiu"] is not None else None
        row: Dict[str, Any] = {
            "stage": name, "label": stage_label(name), "prompts": len({part["n"] for part in inside}), "active_s": round(time_spent, 1),
            "aiu": round(usage, 2) if usage is not None else None, "share_time": share(time_spent, totals["active_s"]), "share_aiu": share(usage, totals["aiu"]),
            "tool_calls": sum(entry["tool_calls"] for entry in inside), "failed_tool_calls": sum(entry["failed_tool_calls"] for entry in inside),
            "subagents": sum(entry["subagents"] for entry in inside),
        }
        for key in ("model_s", "subagent_s", "input_tokens", "output_tokens"):  # None when no prompt of the stage has it (the hook log alone)
            values = [entry.get(key) for entry in inside if entry.get(key) is not None]
            row[key] = (round(sum(values), 1) if key.endswith("_s") else int(sum(values))) if values else None
        out.append(row)
    return out


def task_sessions(root: Path, task: str, data: Dict[str, Any], use_events: bool = True) -> List[Dict[str, Any]]:
    """Each session that picked the task up, with its prompts and `mine` on each (`session_prompts`). The report and the Agent Performance Review count the same prompts."""
    picked, closed = attaches(data), closes(data)
    sessions: List[Dict[str, Any]] = []
    seen = set()
    for item in picked:
        if item["session_id"] in seen:
            continue
        seen.add(item["session_id"])
        moments = [other["at"] for other in picked if other["session_id"] == item["session_id"]]
        sessions.append(session_prompts(root, task, item["session_id"], item["surface"], moments, closed, use_events))
    return sessions


def owned_spans(sessions: List[Dict[str, Any]]) -> Dict[str, List[Tuple[float, float]]]:
    """The times of the task in each session: from each prompt of the task to the next prompt of that session (none: open). What happened then is the task's."""
    return {found["session_id"]: [(prompt["at"], prompt["next_at"] if prompt["next_at"] is not None else float("inf")) for prompt in found["prompts"] if prompt["mine"]]
            for found in sessions}


def build(root: Path, task: str, data: Dict[str, Any], use_events: bool = True, steps: bool = False) -> Dict[str, Any]:
    """The numbers of a task. `steps`: each prompt also says when it ended and when the model thought, for the Trace tab; a report stays the size it was."""
    marked = sorted((at, str(event.get("what", "")), str(event.get("detail", ""))) for at, event in ((copilot_events.seconds(event.get("at")), event) for event in data.get("events") or []) if at is not None)
    events = [(at, what) for at, what, _detail in marked]
    kind = str(data.get("kind") or "")
    envs = tuple(env_names(root, task)) if kind == "test" else ()
    paused = pauses(events)
    sessions = task_sessions(root, task, data, use_events)

    mine: List[Dict[str, Any]] = sorted((prompt for found in sessions for prompt in found["prompts"] if prompt["mine"]), key=lambda prompt: prompt["at"])
    rows_of = {found["session_id"]: found["rows"] for found in sessions}
    starts = round_starts(data)
    if kind in taskstages.WRITES_BACK:
        points = timeline(marked, task_doc_writes(data, mine, str(data.get("name") or task.rsplit("/", 1)[-1])), [prompt["at"] for prompt in mine])
        stage_now: Any = lambda moment: stage_of_point(points, moment)  # noqa: E731
        cuts = [at for at, _stage in points]
    else:
        stage_now = lambda moment: stage_at(marked, moment, kind, envs)  # noqa: E731
        cuts = [at for at, _what, _detail in marked]
    items: List[Dict[str, Any]] = []
    from . import thinkfacts, thinklevel  # loaded here: they read the board's record of what it sent

    thinks = thinkfacts.sent_thinks(root, task)
    held, billed = thinkfacts.rules(root), thinkfacts.billed_prices(mine)
    every = [prompt for found in sessions for prompt in found["prompts"]]
    asked = [thinkfacts.think_near(thinks, prompt["at"]) for prompt in mine]  # the board's decision of each prompt: a wait is claimed once over the messages that put off the same change

    def price(model: str) -> Any:
        return thinklevel.price_of(model, {"prices": billed}, held)

    for number, prompt in enumerate(mine, 1):
        parts = split(prompt)
        until = prompt["next_at"] if prompt["next_at"] is not None else float("inf")
        counted = count_rows(rows_of[prompt["session_id"]], prompt["at"] - 1, until - 1)
        # The wait runs to the next prompt of the task, in whatever session: a person who opens a new chat was away in between.
        following = mine[number]["at"] if number < len(mine) else None
        put_aside = aside(paused, prompt["end"], following) if following is not None else 0.0
        waited = max(0.0, following - prompt["end"] - put_aside) if following is not None else None  # time aside is not waiting
        slowest = max(prompt["tools"], key=lambda tool: tool["seconds"], default=None)
        entry = {
            "n": number, "session_id": prompt["session_id"], "at": utc_text(prompt["at"]), "stage": "",
            "waited_after_s": round(waited, 1) if waited is not None else None,
            "aiu": round(prompt["aiu"], 2) if prompt["aiu"] is not None else None, "premium_requests": prompt["premium_requests"], "context_tokens": prompt["context_tokens"],
            "turns": prompt["turns"], "tool_calls": len(prompt["tools"]), "failed_tool_calls": len([tool for tool in prompt["tools"] if not tool["ok"]]),
            "slowest_tool": {"name": slowest["name"], "seconds": round(slowest["seconds"], 1)} if slowest and slowest["seconds"] >= 1 else None,
            "input_tokens": prompt.get("input_tokens"), "output_tokens": prompt.get("output_tokens"),
            "subagents": len(prompt["subagents"]), "skills": sorted(set(prompt["skills"])), "models": prompt["models"], "model_calls": model_runs(prompt.get("calls") or []), **counted,
            "compactions": [{key: value for key, value in item.items() if key != "at"} for item in prompt["compactions"]],
            "think": asked[number - 1],  # (1.9) the thinking level the person had set when the board sent this prompt, and what the board asked for; None: not sent by the board
            "text": prompt.get("text", ""),  # for the page only: `for_agent` takes it out
            "compact": bool(prompt.get("compact")),  # a /compact the person asked for, not a message (1.6.113)
        }
        if entry["think"]:
            entry["think"]["saved"], entry["think"]["saved_how"] = thinkfacts.saved_of(entry["think"], mine, number - 1, price, every, asked)  # (routing record) an estimate of what the decision saved
            entry["think"]["check"] = thinkfacts.ran_check(entry["think"], (entry["model_calls"] or {}).get("runs"))  # (1.9) what the board asked against what Copilot's record says ran
        if steps:
            entry["until"] = utc_text(prompt["next_at"]) if prompt["next_at"] is not None else ""
            entry["thinks"] = [{"at": utc_text(think["at"]), "seconds": round(think["seconds"], 1)} for think in prompt["thinks"]]
            entry["refused"] = [{"at": tool["at"], "name": str(tool.get("name") or ""), "seconds": round(tool["seconds"], 1), "error": tool.get("error", "")} for tool in prompt["tools"] if not tool["ok"] and tool.get("at") is not None]
        entry.update({key: round(value, 1) if value is not None else None for key, value in parts.items()})
        by_stage = shares(prompt, entry, prompt_parts(prompt, stage_now, cuts))  # 1.6.109: a prompt that runs through several stages counts in each
        entry["stage"] = max(by_stage, key=lambda share: share["active_s"])["stage"]  # where most of its time went
        entry["stages"] = [share["stage"] for share in by_stage]
        entry["stage_label"] = stage_label(entry["stage"])
        entry["stage_labels"] = [stage_label(stage) for stage in entry["stages"]]
        wait = None
        if waited is not None and waited >= 1:
            wait = {"after_prompt": number, "from": utc_text(prompt["end"]), "seconds": round(waited, 1), "reason": wait_reason(events, prompt["end"], following)}
        items.append({
            "round": round_of(starts, prompt["end"]), "prompt": prompt, "entry": entry, "parts": parts, "shares": by_stage, "put_aside": put_aside, "wait": wait,
            "cache_calls": [{
                "n": number, "at": utc_text(call["at"]), "model": call["model"], "input": call["input"], "read": call["read"], "write": call["write"],
                "state": call["state"], "gap_s": call["gap_s"], "life_s": round(call["expires"] - call["at"]) if call["expires"] is not None else None,
            } for call in prompt["cache_calls"]],
            "subagents": [{"prompt": number, "agent": run["agent"], "model": run["model"], "at": run["at"], "seconds": round(run["seconds"], 1), "tokens": run["tokens"], "tool_calls": run["tool_calls"]} for run in prompt["subagents"]],
        })

    reviews = review_rounds(data)
    for item in items:
        for run in item["subagents"]:  # a reviewer run is the check that had started just before it
            earlier = [check for check in reviews if check["at"] is not None and check["at"] <= run["at"] + MATCH_SECONDS]
            if earlier and earlier[-1]["tokens"] is None and run["agent"].lower() == "reviewer":
                earlier[-1].update(tokens=run["tokens"], model=run["model"])
                run["review_round"], run["verdict"] = earlier[-1]["number"], earlier[-1]["verdict"]
            run["at"] = utc_text(run["at"])
    for check in reviews:
        check.pop("at")

    sources = {found["session_id"]: found["source"] for found in sessions}
    created = copilot_events.seconds(data.get("created_at"))
    result = assemble(task, data, items, reviews, sources, created)
    result["routing"] = thinkfacts.routing_summary(thinks, result["prompts"])  # (1.9) what the routing did over the task: counts, and the prompts whose runs differ from the request
    result["sessions"] = [{"session_id": found["session_id"], "source": found["source"], "prompts": len([prompt for prompt in found["prompts"] if prompt["mine"]])} for found in sessions]
    key = key_spend(root, task, [found["session_id"] for found in sessions])
    if key["calls"]:  # 1.10: only a task whose chats ran on the person's API key (the CLI way) has this number
        result["totals"]["key"] = key
    if len(starts) > 1:  # the same numbers once more for each round, from the same inputs: the page switches between them without counting
        result["by_round"] = {}
        for number, begin in starts:
            result["by_round"][str(number)] = assemble(
                task, data, [item for item in items if item["round"] == number], [check for check in reviews if (check["task_round"] or starts[0][0]) == number],
                sources, begin if begin is not None else created)
        result["current_round"] = starts[-1][0]
    return result


def key_spend(root: Path, task: str, sessions: List[str]) -> Dict[str, Any]:
    """1.10 (the CLI way): what the task's calls on the person's own API key cost, estimated from the tokens (`core.byokcost`): `{usd, calls, unpriced}`. Read from each session's
    Copilot record in the board's own Copilot home, or from the task's copy once the clean-up deleted the record (`.task/cli-usage/`). Never raises."""
    from core import acpbridge, byokcost  # loaded here: only a report asks

    return byokcost.sessions_spend(root, acpbridge.home_of(root), tasks.task_dir(root, task), sessions)


def round_starts(data: Dict[str, Any]) -> List[Tuple[int, Optional[float]]]:
    """(round, start) of each round, oldest first. The first starts at None: it takes whatever came before. A single round gives one entry."""
    found = {}
    for item in list(data.get("rounds") or []) + [{"round": data.get("round", 1), "started_at": data.get("round_started_at")}]:
        number = int(item.get("round") or 1)
        found[number] = copilot_events.seconds(item.get("started_at"))
    ordered = sorted(found.items())
    return [(number, None if index == 0 else begin) for index, (number, begin) in enumerate(ordered) if index == 0 or begin is not None]


def round_of(starts: List[Tuple[int, Optional[float]]], moment: float) -> int:
    """The round a prompt belongs to, by its end: the prompt that opens a new round starts before the round does and ends in it."""
    number = starts[0][0]
    for each, begin in starts:
        if begin is not None and begin <= moment:
            number = each
    return number


def assemble(task: str, data: Dict[str, Any], items: List[Dict[str, Any]], reviews: List[Dict[str, Any]], sources: Dict[str, str], created: Optional[float]) -> Dict[str, Any]:
    """The report of the given prompts: the totals, the tables and the findings. `build` calls it for all prompts and for each round."""
    totals: Dict[str, Any] = {
        "prompts": len([item for item in items if not item["prompt"].get("compact")]), "compacts": len([item for item in items if item["prompt"].get("compact")]), "active_s": 0.0, "waiting_s": 0.0, "paused_s": 0.0, "model_s": None, "tool_s": None, "approval_s": None, "subagent_s": None, "other_s": None,
        "tool_calls": 0, "failed_tool_calls": 0, "denied": 0, "held": 0, "asked": 0, "stop_blocks": 0, "external_calls": 0, "external_denied": 0,
        "aiu": None, "premium_requests": None, "subagent_tokens": None, "context_tokens_first": None, "context_tokens_max": None, "compactions": 0,
        "cache_input_tokens": None, "cache_read_tokens": None, "cache_write_tokens": None, "cache_cold_calls": 0, "cache_cold_write_tokens": 0,
    }
    cache_calls: List[Dict[str, Any]] = []
    prompts: List[Dict[str, Any]] = []
    waits: List[Dict[str, Any]] = []
    subagents: List[Dict[str, Any]] = []
    for item in items:
        prompt, entry = item["prompt"], item["entry"]
        prompts.append(entry)
        for key, value in item["parts"].items():
            add(totals, key, value)
        for key in ("tool_calls", "failed_tool_calls", "denied", "held", "asked", "stop_blocks", "external_calls", "external_denied"):
            totals[key] += entry[key]
        add(totals, "aiu", prompt["aiu"])
        add(totals, "premium_requests", prompt["premium_requests"])
        if prompt["context_tokens"] is not None:
            totals["context_tokens_first"] = totals["context_tokens_first"] or prompt["context_tokens"]
            totals["context_tokens_max"] = max(totals["context_tokens_max"] or 0, prompt["context_tokens"])
        totals["compactions"] += len(prompt["compactions"])
        for call, shown in zip(prompt["cache_calls"], item["cache_calls"]):
            for key, name in (("cache_input_tokens", "input"), ("cache_read_tokens", "read"), ("cache_write_tokens", "write")):
                add(totals, key, call[name])
            if call["state"] == "expired":
                totals["cache_cold_calls"] += 1
                totals["cache_cold_write_tokens"] += call["write"]
            cache_calls.append(shown)
        totals["paused_s"] += item["put_aside"]
        if item["wait"] is not None:
            totals["waiting_s"] += item["wait"]["seconds"]
            waits.append(item["wait"])
        for run in item["subagents"]:
            add(totals, "subagent_tokens", run["tokens"])
            subagents.append(run)

    stages = stage_table([share for item in items for share in item["shares"]], totals)

    for key in ("active_s", "waiting_s", "paused_s", "model_s", "tool_s", "approval_s", "subagent_s", "other_s", "aiu"):
        if totals[key] is not None:
            totals[key] = round(totals[key], 2 if key == "aiu" else 1)
    mine = [item["prompt"] for item in items]
    first = mine[0]["at"] if mine else created
    last = max((prompt["end"] for prompt in mine), default=first)
    used = sorted({sources[prompt["session_id"]] for prompt in mine} or {SOURCE_NONE})
    result = {
        "task": task, "name": data.get("name") or task.rsplit("/", 1)[-1], "kind": data.get("kind", ""), "tier": data.get("tier", ""),
        "status": data.get("status", ""), "round": data.get("round", 1), "as_of": utc_now(),
        "source": used[0] if len(used) == 1 else "mixed",
        "sessions": [],
        "span": {"from": utc_text(first) if first is not None else "", "to": utc_text(last) if last is not None else "", "wall_s": round(last - first, 1) if first is not None and last is not None else 0.0},
        "totals": totals, "prompts": prompts, "stages": stages, "tools": tool_table(mine), "subagents": subagents, "reviews": reviews,
        "waits": sorted(waits, key=lambda item: -item["seconds"])[:TOP],
        "cache": {"calls": cache_calls[-CACHE_CALLS_KEPT:], "calls_total": len(cache_calls)},
    }
    result["totals"]["reviews"] = len([item for item in reviews if item["verdict"]])
    from . import thinkfacts  # loaded here, as in `build`

    result["totals"]["think_extra_aiu"] = thinkfacts.extra_credits(prompts)  # (1.9) what the raised thinking levels cost over the default: an estimate from each prompt's credits and the multiplier the board worked out; None: no such prompt
    result["totals"]["review_fails"] = len([item for item in reviews if item["verdict"] and item["verdict"] != "PASS"])
    result["findings"] = findings(result)
    result["ran"] = ran_of(prompts)
    return result


def ran_of(prompts: List[Dict[str, Any]]) -> Dict[str, Any]:
    """(1.9.2, U1) What the task ran on, from the prompts of one report: `{models, latest, peak, end}`. Nothing is guessed: a figure the record does not give is None.

    `models`: each model a prompt ran on, in the order it first ran, with its prompts and the credits of those prompts. A prompt counts for the model that made most of its calls (the first one on a tie), the way the
    mark of a prompt says it; a prompt with no record of its calls counts for the model the record names for it, if it names one. A /compact the person asked for is not a prompt. `latest`: the model and the effort of the newest
    prompt that has one. `peak`: the largest context the record gives (`tokens`), the round of that prompt, and what share of the window it was (`percent`: None when no window is known: the board's decision of a prompt
    carries the window of its chat, a compaction carries the limit of the model). `end`: the context of the newest prompt that has one."""
    order: List[str] = []
    seen: Dict[str, Dict[str, Any]] = {}
    latest: Optional[Dict[str, Any]] = None
    window: Optional[int] = None
    peak: Optional[Dict[str, Any]] = None
    end: Optional[int] = None
    for entry in prompts:
        if entry.get("compact"):
            continue
        runs = list((entry.get("model_calls") or {}).get("runs") or [])
        if runs:
            totals: Dict[str, int] = {}
            for run in runs:
                totals[run["model"]] = totals.get(run["model"], 0) + int(run.get("calls") or 0)
            model = max(totals, key=lambda name: (totals[name], -[run["model"] for run in runs].index(name)))
            latest = {"model": runs[-1]["model"], "effort": runs[-1].get("effort") or ""}
        else:
            named = [name for name in entry.get("models") or [] if name]
            model = named[-1] if named else ""
        if model:
            if model not in seen:
                order.append(model)
                seen[model] = {"model": model, "prompts": 0, "aiu": None}
            seen[model]["prompts"] += 1
            if entry.get("aiu") is not None:
                # 1.9.7 (C7): the credits go to the model of each call (a subagent's calls name theirs); what no call names (a checkpoint's rest, an old record) stays with the prompt's own model
                by_call: Dict[str, float] = {}
                for spend in entry.get("spends") or []:
                    if spend.get("model") and spend.get("aiu") is not None and not spend.get("rest"):
                        by_call[spend["model"]] = by_call.get(spend["model"], 0.0) + float(spend["aiu"])
                rest = float(entry["aiu"]) - sum(by_call.values())
                shares = dict(by_call)
                shares[model] = shares.get(model, 0.0) + rest
                for name, value in shares.items():
                    if name not in seen:
                        order.append(name)
                        seen[name] = {"model": name, "prompts": 0, "aiu": None}
                    seen[name]["aiu"] = round((seen[name]["aiu"] or 0.0) + max(0.0, value), 2)
        think = entry.get("think") or {}
        for found in [think.get("window")] + [item.get("limit") for item in entry.get("compactions") or []]:
            if isinstance(found, int) and not isinstance(found, bool) and found > 0:
                window = found
        tokens = entry.get("context_tokens")
        if isinstance(tokens, int) and not isinstance(tokens, bool):
            end = tokens
            if peak is None or tokens > peak["tokens"]:
                peak = {"tokens": tokens, "n": entry["n"], "window": window, "percent": None}
    if peak is not None and window:
        peak["window"] = window if peak["window"] is None else peak["window"]
        peak["percent"] = round(peak["tokens"] * 100.0 / peak["window"], 1)
    return {"models": [seen[name] for name in order], "latest": latest, "peak": peak,
            "end": {"tokens": end, "percent": round(end * 100.0 / window, 1) if end is not None and window else None} if end is not None else None, "window": window}


# What the task waits for now (tasklife.waiting) -> the reason of a wait (insight.wait.*). Anything else: the agent stopped.
WAIT_OF_NOW = {"plan": "plan", "promote": "promote", "review": "review", "recover": "recover", "cancelled": "cancelled", "commit": "commit"}


def add_open_wait(result: Dict[str, Any], now: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Count the wait that is still going on: from the last stop to this moment (`now`: tasklife.waiting_now, or None).

    `build` ends at the last prompt, because the log ends there. A person reading the page sees one more stretch: the task
    has waited since. Without it a task with one prompt reads "waiting for you 0 s" under a line that says it waited an hour.
    """
    seconds = float((now or {}).get("seconds") or 0)
    if seconds < 1:
        return result
    last = result["by_round"].get(str(result.get("current_round"))) if result.get("by_round") else None  # the wait belongs to the round that is open
    for part in (result, last):
        if part is None:
            continue
        totals = part["totals"]
        totals["waiting_s"] = round(totals["waiting_s"] + seconds, 1)
        entry = {"after_prompt": len(result["prompts"]), "from": now.get("since") or "", "seconds": round(seconds, 1), "reason": WAIT_OF_NOW.get(now.get("why") or "", "reply"), "open": True}
        part["waits"] = sorted(part["waits"] + [entry], key=lambda item: -item["seconds"])[:TOP]
        if part["prompts"]:
            part["prompts"][-1]["waited_after_s"] = round(seconds, 1)
        part["findings"] = findings(part)
    return result


def utc_text(moment: float) -> str:
    return datetime.fromtimestamp(moment, timezone.utc).isoformat(timespec="seconds")


# --- the largest numbers, in sentences -------------------------------------------------------------


def findings(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    """What stands out, largest first. `weight` is the share of the task's time or usage the finding is about."""
    totals, prompts = result["totals"], result["prompts"]
    found: List[Dict[str, Any]] = []

    def note(kind: str, weight: float, **values: Any) -> None:
        found.append({"kind": kind, "weight": round(weight, 4), "text": say(f"insight.finding.{kind}", **values)})

    if not prompts:
        return found
    active, waiting = totals["active_s"], totals["waiting_s"]
    asked = totals.get("approval_s") or 0.0  # inside a turn the agent also waited for an answer or an approval: that is the person's time too, and it is not the agent's work (C12 RB-N6)
    if waiting >= 60 and result["waits"]:
        longest = result["waits"][0]
        note(
            "waiting", share(waiting + asked, active + waiting), waiting=clock(waiting + asked), active=clock(max(active - asked, 0.0)), share=percent(share(waiting + asked, active + waiting)),
            longest=clock(longest["seconds"]), prompt=longest["after_prompt"], reason=say(f"insight.wait.{longest['reason']}"),
        )
    if (totals.get("paused_s") or 0) >= 60:
        note("paused", 0.0, time=clock(totals["paused_s"]))
    slowest = max(prompts, key=lambda entry: entry["active_s"])
    if len(prompts) > 1 and slowest["active_s"] >= 30:
        note("slow_prompt", share(slowest["active_s"], active), prompt=slowest["n"], time=clock(slowest["active_s"]), share=percent(share(slowest["active_s"], active)), why=where_time_went(slowest))
    if totals["model_s"] is not None and active:
        parts = [(totals[key] or 0.0, say(f"insight.part.{key[:-2]}")) for key in ("model_s", "tool_s", "approval_s", "subagent_s")]
        top = max(parts)
        note("time_split", share(top[0], active) * 0.5, part=top[1], time=clock(top[0]), share=percent(share(top[0], active)))
        if (totals["approval_s"] or 0) >= 30:
            note("approval", share(totals["approval_s"], active), time=clock(totals["approval_s"]), share=percent(share(totals["approval_s"], active)))
    priced = [entry for entry in prompts if entry["aiu"]]
    if totals["aiu"] and len(priced) > 1:
        dearest = max(priced, key=lambda entry: entry["aiu"])
        note(
            "dear_prompt", share(dearest["aiu"], totals["aiu"]), prompt=dearest["n"], aiu=amount(dearest["aiu"]), share=percent(share(dearest["aiu"], totals["aiu"])),
            turns=dearest["turns"], context=amount(dearest["context_tokens"]),
        )
    review = next((stage for stage in result["stages"] if stage["stage"] == CHECK), None)
    if totals["reviews"]:
        counted = {"checks": totals["reviews"], "fails": totals["review_fails"]}
        if review is None:
            note("review_plain", 0.1, **counted)
        elif review["aiu"] is None:
            note("review_time", review["share_time"], time=clock(review["active_s"]), share=percent(review["share_time"]), **counted)
        else:
            note(
                "review", max(review["share_time"], review["share_aiu"]), time=clock(review["active_s"]), share=percent(review["share_time"]),
                aiu_share=percent(review["share_aiu"]), tokens=amount(totals["subagent_tokens"]), **counted,
            )
    squeezed = [entry for entry in prompts if entry["compactions"]]
    if squeezed:
        last = squeezed[-1]["compactions"][-1]
        note("compacted", 0.25, times=totals["compactions"], prompts=messages.joined([str(entry["n"]) for entry in squeezed]), before=amount(last["before"]), after=amount(last["after"]))
    if totals["cache_cold_calls"] and totals["cache_cold_write_tokens"] >= CACHE_COLD_WRITE_MIN:
        note("cache_expired", 0.2, calls=totals["cache_cold_calls"], tokens=amount(totals["cache_cold_write_tokens"]))
    first, largest = totals["context_tokens_first"], totals["context_tokens_max"]
    if first and largest and largest >= first * 1.5 and largest - first >= 10000:
        note("context", 0.3, first=amount(first), largest=amount(largest), times=f"{largest / first:.1f}")
    heavy = max((tool for tool in result["tools"] if tool["result_tokens"]), key=lambda tool: tool["result_tokens"], default=None)
    if heavy and heavy["result_tokens"] >= 5000:
        note("tool_results", 0.2, tool=heavy["name"], calls=heavy["calls"], tokens=amount(heavy["result_tokens"]))
    slow_tool = next((tool for tool in result["tools"] if tool["name"] not in SUBAGENT_TOOLS), None)  # a subagent has its own line
    if slow_tool and slow_tool["total_s"] >= 30 and totals["tool_s"]:
        note("slow_tool", share(slow_tool["total_s"], active) * 0.8, tool=slow_tool["name"], calls=slow_tool["calls"], time=clock(slow_tool["total_s"]), longest=clock(slow_tool["max_s"]))
    if totals["denied"] or totals["stop_blocks"]:
        note("refused", min(0.3, 0.03 * (totals["denied"] + totals["stop_blocks"])), denied=totals["denied"], blocks=totals["stop_blocks"])
    if totals["held"]:
        note("held", 0.0, held=totals["held"])
    if totals["failed_tool_calls"]:
        note("failed", min(0.3, 0.03 * totals["failed_tool_calls"]), failed=totals["failed_tool_calls"], calls=totals["tool_calls"])
    if result["source"] != SOURCE_EVENTS:
        note("no_usage", 0.0)
    return sorted(found, key=lambda item: -item["weight"])[:FINDINGS_KEPT]


def where_time_went(entry: Dict[str, Any]) -> str:
    """The largest part of one prompt's time, in a few words."""
    if entry["model_s"] is None:
        return say("insight.why.calls", calls=entry["tool_calls"])
    parts = sorted(((entry[key] or 0.0, key) for key in ("model_s", "tool_s", "approval_s", "subagent_s")), reverse=True)
    seconds, key = parts[0]
    text = say("insight.why.part", part=say(f"insight.part.{key[:-2]}"), time=clock(seconds), turns=entry["turns"], calls=entry["tool_calls"])
    if key == "tool_s" and entry["slowest_tool"]:
        text += say("insight.why.tool", tool=entry["slowest_tool"]["name"], time=clock(entry["slowest_tool"]["seconds"]))
    return text


def for_agent(result: Dict[str, Any], detail: bool = False) -> Dict[str, Any]:
    """The numbers an agent reads to explain a task. Short by default; `detail` adds the slowest prompts, the tools and the checks.

    What the user typed is never in it: the agent has the conversation, and a report must not carry prompts around."""
    found: Dict[str, Any] = {
        "source": result["source"], "span": result["span"], "totals": result["totals"], "stages": result["stages"], "waits": result["waits"][:3],
        "findings": [item["text"] for item in result["findings"]],
    }
    if result.get("routing"):
        found["routing"] = result["routing"]  # (1.9) what the thinking-level routing did: decisions, compactions, new chats, failed, runs that differ from the request
    if detail:
        found["slowest_prompts"] = [{key: value for key, value in entry.items() if key != "text"} for entry in sorted(result["prompts"], key=lambda entry: -entry["active_s"])[:3]]
        found["tools"] = result["tools"][:5]
        found["reviews"] = result["reviews"]
    return found


def brief(result: Dict[str, Any]) -> Dict[str, Any]:
    """The few numbers the board shows for a task. A task with several rounds also has `current`: the same numbers of the round that is open."""
    totals = result["totals"]
    found = {
        "prompts": totals["prompts"], "active_s": totals["active_s"], "waiting_s": totals["waiting_s"], "aiu": totals["aiu"],
        "premium_requests": totals["premium_requests"], "reviews": totals["reviews"], "review_fails": totals["review_fails"], "source": result["source"],
    }
    known = result["source"] == SOURCE_EVENTS and totals.get("model_s") is not None  # no model time without Copilot's record: no numbers
    found["time"] = {  # 1.8.25: where the time went, from the per-prompt `split` already summed in the totals
        "model_s": totals["model_s"] if known else None, "tool_s": totals["tool_s"] if known else None, "subagent_s": totals["subagent_s"] if known else None,
        "approval_s": totals["approval_s"] if known else None, "waiting_s": totals["waiting_s"] if known else None, "known": known,
    }
    found["models"] = (result.get("ran") or {}).get("models") or []  # (1.9.2, U1) the models the task ran on: the hover of the model mark on the task page's head
    if result.get("by_round"):
        found["current"] = brief(result["by_round"][str(result["current_round"])])
    return found


def of_task(root: Path, task: str, use_events: Optional[bool] = None, steps: bool = False) -> Dict[str, Any]:
    data = tasks.read(root, task)
    if data is None:
        raise common.CommandError(say("insight.not_started", task=task))
    if use_events is None:
        use_events = events_allowed(root)
    return build(root, task, data, use_events, steps)


def events_allowed(root: Path) -> bool:
    """Policy task.json `report.copilot_events`. A policy that cannot be read does not stop a report: the default is used."""
    return bool((common.config.policy_or_empty(root, common.POLICY_NAME).get("report") or {}).get("copilot_events", True))
