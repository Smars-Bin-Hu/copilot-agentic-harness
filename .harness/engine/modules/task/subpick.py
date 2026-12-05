"""Which model autorun's agents run on when Harness cost optimization picks them: the picks the person left as `auto` (AUTORUN-API section 2).

The person's words (2026-12-01, the Subagents dialog): the main agent runs on the chat's model, except with autorun and independent review both on, where it only hands out steps,
reads summaries and counts passes, and a flow model (the `normal` tier) does that. Workers by the brain level and the kind of step, up to the highest level the person allows.
A reviewer never below the model of the worker whose step it checks. The change happens when autorun starts (the chat is handed over then anyway); when the run has ended, the
board's own routing (`thinklevel.decide`) takes the chat back to the model of its level at the next cheap moment, as for any message.

  picks       `picks(level, facts, rules, review_n, window, reread)`: everything at once, when the board starts a run. Pure: no file, no clock, no host.
  for_step    the model of one worker call: a step that names `(model: x)` keeps it when it is not above the strongest model the level allows and not below the flow tier; otherwise the level's worker pick (1.9.7: a step with no `(files: ...)` is no longer read
              as a step that only reads, and no worker runs below the flow tier at medium thinking).
  reviewer    the model a reviewer call must run on at least: the pick, raised to the strongest model a worker of this run ran on.
  percent     when the main chat is compacted: the point where layer 2 would compact a warm chat (`thinkroute`: H > compact_times x R + F), as a percent of the MESSAGE part of the chat's window
              (the window less the fixed start F; 1.9.6).

A model is named by its id (`claude-sonnet-5.5`); a name as the host shows it (`Claude Sonnet 5.5 (copilot)`) is read as the same id. Its rank is the tier its id fits
(`light` 0, `normal` 1, `strong` 2; -1: no tier), so a check compares tiers, not versions.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from . import thinklevel, thinkroute

TIERS = ("light", "normal", "strong")
ROLES = ("main", "worker", "reviewer")
REASONS = (
    "flow",        # main: autorun and independent review are on: the flow model hands out steps and counts passes
    "chat",        # main: the chat's own model (review off, or the chat already runs below the flow model)
    "level",       # worker: what the brain level gives a new chat of this kind of task
    "step",        # the step names its own model, and it is within the level
    "floor",       # reviewer: raised to the model of the worker it checks
    "worker_floor",  # worker: raised to the flow model at medium thinking at least (1.9.7: no worker below Sonnet medium)
    "review",      # reviewer: the flow model, at least (no strong model listed)
    "strong",      # reviewer: the strong tier, always
    "none",        # the host's model list is not known: nothing is picked
)
WORKER_TIER, WORKER_EFFORT = "normal", "medium"  # 1.9.7 (the person): a worker runs on the flow tier at medium thinking at least, also for QA tasks and for a step that names a lighter model
REVIEWER_TIER = "strong"  # 1.9.6 (Q10): the reviewer always runs on the strong tier (the smart model), whatever the brain level; the one place that says so
PERCENT_REASONS = ("route", "window_unknown")
PERCENT_LOW, PERCENT_HIGH = 1, 95  # autorun.COMPACT_LOW / COMPACT_HIGH


def norm(model: Any) -> str:
    """`Claude Sonnet 5.5 (copilot)` -> `claude-sonnet-5.5`; an id stays as it is."""
    text = re.sub(r"\s*\(copilot\)\s*$", "", str(model or "").strip(), flags=re.I)
    return re.sub(r"\s+", "-", text).lower()


def rank(model: Any, rules: Dict[str, Any]) -> int:
    tiers = rules.get("tiers") if isinstance(rules.get("tiers"), dict) else {}
    name = norm(model)
    for number, tier in reversed(list(enumerate(TIERS))):
        if name and any(thinklevel.matches(str(pattern).lower(), name) for pattern in tiers.get(tier) or []):
            return number
    return -1


def _one(model: Optional[Dict[str, Any]], effort: str, reason: str) -> Dict[str, Any]:
    return {"model": str((model or {}).get("id") or ""), "effort": effort or "", "reason": reason if model else "none"}


def picks(level: Any, facts: Dict[str, Any], rules: Dict[str, Any], review_n: Any, window: Any = None, reread: Any = None, fixed: Any = None) -> Dict[str, Any]:
    """`{level, chat, main, worker, reviewer, top, compact_percent, compact_reason}` (`chat`: the model the chat ran on before the run, "" when not known); each role `{model, effort, reason}` (model "" and reason `none` when the host's list is not known).
    `facts`: as `thinklevel.decide` takes them (`thinkfacts.collect`); `rules`: `thinkfacts.rules` (the layer 2 lines in it); `window`: the main chat's window, tokens, when known;
    `reread`: R, what a new chat of the task reads back beyond the fixed start (`thinkfacts.reread_r`), or None for the rules' `reread_tokens`. `fixed`: F of the main chat (`thinkfacts.head_of`), or None for the default."""
    listed = list((facts.get("models") or {}).values())
    tiers = rules.get("tiers") if isinstance(rules.get("tiers"), dict) else {}
    normal = thinklevel.tier_model(listed, tiers.get("normal"))
    efforts = rules.get("effort") if isinstance(rules.get("effort"), dict) else {}
    plain = str(efforts.get("default") or "")
    fresh = dict(facts, fresh=True, current="")  # a worker is a new chat: no cache to wait for
    found = thinklevel.decide(level, fresh, rules)
    used = found["level"]
    worker = {"model": (found.get("model") or {}).get("id", ""), "effort": (found.get("effort") or {}).get("id", ""), "reason": "level" if found.get("model") else "none"}
    worker = _floor(worker, found.get("model"), thinklevel.tier_model(listed, tiers.get(WORKER_TIER)), rules)
    current = str(facts.get("current") or "")
    on_review = isinstance(review_n, int) and not isinstance(review_n, bool) and review_n > 0
    flow = normal or facts.get("base")
    if on_review and flow and not (current and 0 <= rank(current, rules) < rank(flow["id"], rules)):
        main = _one(flow, thinklevel.effort_for(flow, plain, False), "flow")
    elif current:
        main = {"model": current, "effort": "", "reason": "chat"}  # the chat keeps its model and its thinking: nothing is named
    else:
        main = dict(worker, reason="chat" if worker["model"] else "none")
    smart = thinklevel.tier_model(listed, tiers.get(REVIEWER_TIER))
    if smart:  # 1.9.6 (Q10): never lowered by the routing
        reviewer = _one(smart, plain, "strong")
    else:  # no strong model listed: as before
        review = worker if rank(worker["model"], rules) > rank((flow or {}).get("id"), rules) else _one(flow, worker["effort"] or plain, "review")
        reviewer = dict(review, reason="floor" if review is worker and worker["model"] else review["reason"])
    top = (facts.get("strong") if thinklevel.top(facts)[0] >= thinklevel.SMART else facts.get("base")) or {}
    percent, why = percent_of(window, reread, rules, fixed)
    return {"level": used, "chat": current, "main": main, "worker": worker, "reviewer": reviewer, "top": str(top.get("id") or ""), "compact_percent": percent, "compact_reason": why}


def _floor(worker: Dict[str, Any], model: Optional[Dict[str, Any]], least: Optional[Dict[str, Any]], rules: Dict[str, Any]) -> Dict[str, Any]:
    """The worker pick raised to the flow tier (`least`) at medium thinking at least (1.9.7). Haiku saves about 1 AIU a step; one more review round costs more than that. No flow model listed: as picked."""
    if not worker.get("model") or not least:
        return worker
    if rank(worker["model"], rules) < rank(least.get("id"), rules):
        return _one(least, thinklevel.effort_for(least, WORKER_EFFORT, True), "worker_floor")
    effort = worker.get("effort") or ""
    if effort in thinklevel.EFFORTS and thinklevel.EFFORTS.index(effort) < thinklevel.EFFORTS.index(WORKER_EFFORT):
        return dict(worker, effort=thinklevel.effort_for(model, WORKER_EFFORT, True) or effort, reason="worker_floor")
    return worker


def percent_of(window: Any, reread: Any, rules: Dict[str, Any], fixed: Any = None) -> Any:
    """`(percent, reason)`: where layer 2 would compact a warm chat, as a percent of the MESSAGE part of the window (the window less the fixed start F), 1 to 95 (1.9.6, Q13): the line on the message part
    is compact_times x R + F (`thinkroute.lines`), and the percent says how far through the message part that is. The pit stop and the Subagents window read it the same way: a cap on the message part, the fixed start is
    never counted in. `(None, window_unknown)` with no window (or one no larger than F): the policy's percent holds."""
    head = fixed if isinstance(fixed, (int, float)) and not isinstance(fixed, bool) and fixed > 0 else rules.get("main_head_tokens") or thinkroute.DEFAULTS["main_head_tokens"]
    if not isinstance(window, (int, float)) or isinstance(window, bool) or window <= head:
        return None, "window_unknown"
    held = reread if isinstance(reread, (int, float)) and not isinstance(reread, bool) and reread >= 0 else rules.get("reread_tokens", 18000)
    line = thinkroute.lines(float(held), rules, float(head))["compact"]
    return max(PERCENT_LOW, min(PERCENT_HIGH, int(round(100.0 * line / (window - head))))), "route"


def step_model(step: Optional[Dict[str, Any]]) -> str:
    return norm((step or {}).get("model"))


def for_step(picked: Dict[str, Any], step: Optional[Dict[str, Any]], rules: Dict[str, Any]) -> Dict[str, Any]:
    """The model a worker call of this step must name: `{model, effort, reason}`. A step of the plan that names a model keeps it when its tier is not above the strongest the level allows."""
    named = step_model(step)
    floor = min(TIERS.index(WORKER_TIER), max(0, rank((picked.get("worker") or {}).get("model"), rules)))  # below the flow tier only when the pick itself is (no flow model listed)
    if named and floor <= rank(named, rules) <= rank(picked.get("top"), rules):
        return {"model": named, "effort": "", "reason": "step"}
    # 1.9.7 (the person): a step with no `(files: ...)` is not taken for one that only reads. The note is the agent's to write and may be left out (a plan of an older version has
    # none), and a step that writes on the light model does poor work nobody sees. Every step gets the level's worker pick; a step that names a model below the flow tier gets the pick too.
    return dict(picked.get("worker") or {"model": "", "effort": "", "reason": "none"})


def reviewer(picked: Dict[str, Any], ran: List[Any], rules: Dict[str, Any]) -> Dict[str, Any]:
    """The model a reviewer call must run on at least: the pick, raised to the strongest model a worker of this run ran on (`ran`: their models)."""
    best = dict(picked.get("reviewer") or {"model": "", "effort": "", "reason": "none"})
    for model in ran:
        if rank(model, rules) > rank(best["model"], rules):
            best = {"model": norm(model), "effort": best.get("effort", ""), "reason": "floor"}
    return best


def fits(given: Any, wanted: Dict[str, Any], rules: Dict[str, Any], at_least: bool) -> bool:
    """Is the model a call names the one wanted (a worker), or at least as strong (a reviewer)? A wanted model that is not known lets any call through: nothing was picked."""
    if not wanted.get("model"):
        return True
    name = norm(given)
    if not name:
        return False
    if at_least:
        return rank(name, rules) >= rank(wanted["model"], rules) >= 0 or name == norm(wanted["model"])
    return name == norm(wanted["model"])
