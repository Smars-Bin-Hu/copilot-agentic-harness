"""A person's approval of one command: a git write (A5, `approve-command`) or a call to an outside system (M43-4, `approve-action`).

Files: .harness/runtime/git-approvals.json and action-approvals.json (the runtime folder is a guardrail path). The gate refuses
the command and records it here as pending, with a code. The person runs the approve command in a terminal, reads the whole
command and types the code. Then the same command, in the same session, runs once within the time limit.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import config
from .paths import runtime_dir, utc_now
from .state import atomic_write, state_lock

FILE = "git-approvals.json"
ACTIONS = "action-approvals.json"
MAX_ENTRIES = 50  # the file keeps this many entries, when it can: it drops only what no longer waits (below)
MAX_PENDING = 200  # (1.7.38, C13 M1, R-1) calls that wait for the person, per task (per session when the call has no task): the next one is refused, never an older one dropped
MAX_PENDING_ALL = 2000  # (1.7.38, R-1) all tasks together, so the file cannot grow without end: one task that fills its share does not stop the others
DEFAULT_MINUTES = 10


class TooManyWaiting(Exception):
    """MAX_PENDING calls already wait for the person: a new one is not held (1.7.38, C13 M1)."""


def path(root: Path, file: str = FILE) -> Path:
    return runtime_dir(root) / file


def minutes(policy: Dict[str, Any]) -> int:
    return int(policy.get("git", {}).get("approval_minutes", DEFAULT_MINUTES))


def _read(root: Path, name: str = FILE) -> List[Dict[str, Any]]:
    file = path(root, name)
    try:  # a file that is not there raises OSError: no entry, as `exists()` said before (and one check less in a board drawing)
        value = config.read_json(file)
        return [item for item in value.get("entries", []) if isinstance(item, dict)]
    except (OSError, ValueError):
        return []  # a damaged file means no approvals: nothing is let through by accident


PENDING_HOURS = 24  # a request that waits for the person stays this long (the person may be away): the approval, once given, is good for `limit` only


def _alive(item: Dict[str, Any], limit: float, now: float) -> bool:
    """A pending request lives PENDING_HOURS (1.7.9: ten minutes lost the call while the person looked elsewhere); an approval lives `limit` seconds from the approval, so a stale one never fires."""
    kept = item.get("state") == "pending" or item.get("unwritten") or item.get("state") == "dismissed" and item.get("reason") == "gone"  # a write that was not made, and a withdrawn card, are still there to be read hours later
    return now - float(item.get("at", 0)) <= (PENDING_HOURS * 3600.0 if kept else limit)


KEPT_STATES = ("pending", "approved", "opened")  # a call that waits, an approval not used yet, a card whose connections were opened and that the agent has not run again


def trimmed(entries: List[Dict[str, Any]], limit_minutes: Optional[int] = None, now: Optional[float] = None) -> List[Dict[str, Any]]:
    """The entries to keep (1.7.38, C13 M1): at most MAX_ENTRIES, but an entry that still waits for the person (`pending`), an approval that is not used and not run out (`approved`) and a card that was opened and
    waits for the agent's second run (`opened`) are never dropped, whatever task they are of. What goes is what is over: the stubs of a dismissed or void call (the person said no, or the task closed), and what has run out
    (when `limit_minutes` is given) or is in no live state; the oldest of each first."""
    over = len(entries) - MAX_ENTRIES
    if over <= 0:
        return entries
    seconds = None if limit_minutes is None else limit_minutes * 60.0
    stamp = time.time() if now is None else now

    def spent(item: Dict[str, Any]) -> bool:
        return seconds is not None and not _alive(item, seconds, stamp)

    gone: set = set()
    for rank in (lambda item: item.get("state") in ("dismissed", "used"), lambda item: spent(item) or item.get("state") not in KEPT_STATES):
        for index, item in enumerate(entries):
            if len(gone) >= over:
                break
            if index not in gone and rank(item):
                gone.add(index)
    return [item for index, item in enumerate(entries) if index not in gone]


def _write(root: Path, entries: List[Dict[str, Any]], name: str = FILE) -> None:
    atomic_write(path(root, name), {"entries": trimmed(entries)})


def collapse(command: str) -> str:
    """One spelling of a command for comparing: runs of white space become one space (the same as the gate's gitcmd.collapse). An approval does not use it (see `exact`): it is for finding a line in a log."""
    return " ".join(command.split())


def exact(command: str) -> str:
    """The command as it was held, for storing and matching an approval (1.9.2, F1b). Line breaks stay: in a shell a newline and a space are not the same (`S='sqlcmd ... -Q'` then `$S "select ..."` on the next line runs
    sqlcmd; the same words on one line run nothing), so an approval of one spelling must not cover the other, and the card shows what runs. Only what cannot change a command is normalised: CRLF becomes LF and the ends are trimmed.
    An entry that an earlier version stored collapsed keeps its text, so it matches only a command that is that text exactly (a one-line command); the multi-line spelling is held anew: strict, never a different command through."""
    return command.replace("\r\n", "\n").strip()


def _code(session_id: str, command: str, at: float) -> str:
    return hashlib.sha256(f"{session_id}\n{command}\n{at}".encode("utf-8")).hexdigest()[:6].upper()


HANDLE_PREFIX = "W-"  # 1.9.2 (U12): the agent's handle for a held call; the typed code is the person's and never appears in what the agent reads


def _new_handle(taken: set) -> str:
    """A random handle `W-XXXXXXXX` that no entry in `taken` has. Random, not derived from the entry: the typed code cannot be worked out from it, nor it from the code."""
    handle = HANDLE_PREFIX + secrets.token_hex(4).upper()
    while handle in taken:
        handle = HANDLE_PREFIX + secrets.token_hex(4).upper()
    return handle


def ref(item: Dict[str, Any]) -> str:
    """What the agent calls this entry (1.9.2, U12): its handle (`harness wait --approval <handle>`, the file name and title of its draft, the lines the hook and the reminder say). An entry written before 1.9.2
    has no handle and is called by its code, as it always was; it ends within its own time limit."""
    handle = str(item.get("handle") or "")
    return handle or str(item.get("code") or "")


def ref_of(root: Path, code: str, file: str = FILE) -> str:
    """The `ref` of the entry that has this typed `code` (the board and the gate know the code; the agent is given this). The code itself when the entry is not found, so a caller never gets an empty name."""
    wanted = str(code or "").strip().upper()
    return next((ref(item) for item in _read(root, file) if item.get("code") == wanted), wanted)


def resolve(root: Path, name: str, limit_minutes: int, now: Optional[float] = None, file: str = FILE) -> str:
    """The typed code of the entry the agent names (1.9.2, U12), or "" when none. An entry that has a handle is found by that handle only, never by its code: `harness wait --approval` cannot be used to test a guessed
    code. An entry with no handle (written before 1.9.2) is found by its code, as before."""
    now = time.time() if now is None else now
    wanted = str(name or "").strip().upper()
    if not wanted:
        return ""
    for item in _read(root, file):
        if _alive(item, limit_minutes * 60.0, now) and ref(item).upper() == wanted:
            return str(item.get("code") or "")
    return ""


def _owner(item: Dict[str, Any], session_id: str) -> str:
    """Whose share of MAX_PENDING a waiting call takes: its task, or its session when it has none (a git approval) (1.7.38, R-1)."""
    task = item.get("task")
    return f"task:{task}" if isinstance(task, str) and task else f"session:{session_id}"


CALLS_KEPT = 20  # the ids of the tool calls one entry was asked by (the agent may try the same command more than once)


def calls_of(item: Dict[str, Any]) -> List[str]:
    """The ids Copilot gave the tool calls that this entry holds, oldest first; empty for an entry written before they were kept."""
    found = item.get("calls")
    return [one for one in found if isinstance(one, str) and one] if isinstance(found, list) else []


def with_call(item: Dict[str, Any], call_id: str) -> List[str]:
    return [*calls_of(item), call_id][-CALLS_KEPT:]


def request(
    root: Path, surface: str, session_id: str, command: str, limit_minutes: int, now: Optional[float] = None,
    file: str = FILE, extra: Optional[Dict[str, Any]] = None, call_id: str = "",
) -> str:
    """Record the command as waiting for a person and return its code. The same command in the same session keeps its code.

    `extra`: what the person should see besides the command (for an outside call: system, environment, verb, task, draft). Raises TooManyWaiting when MAX_PENDING calls wait already."""
    now = time.time() if now is None else now
    text, limit = exact(command), limit_minutes * 60.0
    with state_lock(path(root, file)):
        entries = [item for item in _read(root, file) if _alive(item, limit, now)]
        for item in entries:
            if item["session_id"] == session_id and item["command"] == text and item["state"] == "pending":
                missing = {key: value for key, value in (extra or {}).items() if value and not item.get(key)}
                if call_id and call_id not in calls_of(item):
                    missing["calls"] = with_call(item, call_id)
                item.update(missing, asked=now)  # the same call asked again from a session that now holds a task: the entry learns the task, so its draft is the one that gets marked (1.7.4). `asked`: the agent is at this call again (`outbox.agent_place`)
                _write(root, entries, file)
                return item["code"]
        waiting = [item for item in entries if item.get("state") == "pending"]
        owner = _owner(extra or {}, session_id)
        if len(waiting) >= MAX_PENDING_ALL:
            raise TooManyWaiting(str(MAX_PENDING_ALL))
        if sum(1 for item in waiting if _owner(item, item.get("session_id", "")) == owner) >= MAX_PENDING:
            raise TooManyWaiting(str(MAX_PENDING))
        taken = {item["code"] for item in entries}
        code = _code(session_id, text, now)
        while code in taken:
            code = _code(session_id, text + code, now)
        entries.append({**(extra or {}), "code": code, "handle": _new_handle({str(item.get("handle")) for item in entries}), "surface": surface, "session_id": session_id, "command": text, "state": "pending", "at": now, "created_at": utc_now(), **({"calls": [call_id]} if call_id else {})})
        _write(root, entries, file)
    return code


def rewrite(root: Path, code: str, session_id: str, command: str, limit_minutes: int, extra: Optional[Dict[str, Any]] = None, now: Optional[float] = None, file: str = FILE, call_id: str = "") -> bool:
    """A waiting entry takes a new command (and session, and `extra`) and keeps its code (1.7.27). Only a pending entry that is alive."""
    now = time.time() if now is None else now
    limit = limit_minutes * 60.0
    with state_lock(path(root, file)):
        entries = [item for item in _read(root, file) if _alive(item, limit, now)]
        for item in entries:
            if item.get("code") == code and item.get("state") == "pending":
                item.update({**(extra or {}), "session_id": session_id, "command": exact(command), "created_at": utc_now(), "asked": now, **({"calls": with_call(item, call_id)} if call_id and call_id not in calls_of(item) else {})})  # "asked at" shows the new time, as the draft does; "at" (the time limit) stays
                _write(root, entries, file)
                return True
    return False


LONGER = re.compile(r"\s*(?:[|;&\n]|\d?>)")  # what follows a whole command when more was put after it: a pipe, another command, a redirect


def repeats(command: str, longer: str) -> bool:
    """Is `longer` the command `command` with something put after it (`X | head -8`, `X; ado show 1`)?"""
    return longer.startswith(command) and LONGER.match(longer[len(command):]) is not None


def same_work(one: str, other: str) -> bool:
    """Are the two one command, but for a pipe or a redirect after one of them (`X` and `X 2>&1 | head -5`)? Not when another command follows."""
    short, long = sorted((one, other), key=len)
    return repeats(short, long) and not re.search(r"[;\n]|&(?!\d)", long[len(short):])


def consume(root: Path, session_id: str, command: str, limit_minutes: int, now: Optional[float] = None, file: str = FILE) -> Optional[Dict[str, Any]]:
    """The approval for exactly this command in this session, used up; None when there is none. (An entry is truthy.)
    The agent often adds to a command that was just approved (`| head`), or drops it, gets it held anew, and then runs one of the two. The other spelling is then over (a `used` stub with `over`): waiting, its card
    asks the person for a write that is done; approved, it would let the same write run a second time. They come back as `over`, so that their drafts can be marked."""
    now = time.time() if now is None else now
    text, limit = exact(command), limit_minutes * 60.0
    if not path(root, file).exists():
        return None
    with state_lock(path(root, file)):
        entries = [item for item in _read(root, file) if _alive(item, limit, now)]
        for item in entries:
            if item["session_id"] == session_id and item["command"] == text and item["state"] == "approved":
                used = dict(item)
                item.pop("files", None)
                item.update(state="used", at=now, used_at=utc_now())  # (1.7.38, C13 FR 21) a stub, as a dismissal leaves: a `harness wait` that comes back for this code later learns that the call has run
                over = [one for one in entries if one["session_id"] == session_id and (one["state"] == "pending" and repeats(text, one["command"]) or one["state"] in ("pending", "approved") and same_work(text, one["command"]))]
                if over:
                    used["over"] = [dict(one) for one in over]
                for one in over:
                    one.pop("offers", None)
                    one.pop("wait", None)
                    one.pop("files", None)
                    one.update(state="used", at=now, used_at=utc_now(), over=True)
                _write(root, entries, file)
                return used
        _write(root, entries, file)
    return None


def pending(root: Path, limit_minutes: int, now: Optional[float] = None, file: str = FILE) -> List[Dict[str, Any]]:
    now = time.time() if now is None else now
    return [item for item in _read(root, file) if item["state"] == "pending" and _alive(item, limit_minutes * 60.0, now)]


def approved(root: Path, session_id: str, limit_minutes: int, now: Optional[float] = None, file: str = FILE) -> List[Dict[str, Any]]:
    """The approvals of this session that are not used yet and not run out."""
    now = time.time() if now is None else now
    return [item for item in _read(root, file) if item["state"] == "approved" and item["session_id"] == session_id and _alive(item, limit_minutes * 60.0, now)]


def approved_all(root: Path, limit_minutes: int, now: Optional[float] = None, file: str = FILE) -> List[Dict[str, Any]]:
    """Every approval that is not used yet and not run out, whatever session it is for (the board shows them until the command has run, 1.7.24)."""
    now = time.time() if now is None else now
    return [item for item in _read(root, file) if item["state"] == "approved" and _alive(item, limit_minutes * 60.0, now)]


def approve(root: Path, code: str, limit_minutes: int, now: Optional[float] = None, file: str = FILE, files: Optional[Dict[str, str]] = None, command: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Mark the pending entry with this code as approved. The approval clock starts now. None when no pending entry has the code. `files` (1.7.38): the files the command names and what they held when the
    person approved (`core.pinfiles`); the command runs on this approval only while they hold the same. `command` (F3, a batch): only an entry that holds exactly this command is approved: one that took a new command
    since the person was shown the list (`rewrite`) is left as it is."""
    now = time.time() if now is None else now
    with state_lock(path(root, file)):
        entries = [item for item in _read(root, file) if _alive(item, limit_minutes * 60.0, now)]
        for item in entries:
            if item["state"] == "pending" and item["code"] == code.strip().upper():
                if command is not None and item["command"] != exact(command):
                    break
                item.update(state="approved", at=now, approved_at=utc_now())
                if files is not None:
                    item["files"] = files
                _write(root, entries, file)
                return dict(item)
        _write(root, entries, file)
    return None


def dismiss(root: Path, code: str, limit_minutes: int, now: Optional[float] = None, file: str = FILE, reason: str = "", note: str = "", extra: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """Take a pending entry away (the person said no, on the board: 1.7.7). The entry as it was, with the `reason` and `note` the person gave (1.7.38), or None when no pending entry has the code.
    A stub stays for a while (state `dismissed`, with the reason): the agent that waits for this code (`harness wait --approval`) reads its answer there."""
    now = time.time() if now is None else now
    with state_lock(path(root, file)):
        entries = [item for item in _read(root, file) if _alive(item, limit_minutes * 60.0, now)]
        for item in entries:
            if item["state"] == "pending" and item["code"] == code.strip().upper():
                done = dict(item)
                item.pop("offers", None)
                item.pop("wait", None)
                item.update(state="dismissed", at=now, dismissed_at=utc_now(), reason=reason, note=note, **(extra or {}))
                _write(root, entries, file)
                return dict(done, reason=reason, note=note)
        _write(root, entries, file)
    return None


def entries(root: Path, limit_minutes: int, now: Optional[float] = None, file: str = FILE) -> List[Dict[str, Any]]:
    """Every entry that is still there, in any state."""
    now = time.time() if now is None else now
    return [item for item in _read(root, file) if _alive(item, limit_minutes * 60.0, now)]


def set_shell(root: Path, code: str, shell: str, limit_minutes: int, file: str = FILE) -> None:
    """The command of this used approval went on in the background of the host: the id of its shell, by which the end of it is known (`outbox.note_written`)."""
    with state_lock(path(root, file)):
        kept = entries(root, limit_minutes, time.time(), file)
        for item in kept:
            if item.get("code") == code and item.get("state") == "used":
                item["shell"] = shell
                _write(root, kept, file)
                return


def set_unwritten(root: Path, code: str, missed: List[List[str]], made: List[List[str]], limit_minutes: int, fits: Callable[[Dict[str, Any], List[str]], bool], file: str = FILE) -> None:
    """The command of this used approval finished: these writes of it (their words) were not made, those were (`outbox.note_written`). A write an earlier call of the task missed, made now, is missed no more."""
    now = time.time()
    with state_lock(path(root, file)):
        kept = entries(root, limit_minutes, now, file)
        done = next((item for item in kept if item.get("code") == code and item.get("state") == "used"), None)
        if done is None:
            return
        for item in kept:
            if item.get("unwritten") and item.get("task") == done.get("task") and item.get("system") == done.get("system"):
                item["unwritten"] = [words for words in item["unwritten"] if not any(fits({"words": words, "code": item["code"]}, one) for one in made)]
        if missed:
            done.update(unwritten=missed, written=len(made))
        _write(root, kept, file)


def find(root: Path, code: str, limit_minutes: int, now: Optional[float] = None, file: str = FILE) -> Optional[Dict[str, Any]]:
    """The entry with this code in any state it can still be in (pending, approved, opened, or dismissed a moment ago), or None (1.7.38). What `harness wait --approval` looks at."""
    now = time.time() if now is None else now
    wanted = str(code or "").strip().upper()
    return next((dict(item) for item in _read(root, file) if item.get("code") == wanted and _alive(item, limit_minutes * 60.0, now)), None)


def wait_mark(root: Path, code: str, state: str, limit_minutes: int, now: Optional[float] = None, file: str = FILE, lap: bool = False) -> bool:
    """The agent's wait on a pending entry (1.7.38, `harness wait --approval`): `running` (with the time of its last beat), `timeout` (it ended by time: the agent was told to end its turn and say what waits),
    `lap` (it ended by time and the agent was told to run it once more), or `gone` (it ended another way: the terminal was stopped). The board reads it to know whether the agent waits for the call.
    `laps`: how many waits on this code ended by time since the person's last message (`lap=True` counts one more; `wait_new_turn` starts the count again). It is kept in the entry, so it holds
    whatever the agent types to wait again. Only a pending entry takes it; True when it did."""
    now = time.time() if now is None else now
    with state_lock(path(root, file)):
        entries = [item for item in _read(root, file) if _alive(item, limit_minutes * 60.0, now)]
        for item in entries:
            if item["state"] == "pending" and item["code"] == str(code or "").strip().upper():
                kept = item.get("wait") if isinstance(item.get("wait"), dict) else {}
                item["wait"] = {"state": state, "beat": now, "since": kept.get("since") or now, "laps": wait_laps(item) + (1 if lap else 0)}
                _write(root, entries, file)
                return True
    return False


WAIT_LAP_SECONDS = 240  # one lap of `harness wait`, when gate.json says nothing: under the 5 minutes the model's cache lives, so the call after the wait is a cached one
WAIT_LAPS = 4  # waits on one held call in one turn that may end by time before the agent is told to end its turn
WAIT_LAP_RANGE = (5, 570)  # what `wait.lap_seconds` may be: the top is what VS Code allows one terminal call
WAIT_LAPS_RANGE = (1, 20)


def wait_settings(policy: Any) -> Dict[str, int]:
    """`lap_seconds` and `laps` from `wait` in the gate policy. A value that is missing, no whole number or out of range is the default: a wait must not fail on a setting."""
    found = policy.get("wait") if isinstance(policy, dict) else None
    found = found if isinstance(found, dict) else {}

    def number(key: str, default: int, low: int, high: int) -> int:
        value = found.get(key)
        return value if isinstance(value, int) and not isinstance(value, bool) and low <= value <= high else default

    return {"lap_seconds": number("lap_seconds", WAIT_LAP_SECONDS, *WAIT_LAP_RANGE), "laps": number("laps", WAIT_LAPS, *WAIT_LAPS_RANGE)}


def wait_laps(item: Dict[str, Any]) -> int:
    """How many waits on this entry ended by time since the person's last message. Anything that is no count is none."""
    kept = item.get("wait") if isinstance(item.get("wait"), dict) else {}
    laps = kept.get("laps")
    return laps if isinstance(laps, int) and not isinstance(laps, bool) and laps > 0 else 0


def wait_new_turn(root: Path, task: str, limit_minutes: int, now: Optional[float] = None, file: str = FILE) -> int:
    """The person sent a message in the chat of this task: the waits of its pending entries count their laps from none again (the limit is for one turn). How many entries were changed.
    The file is written only when a count was there."""
    now = time.time() if now is None else now
    if not task or not path(root, file).exists():
        return 0
    if not any(item.get("task") == task and item.get("state") == "pending" and wait_laps(item) for item in _read(root, file)):
        return 0
    count = 0
    with state_lock(path(root, file)):
        entries = [item for item in _read(root, file) if _alive(item, limit_minutes * 60.0, now)]
        for item in entries:
            if item.get("task") == task and item["state"] == "pending" and wait_laps(item):
                item["wait"]["laps"] = 0
                count += 1
        if count:
            _write(root, entries, file)
    return count


TOLD_DONE = ("wait", "message", "steer")  # the agent has it: by the wait that was running, by a message that woke it, or by a steer into its running turn


def told(root: Path, code: str, how: str, limit_minutes: int, now: Optional[float] = None, file: str = FILE, why: str = "") -> bool:
    """Where telling the agent stands, after the person decided (1.7.38; 1.8.55 all of them): `wait`, `message`, `steer` (TOLD_DONE: the agent has it, `told_at` says since when, so every page counts
    its card down from the same moment), `telling` (the board is at it, in the background), `failed` (it could not: `why`)."""
    now = time.time() if now is None else now
    with state_lock(path(root, file)):
        entries = [item for item in _read(root, file) if _alive(item, limit_minutes * 60.0, now)]
        for item in entries:
            if item["code"] == str(code or "").strip().upper():
                item.update(told=how, told_at=utc_now() if how in TOLD_DONE else "", told_why=str(why or "")[:300])
                _write(root, entries, file)
                return True
    return False


def heard(root: Path, code: str, limit_minutes: int, now: Optional[float] = None, file: str = FILE) -> bool:
    """`harness wait --approval` returned the person's decision to the agent (1.8.55): the agent has it, whatever the board was doing to tell it. A code already told is left as it is."""
    found = find(root, code, limit_minutes, now, file)
    if not found or found.get("state") == "pending" or found.get("told") in TOLD_DONE:
        return False
    return told(root, code, "wait", limit_minutes, now, file)


def opened_all(root: Path, limit_minutes: int, now: Optional[float] = None, file: str = FILE) -> List[Dict[str, Any]]:
    """Every entry whose connections were opened from its card and that the agent has not run again (1.7.38), whatever session it is for."""
    now = time.time() if now is None else now
    return [item for item in _read(root, file) if item["state"] == "opened" and _alive(item, limit_minutes * 60.0, now)]


def mark_opened(root: Path, code: str, names: List[str], limit_minutes: int, now: Optional[float] = None, file: str = FILE) -> Optional[Dict[str, Any]]:
    """The person opened connections for the task from the card of this pending entry (1.7.38). The entry keeps no offer for them (`offers`), and remembers them (`opened_for`). With no offer left it is
    `opened`: the person has done their part, and the agent is to run the same command again; it is not an approval of the command. None when no pending entry has the code."""
    now = time.time() if now is None else now
    with state_lock(path(root, file)):
        entries = [item for item in _read(root, file) if _alive(item, limit_minutes * 60.0, now)]
        for item in entries:
            if item["state"] == "pending" and item["code"] == code.strip().upper():
                item["opened_offers"] = [*(item.get("opened_offers") or []), *(one for one in item.get("offers") or [] if isinstance(one, dict) and one.get("system") in names)]  # what was offered, for the words of the green card (the linked items of ado)
                item["offers"] = [one for one in item.get("offers") or [] if isinstance(one, dict) and one.get("system") not in names]
                item["opened_for"] = sorted(set(item.get("opened_for") or []) | set(names))
                if not item["offers"]:
                    item.update(state="opened", at=now, opened_at=utc_now())
                _write(root, entries, file)
                return dict(item)
        _write(root, entries, file)
    return None


def settle(root: Path, task: str, command: str, limit_minutes: int, now: Optional[float] = None, file: str = FILE) -> int:
    """The agent ran the command of an `opened` entry again (it went through, or it is held anew): the entry has done its work (1.7.38) and is left as a `used` stub (1.8.55). How many."""
    now = time.time() if now is None else now
    text = exact(command)
    if not path(root, file).exists():
        return 0
    with state_lock(path(root, file)):
        entries = [item for item in _read(root, file) if _alive(item, limit_minutes * 60.0, now)]
        count = 0
        for item in entries:
            if item["state"] == "opened" and item.get("task") == task and item["command"] == text:
                item.pop("files", None)
                item.update(state="used", at=now, used_at=utc_now())  # 1.8.55: a stub, as `consume` leaves, so the card can say the agent ran it
                count += 1
        if count:
            _write(root, entries, file)
        return count


def ran_lately(root: Path, seconds: float, limit_minutes: int, now: Optional[float] = None, file: str = FILE) -> List[Dict[str, Any]]:
    """The entries whose command ran in the last `seconds` (1.8.55): an approval used up, or a call whose connection was opened and that the agent ran again. The card of the page says it ran."""
    now = time.time() if now is None else now
    return [item for item in _read(root, file) if item["state"] == "used" and not item.get("over") and _alive(item, limit_minutes * 60.0, now) and (item.get("unwritten") or now - float(item.get("at", 0)) <= seconds)]

