"""The calls of subagents (parallel subagents, DESIGN section 1): one `Agent` tool call of the main chat is one "call", keyed by its `tool_use_id`.

A call is opened when the main chat's PreToolUse lets the `Agent` tool through, and it ends when the subagent is over. What "over" means differs by host:
- Copilot CLI runs the subagent in the background: the `Agent` tool call returns at once (`Agent started in background with agent_id: <id>`), and the main
  chat's Stop may come before the subagent's. Neither "the call returned" nor "the main Stop" says the subagent is over. The subagent has a hook session
  of its own (its id is the `agentId` of Copilot's events) and its own Stop: that is the end.
- VS Code runs it in the call: the PostToolUse of the `Agent` tool comes when the subagent ends.

The order of what ends a call, from the best: the subagent's own Stop (`end_by_agent`); the main chat's SubagentStop with the agent id (`end_by_agent`);
the synchronous PostToolUse of the tool call (`end_by_return`); PostToolUseFailure (`end_by_return`, the call never started); and last, `stale`: a call
still open after `stale_minutes` is taken as lost, so it cannot hold the next call back.

This module only changes the `calls` dict it is given (`{<tool_use_id>: {...}}`). It reads and writes no file: the caller keeps the dict where it
belongs (the task state under the task lock for a task, the session state for a chat without a task) and writes the ledger lines for the calls that
end here. Every function returns what it did, never raises on odd input, and never changes a call that is not meant.

A call: `{"kind", "n", "at", "prompt_head", "agent", "bound_by"}`; an ended call is returned with `key`, `result` (`done`, `failed`, `lost`) and `ended_by` added.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

STALE_MINUTES = 30
HEAD = 200  # characters of the call message kept to find the subagent again by its first prompt
BACKGROUND = re.compile(r"started in the background|started in background", re.IGNORECASE)
AGENT_ID = re.compile(r"agent_id[:=]\s*[\"']?([A-Za-z0-9][A-Za-z0-9_-]{5,})")
ID_KEYS = ("tool_use_id", "toolUseId", "toolCallId", "tool_call_id", "toolUseID")

BY_RESULT, BY_EVENTS, BY_PROMPT, BY_ORDER = "result", "events", "prompt", "order"


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def stamp(when: Optional[datetime] = None) -> str:
    return (when or now_utc()).isoformat()


def parsed(text: Any) -> Optional[datetime]:
    try:
        found = datetime.fromisoformat(str(text))
    except ValueError:
        return None
    return found if found.tzinfo else found.replace(tzinfo=timezone.utc)


def head_of(prompt: Any) -> str:
    """The first words of a call message, whitespace squeezed: what the subagent's first prompt is compared with."""
    return " ".join(str(prompt or "").split())[:HEAD]


def full_hash(prompt: Any) -> str:
    """A hash of the whole call message (outer white space cut): a subagent's first prompt is the message of its call, character for character, so this tells calls apart whose first `HEAD` characters are the same."""
    text = str(prompt or "").strip()
    return hashlib.sha1(text.encode("utf-8")).hexdigest() if text else ""


def tool_use_id_of(raw: Any) -> str:
    """The id of the tool call in a hook payload (the key differs by host); "" when it carries none."""
    if not isinstance(raw, dict):
        return ""
    for key in ID_KEYS:
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def is_background(result: Any) -> bool:
    """Does the result of the `Agent` tool call say the subagent was only started (it runs on)?"""
    return bool(BACKGROUND.search(str(result or "")))


def agent_id_in(result: Any) -> str:
    """The `agent_id: <id>` of a "started in background" result, or ""."""
    if not is_background(result):
        return ""
    found = AGENT_ID.search(str(result or ""))
    return found.group(1) if found else ""


def valid(calls: Any) -> Dict[str, Dict[str, Any]]:
    """`calls` with only the entries that are calls (a broken state file must not stop a hook)."""
    if not isinstance(calls, dict):
        return {}
    return {key: value for key, value in calls.items() if isinstance(value, dict)}


# --- the calls that are open -----------------------------------------------------------------------


def is_stale(call: Dict[str, Any], stale_minutes: int = STALE_MINUTES, now: Optional[datetime] = None) -> bool:
    began = parsed(call.get("at"))
    if began is None:
        return True  # a call without a time cannot be waited for
    return (now or now_utc()) - began > timedelta(minutes=max(1, stale_minutes))


