"""The Trace tab of a task page (1.6, B74): a timeline of the tool calls and the gate decisions of the task's session.

It reads the hook log only, the tail of it. A line holds the tool, its kind, the paths it touched, how long it took,
and for a refusal the rule and the reason. There is no thinking, no reply and no prompt text in the hook log.

The tree (1.6.32): with the Trace tab open, the same lines are cut into the prompts of the Time and usage page (`tree`), with the numbers of the whole task and what
was blocked or failed. It reads the whole logs and Copilot's record, so it runs only when asked, at most every FRESH_S seconds. A prompt's text follows `report.prompt_chars`,
as on that page. How long the model thought is known; what it thought is not: Copilot's record keeps it empty or sealed.

Subagents (1.6.11): a subagent (the reviewer, the mapper) runs in a session of its own, and its session id is the `agentId` that Copilot's record
(`events.jsonl` of the main session) puts on its rows. The record is read only to find those ids and names: a line that holds `subagent.started`
(a test of the bytes first, so the tail is not parsed whole; the answer is cached by the file's size and time). The calls and refusals of each are read from
its own hook log, with the same code, and each entry gets `source`, the agent's name. Where the record is missing, or `report.copilot_events` is false,
the Trace is the main session alone, as before.
"""

from __future__ import annotations

import bisect
import json
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core import calls, config, copilot_events, gitcard, postmatch, redact, termcard
from core.logs import read_tail, reading_path

from . import callmatch, common, gatedecisions, taskinsight

TAIL_BYTES = 768 * 1024
SHOWN = 300  # the newest entries; `cut` says how many older ones are left out
TEXT_CHARS = 200
EVENTS_TAIL = 1024 * 1024  # the end of Copilot's record, looked at for `subagent.started`
SUB_TAIL = 256 * 1024  # the end of a subagent's hook log
MAX_SUBAGENTS = 12  # the newest ones
ROWS_KEPT = 2000  # the lines the tree sends, the newest; an older prompt keeps its numbers
ROWS_PER_PROMPT = 300
RUN_ROWS_KEPT = 8000  # a task that has had an autorun run (1.8, step 9): one prompt holds the whole run, with a worker for each step, and every worker is shown
RUN_ROWS_PER_PROMPT = 6000
PROBLEMS_KEPT = 100
FRESH_S = 10.0  # the files change all the time while the agent works: the tree is read again at most this often
SAME_CALL_S = 3.0  # the hook and Copilot's record see the start of one call within this
TREES_KEPT = 20
_found: Dict[str, Tuple[Tuple[int, int], List[Tuple[str, str, float]]]] = {}  # events file -> (size, mtime), its subagents
_trees: Dict[Tuple[str, str], Tuple[Any, float, Dict[str, Any]]] = {}  # (root, task) -> what its files were, when it was read, the tree. 1.9.2: the root is in the key: two roots with a task of one name (a test run, a second harness in one process) shared a held tree


REASON_CHARS = 1600  # (1.7.38, C13 FR 11) what the gate told the agent, kept whole enough to show the right way it ends with; the row shows the start and the rest opens


def _clip(text: Any, limit: int = TEXT_CHARS) -> str:
    text = redact.text(str(text or "")).strip()
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _path(text: Any) -> str:
    """A path, which `redact.text` would take for a key: a long path is one long run with no space."""
    text = redact.path(str(text or "")).strip()
    return text if len(text) <= TEXT_CHARS else text[:TEXT_CHARS - 1].rstrip() + "…"


CHECKER_KEYS = ("kind", "outcome", "reason", "ms", "model")


def _checked(row: Dict[str, Any]) -> Dict[str, Any]:
    """(1.9.43) What the checker said of the call (`checker` of the hook log row), for the row: its kind, what the harness did, its reason, the time, the model, the files it read,
    the systems; and the command it judged, where the row has none. Empty when no checker judged it."""
    found = row.get("checker")
    if not isinstance(found, dict) or not found.get("kind"):
        return {}
    said = {key: found.get(key) for key in CHECKER_KEYS if found.get(key) not in (None, "")}
    said["reason"] = _clip(said.get("reason"), REASON_CHARS)
    said["files"] = [_path(item) for item in (found.get("files") or [])[:8]]
    said["systems"] = [_clip(item, 80) for item in (found.get("systems") or [])[:8]]
    out: Dict[str, Any] = {"checker": said}
    if found.get("command"):
        out["command"] = _clip(found.get("command"))
    return out


