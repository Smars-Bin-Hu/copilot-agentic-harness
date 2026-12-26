"""Watched jobs (1.9, the long job watch): a job the agent started on a server, which the board looks at until it ends, then wakes the task's chat once.

The agent starts the job (a SQL Agent job: `usp_job_start`, `sp_start_job`, which return at once) and hands over how to look at it: `harness job watch
--probe "<read>" --done <regex> [--fail <regex>] --expect 90m`. The board runs that one stored read every few minutes (`bg.watch`), judged again before
each run; when the output says done or failed, the task's `wait` block shows it and the chat is woken once with the result. While it waits, no model call
happens and the chat is free. Short jobs are waited for warm in the agent's own turn (`harness job wait`), at most `watch.warm_minutes` (15): a cold
return costs about 25 warm laps of 4 minutes, so a job that ends within a quarter of an hour is cheaper to wait for than to be woken for.

Files of a task (only the engine writes them; the agent does not):

  <task>/.task/watches.json        {"watches": [record, ...]}: what was handed over, where it stands, the last look. The one truth: the board goes on from it after a restart
  <task>/.task/watches/<id>.jsonl  one line per look (time, exit code, what it was judged): for checking later
  <task>/RUNS/<ENV>/job-<id>.txt   the last output, whole, redacted

A record's `state`: `watching`, `done`, `failed`, `timeout` (past `give_up`), `blind` (three errors in a row, or the gate no longer passes the read),
`stopped` (the person or the agent stopped it). The agent is told once of `done`, `failed`, `timeout` and `blind` (`TELL`); the last two in other words: the job can no longer
be seen, which is not a result. `told` says whether the agent has it: `wait` (the warm wait gave it), `stop` (the stop hook),
`prompt` (put before the person's message), `message` (the board sent a turn); `calling` while the board is at it, `unsure` when a send had no clear answer.

Nothing here knows a system: the read, the words for done and failed come from the agent, which takes them from a tool pack's skill (`sqlserver-jobs`).
"""

from __future__ import annotations

import json
import re
import secrets
import subprocess
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import config, meter, redact, tasks
from .lazywork import LazyModule
from .state import atomic_write, state_lock

longjobs = LazyModule("core.longjobs")  # loaded when a watch starts or ends, not by every command

FILE = Path(".task") / "watches.json"
LOGS = Path(".task") / "watches"
RUNS = "RUNS"

WATCHING, DONE, FAILED, TIMEOUT, BLIND, STOPPED = "watching", "done", "failed", "timeout", "blind", "stopped"
ENDED = (DONE, FAILED)  # the job ended: its result is known
LOST = (TIMEOUT, BLIND)  # the board stopped looking and does not know how the job stands: the agent is told of these too, or it waits for a wake that never comes
TELL = ENDED + LOST  # what the agent is told of, once
STATE_WORDS = {WATCHING: "job.state.watching", DONE: "job.state.done", FAILED: "job.state.failed", TIMEOUT: "job.state.timeout", BLIND: "job.state.blind", STOPPED: "job.state.stopped"}  # the message of each state
STATES = (WATCHING, DONE, FAILED, TIMEOUT, BLIND, STOPPED)
TOLD_DONE = ("wait", "stop", "prompt", "message")  # the agent has it

# A look's outcome
RUNNING, ERROR, EMPTY = "running", "error", "empty"  # `empty`: the read worked and printed nothing
EMPTY_LIMIT = 2  # empty looks in a row before the read is taken for one that finds no row of this run ...
EMPTY_GRACE = 90  # ... but not in the first seconds: a job just started may write its row a moment later

ROUND_SECONDS = 120  # one run of the read may not take longer (as `harness wait`)
OUTPUT_CAP = 200_000  # characters of a look's output that are kept and matched: the end of it (a status is at the end; the agent's patterns never see more)
PATTERN_CAP = 300  # characters of --done / --fail
MATCH_TAIL = 20_000  # characters at the end of the output the patterns are matched against: a status is at the end, and a slow pattern stays short
_GROUP_REPEAT = re.compile(r"\)\s*[*+?{]")  # any repeated group: `(a+)+`, `(a|aa)+`, which can take for ever
_WILD = re.compile(r"\.[*+]")  # `.*` and `.+`: more than two in one pattern grow with the output's length to a high power
TAIL_LINES = 20  # the lines of output a wake message carries
TAIL_CHARS = 4000
LOG_KEEP = 500  # lines kept per job's log
PAGE_KEEP = 1800.0  # how long the page still shows a job that ended and that the agent was told of, or that the person stopped watching
PAGE_KEEP_UNSURE = 86400.0  # and one the agent may not have been told of

