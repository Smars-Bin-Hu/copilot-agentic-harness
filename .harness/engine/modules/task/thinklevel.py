"""The thinking level, set with the brain slider (1.9): the person says how hard the agent should think, with a level kept on the task until they change it; this module works out what a message then runs on.

  level   0 off (the harness's default for this kind of task), 1 deep (the same model thinks longer), 2 smart (a stronger model, taken at a moment the switch is cheap),
          3 max (a stronger model and longer thinking, now).
  decide  `decide(level, facts, rules)`: one message. Pure: no file, no clock, no host. It never raises on a missing fact: what is not known is None in the answer.
  preview `preview(facts, rules)`: every level side by side, for the slider.

Why the cache decides. Thinking longer costs only output tokens. A stronger model costs more on every token, the whole chat it reads on each call included, and a switch while the
cache is warm writes the whole chat again at the new model's price. So a change of model waits for a moment it costs nothing extra (the cache is cold, the chat is new) or little
(the chat is short). Only `max` switches up at once, and says what that costs.

What does not wait (the person's rule, 2026-12-08): the thinking and the window, which the host takes with the next message.
  thinking  on the same model a new level goes with the next message. While a change of model waits, the chat's own model runs the step of the ladder nearest to the level
            (default model medium, default model high, stronger model medium, stronger model high): it thinks longer while it waits to go up, at the default while it waits to go down.
  window    a chat that goes on gets the large window with its next message once Copilot summed up the chats of this stage `big_after_compactions` times.

`facts`: `{base, strong, models, current, cache, history, fresh, prices, cap}`.
  base, strong   an entry of the host's model list (`ahp.models_of`: `{id, name, thinking, context}`) or None: the default model of this kind of task, and the stronger one.
  models         id -> entry, every model the host lists (to name the model the chat runs now).
  current        the id of the model the chat last ran on; "" when it has not run.
  cache          "warm", "cold", or None when it is not known (taken as warm: a rewrite is not paid on a guess).
  history        the tokens the chat holds, or None.
  fresh          True when the message opens a new chat: nothing is read again whatever the model.
  context_now    the context size the chat's newest message asked for (None: it named none). A message on the same model repeats it, unless the stage was compacted often enough (below).
  window         the window the chat has now, as the host says it (tokens), or None: read where `context_now` names none.
  reread         what a new chat of this task holds once it can work again (the fixed start and what it reads back), tokens, or None. Over `big_start_tokens`: a new chat opens on the large window.
  compactions    how often Copilot summed up a chat of this task by itself in the stage the task is in (its window was full). `big_after_compactions` or more: the next message asks for the large window, in the chat that goes on too.
  cap            the highest level the person allows (Preference), or None: the slider and every decision stop there.
  prices         model id -> {read, write, output} as the session's record billed them (optional; the rules' prices are the fallback).
`rules`: the `think` part of the policy `task` over `DEFAULTS` (`thinkfacts.rules`).

The answer of `decide`: `{level, model, effort, context, context_reason, multiplier, switch_credits, later, reason}`.
  model, effort  `{id, name}`; None when the host's list is not known (the chat then keeps what it has).
  context        the context size to ask for (as the host spells it), 0 for none.
  context_reason one of `CONTEXT_REASONS`: why this size. A chat that goes on keeps its own, unless its stage was compacted `big_after_compactions` times: the large window then comes with the next message.
  multiplier     what a call costs against the default of this task, at the chat's size; None when a price is missing.
  switch_credits what the switch itself costs once (the chat written again); 0 when there is none; None when the size is not known.
  later          `{model, effort, multiplier}`: what the level turns into at the next cheap moment (a change of model only); None when the message already runs on it.
  reason         one of `REASONS`.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

OFF, DEEP, SMART, MAX = 0, 1, 2, 3
LEVELS = (OFF, DEEP, SMART, MAX)
NAMES = ("off", "deep", "smart", "max")
REASONS = (
    "default",          # level 0 on the model the chat runs
    "same_model",       # the model does not change: only the thinking does
    "fresh_chat",       # a new chat: no switch to pay
    "cache_cold",       # the chat is read again anyway: the switch costs nothing extra
    "history_short",    # warm, but the chat is short: the switch is cheap
    "cache_warm_wait",  # warm and long: the model changes at the next pause; until then the chat's own model runs the nearest step of the ladder
    "switch_now",       # max: switched at once, the chat is written again
    "autorun_down",     # autorun keeps the cache warm, so there is no pause: a lower level goes back to the cheaper model at once when the calls ahead pay for the rewrite
    "no_models",        # the host's model list is not known: the chat keeps its model
    "failed",           # the decision itself failed (an error, not a missing fact): the message went on the task's own model, as before 1.9; the board counts these
)
MAX_REASONS = ("", "no_stronger", "no_models", "capped")  # why the slider ends below 3; `capped`: the person set a highest level in Preference
CONTEXT_REASONS = (
    "kept",         # the chat goes on on its model and its stage was not compacted often: the size its messages asked for, or none
    "default",      # a new chat or another model: `context_tokens`
    "big_start",    # a new chat that reads back more than `big_start_tokens`: the large window
    "compacted",    # Copilot had to sum up the chats of this stage `big_after_compactions` times: the next message asks for the large window, in a chat that goes on too
    "none",         # the model offers no sizes (or no model is named)
)

EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")  # thinking levels as hosts name them, weakest first

DEFAULTS: Dict[str, Any] = {
    "tiers": {"light": ["claude-haiku-*"], "normal": ["claude-sonnet-*"], "strong": ["claude-opus-*"]},
    "kinds": {"qa": "light", "*": "normal"},
    "effort": {"default": "medium", "deep": "high"},
    "context_tokens": 200000,
    "reread_tokens": 18000,
    "compact_times": 2.5,
    "new_times": 2.0,
    "big_context_tokens": 1000000,
    "big_start_tokens": 100000,
    "super_switch_tokens": 70000,  # 1.9.20: a cold chat of the super agent that holds more goes to its standby chat (`superspare`)
    "big_after_compactions": 2,
    "switch_tokens": 60000,
    "down_payback_calls": 30,
    "fresh_tokens": 55000,
    "cache_seconds": {"claude-*": 300, "gpt-*": 1800, "*": 300},
    "cache_margin_seconds": 30,
    "output_tokens": {"medium": 338, "high": 990, "*": 338},
    "price_steps": {"claude-haiku-*": {"tokens": 100000, "times": 5}},  # 1.9.6 (Q12): a call whose input is over `tokens` costs `times` as much, the whole call (Haiku 5.5, measured: 24 calls over 100k in the records)
    "price_step_margin": 20000,
    "prices": {
        "claude-haiku-*": {"read": 1, "write": 12.5, "output": 50},
        "claude-sonnet-*": {"read": 10, "write": 250, "output": 1000},  # 1.9.6: the session records bill 1,000 per million output tokens (it said 500)
        "claude-opus-*": {"read": 20, "write": 500, "output": 2000},  # not in the records: twice Sonnet, like its read and write prices
    },
}


def price_step(model: str, rules: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """`{tokens, times}` when the price of `model` steps up over `tokens` of input (`price_steps` of the rules), else None."""
    found = matched(str(model or ""), rules.get("price_steps"))
    tokens = found.get("tokens") if isinstance(found, dict) else None
    return found if isinstance(tokens, (int, float)) and not isinstance(tokens, bool) and tokens > 0 else None


def level_of(value: Any) -> int:
    """A level as it was kept or sent: 0 to 3; anything else is 0."""
    if isinstance(value, bool):
        return OFF
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    return value if isinstance(value, int) and value in LEVELS else OFF


def matches(pattern: str, model: str) -> bool:
    """Exact, or a prefix before a final `*`. 1.10: a model of the person's own API key (Copilot CLI way, `anthropic/claude-haiku-5-5`) is matched by its name after the provider too."""
    names = (model, model.rsplit("/", 1)[-1]) if "/" in model else (model,)
    return any(name.startswith(pattern[:-1]) if pattern.endswith("*") else pattern == name for name in names)