def build(rows: List[Dict[str, Any]], shown: int = SHOWN, source: str = "") -> Dict[str, Any]:
    """The entries, oldest first. `kind`: tool (a call that went through), gate (a refusal, or a call sent to a person), prompt (the user sent a message; no text).
    `source`: the name of the subagent whose rows these are (set on each entry); empty for the main session."""
    entries: List[Dict[str, Any]] = []
    pending: Dict[str, List[Dict[str, Any]]] = {}
    for row in sorted(rows, key=lambda item: str(item.get("at") or "")):
        event, name, at = row.get("event"), str(row.get("tool_name") or ""), str(row.get("at") or "")
        if event == "UserPromptSubmit" and not row.get("from_subagent") and not row.get("continuation"):
            entries.append({"at": at, "kind": "prompt"})
            pending.clear()  # what a person stopped or denied never ends: it must not take the end of a later call

        elif event == "PreToolUse" and row.get("decision") in ("deny", "ask"):
            target = row.get("target") if isinstance(row.get("target"), dict) else {}
            entries.append({
                "at": at, "kind": "gate", "tool": name, "tool_kind": str(row.get("tool_kind") or ""), "decision": "held" if common.is_held(row) else row["decision"],  # a call that waits for the person is held, not blocked (C12 RC-4)
                "rule": str(row.get("kind") or "") or ".".join(str(item) for item in (row.get("by") or [])), "reason": _clip(row.get("reason"), REASON_CHARS),
                "paths": [_path(item) for item in target.get("paths") or []], "command": _clip(target.get("command")), **_checked(row),
                "call_id": str(row.get("call_id") or ""), "system": str(_call_of(row).get("system") or ""),
            })
            whole = _clip(target.get("command"), COMMAND_CHARS)  # the whole command, for Gate decisions: only where the row's own is cut
            if len(whole) > len(entries[-1]["command"]):
                entries[-1]["whole"] = whole
        elif event == "PreToolUse" and name:
            item = {"at": at, "kind": "tool", "tool": name, "tool_kind": str(row.get("tool_kind") or ""), "paths": [], "seconds": None, "ok": None, **_checked(row)}
            if row.get("kind") == "plain-read":
                item["by"] = "plain-read"  # (1.9.43) the gate's read list let it through, with no model
            begun = copilot_events.seconds(at)
            alive = [call for call in pending.get(name, []) if begun is None or abs(begun - (copilot_events.seconds(call["at"]) or begun)) <= SAME_CALL_S]  # calls that run together start together
            pending[name] = alive + [item]
            entries.append(item)
        elif event in ("PostToolUse", "PostToolUseFailure") and name:
            waiting = pending.get(name) or []
            item = waiting.pop(0) if waiting else None
            if item is None:
                item = {"at": at, "kind": "tool", "tool": name, "tool_kind": str(row.get("tool_kind") or ""), "seconds": None}
                entries.append(item)
            started, ended = copilot_events.seconds(item["at"]), copilot_events.seconds(at)
            item["seconds"] = round(max(0.0, ended - started), 1) if started is not None and ended is not None and started != ended else item.get("seconds")
            item["ok"] = event == "PostToolUse"
            target = row.get("target") if isinstance(row.get("target"), dict) else {}
            item["paths"] = [_path(path) for path in target.get("paths") or []]
            if event == "PostToolUseFailure":
                item["error"] = _clip(row.get("error"))
    for item in entries:  # a call the PostToolUse hook is not started for (`core/postmatch.py`: a skill, a web fetch, a rename) has no row for its end, and is not running: its start is all the log says. A failure still has its row (PostToolUseFailure has no matcher)
        if item["kind"] == "tool" and item.get("ok") is None and not postmatch.matches(item["tool"]):
            item["ok"] = True
            item["end_unlogged"] = True
    if source:
        entries = [dict(item, source=source) for item in entries if item["kind"] != "prompt"]  # a subagent's prompt is the agent's call message, not the user
    cut = max(0, len(entries) - shown)
    return {"entries": entries[cut:], "cut": cut}


