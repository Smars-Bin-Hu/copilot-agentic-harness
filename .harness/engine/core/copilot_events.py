"""Copilot's own record of a session: `~/.copilot/session-state/<session id>/events.jsonl`.

The hook log knows when a hook ran. This file knows more: how long the model took for each turn, how long each tool
ran, how long a permission waited, what a subagent used, the usage the session has added up so far, and when Copilot
compacted the context. The task report reads it for time and usage.

The file is Copilot's, not ours: its format is not documented and may change, and a machine may not have it. So this
reader never raises, takes only numbers, times and names (no tool argument, no result), and returns None when it
finds nothing it understands. The caller then falls back to the hook log. The one piece of text it can take is the
start of what the user typed, and only when the caller asks for it (`text_chars`): the page of a task shows it so a
person knows which prompt a row is. It is never given to an agent. The one argument it can take is the command of a
terminal tool, only when the caller asks for it (`commands`, 1.8.22): the Agent actions tab of a task shows it.
"""

from __future__ import annotations

import json
import os
import pickle
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from . import filecache, procenv
from .events import CHECKER_AGENT
from .paths import repo_root, runtime_dir

FILE_NAME = "events.jsonl"
HOME_ENV = "COPILOT_HOME"  # Copilot's own variable for its folder; ~/.copilot when it is not set
MAX_BYTES = 300 * 1024 * 1024
TAIL_BYTES = 1024 * 1024  # `cancelled_at` reads only the end of the file: the board asks for every open task
NANO = 1e9
HOST_DECISION = "host_policy"  # a permission the host answered by itself; anything else waited for a person
COMPACTION_TRIGGERS = ("threshold", "manual")  # `threshold`: the context was nearly full; an older file gives no trigger
COMPACT_TEXT = "/compact"  # the text of the prompt a compaction the person asked for stands as: Copilot writes no message for it (1.6.113)


def asked_compact(start: Dict[str, Any], in_turn: bool) -> bool:
    """Did the person ask for this compaction (`/compact`, in VS Code or from the board)? Copilot writes no `user.message` for it and, in the files seen, no trigger;
    one it makes itself because the context is nearly full is `threshold`, or (an older file) comes inside a turn of the agent. `in_turn`: from a message of the main
    agent's to the end of its turn (a compaction just after a message, before the first turn, is Copilot's too)."""
    trigger = start.get("trigger")
    return trigger == "manual" or (trigger != "threshold" and not in_turn)


def home() -> Path:
    custom = (procenv.getenv(HOME_ENV) or "").strip()
    return Path(custom) if custom else procenv.home() / ".copilot"


def cli_home() -> Path:
    """1.10: Copilot's home for the board's CLI way (`core.acpbridge.home_of`), in this repository's runtime folder. A computer that never used that way has no such folder."""
    return runtime_dir(repo_root()) / "copilot-cli"


def events_path(session_id: str, hint: str = "") -> Optional[Path]:
    """The events file of a session. `hint`: the transcript path a hook was given, when the log kept one. In a board drawing (`filecache.one_pass`) it is looked for once per session and hint (1.9.x)."""
    return filecache.in_pass(f"events_path\0{home()}\0{session_id}\0{hint}", lambda: _events_path(session_id, hint))


def _events_path(session_id: str, hint: str = "") -> Optional[Path]:
    candidates = [Path(hint)] if hint else []
    if session_id and "/" not in session_id and "\\" not in session_id and ".." not in session_id:
        candidates.append(home() / "session-state" / session_id / FILE_NAME)
        candidates.append(cli_home() / "session-state" / session_id / FILE_NAME)  # 1.10: a chat of the CLI way has its record in the board's own Copilot home
    for path in candidates:
        try:
            if path.is_file() and path.stat().st_size <= MAX_BYTES:
                return path
        except OSError:
            continue
    return None


def seconds(stamp: Any) -> Optional[float]:
    """An ISO time (`...Z` or with an offset) as seconds since 1970, or None."""
    if not isinstance(stamp, str) or len(stamp) < 19:
        return None
    text = stamp.strip()
    zone = timezone.utc
    if text.endswith("Z"):
        text = text[:-1]
    elif len(text) > 6 and text[-6] in "+-" and text[-3] == ":":
        try:
            return datetime.fromisoformat(text).timestamp()
        except ValueError:
            return None
    head, _dot, fraction = text.partition(".")
    try:
        moment = datetime.strptime(head, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=zone)
    except ValueError:
        return None
    try:
        extra = float("0." + fraction) if fraction else 0.0
    except ValueError:
        extra = 0.0
    return moment.timestamp() + extra


COMMAND_CHARS = 4000  # a terminal command kept for the Agent actions tab (1.8.22): the harness's own log keeps none of a call that went through


def command_of(arguments: Any) -> str:
    """The command a terminal tool was given, or "" for any other tool."""
    found = arguments.get("command") if isinstance(arguments, dict) else None
    return found[:COMMAND_CHARS] if isinstance(found, str) else ""