DEFAULTS = {
    "warm_minutes": 15,  # the most a turn waits warm (the person, 2026-12-01: minutes, not laps)
    "max_jobs": 20,  # watched at once, by one board, over all tasks
    "error_limit": 3,  # errors in a row before it is `blind`
    "first_probe_seconds": 60,  # `harness job watch` waits this long for the board's first look
    "give_up_hours": 6,  # when the agent gives none: a fixed time, never a multiple of `expect` (that is a guess, often far off)
    "give_up_max_hours": 24,
    "every_min_seconds": 60,  # the shortest look interval the agent may ask for
    "every_default_low": 120,  # the default interval is expect / 15, kept between these
    "every_default_high": 900,
}
RANGES = {
    "warm_minutes": (1, 60), "max_jobs": (1, 200), "error_limit": (1, 20), "first_probe_seconds": (5, 120), "give_up_hours": (1, 72),
    "give_up_max_hours": (1, 72), "every_min_seconds": (10, 3600), "every_default_low": (30, 3600), "every_default_high": (60, 7200),
}

_DURATION = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([smhd]?)\s*$", re.IGNORECASE)
_UNIT = {"": 60, "s": 1, "m": 60, "h": 3600, "d": 86400}  # a bare number is minutes


class WatchError(ValueError):
    """What was handed over cannot be watched: the message says why, in the person's language when the caller translates the key."""

    def __init__(self, key: str, **values: Any) -> None:
        super().__init__(key)
        self.key = key
        self.values = values


def settings(policy: Any) -> Dict[str, int]:
    """`watch` in gate.json. A value that is missing, no whole number or out of range is the default: a watch must not fail on a setting."""
    found = policy.get("watch") if isinstance(policy, dict) else None
    found = found if isinstance(found, dict) else {}
    out = {}
    for key, default in DEFAULTS.items():
        value = found.get(key)
        low, high = RANGES[key]
        out[key] = value if isinstance(value, int) and not isinstance(value, bool) and low <= value <= high else default
    return out


def settings_of(root: Path) -> Dict[str, int]:
    try:
        return settings(config.policy_or_empty(root, "gate"))
    except Exception:  # noqa: BLE001 - a policy that cannot be read gives the defaults
        return settings({})


def seconds_of(text: Any) -> int:
    """`90m`, `6h`, `45s`, `1.5h`, `2d`; a bare number is minutes. A `WatchError` for anything else."""
    found = _DURATION.match(str(text or ""))
    if not found:
        raise WatchError("job.duration", value=str(text or ""))
    seconds = int(float(found.group(1)) * _UNIT[found.group(2).lower()])
    if seconds <= 0:
        raise WatchError("job.duration", value=str(text))
    return seconds