# --- what the person decided (1.7.38, C13 F3 AP) -----------------------------------------------------------------------------------------------------------------
# The Agent actions tab says what the agent did and what the gate answered; here the person's side is put in by time: a call approved (alone or in a batch, with the files it was approved with), a connection opened,
# a call not approved (with the reason and the person's line), the calls a close voided, and what became of an approved call (it ran, the approval ran out, the agent asked again with another command).
# Nothing is stored for this: the task's history (task.json events), the draft of each call (OUTBOX/) and the hook log say it all.

DECISION_EVENTS = ("approve-call", "outbox-dismiss", "allow-env", "void")
_CODE_LINE = re.compile(r"^([0-9A-Fa-f]{6}): (.*)$", re.DOTALL)
APPROVAL_COMMAND_CHARS = 1500
FOLLOW_S = 1800.0  # how long after an approval a call of the same system is read as the agent coming back with another command


def draft_command(root: Path, task: str, code: str) -> str:
    """The command of a held call exactly as the draft kept it (the first fenced block under its command heading), or ""."""
    try:
        for path in sorted((root / task / "OUTBOX").glob(f"{code}-*.md")):
            text = path.read_text(encoding="utf-8")
            found = re.search(r"```\n(.*?)\n```", text, re.DOTALL)
            if found:
                return found.group(1).strip()[:APPROVAL_COMMAND_CHARS]
    except OSError:
        pass
    return ""


GATE_KINDS = {"terminal-approved": (termcard.SYSTEM, True), "git-approved": (gitcard.SYSTEM, True), "terminal-approval": (termcard.SYSTEM, False), "git-approval": (gitcard.SYSTEM, False)}  # a held command's line has no `external`: its `kind` says the system, and whether the gate used an approval for it (W8-02)


def _call_of(one: Dict[str, Any]) -> Dict[str, Any]:
    """What a hook line says of the call: `external` for an outside call; for a terminal or git command the gate held or let through on an approval (state `used`), the same from its `kind`."""
    if isinstance(one.get("external"), dict):
        return one["external"]
    system, approved = GATE_KINDS.get(str(one.get("kind") or ""), ("", False))
    return {"system": system, "env": "", "approved": approved} if system else {}


def _outcome(rows: List[Dict[str, Any]], row: Dict[str, Any], taken: set, minutes: int, now: float) -> None:
    """What became of an approved call, from the hook log: the first run of the same system and environment after the approval that is not another approval's is its run. No run, and the approval is still good: waiting.
    No run, and a call of the same system was held again within FOLLOW_S: the agent came back with another command. No run, and the approval ran out: expired."""
    given = copilot_events.seconds(row["at"]) or 0.0
    for index, one in enumerate(rows):
        ran = copilot_events.seconds(one.get("at"))
        external = _call_of(one)
        if index in taken or one.get("event") != "PreToolUse" or ran is None or ran < given or not external.get("approved"):
            continue
        if (external.get("system"), external.get("env")) == (row.get("system"), row.get("env") or external.get("env")):
            taken.add(index)
            row.update(outcome="ran", ran_at=one["at"])
            return
    again = next((one for one in rows if one.get("event") == "PreToolUse" and given < (copilot_events.seconds(one.get("at")) or 0.0) <= given + FOLLOW_S and common.is_held(one)
                  and _call_of(one).get("system") == row.get("system")), None)
    row["outcome"] = "changed" if again is not None else "expired" if now > given + minutes * 60.0 else "waiting"


