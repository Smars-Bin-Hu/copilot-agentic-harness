"""Per-session state: lock, atomic write, shared fields, subagent tracking.

State file: .harness/runtime/state/<surface>/<session>.json

Shared fields (one writer each, see 00 section 8.3):
  active_task     the task folder the session holds, or nothing. Written by the task CLI (`task new`, `task open`, `task close`).
  admin           {"on": true, ...} while the person has switched admin mode on for this session. Written by the gate CLI
                  (`admin on|off`, a person at a terminal). Optional: a session without it is not admin.
Module state lives in state["modules"][<name>].
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional

from . import breaker, filecache, schema
from .events import Decision, HookEvent
from .paths import state_dir, utc_now

SCHEMA_VERSION = 3
# How long a call waits for a lock before it gives up (the hook then refuses the call: it could not decide). A hook holds the session lock while
# every module decides, which takes seconds on a slow computer (a work PC scans each file read): 7 s refused calls queued behind three others
# (2026-11-17). It stays well under the hook timeout (600 s `hookdeadline.LIMIT`, deadline 540 s: Copilot lets a call through when its hook times out), which also pays the start of the process.
LOCK_TIMEOUT_SECONDS = 20.0
# (hook concurrency) The lock of a SESSION is waited for longer. 20 s was set when Copilot stopped waiting for a hook after 120 s; it waits 600 s now and the hook answers by itself at second 540 (`hookdeadline.py`), so a call
# that keeps the session's lock (a prompt, a Stop, a subagent call, the call after a write: seconds each, a minute for a prompt that saves a rewind point with ten tasks at work) is waited for, not refused as "busy"
# after 20 s. Two minutes: what a hook process keeps for its own judgment (`hookclient.LOCAL`). Every other lock (a task, the outbox: held for a moment, and a page of the board waits for it) keeps the 20 s,
# except inside a hook judgment (HOOK_LOCK_SECONDS below).
SESSION_LOCK_SECONDS = 120.0
# (hook concurrency) The other locks a hook judgment takes (the approvals of the repository: one file for every task; the files of an autorun; a task) were waited for 20 s too, and a call that did not get one was "busy"
# (a write refused, to be run again). With ten tasks at work on a slow computer they queue for the one approvals file. Inside a hook judgment (`hook_waits`, set by `hook.answer` for its thread) they are waited for as
# long as the session's lock. A page of the board and a command line keep the 20 s: a page that waits two minutes looks dead. The service judges in threads of the board's process, so the wait is kept per thread.
HOOK_LOCK_SECONDS = 120.0
_WAITS = threading.local()


@contextmanager
def hook_waits() -> Iterator[None]:
    """Inside this block, in this thread, a lock that names no wait of its own is waited for HOOK_LOCK_SECONDS and not LOCK_TIMEOUT_SECONDS."""
    before = getattr(_WAITS, "hook", False)
    _WAITS.hook = True
    try:
        yield
    finally:
        _WAITS.hook = before


def lock_wait(seconds: Optional[float] = None) -> float:
    """Seconds a lock is waited for: the caller's own, else the hook's inside a hook judgment, else LOCK_TIMEOUT_SECONDS."""
    if seconds is not None:
        return seconds
    return HOOK_LOCK_SECONDS if getattr(_WAITS, "hook", False) else LOCK_TIMEOUT_SECONDS
# The lock files: one per locked path, named by a hash of it, so no lock file lies next to the data (a task folder, the outbox).
LOCK_DIR_NAME = "copilot-harness-locks"
# Windows refuses a file for a moment while another process still has it open (WinError 5): the board reading a state file, an antivirus scan.
# Seen on a work PC (2026-11-17): a hook that met it could not decide, and its call was refused. `atomic_write` tries `os.replace` again for this long. (hook concurrency) 5 s and not 1: a tool call is judged on a lock-free read of the file, so ten parallel readers on a slow computer can have it open when the writer replaces it.
REPLACE_RETRY_SECONDS = 5.0
# A folder moved aside (`DEV/` to `DEV_r<n>/` when a promoted task is opened again) is refused while anything has a file in it open; a scan of a
# whole folder takes longer than one file's (WinError 5 on a work PC, 2026-11-20), so `move_aside` waits longer.
MOVE_RETRY_SECONDS = 5.0
# Safety nets so a missing SubagentStop does not leave entries behind for a later child session to claim.
SUBAGENT_ACTIVE_TTL_SECONDS = 1800.0
PENDING_PROMPT_TTL_SECONDS = 300.0
PENDING_PROMPT_MAX = 8
# After a Stop block the SDK engine sends the reason back as a new UserPromptSubmit, within moments. (hook concurrency) The time is counted to when Copilot SENT that prompt (`sent_at`: the `timestamp` of the payload), not
# to when its hook is judged: a hook may now be judged up to 540 s after Copilot started it (`hookdeadline.py`), and a window that long would take a short prompt the person types minutes later for the harness's own.
CONTINUATION_TTL_SECONDS = 120.0
# A subagent session sends its first UserPromptSubmit within moments of its SubagentStart. Only for a Copilot that gives no id of the subagent (before 2026-11): with an id nothing is guessed (`claim_child`).
CHILD_CLAIM_SECONDS = 10.0
CHILD_SCAN_FILES = 30
CHILD_SCAN_AGE_SECONDS = 600.0
# Events core needs even when no module subscribes (subagent tracking). The hook config must cover them.
TRACKED_EVENTS = ("SessionStart", "UserPromptSubmit", "UserPromptTransformed", "PreToolUse", "SubagentStart", "SubagentStop", "Stop")
# UserPromptTransformed comes within moments of the UserPromptSubmit of the same prompt (recorded 2026-10-22: a few ms). Counted to when Copilot sent it, as above.
PROMPT_CONTEXT_TTL_SECONDS = 120.0

STATE_SCHEMA = {
    "type": "object",
    "required": ["schema_version", "surface", "session_id", "subagents", "modules"],
    "properties": {
        "schema_version": {"type": "integer", "enum": [SCHEMA_VERSION]},
        "surface": {"type": "string"},
        "session_id": {"type": "string"},
        "admin": {"type": "object", "required": ["on"], "properties": {"on": {"type": "boolean"}}},
        "subagents": {
            "type": "object",
            "required": ["active", "pending_prompts"],
            "properties": {
                "active": {"type": "array", "items": {"type": "object", "required": ["agent_id", "at"]}},
                "pending_prompts": {"type": "array", "items": {"type": "object", "required": ["prompt", "at"]}},
            },
        },
        "modules": {"type": "object"},
    },
}


def safe_session_id(session_id: str) -> str:
    if not session_id:
        raise ValueError("session_id is required")
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", session_id)
    if safe in {"", ".", ".."}:
        safe = "session-" + hashlib.sha256(session_id.encode()).hexdigest()[:16]
    return safe[:180]


def state_path(root: Path, surface: str, session_id: str) -> Path:
    return state_dir(root, surface) / f"{safe_session_id(session_id)}.json"


def new_state(surface: str, session_id: str) -> Dict[str, Any]:
    now = utc_now()
    return {
        "schema_version": SCHEMA_VERSION,
        "surface": surface,
        "session_id": session_id,
        "created_at": now,
        "updated_at": now,
        "subagents": {"active": [], "pending_prompts": []},
        "modules": {},
    }


def validate_state(state: Any, surface: str, session_id: str) -> None:
    schema.check(state, STATE_SCHEMA, "session state")
    if state["surface"] != surface or state["session_id"] != session_id:
        raise ValueError("Session state does not belong to this surface/session")


def read_state(path: Path, surface: str, session_id: str) -> Dict[str, Any]:
    if not path.exists():
        return new_state(surface, session_id)
    with path.open(encoding="utf-8") as handle:
        text = handle.read()  # (hook concurrency) the file is open for as short as possible: a lock-free reader that has it open makes the writer's replace fail on Windows
    state = json.loads(text)
    upgrade(state)
    validate_state(state, surface, session_id)
    return state


SNAPSHOT_TRIES = 5  # a state that does not parse
SNAPSHOT_PAUSE_SECONDS = 0.05
SNAPSHOT_RETRY_SECONDS = 5.0  # a state file that is there and cannot be opened: as long as a writer keeps trying to replace it (REPLACE_RETRY_SECONDS)


def read_snapshot(path: Path, surface: str, session_id: str) -> Dict[str, Any]:
    """(hook concurrency) Read a session's state without its lock. A writer replaces the file atomically, so a reader sees a whole old or a whole new file; but on Windows an open can fail for a moment while the replace happens
    or while a scanner has the file. So an `OSError` (not "no such file", which is a new state as in `read_state`) is tried again every SNAPSHOT_PAUSE_SECONDS for SNAPSHOT_RETRY_SECONDS, and a JSON error SNAPSHOT_TRIES
    times; then it is raised. The reader waited 0.25 s at first while the writer tried for 5 s: with Copilot's limit of 600 s a call that gives up after a quarter of a second is refused ("busy") for nothing."""
    until = time.monotonic() + SNAPSHOT_RETRY_SECONDS
    parses = 0
    while True:
        try:
            return read_state(path, surface, session_id)
        except FileNotFoundError:
            return new_state(surface, session_id)  # removed between the check and the open: the same as a session with no state yet
        except json.JSONDecodeError:  # a state that parses but is not valid is not a moment's fault: it raises at once
            parses += 1
            if parses >= SNAPSHOT_TRIES:
                raise
        except OSError as error:
            if time.monotonic() >= until:
                # (review 2026-11-27) The file is there and could not be opened: somebody has it (a commit of the same session replacing it, a scan). That is busy, not a broken engine: as a TimeoutError the call is
                # judged busy (`hook.fail_closed`). As a plain OSError a read of a guarded file passed as "the engine cannot decide".
                raise TimeoutError(f"The session state could not be opened in {SNAPSHOT_RETRY_SECONDS:g} s: {type(error).__name__}: {error}") from error
        time.sleep(SNAPSHOT_PAUSE_SECONDS)


