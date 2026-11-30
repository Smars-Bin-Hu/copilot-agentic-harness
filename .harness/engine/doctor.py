"""`cli.py doctor`: check that registry, files, hook config, and policies agree."""

from __future__ import annotations

import importlib
import json
import os
import re
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

import hookdeadline  # standard library only: the limit and the margin of the hook process, so that no number here says them a second time
from core import clip, config, messages
from core.lazywork import LazyModule
from core.logs import read_lines, safe_name, session_files
from core.paths import cli_command, policies_dir, python_command
from core.registry import load_registry
from core.events import CONFIG_KEYS
from core.state import TRACKED_EVENTS

# (doctor-split) what only some checks use is loaded when a check first uses it: the board's records part, every ten minutes, needs none of these
ahp, pace, company, govern, kbstd, output, postmatch, render, skillcheck, standards, targets, unseen, user, procrun, core_setup = (LazyModule(f"core.{name}") for name in "ahp pace company govern kbstd output postmatch render skillcheck standards targets unseen user procrun setup".split())


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, command=cli_command(), **values)

HOOK_ENTRY = ".harness/engine/launch.py"  # the one file the hook configuration starts (1.7.38, C13 FR2 4); it loads hook.py
HOOK_EXEC = "python"  # (1.8.58) the program every hook entry starts with `exec`, found on PATH by Copilot: no PowerShell or shell in between (about 1.7 s a hook on a work PC)
HOOK_ARGS = ["-S", HOOK_ENTRY]  # no site packages: the engine is the standard library only, and Python starts faster. Not `-I` (1.8.58): `-E` in it turns off the bytecode cache of the Mac's system Python (+140 ms a hook) and `-I` ignores PYTHONUTF8 (a file encoding on Windows could change)
SHELL_KEYS = ("command", "windows", "linux", "osx", "bash", "powershell")  # Copilot skips an entry that has `exec` and any of these: the hook would not run at all
KB_DIR = "knowledge-base"
BROAD_APPLY_TO = {"**", "**/*", "*", "**/**"}
MARKDOWN_LINK = re.compile(r"\]\(([^)\s]+)\)")
SHOWN_BROKEN_LINKS = 5
UNSEEN_SHOWN = 10
UNMATCHED_SHOWN = 8  # the names a warning about the PostToolUse matcher says
INTERPRETER_SECONDS = 15
RECENT_LOG_FILES = 20  # the hook self-check reads only the newest session logs
DEFAULT_HOOK_TIMEOUT = 30
MIN_HOOK_TIMEOUT = hookdeadline.LIMIT  # seconds (600): Copilot lets a call through when its hook times out, and the limit exists only to keep a stuck hook from hanging the agent; a long one makes a hook process that did not start in time, so that the call ran unguarded, practically impossible, and the deadline of the hook is late (`hookdeadline.MARGIN` before it), so far fewer calls are refused and run again on a busy computer. A lower timeout is an error
MAX_ACK = 200  # events one acknowledgement can hold (core/hookack.py MAX_EVENTS)
TIMEOUT_SESSIONS = 5  # the newest sessions whose Copilot record is read for hooks that timed out
TIMED_OUT = re.compile(r"timed out after (\d+) seconds", re.I)
SCRIPT_SUFFIXES = (".bat", ".cmd", ".ps1")  # (1.8.58) Copilot's `exec` starts only .exe and .com programs: a `python` found as one of these is not what it starts
LATE_START_MS = hookdeadline.LIMIT * 1000  # a hook process that began this long after Copilot started it is past saving: its row has `t.pre` of at least this
NEVER_RAN_SESSIONS = 5  # the newest Copilot sessions of this folder
NEVER_RAN_DAYS = 14
FOLDER_MARGIN = 86400.0  # seconds: a session folder older than the floor by more than this cannot hold a session that began after it
NEVER_RAN_SCAN_BYTES = 16 * 1024 * 1024


TOPICS = "HARNESS_DOCTOR_TOPICS"  # the board's own run (1.7.38): a warning about the company's content (knowledge base, standards, repositories) says so, `[WARN:company]`; one about its copies `[WARN:copies]`; a person's run prints `[WARN]` as always


class Report:
    def __init__(self) -> None:
        self.errors = 0
        self.lines: List[str] = []
        self.topic = ""  # the part of the run that is going on: `company` while the checks of the repositories, the knowledge base, its copies and the standards run

    def ok(self, message: str) -> None:
        self.lines.append(f"[OK]    {message}")

    def warn(self, message: str) -> None:
        mark = f"[WARN:{self.topic}] " if self.topic and os.environ.get(TOPICS) else "[WARN]  "
        self.lines.append(f"{mark}{message}")

    def error(self, message: str) -> None:
        self.errors += 1
        self.lines.append(f"[ERROR] {message}")

    def mark(self, text: str) -> None:
        """(1.8.x, F13) A line only the board reads (`[MARK] <name> <value>`), printed in its own run: it hands a fact of the record to a button."""
        self.lines.append(f"[MARK]  {text}")


def check_python(report: Report) -> None:
    version = sys.version_info
    text = f"{version.major}.{version.minor}.{version.micro}"
    if version >= (3, 9):
        report.ok(f"Python {text}")
    else:
        report.error(say("doctor.python.old", version=text))
    found = pace.info()  # 1.8.15: the factor every time limit of the board is multiplied by
    key = {"measured": "doctor.pace.measured", "set": "doctor.pace.set"}.get(found["source"], "doctor.pace.default")
    report.ok(say(key, factor=f"{found['factor']:g}", seconds=f"{found['seconds'] or 0:.2f}"))


def check_interpreter(report: Report) -> None:
    """The short command starts `python` (Windows) or `python3` (elsewhere); every hook starts `python` on every system (`HOOK_EXEC`, 1.8.58: Copilot starts it itself, with no shell, and a hook
    entry cannot name one program per system). Each has to run, and the hook's has to be Python 3.9 or later (an old Mac has a Python 2 `python`), not only be found.

    A hook that cannot start counts as a refusal: every tool call is denied (P2, 2026-10-10; Copilot's own log says "spawn python ENOENT")."""
    consequence = say("doctor.interpreter.consequence")
    for name in dict.fromkeys((python_command(), HOOK_EXEC)):
        found = shutil.which(name)
        if not found:
            report.error(say("doctor.interpreter.missing", name=name, consequence=consequence) + ("" if name == python_command() else ". " + say("doctor.interpreter.hook_python")))
            continue
        try:
            result = procrun.run([found, "-c", "import sys; print(1 if sys.version_info >= (3, 9) else 0)"], capture_output=True, text=True, timeout=pace.scaled(INTERPRETER_SECONDS))
            answer = result.stdout.strip()
            problem = "" if result.returncode == 0 and answer == "1" else say("doctor.interpreter.old", name=name) if result.returncode == 0 and answer == "0" else say("doctor.interpreter.exit", code=result.returncode)
        except Exception as error:
            problem = f"{type(error).__name__}"
        if problem:
            report.error(say("doctor.interpreter.broken", name=name, found=found, problem=problem, consequence=consequence) + ("" if name == python_command() else ". " + say("doctor.interpreter.hook_python")))
        else:
            report.ok(say("doctor.interpreter.ok", name=name))


def hook_timeout(root: Path) -> float:
    """The PreToolUse timeout of the hook config, in seconds. The default when the config cannot be read."""
    try:
        path = sorted((root / ".github" / "hooks").glob("*.json"))[0]
        entry = config.read_json(path)["hooks"]["PreToolUse"][0]
        return float(entry.get("timeoutSec") or entry.get("timeout") or DEFAULT_HOOK_TIMEOUT)
    except Exception:
        return float(DEFAULT_HOOK_TIMEOUT)


SCAN_FILE = "doctor-scan.json"  # in .harness/runtime: what the last doctor read of each Copilot record, so that the next one reads only what was added (doctor-split)
SCAN_HEAD = 256  # bytes at the start of a record that must be the same for what was read before to count: a file written anew is read again from its start
SCAN_TAIL = 256  # bytes just before where the last run stopped, that must be the same too: a file cut and written again to a greater length is read from its start
SCAN_VERSION = 2  # of what the cache keeps: a cache of another version (another way of reading) is read again in full
_scan: Dict[str, Dict[str, Any]] = {}  # by root: {"path": the cache file, "old": what it held, "new": what this run read}
_once: Dict[str, Any] = {}  # while `run` runs: the listings and rows several checks use, made once. Outside a run (a check called alone, the board's Acknowledge) nothing is kept


def begin_run() -> None:
    """Forget what an earlier run in this process listed and read (tests call `run` many times), and keep what this one lists until `keep_scan`."""
    _scan.clear()
    _once.clear()
    _once["on"] = True


def once(key: str, make: Callable[[], Any]) -> Any:
    if not _once.get("on"):
        return make()
    if key not in _once:
        _once[key] = make()
    return _once[key]


def own_logs(root: Path) -> List[Tuple[str, Path]]:
    """`session_files(root)`, newest last, listed once in a run: four checks used to list the folder each."""
    return once(f"logs\0{root}", lambda: sorted(session_files(root), key=lambda item: item[1].stat().st_mtime))


def scan_cache(root: Path) -> Dict[str, Any]:
    """What the last run kept of each record it read. A cache that cannot be read is no cache: everything is read from the start, as before."""
    key = str(root)
    if key not in _scan:
        path = root / ".harness" / "runtime" / SCAN_FILE
        try:
            old = config.read_json(path) if path.is_file() else {}
        except Exception:  # noqa: BLE001 - a helper: a broken cache is read again in full
            old = {}
        good = isinstance(old, dict) and old.get("version") == SCAN_VERSION and isinstance(old.get("records"), dict)
        _scan[key] = {"path": path, "old": old if good else {}, "new": {}}
    return _scan[key]


def keep_scan() -> None:
    """Write what this run read (only the records it read: the rest are gone or old). A cache that cannot be written is left: the next run reads in full."""
    from core import state

    _once.clear()
    for cache in list(_scan.values()):
        if not cache["new"]:
            continue
        try:
            state.atomic_write(cache["path"], {"version": SCAN_VERSION, "records": cache["new"]}, compact=True)
        except Exception:  # noqa: BLE001 - a helper never fails doctor
            pass
    _scan.clear()