def expire(calls: Dict[str, Dict[str, Any]], stale_minutes: int = STALE_MINUTES, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """Take out the calls open longer than `stale_minutes`; they are returned as ended (`result: lost`, `ended_by: stale`), oldest first."""
    ended = []
    for key, call in sorted(valid(calls).items(), key=lambda item: str(item[1].get("at"))):
        if is_stale(call, stale_minutes, now):
            del calls[key]
            ended.append({**call, "key": key, "result": "lost", "ended_by": "stale"})
    return ended


def open_calls(calls: Dict[str, Dict[str, Any]], kind: str = "", stale_minutes: int = STALE_MINUTES, now: Optional[datetime] = None) -> List[Tuple[str, Dict[str, Any]]]:
    """`(key, call)` of the calls still open, oldest first; those past `stale_minutes` are not counted (call `expire` to remove them). `kind`: only that kind."""
    found = [(key, call) for key, call in valid(calls).items() if (not kind or call.get("kind") == kind) and not is_stale(call, stale_minutes, now)]
    return sorted(found, key=lambda item: (str(item[1].get("at")), int(item[1].get("n") or 0)))


def next_n(calls: Dict[str, Dict[str, Any]], floor: int = 0) -> int:
    """The number of the next call: one more than the highest number seen (`floor`: a count the caller keeps, which must not go back)."""
    top = floor
    for call in valid(calls).values():
        number = call.get("n")
        if isinstance(number, int) and not isinstance(number, bool):
            top = max(top, number)
    return top + 1


def keyless(calls: Dict[str, Dict[str, Any]], prompt: Any, number: int) -> str:
    """The key of a call the host gave no id: `p<hash of the message>` (so two calls sent at the same moment get the same keys in whatever order they are judged),
    with `-2`, `-3` ... when the same message is sent twice; `n<number>` when there is no message."""
    head = head_of(prompt)
    if not head:
        return f"n{number}"
    base = "p" + hashlib.sha1(head.encode("utf-8")).hexdigest()[:8]
    key, more = base, 1
    while key in calls:
        more += 1
        key = f"{base}-{more}"
    return key


def register(
    calls: Dict[str, Dict[str, Any]], kind: str, tool_use_id: str = "", prompt: Any = "", n: Optional[int] = None, now: Optional[datetime] = None,
) -> str:
    """Open a call (the caller has checked the limits, under the lock). Returns its key: the `tool_use_id`, or `keyless` when the host gave none.
    A call with this key that is open is replaced: the host sent the same tool call twice."""
    number = n if isinstance(n, int) and not isinstance(n, bool) else next_n(calls)
    key = tool_use_id.strip() or keyless(calls, prompt, number)
    calls[key] = {"kind": kind, "n": number, "at": stamp(now), "prompt_head": head_of(prompt), "prompt_hash": full_hash(prompt), "agent": "", "bound_by": ""}
    return key


def adopt_legacy(calls: Dict[str, Dict[str, Any]], legacy: Any, kind: str = "worker") -> Optional[str]:
    """A run that began before calls existed holds `worker_open: {"call": n, "at": iso}`: it counts as one call without an agent. Returns the key, or None."""
    if not isinstance(legacy, dict) or calls:
        return None
    number = legacy.get("call")
    key = register(calls, kind, "", "", number if isinstance(number, int) and not isinstance(number, bool) else None)
    if parsed(legacy.get("at")) is not None:
        calls[key]["at"] = str(legacy["at"])
    return key


# --- which subagent a call is -----------------------------------------------------------------------


def bound(call: Dict[str, Any]) -> bool:
    return bool(call.get("agent"))


def bind(calls: Dict[str, Dict[str, Any]], key: str, agent: str, how: str) -> bool:
    """Set the subagent of a call that has none. False: no such call, no agent, or it is bound already (it is never moved)."""
    call = valid(calls).get(key)
    if call is None or not agent or bound(call):
        return False
    call["agent"], call["bound_by"] = agent, how
    return True


def bind_result(calls: Dict[str, Dict[str, Any]], tool_use_id: str, result: Any) -> str:
    """(a) The result of the `Agent` tool call names the subagent (Copilot CLI): bind it to the call of this `tool_use_id`. Returns the agent id, or "" when nothing was bound."""
    agent = agent_id_in(result)
    if agent and tool_use_id and bind(calls, tool_use_id, agent, BY_RESULT):
        return agent
    return ""


def bind_pair(calls: Dict[str, Dict[str, Any]], agent: str, tool_use_id: str) -> str:
    """(b) Copilot's events say which tool call started which subagent (`subagent.started`: `agentId` and `data.toolCallId`): bind the subagent to the open call with that key. Exact. Returns the key, or ""."""
    call = valid(calls).get(tool_use_id)
    if not agent or call is None or any(other.get("agent") == agent for other in valid(calls).values()):
        return ""
    return tool_use_id if bind(calls, tool_use_id, agent, BY_EVENTS) else ""


def bind_prompt(calls: Dict[str, Dict[str, Any]], agent: str, prompt: Any, kind: str = "") -> str:
    """(c) The first prompt of a subagent session is its call message: bind the subagent to the unbound call whose whole message is the same (`prompt_hash`); failing that, to the one unbound call whose first
    words (`HEAD` characters) are the same, when there is only one (calls made by the same scheduler start alike). Returns the key, or ""."""
    head = head_of(prompt)
    if not agent or not head or any(call.get("agent") == agent for call in valid(calls).values()):
        return ""
    loose = [(key, call) for key, call in open_calls(calls, kind) if not bound(call)]
    whole = full_hash(prompt)
    for key, call in loose:
        if whole and call.get("prompt_hash") == whole:
            return key if bind(calls, key, agent, BY_PROMPT) else ""
    same = [key for key, call in loose if call.get("prompt_head") == head]
    if len(same) == 1:
        return same[0] if bind(calls, same[0], agent, BY_PROMPT) else ""
    return ""


def bind_order(calls: Dict[str, Dict[str, Any]], agent: str, kind: str = "") -> str:
    """(c) Nothing else matched: bind the subagent to the oldest unbound call. A guess, and marked as one (`bound_by: order`). Returns the key, or ""."""
    if not agent or any(call.get("agent") == agent for call in valid(calls).values()):
        return ""
    for key, call in open_calls(calls, kind):
        if not bound(call):
            return key if bind(calls, key, agent, BY_ORDER) else ""
    return ""


def bind_child(calls: Dict[str, Dict[str, Any]], agent: str, prompt: Any, kind: str = "") -> str:
    """A subagent session started: by its message, else by order. Returns the key, or "" (already bound, or no unbound call)."""
    return bind_prompt(calls, agent, prompt, kind) or bind_order(calls, agent, kind)


def call_of_agent(calls: Dict[str, Dict[str, Any]], agent: str) -> Optional[str]:
    """The key of the open call whose subagent is `agent`, or None."""
    if not agent:
        return None
    return next((key for key, call in valid(calls).items() if call.get("agent") == agent), None)


# --- the end of a call -------------------------------------------------------------------------------


def finish(calls: Dict[str, Dict[str, Any]], key: str, how: str, result: str = "done") -> Optional[Dict[str, Any]]:
    """Take a call out and return it as ended. None when it is not there (a second end of the same call does nothing)."""
    call = valid(calls).get(key)
    if call is None:
        return None
    del calls[key]
    return {**call, "key": key, "result": result, "ended_by": how}


def end_by_agent(calls: Dict[str, Dict[str, Any]], agent: str, how: str = "stop") -> Optional[Dict[str, Any]]:
    """The subagent is over: its own Stop (`how: stop`) or the main chat's SubagentStop with its id (`how: subagent_stop`)."""
    key = call_of_agent(calls, agent)
    return finish(calls, key, how) if key else None


def find_return(calls: Dict[str, Dict[str, Any]], tool_use_id: str = "", prompt: Any = "", kind: str = "") -> Optional[str]:
    """The call a PostToolUse or PostToolUseFailure of the `Agent` tool belongs to: by its tool_use_id; else by the message; else the oldest open one."""
    found = valid(calls)
    if tool_use_id and tool_use_id in found:
        return tool_use_id
    ordered = open_calls(calls, kind, STALE_MINUTES * 1000)  # the stale ones too: a late return still names its call
    head = head_of(prompt)
    if head:
        same = [key for key, call in ordered if call.get("prompt_head") == head]
        if same:
            return same[0]
    if tool_use_id:
        return None  # the host gave an id and it is not ours: do not end another call for it
    return ordered[0][0] if ordered else None


def end_by_return(calls: Dict[str, Dict[str, Any]], tool_use_id: str = "", prompt: Any = "", result: Any = "", failed: bool = False, kind: str = "") -> Dict[str, Any]:
    """The `Agent` tool call came back in the main chat. Returns `{"ended": <call or None>, "bound": <agent id or "">}`.
    Failed: the call never ran, it ends (`result: failed`). A "started in background" result ends nothing: it names the subagent (`bound`).
    Anything else is the answer of a subagent that ran inside the call (VS Code): the call ends."""
    key = find_return(calls, tool_use_id, prompt, kind)
    if key is None:
        return {"ended": None, "bound": ""}
    if failed:
        return {"ended": finish(calls, key, "failure", "failed"), "bound": ""}
    if is_background(result):
        return {"ended": None, "bound": bind_result(calls, key, result)}
    return {"ended": finish(calls, key, "return"), "bound": ""}
