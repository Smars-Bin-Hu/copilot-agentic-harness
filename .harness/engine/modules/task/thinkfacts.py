"""What the thinking level decides from (1.9), and the one call the board makes before a message goes: `pick`.

  rules    `rules(root)`: the `think` part of the policy `task` over `thinklevel.DEFAULTS`. A key the policy names replaces the default whole.
  mode     `mode(root)`: who picks the model, `harness` (the default) or `me` (`models` in the policy `user`, kept in user.override.json like the language).
  level    `level(data)`: the level kept on the task (`think.level`), 0 to 3.
  collect  `collect(...)`: the facts of `thinklevel.decide` from plain values. Never raises: a fact that cannot be read is None.
  pick     `pick(root, link, task, data, fresh)`: `(message.model or None, what was decided or None)`. Mode `me`: the task's own model as before (`chat.model`) and no decision.

Read from outside: the board's link (the model list, the view of the chat, the size its newest message asked for), and the end of Copilot's record of the task's newest session (the
`cacheExpiresAt`, the time and the prices of the last call of the main agent). The record is read again only when the file changed.
"""

from __future__ import annotations

import copy
import json
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core import ahp, config, copilot_events

from . import autorun_relay, chatctx, chatsend, perfdata, thinklevel, thinkroute

POLICY, PART = "task", "think"
USER, MODE_KEY = "user", "models"
MODES = ("harness", "me")
CAP_KEY = "think_max"  # (1.9) the highest level the person allows, `user.override.json`: 0-3; missing: no cap
TAIL_BYTES = 512 * 1024  # how much of the end of the session record is read: the last call of the main agent is in it
NANO = 1e9
KEPT = 64  # records held, one per session file

_seen: Dict[str, Tuple[Tuple[int, int], Optional[Dict[str, Any]]]] = {}
_seen_lock = threading.Lock()


def rules(root: Path) -> Dict[str, Any]:
    found = config.policy_or_empty(root, POLICY).get(PART)
    out = copy.deepcopy(thinklevel.DEFAULTS)
    for key, value in (found.items() if isinstance(found, dict) else []):
        if key not in out or isinstance(value, bool):
            continue
        if isinstance(value, dict) and isinstance(out[key], dict) or isinstance(value, (int, float)) and isinstance(out[key], (int, float)):
            out[key] = value  # a value of another kind (a broken policy) is left out: the default stands, `doctor` reports the file
    out["cap"] = cap(root)
    return out


def cap(root: Path) -> Optional[int]:
    """The highest level the person allows (`think_max` in `user.override.json`), or None: no cap. Only a whole number 0-3 counts."""
    found = config.policy_or_empty(root, USER).get(CAP_KEY)
    return found if isinstance(found, int) and not isinstance(found, bool) and found in thinklevel.LEVELS else None


def mode(root: Path) -> str:
    found = config.policy_or_empty(root, USER).get(MODE_KEY)
    return found if found in MODES else MODES[0]


def level(data: Optional[Dict[str, Any]]) -> int:
    kept = (data or {}).get("think")
    return thinklevel.level_of(kept.get("level")) if isinstance(kept, dict) else 0


def models_for(models: List[Dict[str, Any]], kind: str, held: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """`(the default model of this kind of task, the stronger one)` from the host's list; None for one the list does not have."""
    tiers = held.get("tiers") if isinstance(held.get("tiers"), dict) else {}
    kinds = held.get("kinds") if isinstance(held.get("kinds"), dict) else {}
    tier = kinds.get(kind) or kinds.get("*") or "normal"
    return thinklevel.tier_model(models, tiers.get(tier)), thinklevel.tier_model(models, tiers.get("strong"))


def record(path: Optional[Path]) -> Optional[Dict[str, Any]]:
    """What the end of a session record says of the last call of the main agent: `{at, expires, model, prices}` (`prices`: model -> {read, write, output}, credits per million tokens,
    for every model seen in the part read). None when there is no file or no such call in it. A line that does not parse is one bad line."""
    if path is None:
        return None
    try:
        info = path.stat()
    except OSError:
        return None
    key, stamp = str(path), (info.st_size, info.st_mtime_ns)
    with _seen_lock:
        held = _seen.get(key)
    if held and held[0] == stamp:
        return copy.deepcopy(held[1])
    found = _record(path, info.st_size)
    with _seen_lock:
        _seen.pop(key, None)
        _seen[key] = (stamp, found)
        while len(_seen) > KEPT:
            _seen.pop(next(iter(_seen)))
    return copy.deepcopy(found)


def _record(path: Path, size: int) -> Optional[Dict[str, Any]]:
    try:
        with path.open("rb") as handle:
            cut = size > TAIL_BYTES
            if cut:
                handle.seek(size - TAIL_BYTES)
            lines = handle.read(TAIL_BYTES).splitlines()
    except OSError:
        return None
    out: Optional[Dict[str, Any]] = None
    prices: Dict[str, Dict[str, float]] = {}
    for line in lines[1:] if cut else lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict) or row.get("type") != "session.usage_record" or row.get("agentId") or not isinstance(row.get("data"), dict):
            continue
        spent = row["data"].get("usage")
        if not isinstance(spent, dict) or spent.get("interactionType") not in (None, "", copilot_events.MAIN_CALL):
            continue
        model = str(spent.get("model") or "").strip()
        out = {"at": copilot_events.seconds(row.get("timestamp")), "expires": copilot_events.seconds(spent.get("cacheExpiresAt")), "model": model}  # the last call that is read decides
        billed = perfdata.prices(spent)
        if model:
            for name, key in (("cache_read", "read"), ("cache_write", "write"), ("output", "output")):
                if name in billed:
                    prices.setdefault(model, {})[key] = round(billed[name][1] * 1e6 / NANO, 4)
    if out is not None:
        out["prices"] = prices
    return out