def decisions(root: Path, data: Dict[str, Any], task: str, sessions: Optional[List[str]] = None, limit: int = 400) -> List[Dict[str, Any]]:
    """The person's decisions of this task as rows for the Agent actions list, oldest first: `{at, kind: "decision", what, ...}`. `what`: approved (code, batch: 0 for one call alone, else how many were approved together,
    system, env, files [{path, sha}], command, outcome, ran_at), opened (name, env, on), dismissed (code, reason, note), void (text). Never raises."""
    try:
        from core import approvals as approvals_core

        minutes = approvals_core.minutes(config.policy_or_empty(root, "gate"))
        surface = str(data.get("surface") or "vscode")
        logged: List[Dict[str, Any]] = []
        for session in sessions or [str(data.get("session_id") or "")]:
            if session:
                logged += read_tail(reading_path(root, surface, session), TAIL_BYTES)
        logged.sort(key=lambda item: str(item.get("at") or ""))
        now, taken = time.time(), set()
        out: List[Dict[str, Any]] = []
        for event in data.get("events") or []:
            what, facts = str(event.get("what") or ""), event.get("facts") if isinstance(event.get("facts"), dict) else {}
            if what not in DECISION_EVENTS:
                continue
            row: Dict[str, Any] = {"at": str(event.get("at") or ""), "kind": "decision", "round": event.get("round", 1)}
            if what == "approve-call":
                code = str(facts.get("code") or "")
                row.update(what="approved", code=code, batch=int(facts.get("batch") or 0), system=str(facts.get("system") or ""), env=str(facts.get("env") or ""),
                           files=[{"path": str(path), "sha": str(sha)} for path, sha in (facts.get("files") or {}).items()][:12], command=draft_command(root, task, code))
                _outcome(logged, row, taken, minutes, now)
            elif what == "outbox-dismiss":
                found = _CODE_LINE.match(str(event.get("detail") or ""))
                row.update(what="dismissed", code=str(facts.get("code") or (found.group(1) if found else "")).upper(), reason=str(facts.get("reason") or ""), note=str(facts.get("note") or ""), text="" if facts else (found.group(2) if found else str(event.get("detail") or "")))
                row["command"] = draft_command(root, task, row["code"]) if row["code"] else ""
            elif what == "allow-env":
                detail = str(event.get("detail") or "")
                row.update(what="opened" if detail.endswith(": on") else "closed", name=str(facts.get("name") or common.plain_event("allow-env", detail)[1]), env=str(facts.get("env") or ""), links=str(facts.get("name") or detail).startswith("links"))
            else:
                row.update(what="void", text=_clip(event.get("detail")))
            out.append(row)
        return out[-limit:]
    except Exception:  # noqa: BLE001 - a record that is not what it should be must not take the page down
        return []


def has_run(data: Dict[str, Any]) -> bool:
    """Has the task had an autorun run? Its workers are many (a step each): the Trace lists all of them, not the newest MAX_SUBAGENTS."""
    run = data.get("autorun") if isinstance(data, dict) else None
    return isinstance(run, dict) and bool(run.get("started_at"))


def subagents(root: Path, session: str, since: float, limit: int = MAX_SUBAGENTS) -> List[Tuple[str, str, float]]:
    """(agent id, name, start) of the subagents the record of the session says began since `since`, the newest `limit`, oldest first. Never raises."""
    try:
        if not bool((config.policy_or_empty(root, "task").get("report") or {}).get("copilot_events", True)):
            return []
        path = copilot_events.events_path(session)
        if path is None:
            return []
        stat = path.stat()
        key, stamp = str(path), (stat.st_size, stat.st_mtime_ns)
        held = _found.get(key)
        if held is None or held[0] != stamp:
            with path.open("rb") as handle:
                handle.seek(max(0, stat.st_size - EVENTS_TAIL))
                lines = handle.read().splitlines()
            out: Dict[str, Tuple[str, str, float]] = {}
            for line in lines[1:] if stat.st_size > EVENTS_TAIL else lines:
                if b'"subagent.started"' not in line and b'"subagent.selected"' not in line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                data = row.get("data") if isinstance(row, dict) and isinstance(row.get("data"), dict) else {}
                at = copilot_events.seconds(row.get("timestamp")) if isinstance(row, dict) else None
                agent = str(row.get("agentId") or "") if isinstance(row, dict) else ""
                if copilot_events.is_checker(str(row.get("type") or ""), data):
                    out.pop(agent, None)  # the harness's own checker: its checks are on the calls they were made for
                elif agent and at is not None and row.get("type") == "subagent.started":
                    out[agent] = (agent, _clip(data.get("agentName") or data.get("agentType") or "subagent")[:40], at)
            if len(_found) >= 50:
                _found.clear()
            held = _found[key] = (stamp, list(out.values()))
        return sorted((item for item in held[1] if item[2] >= since), key=lambda item: item[2])[-limit:]
    except Exception:  # noqa: BLE001 - Copilot's file is not ours; the Trace is the main session alone then
        return []