MERGE_NEVER = ("denials", "updated_at")  # the breaker counts `denials` again on the latest state; the write sets `updated_at`
MERGE_EXPECTED = ("modules",)  # the only top-level key a module changes in a tool call; any other changed key is reported


def merge_changes(latest: Dict[str, Any], before: Dict[str, Any], after: Dict[str, Any]) -> List[str]:
    """(hook concurrency) Put what the modules changed in one call (`after` against `before`, both copies taken around them) onto `latest`, the state as it is now, which other calls of the same session may have changed meanwhile.
    What the call did not change is left as `latest` has it. A list that only grew gets its new items appended (two calls that both append keep both); anything else the call changed is set to the call's value, as if
    this call had been judged last. `denials` and `updated_at` are never touched. Returns the top-level keys other than `modules` that the call changed (no known code does this in a tool call: `process` logs them)."""
    unexpected = [key for key in after if key not in MERGE_NEVER and key not in MERGE_EXPECTED and before.get(key, _ABSENT) != after[key]]
    unexpected += [key for key in before if key not in after and key not in MERGE_NEVER and key not in MERGE_EXPECTED]
    _merge(latest, before, after, top=True)
    return unexpected


_ABSENT = object()


def _merge(latest: Dict[str, Any], before: Dict[str, Any], after: Dict[str, Any], top: bool = False, made: bool = False) -> None:
    """`made`: the dict these keys are in did not exist before this call (the call made it, with its defaults: `relay` of the task module is made as three marks that are off). Another call may have made it at the same
    moment, with the same defaults and its own mark on: so a default of this call (a value that is false) does not take a mark of the other call away, and a list both made keeps the items of both."""
    for key in before:
        if key not in after and not (top and key in MERGE_NEVER):
            latest.pop(key, None)  # the module deleted it
    for key, value in after.items():
        if top and key in MERGE_NEVER:
            continue
        old = before.get(key, _ABSENT)
        if old is not _ABSENT and old == value:
            continue
        if isinstance(value, dict) and (old is _ABSENT or isinstance(old, dict)):  # a dict that is new to this call may have been made by another call meanwhile (an empty `modules.<name>` made by a read): its marks stay
            target = latest.get(key)
            if not isinstance(target, dict):
                target = latest[key] = {}
            _merge(target, old if isinstance(old, dict) else {}, value, made=old is _ABSENT)
        elif isinstance(value, list) and (isinstance(old, list) and len(value) >= len(old) and value[:len(old)] == old or old is _ABSENT):  # a list that only grew, or one this call made: the new items are added
            target = latest.get(key)
            if isinstance(target, list):
                for item in value[len(old) if isinstance(old, list) else 0:]:
                    if item not in target:
                        target.append(copy.deepcopy(item))
            else:
                latest[key] = copy.deepcopy(value)
        elif made and old is _ABSENT and key in latest and not value:
            continue  # a default of a dict this call made, and another call has the key already: its value stays
        else:
            latest[key] = copy.deepcopy(value)