def cache_of(view: Dict[str, Any], seen: Optional[Dict[str, Any]], now: float, held: Dict[str, Any], model: str) -> Optional[str]:
    """`warm`, `cold`, or None when nothing says. A chat that works is warm. Else the record's own `cacheExpiresAt`; else its last call plus the life the rules give the model."""
    if view.get("state") == "busy":
        return "warm"
    if not seen:
        return None
    until = seen.get("expires")
    if until is None and seen.get("at") is not None:
        life = thinklevel.matched(model or str(seen.get("model") or ""), held.get("cache_seconds"))
        until = seen["at"] + life if isinstance(life, (int, float)) and not isinstance(life, bool) else None
    if until is None:
        return None
    margin = held.get("cache_margin_seconds")
    return "warm" if now + (margin if isinstance(margin, (int, float)) and not isinstance(margin, bool) else 0) < until else "cold"


def session_path(data: Optional[Dict[str, Any]], ids: Any = None) -> Optional[Path]:
    """The Copilot record of the chat a message goes to. `ids`: the Copilot session ids of the bound chat, as the board's link knows them (`VsLink.sdk_ids`); of those with a record, the newest.
    Without one, the newest session the task itself recorded. (Real host, 2026-12-01: after the board opened a new chat, the task still named the old one, whose cache had run out,
    so a warm new chat was taken as cold and its model changed at once.)"""
    found = []
    for ident in ids if isinstance(ids, list) else []:
        try:
            path = copilot_events.events_path(str(ident))
            found.append((path.stat().st_mtime, path))
        except Exception:  # noqa: BLE001 - an id with no record: the next one
            continue
    if found:
        return max(found)[1]
    sessions = [item for item in (data or {}).get("sessions") or [] if isinstance(item, dict) and item.get("session_id")]
    try:
        return copilot_events.events_path(str(sessions[-1]["session_id"])) if sessions else None
    except Exception:  # noqa: BLE001 - a record that cannot be found is a fact that is missing
        return None


GATES = ("confirm-req", "approve-plan", "approve-promote")  # the events that start a stage: from one to the next the task's chats work on the same thing
SESSIONS_READ = 5  # the newest chats of a task looked at; a stage rarely has more
HEAD_BYTES = 256 * 1024  # where the first model call of a session record is
FULL_SHARE = 0.8  # a compaction with no trigger (an older record) counts as Copilot's own when the context was this full
STATE_FILES = ("TASK.md", "REQ.md", "PLAN.md", "TODO.md")
CHARS_PER_TOKEN = 4


def stage_since(data: Dict[str, Any]) -> Optional[float]:
    """When the stage the task is in began: its newest gate event, else when the task was made. None when neither can be read."""
    moments = [copilot_events.seconds(item.get("at")) for item in data.get("events") or [] if isinstance(item, dict) and item.get("what") in GATES]
    moments = [item for item in moments if item is not None]
    return max(moments) if moments else copilot_events.seconds(data.get("created_at"))


def sessions_of(data: Dict[str, Any]) -> List[str]:
    return [str(item["session_id"]) for item in (data.get("sessions") or [])[-SESSIONS_READ:] if isinstance(item, dict) and item.get("session_id")]


def forced_compactions(data: Dict[str, Any]) -> Optional[int]:
    """How often Copilot summed up a chat of this task by itself since the stage began (the window was full); a `/compact` the person asked for is not counted. None when no record can be read."""
    since = stage_since(data)
    seen, count = False, 0
    for session in sessions_of(data):
        path = copilot_events.events_path(session)
        record = copilot_events.read(path, 0) if path is not None else None  # kept while the file does not change: the board reads the same records
        if not record:
            continue
        seen = True
        for prompt in record.get("prompts") or []:
            if prompt.get("compact"):
                continue
            for item in prompt.get("compactions") or []:
                if since is not None and (item.get("at") is None or item["at"] < since) or not item.get("ok", True) or item.get("trigger") == "manual":
                    continue
                full = bool(item.get("before") and item.get("limit") and item["before"] >= FULL_SHARE * item["limit"])
                if item.get("trigger") == "threshold" or full:
                    count += 1
    return count if seen else None


def first_call(path: Optional[Path]) -> Optional[int]:
    """The prompt of the first model call of the main agent in a session record: what a new chat of this task read before it could work. None when the head of the file has none."""
    if path is None:
        return None
    try:
        with path.open("rb") as handle:
            lines = handle.read(HEAD_BYTES).splitlines()
    except OSError:
        return None
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict) or row.get("type") != "session.usage_record" or row.get("agentId") or not isinstance(row.get("data"), dict):
            continue
        spent = row["data"].get("usage")
        if isinstance(spent, dict) and spent.get("interactionType") in (None, "", copilot_events.MAIN_CALL):
            tokens = spent.get("inputTokens")
            return int(tokens) if isinstance(tokens, int) and not isinstance(tokens, bool) and tokens > 0 else None
    return None


def reread_parts(root: Path, data: Dict[str, Any]) -> Tuple[Optional[int], int]:
    """`(what the newest chat of the task held at its first call, or None; the task's own files, in tokens)`."""
    measured = None
    for session in reversed(sessions_of(data)):
        measured = first_call(copilot_events.events_path(session))
        if measured:
            break
    files = 0
    task = str(data.get("task") or "")
    if task:
        for name in STATE_FILES:
            try:
                files += (root / task / name).stat().st_size
            except OSError:
                continue
    return measured, files // CHARS_PER_TOKEN


def fixed_of(held: Dict[str, Any]) -> int:
    found = held.get("fresh_tokens")
    return found if isinstance(found, int) and not isinstance(found, bool) else 0