def matched(model: str, table: Any, default: Any = None) -> Any:
    """The value of the first pattern of `table` that `model` fits, in the order written."""
    for pattern, value in (table.items() if isinstance(table, dict) else []):
        if matches(str(pattern), model):
            return value
    return default


def _natural(text: str) -> List[Any]:
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", text)]


def tier_model(models: List[Dict[str, Any]], patterns: Any) -> Optional[Dict[str, Any]]:
    """The model of the host's list a tier stands for: the first pattern that fits any model decides, and of the models it fits the newest by name (`-4.5` before `-4`)."""
    for pattern in patterns if isinstance(patterns, list) else []:
        found = [item for item in models if matches(str(pattern), str(item.get("id") or ""))]
        if found:
            return max(found, key=lambda item: _natural(str(item["id"])))
    return None


def effort_for(model: Optional[Dict[str, Any]], wanted: str, up: bool) -> str:
    """The thinking level of `model` that stands for `wanted`: itself when the model has it; else, for a raised level (`up`), the weakest one above it and failing that the strongest the
    model has; else the model's own default. "" when the model has no levels or none fits: no level is then named."""
    thinking = (model or {}).get("thinking") or {}
    levels = [str(item) for item in thinking.get("levels") or []]
    if not levels:
        return ""
    if wanted in levels:
        return wanted
    known = [item for item in levels if item in EFFORTS]
    if up and wanted in EFFORTS and known:
        above = [item for item in known if EFFORTS.index(item) > EFFORTS.index(wanted)]
        return min(above, key=EFFORTS.index) if above else max(known, key=EFFORTS.index)
    default = thinking.get("default")
    return str(default) if default is not None and str(default) in levels else ""