def upgrade(state: Any) -> None:
    """A session that began before 1.1.0 goes on: what the Levels and the L3 request kept is dropped, the task it holds stays."""
    if not isinstance(state, dict) or state.get("schema_version") != 2:
        return
    for key in ("level", "active_request"):
        state.pop(key, None)
    modules = state.get("modules")
    if isinstance(modules, dict):
        for name in ("task_level", "request"):
            modules.pop(name, None)
    state["schema_version"] = SCHEMA_VERSION


def atomic_write(path: Path, value: Any, compact: bool = False) -> None:
    """Write JSON so that a reader never sees half a file. `compact`: one line, for big caches nobody reads by eye."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = None
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=str(path.parent), delete=False) as handle:
        if filecache.enabled():  # the board server: what is written is also what the next drawing of the board reads (`filecache.prime`); the same bytes `json.dump` writes
            text = (json.dumps(value, ensure_ascii=False, separators=(",", ":")) if compact else json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False)) + "\n"
            handle.write(text)
        else:
            if compact:
                json.dump(value, handle, ensure_ascii=False, separators=(",", ":"))
            else:
                json.dump(value, handle, indent=2, sort_keys=True, ensure_ascii=False)
            handle.write("\n")
        temporary = handle.name
    try:
        _replace(temporary, str(path))
        if text is not None:
            filecache.prime(path, text)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _replace(source: str, target: str, seconds: float = REPLACE_RETRY_SECONDS) -> None:
    """`os.replace`, tried again for a moment when Windows refuses it because another process has the target open (REPLACE_RETRY_SECONDS)."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            os.replace(source, target)
            filecache.forget(target)  # 1.9.x: a drawing of the board that already read this file reads it again
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.02)