HEADS = {"taskmain": 31000, "worker": 40000, "reviewer": 7500}  # the fixed start of the other kinds of chat, tokens (step 0 of 1.9.6; a worker's is 8,000 once its tool list is short, step 6)
_heads: Dict[str, int] = {}
HEAD_PLAUSIBLE = (5000, 150000)  # a first call outside this is not a fixed start (a very long first message, a failed read)


def head_of(root: Path, data: Optional[Dict[str, Any]], held: Dict[str, Any], kind: str = "main") -> int:
    """1.9.6 (Q13): the fixed start F of a chat: what THIS chat read at its first model call (the main chat of the task: the newest session of the task), else the default of its kind (`HEADS`; main: the rules'
    `main_head_tokens`, 58,000 by step 0). Every line of the board (compact, new chat, the autorun pit) is this plus a line on the message part."""
    default = HEADS.get(kind) or held.get("main_head_tokens") or thinkroute.DEFAULTS["main_head_tokens"]
    if kind == "main" and data:
        try:
            for session in reversed(sessions_of(data)):
                path = copilot_events.events_path(session)
                measured = _heads.get(str(path)) or first_call(path)
                if measured:
                    _heads[str(path)] = measured  # the first call of a record never changes: read once
                    return int(measured) if HEAD_PLAUSIBLE[0] <= measured <= HEAD_PLAUSIBLE[1] else int(default)
        except Exception:  # noqa: BLE001 - not known: the default of its kind
            pass
    return int(default)


def reread(root: Path, data: Dict[str, Any], held: Dict[str, Any]) -> Optional[int]:
    """What a new chat of this task holds once it can work (design: F + R): what the newest chat of the task measured at its first call; never less than a floor, the fixed start of the
    rules and the task's own files."""
    measured, files = reread_parts(root, data)
    return max(fixed_of(held) + files, measured or 0) or None


def reread_r(root: Path, data: Dict[str, Any], held: Dict[str, Any]) -> int:
    """R of the design: what a new chat reads back beyond its fixed start. Measured (the newest chat's first call less F) when the task had a chat; else the rules' `reread_tokens`. Never less than
    the task's own files."""
    measured, files = reread_parts(root, data)
    default = held.get("reread_tokens") if isinstance(held.get("reread_tokens"), int) and not isinstance(held.get("reread_tokens"), bool) else 18000
    found = max(0, measured - fixed_of(held)) if measured else default
    return max(found, files)


def collect(root: Path, data: Optional[Dict[str, Any]], view: Optional[Dict[str, Any]], models: List[Dict[str, Any]], now: float, fresh: bool = False,
            context_now: Optional[int] = None, held: Optional[Dict[str, Any]] = None, seen: Any = "read") -> Dict[str, Any]:
    """The facts of one task. `view`: `link.chat_of(task)`. `seen`: what `record` gave, or "read" to read it here."""
    held = held if held is not None else rules(root)
    view = view if isinstance(view, dict) else {}
    bound = bool(view.get("bound"))
    base, strong = models_for(models, str((data or {}).get("kind") or ""), held)
    out: Dict[str, Any] = {"base": base, "strong": strong, "models": {str(item["id"]): item for item in models if item.get("id")}, "current": "", "cache": None, "history": None,
                           "fresh": bool(fresh) or not bound, "context_now": None, "prices": {}, "reread": None, "compactions": None, "cap": held.get("cap")}
    if data and seen == "read":  # the window of a new chat: what the task reads back, and how often its chats were full in this stage (not for a row: `seen` None reads nothing)
        try:
            out["reread"] = reread(root, data, held)
            out["compactions"] = forced_compactions(data)
        except Exception:  # noqa: BLE001 - not known: the default window
            pass
    if not bound:
        return out
    try:
        if seen == "read":
            seen = record(session_path(data, view.get("sdk")))
        used = (view.get("context") or {}).get("used") if isinstance(view.get("context"), dict) else None
        out["current"] = str(view.get("model") or (seen or {}).get("model") or "")
        out["history"] = int(used) if isinstance(used, (int, float)) and not isinstance(used, bool) else None
        size = (view.get("context") or {}).get("window") if isinstance(view.get("context"), dict) else None
        out["window"] = int(size) if isinstance(size, (int, float)) and not isinstance(size, bool) and size > 0 else None
        out["context_now"] = context_now
        out["effort_now"] = str(view.get("effort") or "")  # what the chat's newest message named (`chatctx.effort`); "": not known
        out["prices"] = dict((seen or {}).get("prices") or {})
        out["cache"] = cache_of(view, seen, now, held, out["current"])
    except Exception:  # noqa: BLE001 - the facts are a help: what cannot be read stays None
        pass
    return out


