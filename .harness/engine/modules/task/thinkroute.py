"""Where a message of the board goes (1.9, layer 2 of the long-task cost plan): the chat it has, the chat after a compaction, or a new chat that takes the task over with a head start.

  place(facts, rules)  pure: `{chat, reason, history, reread, compact_line, new_line}`. `chat`: `keep`, `compact` or `new`. It reads no file, sends nothing and looks at no clock.

The lines (design 2026-11-26, D9; decided by the person, not offered to them as a choice):
  H  history: what the chat holds beyond its fixed start F (`fresh_tokens`).
  R  what a new chat must read back to work again: the newest chat of the task measured it at its first call (less F); never less than the task's own files; with neither, `reread_tokens`.
  warm and H > 2.5 x R + F        -> compact first, then the message (the cache is paid for anyway; the next calls read less).
  cold and H > max(2 x R, F) and TASK.md is up to date -> a new chat with a head start (the chat would be written again whole at the next call; a new one writes only F + R).
  anything else -> keep. A cold chat whose TASK.md is older than its last turn is kept: memory is never traded for tokens.
  F, the fixed start, is what THIS chat measured (`thinkfacts.head_of`: its own first call, else the default of its kind: main, taskmain, worker, reviewer). 1.9.6 (Q13): both lines are on the message part H and both
  pay the fixed start again, so F stands where the constants 55,000 and 60,000 stood. The policy has no key for them (`thinkfacts.rules` passes none): `compact_plus` and `new_floor` are only for a caller with lines of its own (`superspare`).
  Never a new chat while autorun runs and the message is a person's (it works in the chat it started in), while the chat is not idle, or while a chat the board makes for the task is not there yet. A WAKE of autorun
  (`facts["wake"]`: the relay or the Start order, after the chat went cold) may go to a new chat (1.9.6, Q7); it never compacts a cold chat.

A helper, so it fails open: whatever cannot be read keeps the chat, as before 1.9.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

CHATS = ("keep", "compact", "new")
REASONS = (
    "small",          # the history is under both lines
    "warm",           # warm and under the compaction line
    "warm_full",      # warm and over the compaction line: compact first
    "cold",           # cold and under the new-chat line
    "cold_long",      # cold and over the new-chat line, TASK.md up to date: a new chat
    "cold_stale",     # cold and long, but TASK.md was not written since the last turn began: kept
    "not_idle",       # the chat works or waits for an answer: the message goes as before
    "autorun",        # autorun runs in this chat: never moved; a compaction still may
    "making",         # a chat the board makes for the task is not there yet
    "unknown",        # the size or the cache is not known
    "no_chat",        # no chat is bound to the task
    "price_step",     # 1.9.6 (Q12): a warm chat of a model whose price steps up (Haiku, 100,000, five times) is on a larger window than it needs: compact before the next call crosses the step
    "failed",         # the placing itself failed (an error): the message went to the chat the task has; recorded so the report can count it
)
DEFAULTS: Dict[str, Any] = {"reread_tokens": 18000, "compact_times": 2.5, "new_times": 2.0, "main_head_tokens": 58000}  # compact_plus and new_floor are no policy keys: F stands for them (1.9.6); `main_head_tokens`: the fixed start of a main chat that measured none (step 0: 52-61k)


def number(value: Any) -> Optional[float]:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 else None


def lines(reread: float, rules: Dict[str, Any], fixed: Optional[float] = None) -> Dict[str, float]:
    """The two lines, on the message part, for a task whose new chat reads back `reread` tokens (R) and a chat whose fixed start is `fixed` tokens (F; None: the rules' `fresh_tokens`)."""
    get = lambda key: number(rules.get(key)) if number(rules.get(key)) is not None else DEFAULTS[key]  # noqa: E731
    head = fixed if fixed else get("main_head_tokens")
    plus, floor = number(rules.get("compact_plus")), number(rules.get("new_floor"))  # only a caller's own lines (`superspare.place`); the policy never carries them, so F stands
    return {"compact": get("compact_times") * reread + (plus if plus is not None else head), "new": max(get("new_times") * reread, floor if floor is not None else head)}


def place(facts: Dict[str, Any], rules: Dict[str, Any]) -> Dict[str, Any]:
    """`facts`: `{bound, state, cache, history, fixed, reread, handoff, autorun, making}`. `history`: the tokens the chat holds (its fixed start included); `fixed`: F; `reread`: R (None: the default);
    `handoff`: `fresh`, `stale` or None; `autorun`, `making`, `wake` (the message is autorun's own wake): booleans."""
    reread = number(facts.get("reread"))
    reread = reread if reread is not None else float(number(rules.get("reread_tokens")) or DEFAULTS["reread_tokens"])
    held, fixed = number(facts.get("history")), number(facts.get("fixed")) or 0.0
    line = lines(reread, rules, fixed or None)
    history = max(0.0, held - fixed) if held is not None else None
    out: Dict[str, Any] = {"chat": "keep", "reason": "unknown", "history": history, "reread": reread, "compact_line": line["compact"], "new_line": line["new"]}

    def decided(chat: str, reason: str) -> Dict[str, Any]:
        out.update(chat=chat, reason=reason)
        return out

    if not facts.get("bound"):
        return decided("keep", "no_chat")
    if facts.get("state") != "idle":
        return decided("keep", "not_idle")
    if facts.get("making"):
        return decided("keep", "making")
    cache = facts.get("cache")
    if history is None or cache not in ("warm", "cold"):
        return decided("keep", "unknown")
    if cache == "warm":
        return decided("compact", "warm_full") if history > line["compact"] else decided("keep", "warm" if history > min(line.values()) else "small")
    if history <= line["new"]:
        return decided("keep", "cold" if history > min(line.values()) else "small")
    if facts.get("autorun") and not facts.get("wake"):
        return decided("keep", "autorun")
    if facts.get("handoff") != "fresh":
        return decided("keep", "cold_stale")
    return decided("new", "cold_long")


STEP_MARGIN = 20000  # tokens below the price step where a chat is compacted (`price_step_margin` in the rules)


def step_line(model: Any, rules: Dict[str, Any]) -> Optional[float]:
    """1.9.6 (Q12): the tokens at which a chat of `model` is compacted before its price steps up: the step less the margin (`min(line, step - margin)` is how a line is held under it). None: the model has no step."""
    from . import thinklevel  # a pure sibling; imported here so that this module stays free of it for the lines

    step = thinklevel.price_step(str(model or ""), rules)
    if not step:
        return None
    margin = number(rules.get("price_step_margin"))
    return float(step["tokens"]) - (STEP_MARGIN if margin is None else margin)


def step_guard(facts: Dict[str, Any], rules: Dict[str, Any], found: Dict[str, Any]) -> Dict[str, Any]:
    """1.9.6 (Q12): after `place`, which it does not change. A warm, idle chat that `place` keeps, on a model whose price steps up, on a window larger than the step, with no reason for that window (it was
    not compacted `big_after_compactions` times in this stage), and that holds `step - margin` tokens or more: compact first, then the message. `facts` adds to `place`'s: `model` (the chat's), `window`
    (tokens), `compactions`. Pure; whatever is not known leaves `found` as it is."""
    line = step_line(facts.get("model"), rules)
    held, window = number(facts.get("history")), number(facts.get("window"))
    if line is None or held is None or window is None or found.get("chat") != "keep" or found.get("reason") not in ("small", "warm") or facts.get("cache") != "warm" or facts.get("autorun"):
        return found  # under autorun the run's own line (the pit) decides when the chat is compacted
    step = float(line) + (number(rules.get("price_step_margin")) if number(rules.get("price_step_margin")) is not None else STEP_MARGIN)
    again, limit = number(facts.get("compactions")), number(rules.get("big_after_compactions"))
    if window <= step or (again is not None and limit is not None and limit > 0 and again >= limit) or held < line:
        return found
    return dict(found, chat="compact", reason="price_step", compact_line=line)