def problem(item: Dict[str, Any]) -> bool:
    return (item["kind"] == "gate" and item.get("decision") == "deny") or (item["kind"] == "tool" and item.get("ok") is False)


def entries_of(root: Path, surface: str, session: str, since: str) -> List[Dict[str, Any]]:
    """Every call and refusal of a session and of its subagents, whatever the size of the logs."""
    names = {agent: name for agent, name, _at in subagents(root, session, 0.0, sys.maxsize)}
    found = build(common.read_session(root, surface, session), sys.maxsize)["entries"]
    for child in common.child_sessions(root, surface, session, since):
        found += build(child["rows"], sys.maxsize, names.get(child["session_id"]) or str(child["rows"][0].get("agent_type") or "subagent"))["entries"]
    return found


def nodes_of(info: Dict[str, Any], entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One node for each prompt of `info`, oldest first: its numbers, and in `rows` when the model thought, the subagents and the lines of `entries` that fall in it."""
    moment = copilot_events.seconds
    nodes = [{
        "n": item["n"], "at": item["at"], "text": _clip(item.get("text")), "stage": item.get("stage_label", ""), "seconds": item.get("active_s"), "turns": item.get("turns", 0),
        "tool_calls": item.get("tool_calls", 0), "subagents": item.get("subagents", 0), "asked": item.get("asked", 0), "blocked": 0, "failed": 0, "cut": 0,
        "rows": [dict(think, kind="think") for think in item.get("thinks") or [] if think["seconds"]],
    } for item in info["prompts"]]
    starts = [(moment(item["at"]) or 0.0) - 1 for item in info["prompts"]]
    ends = [(moment(item.get("until")) or float("inf")) - 1 for item in info["prompts"]]
    for run in info.get("subagents") or []:
        nodes[run["prompt"] - 1]["rows"].append({"kind": "subagent", "at": run["at"], "agent": _clip(run["agent"]), "seconds": run["seconds"], "tool_calls": run["tool_calls"], "model": run["model"]})
    for item in entries:
        at = moment(item.get("at"))
        index = bisect.bisect_right(starts, at) - 1 if at is not None else -1
        if index >= 0 and at < ends[index] and not (item["kind"] == "prompt" and at - starts[index] <= taskinsight.MATCH_SECONDS + 1):  # the node itself; a later one is a prompt the record no longer has (withdrawn)
            nodes[index]["rows"].append(item)
    for node in nodes:
        node["rows"].sort(key=lambda row: moment(row["at"]) or 0.0)
    return nodes


def settle(node: Dict[str, Any], item: Dict[str, Any], stopped_at: Optional[float]) -> None:
    """The calls of a prompt whose end the hook never saw (no Post hook fires for them) are not running. The person denied the call, or it failed before it ran: Copilot's record says so.
    Or the turn was stopped, or a newer prompt came: the call will not end. Only the newest prompt can have a call that really runs."""
    moment = copilot_events.seconds
    refused = list(item.get("refused") or [])
    open_rows = [row for row in node["rows"] if row["kind"] == "tool" and row.get("ok") is None]
    # a refused call of Copilot's record and its hook line: by family and order, as `with_commands` (1.8.43); a record without the name (older) by time alone
    pairs = callmatch.pair([(moment(row["at"]), row.get("tool") if all(call.get("name") for call in refused) else "") for row in open_rows],
                           [(call.get("at"), call.get("name") or "") for call in refused])
    for index, row in enumerate(open_rows):
        at = moment(row["at"])
        found = refused[pairs[index]] if index in pairs else None
        if found is not None:
            row.update(ok=False, seconds=found["seconds"] or row.get("seconds"), error=_clip(found["error"]))
        elif item.get("until") or (stopped_at is not None and at is not None and at <= stopped_at):
            row["stopped"] = True


COMMAND_CHARS = 4000  # a command shown on the Agent actions tab (1.8.22): its first line on the row, the whole of it when the row opens


def _one(text: str) -> str:
    return " ".join(str(text or "").split())


def with_commands(node: Dict[str, Any], started: List[Dict[str, Any]], outside: List[Dict[str, Any]]) -> None:
    """(1.8.22) The command of each call of a prompt that went through, from Copilot's record (the harness's log keeps none: only a call that was refused or held); and for a call
    to an outside system, what the gate noted of it (`calls.jsonl`): `call` {system, env, verb, how, code}. A call is matched by family and order (`callmatch.pair`, 1.8.43: by name and
    3 seconds it missed on a slow PC). Call it for the prompts oldest first: a command taken is removed from `started`, and one from before the prompt is not offered."""
    moment = copilot_events.seconds
    when = lambda item: float(item["at"]) if isinstance(item.get("at"), (int, float)) else moment(item.get("at"))  # noqa: E731
    begin = moment(node.get("at"))
    rows = [row for row in node["rows"] if row["kind"] == "tool" and not row.get("command") and not row.get("source")]  # a subagent's calls are not in the main record
    pool = [item for item in started if begin is None or (when(item) or 0.0) >= begin - callmatch.HOOK_EARLY_S]
    pairs = callmatch.pair([(moment(row["at"]), row.get("tool")) for row in rows], [(when(item), item.get("name")) for item in pool])
    for index, number in pairs.items():
        row, found = rows[index], pool[number]
        started.remove(found)
        row["command"] = _clip(found["command"], COMMAND_CHARS)
        at = moment(row["at"]) or 0.0
        said = _one(found["command"])
        call = next((item for item in outside if _one(item.get("command")) == said and abs((moment(item.get("at")) or 0.0) - at) <= 60), None)
        if call is not None:
            outside.remove(call)
            row["call"] = {key: str(call.get(key) or "") for key in ("system", "env", "verb", "how", "code")}


REPLY_CHARS = 1500  # of the agent's last words in a prompt, shown under it (C1); the whole round opens from the board's stream


def with_stream(root: Path, task: str, nodes: List[Dict[str, Any]]) -> None:
    """(C1) What the board kept of the task's chats (`.task/stream.jsonl`, `chatstream`) put on the prompts: each prompt whose turn the stream holds (matched by its start, `turn_of_round`) gets `turn`
    (its id: the page opens the whole round from it), `reply` (the agent's last words, cut to REPLY_CHARS; `reply_cut`), the prompt's own words when Copilot's record gave none, and on each tool row
    of the hook log the call of that turn it was (`call_id`, by family and order: `callmatch.pair`) with `live`, the line the Live tab draws for it (a call opens to its input and output from there), and the
    command when the record gave none. Works with Copilot's record gone. Never raises: the stream is an extra."""
    try:
        from . import chatlive, chatstream
        turns = [turn for turn in chatstream.read(root, task)["turns"] if not turn.get("sub")]
    except Exception:  # noqa: BLE001
        return
    if not turns:
        return
    for node in nodes:
        try:
            turn = chatstream.turn_of_round(turns, node.get("at"), node.get("text"))
            if turn is None:
                continue
            node["turn"] = turn["id"]
            if not node.get("text") and turn.get("text"):
                node["text"] = _clip(turn["text"])
            said = [part for part in turn["parts"] if part.get("kind") == "markdown" and str(part.get("content") or "").strip()]
            if said:
                text = str(said[-1]["content"])
                node["reply"] = redact.text(text[:REPLY_CHARS])
                node["reply_cut"] = len(text) > REPLY_CHARS
            parts = [part for part in turn["parts"] if part.get("kind") == "toolCall" and isinstance(part.get("toolCall"), dict)]
            rows = [row for row in node["rows"] if row.get("kind") == "tool" and not row.get("source")]
            seen = lambda part: part["t0"] / 1000.0 if isinstance(part.get("t0"), (int, float)) and part["t0"] > 0 else None  # noqa: E731 - when the board saw the call; a turn written later has none
            pairs = callmatch.pair([(copilot_events.seconds(row.get("at")), row.get("tool")) for row in rows], [(seen(part), part["toolCall"].get("toolName")) for part in parts])  # by family and order (1.8.43)
            for index, number in sorted(pairs.items()):
                row, call = rows[index], parts[number]["toolCall"]
                ident = str(call.get("toolCallId") or "")
                if not ident:
                    continue
                row["call_id"] = ident
                row["live"] = chatlive.tool_item(call, ident, False, root)
                if not row.get("command"):
                    found = chatlive.detail(call, root)
                    if found.get("command"):
                        row["command"] = _clip(found["command"], COMMAND_CHARS)
        except Exception:  # noqa: BLE001 - one prompt that cannot be matched leaves the others
            continue


def tree(root: Path, task: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """The prompts of the task, newest first, with what the agent did for each; `stats`, the numbers of the whole task; `problems`, what was blocked or failed, newest first. Empty: nothing to show."""
    info = taskinsight.of_task(root, task, None, True)
    surface = str(data.get("surface") or "vscode")
    entries = [item for session in info["sessions"] for item in entries_of(root, surface, session["session_id"], str(data.get("created_at") or ""))]
    entries += decisions(root, data, task, [session["session_id"] for session in info["sessions"]])  # the person's decisions, each in the prompt it came in (F3 AP)
    nodes = nodes_of(info, entries)
    outside, started = calls.read(root, task), []
    if taskinsight.events_allowed(root):  # (1.8.22) the commands, from Copilot's record, asked for here only
        for session in info["sessions"]:
            path = copilot_events.events_path(str(session.get("session_id") or ""))
            record = copilot_events.read(path, 0, True) if path is not None else None
            started += [item for prompt in (record or {}).get("prompts") or [] for item in prompt.get("commands") or []]
    for node, item in zip(nodes, info["prompts"]):
        with_commands(node, started, outside)
        path = None if item.get("until") else copilot_events.events_path(item.get("session_id") or "")
        stopped = copilot_events.cancelled_at(path) if path is not None else None
        settle(node, item, copilot_events.seconds(stopped) if stopped else None)
    with_stream(root, task, nodes)  # (C1) the board's own record of the chats: the reply, the turn, each call's input and output; a command only where Copilot's record gave none
    problems: List[Dict[str, Any]] = []
    for node in nodes:
        for row in node["rows"]:
            if row["kind"] in ("gate", "tool") and problem(row):
                node["blocked" if row["kind"] == "gate" else "failed"] += 1
                if row["kind"] == "tool":  # the pinned block keeps the failed calls; what the gate refused is in `gate` (D2)
                    problems.append(dict(row, prompt=node["n"]))
    gate = gatedecisions.of(nodes)  # before the rows are cut: the counts are the task's, and the tiles say the same numbers
    checked = (gate["counts"]["model"], gate["checked_ms"])
    kept, per = (RUN_ROWS_KEPT, RUN_ROWS_PER_PROMPT) if has_run(data) else (ROWS_KEPT, ROWS_PER_PROMPT)
    left = kept
    for node in reversed(nodes):
        room = min(per, left)
        node["cut"] = max(0, len(node["rows"]) - room)
        node["rows"] = node["rows"][-room:] if room else []
        left -= len(node["rows"])
    totals = info["totals"]
    problems.sort(key=lambda row: copilot_events.seconds(row["at"]) or 0.0, reverse=True)
    return {
        "prompts": nodes[::-1], "gate": {key: gate[key] for key in ("rows", "counts", "cut")}, "problems": problems[:PROBLEMS_KEPT], "problems_cut": max(0, len(problems) - PROBLEMS_KEPT),
        "stats": {
            "prompts": totals["prompts"], "active_s": totals["active_s"], "model_s": totals["model_s"], "tool_s": totals["tool_s"], "subagent_s": totals["subagent_s"], "tool_calls": totals["tool_calls"],
            "turns": sum(item.get("turns", 0) for item in info["prompts"]), "subagents": len(info.get("subagents") or []), "asked": totals["asked"],
            "blocked": sum(node["blocked"] for node in nodes), "failed": sum(node["failed"] for node in nodes),
            "checked": checked[0], "checked_ms": round(checked[1] / checked[0]) if checked[0] else 0,
        },
    }


def file_stamp(path: Any) -> Tuple[int, int]:
    try:
        found = Path(path).stat()
        return found.st_size, found.st_mtime_ns
    except (OSError, TypeError):
        return (0, 0)


def held_tree(root: Path, task: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """`tree`, read again only when the files changed and at most every FRESH_S seconds. Never raises: without it the page shows the plain list."""
    try:
        session, surface = str(data.get("session_id") or ""), str(data.get("surface") or "vscode")
        stamp = (data.get("updated_at"), file_stamp(reading_path(root, surface, session)), file_stamp(copilot_events.events_path(session)))
        key = (str(root), task)
        held = _trees.get(key)
        if held is not None and (held[0] == stamp or time.monotonic() - held[1] < FRESH_S):
            return held[2]
        found = tree(root, task, data)
        if len(_trees) >= TREES_KEPT:
            _trees.clear()
        _trees[key] = (stamp, time.monotonic(), found)
        return found
    except Exception:  # noqa: BLE001 - logs and a record that are not what they should be must not take the page down
        return {}


def of_task(root: Path, data: Dict[str, Any], task: str = "") -> Dict[str, Any]:
    """The Trace of the task's session, since the task began. Empty when there is no session or no log. With `task`, also the `tree`."""
    found = flat(root, data)
    if task:
        found["tree"] = held_tree(root, task, data)
    return found


def flat(root: Path, data: Dict[str, Any]) -> Dict[str, Any]:
    session = str(data.get("session_id") or "")
    if not session:
        return {"entries": [], "cut": 0}
    since = str(data.get("created_at") or "")
    surface = str(data.get("surface") or "vscode")
    rows = [row for row in read_tail(reading_path(root, surface, session), TAIL_BYTES) if str(row.get("at") or "") >= since]
    found = build(rows)
    entries, cut = found["entries"], found["cut"]
    mine = decisions(root, data, str(data.get("task") or ""), [session])  # the person's decisions, in their place by time (F3 AP)
    if mine:
        entries = sorted(entries + mine, key=lambda item: str(item.get("at") or ""))
        over = max(0, len(entries) - SHOWN)
        entries, cut = entries[over:], cut + over
        found = {"entries": entries, "cut": cut}
    names = []
    for agent, name, _at in subagents(root, session, copilot_events.seconds(since) or 0.0, sys.maxsize if has_run(data) else MAX_SUBAGENTS):
        mine = build([row for row in read_tail(reading_path(root, surface, agent), SUB_TAIL) if str(row.get("at") or "") >= since], RUN_ROWS_KEPT if has_run(data) else SHOWN, name)
        entries += mine["entries"]
        cut += mine["cut"]
        if name not in names:
            names.append(name)
    if not names:
        return found
    entries.sort(key=lambda item: str(item.get("at") or ""))  # a stable sort: the same instant keeps the order each part had
    over = max(0, len(entries) - (RUN_ROWS_KEPT if has_run(data) else SHOWN))
    return {"entries": entries[over:], "cut": cut + over, "sources": names}
