#!/usr/bin/env python3
"""The only judgment of a hook call. One process per hook event (`main`), or the board's judging service for a hook process that asked it (`answer`, called by `modules/task/hookserve.py`).

  stdin  -> adapter (raw payload -> HookEvent)
         -> session state (locked) -> core subagent tracking
         -> modules from registry.json that subscribe to the event
         -> merge (deny > ask > allow; contexts joined; one block blocks)
  stdout <- adapter (Decision -> runtime output JSON)
  log    -> observe module: one line per call in the log of the session

A guardrail that cannot decide does not let the call through (1.7.38, C13 FR 16 to 18). When the engine cannot be imported (a syntax error, a conflict marker), when a module of the guardrails raises on a
PreToolUse call, when the session state or the registry cannot be read, or when a guardrail file is not what the person accepted (`integrity.py`), this file answers with the standard library only and without
any of the engine: every terminal command and every tool that may change a file is refused, with one line that says what is wrong and that the user repairs it; reads, the tool that asks the user and a subagent
stay. Every other event prints valid output and stops nothing. Only a failure of what is only shown or written down (the log, the record of a call) leaves the decision as it was.
Everything the emergency answer needs is in this file: do not move it into a module that the engine imports.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

try:  # nothing of the engine may stop this file from answering: a failure here is `ENGINE_FAULT`, and `main` answers with `emergency`
    import copy
    import importlib

    import adapters
    from core import approvedrun
    from core import breaker
    from core import callrecord
    from core import kbreads
    from core import once
    from core import registry as registry_module
    from core import state as state_module
    from core.context import Context
    from core.events import Decision, HookEvent, merge
    from core.failopen import call_safely
    from core.logs import log_error
    from core.paths import repo_root
    ENGINE_FAULT: Optional[BaseException] = None
except BaseException as _error:  # noqa: BLE001 - including SystemExit and KeyboardInterrupt from a file that was changed
    ENGINE_FAULT = _error


MARKS = threading.local()  # (1.8.59) what `process` measured in this thread for the record of the call (`lock_wait`, `lock_hold`): a measure only, read by `answer` even when the judgment failed


def mark(key: str, started: float) -> None:
    """Keep the milliseconds since `started` (a `time.monotonic()`) under `key` in this thread. Never raises: a measure that fails is a key that is missing."""
    try:
        if not hasattr(MARKS, "values"):
            MARKS.values = {}
        MARKS.values[key] = (time.monotonic() - started) * 1000
    except BaseException:  # noqa: BLE001
        pass


OPTIMISTIC = ("PreToolUse", "PostToolUse", "PostToolUseFailure")  # (hook concurrency) the events judged on a snapshot of the session state and committed under a short lock (`judge_optimistic`); every other event holds the lock for the whole judgment
LOCKED_KINDS = ("subagent", "ask")  # (hook concurrency) tool calls that keep the lock for the whole judgment: the mapper cap and the worker ledger read, check and count in the state; `track_after` keeps the prompt a child's first prompt is matched with; the ask tool sets and clears `ask_since`. They are rare and not sent in big batches
WRITE_KINDS = ("edit", "create")  # (hook concurrency) after a write the task module notes what was written (`relay`: wrote, TASK.md, the documents of this prompt, and one row of `doc_writes` in the task): once a prompt, so the call that follows a write keeps the lock too. The judgment BEFORE a write changes nothing there and does not
WATCHED_KEYS = ("admin", "active_task", "parent_session_id")  # (hook concurrency) what a person's own command changes under the session lock (`admin on|off`, `task open|close`): a judgment that read these before the change must not answer after it


class GuardFailed(Exception):
    """A module of the guardrails raised on a PreToolUse call: the call cannot be judged, so it does not pass (`main` answers with `emergency`)."""


GUARDS_FOR = {"task": lambda event: event.tool_kind == "subagent"}  # (1.7.38, FR-8) on PreToolUse the task module refuses only a subagent call: when it fails, those are refused and every other command and write of the session goes on (logged). The gate, failing, stops the whole call (`GuardFailed`)


def run_modules(root: Path, event: HookEvent, ctx: Context, names: List[str], guards: Optional[set] = None) -> Tuple[List[Tuple[str, Decision]], List[str], Dict[str, Any]]:
    """Call each module. A module that raises has no opinion and its state changes are rolled back, except a module of the guardrails (`guards`: those the registry marks `H`) on a PreToolUse call: it cannot judge
    the call, so the call does not pass (`GuardFailed`, 1.7.38, C13 FR 16). A module named in GUARDS_FOR refuses only the calls it judges (FR-8).

    Returns what each module decided (with its name), the modules that ran, and the facts they report for the log."""
    sources: List[Tuple[str, Decision]] = []
    ran: List[str] = []
    facts: Dict[str, Any] = {}
    for name in names:
        snapshot = copy.deepcopy(ctx.state)
        try:
            module = importlib.import_module(f"modules.{name}")
            decision = module.handle(event, ctx)
            ran.append(name)
        except Exception as error:
            log_error(root, f"module:{name}:{event.event}", error)
            ctx.state.clear()
            ctx.state.update(snapshot)
            decision = None
            if name in (guards or ()):
                if event.event == "PreToolUse" and name not in GUARDS_FOR:
                    raise GuardFailed(f"module {name}: {where(error)}") from error
                if event.event == "PreToolUse" and GUARDS_FOR[name](event):
                    decision = Decision(permission="deny", reason=_say(root, "hook.module_failed", f"module {name}: {where(error)}"), facts={"kind": "engine"})  # FR-8: only the calls this module judges are refused
                elif event.event != "PreToolUse":
                    facts.setdefault("guard_failed", f"module {name}: {where(error)}")  # another event: nothing is refused, and `process` tells the agent
        if decision is not None:
            sources.append((name, decision))
            facts.update(decision.facts)
    return sources, ran, facts


def preload(names: List[str]) -> None:
    """(1.8.59, C3) Read the code of the modules of this event before the session lock is taken, so the lock is held for the judgment and not for the disk. A module that cannot be loaded is not dealt with here:
    `run_modules` imports it again inside the lock, meets the same fault and ends as it always did (the guardrail refuses, the log has its line)."""
    for name in names:
        try:
            importlib.import_module(f"modules.{name}")
        except BaseException:  # noqa: BLE001 - only the load is tried here; `run_modules` meets the fault again
            pass


def process(raw: str, root: Path) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Payload text in, (runtime output, call record) out. Raises on any failure to decide; a failure after the decision was made (the state written back, the record of the call) leaves the decision as it is."""
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError("Hook payload is not a JSON object")
    adapter = adapters.detect(payload)
    event = adapter.parse(payload)
    given = call_safely(root, "approvedrun", approvedrun.swapped, root, payload, event) if "harness" in event.command else None  # `harness run <handle>`: from here on the call is the approved command, for every rule and for the log
    if given:
        payload = dict(payload, tool_input=given)
        event = adapter.parse(payload)
        event.new_args = given
    registry = registry_module.load_registry(root)
    names = registry_module.modules_for(registry, event.event)
    guards = {name for name in names if "H" in ((registry.get("modules") or {}).get(name) or {}).get("enforcement", [])}
    link = None
    if event.event == "UserPromptSubmit" and not state_module.state_path(root, event.surface, event.session_id).exists():
        link = state_module.claim_child(root, event.surface, event)
    made: Dict[str, Any] = {}
    sources: List[Tuple[str, Decision]] = []
    ran: List[str] = []
    facts: Dict[str, Any] = {}
    denial = None
    admin = False
    parent_session_id = None
    preload(names)
    if optimistic(event):
        decision, sources, ran, facts, denial, admin, parent_session_id = judge_optimistic(root, event, names, guards)
        return finish(root, event, adapter, payload, decision, sources, ran, facts, denial, admin, parent_session_id)
    waiting = time.monotonic()
    got: List[float] = []
    try:
        with state_module.session(root, event.surface, event.session_id) as state:
            got.append(time.monotonic())
            mark("lock_wait", waiting)
            state_module.track_before(state, event)
            if link:
                state.update(link)  # a subagent session: it inherits the task its parent holds, and its first prompt is not the user
                event.from_subagent = True
            ctx = Context(root, state)
            sources, ran, facts = run_modules(root, event, ctx, names, guards)
            decision = merge([item for _name, item in sources])
            failed = facts.pop("guard_failed", "")
            if failed and event.event in ("UserPromptSubmit", "SessionStart"):  # a guardrail module could not run: the agent hears of it at the start, not only when a call is refused
                decision.context = (decision.context + "\n" if decision.context else "") + _say(root, "hook.module_failed" if failed.startswith(tuple(f"module {name}:" for name in GUARDS_FOR)) else "hook.emergency", failed)  # FR-8: the task module's fault stops only subagents (C13 RE-A L3)
            if event.event == "UserPromptTransformed":
                decision = state_module.restored_prompt(state, event)  # core: the rules the engine dropped, put back
                facts.update(decision.facts)
            denial = call_safely(root, "breaker", breaker.apply, root, state, event, decision)  # a refusal stays a refusal
            made["decision"] = decision  # decided: what follows is the state written back and the log
            state_module.track_after(state, event, decision)
            admin = ctx.admin
            parent_session_id = state.get("parent_session_id")
    except BaseException as error:  # noqa: BLE001
        if "decision" not in made:
            raise  # nothing was decided: the call does not pass (`main`)
        log_error(root, f"hook:after:{event.event}", error)
        decision = made["decision"]
    finally:
        if got:
            mark("lock_hold", got[0])
        else:
            mark("lock_wait", waiting)  # no lock was had (it timed out, or the state could not be read): the time spent waiting is all there is to tell
    return finish(root, event, adapter, payload, decision, sources, ran, facts, denial, admin, parent_session_id)