def context_for(model: Optional[Dict[str, Any]], wanted: Any) -> Any:
    """The context size to ask `model` for: the largest it offers that is not over `wanted` tokens (the window decides when a chat is summed up, and a larger one costs more per
    call as the chat grows), else its smallest; as the host spells it. 0 (none asked) when it offers no sizes or none is a number. Measured on a real host: a light model offering
    100000 and 936000 got 936000 under "the smallest that holds 200000"."""
    sizes = [item.get("id") for item in ((model or {}).get("context") or {}).get("sizes") or [] if isinstance(item, dict)]
    numbers = sorted(item for item in sizes if isinstance(item, int) and not isinstance(item, bool))
    if not numbers or not isinstance(wanted, (int, float)) or isinstance(wanted, bool):
        return 0
    return max((item for item in numbers if item <= wanted), default=numbers[0])


def price_of(model: str, facts: Dict[str, Any], rules: Dict[str, Any]) -> Optional[Dict[str, float]]:
    """`{read, write, output}` of a model, credits per million tokens: what the record billed where it says, the rules for the rest. None when one of the three is missing."""
    seen = (facts.get("prices") or {}).get(model) if isinstance(facts.get("prices"), dict) else None
    listed = matched(model, rules.get("prices"), {})
    out: Dict[str, float] = {}
    for key in ("read", "write", "output"):
        value = (seen or {}).get(key) if isinstance(seen, dict) else None
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            value = listed.get(key) if isinstance(listed, dict) else None
        if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
            return None
        out[key] = float(value)
    return out


def call_cost(model: Optional[Dict[str, Any]], effort: str, facts: Dict[str, Any], rules: Dict[str, Any]) -> Optional[float]:
    """What one call costs on `model` at `effort`: the chat read from the cache, and the answer written. In millionths of a credit; None when a price is missing."""
    if not model:
        return None
    price = price_of(str(model.get("id") or ""), facts, rules)
    if price is None:
        return None
    size = facts.get("history")
    if facts.get("fresh") or not isinstance(size, (int, float)) or isinstance(size, bool):
        size = rules.get("fresh_tokens", 0)
    written = matched(effort or "*", rules.get("output_tokens"), (rules.get("output_tokens") or {}).get("*", 0))
    return float(size) * price["read"] + float(written or 0) * price["output"]


