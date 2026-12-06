"""The reader (`mapper`) calls of a task (1.9.10). The agent calls readers by itself when the task's Parallel subagents switch is on (`subagents.workers_of` 2 or more, or autorun is on):
no typed command opens them any more. Readers and workers share one limit: at most the switch's number of them run at once, counted together.

A reader call is kept like a worker call (subcalls.py), in task.json `readers.calls`, under the task lock: opened at the main chat's PreToolUse, ended by the first of the reader's own Stop,
the main chat's SubagentStop with its id, the return of a call that ran inside the tool call (VS Code), a call that failed to start, or `stale` (subcalls.STALE_MINUTES). A reader writes nothing,
so there are no files to hold and no ledger lines: only the count.

The worker side (autorun.admit) counts the open readers too (`open_count`), inside the same lock, so calls made at the same moment are counted one after the other.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

from core import messages, tasks
from core.paths import cli_command

from . import subcalls

AGENT = "mapper"
KEY = "readers"


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, command=cli_command(), **values)


def calls_in(data: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """The reader calls of a task as stored (made when missing: the caller writes them back)."""
    if not isinstance(data, dict):
        return {}
    found = data.get(KEY)
    if not isinstance(found, dict):
        found = data[KEY] = {}
    calls = found.get("calls")
    if not isinstance(calls, dict):
        calls = found["calls"] = {}
    return calls


def open_count(data: Optional[Dict[str, Any]]) -> int:
    """How many reader calls are open (stale ones are not counted). Reads only."""
    found = (data or {}).get(KEY)
    calls = found.get("calls") if isinstance(found, dict) else None
    return len(subcalls.open_calls(subcalls.valid(calls), AGENT))


def admit(root: Path, task: str, tool_input: Dict[str, Any], tool_use_id: str = "") -> Optional[str]:
    """A reader is called. None lets the call through (it is counted); otherwise the refusal. Never raises on odd state."""
    from . import autorun

    from . import task as task_ops  # here, not at the top: the hook and the command line load this module, and must not load the task commands (test_cli_imports)

    seen = tasks.read(root, task)
    if seen is None or not (autorun.is_on(seen) or autorun.workers_for(seen) >= 2):
        return say("readers.deny.off")
    with task_ops.locked(root, task) as data:
        cap = autorun.cap_of(data)
        if not autorun.is_on(data) and cap < 2:
            return say("readers.deny.off")
        calls = calls_in(data)
        subcalls.expire(calls)
        workers = len(autorun.open_workers(data))
        readers = len(subcalls.open_calls(calls, AGENT))
        if workers + readers >= cap:
            return say("readers.deny.busy", open=workers + readers, max=cap)
        subcalls.register(calls, AGENT, tool_use_id, str((tool_input or {}).get("prompt") or ""))
    return None


def _end(root: Path, task: str, work: Any) -> Optional[Dict[str, Any]]:
    """Take one reader call out (under the task lock). Returns it, or None. Never raises."""
    from . import task as task_ops

    try:
        if not open_count(tasks.read(root, task)):
            return None
        with task_ops.locked(root, task) as data:
            return work(calls_in(data))
    except Exception:  # noqa: BLE001 - a helper: the count is fixed by `stale` at the latest
        return None


def on_return(root: Path, task: str, tool_use_id: str = "", prompt: str = "", result: Any = "", failed: bool = False) -> Optional[Dict[str, Any]]:
    """The main chat's `Agent` tool call of a reader came back: it ends the call (VS Code, or a failure), or only names the subagent (Copilot CLI, "started in background")."""
    return _end(root, task, lambda calls: subcalls.end_by_return(calls, tool_use_id, prompt, result, failed, AGENT)["ended"])


def on_agent_start(root: Path, task: str, agent_id: str) -> None:
    """The main chat's SubagentStart of a reader names it: bound to the one open reader call that has none."""

    def work(calls: Dict[str, Dict[str, Any]]) -> None:
        loose = [key for key, call in subcalls.open_calls(calls, AGENT) if not subcalls.bound(call)]
        if agent_id and len(loose) == 1 and not subcalls.call_of_agent(calls, agent_id):
            subcalls.bind(calls, loose[0], agent_id, subcalls.BY_ORDER)

    _end(root, task, work)


def on_child_prompt(root: Path, task: str, session: str, prompt: str) -> None:
    """The first prompt of a subagent session: a reader is bound by its call message."""
    _end(root, task, lambda calls: None if subcalls.call_of_agent(calls, session) else (subcalls.bind_prompt(calls, session, prompt, AGENT) and None))


def on_stop(root: Path, task: str, agent: str, how: str = "stop") -> Optional[Dict[str, Any]]:
    """The reader is over: its own Stop, or the main chat's SubagentStop with its id. Without an id (VS Code) the one open reader call, when there is only one."""

    def work(calls: Dict[str, Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if agent:
            found = subcalls.end_by_agent(calls, agent, how)
            if found is not None or subcalls.call_of_agent(calls, agent):
                return found
        open_ones = subcalls.open_calls(calls, AGENT, subcalls.STALE_MINUTES * 1000)
        if how != "stop" and len(open_ones) == 1 and (not agent or not subcalls.bound(open_ones[0][1])):
            return subcalls.finish(calls, open_ones[0][0], how)
        return None

    return _end(root, task, work)