def optimistic(event: HookEvent) -> bool:
    """(hook concurrency) Is this call judged on a snapshot of the session state (`judge_optimistic`)? A tool call, not one that calls a subagent or asks the person (`LOCKED_KINDS`), and not the call after a write (`WRITE_KINDS`).
    The one rule for `process` and for the judging service (`takes_no_lock`), so the two cannot disagree."""
    if event.event not in OPTIMISTIC or event.tool_kind in LOCKED_KINDS:
        return False
    return event.event == "PreToolUse" or event.tool_kind not in WRITE_KINDS


def takes_no_lock(payload: Any) -> bool:
    """(hook concurrency) `optimistic` for a payload that is not parsed yet: the judging service asks before it lets a call wait for the window of its session. Never raises: a payload that cannot be read keeps its window."""
    try:
        return isinstance(payload, dict) and ENGINE_FAULT is None and optimistic(adapters.detect(payload).parse(payload))
    except BaseException:  # noqa: BLE001
        return False


def judge_optimistic(root: Path, event: HookEvent, names: List[str], guards: set) -> Tuple[Decision, List[Tuple[str, Decision]], List[str], Dict[str, Any], Optional[Dict[str, Any]], bool, Optional[str]]:
    """(hook concurrency) Judge a tool call on a snapshot of the session state, with no lock, and take the lock only to commit what the call changed. An agent sends up to ten parallel calls in one session; each judgment takes seconds
    on a work computer, and under the file lock the last of them waited over 30 s. Most tool calls change nothing in the state, so they take no lock and write no file. A call that must be written (the state file does not
    exist yet, a module or the prune changed the state, a refusal the breaker counts, a subagent prompt `track_after` remembers) takes the lock, prunes the latest state, puts its own changes on it (`state_module.merge_changes`),
    counts the refusal and remembers the prompt there: the count is exact because it is made on the latest state under the lock. The modules run once, never again to settle a conflict: they write other files.
    A refusal the modules made stands whatever happens after it (the lock not had, the write failed, the session changed meanwhile): only its count may be lost. A call the modules let through is answered only when the
    session is still what the judgment read (`WATCHED_KEYS`) and the lock for its changes was had: else it raises `TimeoutError`, which `answer` turns into "busy, run the same call again" for every tool (`fail_closed`).
    A state file that is there and cannot be opened is busy too (`read_snapshot`). A write that fails after the decision was made is logged and the decision stands, as on the locked path.
    Returns what `process` needs for the record of the call."""
    made: Dict[str, Any] = {}
    sources: List[Tuple[str, Decision]] = []
    ran: List[str] = []
    facts: Dict[str, Any] = {}
    denial = None
    path = state_module.state_path(root, event.surface, event.session_id)
    committing = False
    try:
        seen = state_stat(path)
        existed = seen is not None  # (review 2026-11-27) not `path.exists()`: on Windows that raises while another call replaces the file, and the error ended as an engine that cannot decide, which lets reads through. A file that cannot be looked at counts as not there: the call then commits under the lock
        state = state_module.read_snapshot(path, event.surface, event.session_id)
        base = copy.deepcopy(state)
        state_module.track_before(state, event)
        mid = copy.deepcopy(state)
        ctx = Context(root, state)
        sources, ran, facts = run_modules(root, event, ctx, names, guards)
        decision = merge([item for _name, item in sources])
        facts.pop("guard_failed", "")  # a guardrail module that failed on another event than these is told to the agent at the start (`process`); on a tool call it refused already (`run_modules`)
        refused = event.event == "PreToolUse" and decision.permission == "deny"
        if refused or event.event != "PreToolUse":
            made["decision"] = decision  # a refusal stands whatever follows (review 2026-11-27: a refused read turned into a pass when the session changed meanwhile); and a call that has run cannot be refused
        committing = (
            not existed
            or state != base
            or (refused and bool(decision.reason))  # the breaker counts it
        )
        if not committing:
            moved = [] if refused else changed_since(root, event, path, seen, base)
            if moved:
                raise TimeoutError("the session changed while this call was judged: " + ", ".join(moved))  # `answer` refuses it as busy, whatever the tool: run the same call again
            made["decision"] = decision
            mark("lock_wait", time.monotonic())
            mark("lock_hold", time.monotonic())
            return decision, sources, ran, facts, None, ctx.admin, state.get("parent_session_id")
        waiting = time.monotonic()
        got: List[float] = []
        admin = False
        parent_session_id = None
        try:
            with state_module.session(root, event.surface, event.session_id) as latest:
                got.append(time.monotonic())
                mark("lock_wait", waiting)
                state_module.track_before(latest, event)
                moved = [key for key in WATCHED_KEYS if latest.get(key) != base.get(key)] if event.event == "PreToolUse" and not refused else []
                if moved:
                    raise TimeoutError("the session changed while this call was judged: " + ", ".join(moved))  # a call that was let through on what the session was: nothing is written, it is refused as busy
                unexpected = state_module.merge_changes(latest, mid, state)
                if unexpected:
                    log_error(root, "hook:optimistic", RuntimeError(f"{event.event} changed the session state key(s): {', '.join(unexpected)}"))
                denial = call_safely(root, "breaker", breaker.apply, root, latest, event, decision)  # a refusal stays a refusal
                made["decision"] = decision  # decided: what follows is the state written back and the log
                state_module.track_after(latest, event, decision)
                admin = state_module.admin_on(latest)
                parent_session_id = latest.get("parent_session_id")
        except BaseException as error:  # noqa: BLE001
            if "decision" not in made:
                raise  # a call that was let through, and its changes could not be written (the lock was not had, the session changed): it does not pass (`answer`: busy)
            log_error(root, f"hook:after:{event.event}", error)  # a refusal, or a call that has run: the answer stands, the count or the mark is lost
        finally:
            if got:
                mark("lock_hold", got[0])
            else:
                mark("lock_wait", waiting)
        return made["decision"], sources, ran, facts, denial, admin, parent_session_id
    finally:
        if not committing:
            for key in ("lock_wait", "lock_hold"):
                if key not in getattr(MARKS, "values", {}):
                    mark(key, time.monotonic())  # the judgment failed before any lock was thought of: the keys of the stage times stay present


