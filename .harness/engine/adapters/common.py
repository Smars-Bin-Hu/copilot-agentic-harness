"""Shared adapter helpers: tool_kinds.json, tool input parsing, HookEvent construction."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Pattern

from core.events import EVENT_NAMES, Decision, HookEvent

_TOOL_KINDS: Optional[Dict[str, Any]] = None
_SEARCH_PATTERN: Optional[Pattern[str]] = None
# `apply_patch` sends one text with the paths in its headers: "*** Update File: <path>".
_PATCH_HEADER = re.compile(r"^\*\*\* (?:Add File|Update File|Delete File|Move to):\s*(.+?)\s*$", re.MULTILINE)
_NESTED_DEPTH = 4


def tool_kinds() -> Dict[str, Any]:
    global _TOOL_KINDS
    if _TOOL_KINDS is None:
        path = Path(__file__).resolve().parent / "tool_kinds.json"
        with path.open(encoding="utf-8-sig") as handle:
            _TOOL_KINDS = json.load(handle)
    return _TOOL_KINDS


def surface_config(surface: str) -> Dict[str, Any]:
    return tool_kinds()["surfaces"][surface]


def _search_pattern() -> Pattern[str]:
    global _SEARCH_PATTERN
    if _SEARCH_PATTERN is None:
        names = [r"\s+".join(re.escape(part) for part in name.split()) for name in tool_kinds()["terminal_search_commands"]]
        _SEARCH_PATTERN = re.compile(r"(?:^|[;&|]\s*)(?:" + "|".join(names) + r")\b")
    return _SEARCH_PATTERN


def is_terminal_search(command: str) -> bool:
    return bool(_search_pattern().search(command))


def as_dict(value: Any) -> Dict[str, Any]:
    """tool_input is an object. A JSON string is read too; other text is kept under "input": a GPT model's patch arrives as plain text."""
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except ValueError:
            return {"input": value} if value else {}
        return decoded if isinstance(decoded, dict) else {"input": value}
    return {}


def _nested_paths(value: Any, keys: List[str], found: List[str], depth: int = 0) -> None:
    """Paths under a list of edits, e.g. multi_replace_string_in_file: replacements[].filePath."""
    if depth > _NESTED_DEPTH:
        return
    items = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
    for key, item in items:
        if isinstance(item, str):
            if key in keys and item and item not in found:
                found.append(item)
        elif isinstance(item, (dict, list)):
            _nested_paths(item, keys, found, depth + 1)


def tool_paths(arguments: Dict[str, Any], keys: List[str], writes: bool) -> List[str]:
    """Every path a tool call names: the top-level keys first, then nested ones, then patch headers (write tools)."""
    paths: List[str] = []
    for key in keys:
        value = arguments.get(key)
        if isinstance(value, str) and value:
            paths.append(value)
    for value in arguments.values():
        if isinstance(value, (dict, list)):
            _nested_paths(value, keys, paths)
    if writes:
        for value in arguments.values():
            if isinstance(value, str) and "*** " in value:
                paths.extend(found for found in _PATCH_HEADER.findall(value) if found not in paths)
    return paths


def text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def build_event(
    surface: str,
    event: str,
    payload: Dict[str, Any],
    session_id: Any,
    tool_name: Any,
    tool_input: Any,
) -> HookEvent:
    """Fill a HookEvent from already-extracted common values."""
    if event not in EVENT_NAMES:
        raise ValueError(f"Unsupported hook event: {event!r}")
    if not isinstance(session_id, str) or not session_id:
        raise ValueError("Hook payload does not include a session id")
    config = surface_config(surface)
    name = tool_name if isinstance(tool_name, str) else ""
    arguments = as_dict(tool_input)
    kind = config["tools"].get(name, "other") if name else ""
    command = arguments.get(config["command_key"])
    command = command if isinstance(command, str) else ""
    paths = tool_paths(arguments, config["path_keys"], kind in ("edit", "create"))
    result = HookEvent(surface=surface, event=event, session_id=session_id, raw=payload)
    result.tool_name = name
    result.tool_kind = kind
    result.command = command
    result.paths = paths
    result.is_search = kind == "search" or (kind == "terminal" and is_terminal_search(command))
    if kind == "skill":
        skill = arguments.get(config.get("skill_key", "skill"))
        result.skill = skill if isinstance(skill, str) else ""
    if kind == "subagent":
        keys = config.get("subagent_target_keys") or [config["subagent_target_key"]]
        target = next((arguments[key] for key in keys if isinstance(arguments.get(key), str) and arguments[key]), "")
        prompt = arguments.get(config["subagent_prompt_key"])
        result.subagent_target = target if isinstance(target, str) else ""
        result.subagent_prompt = prompt if isinstance(prompt, str) else ""
    return result


def render(event: HookEvent, decision: Optional[Decision]) -> Dict[str, Any]:
    """Copilot SDK engine output format: plain top-level keys (recorded 2026-10-01; a nested `hookSpecificOutput` is ignored there)."""
    new = event.new_args or (decision.args if decision is not None and decision.args else None)  # the approved command of `harness run` (core), or what a module filled in (the model of a worker call)
    swap = new if event.event == "PreToolUse" and (decision is None or decision.permission in (None, "allow")) else None  # a refused call gets no new arguments, and Copilot ignores them on a question
    if decision is None or decision.is_empty():
        return {"modifiedArgs": swap} if swap else {}
    output: Dict[str, Any] = {"modifiedArgs": swap} if swap else {}
    if event.event == "PreToolUse" and decision.permission == "leave":
        output["harnessLeave"] = True  # (1.9.43) not a decision: the extension gives Copilot none, so Copilot's assisted permissions judge the call
    elif event.event == "PreToolUse" and decision.permission == "check":
        output["harnessCheck"] = decision.check  # (1.9.43) not a decision: the extension asks the checker and calls again with its answer; never a pass by itself
    elif event.event == "PreToolUse" and decision.permission:
        output["permissionDecision"] = decision.permission
        if decision.reason:
            output["permissionDecisionReason"] = decision.reason
    if event.event == "PreToolUse" and decision.stop_workers:
        output["harnessStopWorkers"] = True  # K1: not a decision: the extension cancels the session's running subagents
    if event.event in ("Stop", "SubagentStop") and decision.block:
        output["decision"] = "block"
        output["reason"] = decision.reason
    if decision.context and event.event not in ("Stop", "SubagentStop", "UserPromptTransformed"):
        output["additionalContext"] = decision.context
    if event.event == "UserPromptTransformed" and decision.prompt:
        output["modifiedTransformedPrompt"] = decision.prompt
    return output