def new_prompt(at: float) -> Dict[str, Any]:
    return {
        "at": at, "end": at, "turns": 0, "model_s": 0.0, "turn_s": 0.0, "approval_s": 0.0, "hook_s": 0.0, "subagent_s": 0.0,
        "tools": [], "subagents": [], "skills": [], "models": [], "calls": [], "aiu": None, "premium_requests": None, "context_tokens": None,
        "input_tokens": None, "output_tokens": None, "queued": False, "text": "", "compactions": [], "cache_calls": [], "thinks": [],
        "spends": [], "docs": [], "commands": [], "usage": [], "sub_tools": [], "checks": [], "hook_calls": 0, "running": 0,  # usage (report rebuild): every model call and compaction of this prompt, as `usage_call` makes them. commands: the terminal command of each call as it started, only when asked (1.8.22, the Agent actions tab). When the usage came (`at`, aiu, premium, input, output) and when REQ.md or PLAN.md of a task was written: a report splits a prompt by stage with them
    }


# A task's two documents whose writes mark a stage (1.6.109): the agent starts the plan, or changes the requirement again. Only the moment, the file and the folder it is in
# (the task) are kept; nothing else of the call.
TASK_DOCS = {"req.md": "req", "plan.md": "plan"}
WRITE_WORDS = ("create", "edit", "write", "replace", "patch", "insert")
PATH_KEYS = ("path", "filePath", "file_path")
PATCH_HEADER = re.compile(r"^\*\*\* (?:Add File|Update File):\s*(.+?)\s*$", re.MULTILINE)


HUMAN_TOOLS = ("ask_user", "askuserquestion")  # tools that only wait for the person's answer (the same list as `modules/task/handler.py` ASK_TOOLS)
_APPROVAL_WAIT = re.compile(r"(?:^|[\s/\\;&|])wait(?:\.cmd)?\s+(?:--approval\b|\S+\s+--approval\b)")


def waits_for_person(name: str, arguments: Any) -> bool:
    """Is this tool call only the agent waiting for a person (1.7.38, C12 TB-04)? A question to the person (`ask_user`), or `harness wait --approval <code>` in a terminal: no work runs in either, so the
    time is the person's, not the tool's. It was counted as tool time, and the report of a task that waited nine minutes said the tools ran for nine minutes."""
    if name.lower() in HUMAN_TOOLS:
        return True
    command = arguments.get("command") if isinstance(arguments, dict) else None
    return isinstance(command, str) and bool(_APPROVAL_WAIT.search(command))


def task_docs(name: str, arguments: Any) -> List[Dict[str, str]]:
    """The REQ.md and PLAN.md a write call names: `[{doc, task}]`, the task being the folder the file is in. A call that only reads names none."""
    if not isinstance(arguments, dict) or not any(word in name.lower() for word in WRITE_WORDS) or arguments.get("command") == "view":
        return []
    paths: List[str] = []
    def collect(value: Any, depth: int = 0) -> None:
        if depth > 4:
            return
        items = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
        for key, item in items:
            if isinstance(item, str):
                if key in PATH_KEYS:
                    paths.append(item)
                elif "*** " in item:
                    paths.extend(PATCH_HEADER.findall(item))
            else:
                collect(item, depth + 1)
    collect(arguments)
    found = []
    for path in paths:
        parts = path.replace("\\", "/").rstrip("/").split("/")
        doc = TASK_DOCS.get(parts[-1].lower())
        if doc and len(parts) > 1 and {"doc": doc, "task": parts[-2]} not in found:
            found.append({"doc": doc, "task": parts[-2]})
    return found


def number(value: Any) -> Optional[float]:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def whole_number(value: Any) -> Optional[int]:
    found = number(value)
    return int(found) if found is not None else None


# CREDITS (1.7.41): how the credits (AIU) of a session are given to its prompts. The one rule: the task report, Live, Rounds and the Agent Performance Review all use it.
#   1. Each model call's own credits (`session.usage_record` `copilotUsage.totalNanoAiu`, a subagent's too) go to the prompt that was running when the call was recorded.
#   2. What a checkpoint (`session.usage_checkpoint` `totalNanoAiu`, the session's running total) counts on top of the calls so far goes to the prompt running when the
#      checkpoint came: the summing-up of a compaction, or everything in an older record that has no `usage_record`.
# The prompts then add up to the session's total. Only a checkpoint was used before: it often comes after the next prompt has begun, and a whole prompt's credits went
# to the next one (seen on real records: 49.9 AIU shown as 0, and the next prompt shown with 90.3).
REST_AIU = 0.001  # a checkpoint above the calls by less than this is rounding, not a rest


def call_nano(data: Dict[str, Any]) -> Optional[float]:
    """The nano AIU of one `session.usage_record`, or None when it gives none."""
    spent = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    used = spent.get("copilotUsage") if isinstance(spent.get("copilotUsage"), dict) else {}
    return number(used.get("totalNanoAiu"))