def own_key_first(models: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """1.10 (Copilot CLI way, Q2): where the list holds models of the person's own API key (`source` is `byok`, as `ahp.models_of` gives it), the harness chooses among those only: a
    model that spends Copilot credits is run only when the person picks it. Any other list (the editor's host names no source) is returned as it is."""
    own = [item for item in models if item.get("source") == "byok"]
    return own or models


def collect_live(root: Path, link: Any, task: str, data: Optional[Dict[str, Any]], fresh: bool = False, held: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """`collect` with what the board's link holds. A link that cannot say (VS Code away, a test's small link) gives no models and no chat: the level is then kept and nothing is named."""
    view: Dict[str, Any] = {}
    models: List[Dict[str, Any]] = []
    size: Optional[int] = None
    started: Optional[float] = None
    try:
        models = own_key_first(list(link.model_list()))
    except Exception:  # noqa: BLE001
        pass
    try:
        view = dict(link.chat_of(task) or {})
        try:
            view["sdk"] = list(link.sdk_ids(task))
        except Exception:  # noqa: BLE001 - a link without ids (a test's small link): the task's own sessions
            pass
        if view.get("bound") and view.get("model"):
            with link.lock:
                binding = link.bound.get(task) or {}
                cached = link.chats.get(binding.get("chat")) if binding.get("chat") else None
                state = copy.deepcopy(cached["state"]) if cached and cached.get("state") else None
            size = chatctx.chosen_size(state, str(view["model"])) if state else None
            last = autorun_relay.last_turn(state) if state else None
            began = autorun_relay.parse((last or {}).get("startedAt")) if last and isinstance(last.get("startedAt"), str) else None
            if began is not None:
                started = began.timestamp()
            elif last and isinstance(last.get("startedAt"), (int, float)) and not isinstance(last.get("startedAt"), bool):
                started = float(last["startedAt"]) / (1000.0 if last["startedAt"] > 1e11 else 1.0)
    except Exception:  # noqa: BLE001
        pass
    found = collect(root, dict(data or {}, task=task) if task else data, view, models, time.time(), fresh, size, held)
    found["turn_started"], found["state"], found["bound"] = started, view.get("state"), bool(view.get("bound"))
    try:
        from . import autorun  # it imports much of the task module: loaded when a message goes

        found["autorun"] = bool(data) and autorun.is_on(data)
    except Exception:  # noqa: BLE001 - not known: the chat waits for a pause, as any chat
        found["autorun"] = False
    return found


def subagent_picks(root: Path, link: Any, task: str, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The models of autorun's agents for a run that starts now with picks left as `auto` (`subpick.picks`), from the board's link: the host's list, the chat's model and window.
    None when the host's list is not known (VS Code away): nothing is picked and the run starts as the person left it. A helper: it never raises."""
    from . import subpick, taskreview

    try:
        held = rules(root)
        facts = collect_live(root, link, task, data, False, held)
        if not facts.get("models"):
            return None
        try:
            window = ((link.chat_of(task) or {}).get("context") or {}).get("window")
        except Exception:  # noqa: BLE001 - not known: the policy's percent
            window = None
        try:
            again: Optional[int] = reread_r(root, dict(data, task=task), held)
        except Exception:  # noqa: BLE001 - the rules' default
            again = None
        found = subpick.picks(level(data), facts, held, taskreview.state_of(data)["n"], window, again, head_of(root, dict(data, task=task), held))
        main = (facts.get("models") or {}).get(found["main"]["model"]) if found["main"]["reason"] == "flow" and found["main"]["model"] != found["chat"] else None  # the chat already runs it: nothing to name
        found["main_message"] = ahp.model_choice(main, found["main"]["effort"]) if main else None  # `message.model` of the Start order; None: the chat keeps its own
        return found
    except Exception:  # noqa: BLE001
        return None


def live_picks(root: Path, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """1.9.6 (step 6, Q10): the routing's picks for a task now (`subpick.picks`), for a hook that has no link to the host: the host's list is the file the board saved (`modellist`). Mode `harness` only.
    None: mode `me`, no list yet, or any failure (nothing is picked and the call goes as before). The main chat's own model is not looked at: a worker is a new chat and is not capped by it."""
    from . import modellist, subpick, taskreview

    try:
        if mode(root) != "harness":
            return None
        listed = own_key_first(modellist.load(root) or [])  # 1.10: as the board's own choice (`collect_live`), so the hook asks for the model the board would pick
        if not listed:
            return None
        held = rules(root)
        facts = collect(root, data, None, listed, 0.0, True, None, held, None)
        return subpick.picks(level(data), facts, held, taskreview.state_of(data)["n"], None, None)
    except Exception:  # noqa: BLE001 - a helper: no pick, and the call goes as it did
        return None


def handoff(root: Path, task: str, started: Optional[float]) -> Optional[str]:
    """`fresh` when TASK.md was written at or after the last turn began (the agent handed over what it did), `stale` when not or when there is no TASK.md; None when the turn's time is not known."""
    if started is None or not task:
        return None
    try:
        return "fresh" if (root / task / "TASK.md").stat().st_mtime >= started else "stale"
    except OSError:
        return "stale"


def place_of(root: Path, task: str, data: Dict[str, Any], facts: Dict[str, Any], held: Dict[str, Any], making: bool, wake: bool = False) -> Dict[str, Any]:
    """Where a message of the board goes (`thinkroute.place`), from the facts `collect_live` gave. R: the reread of the newest chat less the fixed start, never less than the task's files. F: this chat's own
    (`head_of`). `wake`: the message is autorun's own wake (1.9.6, Q7): a cold, long chat may go to a new chat then."""
    from . import autorun  # it imports much of the task module: loaded when a message goes

    try:
        reread: Optional[int] = reread_r(root, dict(data, task=task), held)
    except Exception:  # noqa: BLE001 - the rules' default
        reread = None
    route = {"bound": facts.get("bound"), "state": facts.get("state"), "cache": facts.get("cache"), "history": facts.get("history"), "fixed": head_of(root, dict(data, task=task), held), "reread": reread,
             "handoff": handoff(root, task, facts.get("turn_started")), "autorun": autorun.is_on(data), "making": making, "wake": wake}
    found = thinkroute.place(route, held)
    route.update(model=facts.get("current"), window=facts.get("window"), compactions=facts.get("compactions"), cache=facts.get("cache"))  # (Q12) the step guard looks at the chat's model, window and history
    return thinkroute.step_guard(route, held, found)  # `place` is not changed: a warm chat of a stepped-price model on a larger window than it needs is compacted before the step


def message_model(found: Dict[str, Any], facts: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """What was decided, in the shape of `message.model`. None: the message names no model and the chat keeps its own."""
    entry = (facts.get("models") or {}).get(str((found.get("model") or {}).get("id") or ""))
    return ahp.model_choice(entry, str((found.get("effort") or {}).get("id") or ""), found.get("context") or 0) if entry else None


def entry_of(found: Dict[str, Any], facts: Dict[str, Any]) -> Dict[str, Any]:
    """One line of the record of a message (`.task/sent.jsonl`, key `think`): the level the person had set, what the message ran on and why, and the state it was decided in."""
    later = found.get("later") or {}
    return {
        "level": found["level"], "reason": found["reason"], "model": (found.get("model") or {}).get("id", ""), "effort": (found.get("effort") or {}).get("id", ""),
        "context": found.get("context") or 0, "context_reason": found.get("context_reason") or "",
        "multiplier": found.get("multiplier"), "switch_credits": found.get("switch_credits"), "later": (later.get("model") or {}).get("id", ""),
        "cache": facts.get("cache"), "history": facts.get("history"),
        "window": facts.get("window"), "avoided_credits": found.get("avoided_credits"),  # (routing record) how large the chat's window was, and the rewrite a wait put off
    }


def pick(root: Path, link: Any, task: str, data: Optional[Dict[str, Any]], fresh: bool = False) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Before a message goes to the chat of a task: the model it names, and the decision to record. A helper: when the decision cannot be made, the task's own model goes, as before."""
    if mode(root) == "me":
        return chatsend.model_of(data or {}), None
    try:
        held = rules(root)
        facts = collect_live(root, link, task, data, fresh, held)
        found = thinklevel.decide(level(data), facts, held)
        if found["reason"] == "no_models":  # the host lists no model of the task's tier (or no list yet): the harness cannot say which is the default here, so the task's own model goes, as before 1.9
            return chatsend.model_of(data or {}), entry_of(found, facts)
        return message_model(found, facts), entry_of(found, facts)
    except Exception:  # noqa: BLE001 - fail open (unlike the gate): a message must not be lost to its price
        return chatsend.model_of(data or {}), {"level": level(data), "reason": "failed", "model": "", "effort": "", "context": 0, "context_reason": "", "multiplier": None,
                                                "switch_credits": None, "later": "", "cache": None, "history": None}  # the message goes as before, and the record says the choice was not made


def kind_default(root: Path, link: Any, data: Optional[Dict[str, Any]], held: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """1.9.6 (D14, Q8): the default of this kind of task as a message names it: level 0 on the host's list (dev: Sonnet, medium thinking, 200K window; qa: Haiku). None when the host lists no model of
    the kind's tier (or no list yet): nothing is guessed. Never raises."""
    try:
        held = held if held is not None else rules(root)
        facts = collect_live(root, link, "", {"kind": (data or {}).get("kind")}, True, held)
        found = thinklevel.decide(0, facts, held)
        return None if found["reason"] == "no_models" else message_model(found, facts)
    except Exception:  # noqa: BLE001 - a helper: no default is named
        return None


def sized(root: Path, link: Any, model: Optional[Dict[str, Any]], held: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """1.9.6 (Q12): a message for a model whose price steps up that names no size would open it on the host's largest window (Haiku: 1M, five times the price over 100,000): it names the size under
    the step (the largest the model offers that is not over it). Any other model, or a message that names a size, is returned as it is. Never raises."""
    try:
        if not model or (model.get("config") or {}).get("contextSize"):
            return model
        held = held if held is not None else rules(root)
        step = thinklevel.price_step(str(model.get("id") or ""), held)
        entry = next((item for item in link.model_list() if item.get("id") == model.get("id")), None)
        size = thinklevel.context_for(entry, step["tokens"]) if step and entry else 0
        return dict(model, config=dict(model.get("config") or {}, contextSize=size)) if size else model
    except Exception:  # noqa: BLE001 - a helper: the message goes as it was
        return model


def new_chat_model(root: Path, link: Any, task: str, data: Optional[Dict[str, Any]], wanted: Optional[Dict[str, Any]] = None) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]], str]:
    """1.9.6 (D14): the model of a chat the board makes, `(message.model, the decision to record or None, where it came from)`. One function for every place that makes a chat (Super's reply to a task with
    no chat, the board's own new chat, Go on in a new chat, reopen, a one-click skill on a task, New task). In this order: what the person picked (`wanted`); mode `harness`: the level of the task
    on a fresh chat; the task's own model (`chat.model`); the default of this kind of task (`kind_default`). `source` is `picked`, `level`, `own`, `kind` or `none`: the host lists nothing to name,
    nothing is guessed, and the page says so (the host chooses). Never raises."""
    if wanted:
        return sized(root, link, wanted), None, "picked"
    think: Optional[Dict[str, Any]] = None
    try:
        if mode(root) == "harness":
            model, think = pick(root, link, task, data, fresh=True)
            if model and think and think.get("reason") not in ("no_models", "failed"):
                return model, think, "level"
        own = chatsend.model_of(data or {})
        if own:
            return sized(root, link, own), think, "own"
        default = kind_default(root, link, data)
        return default, think, "kind" if default else "none"
    except Exception:  # noqa: BLE001 - a helper: the chat is made with no model named, and the page says so
        return None, None, "none"


def plan_new(root: Path, link: Any, plan: Dict[str, Any], wanted: Any) -> None:
    """The New task form: the model of the first message from the level the person set there (`plan["think"]`, kept on the task once it exists). Mode `me`: the plan keeps the model the form named."""
    if mode(root) == "me":
        if not plan.get("model"):  # 1.9.6 (D14): a new chat always has a model: the default of the kind when the form named none
            plan["model"] = kind_default(root, link, {"kind": plan.get("kind")})
        plan["model"] = sized(root, link, plan.get("model"))  # 1.9.6 (Q12, walk C1): a model named with no size (an `/api/create` that sends no context) does not open on the host's largest window
        return
    try:
        held = rules(root)
        facts = collect_live(root, link, "", {"kind": plan.get("kind")}, True, held)
        found = thinklevel.decide(thinklevel.level_of(wanted), facts, held)
        plan["think"] = thinklevel.level_of(wanted)
        if found["reason"] != "no_models":  # else the plan keeps what the form named (nothing: the host picks), as before 1.9
            plan.update(model=message_model(found, facts), keep_model=False)  # not kept as the task's own model: the level decides each message
    except Exception:  # noqa: BLE001 - the task is still made, on the model the plan had
        plan["think"] = thinklevel.level_of(wanted)
        if not plan.get("model"):
            plan["model"] = kind_default(root, link, {"kind": plan.get("kind")})
        plan["model"] = sized(root, link, plan.get("model"))


def view(root: Path, link: Any, task: str, data: Optional[Dict[str, Any]], fresh: bool = False) -> Dict[str, Any]:
    """What the slider shows when it is opened: `{mode, level, max_level, max_reason, levels, cache, history, current}`. `levels`: `thinklevel.decide` for each level the slider reaches.
    `current`: the model the chat runs now, `{id, name}` or None. Numbers are plain; reasons are codes of `thinklevel.REASONS` and `MAX_REASONS`."""
    held = rules(root)
    facts = collect_live(root, link, task, data, fresh, held)
    seen = thinklevel.preview(facts, held)
    running = (facts.get("models") or {}).get(facts.get("current") or "")
    return {
        "mode": mode(root), "level": min(level(data), seen["max_level"]), "set_level": level(data), "max_level": seen["max_level"], "max_reason": seen["max_reason"], "levels": seen["levels"],
        "cache": facts.get("cache"), "history": facts.get("history"), "fresh": facts.get("fresh"), "reread": facts.get("reread"), "compactions": facts.get("compactions"),
        "current": {"id": str(running["id"]), "name": str(running.get("name") or running["id"])} if running else ({"id": facts["current"], "name": facts["current"]} if facts.get("current") else None),
    }


def light(root: Path, row: Dict[str, Any], models: List[Dict[str, Any]], held: Dict[str, Any], who: str) -> Dict[str, Any]:
    """The few fields a row of the board carries: `{mode, level, max_level, max_reason, multiplier}`. No file is read and the clock is not asked: `multiplier` is what a call costs once
    the level's own model runs (`thinklevel.nominal`), so the figure moves only when the level, the models or the size of the chat do."""
    chat = row.get("chat") if isinstance(row.get("chat"), dict) else {}
    facts = collect(root, {"kind": row.get("kind")}, chat, models, 0.0, False, None, held, None)
    highest, why = thinklevel.top(facts)
    set_level = thinklevel.level_of(row.get("think_level"))
    return {"mode": who, "level": min(set_level, highest), "max_level": highest, "max_reason": why, "multiplier": thinklevel.nominal(set_level, facts, held) if who == "harness" else None}


SENT_BYTES = 2 * 1024 * 1024  # how much of the end of `.task/sent.jsonl` is read for the trace
NEAR_BEFORE, NEAR_AFTER = 90.0, 10.0  # a message the board sent and the prompt Copilot's record shows for it: the send comes first, by as long as a slow host takes to start the turn


def sent_thinks(root: Path, task: str) -> List[Tuple[float, Dict[str, Any]]]:
    """`(when, think)` of every message the board sent with a decision, oldest first, from the end of `.task/sent.jsonl`. A line that does not parse is one bad line. Never raises."""
    out: List[Tuple[float, Dict[str, Any]]] = []
    try:
        path = chatsend.sent_file(root, task)
        size = path.stat().st_size
        with path.open("rb") as handle:
            cut = size > SENT_BYTES
            if cut:
                handle.seek(size - SENT_BYTES)
            lines = handle.read(SENT_BYTES).splitlines()
    except OSError:
        return out
    for line in lines[1:] if cut else lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        at = copilot_events.seconds(row.get("at")) if isinstance(row, dict) else None
        if at is not None and isinstance(row.get("think"), dict):
            place = row.get("place") if isinstance(row.get("place"), dict) else None
            out.append((at, dict(row["think"], place={"chat": place.get("chat"), "reason": place.get("reason")} if place else None)))
    return out


def think_near(thinks: List[Tuple[float, Dict[str, Any]]], at: Any) -> Optional[Dict[str, Any]]:
    """The decision of the message that became the prompt of time `at`: the nearest send from `NEAR_BEFORE` seconds before it to `NEAR_AFTER` after. None: the prompt was not sent by the
    board (typed in the editor), or before the level existed. `{level, reason, model, effort, multiplier}`: `model` and `effort` are what the board asked for; what ran is in the record."""
    if not isinstance(at, (int, float)) or isinstance(at, bool):
        return None
    near = [(abs(sent - at), found) for sent, found in thinks if -NEAR_AFTER <= at - sent <= NEAR_BEFORE]
    if not near:
        return None
    found = min(near, key=lambda item: item[0])[1]
    return {key: found.get(key) for key in ("level", "reason", "model", "effort", "multiplier", "cache", "history", "window", "switch_credits", "avoided_credits", "later", "place")}


def billed_prices(prompts: List[Dict[str, Any]]) -> Dict[str, Dict[str, float]]:
    """model -> `{read, write, output}` as Copilot's records of the task's sessions billed them (the end of each record; `record`). Empty where no record says: the rules' prices then hold."""
    out: Dict[str, Dict[str, float]] = {}
    for session in sorted({str(prompt.get("session_id") or "") for prompt in prompts} - {""}):
        try:
            seen = record(copilot_events.events_path(session))
        except Exception:  # noqa: BLE001
            seen = None
        for model, found in ((seen or {}).get("prices") or {}).items():
            out.setdefault(model, found)
    return out


NEAR_COMPACTION = 180.0  # a compaction the board asked for ends this long, at most, before the message it queued behind it starts


def _calls_after(prompts: List[Dict[str, Any]], start: int, session: str, after: float) -> Tuple[int, str, Optional[Dict[str, Any]]]:
    """`(how many model calls of the main agent the chat made after `after`, the model of the first, the first)`, from prompt `start` on, until the chat is summed up again or the task leaves it."""
    count, model, stop, first = 0, "", float("inf"), None
    for prompt in prompts[start:]:
        if prompt.get("session_id") != session:
            break
        stop = min([stop] + [item["at"] for item in prompt.get("compactions") or [] if isinstance(item.get("at"), (int, float)) and item["at"] > after])
        for call in prompt.get("cache_calls") or []:
            if after < call["at"] < stop:
                count += 1
                first = first or call
                model = model or str(call.get("model") or "")
        if stop != float("inf"):
            break
    return count, model, first


def _waits_for(think: Any, goal: str) -> bool:
    return isinstance(think, dict) and think.get("reason") == "cache_warm_wait" and str(think.get("later") or "") == goal


def _wait_saved(think: Dict[str, Any], prompts: List[Dict[str, Any]], index: int, price: Any, asked: List[Any]) -> Tuple[Optional[float], Optional[Dict[str, Any]]]:
    """A change of model that waited for the pause. Claimed once, by the first message of the run of waits for the same model in the same chat: every call of the run, until one runs on
    that model, is set against the same call on it. The first would have written the whole chat at the new model's price; the others read and write what they did, at its prices."""
    goal, session = str(think.get("later") or ""), prompts[index].get("session_id")
    if index > 0 and prompts[index - 1].get("session_id") == session and _waits_for(asked[index - 1] if index - 1 < len(asked) else None, goal):
        return None, None  # one rewrite put off, claimed by the first message that put it off
    saved, calls, first = 0.0, 0, None
    for at in range(index, len(prompts)):
        if prompts[at].get("session_id") != session or (at > index and not _waits_for(asked[at] if at < len(asked) else None, goal)):
            break
        for call in prompts[at].get("cache_calls") or []:
            ran = str(call.get("model") or "")
            if ran == goal:
                break
            old, new = price(ran), price(goal)
            if not old or not new:
                return None, None
            spent = (call["read"] * old["read"] + call["write"] * old["write"]) / 1e6
            instead = (call["input"] * new["write"] if first is None else call["read"] * new["read"] + call["write"] * new["write"]) / 1e6
            saved += instead - spent
            calls, first = calls + 1, first or call
        else:
            continue
        break
    if first is None:
        return None, None
    return round(saved, 2), {"kind": "wait", "before": int(first["input"]), "after": None, "calls": calls, "cost": None}


def saved_of(think: Optional[Dict[str, Any]], prompts: List[Dict[str, Any]], index: int, price: Any, every: Optional[List[Dict[str, Any]]] = None,
             asked: Optional[List[Any]] = None) -> Tuple[Optional[float], Optional[Dict[str, Any]]]:
    """What one decision of the board saved, in credits, and how it was worked out: `(saved, {kind, before, after, calls, cost})`. An estimate: what was spent is in Copilot's record, what
    would have been spent without the decision is worked out from the same record's sizes, call counts and prices. Negative: the decision cost that much (a switch at once, a summing up that
    hardly made the chat shorter, a wait on a model dearer to read than the one it waited for). `prompts`: the task's prompts as the record gave them (`cache_calls`, `compactions`,
    `session_id`, `at`), `index` the prompt of this decision; `asked`: the board's decision of each of them (None: not sent by the board); `price(model)`: `{read, write}` per million tokens,
    or None; `every`: every prompt of the task's sessions, the ones before the task was picked up too (a summing up the board asked for is a prompt of its own, and may be one of them).
    `(None, None)` when a number is missing: nothing is guessed. Each counts only what the record shows; a cache that ran cold later in both worlds is taken as read (low, not high).

      compact   (before - after) x read x the calls that followed, less `cost`: what the summing up cost (Copilot's own figure in the record) and the shorter chat written into the cache
                once (what the first call after it wrote, less the new message it would have written anyway)
      new_chat  the cold chat would have been written again whole on its own model; the new chat wrote its first call. Each later call would have read the old chat on top of what the new
                one read, less what the new chat read in to start (`after`: its largest call in its first prompt, so the brief and the files it read in again are not counted as saved)
      wait      the run of messages that waited for a change of model, call by call, against the same calls on the model it waited for (`_wait_saved`)
      switch    less than nothing: the rewrite that was paid (`switch_credits`)"""
    if not isinstance(think, dict) or not (0 <= index < len(prompts)):
        return None, None
    prompt = prompts[index]
    session, place = prompt.get("session_id"), (think.get("place") or {}).get("chat")
    try:
        if place == "compact":
            near = [item for other in (every if every is not None else prompts) if other.get("session_id") == session for item in other.get("compactions") or []
                    if item.get("ok") and isinstance(item.get("at"), (int, float)) and -NEAR_COMPACTION <= item["at"] - prompt["at"] <= 0]  # the board waits for the summing up, then sends: one that ends after the message started is Copilot's own
            if not near:
                return None, None
            done = max(near, key=lambda item: item["at"])
            before, after = done.get("before"), done.get("after")
            calls, model, first = _calls_after(prompts, index, session, done["at"])
            cost = price(model) if model else None
            if not before or after is None or before <= 0 or not cost:
                return None, None
            own = done.get("aiu") if isinstance(done.get("aiu"), (int, float)) else before * cost["read"] / 1e6  # Copilot's own figure; a record without it: the chat read once
            message = max(0, first["input"] - after) if first else 0  # what the call added on top of the summed-up chat: written in both worlds
            again = max(0, (first["write"] if first else after) - message) * max(0.0, cost["write"] - cost["read"]) / 1e6  # the shorter chat written, where it would have been read
            saved = (before - after) * cost["read"] * calls / 1e6 - own - again
            return round(saved, 2), {"kind": "compact", "before": int(before), "after": int(after), "calls": calls, "cost": round(own + again, 2)}
        if place == "new":
            own = [call for call in prompt.get("cache_calls") or []]
            before = think.get("history")
            calls, model, first = _calls_after(prompts, index, session, prompt["at"] - 1.0)
            earlier = [call for other in prompts[:index] if other.get("session_id") != session for call in other.get("cache_calls") or []]
            old_model = str(earlier[-1].get("model") or "") if earlier else model  # the old chat's own model, where the record shows it
            new, old = (price(model) if model else None), (price(old_model) if old_model else None)
            if not own or not first or not before or before <= 0 or not new or not old:
                return None, None
            after = max(int(call["input"]) for call in own)
            saved = (before * old["write"] - int(first["input"]) * new["write"]) / 1e6
            for call in _later_calls(prompts, index, session, first):
                saved += ((before - after) * old["read"] + call["input"] * (old["read"] - new["read"])) / 1e6
            return round(saved, 2), {"kind": "new_chat", "before": int(before), "after": after, "calls": calls, "cost": None}
        if think.get("reason") == "cache_warm_wait" and think.get("avoided_credits"):
            return _wait_saved(think, prompts, index, price, asked if asked is not None else [None] * index + [think])
    except Exception:  # noqa: BLE001 - a record of another shape: no figure
        return None, None
    paid = think.get("switch_credits")
    if think.get("reason") in SWITCHES and isinstance(paid, (int, float)) and not isinstance(paid, bool) and paid > 0:
        return -round(float(paid), 2), {"kind": "switch", "before": think.get("history"), "after": None, "calls": None, "cost": round(float(paid), 2)}
    return None, None


def _later_calls(prompts: List[Dict[str, Any]], index: int, session: str, first: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The calls of the chat after `first`, from prompt `index` on, until the chat is summed up or the task leaves it (the calls `_calls_after` counts, less the first)."""
    out: List[Dict[str, Any]] = []
    for prompt in prompts[index:]:
        if prompt.get("session_id") != session:
            break
        stop = min([float("inf")] + [item["at"] for item in prompt.get("compactions") or [] if isinstance(item.get("at"), (int, float)) and item["at"] > first["at"]])
        out += [call for call in prompt.get("cache_calls") or [] if first["at"] < call["at"] < stop]
        if stop != float("inf"):
            break
    return out


SWITCHES = ("switch_now", "autorun_down", "history_short")  # the reasons a model was changed on a warm chat and its rewrite paid


def ran_check(think: Optional[Dict[str, Any]], runs: Any) -> Optional[str]:
    """Did the model run what the board asked for? `same`: every run of the prompt is on the model asked (and on the effort asked, when both are known); `differs`: a run is not; None: the board
    asked for nothing (the chat kept its own model, or the choice failed) or the record gave no run, so nothing can be compared. The board's request is not the host's doing: a `differs` is a
    thing to look at, not always a fault (the host may have kept the chat's model for a reason of its own)."""
    asked, effort = str((think or {}).get("model") or ""), str((think or {}).get("effort") or "").lower()
    runs = [item for item in runs if isinstance(item, dict)] if isinstance(runs, list) else []
    if not asked or not runs:
        return None
    for item in runs:
        if str(item.get("model") or "") != asked:
            return "differs"
        ran = str(item.get("effort") or "").lower()
        if effort and ran and ran != effort:
            return "differs"
    return "same"


def routing_summary(thinks: List[Tuple[float, Dict[str, Any]]], prompts: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """What the routing did over a task, for the report: `{decisions, by_reason, compactions, new_chats, switches, failed, differs, saved, paid}`. From every message the board sent with a decision
    (`.task/sent.jsonl`), so a decision that failed or one whose prompt the record does not show is in it too. `switches`: decisions that changed the model at once and paid a rewrite
    (`SWITCHES`). `saved`, `paid`: the sums of the positive and of the negative figures of `saved_of`, apart. `differs`: prompts whose runs were not what was asked. None: the board decided nothing."""
    if not thinks:
        return None
    by_reason: Dict[str, int] = {}
    out = {"decisions": len(thinks), "by_reason": by_reason, "compactions": 0, "new_chats": 0, "switches": 0, "failed": 0, "differs": 0}
    for _at, think in thinks:
        reason = str(think.get("reason") or "")
        by_reason[reason] = by_reason.get(reason, 0) + 1
        out["failed"] += reason == "failed" or (think.get("place") or {}).get("reason") == "failed"
        chat = (think.get("place") or {}).get("chat")
        out["compactions"] += chat == "compact"
        out["new_chats"] += chat == "new"
        out["switches"] += reason in SWITCHES and bool(think.get("switch_credits"))
    out["differs"] = sum(1 for prompt in prompts if isinstance(prompt.get("think"), dict) and prompt["think"].get("check") == "differs")
    figures = [prompt["think"]["saved"] for prompt in prompts if isinstance(prompt.get("think"), dict) and isinstance(prompt["think"].get("saved"), (int, float))]
    out["saved"] = round(sum(item for item in figures if item > 0), 2) if figures else None  # estimates, of the prompts the record shows; None: no decision had a figure
    out["paid"] = round(-sum(item for item in figures if item < 0), 2) if figures else None
    return out


def extra_credits(prompts: List[Dict[str, Any]]) -> Optional[float]:
    """What the raised levels cost over the default, from the prompts of a report: for each prompt with a level above 0, its credits less what they would have been at the multiplier the
    board worked out. An estimate, and it says so where it is shown. None when no such prompt has both figures."""
    total, counted = 0.0, False
    for prompt in prompts:
        think = prompt.get("think") if isinstance(prompt.get("think"), dict) else None
        spent, times = prompt.get("aiu"), (think or {}).get("multiplier")
        if not think or not think.get("level") or not isinstance(spent, (int, float)) or not isinstance(times, (int, float)) or times <= 1:
            continue
        total, counted = total + spent * (1 - 1 / times), True
    return round(total, 2) if counted else None