def short_time(seconds: float) -> str:
    """`47m`, `1h 30m`, `40s`: how long, for a person."""
    seconds = int(max(0, seconds))
    if seconds < 60:
        return "%ds" % seconds
    minutes = seconds // 60
    if minutes < 60:
        return "%dm" % minutes
    return "%dh %02dm" % (minutes // 60, minutes % 60) if minutes % 60 else "%dh" % (minutes // 60)


# -- judging the read ------------------------------------------------------------------------------------------------


def judge(root: Path, command: str, folder: Optional[Path] = None) -> Tuple[bool, str, str, str]:
    """Is this command a read of a listed system, and only that? (ok, system, env, why-not key). See `judged_as`."""
    passed, action, why = judged_as(root, command, folder)
    return passed, (action.system if action else "") or "", (action.env if action else "") or "", why


def judged_as(root: Path, command: str, folder: Optional[Path] = None, write: bool = False) -> Tuple[bool, Any, str]:
    """(ok, the call as the gate read it or None, why-not key). `write`: is it one write of one listed system that the gate would let the person approve? The gate's own judgment (`external.classify`), as `harness wait`
    does: a write, a procedure, a program that is no listed system, a command the gate cannot read is no. A policy that cannot be read is no."""
    from modules.gate import external  # the gate module reads core; core reads it only here, when a read is judged

    try:
        systems = config.policy_or_empty(root, "tools").get("systems") or {}
    except Exception:  # noqa: BLE001
        return False, None, "job.policy"
    if not systems or external.validate(systems):
        return False, None, "job.policy"
    if not plain_shape(command):
        return False, None, "job.shape"
    try:
        judged = external.classify(command, systems, unseen=True, root=root, folder=folder)
    except Exception:  # noqa: BLE001 - the gate could not judge it: not a read
        return False, None, "job.unjudged"
    if not judged:
        return False, None, "job.not_listed"
    for action, decision in judged:
        if not action.system or action.verb != (external.WRITE if write else external.READ):
            return False, action, "job.not_write" if write else "job.not_read"
        if decision != external.ALLOW and not (write and decision == external.OUTBOX):  # a read the policy holds for the person or refuses (a rule, a zone, an unpinned call) is not run by the board
            return False, action, "job.not_allowed"
    systems_seen = {action.system for action, _ in judged}
    envs = {action.env for action, _ in judged}
    if len(systems_seen) != 1 or len(envs) != 1 or (write and len(judged) != 1):
        return False, None, "job.one_system"  # one read of one system in one environment: the page and the out file name it
    return True, judged[0][0], ""


_SHELL_CODE = ("$", "`", "\n", "\r")  # a variable, a substitution, a second line: the shell would run more than the call the gate saw


def plain_shape(command: str) -> bool:
    """One call and nothing else: one segment (no `;`, `&&`, `|`, `&`), no redirection, no `$` or backtick anywhere. The board runs the read with a shell for hours, unseen by
    any hook; the gate's judgment names only the calls of listed systems, so anything around the call (`read; python x.py`, `read > file`) would run unjudged."""
    from modules.gate import external

    text = str(command or "").strip()
    if not text or any(mark in text for mark in _SHELL_CODE) or text.endswith("&"):  # a trailing `&` runs the read in the background: it would always look "running"
        return False
    try:
        segments = [tokens for tokens in external.split_segments(text) if tokens]
    except Exception:  # noqa: BLE001
        return False
    if len(segments) != 1:
        return False
    tokens = segments[0]
    return external._without_redirects(tokens) == tokens and not any(token in ("&", "|", ";", "&&", "||", "(", ")") for token in tokens)


# -- one look ---------------------------------------------------------------------------------------------------------


def outcome(text: str, code: Optional[int], done: str, fail: str) -> str:
    """What one look says. `fail` first (both match: failed), then `done`; neither: exit code 0 is still running (`empty` when it printed nothing at all), else an error.
    Nothing it cannot read is taken as done."""
    tail_text = text[-MATCH_TAIL:]
    if fail and re.search(fail, tail_text, re.MULTILINE):
        return FAILED
    if done and re.search(done, tail_text, re.MULTILINE):
        return DONE
    if code != 0:
        return ERROR
    return RUNNING if tail_text.strip() else EMPTY


def check_patterns(done: str, fail: str) -> None:
    for name, pattern in (("done", done), ("fail", fail)):
        if not pattern:
            continue
        if len(pattern) > PATTERN_CAP or _GROUP_REPEAT.search(pattern) or len(_WILD.findall(pattern)) > 2:
            raise WatchError("job.pattern", name=name, pattern=pattern[:80], error="too long, a repeated group, or more than two .* (write the plain words of the state)")
        try:
            re.compile(pattern, re.MULTILINE)
        except re.error as error:
            raise WatchError("job.pattern", name=name, pattern=pattern, error=str(error)) from None
    if not done:
        raise WatchError("job.need_done")


def default_runner(root: Path, folder: Path, env: Optional[Dict[str, str]] = None) -> Callable[[str], Tuple[Optional[int], str]]:
    """Run a read in the task folder, with the agent's environment (PATH, the CA bundle, the proxy: what the board gives its agent host), for at most ROUND_SECONDS.
    Returns (exit code or None when it could not run or ran too long, output)."""
    from . import launchenv, procenv, procrun

    def run(command: str) -> Tuple[Optional[int], str]:
        merged = dict(procenv.environ() if env is None else env)
        try:
            merged.update(launchenv.extra(root))
        except Exception:  # noqa: BLE001 - the look still runs with the board's own environment
            pass
        try:
            done = procrun.run(command, timeout=ROUND_SECONDS, shell=True, cwd=str(folder), text=True, errors="replace", env=merged)
        except subprocess.TimeoutExpired:
            return None, "(no answer in %d s)" % ROUND_SECONDS
        except OSError as error:
            return None, "(could not run: %s)" % error
        return done.returncode, (done.stdout or "") + (done.stderr or "")

    return run


def identity_runner(root: Path, folder: Path, system: str) -> Optional[Callable[[str], Tuple[Optional[int], str]]]:
    """Run the read with the saved identity of the connection it names, as `harness as` and the connection test do (`connections.run_with`): the variables of an `env`
    or `token` identity in its environment, a Windows account (netonly) by network credentials. The board is not the agent host: its own environment holds no identity
    (the host is given them, `connections.host_identities`), so a look without this fails to sign in (sqllab 2026-12-02: `Login failed for user ''`, blind in 30 s).
    None when the system is no listed connection, nothing is saved for it, or its program keeps its own sign-in (`tool`): the default runner then runs it as before."""
    from . import connections as conn, launchenv, netonly, procenv

    try:
        server = conn.listed(root).get(system)
        kind = conn.types(root).get(str((server or {}).get("type"))) if server else None
        if not server or not kind:
            return None
        identity = conn.identity_of(conn.read_env(root), system, kind, server)
        how = conn.delivery(kind, server)["identity"]
        extra = {**conn.connection_env(system, kind, server, identity), **conn.variables(kind, server, identity)}
    except Exception:  # noqa: BLE001 - a connection that cannot be read: the look runs as before
        return None
    if not identity or how == "tool":
        return None
    if how == "netonly":
        if not netonly.available() or not identity.get("account") or not identity.get("password"):
            return None
        account, password = str(identity["account"]), str(identity["password"])

        def run_netonly(command: str) -> Tuple[Optional[int], str]:
            try:
                launch = launchenv.extra(root)
            except Exception:  # noqa: BLE001
                launch = {}
            return netonly.run(account, password, command, folder, {**launch, **extra}, ROUND_SECONDS)

        return run_netonly
    return default_runner(root, folder, env={**procenv.environ(), **extra})


def tail(text: str, lines: int = TAIL_LINES) -> str:
    kept = [line for line in str(text or "").splitlines()]
    out = "\n".join(kept[-lines:])
    return out[-TAIL_CHARS:]


# -- the records ------------------------------------------------------------------------------------------------------


def folder_of(root: Path, task: str) -> Path:
    return tasks.task_dir(root, task if "/" in task else "%s/%s" % (tasks.TASKS_DIR, task))


def file_of(root: Path, task: str) -> Path:
    return folder_of(root, task) / FILE


def _read_file(path: Path) -> List[Dict[str, Any]]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []  # none, or damaged: nothing is watched by accident
    items = value.get("watches") if isinstance(value, dict) else None
    return [item for item in (items or []) if isinstance(item, dict) and item.get("id")]


def read(root: Path, task: str) -> List[Dict[str, Any]]:
    return _read_file(file_of(root, task))


def find(root: Path, task: str, watch_id: str) -> Optional[Dict[str, Any]]:
    return next((item for item in read(root, task) if item.get("id") == watch_id), None)


def update(root: Path, task: str, change: Callable[[List[Dict[str, Any]]], Any]) -> Any:
    """Read, change and write the task's records under one lock. `change` gets the list and changes it in place; what it returns is returned.
    A file that is there but cannot be read is not written over (its records would be lost): a `WatchError`."""
    path = file_of(root, task)
    with state_lock(path):
        if path.exists():
            try:
                json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raise WatchError("job.damaged", file=str(FILE)) from None
        items = _read_file(path)
        result = change(items)
        atomic_write(path, {"watches": items})
    return result


def all_tasks(root: Path) -> List[str]:
    """The tasks that have a watches file (any state)."""
    out = []
    for folder in tasks.folders(root):
        name = Path(str(folder)).name
        meter.look("tasks")  # 1.9.6 (D11): one look for each task
        if (folder_of(root, name) / FILE).exists():
            out.append(name)
    return out


def watching(root: Path, names: Optional[List[str]] = None) -> List[Tuple[str, Dict[str, Any]]]:
    """Every record still watched: (task, record). Over all tasks, or only `names` (the board knows which tasks have a job: it is told)."""
    return [(task, item) for task in (all_tasks(root) if names is None else names) for item in read(root, task) if item.get("state") == WATCHING]


def new_id() -> str:
    return "w" + secrets.token_hex(3)


SHORT_EVERY = 20  # the shortest default interval, for a job the agent waits for warm: a 30-second job looked at after 2 minutes kept the turn (and the person) waiting for nothing


def every_default(expect: int, limits: Dict[str, int]) -> int:
    """About 15 looks over the expected time. A job short enough to be waited for warm is looked at more often than a long one."""
    low = min(SHORT_EVERY, limits["every_default_low"]) if expect <= limits["warm_minutes"] * 60 else limits["every_default_low"]
    return max(low, min(limits["every_default_high"], expect // 15))


def register(root: Path, task: str, label: str, probe: str, done: str, fail: str, expect: int, give_up: Optional[int] = None, every: Optional[int] = None,
             then: str = "", system: str = "", env: str = "", now: Optional[float] = None, limits: Optional[Dict[str, int]] = None, job: str = "", ran: int = 0) -> Dict[str, Any]:
    """A new record, `watching`. The same read in the same task replaces the old record (not two looks at one job). Over `max_jobs` watched in all tasks: a `WatchError`."""
    now = time.time() if now is None else now
    limits = limits or settings_of(root)
    check_patterns(done, fail)
    if not str(probe or "").strip():
        raise WatchError("job.need_probe")
    if every is not None and every < limits["every_min_seconds"]:
        raise WatchError("job.every_short", seconds=limits["every_min_seconds"])
    cap = max(limits["give_up_max_hours"] * 3600, expect)  # a job expected to run longer than the cap is given at least its own length
    if give_up and give_up < expect:
        raise WatchError("job.give_up_short")
    fixed = limits["give_up_hours"] * 3600
    give_up = min(give_up or (fixed if expect < fixed else cap), cap)  # expected to run that long or longer: the cap
    others = [item for name, item in watching(root) if not (name == task and item.get("probe") == probe)]
    if len(others) >= limits["max_jobs"]:
        raise WatchError("job.too_many", most=limits["max_jobs"])
    record = {
        "id": new_id(), "task": task, "label": str(label or "")[:120] or probe[:60], "probe": probe, "done": done, "fail": fail or "",
        "expect": int(expect), "give_up": int(give_up), "every": int(every or every_default(expect, limits)), "then": str(then or "")[:500],
        "system": system, "env": env, "created": now, "state": WATCHING, "next_at": now, "looks": 0, "errors": 0, "errors_all": 0,
        "last_at": None, "last_code": None, "last_tail": "", "ended": None, "why": "", "told": "", "told_at": None, "first": True, "warm_used": 0,
        "job": longjobs.clean_name(job), "ran": max(0, int(ran or 0)),  # the job's fixed name and how long it had run when it was handed over: for core.longjobs
    }

    def change(items: List[Dict[str, Any]]) -> None:
        # the same read again: not two looks at one job, and no late news of the watch it replaces (a lost one the agent was not told of yet: it hands the job over again itself)
        items[:] = [item for item in items if not (item.get("probe") == probe and (item.get("state") == WATCHING or (item.get("state") in LOST and item.get("told") not in TOLD_DONE + ("calling", "unsure"))))]
        items.append(record)

    update(root, task, change)
    return record


def _log(root: Path, task: str, record: Dict[str, Any], line: Dict[str, Any]) -> None:
    path = folder_of(root, task) / LOGS / ("%s.jsonl" % record["id"])
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, ensure_ascii=False) + "\n")
        if path.stat().st_size > LOG_KEEP * 400:
            lines = path.read_text(encoding="utf-8").splitlines()[-LOG_KEEP:]
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except OSError:
        pass  # a helper: the look itself is in the record


def out_file(root: Path, task: str, record: Dict[str, Any]) -> Path:
    env = re.sub(r"[^A-Za-z0-9_-]", "_", record.get("env") or "ENV") or "ENV"
    return folder_of(root, task) / RUNS / env / ("job-%s.txt" % record["id"])


def out_relative(root: Path, task: str, record: Dict[str, Any]) -> str:
    return str(out_file(root, task, record).relative_to(folder_of(root, task))).replace("\\", "/")


def look(root: Path, task: str, watch_id: str, runner: Optional[Callable[[str], Tuple[Optional[int], str]]] = None, now: Optional[float] = None,
         limits: Optional[Dict[str, int]] = None, judged: Optional[Callable[[str], Tuple[bool, str, str, str]]] = None) -> Optional[Dict[str, Any]]:
    """Look at one watched job once: judge the stored read again (the gate may have changed), run it word for word, redact, keep the output, decide.
    Returns the record after the look; None when it is no longer watched. The run happens outside the lock, so the agent's own commands are not held up."""
    now_at = time.time() if now is None else now
    limits = limits or settings_of(root)
    record = find(root, task, watch_id)
    if record is None or record.get("state") != WATCHING:
        return None
    folder = folder_of(root, task)
    ok, _system, _env, why = (judged or (lambda command: judge(root, command, folder)))(record["probe"])
    if not ok:
        return _settle(root, task, watch_id, now_at, BLIND, why=why, code=None, text="", limits=limits)
    code, text = (runner or identity_runner(root, folder, _system) or default_runner(root, folder))(record["probe"])
    text = redact.home(str(text or "")[-OUTPUT_CAP:])
    try:
        target = out_file(root, task, record)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    except OSError:
        pass
    said = outcome(text, code, record.get("done", ""), record.get("fail", ""))
    return _settle(root, task, watch_id, now_at, said, why="", code=code, text=text, limits=limits, refuse_first=True)


def _settle(root: Path, task: str, watch_id: str, now: float, said: str, why: str, code: Optional[int], text: str, limits: Dict[str, int], refuse_first: bool = False) -> Optional[Dict[str, Any]]:
    def change(items: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        record = next((item for item in items if item.get("id") == watch_id), None)
        if record is None or record.get("state") != WATCHING:
            return None  # stopped or replaced while the read ran
        first = bool(record.get("first"))
        before = record.get("last_at") or record.get("created") or now
        record.update(first=False, last_at=now, last_code=code, looks=int(record.get("looks") or 0) + 1)
        if text:
            record["last_tail"] = tail(text, 3)
        record["empty"] = int(record.get("empty") or 0) + 1 if said == EMPTY else 0
        if said == BLIND:
            record.update(state=BLIND, ended=now, why=why or "job.unjudged")
        elif said in (DONE, FAILED) and first:
            # LJ-24: the very first look already says it ended: most likely the last run's row, not this one. Not taken as the end
            record.update(state=STOPPED, ended=now, why="job.done_at_once")
        elif said == FAILED:
            record.update(state=FAILED, ended=now, errors=0)
        elif said == DONE:
            record.update(state=DONE, ended=now, errors=0)
        elif said == ERROR and first and refuse_first:
            # the first look is made while the agent waits for the answer: a read that does not work is repaired now, not after three more tries
            record.update(state=STOPPED, ended=now, why="job.first_failed")
        elif said == EMPTY and record["empty"] >= EMPTY_LIMIT and now - float(record.get("created") or now) >= EMPTY_GRACE:
            record.update(state=BLIND, ended=now, why="job.empty", errors=0)  # nothing at all, again and again: the read finds no row of this run (a wrong start time, a wrong name)
        elif said == ERROR:
            record["errors"] = int(record.get("errors") or 0) + 1
            record["errors_all"] = int(record.get("errors_all") or 0) + 1
            if record["errors"] >= limits["error_limit"]:
                record.update(state=BLIND, ended=now, why="job.errors")
        else:
            record["errors"] = 0
        if record["state"] in ENDED:
            record["unseen"] = int(max(0, now - float(before)))  # it ended somewhere in this time before the look that saw it
        if record["state"] == WATCHING:
            if now - float(record.get("created") or now) >= float(record.get("give_up") or 0):
                record.update(state=TIMEOUT, ended=now, why="job.gave_up")
            else:
                record["next_at"] = now + int(record.get("every") or limits["every_default_low"])
        return dict(record)

    result = update(root, task, change)
    if result is not None:
        _log(root, task, result, {"at": now, "code": code, "said": said, "state": result.get("state"), "why": why})
        if result.get("state") in (DONE, TIMEOUT):
            _remember(root, result, limits)
    return result


def _remember(root: Path, record: Dict[str, Any], limits: Dict[str, int]) -> None:
    """A watched job ended well (its time), or was watched until give-up and still ran ("at least"): keep the run when it was handed over with `--job` and its whole time (the time it had run
    when handed over, and the time watched) reached `warm_minutes`. A job that failed, was stopped or could not be seen is not kept. Never in the way of the watch."""
    try:
        if not record.get("job"):
            return
        whole = int(record.get("ran") or 0) + int(max(0, float(record.get("ended") or 0) - float(record.get("created") or 0)))
        longjobs.note(root, str(record.get("system") or ""), str(record.get("env") or ""), str(record["job"]), whole, record.get("state") == TIMEOUT, warm_seconds(limits),
                      at=float(record.get("ended") or time.time()), run_id=str(record.get("id") or ""))
    except Exception:  # noqa: BLE001
        return


def look_failed(root: Path, task: str, watch_id: str, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """A look that could not be made at all (a lock, a disk error): one error, and the next look after the interval."""
    now = time.time() if now is None else now
    return _settle(root, task, watch_id, now, ERROR, why="", code=None, text="", limits=settings_of(root))


def calling_to_unsure(root: Path) -> int:
    """At the board's start: a job left `calling` by a board that stopped while it sent is `unsure` (LJ-17): not sent again by the board; the hooks and the wait may still tell it."""
    count = 0
    for task in all_tasks(root):
        if not any(item.get("told") == "calling" for item in read(root, task)):
            continue

        def change(items: List[Dict[str, Any]]) -> int:
            changed = 0
            for item in items:
                if item.get("told") == "calling":
                    item["told"] = "unsure"
                    changed += 1
            return changed

        count += update(root, task, change)
    return count


def due(root: Path, now: Optional[float] = None, names: Optional[List[str]] = None) -> List[Tuple[str, str]]:
    """(task, id) of the watched jobs whose look is due, the most overdue first."""
    now = time.time() if now is None else now
    found = [(float(item.get("next_at") or 0), task, item["id"]) for task, item in watching(root, names) if float(item.get("next_at") or 0) <= now]
    return [(task, watch_id) for _at, task, watch_id in sorted(found)]


def next_due(root: Path, names: Optional[List[str]] = None) -> Optional[float]:
    """When the next look is due; None when nothing is watched."""
    times = [float(item.get("next_at") or 0) for _task, item in watching(root, names)]
    return min(times) if times else None


def look_all_now(root: Path, now: Optional[float] = None) -> int:
    """LJ-8: after a board start or a wake from sleep, every watched job is looked at at once, not after a full interval. How many."""
    now = time.time() if now is None else now
    count = 0
    for task in all_tasks(root):
        def change(items: List[Dict[str, Any]]) -> int:
            changed = 0
            for item in items:
                if item.get("state") == WATCHING and float(item.get("next_at") or 0) > now:
                    item["next_at"] = now
                    changed += 1
            return changed

        if any(item.get("state") == WATCHING for item in read(root, task)):
            count += update(root, task, change)
    return count


def open_tasks(root: Path, names: List[str]) -> List[str]:
    """Of these tasks, the ones the board still has something to do for: a job that is watched, or one whose end the agent was not told of."""
    return [name for name in names if any(item.get("state") == WATCHING or (item.get("state") in TELL and item.get("told") not in TOLD_DONE + ("unsure",)) for item in read(root, name))]


def set_state(root: Path, task: str, watch_id: str, state: str, why: str = "", now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """Stop (`stopped`), or watch again (`watching`: the person's "watch again" / "try again" / "wait longer"). Watching again counts its errors from none and
    moves `give_up` on by its first length."""
    now = time.time() if now is None else now

    def change(items: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        record = next((item for item in items if item.get("id") == watch_id), None)
        if record is None:
            return None
        if state == WATCHING:
            if record.get("state") in ENDED:
                return dict(record)  # it ended: nothing to watch
            first_length = max(int(record.get("give_up") or 0), 60)
            if record.get("state") == TIMEOUT or now - float(record.get("created") or now) >= first_length:
                record["give_up"] = int(now - float(record.get("created") or now)) + first_length
            if record.get("state") in LOST:
                record.update(told="", told_at=None)  # watched again: its next end is news again
            record.update(state=WATCHING, ended=None, why="", errors=0, next_at=now)
        else:
            if record.get("state") != WATCHING:
                return dict(record)
            record.update(state=state, ended=now, why=why)
        return dict(record)

    return update(root, task, change)


def told(root: Path, task: str, watch_id: str, how: str, now: Optional[float] = None) -> bool:
    """The agent has the end of this job (`how` in TOLD_DONE), or the board is at it (`calling`), or a send had no clear answer (`unsure`).
    A record already told stays as it is: one end is given once. True when this call marked it."""
    now = time.time() if now is None else now

    def change(items: List[Dict[str, Any]]) -> bool:
        record = next((item for item in items if item.get("id") == watch_id), None)
        if record is None or record.get("told") in TOLD_DONE or (how == "calling" and (record.get("told") in ("calling", "unsure") or record.get("state") not in TELL)):
            return False  # `calling` only for a job there is something to tell of: one watched again meanwhile is left alone
        record.update(told=how, told_at=now)
        return True

    return bool(update(root, task, change))


def claim(root: Path, task: str, watch_ids: List[str], how: str, now: Optional[float] = None) -> List[Dict[str, Any]]:
    """Mark these ended or lost records as told (`how`) in one step, and return the ones this call marked: the others were told already, by another route.
    One route wins: the warm wait, the stop hook, the prompt hook or the board, whichever comes first (LJ-16)."""
    now = time.time() if now is None else now

    def change(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out = []
        for item in items:
            if item.get("id") in watch_ids and item.get("state") in TELL and item.get("told") not in TOLD_DONE and item.get("told") != "calling" and (how == "wait" or item.get("told") != "unsure"):
                item.update(told=how, told_at=now)
                out.append(dict(item))
        return out

    return update(root, task, change)


def untold(root: Path, task: str) -> List[Dict[str, Any]]:
    """The jobs of this task that ended, or that the board can no longer see, and that the agent has not been told of (and the board is not at)."""
    return [item for item in read(root, task) if item.get("state") in TELL and item.get("told") not in TOLD_DONE and item.get("told") not in ("calling", "unsure")]  # `unsure`: the board's message may have arrived; only the person sends it again


def ready_to_wake(root: Path, task: str) -> List[Dict[str, Any]]:
    """LJ-13: the jobs to wake the agent for now. A failed one, or one the board can no longer see, at once (the agent has something to do); done ones only when
    nothing else of the task is still watched (one wake for all)."""
    items = read(root, task)
    ended = [item for item in items if item.get("state") in TELL and item.get("told") not in TOLD_DONE and item.get("told") not in ("calling", "unsure")]
    if not ended:
        return []
    if any(item.get("state") == FAILED or item.get("state") in LOST for item in ended):
        return ended
    if any(item.get("state") == WATCHING for item in items):
        return []
    return ended


def only_lost(records: List[Dict[str, Any]]) -> bool:
    """Every one of these is a job the board can no longer see: the words around the message must not say "ended"."""
    return bool(records) and all(item.get("state") in LOST for item in records)


def _output(root: Path, task: str, record: Dict[str, Any]) -> str:
    try:
        return out_file(root, task, record).read_text(encoding="utf-8")
    except OSError:
        return ""


def last_line(text: str) -> str:
    """The last line with words in it, cut: where a program says what went wrong."""
    lines = [line.strip() for line in str(text or "").splitlines() if line.strip()]
    return lines[-1][:300] if lines else "-"


def lost_why(record: Dict[str, Any], full: str, say: Callable[..., str]) -> str:
    """Why the board stopped looking, with the fact the agent needs: the give-up time; how many looks failed and the last line they printed; what the gate said."""
    if record.get("state") == TIMEOUT:
        return say("job.lost.timeout", give_up=short_time(float(record.get("give_up") or 0)))
    if record.get("why") == "job.errors":
        return say("job.lost.errors", count=int(record.get("errors") or 0), line=last_line(full or str(record.get("last_tail") or "")))
    if record.get("why") == "job.empty":
        return say("job.lost.empty", count=int(record.get("empty") or 0))
    return say("job.lost.gate", why=say(record.get("why") or "job.unjudged", system=record.get("system") or "-"))


def wake_text(root: Path, task: str, records: List[Dict[str, Any]], say: Callable[..., str]) -> str:
    """LJ-14: the one message that tells the agent everything: per job its name, how it ended, how long it ran, the last lines of output (redacted),
    the file with all of it, and what the agent wrote it would do next. `say(key, **values)` gives the words.
    The jobs the board can no longer see (`LOST`) come in a part of their own: that is not a result, and the agent is told to look once itself."""
    parts = []
    ended = [record for record in records if record.get("state") not in LOST]
    lost = [record for record in records if record.get("state") in LOST]
    if ended:
        parts.append(say("job.wake.head", count=len(ended)))
        for record in ended:
            ran = short_time(float(record.get("ended") or time.time()) - float(record.get("created") or 0))
            parts.append(say("job.wake.item", label=record.get("label", ""), state=say(STATE_WORDS.get(str(record.get("state")), "job.state.stopped")), ran=ran, unseen=short_time(float(record["unseen"] if record.get("unseen") is not None else record.get("every") or 0)),
                             out=out_relative(root, task, record), tail=tail(_output(root, task, record)) or "-", then=record.get("then") or "-"))
        parts.append(say("job.wake.tail"))
    if lost:
        parts.append(say("job.lost.head", count=len(lost)))
        for record in lost:
            ran = short_time(float(record.get("ended") or time.time()) - float(record.get("created") or 0))
            full = _output(root, task, record)
            parts.append(say("job.lost.item", label=record.get("label", ""), why=lost_why(record, full, say), ran=ran, looks=int(record.get("looks") or 0),
                             probe=record.get("probe", ""), done=record.get("done") or "-", fail=record.get("fail") or "-", out=out_relative(root, task, record) if full else "-", tail=tail(full) or "-", then=record.get("then") or "-"))
        parts.append(say("job.lost.tail"))
    return "\n\n".join(parts)


def page(root: Path, task: str, say: Callable[..., str], now: Optional[float] = None) -> List[Dict[str, Any]]:
    """The jobs the page shows for this task: what runs, what went wrong, what ended lately (PAGE_KEEP), and one the person stopped watching lately (it can be watched again).
    Not shown: a hand-over whose first look failed (the agent has the answer) and the jobs of a closed task. Only measured times go out as facts; `expect` is the agent's guess."""
    now = time.time() if now is None else now
    rows = []
    for item in read(root, task):
        state, sent, ended = item.get("state"), item.get("told") or "", float(item.get("ended") or 0)
        if state == STOPPED and (item.get("why") != "job.stopped" or now - ended > PAGE_KEEP):
            continue
        if state in TELL and now - ended > (PAGE_KEEP if sent in TOLD_DONE else PAGE_KEEP_UNSURE):
            continue
        why = lost_why(item, _output(root, task, item), say) if state in LOST else ""
        rows.append({
            "id": item["id"], "label": item.get("label", ""), "state": state, "told": sent, "created": item.get("created"), "ended": item.get("ended"), "expect": int(item.get("expect") or 0),
            "give_up": int(item.get("give_up") or 0), "system": item.get("system", ""), "env": item.get("env", ""), "last_at": item.get("last_at"), "last": last_line(item.get("last_tail", ""))[:200],
            "next_at": item.get("next_at") if state == WATCHING else None, "then": item.get("then", ""), "probe": item.get("probe", ""), "done": item.get("done", ""), "fail": item.get("fail", ""),
            "looks": item.get("looks", 0), "errors": item.get("errors_all", 0), "why": why, "out": out_relative(root, task, item),
        })
    return rows


def send_again(root: Path, task: str, watch_id: str) -> bool:
    """The person's "tell the agent again": the board's message had no clear answer (`unsure`), so it counts as not sent. True when there was one."""
    def change(items: List[Dict[str, Any]]) -> bool:
        record = next((item for item in items if item.get("id") == watch_id and item.get("told") == "unsure" and item.get("state") in TELL), None)
        if record is None:
            return False
        record.update(told="", told_at=None)
        return True

    return bool(update(root, task, change))


def warm_seconds(limits: Dict[str, int]) -> int:
    """LJ-1: the most a turn waits warm. The break-even point would come first only for a chat far over 130k, which the board does not know yet (brain-route
    is not merged): so it is the person's cap, `warm_minutes`."""
    return limits["warm_minutes"] * 60


def board_alive(root: Path) -> bool:
    """Does this copy's board run (the 1.9 core: `board-serve.json` says `core: hub` and names a process that runs)? Read without loading the board."""
    from .paths import board_serve_file
    from .procrun import pid_alive

    try:
        found = json.loads(board_serve_file(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    pid = found.get("pid") if isinstance(found, dict) else None
    return isinstance(found, dict) and found.get("core") == "hub" and isinstance(pid, int) and not isinstance(pid, bool) and pid_alive(pid)


def add_warm(root: Path, task: str, watch_id: str, seconds: float) -> int:
    """Count warm waiting on this job (LJ-1: at most `warm_minutes` over all the agent's waits on it). The total after."""
    def change(items: List[Dict[str, Any]]) -> int:
        record = next((item for item in items if item.get("id") == watch_id), None)
        if record is None:
            return 0
        record["warm_used"] = int(record.get("warm_used") or 0) + int(seconds)
        return record["warm_used"]

    return int(update(root, task, change) or 0)


def task_of(root: Path, watch_id: str) -> Optional[str]:
    """The task that has this job."""
    return next((task for task in all_tasks(root) if find(root, task, watch_id) is not None), None)