def replace_retrying(source: str, target: str) -> None:
    """`os.replace` for a file another module writes the same careful way (the hook service's file): tried again for a moment when Windows refuses it."""
    _replace(source, target)


def move_aside(source: Path, target: Path) -> None:
    """Rename a file or a folder to a name that is not taken, tried again for MOVE_RETRY_SECONDS while Windows refuses it (WinError 5:
    a terminal or an Explorer window in the folder, a scan, a sync). PermissionError when it is still refused."""
    _replace(str(source), str(target), MOVE_RETRY_SECONDS)


def lock_file(path: Path) -> Path:
    """Where the lock of `path` lives: in the temp folder, by a hash of the full path (case folded on Windows), so every process finds the same file."""
    try:
        full = str(path.resolve())
    except OSError:
        full = os.path.abspath(str(path))
    digest = hashlib.sha256(os.path.normcase(full).encode("utf-8")).hexdigest()[:32]
    return Path(tempfile.gettempdir()) / LOCK_DIR_NAME / (digest + ".lock")


def _try_lock(handle: Any) -> bool:
    """Take the lock of an open file without waiting. The system frees it when the process ends, so a killed holder never blocks anyone,
    and a slow holder that is still alive is never taken over (before 1.8.1 a lock older than 5 s was removed, so two hooks could write at once)."""
    if os.name == "nt":
        import msvcrt

        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
    import fcntl

    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (BlockingIOError, PermissionError):
        return False
    return True