def down_pays(current: str, goal: Dict[str, Any], goal_effort: str, history: Optional[float], facts: Dict[str, Any], rules: Dict[str, Any]) -> bool:
    """Under autorun the cache never goes cold, so "wait for the pause" would keep a lowered level on the costlier model for the whole run. Going down at once costs one rewrite of
    the chat on the cheaper model; each later call then saves the difference of the two. True when `down_payback_calls` calls pay for the rewrite. Unknown prices or size: False (wait)."""
    calls = number(rules.get("down_payback_calls"))
    held = (facts.get("models") or {}).get(current)
    price = price_of(str(goal.get("id") or ""), facts, rules)
    if not calls or calls <= 0 or not held or price is None or history is None:
        return False
    now_cost, goal_cost = call_cost(held, goal_effort, facts, rules), call_cost(goal, goal_effort, facts, rules)
    if now_cost is None or goal_cost is None or goal_cost >= now_cost:
        return False
    return history * price["write"] <= (now_cost - goal_cost) * calls


def _named(model: Optional[Dict[str, Any]]) -> Optional[Dict[str, str]]:
    return {"id": str(model["id"]), "name": str(model.get("name") or model["id"])} if model else None


def _effort(model: Optional[Dict[str, Any]], effort: str) -> Optional[Dict[str, str]]:
    if not model or not effort:
        return None
    labels = ((model.get("thinking") or {}).get("labels") or {})
    return {"id": effort, "name": str(labels.get(effort, effort))}


def top(facts: Dict[str, Any]) -> Tuple[int, str]:
    """`(the highest level the slider reaches, why it ends there)`. Without a stronger model the two upper levels would do what `deep` does. With no model list the level is still kept: it counts once the list is here."""
    base, strong = facts.get("base"), facts.get("strong")
    if not base:
        highest, why = MAX, "no_models"
    elif not strong or strong.get("id") == base.get("id"):
        highest, why = DEEP, "no_stronger"
    else:
        highest, why = MAX, ""
    limit = facts.get("cap")
    if isinstance(limit, int) and not isinstance(limit, bool) and OFF <= limit < highest:  # the person's highest level (`think_max`): the lower of the two holds
        return limit, "capped"
    return highest, why


