"""`harness run <handle>`: the agent runs a held call the person approved (1.9.38). Python standard library only.

Before this the agent typed the approved command again. What it typed was often not the same (`| head` after it, another quote), so it was held anew, and two texts stood for one call. Now the agent sends the handle,
alone in its call; the PreToolUse hook puts the approved command in its place before any rule looks at the call (`swapped`), the rules judge that command as if the agent had typed it, and the hook gives it to Copilot
as `modifiedArgs`. What runs is the text of the entry: the one the person read.

- Nothing is let through here. A handle that names no approved (or opened) entry of this session is left as it is: the line then reaches the command `harness run`, which runs nothing and says why.
- Only the exact line counts. With anything beside it (a pipe, another command, a quote) it is not replaced.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, Optional

from . import approvals, config, filecache
from .state import atomic_write, state_lock

LINE = re.compile(r"\s*harness\s+run\s+(W-[0-9A-Fa-f]{4,16})\s*\Z")
RUNS = "approved-runs.json"  # {"runs": {handle: command}} in the runtime folder, the newest last
RUNS_KEPT = 500
READY = ("approved", "opened")  # approved: it runs once; opened: the person opened its connection, and the rules pass the same command


def handle_in(command: str) -> str:
    """The handle of a line that is `harness run <handle>` and nothing else, or ""."""
    found = LINE.match(command or "")
    return found.group(1).upper() if found else ""


def command_for(root: Path, session_id: str, handle: str) -> str:
    """The command of the entry of this session that the handle names and that may run now, or ""."""
    minutes = approvals.minutes(config.policy_or_empty(root, "gate"))
    code = approvals.resolve(root, handle, minutes, file=approvals.ACTIONS)
    entry = approvals.find(root, code, minutes, file=approvals.ACTIONS) if code else None
    if not entry or entry.get("state") not in READY or entry.get("session_id") != session_id or not entry.get("handle"):
        return ""
    return str(entry.get("command") or "")


def swapped(root: Path, payload: Dict[str, Any], event: Any) -> Optional[Dict[str, Any]]:
    """The arguments of this terminal call with the approved command in the place of `harness run <handle>`, or None: not such a call, or no such entry. Every other argument stays."""
    if event.event != "PreToolUse" or event.tool_kind != "terminal":
        return None
    handle = handle_in(event.command)
    command = command_for(root, event.session_id, handle) if handle else ""
    given = payload.get("tool_input")
    if not command or not isinstance(given, dict):
        return None
    note(root, handle, command)
    return {**given, "command": command}


def note(root: Path, handle: str, command: str) -> None:
    """Keep which command a handle stood for: the chat has only the line the agent sent, and a person must see what ran. Never in the way of the call."""
    try:
        file = approvals.path(root, RUNS)
        with state_lock(file):
            kept = {name: text for name, text in _runs(root).items() if name != handle}
            kept[handle] = command
            atomic_write(file, {"runs": dict(list(kept.items())[-RUNS_KEPT:])})
    except Exception:  # noqa: BLE001 - the page then shows the line as it was sent
        return


def _runs(root: Path) -> Dict[str, str]:
    try:
        found = json.loads(filecache.read_text(approvals.path(root, RUNS))).get("runs")
    except (OSError, ValueError, AttributeError):
        return {}
    return {str(name): text for name, text in found.items() if isinstance(text, str)} if isinstance(found, dict) else {}


def shown(root: Optional[Path], call: Dict[str, Any]) -> Dict[str, Any]:
    """The tool call of a chat as a person sees it: `harness run <handle>` with the command that ran in its place. Any other call, and a handle that ran nothing, as it is."""
    try:
        given = call.get("toolInput")
        if root is None or "harness" not in str(given):
            return call
        args = json.loads(given) if isinstance(given, str) else given
        handle = handle_in(args.get("command") or "") if isinstance(args, dict) and isinstance(args.get("command"), str) else ""
        command = _runs(root).get(handle) if handle else None
        return {**call, "toolInput": json.dumps({**args, "command": command}, ensure_ascii=False)} if command else call
    except (ValueError, TypeError, AttributeError, RecursionError):
        return call


def why_not(root: Path, handle: str) -> Dict[str, Any]:
    """What `harness run <handle>` says when the line itself ran, so nothing was put in its place: never the command, and nothing is run."""
    from .messages import text as say
    from .paths import cli_command

    name = str(handle or "").strip().upper()
    minutes = approvals.minutes(config.policy_or_empty(root, "gate"))
    code = approvals.resolve(root, name, minutes, file=approvals.ACTIONS)
    entry = approvals.find(root, code, minutes, file=approvals.ACTIONS) if code else None
    state = str((entry or {}).get("state") or "none")
    key = {"pending": "run.handle.pending", "approved": "run.handle.alone", "opened": "run.handle.alone", "used": "run.handle.used", "dismissed": "run.handle.dismissed"}.get(state, "run.handle.none")
    if (entry or {}).get("reason") == "gone":
        key = "run.handle.gone"
    return {"handle": name, "ran": False, "state": state, "next": say(key, command=cli_command(), handle=name)}