def _unlock(handle: Any) -> None:
    if os.name == "nt":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        return
    import fcntl

    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextmanager
def state_lock(path: Path, seconds: Optional[float] = None) -> Iterator[None]:
    """One writer at a time for `path`, across processes. The lock file is kept: removing it while another process waits on it would let a third take a new one."""
    path.parent.mkdir(parents=True, exist_ok=True)  # the old lock made it, and callers write there next
    lock = lock_file(path)
    lock.parent.mkdir(parents=True, exist_ok=True)
    handle = open(str(lock), "a+b")
    try:
        deadline = time.monotonic() + lock_wait(seconds)  # `seconds`: the wait of `session`; else 20 s, or 120 s inside a hook judgment
        while not _try_lock(handle):
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Timed out waiting for state lock: {path}")
            time.sleep(0.01)
        try:
            yield
        finally:
            try:
                _unlock(handle)
            except OSError:
                pass
    finally:
        handle.close()


@contextmanager
def session(root: Path, surface: str, session_id: str) -> Iterator[Dict[str, Any]]:
    """Lock the session, yield its state, write it back if the block finishes without an exception."""
    path = state_path(root, surface, session_id)
    with state_lock(path, SESSION_LOCK_SECONDS):
        state = read_snapshot(path, surface, session_id)  # (hook concurrency) a file that is there and cannot be opened is busy here too (a lock-free reader of another call has it open): tried again, then a TimeoutError, so a subagent call is refused and not let through as by a broken engine
        yield state
        state["updated_at"] = utc_now()
        atomic_write(path, state)


def update_state(root: Path, surface: str, session_id: str, mutator: Callable[[Dict[str, Any]], None]) -> Dict[str, Any]:
    with session(root, surface, session_id) as state:
        mutator(state)
    return state


def admin_on(state: Dict[str, Any]) -> bool:
    """The person switched admin mode on for this session. A subagent session is never admin."""
    return bool((state.get("admin") or {}).get("on")) and not state.get("parent_session_id")


# --- subagent tracking (00 section 2, hard conclusion 5) -------------------------------------------


def _prune(state: Dict[str, Any], now: float) -> None:
    subagents = state["subagents"]
    subagents["active"] = [a for a in subagents["active"] if now - a["at"] <= SUBAGENT_ACTIVE_TTL_SECONDS]
    subagents["pending_prompts"] = [
        p for p in subagents["pending_prompts"] if now - p["at"] <= PENDING_PROMPT_TTL_SECONDS
    ]


def sent_at(event: HookEvent, now: Optional[float] = None) -> float:
    """(hook concurrency) When Copilot made this call, in seconds since 1970: the `timestamp` of the payload (a number of seconds or milliseconds, or an ISO text). `now` when there is none, when it cannot be read, when it is later
    than now, or when it is over an hour old (a clock that was set meanwhile): any doubt is the time it is now, as before."""
    now = time.time() if now is None else now
    try:
        value = (event.raw or {}).get("timestamp")
        if isinstance(value, bool) or value is None:
            return now
        if isinstance(value, (int, float)):
            sent = float(value) / 1000 if value > 1e11 else float(value)
        else:
            text = str(value).strip()
            if text.isdigit():
                sent = float(text) / 1000 if float(text) > 1e11 else float(text)
            else:
                from datetime import datetime, timezone

                text = text[:-1] + "+00:00" if text[-1:] in ("Z", "z") else text
                when = datetime.fromisoformat(text)
                sent = (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).timestamp()
        return sent if now - 3600 <= sent <= now else now
    except Exception:  # noqa: BLE001
        return now