def decide(level: Any, facts: Dict[str, Any], rules: Dict[str, Any]) -> Dict[str, Any]:
    wanted = level_of(level)
    base, strong = facts.get("base"), facts.get("strong")
    out: Dict[str, Any] = {"level": wanted, "model": None, "effort": None, "context": 0, "context_reason": "none", "multiplier": None, "switch_credits": 0.0, "later": None, "reason": "no_models"}
    if not base:
        return out
    level = min(wanted, top(facts)[0])
    out["level"] = level
    efforts = rules.get("effort") if isinstance(rules.get("effort"), dict) else {}
    plain, deep = str(efforts.get("default") or ""), str(efforts.get("deep") or "")
    raised = level in (DEEP, MAX)
    goal = strong if level >= SMART else base
    goal_effort = effort_for(goal, deep if raised else plain, raised)
    current_id = str(facts.get("current") or "")
    fresh = bool(facts.get("fresh")) or not current_id
    history = facts.get("history") if isinstance(facts.get("history"), (int, float)) and not isinstance(facts.get("history"), bool) else None
    model, effort, reason, later, once = goal, goal_effort, "default" if level == OFF else "same_model", None, 0.0
    avoided: Optional[float] = None  # what a change of model now would have cost and did not, because it waits (credits); None: nothing was put off, or the size or the price is not known
    short = history is not None and history - (number(rules.get("fresh_tokens")) or 0) <= rules.get("switch_tokens", 0)  # H, the history beyond the fixed start, as layer 2 counts it
    if fresh:
        reason = "default" if level == OFF else "fresh_chat"
    elif current_id != goal.get("id"):
        price = price_of(str(goal.get("id") or ""), facts, rules)
        rewrite = None if history is None or price is None else round(history * price["write"] / 1e6, 2)
        if facts.get("cache") == "cold":
            reason = "cache_cold"
        elif level == MAX:
            reason, once = "switch_now", rewrite
        elif short:
            reason, once = "history_short", rewrite
        elif facts.get("autorun") and down_pays(current_id, goal, goal_effort, history, facts, rules):
            reason, once = "autorun_down", rewrite
        else:  # warm (or not known) and long: the chat stays on its model until the next pause, and thinks at the nearest step meanwhile
            model = (facts.get("models") or {}).get(current_id)  # None: the host does not list it, so the message names no model and the chat keeps its own
            effort = between(model, current_id, base, strong, plain, deep, raised)
            reason, later, avoided = "cache_warm_wait", {"model": goal, "effort": goal_effort}, rewrite
    # the same model, another thinking level: it goes with this message (2026-12-08; it waited for the pause from 2026-12-01, when 5 of 11 changes lost a part of the cache)
    usual = call_cost(base, effort_for(base, plain, False), facts, rules)

    def times(one: Optional[Dict[str, Any]], with_effort: str) -> Optional[float]:
        cost = call_cost(one, with_effort, facts, rules)
        return round(cost / usual, 2) if cost is not None and usual else None

    size, why = window(model, fresh, current_id, facts, rules)
    out.update(model=_named(model), effort=_effort(model, effort), context=size, context_reason=why, multiplier=times(model, effort), switch_credits=once, reason=reason, avoided_credits=avoided)
    if later:
        out["later"] = {"model": _named(later["model"]), "effort": _effort(later["model"], later["effort"]), "multiplier": times(later["model"], later["effort"])}
    return out


def between(held: Optional[Dict[str, Any]], current: str, base: Optional[Dict[str, Any]], strong: Optional[Dict[str, Any]], plain: str, deep: str, raised: bool) -> str:
    """The thinking of a chat whose model waits to change: the step of the ladder (default model plain, default model deep, stronger model plain, stronger model deep) that its own
    model has and that lies nearest to the level. On the default model that is deep (it waits to go up); on the stronger one plain (it waits to go down); on any other model the
    level's own thinking (`raised`: deep), as that model has it. "": the host does not list the model, or it has no such level: none is named and the chat keeps its own."""
    if not held:
        return ""
    if base and current == base.get("id"):
        return effort_for(held, deep, True)
    if strong and current == strong.get("id"):
        return effort_for(held, plain, False)
    return effort_for(held, deep if raised else plain, raised)


def number(value: Any) -> Optional[float]:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def crowded(facts: Dict[str, Any], rules: Dict[str, Any]) -> bool:
    """True when Copilot summed up the chats of this stage `big_after_compactions` times or more: the task needs the large window. 0 in the rules turns it off."""
    times, limit = number(facts.get("compactions")), number(rules.get("big_after_compactions"))
    return times is not None and limit is not None and limit > 0 and times >= limit


def has_size(model: Dict[str, Any], large: Any, facts: Dict[str, Any]) -> bool:
    """True when the chat is on the size `large` of its model already, or on a larger one. Its newest message says so where it named a size. Where it named none (a chat opened in
    the editor), the window the host shows decides: that is the prompt limit, which is under the size by the output limit (measured: 872,000 for a size of 936,000), so it is on
    `large` when the window is over the next smaller size the model offers. Nothing known: not on it, and asking again for a size a chat has changes nothing."""
    asked, shown = number(facts.get("context_now")), number(facts.get("window"))
    if asked:
        return asked >= large
    sizes = [item.get("id") for item in ((model.get("context") or {}).get("sizes") or []) if isinstance(item, dict)]
    below = max((item for item in sizes if isinstance(item, int) and not isinstance(item, bool) and item < large), default=0)
    return bool(shown) and shown > below