class Credits:
    """Rule 1 and 2 of CREDITS for a reader that walks the rows itself: `row` gives the credits a row adds to the prompt running then (None: none), and `kind` of it."""

    def __init__(self) -> None:
        self.counted = 0.0

    def row(self, kind: str, data: Dict[str, Any]) -> Optional[Tuple[float, str]]:
        if kind == "session.usage_record":
            nano = call_nano(data)
            if nano is None:
                return None
            self.counted += nano / NANO
            return nano / NANO, "call"
        if kind == "session.usage_checkpoint":
            total = number(data.get("totalNanoAiu"))
            if total is None:
                return None
            rest = total / NANO - self.counted
            self.counted = max(self.counted, total / NANO)
            return (rest, "rest") if rest > REST_AIU else None
        return None


def compaction(start: Dict[str, Any], done: Dict[str, Any], at: float) -> Dict[str, Any]:
    """One time Copilot summed up the conversation to make room. Numbers only: `summaryContent` is never taken."""
    before = whole_number(start.get("currentTokens"))
    trigger = start.get("trigger")
    used = done.get("compactionTokensUsed") if isinstance(done.get("compactionTokensUsed"), dict) else {}
    spent = number((used.get("copilotUsage") or {}).get("totalNanoAiu")) if isinstance(used.get("copilotUsage"), dict) else None
    return {
        "at": at, "trigger": trigger if trigger in COMPACTION_TRIGGERS else "", "ok": done.get("success") is not False,
        "before": before if before is not None else whole_number(done.get("preCompactionTokens")),
        "after": whole_number(done.get("postCompactionTokens")), "limit": whole_number(start.get("tokenLimit")),
        "messages_removed": whole_number(done.get("messagesRemoved")),
        "aiu": spent / NANO if spent is not None else None,  # what the summing up itself cost, as Copilot counted it (`compactionTokensUsed`); None: the record does not say
    }


def context_tokens(data: Dict[str, Any]) -> Optional[int]:
    """The largest prompt a model was sent at this checkpoint: how full the context is."""
    best: Optional[int] = None
    for item in data.get("promptCacheBreakState") or []:
        models = item.get("models") if isinstance(item, dict) else None
        for model in (models or {}).values() if isinstance(models, dict) else []:
            tokens = number(model.get("prompt_tokens")) if isinstance(model, dict) else None
            if tokens is not None and (best is None or tokens > best):
                best = int(tokens)
    return best


# ONE READING OF THE RECORD (report rebuild): `read` keeps one full record per model call (`usage_call`), a subagent's and Copilot's own small calls too, and a compaction's own cost as a call of its own
# (`pseudo_call`). The task report and the Agent Performance Review take their calls from it and do not read `session.usage_record` again. The Credits of a call by cause:
#   the bill (`copilotUsage.tokenDetails`) is laid out in the order of the prompt: cache_read, cache_write, input. The first `old` tokens are what the call before of the same agent already
#   sent (`old` = min(its inputTokens, this one's inputTokens)); of those, what was billed as a cache read is `read`; the rest is `expired` when this call came after the other's `cacheExpiresAt`,
#   else `warm` (rewritten while the cache was still alive). What lies beyond `old` is `new`. The output is `output`. The first call of an agent, the first one after a model change and the
#   first one after a compaction have `old` = 0 (all new). A compaction's own cost is `compaction`. The five of a call add up to its Credits (`totalNanoAiu`).
CAUSES = ("read", "expired", "warm", "new", "output")
REWRITE_MIN = 2000  # a call in a warm cache that read this many tokens less than the call before had sent: the cache was alive and still the old content was written again
CHECKER = "checker"  # `who` of a call of the harness's own checker (`modules/gate/checker.py`): Copilot records it as a subagent of the chat, and no page counts it as one
SMALL = "small"  # `who` of a call that is not the main agent's own conversation (a title for the chat, a summary Copilot asks for itself)


def is_checker(kind: str, data: Dict[str, Any]) -> bool:
    """Does this row of the record say that its `agentId` is the harness's own checker? It comes right after `subagent.started`, before any model call of it."""
    return kind == "subagent.selected" and data.get("agentName") == CHECKER_AGENT


def bill_of(spent: Dict[str, Any]) -> Dict[str, Tuple[float, float]]:
    """How one model call was billed (`copilotUsage.tokenDetails`): token type -> (tokens, nano AIU per token). A type seen twice is added. `{}` when the record gives no prices."""
    used = spent.get("copilotUsage") if isinstance(spent.get("copilotUsage"), dict) else {}
    paid: Dict[str, List[float]] = {}
    for item in used.get("tokenDetails") or []:
        if not isinstance(item, dict):
            continue
        count, cost, batch = number(item.get("tokenCount")), number(item.get("costPerBatch")), number(item.get("batchSize"))
        if count is not None and cost is not None and batch:
            kind = str(item.get("tokenType") or "")
            found = paid.setdefault(kind, [0.0, 0.0, cost / batch])  # tokens, nano AIU, the price of one token (kept when the count is 0: a price is still a price)
            found[0] += count
            found[1] += count * cost / batch
            found[2] = cost / batch
    return {kind: (tokens, money / tokens if tokens else price) for kind, (tokens, money, price) in paid.items()}