def read_added(root: Path, kind: str, path: Path, fresh: Callable[[], Dict[str, Any]], step: Callable[[str, Dict[str, Any]], None]) -> Dict[str, Any]:
    """The state `step` built line by line from a Copilot record, read only from where the last run stopped when the file kept its start and grew.
    `fresh()` gives the state of an empty file; `step(line, state)` takes one whole line. A file that shrank, changed its start or cannot be told apart is read from the start."""
    if not _once.get("on"):  # a check called alone (a test): read in full, keep nothing
        state = fresh()
        with path.open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if state.get("done"):
                    break
                step(line, state)
        return state
    cache = scan_cache(root)
    key = f"{kind}\0{path}"
    info = path.stat()
    old = (cache["old"].get("records") or {}).get(key)
    if isinstance(old, dict) and old.get("size") == info.st_size and old.get("mtime") == info.st_mtime_ns and isinstance(old.get("state"), dict) and (old.get("offset") == info.st_size or old["state"].get("done")):
        cache["new"][key] = old  # the file is as the last run left it: not opened
        return old["state"]
    with path.open("rb") as handle:
        head = handle.read(SCAN_HEAD)
        tail = b""
        if isinstance(old, dict) and isinstance(old.get("offset"), int) and 0 < old["offset"] <= info.st_size:
            handle.seek(max(0, old["offset"] - SCAN_TAIL))
            tail = handle.read(min(SCAN_TAIL, old["offset"]))
        if isinstance(old, dict) and old.get("head") == head.hex() and tail and old.get("tail") == tail.hex() and isinstance(old.get("state"), dict):
            if old["state"].get("done"):
                cache["new"][key] = old
                return old["state"]
            state, offset = old["state"], old["offset"]
        else:
            state, offset = fresh(), 0
        handle.seek(offset)
        rest = b""
        for raw in handle:
            if state.get("done"):
                break
            if not raw.endswith(b"\n"):
                rest = raw  # a last line with no line end yet: read for this run's answer, not kept (the next run reads it again, whole or not)
                break
            offset += len(raw)
            step(raw.decode("utf-8", errors="replace"), state)
        handle.seek(max(0, offset - SCAN_TAIL))
        tail = handle.read(min(SCAN_TAIL, offset))
    cache["new"][key] = {"head": head.hex(), "tail": tail.hex(), "offset": offset, "size": info.st_size, "mtime": info.st_mtime_ns, "state": state} if offset else {"head": head.hex(), "tail": "", "offset": 0, "size": -1, "mtime": 0, "state": fresh()}
    if rest and not state.get("done"):
        state = json.loads(json.dumps(state))  # a copy: what is kept stays without the open line
        step(rest.decode("utf-8", errors="replace"), state)
    return state


def session_start(root: Path, path: Path) -> Optional[Tuple[Any, str]]:
    """(doctor-split) `(startTime, cwd)` of a Copilot record as the last run of doctor read it; None when not known (then it is read). Only inside a run."""
    if not _once.get("on"):
        return None
    cache = scan_cache(root)
    found = (cache["old"].get("records") or {}).get(f"start\0{path}")
    if isinstance(found, list) and len(found) == 2 and isinstance(found[1], str):
        cache["new"][f"start\0{path}"] = found
        return found[0], found[1]
    return None


def keep_start(root: Path, path: Path, started: Any, cwd: str) -> None:
    if _once.get("on"):
        scan_cache(root)["new"][f"start\0{path}"] = [started if isinstance(started, str) else None, cwd]


def recent_calls(root: Path) -> List[Dict[str, Any]]:
    """The rows of the newest session logs, oldest first. Read once in a run: two checks use them."""
    def read() -> List[Dict[str, Any]]:
        files = [path for _surface, path in own_logs(root)][-RECENT_LOG_FILES:]
        rows = [row for path in files for row in read_lines(path) if isinstance(row.get("at"), str)]
        return sorted(rows, key=lambda row: row["at"])

    return once(f"rows\0{root}", read)


def days_since(at: str) -> float:
    try:
        return (datetime.now(timezone.utc) - datetime.fromisoformat(at)).total_seconds() / 86400
    except (TypeError, ValueError):
        return 0.0


MAX_RECORD_LINE = 2_000_000  # characters: a longer line of Copilot's record is one bad item, not parsed
SHOWN_CALLS = 5  # kinds of call named in a message
MAX_STARTS = 500  # hook.start rows of preToolUse kept to find the calls of a timed-out one


def start_tools(line: str, starts: Dict[str, List[Tuple[str, str]]]) -> None:
    """(1.8.x, F13) The calls a preToolUse hook was asked about, as `(id, name)` (names only: the arguments can hold secrets), by the id of the invocation. A line that is too long or not understood is one bad item."""
    if len(line) > MAX_RECORD_LINE:
        return
    try:
        data = json.loads(line).get("data") or {}
        names = [(str(call.get("id") or "")[:100], str(call.get("name") or "?")[:40]) for call in (data.get("input") or {}).get("toolCalls") or [] if isinstance(call, dict)]
        key = str(data.get("hookInvocationId") or "")
    except (ValueError, AttributeError, TypeError, RecursionError):
        return
    if key and data.get("hookType") == "preToolUse":
        if len(starts) >= MAX_STARTS:
            starts.pop(next(iter(starts)))
        starts[key] = names


def unanswered_calls(calls: Optional[List[Tuple[str, str]]], output: Any) -> Tuple[List[str], int]:
    """`(names of the calls that got no answer, number of calls refused)` for a timed-out preToolUse invocation. A call was refused when its id is a key of `output` and the value is Copilot's line for a refusal
    (text that begins with "Denied": the refusals the hook processes gave before Copilot stopped waiting). `output` of any other shape than an object, a value that is not such a line, or no known calls, means the call is
    not known to be refused: it counts as one that ran without the gate (unknown is not a pass)."""
    calls = calls or []
    given = output if isinstance(output, dict) else {}
    refused = lambda call: bool(call) and isinstance(given.get(call), str) and given[call].startswith("Denied")  # noqa: E731
    return [name for call, name in calls if not refused(call)], sum(1 for call, _name in calls if refused(call))


def timeout_step(line: str, state: Dict[str, Any]) -> None:
    """One line of a Copilot record for `scan_hook_timeouts`: `state` is `{starts, found}`; `found` holds each hook that timed out as `[kind, seconds, stamp, invocation, tools, refused]`."""
    starts = state["starts"]
    if '"hook.start"' in line and "preToolUse" in line:
        start_tools(line, starts)
        return
    if '"hook.end"' not in line or "imed out" not in line:
        return
    try:
        row = json.loads(line)
        data = row.get("data") or {}
    except ValueError:
        return
    error = data.get("error")
    found = TIMED_OUT.search(str(error.get("message") if isinstance(error, dict) else error or ""))
    if data.get("success") is False and found:
        stamp = row.get("timestamp")
        invocation = str(data.get("hookInvocationId") or "")
        tools, refused = unanswered_calls(starts.get(invocation), data.get("output"))
        state["found"].append([str(data.get("hookType") or "?"), float(found.group(1)), stamp if isinstance(stamp, str) else "", invocation, tools, refused])