BACK_DOWN_SHARE = 0.5  # a chat goes back to the small window only while it fills at most this share of it: a chat that holds more would be summed up by Copilot at once


def back_down(model: Dict[str, Any], facts: Dict[str, Any], rules: Dict[str, Any]) -> Any:
    """The small size a chat that goes on goes back to, or 0. 1.9.20 (the person, 2026-12-10): a chat that got the large window because its stage was summed up twice kept it
    for the rest of the task, so every later stage ran with no stop inside a turn. Now it goes back with its next message once the reason is gone: the count of this stage is
    known and under the line (it starts again after an approval), what a new chat would read back is known and no big start (a model with a price step never opens large for
    that), the chat is on a larger size than the small one, and what it holds is known and fills at most `BACK_DOWN_SHARE` of the small one. Anything not known: it keeps its window."""
    if number(facts.get("compactions")) is None or crowded(facts, rules):
        return 0
    small = context_for(model, rules.get("context_tokens"))
    if not small:
        return 0
    asked, shown = number(facts.get("context_now")), number(facts.get("window"))
    if not (asked > small if asked else bool(shown) and shown > small):
        return 0
    reread, start = number(facts.get("reread")), number(rules.get("big_start_tokens"))
    stepped = price_step(str(model.get("id") or ""), rules) is not None
    if not stepped and (reread is None or start is None or reread > start):
        return 0
    held = number(facts.get("history"))
    if held is None or held > small * BACK_DOWN_SHARE:
        return 0
    return small


def window(model: Optional[Dict[str, Any]], fresh: bool, current: str, facts: Dict[str, Any], rules: Dict[str, Any]) -> Tuple[Any, str]:
    """`(the context size to ask for, why)`. The price follows the tokens, not the window: the window decides how far a chat may grow before Copilot sums it up by itself, which is
    the only stop inside a turn. So the default stays small, and a chat gets the large window only where the task is known to need it: a new chat that reads back much at its start,
    or any chat, the one that goes on too, once the chats of this stage were summed up `big_after_compactions` times because they were full (2026-12-08: the host takes a new size
    with the next message, and the chat that was summed up is the one that needs it). A chat on the large window goes back to the small one when that reason is gone
    (`back_down`, why "stage"). Else a chat that goes on on its model keeps its window."""
    if not model:
        return 0, "none"
    if not fresh and current == model.get("id"):
        large = context_for(model, rules.get("big_context_tokens")) if crowded(facts, rules) else 0
        if large and not has_size(model, large, facts):
            return large, "compacted"
        small = back_down(model, facts, rules)
        if small:
            return small, "stage"
        return facts.get("context_now") or 0, "kept"
    big, why = False, "default"
    reread, start = number(facts.get("reread")), number(rules.get("big_start_tokens"))
    stepped = price_step(str(model.get("id") or ""), rules) is not None  # 1.9.6 (Q12): a model whose price steps up opens large only when this stage was compacted twice, not for a big start
    if fresh and reread is not None and start is not None and reread > start and not stepped:
        big, why = True, "big_start"
    if crowded(facts, rules):
        big, why = True, "compacted"
    size = context_for(model, rules.get("big_context_tokens") if big else rules.get("context_tokens"))
    return size, (why if size else "none")


def preview(facts: Dict[str, Any], rules: Dict[str, Any]) -> Dict[str, Any]:
    """Every level for the slider: `{max_level, max_reason, levels: [decide(0) .. decide(max_level)]}`."""
    highest, why = top(facts)
    return {"max_level": highest, "max_reason": why, "levels": [decide(level, facts, rules) for level in LEVELS if level <= highest]}


def nominal(level: Any, facts: Dict[str, Any], rules: Dict[str, Any]) -> Optional[float]:
    """What a call costs at this level once the level's own model runs, against the default: the figure of a mark that must not move with the clock."""
    return decide(level, dict(facts, cache="cold"), rules)["multiplier"]  # a cold cache: the level's own model, whatever the chat ran last