def state_stat(path: Path) -> Optional[Tuple[int, int, int]]:
    """What tells that the state file was replaced since: modification time, size, inode. None for a file that does not exist (or cannot be looked at)."""
    try:
        found = os.stat(str(path))
        return (found.st_mtime_ns, found.st_size, found.st_ino)
    except OSError:
        return None


def changed_since(root: Path, event: HookEvent, path: Path, seen: Optional[Tuple[int, int, int]], base: Dict[str, Any]) -> List[str]:
    """(hook concurrency) The watched keys (`WATCHED_KEYS`) that a person's command changed in the state file since the snapshot, for a PreToolUse call only (a call that has run cannot be refused). The file is looked at again, and read again
    only when it is not the file of the snapshot: another call's `denials` or a mark of a module is no reason to refuse. A state that cannot be read now raises, as at the snapshot (the call does not pass)."""
    if event.event != "PreToolUse" or state_stat(path) == seen:
        return []
    now = state_module.read_snapshot(path, event.surface, event.session_id)
    return [key for key in WATCHED_KEYS if now.get(key) != base.get(key)]


def finish(root: Path, event: HookEvent, adapter: Any, payload: Dict[str, Any], decision: Decision, sources: List[Tuple[str, Decision]], ran: List[str], facts: Dict[str, Any], denial: Optional[Dict[str, Any]], admin: bool, parent_session_id: Optional[str]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """What follows the judgment, whichever way the session state was handled: the knowledge base reads, the record of the call, the runtime's output. A failure of the record of a call is logged and never changes the answer."""
    record: Dict[str, Any] = {}
    try:
        read = kbreads.of_event(root, event)
        if read:
            facts = dict(facts, kb=read)  # which knowledge base files the call read: the one thing kept of a call that went through
        record = callrecord.build(
            event,
            decision,
            engine=getattr(adapter, "engine", lambda _payload: "")(payload),
            ran=ran,
            sources=sources,
            facts=facts,
            parent_session_id=parent_session_id,
            denial=denial,
            admin=admin,
        )
    except Exception as error:  # noqa: BLE001 - the record of a call is a log: it is never a reason to change the answer
        log_error(root, f"hook:record:{event.event}", error)
    return adapter.render(event, decision), record


KEPT_WHEN_OBSERVE_FAILS = ("surface", "engine", "event", "session_id", "tool_name", "decision", "ms", "pid", "via", "why", "nonce", "t", "asked")  # nothing that could hold a command or a password


def observe(root: Path, record: Dict[str, Any], raw: str, output: Dict[str, Any]) -> None:
    """Hand the call record to the observe module, if it is on. Logging must never get in the way of the hook. When the module cannot be asked (the registry cannot be read) the call still leaves a short line in the log
    of its session, without its texts: a hook process that took the service's answer wrote a trace line for it, and `doctor` matches the two (1.8.54)."""
    try:
        entry = registry_module.load_registry(root)["modules"].get("observe")
        if entry is None or not entry["enabled"] or entry["status"] == "retired":
            return
        importlib.import_module("modules.observe").record_call(root, record, raw, output)
    except Exception as error:
        log_error(root, "observe", error)
        try:
            from core.logs import log_call as write_line

            write_line(root, dict({key: record[key] for key in KEPT_WHEN_OBSERVE_FAILS if key in record}, error="observe: " + type(error).__name__))
        except Exception:  # noqa: BLE001 - a log is never a reason to change the answer
            pass


# --- the emergency answer: the standard library only ----------------------------------------------------------------------------------------------------------

# Tools that cannot change a file or run a command, by the names the engines send (adapters/tool_kinds.json: read, search, meta, web, skill, subagent). A test keeps this list and that file together.
SAFE_TOOLS = frozenset((
    "read_file list_dir grep_search file_search semantic_search Read Grep Glob search_code_subagent WebFetch skill tool_search_tool task_complete AskUserQuestion ask_user Agent runSubagent "
    "read_bash read_powershell list_bash list_powershell report_intent"
).split())
TERMINAL_TOOLS = frozenset("run_in_terminal Bash bash PowerShell powershell".split())
TEXTS = {
    "hook.emergency": "The harness engine cannot decide, so nothing that runs a command or changes a file is allowed until it is repaired: {why}\nYou may still read. Tell the user what is wrong, and do not try to repair it or to go round it. The user puts the file back from the zip the harness came from, and checks it with `harness doctor`.",
    "hook.integrity": "A guardrail file is not what the user accepted: {why}\nNothing that runs a command or changes a file is allowed until the user has looked at it. You may still read. Tell the user which files changed, and do not try to repair it or to go round it. The person looks at the files and decides on the board: the setup part shows them with the button \"Accept these files\". If the change was not on purpose, they put the files back from the zip the harness came from. There is nothing to ask.",
    "hook.integrity.upgrade": "A new version of the harness was put in this folder, and the board has not been started since: {why}\nNothing that runs a command or changes a file is allowed until the board accepts the new version. You may still read. Tell the user to start the board with the Start Harness icon: it accepts the new version when it starts. Do not try to repair it or to go round it.",
    "unattended.emergency": "Refused: nobody is at the screen and the harness cannot judge this call: {why}\nThis is final: do not send it again, and do not reach the same thing another way. Write nothing more; end your turn.",
    "hook.busy": "The harness was busy with another call of this session and could not decide: {why}\nRun the same call again.",
}


def _env(name: str) -> str:
    """One variable of the environment this call runs for. In the board's judging service (`modules/task/hookserve.py`) that is the environment of the hook process that asked, set with `core.procenv`; in a hook process of its own it is
    `os.environ`. `core.procenv` is asked first and only when it can be imported: this file must answer even when the engine cannot be loaded."""
    try:
        from core import procenv

        return str(procenv.environ().get(name, ""))
    except BaseException:  # noqa: BLE001 - no procenv (or a broken engine): the plain environment
        return os.environ.get(name, "")


def _root() -> Path:
    override = _env("HARNESS_ROOT")
    return Path(override).resolve() if override else HERE.parents[1]


def where(error: BaseException) -> str:
    """Which file and what: `modules/gate/pin.py:12: SyntaxError: invalid syntax`. A syntax error names its file; another error, the last frame of the engine in its traceback."""
    try:
        name, line = getattr(error, "filename", None), getattr(error, "lineno", None)
        if not name:
            for frame in reversed(traceback.extract_tb(error.__traceback__)):
                if str(HERE) in str(frame.filename):
                    name, line = frame.filename, frame.lineno
                    break
        shown = str(name or "")
        try:
            shown = Path(shown).resolve().relative_to(HERE).as_posix() if shown else ""
        except (ValueError, OSError):
            pass
        text = " ".join(str(getattr(error, "msg", None) or error).split())
        return f"{shown + (':' + str(line) if line else '') + ': ' if shown else ''}{type(error).__name__}: {text}"[:300]
    except BaseException:  # noqa: BLE001 - this is the last net
        return type(error).__name__


def _language(root: Path) -> str:
    """`en` or `zh`: the environment, else `user.json` and its override, as plain files. Any doubt says `en`."""
    word = _env("HARNESS_LANGUAGE")
    if word not in ("en", "zh"):
        word = ""
        for name in ("user.json", "user.override.json"):
            try:
                found = json.loads((root / ".harness" / "policies" / name).read_text(encoding="utf-8-sig")).get("language")
                word = found if found in ("en", "zh") else word
            except (OSError, ValueError, AttributeError):
                pass
    return word or "en"


def _say(root: Path, key: str, why: str) -> str:
    """The words of the message table when it can be read (the table is a plain JSON file), else the English text above."""
    text = ""
    try:
        text = json.loads((HERE / "core" / f"messages.{_language(root)}.json").read_text(encoding="utf-8-sig")).get(key) or ""
    except (OSError, ValueError, AttributeError):
        pass
    text = text if isinstance(text, str) and "{why}" in text else TEXTS[key]
    return text.replace("{why}", why)


def _payload(raw: str) -> Dict[str, Any]:
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def event_of(payload: Dict[str, Any]) -> str:
    name = payload.get("hook_event_name") or payload.get("hookEventName") or ""
    if not name and ("toolName" in payload or "tool_name" in payload) and not ("toolResult" in payload or "tool_result" in payload):
        return "PreToolUse"  # the camelCase payload of a tool call that is not yet run has no event name
    return name if isinstance(name, str) else ""


def tool_of(payload: Dict[str, Any]) -> Tuple[str, Any]:
    """`(tool name, its input as a dict, or the text of it)` in the shape of either engine (`tool_name` and `tool_input`, or `toolName` and `toolArgs`, which may be a JSON text)."""
    name = payload.get("tool_name") if payload.get("tool_name") is not None else payload.get("toolName")
    given = payload.get("tool_input") if payload.get("tool_input") is not None else payload.get("toolArgs")
    if isinstance(given, str):
        try:
            decoded = json.loads(given)
            given = decoded if isinstance(decoded, dict) else given
        except ValueError:
            pass
    return name if isinstance(name, str) else "", given


def may_pass(name: str, given: Any) -> bool:
    """Does a PreToolUse call stay allowed while the engine cannot decide? Only a tool that cannot run a command or change a file: a read, a search, the tool that asks the user, a subagent. A terminal tool, a tool whose
    input has a `command`, an edit or create tool and any tool that is not known are refused."""
    if not name or name in TERMINAL_TOOLS or (isinstance(given, dict) and isinstance(given.get("command"), str)):
        return False
    return name in SAFE_TOOLS


def unattended_marked(root: Path, payload: Dict[str, Any]) -> bool:
    """Has the session of this call the mark of a run with nobody at the screen (`core.unattended`: the same folder and shape of id, a test keeps them together)? One look for a file, with no engine."""
    session = payload.get("session_id") or payload.get("sessionId")
    return isinstance(session, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", session) is not None and os.path.exists(str(root / ".harness" / "runtime" / "unattended" / (session + ".json")))


SUBAGENT_TOOLS = frozenset("Agent runSubagent".split())  # the tools of kind `subagent` (adapters/tool_kinds.json; a test keeps the two together)


def emergency(root: Path, raw: str, why: str, kind: str = "hook.emergency", agents: bool = True) -> Dict[str, Any]:
    """The answer when the engine cannot decide (or a guardrail file changed): standard library only. A PreToolUse call that may change something is refused with the words; reads pass; a prompt or a session start
    gets the words as context; every other event, nothing. `agents=False` (the hook was busy): a subagent call does not pass either. Always valid output, never raises."""
    try:
        payload = _payload(raw)
        event = event_of(payload)
        text = _say(root, kind, why)
        if event == "PreToolUse":
            name, given = tool_of(payload)
            if unattended_marked(root, payload):  # nobody is at the screen: a call that cannot be judged does not pass, a read neither
                return {"permissionDecision": "deny", "permissionDecisionReason": _say(root, kind if kind == "hook.busy" else "unattended.emergency", why)}
            return {} if may_pass(name, given) and (agents or name not in SUBAGENT_TOOLS) else {"permissionDecision": "deny", "permissionDecisionReason": text}
        if event in ("UserPromptSubmit", "SessionStart"):
            return {"additionalContext": text}
    except BaseException:  # noqa: BLE001 - this is the last net: a call that cannot be read as a tool call is not one
        pass
    return {}


def note(root: Path, where_: str, error: BaseException, raw: str = "") -> None:
    """One line in `hook-errors.jsonl` when the engine's own log cannot be used. Never raises."""
    try:
        path = root / ".harness" / "runtime" / "logs" / "hook-errors.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "where": where_, "error": where(error), "sample": raw[:300]}, ensure_ascii=False) + "\n")
    except BaseException:  # noqa: BLE001
        pass


def fail_closed(root: Path, raw: str, error: BaseException) -> Dict[str, Any]:
    """The output when the whole hook failed to decide. A PreToolUse call that names a program or an MCP tool of a tool pack is refused with its own words (modules/gate/failclosed.py); every other call that may run a command or
    change a file is refused by `emergency`; reads and the other events pass (1.7.38, C13 FR 16 and 18).
    (hook concurrency) When the hook was only busy (a `TimeoutError`: the session's lock was not had in time, its state file could not be opened, or the session changed while the call was judged) a subagent call is refused
    too, with "run the same call again": it keeps the session's lock, so it was not judged at all, and its limits (the mapper's, the worker's) would not be counted. A read still passes, as with a broken engine
    (the person's decision, 2026-11-27: refusing reads whenever a session is busy costs more in daily use than the rare case it guards). The known risk: a read that passes this way was not judged, so a read the
    gate would have refused (the key of the hook service) passes while the session is busy. A refusal the modules already made is not affected: it stands (`judge_optimistic`)."""
    try:
        from modules.gate import failclosed

        found = failclosed.on_hook_error(root, raw, error)
        if found:
            return found
    except BaseException:  # noqa: BLE001 - the engine is what failed: the standard library answers
        pass
    busy = isinstance(error, TimeoutError)
    return emergency(root, raw, where(error), "hook.busy" if busy else "hook.emergency", agents=not busy)


def integrity_problem(root: Path, raw: str) -> Tuple[str, str]:
    """`(the files of the guardrails that are not what the person accepted (`integrity.py`), why)` for the calls that decide something; `("", "")` when all are, when nothing was accepted yet, in admin mode, and for the events
    that decide nothing. Why is `upgrade` (a new version was put in, the board has not been started) or `changed`. A check that cannot run because `integrity.py` cannot load is a problem too."""
    payload = _payload(raw)
    if event_of(payload) not in ("PreToolUse", "UserPromptSubmit", "SessionStart"):
        return "", ""
    try:
        import integrity

        session_id = payload.get("session_id") or payload.get("sessionId") or ""
        if isinstance(session_id, str) and session_id and integrity.admin_session(root, "vscode", session_id):
            return "", ""  # the person switched admin mode on for this session: changing these files is its job
        return integrity.status(root)
    except BaseException as error:  # noqa: BLE001 - the file that checks is itself changed or gone
        return where(error), "changed"


def refusal_record(raw: str, output: Dict[str, Any], kind: str) -> Dict[str, Any]:
    """The record of a call that this file refused itself (a guardrail file that is not as accepted, a hook that could not decide), as the log of a refusal has it, so that the task page, Live and the report show it (1.7.38, C13
    FR2 5). Needs the engine's event reader: `{}` when it cannot be had (the caller keeps a thin record)."""
    try:
        payload = _payload(raw)
        adapter = adapters.detect(payload)
        event = adapter.parse(payload)
        decision = Decision(permission="deny" if output.get("permissionDecision") == "deny" else None, reason=str(output.get("permissionDecisionReason") or ""), context=str(output.get("additionalContext") or ""))
        return callrecord.build(event, decision, engine=getattr(adapter, "engine", lambda _payload: "")(payload), ran=[], sources=[], facts={"kind": kind}, parent_session_id=None, denial=None)
    except BaseException:  # noqa: BLE001 - a log line is never a reason to change the answer
        return {}


RECORDED = ("PreToolUse", "UserPromptSubmit", "SessionStart")  # the events of which a hook process that took the service's answer writes a trace line (`hookclient.TRACED`, a test keeps the two the same): each of them has a record in the log of its session, with the nonce


def leftover(raw: str) -> Dict[str, Any]:
    """The few fields that make a call of `RECORDED` a line in the log of its session (`core.logs.log_call` writes none without a session) when the record of the call could not be made: a judgment that failed with nothing to say
    to the agent (a read), or a record that could not be built. `{}` for any other call, or one that names no session."""
    payload = _payload(raw)
    session, event = payload.get("session_id") or payload.get("sessionId"), payload.get("hook_event_name")
    if isinstance(session, str) and session and event in RECORDED:
        return {"surface": "vscode", "event": event, "session_id": session}  # `vscode` is the one surface the adapters know
    return {}


def sent_at(raw: str) -> Optional[float]:
    """The `timestamp` of the payload (when Copilot made the call) as epoch seconds: a number (seconds or milliseconds) or an ISO text. None when there is none or it cannot be read (3.9 does not read a trailing `Z`)."""
    try:
        value = _payload(raw).get("timestamp")
        if isinstance(value, bool):
            return None
        if isinstance(value, (int, float)):
            return float(value) / 1000 if value > 1e11 else float(value)
        if isinstance(value, str) and value.strip():
            from datetime import datetime, timezone

            text = value.strip()
            text = text[:-1] + "+00:00" if text[-1:] in ("Z", "z") else text
            when = datetime.fromisoformat(text)
            return (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).timestamp()
    except BaseException:  # noqa: BLE001 - a measure is never a reason to change the answer
        pass
    return None


def stage_times(raw: str, times: Optional[Dict[str, Any]], seen: Dict[str, float]) -> Dict[str, float]:
    """The `t` of a record (milliseconds, one decimal, never below 0; a stage that was not measured has no key): `times` are the stages measured before `answer` (`began`, `ask`, `load`, `recv`, `queue`, `check`), `seen` those of
    `answer` itself. `pre` and `since` need the `timestamp` of the payload. Never raises."""
    found: Dict[str, float] = {}
    try:
        def number(value: Any) -> bool:
            return isinstance(value, (int, float)) and not isinstance(value, bool) and value == value and abs(value) < 1e15

        given = times if isinstance(times, dict) else {}
        for key in ("ask", "load", "recv", "queue", "check"):
            if number(given.get(key)):
                found[key] = given[key]
        found.update({key: value for key, value in seen.items() if number(value)})
        sent = sent_at(raw)
        if sent is not None:
            if number(given.get("began")):
                found["pre"] = (given["began"] - sent) * 1000
            found["since"] = (time.time() - sent) * 1000
        return {key: round(max(0.0, float(value)), 1) for key, value in found.items()}
    except BaseException:  # noqa: BLE001
        return {}


def answer(raw: str, root: Path, origin: str = "local", pid: Optional[int] = None, nonce: str = "", times: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The whole judgment of one hook call: payload text in, the output of the runtime out (the log of the call is written here too). The one place that judges: the hook process runs it (`main`), and so does the
    board's judging service for a hook process that asked it (`hookserve.py`, `origin="service"`), so no line of judgment exists twice. Never raises: what cannot be decided is refused as before (`fail_closed`).

    `nonce` is the one the hook process made for its question to the service: it is written in the record, and the hook process writes the same one in its own trace (`hookclient.jsonl`), so a doctor can match the two.
    `times` are the stages that were measured before this call (`began` and `ask` and `load` of the hook process, `recv` and `queue` and `check` of the service, `asked`): with those that `answer` measures itself they are the `t` of
    the record (`stage_times`), and `asked` (the nonce of a question to the service that did not judge) is a field of a local record. It is measured and written down only: nothing of it changes an answer.
    `origin` goes into the record of the call: `via` is `service` or `local`; `why` is what is after the colon of `local:<why>` (the reason the hook process judged itself: no board, a late answer, ...), empty for a plain
    `local`. `pid` is the hook process that asked, when the service judges for it (the record names that process, not the board)."""
    started = time.monotonic()
    seen: Dict[str, float] = {}
    try:
        MARKS.values = {}
        cpu = time.thread_time()
    except BaseException:  # noqa: BLE001
        cpu = None
    output: Dict[str, Any] = {}
    record: Dict[str, Any] = {}
    try:
        checking = time.monotonic()
        changed, why = integrity_problem(root, raw)
        seen["integrity"] = (time.monotonic() - checking) * 1000
        key = "hook.integrity.upgrade" if why == "upgrade" else "hook.integrity"
        if ENGINE_FAULT is not None:
            raise ENGINE_FAULT
        if changed and event_of(_payload(raw)) == "PreToolUse":
            output = emergency(root, raw, changed, key)
            record = refusal_record(raw, output, "integrity") or {"error": f"integrity: {changed}"}  # the refusal is in the log of the session, with a kind the pages name
        else:
            scope = once.judgment() if event_of(_payload(raw)) in OPTIMISTIC else contextlib.nullcontext()  # a tool call: the gate's policies and folders are worked out once (`core/once.py`); a prompt or a session start may install tool packs, so not there
            with state_module.hook_waits(), scope:  # the locks of the judgment (approvals, autorun files, a task) are waited for as long as the session's, not the 20 s of a page
                output, record = process(raw, root)
            if changed:  # a prompt or a session start: the agent hears of it at once
                output = dict(output, additionalContext=(output.get("additionalContext", "") + "\n" if output.get("additionalContext") else "") + _say(root, key, changed))
    except BaseException as error:  # noqa: BLE001 - including SystemExit: a guardrail that cannot decide does not pass (`fail_closed`)
        if ENGINE_FAULT is None:
            try:
                log_error(root, "hook", error, sample=raw)
            except BaseException:  # noqa: BLE001
                pass
        else:
            note(root, "hook", error, raw)
        output = fail_closed(root, raw, error)
        record = (refusal_record(raw, output, "engine") if ENGINE_FAULT is None and (output.get("permissionDecision") or output.get("additionalContext")) else {})
        record = dict(record, error=where(error))
    if ENGINE_FAULT is None and not record.get("session_id"):
        record = dict(record, **leftover(raw))  # a call that failed to be judged or recorded still leaves its line (below)
    record["ms"] = round((time.monotonic() - started) * 1000, 1)
    record["pid"] = pid if isinstance(pid, int) and not isinstance(pid, bool) else os.getpid()
    record["via"] = "service" if origin == "service" else "local"
    record["why"] = origin.partition(":")[2] if origin.startswith("local:") else ""
    if nonce:
        record["nonce"] = nonce
    try:
        if cpu is not None:
            seen["cpu"] = (time.thread_time() - cpu) * 1000
        seen.update(getattr(MARKS, "values", None) or {})
        stages = stage_times(raw, times, seen)
        if stages:
            record["t"] = stages
        if isinstance(times, dict) and isinstance(times.get("asked"), str) and times["asked"] and record["via"] == "local":
            record["asked"] = times["asked"][:64]
    except BaseException:  # noqa: BLE001 - a measure is never a reason to change the answer
        pass
    if ENGINE_FAULT is None:
        observe(root, record, raw, output)
    return output


def main() -> int:
    """Read stdin, judge (`answer`), write stdout. `launch.py` sets `HARNESS_HOOK_ORIGIN=local:<why>` when it asked the board's judging service first and had to judge here (`hookclient.py`)."""
    entered = time.time()
    try:
        raw = sys.stdin.buffer.read().decode("utf-8-sig", errors="replace")
    except BaseException:  # noqa: BLE001 - what cannot be read is judged as nothing: the call is refused like any call that cannot be decided
        raw = ""
    times = None
    try:  # what `launch.py` measured before this line (a measure only: any doubt is no times)
        given = json.loads(os.environ.pop("HARNESS_HOOK_TIMES", "") or "null")
        if isinstance(given, dict):
            times = {key: given[key] for key in ("began", "ask", "asked") if key in given}
            if isinstance(given.get("loading"), (int, float)) and not isinstance(given.get("loading"), bool):
                times["load"] = (entered - given["loading"]) * 1000
    except BaseException:  # noqa: BLE001
        times = None
    output = answer(raw, _root(), os.environ.get("HARNESS_HOOK_ORIGIN") or "local", times=times)
    sys.stdout.write(json.dumps(output))
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