def cause_of(bill: Dict[str, Tuple[float, float]], aiu: Optional[float], inp: int, old: int, state: str) -> Optional[Dict[str, float]]:
    """The Credits of one call by cause (see CAUSES above). None when the call has no price. A priced call that has no bill (`tokenDetails`) cannot be cut: all of it is `new`."""
    if aiu is None:
        return None
    found = {name: 0.0 for name in CAUSES}
    if not bill:
        found["new"] = aiu
        return found
    at = 0.0
    for kind in ("cache_read", "cache_write", "input"):
        tokens, price = bill.get(kind, (0.0, 0.0))
        old_part = max(0.0, min(float(old), at + tokens) - at)
        found["read" if kind == "cache_read" else ("expired" if state == "expired" else "warm")] += old_part * price / NANO
        found["new"] += (tokens - old_part) * price / NANO
        at += tokens
    found["output"] += bill.get("output", (0.0, 0.0))[0] * bill.get("output", (0.0, 0.0))[1] / NANO
    for kind, (tokens, price) in bill.items():
        if kind not in ("cache_read", "cache_write", "input", "output"):
            found["new"] += tokens * price / NANO  # a kind of token this code does not know: it is part of what the call paid, and it was not sent before
    paid = sum(found.values())
    if paid > 0 and abs(paid - aiu) > 1e-12:
        found = {name: value * aiu / paid for name, value in found.items()}  # Copilot's own total is the one number: the bill's parts are scaled to it
    return found


def pseudo_call(source: str, at: float, agent: str, model: str, aiu: float) -> Dict[str, Any]:
    """What a compaction cost (`compactionTokensUsed`), or what a checkpoint counts that no call and no compaction explains: a call of its own, `who` = compaction."""
    return {"src": source, "at": at, "agent": agent, "who": "compaction", "model": model, "effort": "", "reasoning": None, "input": None, "output": None, "read": None, "write": None, "seconds": 0.0,
            "aiu": aiu, "priced": True, "bill": {}, "expires": None, "state": "", "gap_s": None, "old": 0, "prev_input": None, "warm_rewrite": False, "tools_n": None, "tools_tokens": None,
            "cause": dict({name: 0.0 for name in CAUSES}, compaction=aiu)}


MAIN_CALL = "conversation-agent"  # the `interactionType` of a model call of the main agent; Copilot's own small calls (a title for the chat, say) have another one


def model_call(spent: Dict[str, Any], at: float) -> Optional[Dict[str, Any]]:
    """One model call of the main agent as the record says it (1.7.38, F3 M): `{at, model, effort, reasoning}`: the model, the thinking effort it was asked for (empty when the record gives none) and the reasoning tokens
    it spent (None when none are given). None for a call that is not the main agent's (`interactionType` is another one: a title, a summary Copilot asks for by itself) and for one with no model named. A missing value is left empty, never guessed."""
    kind = spent.get("interactionType")
    if kind not in (None, "", MAIN_CALL):
        return None
    model = spent.get("model")
    if not isinstance(model, str) or not model.strip():
        return None
    effort = spent.get("reasoningEffort")
    return {"at": at, "model": model.strip(), "effort": effort.strip() if isinstance(effort, str) else "", "reasoning": whole_number(spent.get("reasoningTokens"))}