def scan_hook_timeouts(root: Path, cached: bool = True) -> Any:
    """(1.8.x, F13) The record of the newest sessions read for hooks that timed out: `(sessions read, limit, counts, older, pre)`, or None when the report of Copilot's record is switched off. `counts` and `older`: the
    number of each hook kind that timed out at or after / before today's limit. `pre`: `[{stamp, at, tools, refused, key}]` for each preToolUse event of `counts`: the time as written, as seconds (None when it cannot be read), its identity (`core/hookack.py`, None when it has none), the names of the
    calls that ran without the gate (those the hook never answered; [] when the calls are not known) and `refused`: how many calls of the invocation the hook had already refused by itself (its own deadline). Raises when the record cannot be read: the caller says so.
    `cached` (doctor-split): a record is read only from where the last run of doctor stopped (`read_added`); the Acknowledge button reads it whole."""
    if not (config.policy_or_empty(root, "task").get("report") or {}).get("copilot_events", True):
        return None
    from core import copilot_events, hookack
    limit = hook_timeout(root)
    sessions = [path.stem for surface, path in reversed(own_logs(root) if cached else sorted(session_files(root), key=lambda item: item[1].stat().st_mtime)) if surface == "vscode"]
    counts: Dict[str, int] = {}
    older: Dict[str, int] = {}
    pre: List[Dict[str, Any]] = []
    read = 0
    fresh = lambda: {"starts": {}, "found": []}  # noqa: E731
    for session in sessions:
        if read >= TIMEOUT_SESSIONS:
            break
        path = copilot_events.events_path(session)
        if path is None:
            continue
        read += 1
        if cached:
            state = read_added(root, "timeouts", path, fresh, timeout_step)
        else:
            state = fresh()
            with path.open(encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    timeout_step(line, state)
        for row in state["found"]:
            if not (isinstance(row, list) and len(row) == 6):
                continue  # a kept row of another shape (a cache written by other code): not counted, and the file is read in full next time
            kind, seconds, stamp, invocation, tools, refused = row
            bucket = counts if seconds >= limit else older
            bucket[kind] = bucket.get(kind, 0) + 1
            if bucket is counts and kind == "preToolUse":
                pre.append({"stamp": stamp, "at": copilot_events.seconds(stamp), "tools": list(tools), "refused": refused, "key": hookack.identity(session, invocation, stamp)})
    return read, limit, counts, older, pre


IDLE_LOOK = 40  # the newest session folders of Copilot looked at to find the newest session of this workspace
IDLE_MS = 150  # a hook that started Python and answered takes longer on any computer; the idle ones took 0-60 ms
IDLE_HOOKS = 2000  # hook rows of one session read
SAYING_HOOKS = ("sessionStart", "userPromptSubmitted")  # the hooks of the harness that always answer with words (the session id)


def copilot_folders() -> Optional[List[Tuple[float, str]]]:
    """Copilot's session folders as `(modified, name)`, newest first, from one listing of its folder in a run (two checks use it); None when the folder cannot be listed.
    A folder's time is when it was made or last got an entry, so a session that began after a time has a folder at least as new."""
    from core import copilot_events

    base = copilot_events.home() / "session-state"
    def listing() -> Optional[List[Tuple[float, str]]]:
        found: List[Tuple[float, str]] = []
        try:
            with os.scandir(base) as entries:
                for entry in entries:
                    try:
                        found.append((entry.stat().st_mtime, entry.name))
                    except OSError:
                        continue
        except OSError:
            return None
        return sorted(found, reverse=True)

    return once(f"copilot\0{base}", listing)


def newest_session_here(root: Path) -> Optional[Path]:
    """The events file of the newest Copilot session whose working folder is this workspace, from Copilot's own folder (not from the hook logs: a session whose hooks never ran has none).
    Only the first line of each of the IDLE_LOOK newest is read."""
    from core import ahp, copilot_events

    found = copilot_folders()
    if found is None:
        return None
    for _at, name in found[:IDLE_LOOK]:
        path = copilot_events.events_path(name)
        if path is None:
            continue
        try:
            with path.open(encoding="utf-8", errors="replace") as handle:
                first = handle.readline(MAX_RECORD_LINE + 1)
            if len(first) > MAX_RECORD_LINE:
                continue
            row = json.loads(first)
            where = ((row.get("data") or {}).get("context") or {}).get("cwd") if row.get("type") == "session.start" else None
        except (OSError, ValueError, AttributeError, RecursionError):
            continue
        if isinstance(where, str) and where and (ahp.same_folder(where, str(root)) or ahp.same_folder(os.path.realpath(where), os.path.realpath(str(root)))):  # /var and /private/var, a link
            return path
    return None


def idle_step(line: str, out: Dict[str, Any]) -> None:
    """One line of a Copilot record for `scan_idle_hooks`. `out` also carries `lines` (lines seen), `rows` (hook rows seen), `starts` and `done` (IDLE_HOOKS hook rows were read: the rest is not)."""
    from core import copilot_events

    number = out["lines"]
    out["lines"] += 1
    if number == 0 and len(line) <= MAX_RECORD_LINE:
        try:
            out["began"] = copilot_events.seconds(json.loads(line).get("timestamp"))
        except (ValueError, AttributeError, RecursionError):
            pass
    if '"hook.start"' not in line and '"hook.end"' not in line:
        return
    out["rows"] += 1
    if out["rows"] > IDLE_HOOKS:
        out["done"] = True
        return
    if len(line) > MAX_RECORD_LINE:
        out["answered"] += 1  # not read: never counted as a hook that did nothing
        return
    try:
        row = json.loads(line)
        data = row.get("data") or {}
        kind, key = row.get("type"), str(data.get("hookInvocationId") or "")
        at = copilot_events.seconds(row.get("timestamp"))
    except (ValueError, AttributeError, RecursionError):
        out["answered"] += 1
        return
    starts = out["starts"]
    if kind == "hook.start":
        starts[key] = at
        return
    if kind != "hook.end":
        return
    if data.get("success") is not True or data.get("output") or data.get("error"):
        out["answered"] += 1
        return
    out["ended"] += 1
    out["gate"] += data.get("hookType") == "preToolUse"
    out["saying"] += data.get("hookType") in SAYING_HOOKS
    began = starts.pop(key, None)
    if at is None or began is None:
        out["answered"] += 1  # no time: not known to be idle
        return
    took = max(0.0, (at - began) * 1000)
    out["slowest"] = took if out["slowest"] is None else max(out["slowest"], took)


def idle_fresh() -> Dict[str, Any]:
    return {"ended": 0, "gate": 0, "slowest": None, "answered": 0, "saying": 0, "began": None, "lines": 0, "rows": 0, "starts": {}, "done": False}


def scan_idle_hooks(path: Path, root: Optional[Path] = None) -> Dict[str, Any]:
    """The hooks of one session as Copilot recorded them: `{ended, gate, slowest, answered, saying, began}`. `ended`: hooks that ended well; `gate`: preToolUse among them; `slowest`: the longest
    in ms (None when no time could be read); `answered`: hooks that ended with an answer, failed or timed out (so something ran); `saying`: sessionStart and userPromptSubmitted hooks that ended;
    `began`: when the session started, seconds since 1970 (None when unreadable). With `root` (doctor-split), only what was added since the last run of doctor is read (`read_added`)."""
    if root is not None:
        out = read_added(root, "idle", path, idle_fresh, idle_step)
    else:
        out = idle_fresh()
        with path.open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                idle_step(line, out)
                if out["done"]:
                    break
    return {key: out[key] for key in ("ended", "gate", "slowest", "answered", "saying", "began")}


def check_hook_idle(report: Report, root: Path) -> None:
    """(1.8.x) Did the hooks do anything in the newest session of this workspace? Since VS Code 1.148 the agent host runs the hooks of a repository only in a folder it holds as trusted;
    in any other, Copilot's record shows every hook "ended" in milliseconds with no answer, the hook log has no line, and every call ran without the gate (Mac, 2026-11-25). Idle means:
    the hooks that always answer with words (sessionStart, userPromptSubmitted) ended without any, no hook answered, failed or timed out, and the slowest took under IDLE_MS. That is an
    error, unless the board declared the workspace trusted after that session began (`core/agenthost.py` trust.json): then it is a record of the past, a warning, until the next chat shows it. Needs `report.copilot_events`."""
    if not (config.policy_or_empty(root, "task").get("report") or {}).get("copilot_events", True):
        return
    from core import agenthost

    try:
        path = newest_session_here(root)
        if path is None:
            return
        found = scan_idle_hooks(path, root)
    except Exception as error:  # noqa: BLE001 - a record that cannot be read is said, not taken for fine
        report.warn(say("doctor.hook.timeouts_unreadable", error=" ".join(str(error).split())[:200]))
        return
    if not found["ended"] and not found["answered"]:
        return  # no hook was called yet in it: nothing to say
    idle = found["saying"] > 0 and not found["answered"] and found["slowest"] is not None and found["slowest"] < IDLE_MS
    if not idle:
        report.ok(say("doctor.hook.idle_none"))
        return
    text = say("doctor.hook.idle", n=found["ended"], ms=IDLE_MS, gate=found["gate"])
    trust = agenthost.read_trust(root)
    if trust is not None and trust["state"] == "declared" and found["began"] is not None and trust["at"] > found["began"]:
        report.warn(say("doctor.hook.idle_before", text=text))  # a plain warning: the board lists it with doctor's notes; Enter stays open, the next chat is the proof
    else:
        report.error(text)


def can_acknowledge(event: Dict[str, Any], now: Optional[float] = None) -> bool:
    """An event the person can acknowledge has an identity and a time that can be read and is not in the future (an event "from tomorrow" is treated as one whose time cannot be read: always an error)."""
    from core import hookack

    return bool(event.get("key")) and event["at"] is not None and not hookack.in_future(event["at"], now)


def split_acknowledged(root: Path, pre: List[Dict[str, Any]], now: Optional[float] = None) -> Any:
    """`(events not acknowledged, events acknowledged)`. An event is acknowledged only when it can be acknowledged and its identity is in the set the person stored; no acknowledgement, a broken
    one, an old one (a time only), a future one and an event nobody was shown leave the event unacknowledged (pass is strict)."""
    from core import hookack

    ids = hookack.acked_ids(root, now)
    seen = [event for event in pre if ids and can_acknowledge(event, now) and event["key"] in ids]
    return [event for event in pre if event not in seen], seen


def when_of(event: Dict[str, Any]) -> str:
    stamp = str(event.get("stamp") or "")
    return stamp[:19].replace("T", " ") + " UTC" if stamp.endswith("Z") and len(stamp) >= 19 else (stamp or "?")


def newest_of(events: List[Dict[str, Any]]) -> Dict[str, Any]:
    return max((event for event in events if event["at"] is not None), key=lambda event: event["at"], default={})


def calls_of(events: List[Dict[str, Any]]) -> str:
    """The calls that ran without the gate, as `view 10, edit 2` (names only). Words for a record that does not say."""
    named: Dict[str, int] = {}
    for event in events:
        for name in event["tools"]:
            named[name] = named.get(name, 0) + 1
    if not named:
        return say("doctor.hook.calls_unknown")
    ordered = sorted(named.items(), key=lambda item: (-item[1], item[0]))
    return ", ".join(f"{name} {count}" for name, count in ordered[:SHOWN_CALLS]) + (f" (+{len(ordered) - SHOWN_CALLS} more)" if len(ordered) > SHOWN_CALLS else "")


def ungated_calls(event: Dict[str, Any]) -> int:
    """The calls of one timed-out preToolUse event that ran without the gate: those the hook never answered. An event whose calls are all known and all answered is 0; one whose calls are not known (or none answered and none known) is at least 1: unknown is not a pass."""
    if event["tools"]:
        return len(event["tools"])
    return 0 if int(event.get("refused") or 0) > 0 else 1


def check_hook_timeouts(report: Report, root: Path, now: Optional[float] = None) -> None:
    """(1.8.48) The hooks Copilot stopped waiting for, from its own record of the newest sessions (`hook.end` with `HookTimeoutError`). A preToolUse hook that timed out is a call
    the gate never judged: Copilot ran it. The hook log cannot show this: a hook that was given up on still writes its line, later. Timeouts under an older, shorter limit are
    a warning (they were before the limit was raised); under the limit of today's config, an error when a preToolUse hook timed out, else a warning (1.8.52: the other hooks decide nothing, so no call ran ungated). Needs `report.copilot_events`. (1.8.x, F13) The person can acknowledge the preToolUse events they have seen
    (`core/hookack.py`): those, and only those the person was shown, are a warning that still names the time and the calls; any other, one whose time cannot be read and one from the future, is an error."""
    try:
        found = scan_hook_timeouts(root)
        if found is None:
            return
        read, limit, counts, older, pre = found
        fresh, seen = split_acknowledged(root, pre, now)
    except Exception as error:  # noqa: BLE001 - a record that cannot be read is said, not taken for none
        report.warn(say("doctor.hook.timeouts_unreadable", error=" ".join(str(error).split())[:200]))
        return
    if not read:
        return
    if seen:  # a record of the past that the person has looked at: still said, with its time and calls, never OK
        counts["preToolUse"] -= len(seen)
        if not counts["preToolUse"]:
            del counts["preToolUse"]
        report.topic = "hooks"  # the board's own run marks this `[WARN:hooks]`: it shows it by the Enter button, not in the count of the company's notes
        report.warn(say("doctor.hook.timeouts_acked", n=len(seen), when=when_of(newest_of(seen)), calls=calls_of(seen)))
        report.topic = ""
    ask = hook_ack_words(fresh, now)
    shown = lambda found: ", ".join(f"{kind} {count}" for kind, count in sorted(found.items()))  # noqa: E731
    ran = sum(ungated_calls(event) for event in fresh) if fresh else counts.get("preToolUse", 0)
    if counts.get("preToolUse") and ran:  # a call ran without the gate
        refused = sum(int(event.get("refused") or 0) for event in fresh)
        by_itself = say("doctor.hook.timeouts_refused", refused=refused) if refused else ""
        report.error(say("doctor.hook.timeouts", sessions=read, seconds=f"{limit:.0f}", counts=shown(counts), gate=ran, late=late_start_words(root), refused=by_itself) + ask)
    elif counts.get("preToolUse"):  # every call of every timed-out invocation was refused by the hook itself before Copilot stopped waiting: none ran ungated, the hook is still too slow
        report.warn(say("doctor.hook.timeouts_refused_all", sessions=read, seconds=f"{limit:.0f}", counts=shown(counts)))
    elif counts:  # (1.8.52) another hook only records or adds words: Copilot went on without them, and no call passed the gate unjudged. The board's red "cannot work" box was wrong for it (work PC, 2026-11-24)
        report.warn(say("doctor.hook.timeouts_record", sessions=read, seconds=f"{limit:.0f}", counts=shown(counts)))
    elif older:
        report.warn(say("doctor.hook.timeouts_older", sessions=read, seconds=f"{limit:.0f}", counts=shown(older)))
    elif seen:
        pass  # the warning above is the line: not an OK next to it
    else:
        report.ok(say("doctor.hook.timeouts_none", sessions=read, seconds=f"{limit:.0f}"))
    if fresh and ran and os.environ.get(TOPICS) and all(can_acknowledge(event, now) for event in fresh) and len(fresh) <= MAX_ACK:  # the board's own run: the identities to hand back with the Acknowledge button (an event that cannot be acknowledged keeps the button away)
        report.mark("hook-timeouts " + json.dumps(sorted({event["key"] for event in fresh}), separators=(",", ":")))


def stage_of(row: Dict[str, Any], key: str) -> Optional[float]:
    """A stage time `t[key]` (milliseconds) of a hook row, or None when it is not a number."""
    stages = row.get("t")
    value = stages.get(key) if isinstance(stages, dict) else None
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def late_start_words(root: Path) -> str:
    """(hook concurrency) The end of the error about calls that ran without the gate: how many hook rows of the recent sessions began `hookdeadline.LIMIT` seconds (600) or more after Copilot started them (`t.pre`), the hook processes that were too late for the deadline. "" when none or the rows cannot be read."""
    try:
        late = sum(1 for row in recent_calls(root) if (stage_of(row, "pre") or 0.0) >= LATE_START_MS)
    except Exception:  # noqa: BLE001 - the error stands without it
        return ""
    return say("doctor.hook.timeouts_late", late=late, seconds=hookdeadline.LIMIT) if late else ""


def hook_ack_words(fresh: List[Dict[str, Any]], now: Optional[float] = None) -> str:
    """The end of the error line for preToolUse events nobody acknowledged: when and which calls ran without the gate, and how to acknowledge. The board's run says it with its button, no command."""
    if not fresh:
        return ""
    readable = any(event["at"] is not None for event in fresh)
    out = say("doctor.hook.timeouts_when", when=when_of(newest_of(fresh)) if readable else "?", calls=calls_of(fresh))
    if readable and all(can_acknowledge(event, now) for event in fresh) and len(fresh) <= MAX_ACK:  # only events with a time can be acknowledged: the others stay an error, and the line does not offer what would not help
        out += " " + say("doctor.hook.timeouts_ack.board" if os.environ.get(TOPICS) else "doctor.hook.timeouts_ack")
    return out


def acknowledge_hooks(root: Path, shown: Optional[List[str]] = None, via: str = "", now: Optional[float] = None) -> Dict[str, Any]:
    """(1.8.x, F13) The person has seen the preToolUse hooks Copilot stopped waiting for: store the identity of each one (`core/hookack.py`). `{until, n, unread, events, path}`; `until` is "" when there is
    nothing to acknowledge (nothing is stored). `shown`: the identities the person's page showed; an event in the record now that the page did not show raises ValueError (the person has not seen it) and nothing is
    stored; only the events shown are stored. `None` (the terminal): the events found in this run, which the caller prints. `events`: the events stored by this call. `unread`: the events that cannot be
    acknowledged (no readable time or identity, or from the future): they stay errors. Raises OSError when the file cannot be written."""
    from core import hookack

    found = scan_hook_timeouts(root, cached=False)
    pre = found[4] if found else []
    fresh, _seen = split_acknowledged(root, pre, now)
    able = [event for event in fresh if can_acknowledge(event, now)]
    unread = len(pre) - len(able) - len(_seen)
    if shown is not None:
        asked = set(shown)
        missed = [event for event in able if event["key"] not in asked]
        if missed:
            raise ValueError(say("doctor.hook.accept_newer", when=when_of(newest_of(missed))))
        able = [event for event in able if event["key"] in asked]
    if not able:
        return {"until": "", "n": 0, "unread": unread, "events": [], "path": ""}
    if len(able) > hookack.MAX_EVENTS:  # the file keeps the newest MAX_EVENTS: say (and count) only what is really stored; the older ones stay errors
        able = sorted(able, key=lambda event: event["at"])[-hookack.MAX_EVENTS:]
    done = hookack.acknowledge(root, [{"id": event["key"], "at": event["at"]} for event in able], via, now)
    return {"until": newest_of(able)["stamp"], "n": len(able), "unread": unread, "events": able, "path": done["path"]}


def check_hook_python(report: Report, found: Optional[str] = None, windows: Optional[bool] = None) -> None:
    """(1.8.58) On Windows, Copilot's `exec` runs only .exe and .com programs, and `shutil.which` also finds a `.bat`, `.cmd` or `.ps1`: a `python` that is one of those is found here and not by the hook, which then does not start. `found` and
    `windows` are given by the tests (the Mac has no PATHEXT)."""
    windows = (sys.platform == "win32") if windows is None else windows
    if not windows:
        return
    found = shutil.which(HOOK_EXEC) if found is None else found
    if found and found.lower().endswith(SCRIPT_SUFFIXES):
        report.warn(say("doctor.hook.python_script", found=found, kind=Path(found).suffix.lower()))


def _stamp(at: Any) -> Optional[datetime]:
    try:
        moment = datetime.fromisoformat(str(at).replace("Z", "+00:00"))
        return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def check_hooks_ran(report: Report, root: Path, registry: Dict[str, Any], now: Optional[datetime] = None) -> None:
    """(1.8.58, red team F6) A session whose Copilot record shows tool calls and for which the harness has no hook row at all: the hooks did not run in it (a Copilot that ignores `exec`, VS Code's Local mode), so no call of it was
    judged. The newest `NEVER_RAN_SESSIONS` sessions that Copilot ran in this folder, started after the hook configuration was last written."""
    entry = registry["modules"].get("observe")
    if entry is None or not entry["enabled"]:
        return
    try:
        if not (config.policy_or_empty(root, "task").get("report") or {}).get("copilot_events", True):
            return
        from core import copilot_events
        now = now or datetime.now(timezone.utc)
        floor = now - timedelta(days=NEVER_RAN_DAYS)
        configs = sorted((root / ".github" / "hooks").glob("*.json"))
        if configs:
            floor = max(floor, datetime.fromtimestamp(max(item.stat().st_mtime for item in configs), timezone.utc))
        here = os.path.normcase(os.path.realpath(str(root)))
        logged = {safe_name(item.stem) for _surface, item in own_logs(root)}
        # doctor-split: only folders as new as the floor (less a day): a folder is at least as new as the session it holds. Before, every session folder Copilot ever made was listed and opened
        early = floor.timestamp() - FOLDER_MARGIN
        names = [name for at, name in (copilot_folders() or []) if at >= early]
        base = copilot_events.home() / "session-state"
        folders = sorted((path for path in (base / name / copilot_events.FILE_NAME for name in names) if path.is_file()), key=lambda item: item.stat().st_mtime, reverse=True)
        read, silent = 0, []
        for item in folders:
            if read >= NEVER_RAN_SESSIONS:
                break
            started, cwd, tools, scanned = None, "", False, 0
            known = session_start(root, item)  # (doctor-split) the start of a record never changes: one of another folder is not opened again
            if known is not None and (not known[1] or os.path.normcase(os.path.realpath(known[1])) != here):
                continue
            with item.open(encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    scanned += len(line)
                    if started is None and '"session.start"' in line:
                        try:
                            data = json.loads(line).get("data") or {}
                        except ValueError:
                            break
                        started, cwd = _stamp(data.get("startTime")), str((data.get("context") or {}).get("cwd") or "")
                        keep_start(root, item, data.get("startTime"), cwd)
                        if started is None or started < floor or not cwd or os.path.normcase(os.path.realpath(cwd)) != here:
                            break
                    if '"tool.execution_start"' in line:
                        tools = True
                        break
                    if scanned > NEVER_RAN_SCAN_BYTES:
                        break
            if started is None or started < floor or not cwd or os.path.normcase(os.path.realpath(cwd)) != here:
                continue
            read += 1
            if tools and safe_name(item.parent.name) not in logged:
                silent.append(item.parent.name)
    except Exception as error:  # noqa: BLE001 - a record that cannot be read is said, not taken for clean
        report.warn(say("doctor.hook.ran_unreadable", error=" ".join(str(error).split())[:200]))
        return
    if silent:
        report.error(say("doctor.hook.never_ran", count=len(silent), sessions=read, ids=", ".join(name[:8] for name in silent)))
    elif read:
        report.ok(say("doctor.hook.ran_ok", sessions=read))


def launcher_files(root: Path) -> List[Path]:
    return [root / ".harness" / "bin" / name for name in ("harness", "harness.cmd")]


def same_launcher(found: Path, root: Path) -> bool:
    """A copy of this repository's launcher (a fixed folder in PATH holds one): the same name, the same bytes."""
    mine = root / ".harness" / "bin" / found.name
    try:
        return found.name in ("harness", "harness.cmd") and mine.is_file() and found.read_bytes() == mine.read_bytes()
    except OSError:
        return False


def check_short_command(report: Report, root: Path) -> None:
    """Every command an agent is told to run starts with `harness`: it has to be in PATH (a required setup step)."""
    found = shutil.which(cli_command())
    if not found:
        folder = root / ".harness" / "bin"
        report.error(say("doctor.short.missing", folder=folder, launcher=folder / "harness"))
        return
    try:
        resolved = Path(found).resolve()
        mine = any(resolved == path.resolve() for path in launcher_files(root))
    except OSError:
        resolved, mine = Path(found), False
    if mine:
        report.ok(say("doctor.short.ok", found=found))
    elif same_launcher(resolved, root):
        report.ok(say("doctor.short.copy", found=found))
    else:
        report.warn(say("doctor.short.other", resolved=resolved))


def accepted_unchanged(root: Path) -> Set[str]:
    """(doctor-split) The guardrail files that are as the person accepted them (`integrity.py`), by their path from the root: such a file exists, and is what was accepted.
    Empty when no list was accepted or it cannot be read: then every file is looked at as before. Worked out once in a run."""
    def find() -> Set[str]:
        try:
            import integrity

            listed = integrity.read(root)
            if not listed:
                return set()
            changed = {line.rsplit(" (", 1)[0] for line in integrity.changes(root, listed)}
            return {name for name in (listed.get("files") or {}) if name not in changed}
        except Exception:  # noqa: BLE001 - not known: every file is looked at
            return set()

    return once(f"accepted\0{root}", find)


def check_files(report: Report, root: Path, owner: str, files: List[str]) -> None:
    same = accepted_unchanged(root)  # (doctor-split) integrity has already seen these: they exist
    missing = [name for name in files if name not in same and not (root / name).exists()]
    for name in missing:
        report.error(say("doctor.files.missing", owner=owner, name=name))
    if not missing:
        report.ok(say("doctor.files.ok", owner=owner, count=len(files)))


def interpreter_problems(entry: Dict[str, Any]) -> List[str]:
    """(1.8.58) A hook entry starts `python` itself (`exec`); it may not carry a shell command too. Copilot does not pick one of the two: it skips the whole entry with one line in its own log, so the gate
    would not run at all (found on the Mac, 2026-11-24). Nor is there an `exec` per system: `windows`/`osx`/`linux` only replace `command`."""
    return [say("doctor.hookcfg.shell_key", key=key) for key in SHELL_KEYS if key in entry]


def matcher_problem(report: Report, name: str, event: str, entry: Dict[str, Any]) -> None:
    """(hook speed) The `matcher` of an entry. Only PostToolUse may have one, and it is exactly what `core/postmatch.py` derives from tool_kinds.json: the tools something is done after. PreToolUse and the other events have none: the gate must
    see every call. A PostToolUse entry with no matcher works, only slower (a process for every call, also for a skill or a web fetch): a warning. A different one is an error: a tool missing from it gets no post hook, and what is done after a
    write, a command or a reviewer's answer is lost."""
    given = postmatch.configured(entry)
    if event.lower() != postmatch.EVENT.lower():
        if "matcher" in entry:
            report.error(say("doctor.hookcfg.matcher_other", name=name, event=event))
        return
    try:
        wanted = postmatch.matcher()
    except Exception as error:  # noqa: BLE001 - tool_kinds.json is checked by check_tool_kinds; this says only that the matcher cannot be compared
        report.error(say("doctor.hookcfg.matcher_unknown", name=name, event=event, error=" ".join(str(error).split())[:200]))
        return
    if "matcher" not in entry:
        report.warn(say("doctor.hookcfg.matcher_missing", name=name, event=event, matcher=wanted))
    elif given != wanted:
        report.error(say("doctor.hookcfg.matcher_wrong", name=name, event=event, got=given if given is not None else json.dumps(entry.get("matcher")), matcher=wanted))
    else:
        report.ok(say("doctor.hookcfg.matcher_ok", event=event, count=len(postmatch.names())))


def configured_post_matcher(root: Path) -> Optional[str]:
    """The `matcher` of the PostToolUse entry of the hook configuration, or None (no configuration, none readable, no matcher)."""
    directory = root / ".github" / "hooks"
    for path in sorted(directory.glob("*.json")) if directory.is_dir() else []:
        try:
            for entry in config.read_json(path)["hooks"][postmatch.EVENT]:
                found = postmatch.configured(entry)
                if found:
                    return found
        except Exception:  # noqa: BLE001 - check_hook_config says what is wrong with the file
            continue
    return None


def check_post_matcher(report: Report, root: Path, rows: Optional[List[Dict[str, Any]]] = None) -> None:
    """(hook speed) A PreToolUse row of the hook log whose tool is of a kind something is done after, but whose name the `matcher` of PostToolUse does not match: the post hook is not started for it, so what is done after it is lost
    (a new tool name that the matcher does not list yet). The names are said. No matcher, or none that is a valid expression: nothing to compare (check_hook_config says the latter)."""
    try:
        text = configured_post_matcher(root)
        if not text:
            return
        pattern = re.compile(text)
        kinds = set(postmatch.kinds())
        found = recent_calls(root) if rows is None else rows
    except Exception:  # noqa: BLE001 - a log that cannot be read is check_hook_activity's to say
        return
    counts: Dict[str, int] = {}
    for row in found:
        name = row.get("tool_name")
        if row.get("event") == "PreToolUse" and row.get("tool_kind") in kinds and isinstance(name, str) and name and not pattern.search(name):
            counts[name] = counts.get(name, 0) + 1
    if counts:
        shown = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        names = ", ".join(f"{name} ({count})" for name, count in shown[:UNMATCHED_SHOWN]) + (f" (+{len(shown) - UNMATCHED_SHOWN} more)" if len(shown) > UNMATCHED_SHOWN else "")
        report.warn(say("doctor.hook.post_unmatched", names=names, matcher=postmatch.matcher()))


EXTENSION_DIR = ".github/extensions/harness"
EXTENSION_FILES = ("extension.mjs", "hooks.mjs")


def check_extension(report: Report, root: Path) -> None:
    """(hook extension) The Copilot extension that answers the hooks in one long-lived process: both files are there and are as the person accepted them (`integrity.py` lists them like the hook files). Node is not looked for: the
    host that loads the extension brings its own. An error when a file is missing or changed: the extension is a guardrail file, and without it a board chat does not start."""
    missing = [f"{EXTENSION_DIR}/{name}" for name in EXTENSION_FILES if not (root / EXTENSION_DIR / name).is_file()]
    if missing:
        report.error(say("doctor.extension.missing", files=", ".join(missing)))
        return
    try:
        import integrity
        listed = integrity.read(root)
        changed = [name for name in (integrity.changes(root, listed) if listed else []) if name.startswith(EXTENSION_DIR + "/")]  # each is `path (changed)`, `path (new)` or `path (missing)`
    except Exception as error:  # noqa: BLE001 - check_integrity says that the list cannot be read
        report.warn(say("doctor.extension.unchecked", error=" ".join(f"{type(error).__name__}: {error}".split())[:200]))
        return
    if changed:
        report.error(say("doctor.extension.changed", files=", ".join(changed)))
    else:
        report.ok(say("doctor.extension.ok", count=len(EXTENSION_FILES)))


def check_extension_chats(report: Report, root: Path) -> None:
    """(hook extension, stage 2) The table the board's hook service writes (`.harness/runtime/presence.json`): which chats of the board have an extension process connected, and which lost it (and when and why). Nothing when the file is
    absent, unreadable or left by a board that is no longer running: no board, nothing to say. A chat whose extension is gone has its calls held by the board, so it is a warning for each."""
    try:
        import hookclient
        found = json.loads((root / ".harness" / "runtime" / "presence.json").read_text(encoding="utf-8"))
        sessions = found.get("sessions") if isinstance(found, dict) else None
        if not isinstance(sessions, dict) or hookclient.lookup(found.get("pid"))[1] == "dead":
            return
        names: Dict[str, str] = {}
        try:
            from core import tasks
            for task in tasks.folders(root):
                data = tasks.read(root, task)
                if data and data.get("session_id"):
                    names[str(data["session_id"])] = str(data.get("name") or task)
        except Exception:  # noqa: BLE001 - a name is a help: the session id is shown instead
            pass
        connected = 0
        for session in sorted(sessions):
            record = sessions[session]
            if not isinstance(record, dict):
                continue
            if record.get("state") == "connected":
                connected += 1
            elif record.get("state") == "gone":
                since = record.get("since")
                when = datetime.fromtimestamp(since, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC") if isinstance(since, (int, float)) and not isinstance(since, bool) else "?"
                report.warn(say("doctor.extension.gone", chat=names.get(session) or session, when=when, why=str(record.get("why") or "?")))
        report.ok(say("doctor.extension.chats", n=connected))
    except Exception:  # noqa: BLE001 - a helper: no file, or one that cannot be read, says nothing
        return


def check_hook_config(report: Report, root: Path, registry: Dict[str, Any]) -> None:
    directory = root / ".github" / "hooks"
    configs = sorted(directory.glob("*.json")) if directory.is_dir() else []
    if not configs:
        report.error(say("doctor.hookcfg.none"))
        return
    if len(configs) > 1:
        names = ", ".join(path.name for path in configs)
        report.error(say("doctor.hookcfg.many", count=len(configs), names=names))
    configured: Set[str] = set()
    for path in configs:
        try:
            data = config.read_json(path)
            hooks = data["hooks"]
        except Exception as error:
            report.error(say("doctor.hookcfg.unparsable", name=path.name, error=error))
            continue
        for event, entries in hooks.items():
            configured.add(next((name for name, key in CONFIG_KEYS.items() if key == event), event))
            for entry in entries:
                limit = entry.get("timeoutSec") or entry.get("timeout")
                if not isinstance(limit, (int, float)) or isinstance(limit, bool) or limit < MIN_HOOK_TIMEOUT:
                    report.error(say("doctor.hookcfg.timeout_low", name=path.name, event=event, seconds=limit if limit is not None else "-", least=MIN_HOOK_TIMEOUT))
                if entry.get("exec") != HOOK_EXEC or entry.get("args") != HOOK_ARGS or entry.get("cwd") != ".":
                    report.error(say("doctor.hookcfg.wrong_entry", name=path.name, event=event, entry=f"exec {HOOK_EXEC} {' '.join(HOOK_ARGS)}, cwd ."))
                for problem in interpreter_problems(entry):
                    report.error(say("doctor.hookcfg.problem", name=path.name, event=event, problem=problem))
                matcher_problem(report, path.name, event, entry)
    needed: Set[str] = set(TRACKED_EVENTS)
    for name, entry in registry["modules"].items():
        if entry["enabled"] and entry["status"] != "retired":
            needed.update(entry["events"])
    for event in sorted(needed - configured):
        report.error(say("doctor.hookcfg.event_missing", event=event))
    for event in sorted(configured - needed):
        report.warn(say("doctor.hookcfg.event_unused", event=event))
    if configured >= needed:
        report.ok(say("doctor.hookcfg.ok", count=len(configured & needed)))


HOOK_START_CONSEQUENCE = {"launch.py": "doctor.hookstart.launch", "hookdeadline.py": "doctor.hookstart.deadline", "hook.py": "doctor.hookstart.hook"}


def check_hook_start(report: Report, root: Path) -> None:
    """(1.7.38, C13 FR2 4) The files the hook starts from, `launch.py`, `hookdeadline.py` and `hook.py`, can be compiled. A syntax error in `hook.py` made the hook exit with no answer; the launcher now refuses commands and writes in its place,
    and this says which file and line so that the person can put it back. (hook concurrency) `hookdeadline.py` is the same: the launcher cannot load it and refuses in its place. A fault in `launch.py` itself cannot be covered: Copilot cannot start it."""
    folder = root / ".harness" / "engine"
    bad = 0
    for name in ("launch.py", "hookdeadline.py", "hook.py"):
        try:
            compile((folder / name).read_text(encoding="utf-8-sig"), str(folder / name), "exec")
        except SyntaxError as error:
            bad += 1
            report.error(say("doctor.hookstart.broken", file=f".harness/engine/{name}", line=error.lineno or 0, error=" ".join(str(error.msg).split()), consequence=say(HOOK_START_CONSEQUENCE[name])))
        except (OSError, ValueError) as error:
            bad += 1
            report.error(say("doctor.hookstart.unreadable", file=f".harness/engine/{name}", error=" ".join(str(error).split())[:200], consequence=say(HOOK_START_CONSEQUENCE[name])))
    if not bad:
        report.ok(say("doctor.hookstart.ok"))


def check_messages(report: Report) -> None:
    """(1.7.38, C13 FR2 10) The two message tables can be read. A table that cannot be read leaves the other language to speak for it (an English user is told the rules in Chinese): an error naming the file and the fault."""
    bad = 0
    for language in messages.LANGUAGES:
        path = messages.table_path(language)
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(data, dict) or not data:
                raise ValueError("it is not a table of messages")
        except (OSError, ValueError) as error:
            bad += 1
            report.error(say("doctor.messages.unreadable", file=f".harness/engine/core/{path.name}", error=" ".join(str(error).split())[:200]))
    if not bad:
        report.ok(say("doctor.messages.ok"))


def check_module(report: Report, root: Path, name: str, entry: Dict[str, Any]) -> None:
    if entry["status"] == "retired":
        return
    check_files(report, root, say("doctor.module.owner", name=name), entry["files"])
    try:
        module = importlib.import_module(f"modules.{name}")
        if not callable(getattr(module, "handle", None)):
            raise AttributeError(say("doctor.module.no_handle"))
    except Exception as error:
        (report.error if entry["enabled"] else report.warn)(say("doctor.module.unloadable", name=name, error=error))
        return
    report.ok(say("doctor.module.loadable", name=name))
    policy_name = getattr(module, "POLICY_NAME", None)
    if policy_name:
        try:
            module.validate_policy(config.load_policy(root, policy_name))
            report.ok(say("doctor.policy.ok", name=policy_name))
        except Exception as error:
            diagnose = getattr(module, "diagnose", None)
            readable = True
            if policy_name == "gate" and callable(diagnose):  # 1.7.38 (C13 F2c): a policy the gate cannot read (it runs on its built-in copy then): which file, what is wrong, and what the gate does meanwhile
                try:
                    module.validate_policy(config.load_policy(root, policy_name), floor=False)
                except Exception:  # noqa: BLE001
                    readable = False
            if not readable:
                file, problem = diagnose(root, error)
                report.error(say("doctor.gate.policy_bad", file=file, error=problem))
            else:
                report.error(say("doctor.policy.bad", name=policy_name, error=error))


def check_unseen(report: Report, root: Path) -> None:
    """Tools and shapes the gate met and could not place. Newest last; the list is short because each is kept once."""
    found = unseen.read(root)
    if not found:
        return
    for surface in sorted({item.get("surface", "") for item in found}):
        rows = [item for item in found if item.get("surface", "") == surface]
        items = "; ".join(f"{item.get('tool')} ({item.get('kind')}: {item.get('shape')})" for item in rows[-UNSEEN_SHOWN:])
        report.warn(say("doctor.unseen.tools", count=len(rows), surface=surface, items=items))


def check_logs(report: Report, root: Path, registry: Dict[str, Any]) -> None:
    """Nothing deletes the session logs by itself. Say so when there are many, and name the command."""
    entry = registry["modules"].get("observe")
    if entry is None or not entry["enabled"]:
        return
    try:
        limit = config.load_policy(root, "observe")["warn_session_files"]
    except Exception:
        return  # the policy check of the module reports a broken file
    base = root / ".harness" / "runtime" / "logs"
    count = len(own_logs(root))
    if count > limit:
        report.warn(say("doctor.logs.many", count=count, limit=limit))
    if (base / "hook-calls.jsonl").exists():
        report.warn(say("doctor.logs.old_file"))


def check_output(report: Report, root: Path) -> bool:
    """How the CLI prints Chinese here. Returns True when the raw UTF-8 sample line should be printed too."""
    try:
        section = config.load_policy(root, output.POLICY_NAME)["output"]
        raw = section["encoding"]
        shape = section.get("format", output.AUTO)
    except Exception as error:
        report.error(say("doctor.output.unreadable", error=error))
        return False
    if raw not in output.CHOICES:
        report.error(say("doctor.output.bad_choice", raw=raw, choices=messages.joined(output.CHOICES)))
    if shape not in output.FORMATS:
        report.error(say("doctor.output.bad_format", raw=shape, choices=messages.joined(output.FORMATS)))
    facts = output.facts()
    pages = facts["code_pages"]
    where = say("doctor.output.terminal") if facts["terminal"] else say("doctor.output.pipe")
    shown = say("doctor.output.shown", stdout=facts["stdout_encoding"], where=where, preferred=facts["preferred"])
    if pages:
        shown += say("doctor.output.pages", console=pages["console_output"], ansi=pages["ansi"])
    shown += say("doctor.output.setting", setting=output.setting(root))
    if output.shows(output.SAMPLE, facts["stdout_encoding"]):
        replaced = output.REPLACED.get("stdout", "")
        report.ok(shown + (say("doctor.output.replaced", replaced=replaced) if replaced else ""))
        report.ok(say("doctor.output.sample.back" if replaced else "doctor.output.sample", sample=output.SAMPLE))
        return False
    report.warn(shown + say("doctor.output.cannot"))
    return True


def print_utf8_sample() -> None:
    """One line as raw UTF-8 bytes, whatever the stream encoding is: it shows what UTF-8 output would look like here.

    The advice is in that line too: a person who can read it is a person for whom UTF-8 works.
    """
    text = say("doctor.output.utf8_sample", sample=output.SAMPLE)
    try:
        sys.stdout.flush()
        sys.stdout.buffer.write(text.encode("utf-8"))
        sys.stdout.buffer.flush()
    except Exception:  # noqa: BLE001 - a sample line must not fail doctor
        pass


def check_language(report: Report, raw: Any) -> None:
    """Which language the engine speaks and where that comes from. A value it does not know falls back to the default."""
    if raw is not None and raw not in messages.LANGUAGES:
        report.error(say("doctor.language.bad", raw=raw, choices=messages.joined(messages.LANGUAGES), default=messages.DEFAULT_LANGUAGE))
    source = "env" if os.environ.get(messages.ENVIRONMENT, "").strip().lower() in messages.LANGUAGES else "policy" if raw in messages.LANGUAGES else "default"
    report.ok(say("doctor.language.ok", language=messages.language(), source=say(f"doctor.language.source.{source}")))


def check_user(report: Report, root: Path) -> None:
    try:
        policy = config.load_policy(root, user.POLICY_NAME)
    except Exception as error:
        report.error(say("doctor.user.unreadable", error=error))
        return
    raw = policy.get("name", "")
    check_language(report, policy.get("language"))
    if not isinstance(raw, str):
        report.error(say("doctor.user.name_type"))
        return
    found = user.who(root)
    if found["source"] == "none":
        report.warn(say("doctor.user.unknown"))
    else:
        report.ok(say("doctor.user.name", name=found["name"], source=found["source"]))


def _connection_fault_names(root: Path) -> set:
    try:
        from core import connections

        return {str(item["file"]) for item in connections.faults(root)}
    except Exception:  # noqa: BLE001 - doctor says it in its own check
        return set()


def check_overrides(report: Report, root: Path) -> None:
    """Each `<name>.company.json` (the company pack) and `<name>.override.json` (the person's): a layer that merges onto an existing policy, and what it changed."""
    directory = policies_dir(root)
    found = sorted(path for suffix in config.LAYERS for path in directory.glob("*" + suffix)) if directory.is_dir() else []
    if not found:
        report.ok(say("doctor.override.none"))
        return
    for path in found:
        suffix = next(item for item in config.LAYERS if path.name.endswith(item))
        name = path.name[: -len(suffix)]
        if any(layer[:-5] in name for layer in config.LAYERS) or not (directory / f"{name}.json").exists():
            report.error(say("doctor.override.orphan", file=path.name, name=name))
            continue
        try:
            base = config.read_json(directory / f"{name}.json")
            override = config.read_json(path)
            config.deep_merge(base, override)
        except Exception as error:
            if name == "connections" and _connection_fault_names(root) & {path.name, f"{name}*.json"}:
                continue  # (1.7.38, C13 FR 15) the connection list error below says the same, with what it holds: one error for one fault, not two
            report.error(say("doctor.override.unmergeable", file=path.name, name=name, error=error))
            continue
        touched = config.changes(base, override)
        report.ok(say("doctor.override.summary", file=path.name, count=len(touched), name=name))
        for where, how, size in touched:
            if how == "replaced" and size:
                report.warn(say("doctor.override.replaced", file=path.name, where=where, size=size, key=where.split(".")[-1]))
            else:
                report.ok(say("doctor.override.item", where=where, how=say(f"doctor.override.how.{how}")))


def front_matter(text: str) -> Dict[str, str]:
    front = re.match(r"^---\s*\n(.*?)\n---\s*\n?", text, re.DOTALL)
    if not front:
        return {}
    pairs = (line.split(":", 1) for line in front.group(1).splitlines() if ":" in line)
    return {key.strip(): value.strip().strip("'\"") for key, value in pairs}


def body_of(text: str) -> str:
    return re.sub(r"^---\s*\n.*?\n---\s*\n?", "", text, count=1, flags=re.DOTALL).strip()


def kb_instruction_files(root: Path) -> List[Path]:
    """Instruction files that have text and are about the knowledge base: named after it, or naming its folder."""
    directory = root / ".github" / "instructions"
    found = []
    others = set(company.ledger_files(root))  # the company's other instruction files (1.7.38) are about other things; only the guide to the knowledge base is judged here
    for path in sorted(directory.glob("*.instructions.md")) if directory.is_dir() else []:
        if path.name in others:
            continue
        text = path.read_text(encoding="utf-8")
        if body_of(text) and ("knowledge" in path.name.lower() or KB_DIR in text.lower()):
            found.append(path)
    return found


def kb_instruction_loads(root: Path, path: Path) -> str:
    """Why Copilot would load the file on its own, or an empty string when nothing makes it."""
    apply_to = front_matter(path.read_text(encoding="utf-8")).get("applyTo", "")
    if any(part.strip() in BROAD_APPLY_TO for part in apply_to.split(",")):
        return say("doctor.kb.loads.apply_to", apply_to=apply_to)
    for name in ("AGENTS.md", ".github/copilot-instructions.md"):
        entry = root / name
        if entry.is_file() and path.name in entry.read_text(encoding="utf-8"):
            return say("doctor.kb.loads.link", name=name)
    return ""


def kb_broken_links(kb: Path) -> List[str]:
    readme = kb / "README.md"
    broken = []
    for target in MARKDOWN_LINK.findall(readme.read_text(encoding="utf-8")):
        target = target.split("#", 1)[0]
        if not target or re.match(r"^[a-z][a-z0-9+.-]*:", target, re.IGNORECASE) or target.startswith("/"):
            continue
        if not (kb / target).exists():
            broken.append(target)
    return broken


def kb_git_ignored(root: Path) -> bool:
    ignore = root / ".gitignore"
    if not ignore.is_file():
        return False
    names = {KB_DIR, f"/{KB_DIR}", f"{KB_DIR}/", f"/{KB_DIR}/", f"{KB_DIR}/*", f"/{KB_DIR}/*", f"{KB_DIR}/**", f"/{KB_DIR}/**"}
    return any(line.strip() in names for line in ignore.read_text(encoding="utf-8").splitlines())


def check_knowledge_base(report: Report, root: Path) -> None:
    """Can an agent reach the knowledge base? Looks at the folder, its README index and the instructions. Warns only."""
    kb = root / KB_DIR
    content = targets.knowledge_base_content(kb)
    if not content:
        report.ok(say("doctor.kb.empty", kb=KB_DIR))
        return
    report.ok(say("doctor.kb.content", kb=KB_DIR, count=len(content)))
    if not (kb / "README.md").is_file():
        report.warn(say("doctor.kb.no_readme", kb=KB_DIR))
    else:
        broken = kb_broken_links(kb)
        shown = ", ".join(broken[:SHOWN_BROKEN_LINKS]) + (say("doctor.kb.links.more", count=len(broken)) if len(broken) > SHOWN_BROKEN_LINKS else "")
        if broken:
            report.warn(say("doctor.kb.links.broken", kb=KB_DIR, shown=shown))
        else:
            report.ok(say("doctor.kb.links.ok", kb=KB_DIR))
    if (kb / ".git").exists():
        if not targets.kb_registered(root):
            report.warn(say("doctor.kb.unregistered", kb=KB_DIR))
    elif not targets.kb_registered(root):  # registered but not git: check_targets reports that as an error
        report.warn(say("doctor.kb.not_git", kb=KB_DIR))
    if kb_git_ignored(root):
        report.warn(say("doctor.kb.ignored", kb=KB_DIR))
    check_kb_form(report, root)
    files = kb_instruction_files(root)
    if not files:
        report.warn(say("doctor.kb.no_instructions"))
        return
    for path in files:
        reason = kb_instruction_loads(root, path)
        if reason:
            report.ok(say("doctor.kb.instructions.loaded", file=path.name, reason=reason))
        else:
            report.warn(say("doctor.kb.instructions.not_loaded", file=path.name))


def check_kb_form(report: Report, root: Path) -> None:
    """The domains in the standard form (`kb check`). Warns only: a knowledge base of before the standard still works."""
    try:
        result = kbstd.check(root)
    except Exception as error:  # noqa: BLE001 - doctor reports, it does not stop
        report.warn(say("doctor.kb.form.failed", error=error))
        return
    if not result["domains"]:
        return
    if result["errors"]:
        names = ", ".join(item["domain"] for item in result["problems"] if item["errors"])
        report.warn(say("doctor.kb.form.errors", count=result["errors"], domains=names))
    else:
        report.ok(say("doctor.kb.form.ok", count=result["domains"], warnings=result["warnings"]))


def check_skills(report: Report, root: Path) -> None:
    """Are the skills well formed? A skill with an error is listed; so is a skill of ours or of the company (it has a prefix) with only a warning.

    A third-party skill keeps its own name and form, so only its errors count. Warns only: a bad skill must not stop the harness.
    """
    problem = skillcheck.prefix_problem(root) or skillcheck.prefix_conflict(root)
    if problem:
        report.warn(problem)
    results = skillcheck.check_all(root)
    owned = skillcheck.prefixes(root)
    bad = [item["skill"] for item in results if item["errors"] or (item["warnings"] and item["skill"].startswith(owned))]
    if bad:
        report.warn(say("skill.doctor.summary", count=len(bad), names=", ".join(bad)))
    elif results:
        report.ok(say("skill.doctor.ok", count=len(results)))


def check_vscode(report: Report) -> None:
    """Is VS Code installed (its `code` command found)? The board starts its own agent host from it (1.8.x); no window has to be open. A warning at most.
    The board's own run (1.7.45) leaves it out: the board's VS Code line says it."""
    if os.environ.get(TOPICS):
        return
    if ahp.switched_off():
        report.ok(say("doctor.vscode.off"))
        return
    code = ahp.find_code()
    if not code:
        report.warn(say("doctor.vscode.nocli"))
        return
    report.ok(say("doctor.vscode.ok", version=ahp.code_version(code) or "?"))


def check_company(report: Report, root: Path) -> None:
    """Do the copies in `.github/` match the company content of the knowledge base? Warns only, and says nothing when there is none."""
    try:
        found = company.drift(root)
    except Exception as error:  # noqa: BLE001 - doctor reports, it does not stop
        report.warn(say("doctor.company.failed", error=error))
        return
    if found is None:
        return
    if found["problem"]:
        report.warn(found["problem"])
    elif found["stale"] or found["refused"]:
        report.warn(say("doctor.company.stale", names=", ".join(found["stale"] + found["refused"])))
    else:
        report.ok(say("doctor.company.ok", version=found["version"] or "-"))


def check_toolpacks(report: Report, root: Path) -> None:
    """Tool packs (1.7.30): a leftover of the old layout, a name in `use` no factory pack has, a connection field that is not filled in, a skill that uses a command its pack does not list."""
    try:
        from core import connections, launchenv, toolpacks

        if (root / ".harness" / "examples" / "toolpacks").exists():
            report.warn(say("doctor.toolpacks.old_examples"))
        gone = toolpacks.unknown_use(root)
        if gone:
            report.warn(say("doctor.toolpacks.unknown", names=", ".join(gone)))
        for line in toolpacks.clash_lines(root):  # `company sync` stops as a whole while this stands (1.7.38)
            report.error(line)
        company = targets.company_folder(root)
        recipe_file = company / "tools" / "computer.json" if company else None
        if recipe_file is not None and recipe_file.is_file():
            try:
                faults = launchenv.recipe_errors(json.loads(recipe_file.read_text(encoding="utf-8-sig")))
            except ValueError as error:
                faults = [str(error)]
            if faults:
                report.warn(say("doctor.toolpacks.recipe", faults="; ".join(faults)))
        for one in toolpacks.faults(root):  # 1.7.38 (G-1): a faulty file makes the gate hold every call of the pack's programs; it is an error, not a quiet gap
            for fault in one["faults"]:
                report.error(say("doctor.toolpacks.unreadable" if fault.get("unreadable") else "doctor.toolpacks.broken", pack=one["pack"], file=fault["file"], problem=str(fault["problem"]).rstrip(".") + ".", programs=", ".join(one["programs"]) or "-"))
        held = connections.broken_systems(root)  # 1.7.38 (C13 F2): a connection list that cannot be read holds every program of the connection types: an error, not a quiet gap
        for fault in connections.faults(root):
            report.error(say("doctor.connections.broken", file=fault["file"], problem=str(fault["problem"]).rstrip(".") + ".", programs=", ".join(sorted({one for system in held.values() for one in system["reach"]["cli"]})) or "-"))
        names = sorted(toolpacks.active(root))
        if names:
            report.ok(say("doctor.toolpacks.on", names=", ".join(names)))
        for name, aliases in toolpacks.guard_only(root).items():  # a pack that is off still guards the connections that use its types (1.7.38)
            report.ok(say("doctor.toolpacks.guard", name=name, aliases=", ".join(aliases)))
        for line in toolpacks.recent_updates(root):
            report.ok(line)
        for name, rows in toolpacks.needs_report(root).items():  # a program a pack on needs is not found (1.7.37)
            lost = list(dict.fromkeys(row["program"] for row in rows if not row["found"]))
            if lost:
                report.warn(say("doctor.toolpacks.program", name=name, programs=", ".join(lost)))
        for item in connections.unset_fields(root):
            report.warn(say("doctor.toolpacks.unset", alias=item["alias"], type=item["type"], fields=", ".join(item["fields"])))
        for item in toolpacks.command_problems(root):
            report.warn(say("doctor.toolpacks.command", **item))
    except Exception as error:  # noqa: BLE001 - a check that fails itself must not hurt doctor
        report.warn(say("doctor.company.failed", error=error))


def reach_words(code: str, said: str = "") -> str:
    """The word a probe leaves (`no-answer`, `identity`, `exit-<n>`) as a person reads it; anything else is kept as it is. `said`: what the probe printed when nothing answered."""
    if code == "no-answer":
        return say("doctor.systems.why.no_answer") + (say("doctor.systems.why.said", said=said) if said else "")
    if code in ("identity", "other-identity"):
        return say("doctor.systems.why.identity")
    if code.startswith("exit-"):
        return say("doctor.systems.why.exit", code=code[5:])
    return code


def system_reach(root: Path, systems: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Is each outside system reachable from here? A connection is probed as the board and VS Code do it (1.7.38): with the tool folders and the CA bundle VS Code gets and the identity kept here, so a connection
    that passed its Test is not reported as not reachable (exit code 127 or 1) just because a terminal has neither. What has no kept identity, and a system written by hand, is probed in this terminal as before."""
    from core import connections, reach as seen
    from core import systems as outside
    from modules.gate import external

    listed = set(connections.listed(root))
    try:
        done = connections.probe_lines(root) if listed else {}  # it reports and keeps nothing: the board runs doctor in a child with another PATH, and its answer must not replace the board's own (C12 N2)
    except Exception:  # noqa: BLE001 - a probe that cannot run leaves the terminal's way
        done = {}
    by_connection: Dict[str, Dict[str, Any]] = {}
    for name, system in systems.items():
        keys = [f"{name}:{env}" for env in outside.probes(system)]
        if name in listed and keys and all(key in done for key in keys):
            bad = [key for key in keys if done[key]["state"] != seen.OK]
            code = str(done[bad[0]].get("why") or done[bad[0]]["state"]) if bad else ""
            code = "no-answer" if code == connections.UNTESTED_SLOW else code  # (F1 M9) the board keeps "no answer" as "saved, not tested yet: no answer"; doctor says it in its own words
            said = str(done[bad[0]].get("said") or "") if bad else ""
            by_connection[name] = {"reachable": not bad, "why": clip.words(say("doctor.systems.why.connection", why=reach_words(code, said)), 260) if bad else "",
                                   "launch": say("doctor.systems.launch.noanswer") if code == "no-answer" else (system.get("needs") or {}).get("launch") or ""}  # a new identity does not help when nothing answered
    rest = {name: system for name, system in systems.items() if name not in by_connection}
    answers = {**external.reach(rest, lambda command: external.run_probe(command, root)), **by_connection}
    try:
        loose = set(connections.unsigned(root))  # a connection with no sign-in kept here: told in one line, not one for each (1.7.38)
    except Exception:  # noqa: BLE001 - a list that cannot be read leaves the lines one by one
        loose = set()
    return {name: dict(answers[name], unsigned=name in loose and not answers[name]["reachable"]) for name in systems if name in answers}


def check_systems(report: Report, root: Path) -> None:
    """The outside systems a company listed (M43-2): is the list well formed, and is each system that has a probe reachable from here (1.7.1)? Nothing listed is fine: the harness ships none."""
    try:
        from modules.gate import external

        systems = config.load_policy(root, "tools").get("systems") or {}
        errors = external.validate(systems)
        found = external.warnings(systems) if not errors else []
        reached = system_reach(root, systems) if not errors and not os.environ.get(TOPICS) else {}  # 1.7.45: the board's own run does not probe again: the board looks at the connections itself (reachcheck.py)
    except Exception as error:  # noqa: BLE001 - a check that fails itself must not hurt doctor
        report.warn(say("doctor.systems.unreadable", error=error))
        return
    if errors:
        for text in errors[:5]:
            report.error(say("doctor.systems.bad", error=text))
        return
    if not systems:
        report.ok(say("doctor.systems.none"))
        return
    report.ok(say("doctor.systems.ok", count=len(systems), names=", ".join(systems)))
    for text in found:
        report.warn(say("doctor.systems.warn", text=text))
    loose = [name for name, line in reached.items() if line.get("unsigned")]
    for name, line in reached.items():
        if line["reachable"]:
            report.ok(say("doctor.systems.reached", name=name))
        elif name not in loose:
            report.warn(say("doctor.systems.unreached", name=name, why=line["why"], launch=line["launch"] or say("doctor.systems.no_launch")))
    if loose:  # no sign-in is kept for them: the cause is the same for all, and so is the way out
        report.warn(say("doctor.systems.unsigned.one" if len(loose) == 1 else "doctor.systems.unsigned", n=len(loose), names=", ".join(loose)))


def check_standards(report: Report, root: Path) -> None:
    """Are the code standards plugged in, and does each rule have the fields the check needs? Warns only."""
    found = standards.rules(root)
    if not found:
        report.ok(say("doctor.standards.none", file=standards.shown(root)))
        return
    report.ok(say("doctor.standards.ok", count=len(found), file=standards.shown(root)))
    bad = [item for item in found if item["missing"]]
    if bad:
        fields = ", ".join(sorted({name for item in bad for name in item["missing"]}))
        report.warn(say("doctor.standards.incomplete", file=standards.shown(root), fields=fields, titles=", ".join(item["title"] for item in bad[:5])))


def check_targets(report: Report, root: Path) -> None:
    """The target repositories (target.json + target.override.json): found, git repositories, with their base branch."""
    try:
        found = targets.load(root)
    except Exception as error:
        file, problem = targets.diagnose(root, error)  # 1.7.38 (C13 F2b): which file, and what is wrong
        report.error(say("doctor.target.policy_bad", file=file, error=problem))
        kb = targets.kb_fault(root)  # 1.7.38 (C13 F2c): the list of knowledge bases is unreadable too, so the company packs in one registered elsewhere are not seen: the programs the gate still found in the text of the files are named
        try:
            held = sorted({word for item in govern.kb_systems(root).values() for word in item["reach"]["cli"]}) if kb else []
        except Exception:  # noqa: BLE001 - the line about the target policy above says the file; this one only names programs
            held = []
        if held:
            report.error(say("doctor.target.kb_bad", file=kb[0], error=kb[1], held=say("doctor.target.kb_held", programs=", ".join(held))))
        return
    if not found.configured:
        report.ok(say("doctor.target.none"))
        return
    for problem in found.problems:
        report.error(say("doctor.target.problem", problem=problem))
    if not found.repos:
        if not found.problems:
            report.warn(say("doctor.target.no_repos"))
        return
    for name in found.names():  # 1.8.13: read from the files, no git process: on a work computer git took minutes here, and promote checks the working tree itself (`targets.look`)
        repo = found.repos[name]
        path = Path(repo.path)
        if not (path / ".git").exists():
            report.error(say("doctor.target.not_git", name=name, path=path))
            continue
        if not base_ref_found(path, repo.base_ref):
            report.error(say("doctor.target.no_branch", name=name, base_ref=repo.base_ref))
            continue
        plain = (path / ".git").is_dir()  # a worktree's .git is a file: its branch is not read here
        branch = (core_setup.head_branch(path) or "(detached)") if plain else "?"
        kind = say("doctor.target.kind.kb" if repo.knowledge_base else "doctor.target.kind.repo")
        report.ok(say("doctor.target.found", kind=kind, name=name, base_ref=repo.base_ref, branch=branch))
        if repo.knowledge_base and plain and branch != repo.base_ref:
            report.warn(say("doctor.target.kb_branch", name=name, base_ref=repo.base_ref))


def base_ref_found(path: Path, base_ref: str) -> bool:
    """Is `base_ref` a branch, a remote branch or a tag of the repository? From the ref files and packed-refs, with no git process. A full `refs/...` name is looked up as it is."""
    if base_ref.startswith("refs/"):
        folder = path / ".git"
        if not folder.is_dir():
            return True  # a worktree keeps its refs elsewhere: promote checks it
        if (folder / base_ref).is_file():
            return True
        try:
            return base_ref in (folder / "packed-refs").read_text(encoding="utf-8", errors="replace").split()
        except OSError:
            return False
    return core_setup.has_ref(path, base_ref)


def check_location(report: Report, root: Path) -> None:
    problems = targets.location_warnings(str(root))
    for text in problems:
        report.warn(text)
    if not problems:
        report.ok(say("doctor.location.ok"))


def shown(lines: List[str]) -> str:
    """On a terminal, a long line goes on under its text, not under `[OK]`. On a pipe, one line per check, as before."""
    try:
        if not sys.stdout.isatty():
            return "\n".join(lines)
        size = render.columns()
    except Exception:  # noqa: BLE001 - the report must always come out
        return "\n".join(lines)
    out: List[str] = []
    for line in lines:
        body = line[8:]
        indent = " " * (8 + len(body) - len(body.lstrip(" ")))
        out += render.wrap(line, size, indent)
    return "\n".join(out)


def check_integrity(report: Report, root: Path) -> None:
    """(1.7.38, C13 FR 17a) The guardrail files against the list the person accepted (`integrity.py`): an error naming the files that are not as accepted (the hook refuses commands and writes meanwhile), and what to do: start the
    board when a new version was put in, `harness doctor --accept` or put the files back when the same version changed. When nothing was accepted yet, or the list was deleted or cannot be read, a warning (C13 RE-A L1); also when the list cannot be kept at all."""
    try:
        import integrity

        listed = integrity.read(root)
        if listed is None:
            fault = integrity.write_problem()
            if fault:
                report.warn(say("doctor.integrity.unwritable", folder=str(integrity.home_dir() or ""), error=fault))  # FR2 5: not a list nobody made yet: one that cannot be made
            else:
                path = integrity.list_path(root)
                report.warn(say("doctor.integrity.broken", path=str(path)) if path is not None and path.exists() else say("doctor.integrity.none"))  # (1.7.38, C13 RE-A L1) a warning: nothing checks the guardrail files, whether no list was made yet or it was deleted or broken
            return
        found = integrity.changes(root, listed)
        if found:
            words = ", ".join(found[: integrity.SHOWN]) + (f" (+{len(found) - integrity.SHOWN} more)" if len(found) > integrity.SHOWN else "")
            now = integrity._registry_version(root)  # noqa: SLF001
            was = str(listed.get("harness") or "")
            board = ".board" if os.environ.get(TOPICS) else ""  # the board's own run (FR2 8): the words are shown on a page, which carries no command text
            report.error(say("doctor.integrity.upgrade" + board, n=len(found), files=words, was=was, now=now) if was != now else say("doctor.integrity.changed" + board, n=len(found), files=words))
        else:
            report.ok(say("doctor.integrity.ok", n=len(listed.get("files") or {})))
    except Exception as error:  # noqa: BLE001 - a check that fails itself must not hurt doctor
        report.warn(say("doctor.integrity.failed", error=error))


PROGRESS = "HARNESS_DOCTOR_PROGRESS"  # set by the board (1.7.43): each step is told on stderr as it starts, for the Enter screen's progress bar
PROGRESS_MARK = "harness-doctor-step"
STEPS = ('python', 'interpreter', 'short_command', 'files', 'hook_config', 'extension', 'extension_chats', 'hook_matcher', 'hook_start', 'messages', 'hook_timeouts', 'hook_idle', 'hook_python', 'hooks_ran', 'logs', 'unseen', 'overrides', 'output', 'user', 'targets', 'location', 'knowledge_base', 'skills', 'company', 'toolpacks', 'integrity', 'standards', 'vscode', 'systems', 'modules')


PART = "HARNESS_DOCTOR_PART"  # (doctor-split) set by the board: `setup` or `records` runs only that part; anything else (a person's run) runs every step
RECORD_STEPS = ('extension_chats', 'hook_matcher', 'hook_timeouts', 'hook_idle', 'hooks_ran', 'logs', 'unseen')  # what Copilot and the hooks recorded: it changes while sessions run. The rest is the setup: it changes only when a file does


_current: List["Report"] = []  # the report of the run under way, for `tick`'s marks


def part() -> str:
    wanted = (os.environ.get(PART) or "").strip().lower()
    return wanted if wanted in ("setup", "records") else ""


def part_steps() -> Tuple[str, ...]:
    """The steps of this run, in order."""
    wanted = part()
    if not wanted:
        return STEPS
    return tuple(step for step in STEPS if (step in RECORD_STEPS) == (wanted == "records"))


def tick(name: str) -> bool:
    """Whether the step runs in this run's part; and `harness-doctor-step <done>/<total> <step>` on stderr when the board asks for it (nothing for a person's run)."""
    step = name.replace("check_", "")
    steps = part_steps()
    if step not in steps and step in STEPS:
        return False
    if _current and os.environ.get(TOPICS):  # the board's run: each line is told which step and part it is of, so that the board can keep the parts apart and put them back in this order
        _current[0].mark(f"step {'records' if step in RECORD_STEPS else 'setup'}:{step}:{STEPS.index(step) if step in STEPS else len(STEPS)}")
    if os.environ.get(PROGRESS):
        try:
            print(f"{PROGRESS_MARK} {steps.index(step)}/{len(steps)} {step}", file=sys.stderr, flush=True)
        except (ValueError, OSError):  # a step not in the list, or a closed pipe: a helper never stops doctor
            pass
    return True


def run(root: Path, accept: bool = False, accept_hooks: bool = False) -> int:
    begin_run()
    if accept_hooks:  # the person has seen the hooks Copilot stopped waiting for (cli.py: `harness doctor --accept-hooks`, a person at a terminal; gate.json refuses an agent's call)
        from core import approval

        approval.require_person("doctor --accept-hooks", typed=False)
        try:
            done = acknowledge_hooks(root, via="terminal")
        except OSError as error:
            print(say("doctor.hook.cannot_write", error=" ".join(f"{type(error).__name__}: {error}".split())[:200]))
            return 1
        except Exception as error:  # noqa: BLE001 - a record that cannot be read: said, and nothing is stored
            print(say("doctor.hook.timeouts_unreadable", error=" ".join(str(error).split())[:200]))
            return 1
        for event in done["events"]:  # exactly the events stored by this run
            print(say("doctor.hook.accept_line", when=when_of(event), calls=calls_of([event])))
        print(say("doctor.hook.accepted", n=done["n"], when=done["until"], path=done["path"]) if done["until"] else say("doctor.hook.accept_none"))
        if done["unread"]:
            print(say("doctor.hook.accept_unread", n=done["unread"]))
    if accept:  # the person says the guardrail files are as they should be (cli.py: `harness doctor --accept`, a person at a terminal)
        from core import approval

        approval.require_person("doctor --accept", typed=False)
        import integrity

        try:
            before = integrity.changes(root)  # what the person takes in with this: the files that are not as the last list says (FR2 5)
            done = integrity.accept(root)
        except OSError as error:
            print(say("doctor.integrity.cannot_write", folder=str(integrity.home_dir() or ""), error=" ".join(f"{type(error).__name__}: {error}".split())[:200]))
            return 1
        if before:
            print(say("doctor.integrity.accepted_changes", n=len(before), files=", ".join(before[: integrity.SHOWN]) + (f" (+{len(before) - integrity.SHOWN} more)" if len(before) > integrity.SHOWN else "")))
        print(say("doctor.integrity.accepted", n=done["files"], path=done["path"]))
    report = Report()
    _current[:] = [report]
    sample = False
    if tick('check_python'):
        check_python(report)
    if tick('check_interpreter'):
        check_interpreter(report)
    if tick('check_short_command'):
        check_short_command(report, root)
    try:
        registry = load_registry(root)
    except Exception as error:
        report.error(say("doctor.registry.unreadable", error=error))
        print(shown(report.lines))
        return 1
    report.ok(say("doctor.registry.ok"))
    if tick('check_files'):
        check_files(report, root, "engine", registry["engine"]["files"])
    if tick('check_hook_config'):
        check_hook_config(report, root, registry)
    if tick('check_extension'):
        check_extension(report, root)
    if tick('check_extension_chats'):
        check_extension_chats(report, root)
    if tick('check_hook_matcher'):
        check_post_matcher(report, root)
    if tick('check_hook_start'):
        check_hook_start(report, root)
    if tick('check_messages'):
        check_messages(report)
    if tick('check_hook_timeouts'):
        check_hook_timeouts(report, root)
    if tick('check_hook_idle'):
        check_hook_idle(report, root)
    if tick('check_hook_python'):
        check_hook_python(report)
    if tick('check_hooks_ran'):
        check_hooks_ran(report, root, registry)
    if tick('check_logs'):
        check_logs(report, root, registry)
    if tick('check_unseen'):
        check_unseen(report, root)
    if tick('check_overrides'):
        check_overrides(report, root)
    if tick('check_output'):
        sample = check_output(report, root)
    if tick('check_user'):
        check_user(report, root)
    report.topic = "company"
    if tick('check_targets'):
        check_targets(report, root)
    report.topic = ""
    if tick('check_location'):
        check_location(report, root)
    report.topic = "company"
    if tick('check_knowledge_base'):
        check_knowledge_base(report, root)
    report.topic = ""
    if tick('check_skills'):
        check_skills(report, root)  # skills, packs and systems: the items of readyitems.py say more, so they are not counted twice
    report.topic = "copies"  # the board counts the copies itself (readyitems.sync_item), with a button; its count of doctor's notes leaves this line out
    if tick('check_company'):
        check_company(report, root)
    report.topic = ""
    if tick('check_toolpacks'):
        check_toolpacks(report, root)
    if tick('check_integrity'):
        check_integrity(report, root)
    report.topic = "company"
    if tick('check_standards'):
        check_standards(report, root)
    report.topic = ""
    if tick('check_vscode'):
        check_vscode(report)
    if tick('check_systems'):
        check_systems(report, root)
    if tick('modules'):
        for name, entry in registry["modules"].items():
            check_module(report, root, name, entry)
    keep_scan()
    print(shown(report.lines))
    if sample:
        print_utf8_sample()
    print(json.dumps({"errors": report.errors}))
    return 1 if report.errors else 0