def track_before(state: Dict[str, Any], event: HookEvent) -> None:
    """Update subagent bookkeeping before modules run. Sets event.from_subagent."""
    now = time.time()
    _prune(state, now)
    subagents = state["subagents"]
    name = event.event
    if name == "SessionStart":
        subagents["active"] = []
        subagents["pending_prompts"] = []
        breaker.reset(state)
    elif name == "SubagentStart":
        # The subagent runs in a session of its own, which claims this entry: by `copilot_id`, the id of that session, where Copilot gives it.
        subagents["active"].append(
            {"agent_id": f"{event.agent_type}@{now:.3f}", "agent_type": event.agent_type, "at": now, "awaiting_child": True, **({"copilot_id": event.agent_id} if event.agent_id else {}), **({"checker": True} if event.checker else {})}  # kept for the checker too: its session claims it
        )
    elif name == "SubagentStop":
        active = subagents["active"]
        # The payload reports the child's session id. An entry that has it is the one; without one (an older Copilot) the agent name is all there is.
        index = next((i for i, a in enumerate(active) if event.agent_id and a.get("copilot_id") == event.agent_id), None)
        if index is None:
            index = next((i for i, a in enumerate(active) if a["agent_type"] == event.agent_type and not (event.agent_id and a.get("copilot_id"))), None)
        if index is not None:
            del active[index]
    elif name == "Stop":
        # The main agent is finishing, so no subagent can still be running.
        subagents["active"] = []
    elif name == "UserPromptSubmit":
        if state.get("parent_session_id"):
            # A subagent session never receives a user prompt. Its later prompts are the engine feeding back a
            # SubagentStop block reason (recorded 2026-10-01).
            event.from_subagent = True
            return
        text = event.prompt.strip()
        waiting = state.get("continuation")
        if waiting and sent_at(event, now) - waiting["at"] <= CONTINUATION_TTL_SECONDS:  # from the answer of the Stop to when Copilot sent this prompt
            reason = waiting["prompt"].strip()
            if text and reason and (text in reason or reason in text):
                state["continuation"] = None
                event.continuation = True
                return
        breaker.reset(state)  # a real user prompt opens a new window for counting repeated denies


def claim_child(root: Path, surface: str, event: HookEvent) -> Optional[Dict[str, Any]]:
    """A subagent runs in its own session. Is this new session one?

    Called for the first UserPromptSubmit of a session that has no state yet. Copilot says it (measured 2026-12-25: 134 of 134
    subagents since 2026-11): the prompt of a subagent carries its id, which is its session id, and the id of the session that
    started it. Nothing is guessed then, and no time counts. An older Copilot gives no id: a parent that just reported a
    SubagentStart is waiting for its child; match by the call message first, then by time. On a match the parent's
    entry is marked as claimed, and the task it holds is returned for the child to inherit.
    """
    directory = state_dir(root, surface)
    if not directory.is_dir():
        return None
    if event.agent_id and event.parent_agent_id:
        path = state_path(root, surface, event.parent_agent_id)
        if event.parent_agent_id == event.session_id or not path.is_file():
            return None
        try:
            return _claim(path, surface, event.parent_agent_id, event)
        except (OSError, ValueError, KeyError, TypeError):  # the parent's state cannot be read: no parent, as below
            return None
    now = time.time()
    own = safe_session_id(event.session_id)
    files = sorted(
        (p for p in directory.glob("*.json") if p.stem != own),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )[:CHILD_SCAN_FILES]
    text = event.prompt.strip()
    best = None  # (score, parent path, parent session id)
    for path in files:
        try:
            if now - path.stat().st_mtime > CHILD_SCAN_AGE_SECONDS:
                continue
            with path.open(encoding="utf-8") as handle:
                parent = json.load(handle)
            waiting = [a for a in parent["subagents"]["active"] if a.get("awaiting_child") and str(a.get("copilot_id") or "") == event.agent_id and now - a["at"] <= CHILD_CLAIM_SECONDS]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if not waiting:
            continue
        by_message = any(p["prompt"].strip() == text for p in parent["subagents"]["pending_prompts"])
        score = (2 if by_message else 1, max(a["at"] for a in waiting))
        if best is None or score > best[0]:
            best = (score, path, parent["session_id"])
    if best is None:
        return None
    return _claim(best[1], surface, best[2], event)