class UsageTracker:
    """The call before, by agent: what `usage_call` needs to know to say what the next call re-sent. The first call of an agent, the first one after a model change and the first one after
    a compaction know nothing before them (`old` = 0)."""

    def __init__(self) -> None:
        self.before: Dict[str, Dict[str, Any]] = {}
        self.squeezed: set = set()  # agents whose context a compaction rewrote and that have not called since

    def call(self, row_kind: str, data: Dict[str, Any], at: float, agent: str) -> Dict[str, Any]:
        """The full record of one `session.usage_record`: `{src, at, agent, who, model, effort, reasoning, input, output, read, write, seconds, aiu, priced, bill, expires, state, gap_s, old, prev_input,
        warm_rewrite, tools_n, tools_tokens, cause}`. `aiu` and `cause` are None when the call has no price (never 0)."""
        spent = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        nano = call_nano(data)
        aiu = nano / NANO if nano is not None else None
        kind = spent.get("interactionType")
        who = "sub" if agent else "main" if kind in (None, "", MAIN_CALL) else SMALL
        key = agent or ("" if who == "main" else "\0small")
        model = str(spent.get("model") or "").strip()
        sent, read_tokens, written = whole_number(spent.get("inputTokens")), whole_number(spent.get("cacheReadTokens")), whole_number(spent.get("cacheWriteTokens"))
        before = self.before.get(key)
        same = before is not None and before["model"] == model
        old = min(before["input"], sent or 0) if same and before is not None else 0
        expires = seconds(spent.get("cacheExpiresAt"))
        state = ("first" if key not in self.squeezed else "compacted") if not same or before is None else "expired" if before["expires"] is not None and at > before["expires"] else "warm"
        self.squeezed.discard(key)
        bill = bill_of(spent)
        effort = spent.get("reasoningEffort")
        found = {
            "src": row_kind, "at": at, "agent": agent, "who": who, "model": model, "effort": effort.strip() if isinstance(effort, str) else "", "reasoning": whole_number(spent.get("reasoningTokens")),
            "input": sent, "output": whole_number(spent.get("outputTokens")), "read": read_tokens, "write": written, "seconds": (number(spent.get("duration")) or 0.0) / 1000,
            "aiu": aiu, "priced": aiu is not None, "bill": bill, "expires": expires, "state": state,
            "gap_s": round(at - before["at"], 3) if same and before is not None else None, "old": old, "prev_input": before["input"] if same and before is not None else None,
            "tools_n": whole_number(spent.get("availableToolCount")), "tools_tokens": whole_number(spent.get("toolTokenCount")),
            "cause": cause_of(bill, aiu, sent or 0, old, state),
        }
        found["rewritten"] = max(0, old - (read_tokens or 0)) if state in ("expired", "warm") else 0  # tokens sent before that were billed again (written, not read from the cache): the part `expired` / `warm` of the cause is their price
        found["warm_rewrite"] = bool(who != SMALL and state == "warm" and before is not None and read_tokens is not None and before["input"] - read_tokens > REWRITE_MIN)
        if sent is not None:
            self.before[key] = {"input": sent, "model": model, "expires": expires, "at": at}
        return found

    def compacted(self, agent: str) -> None:
        """A compaction rewrote the agent's context: the next call has nothing before it."""
        self.before.pop(agent, None)
        self.squeezed.add(agent)


CALL_STATES = ("first", "compacted", "warm", "expired")  # the one word for a call's cache, from `UsageTracker.call`: report and evidence both read it


def cache_call(spent: Dict[str, Any], at: float, before: Optional[Dict[str, Any]], state: str) -> Optional[Dict[str, Any]]:
    """The cache numbers of one model call, or None when Copilot gave none (a missing number is not 0%).

    `state` is the call's, as `UsageTracker.call` says it (one place): `first` (the first call of this agent's context, or the first one on another model), `compacted` (the first call after a
    compaction: its history was replaced by the summary, so all of it counts as new), `expired` (the call before had its cache run out when this one came) or `warm`. The time a cache lives
    is read from the record, not assumed: it is not the same for every model."""
    sent, read_tokens, written = number(spent.get("inputTokens")), number(spent.get("cacheReadTokens")), number(spent.get("cacheWriteTokens"))
    if not sent or read_tokens is None or written is None:
        return None
    return {
        "at": at, "model": str(spent.get("model") or ""), "input": int(sent), "read": int(read_tokens), "write": int(written),
        "expires": seconds(spent.get("cacheExpiresAt")), "state": state, "gap_s": round(at - before["at"], 1) if before is not None else None,
    }


def start_of(content: Any, limit: int) -> str:
    """The first characters of what the user typed, on one line."""
    if limit <= 0 or not isinstance(content, str):
        return ""
    text = " ".join(content.split())
    return text[:limit] + ("…" if len(text) > limit else "")


KEPT = 64  # how many records `read` keeps
_kept: Dict[Tuple[str, int, bool], Tuple[Tuple[int, int], bytes]] = {}  # (file, text_chars, commands) -> (mtime and size, the record, pickled)
_kept_lock = threading.Lock()


def read(path: Path, text_chars: int = 0, commands: bool = False) -> Optional[Dict[str, Any]]:
    """What the main agent of the session did, one entry per user message. None when the file gives nothing.

    A subagent's own turns and tools are left out (its rows carry an `agentId`): the call that started it is one tool
    of the main agent, and `subagents` holds what Copilot says it used.

    The board reads the record of every open task every few seconds, and a long session's file has megabytes (1.6.109):
    a file whose time and size did not change gives the record read before. Each caller gets its own copy, to change as it likes.
    """
    try:
        info = path.stat()
    except OSError:
        return None
    key, stamp = (str(path), text_chars, commands), (info.st_mtime_ns, info.st_size)
    with _kept_lock:
        kept = _kept.get(key)
    if kept and kept[0] == stamp:
        return pickle.loads(kept[1])
    record = _read(path, text_chars, commands)
    with _kept_lock:
        _kept.pop(key, None)
        _kept[key] = (stamp, pickle.dumps(record, pickle.HIGHEST_PROTOCOL))
        while len(_kept) > KEPT:
            _kept.pop(next(iter(_kept)))
    return record


def _read(path: Path, text_chars: int, commands: bool = False) -> Optional[Dict[str, Any]]:
    prompts: List[Dict[str, Any]] = []
    current: Optional[Dict[str, Any]] = None
    turn_started: Optional[float] = None
    message_at: Optional[float] = None
    asked_in_turn = 0.0  # a permission that waited for a person before the model's message came: not the model's time
    tools: Dict[str, Dict[str, Any]] = {}
    permissions: Dict[str, float] = {}
    hooks: Dict[str, Tuple[float, str]] = {}  # hook invocation -> (when it started, its type)
    hook_list: List[Tuple[float, float, str]] = []  # every hook of the file, the main agent's and the subagents' (start, end, type)
    sub_open: Dict[str, Tuple[str, str, float]] = {}  # a subagent's tool call that started: toolCallId -> (agentId, name, when)
    compacting: Dict[str, Any] = {}  # the start of a compaction; its numbers go with the complete event
    usage = {"premium": 0.0}
    credits = Credits()
    last_call: Dict[str, Dict[str, Any]] = {}  # the latest call of the main agent, by model: its cache is what the next call reads
    model = ""
    version = ""
    sub_nano: Dict[str, float] = {}  # 1.9.8: each subagent's own credits, by its `agentId`
    tracker = UsageTracker()
    checkers: Set[str] = set()  # the `agentId`s of the harness's own checks
    usage_calls: List[Dict[str, Any]] = []  # every model call of the file in order (a subagent's and Copilot's small ones too), and each compaction's own cost
    agents: Dict[str, Dict[str, Any]] = {}  # `agentId` -> {id, name, at, by}: the subagents the file names
    sub_call: Dict[str, str] = {}  # `agentId` -> the tool call of the main chat that started it (`subagent.started`)
    try:
        handle = path.open(encoding="utf-8", errors="replace")
    except OSError:
        return None
    with handle:
        for line in handle:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict) or not isinstance(row.get("data"), dict):
                continue
            kind, data, at = row.get("type", ""), row["data"], seconds(row.get("timestamp"))
            if at is None:
                continue
            agent = row.get("agentId")
            if agent and isinstance(agent, str):
                if agent not in agents:
                    agents[agent] = {"id": agent, "name": "subagent", "at": at, "by": ""}
                if kind == "subagent.started" and isinstance(data.get("toolCallId"), str):
                    sub_call[agent] = data["toolCallId"]
                    agents[agent].update(name=str(data.get("agentDisplayName") or data.get("agentName") or "subagent"), at=at, by=data["toolCallId"])
                elif is_checker(kind, data):
                    checkers.add(agent)
                elif kind == "session.usage_record":
                    nano = call_nano(data)
                    if nano is not None:
                        sub_nano[agent] = sub_nano.get(agent, 0.0) + nano
            if kind == "session.start":
                model = str(data.get("selectedModel") or "")
                version = str(data.get("copilotVersion") or "")
                continue
            if kind == "subagent.completed" and current is not None:
                spent = (number(data.get("durationMs")) or 0.0) / 1000
                if agent in checkers:
                    current["checks"].append({"id": agent, "seconds": spent, "tokens": number(data.get("totalTokens"))})
                    continue
                current["subagent_s"] += spent
                current["subagents"].append({
                    "agent": str(data.get("agentName") or ""), "model": str(data.get("model") or ""), "at": at - spent, "seconds": spent,
                    "tokens": number(data.get("totalTokens")), "tool_calls": number(data.get("totalToolCalls")), "id": agent if isinstance(agent, str) else "",
                })
                continue
            added = credits.row(kind, data)  # every model call's credits, a subagent's too, and a checkpoint's rest (CREDITS)
            made_call: Optional[Dict[str, Any]] = None
            if kind == "session.usage_record":
                made_call = tracker.call(kind, data, at, agent if isinstance(agent, str) else "")
                if agent in checkers:
                    made_call["who"] = CHECKER
            elif added is not None and added[1] == "rest":
                made_call = pseudo_call(kind, at, "", "", added[0])
            elif kind == "session.compaction_complete":
                used = data.get("compactionTokensUsed") if isinstance(data.get("compactionTokensUsed"), dict) else {}
                cost = call_nano({"usage": used})
                if cost is not None:  # a compaction's own cost is a call of its own, counted when it is done (the checkpoint after it then has nothing left over)
                    credits.counted += cost / NANO
                    made_call = pseudo_call(kind, at, agent if isinstance(agent, str) else "", str(used.get("model") or ""), cost / NANO)
                    added = (cost / NANO, "compaction")
                tracker.compacted(agent if isinstance(agent, str) else "")
            if made_call is not None:
                usage_calls.append(made_call)
            if made_call is not None and current is not None:
                current["usage"].append(made_call)
            if added is not None and current is not None:
                current["aiu"] = (current["aiu"] or 0.0) + added[0]
                current["spends"].append({"at": at, "aiu": added[0], **({"rest": True} if added[1] == "rest" else {})})
            if kind == "hook.start":  # every hook counts, whoever's it is (report rebuild, D7)
                hooks[str(data.get("hookInvocationId"))] = (at, str(data.get("hookType") or ""))
            elif kind == "hook.end":
                began = hooks.pop(str(data.get("hookInvocationId")), None)
                if began is not None:
                    hook_list.append((began[0], max(at, began[0]), began[1]))
            if isinstance(agent, str) and agent:  # a subagent's tool calls: its prompt's report counts them (failed, refused, held), the rest of its work is not in the prompts
                if kind == "tool.execution_start":
                    sub_open[str(data.get("toolCallId"))] = (agent, str(data.get("toolName") or ""), at)
                elif kind == "tool.execution_complete":
                    began_call = sub_open.pop(str(data.get("toolCallId")), None)
                    if began_call is not None and current is not None:
                        current["sub_tools"].append({"agent": began_call[0], "name": began_call[1], "at": began_call[2], "seconds": max(0.0, at - began_call[2]), "ok": data.get("success") is not False})
            if row.get("agentId"):
                continue  # a subagent's own work
            if kind == "user.message":
                current = new_prompt(at)
                current["queued"] = data.get("delivery") == "queued"
                current["text"] = start_of(data.get("content"), text_chars)
                prompts.append(current)
                turn_started = message_at = None
                asked_in_turn = 0.0
                continue
            if kind == "session.compaction_start" and asked_compact(data, turn_started is not None or (current is not None and not current.get("compact") and current["turns"] == 0)):
                current = new_prompt(at)  # a prompt of its own, with the credits that come after it (1.6.113): before, it went into the prompt before it, with no time
                current["text"], current["compact"] = COMPACT_TEXT, True
                prompts.append(current)
                turn_started = message_at = None
                asked_in_turn = 0.0
            if current is None:
                continue
            if kind.startswith(("assistant.", "tool.")):
                current["end"] = max(current["end"], at)  # the hook of the next prompt runs before its message: not this prompt's time
            if kind == "assistant.turn_start":
                turn_started, message_at, asked_in_turn = at, None, 0.0
                current["turns"] += 1
            elif kind == "assistant.message":
                if turn_started is not None and message_at is None:
                    spent = max(0.0, at - turn_started - asked_in_turn)
                    current["model_s"] += spent
                    current["thinks"].append({"at": turn_started, "seconds": spent})
                message_at = at
                name = str(data.get("model") or model)
                if name and name not in current["models"]:
                    current["models"].append(name)
            elif kind == "assistant.turn_end":
                if turn_started is not None:
                    current["turn_s"] += max(0.0, at - turn_started)
                turn_started = message_at = None
            elif kind == "tool.execution_start":
                tools[str(data.get("toolCallId"))] = {"name": str(data.get("toolName") or ""), "at": at, "asked": 0.0, "owner": current, "person": waits_for_person(str(data.get("toolName") or ""), data.get("arguments"))}
                current["running"] += 1  # started and no result yet: a call with no end in the record (`running_calls`)
                current["docs"].extend(dict(found, at=at) for found in task_docs(str(data.get("toolName") or ""), data.get("arguments")))
                said = command_of(data.get("arguments")) if commands else ""
                if said:
                    current["commands"].append({"at": at, "name": str(data.get("toolName") or ""), "command": said})
            elif kind == "tool.execution_complete":
                started = tools.pop(str(data.get("toolCallId")), None)
                if started is not None:
                    started["owner"]["running"] -= 1
                    metrics = ((data.get("toolTelemetry") or {}).get("metrics") or {}) if isinstance(data.get("toolTelemetry"), dict) else {}
                    ran = max(0.0, at - started["at"] - started["asked"])
                    if started.get("person"):  # the agent waited for a person in this call: that is waiting for the person, as a permission is (1.7.38, C12 TB-04)
                        current["approval_s"] += ran
                        ran = 0.0
                    current["tools"].append({
                        "name": started["name"], "seconds": ran, "ok": data.get("success") is not False,
                        "result_tokens": number(metrics.get("result_token_count")) if isinstance(metrics, dict) else None,
                        "at": started["at"], "error": str((data.get("error") or {}).get("message") or "") if isinstance(data.get("error"), dict) else "",
                    })
            elif kind == "permission.requested":
                permissions[str(data.get("requestId"))] = at
            elif kind == "permission.completed":
                asked = permissions.pop(str(data.get("requestId")), None)
                if asked is not None and data.get("decisionSource") != HOST_DECISION:
                    waited = max(0.0, at - asked)
                    current["approval_s"] += waited
                    call = tools.get(str(data.get("toolCallId")))
                    if call is not None:
                        call["asked"] += waited  # the tool was not running while the person decided
                    elif turn_started is not None and message_at is None:
                        asked_in_turn += waited
            elif kind == "skill.invoked":
                current["skills"].append(str(data.get("name") or ""))
            elif kind == "session.compaction_start":
                compacting = data
            elif kind == "session.compaction_complete":
                current["compactions"].append(compaction(compacting, data, at))
                compacting = {}
                if current.get("compact"):  # its own prompt: the time of the model call that summed up the chat
                    current["end"] = at
                    current["model_s"] = current["turn_s"] = max(0.0, at - current["at"])
            elif kind == "session.usage_record":
                spent = data.get("usage") if isinstance(data.get("usage"), dict) else {}
                mark: Dict[str, Any] = {"at": at}
                for key, name in (("input_tokens", "inputTokens"), ("output_tokens", "outputTokens")):
                    value = number(spent.get(name))
                    if value is not None:
                        current[key] = (current[key] or 0) + int(value)  # one model call of the main agent
                        mark[key] = int(value)
                if len(mark) > 1:
                    current["spends"].append(mark)
                made = model_call(spent, at)
                if made is not None:
                    current["calls"].append(made)
                call = cache_call(spent, at, last_call.get(str(spent.get("model") or "")), made_call["state"] if made_call is not None else "warm")
                if call is not None:
                    if made_call is not None:  # what the call cost and why (the one reading of the record)
                        call.update(aiu=made_call["aiu"], cause=made_call["cause"], warm_rewrite=made_call["warm_rewrite"], rewritten=made_call["rewritten"], agent=made_call["agent"], who=made_call["who"])
                    current["cache_calls"].append(call)
                    last_call[call["model"]] = call
            elif kind == "session.usage_checkpoint":
                total_premium = number(data.get("totalPremiumRequests"))  # the credits of a checkpoint are counted above (CREDITS)
                mark = {"at": at}
                if total_premium is not None:
                    mark["premium_requests"] = max(0.0, total_premium - usage["premium"])
                    current["premium_requests"] = (current["premium_requests"] or 0.0) + mark["premium_requests"]
                    usage["premium"] = total_premium
                if len(mark) > 1:
                    current["spends"].append(mark)
                tokens = context_tokens(data)
                if tokens is not None:
                    current["context_tokens"] = tokens
    if not prompts:
        return None
    give_hooks(prompts, hook_list)
    sub_credits = {sub_call[agent]: nano / NANO for agent, nano in sub_nano.items() if agent in sub_call}
    return {"path": str(path), "model": model, "copilot_version": version, "prompts": prompts, "sub_credits": sub_credits, "usage_calls": usage_calls, "agents": agents}