def _claim(path: Path, surface: str, parent_id: str, event: HookEvent) -> Dict[str, Any]:
    """Mark the entry of this subagent in its parent's state (none left when the parent stopped first: a subagent in the background runs on), and tell what the child inherits."""
    with state_lock(path):
        parent = read_state(path, surface, parent_id)
        for entry in parent["subagents"]["active"]:
            if entry.get("awaiting_child") and str(entry.get("copilot_id") or "") == event.agent_id:
                entry["awaiting_child"] = False
                entry["child_session_id"] = event.session_id
                atomic_write(path, parent)
                break
        return {"parent_session_id": parent["session_id"], "active_task": parent.get("active_task")}


def track_after(state: Dict[str, Any], event: HookEvent, decision: Decision) -> None:
    """Remember what core must recognize later: the call message of an allowed subagent call, and a Stop block reason."""
    if event.event == "Stop" and decision.block and decision.reason:
        state["continuation"] = {"prompt": decision.reason, "at": time.time()}
        return
    if event.event == "UserPromptSubmit":
        state["prompt_context"] = {"prompt": prompt_digest(event.prompt), "text": decision.context, "at": time.time()}  # what this prompt was told, for UserPromptTransformed; the prompt itself is not kept
        return
    if event.event != "PreToolUse" or event.tool_kind != "subagent" or decision.permission == "deny":
        return
    if not event.subagent_prompt:
        return
    pending = state["subagents"]["pending_prompts"]
    pending.append({"prompt": event.subagent_prompt, "agent": event.subagent_target, "at": time.time()})
    del pending[:-PENDING_PROMPT_MAX]


def prompt_digest(prompt: str) -> str:
    return hashlib.sha256(prompt.strip().encode("utf-8")).hexdigest()[:16]


def restored_prompt(state: Dict[str, Any], event: HookEvent) -> Decision:
    """UserPromptTransformed: put back what UserPromptSubmit told this prompt when the engine dropped it (1.5.34).

    VS Code's own prompt handler (the reminder to rename the chat) takes the one `additionalContext` place, and ours is
    lost; recorded 2026-10-22 on about a third of the prompts. The text the model gets is handed over here whole: when ours
    is not in it, it is added at the end, as the engine adds it. Nothing is changed when it is there, or for another prompt."""
    told = state.get("prompt_context") or {}
    text = str(told.get("text") or "").strip()
    whole = event.transformed_prompt
    if not text or not whole or sent_at(event) - float(told.get("at") or 0) > PROMPT_CONTEXT_TTL_SECONDS:
        return Decision()
    if str(told.get("prompt") or "") != prompt_digest(event.prompt):
        return Decision()  # not the prompt that was told
    first = text.splitlines()[0].strip()
    if first and first in whole:
        return Decision()
    return Decision(prompt=f"{whole.rstrip()}\n\n<system_reminder>\n{text}\n</system_reminder>", facts={"kind": "context_restored"})