def give_hooks(prompts: List[Dict[str, Any]], hook_list: List[Tuple[float, float, str]]) -> None:
    """Put the time and the number of every hook (start to end, a subagent's too) on a prompt. A hook goes to the prompt that began last before it started; but the hook that runs when a message is
    sent (`userPromptSubmitted`) starts before the message is in the record, and goes to the prompt that follows it, and any hook before the first prompt goes to the first. It is an "of which" figure:
    no time split has it taken out, and a hook inside a turn is in the tool or model time as well."""
    starts = [prompt["at"] for prompt in prompts]
    for began, ended, kind in hook_list:
        later = [index for index, at in enumerate(starts) if at >= began]
        before = [index for index, at in enumerate(starts) if at <= began]
        if kind.lower() == "userpromptsubmitted" and later:
            index = later[0]
        elif before:
            index = before[-1]
        else:
            index = 0
        prompts[index]["hook_s"] += ended - began
        prompts[index]["hook_calls"] += 1


def sub_credits(session_ids: Any) -> Dict[str, float]:
    """1.9.8: what each subagent of these Copilot sessions spent, in credits, by the tool call of the main chat that started it (`subagent.started` `toolCallId`; its own rows carry
    its `agentId`). A subagent whose rows give no credits is not listed. Read through `read`'s cache; never raises."""
    found: Dict[str, float] = {}
    for session in session_ids or ():
        try:
            path = events_path(str(session))
            record = read(path, 0) if path is not None else None
        except Exception:
            record = None
        found.update((record or {}).get("sub_credits") or {})
    return found


def cancelled_at(path: Path) -> Optional[str]:
    """When the person cancelled the newest prompt of the session (an `abort` with no new turn after it), or None.

    A cancel fires no Stop hook, so the board's mark is never set: this is how the board still knows the person is next.
    """
    try:
        with path.open("rb") as handle:
            size = handle.seek(0, os.SEEK_END)
            handle.seek(max(0, size - TAIL_BYTES))
            lines = handle.read().decode("utf-8", errors="replace").splitlines()[1 if size > TAIL_BYTES else 0:]
    except OSError:
        return None
    found: Optional[str] = None
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict) or row.get("agentId"):
            continue
        kind = row.get("type")
        if kind in ("user.message", "assistant.turn_start"):
            found = None
        elif kind == "abort" and seconds(row.get("timestamp")) is not None:
            found = str(row["timestamp"])
    return found
