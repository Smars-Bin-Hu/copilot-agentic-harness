"""`harness job watch | wait | stop` (1.9, the long job watch): the agent hands a started job over to the harness, waits for it warm for a while, or stops watching it.

The records and the looks are in core.watches; this is the command line. `watch` judges the read as the gate does (the hook already judged it when the agent ran
the command: it reads `--probe` as it reads `harness wait --run`), keeps the record, has it looked at once (by the board, when it runs, in at most
`watch.first_probe_seconds`; else here) and says what to do next (LJ-1): a job expected to run longer than `watch.warm_minutes` is left to the board at once;
a shorter one is waited for with `harness job wait <id>`, at most `warm_minutes` over all waits on it, then left to the board too.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from core import approvals, config, messages, notify, tasks, watches
from core.paths import cli_command

from .commands import CommandError

POLL_SECONDS = 1.0
RAN_MAX = 7 * 86400  # `--ran` is cut at a week
AGAIN_SECONDS = 5.0  # the board is told of a new job again this often until it has looked: a notice is one small request nobody answers, and it may be lost


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, command=cli_command(), **values)


def _error(error: watches.WatchError) -> CommandError:
    return CommandError(say(error.key, **error.values))


def _task(root: Path, named: str) -> str:
    """The task named (its folder name), or the one open task."""
    if named:
        name = Path(named.replace("\\", "/")).name
        if not tasks.read(root, "%s/%s" % (tasks.TASKS_DIR, name)):
            raise CommandError(say("job.no_task", task=name))
        return name
    open_tasks = [folder for folder in tasks.folders(root) if (tasks.read(root, folder) or {}).get("status") == "open"]
    if len(open_tasks) != 1:
        raise CommandError(say("job.which_task"))
    return Path(str(open_tasks[0])).name


def _lap_seconds(root: Path) -> int:
    try:
        return approvals.wait_settings(config.policy_or_empty(root, "gate"))["lap_seconds"]
    except Exception:  # noqa: BLE001
        return approvals.wait_settings({})["lap_seconds"]


def _facts(root: Path, task: str, record: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": record["id"], "task": task, "label": record.get("label", ""), "state": record.get("state"), "system": record.get("system", ""),
            "env": record.get("env", ""), "last_output": record.get("last_tail", ""), "out": watches.out_relative(root, task, record),
            "expect": watches.short_time(record.get("expect") or 0), "every": watches.short_time(record.get("every") or 0)}


def watch(root: Path, label: str, probe: str, done: str, fail: str, expect: str, give_up: str = "", every: str = "", then: str = "", task: str = "",
          runner: Optional[Callable[[str], Any]] = None, board: Optional[bool] = None, clock: Callable[[], float] = time.monotonic,
          sleep: Callable[[float], None] = time.sleep, job: str = "", ran: str = "") -> Dict[str, Any]:
    name = _task(root, task)
    limits = watches.settings_of(root)
    try:
        expect_s = watches.seconds_of(expect)
        give_up_s = watches.seconds_of(give_up) if give_up else None
        every_s = watches.seconds_of(every) if every else None
        watches.check_patterns(done, fail)
        ran_s = min(watches.seconds_of(ran), RAN_MAX) if str(ran or "").strip() else 0
    except watches.WatchError as error:
        raise _error(error) from None
    job = watches.longjobs.clean_name(job)
    ok, system, env, why = watches.judge(root, probe, watches.folder_of(root, name))
    if not ok:
        raise CommandError(say(why, system=system or "-"))
    try:
        record = watches.register(root, name, label, probe, done, fail, expect_s, give_up_s, every_s, then, system, env, limits=limits, job=job, ran=ran_s)
    except watches.WatchError as error:
        raise _error(error) from None
    notify.changed(root, name, "watch")
    board = watches.board_alive(root) if board is None else board
    looked = None
    if board:  # LJ-2: the board looks first, so the agent learns now whether the board's environment can run the read
        until = clock() + limits["first_probe_seconds"]
        again = clock() + AGAIN_SECONDS
        while clock() < until:
            found = watches.find(root, name, record["id"])
            if found is None or found.get("looks"):
                looked = found
                break
            if clock() >= again:
                notify.changed(root, name, "watch")
                again = clock() + AGAIN_SECONDS
            sleep(POLL_SECONDS)
    if looked is None:
        looked = watches.look(root, name, record["id"], runner=runner, limits=limits) or watches.find(root, name, record["id"]) or record
        by = "here"
    else:
        by = "board"
    notify.changed(root, name, "wait")
    facts = _facts(root, name, looked)
    state = looked.get("state")
    nojob = "" if job else " " + say("longjob.nojob")  # no `--job`: nothing is kept of this run, and the answer says so
    if state == watches.STOPPED and looked.get("why") == "job.done_at_once":
        return {**facts, "exit_code": 1, "next": say("job.next.at_once", id=record["id"])}
    if state == watches.STOPPED and looked.get("why") == "job.first_failed":
        return {**facts, "exit_code": 1, "next": say("job.next.first_failed", line=watches.last_line(str(looked.get("last_tail") or "")), out=facts["out"])}
    if state == watches.BLIND:
        watches.claim(root, name, [record["id"]], "wait")  # the agent has it here, in this answer: no wake for it later
        return {**facts, "exit_code": 1, "next": say("job.next.blind", why=say(looked.get("why") or "job.errors", system=system), id=record["id"])}
    warm = watches.warm_seconds(limits)
    first = say("job.first.retry" if looked.get("errors") else "job.first.empty" if looked.get("empty") else "job.first.board" if by == "board" else "job.first.here", line=watches.last_line(str(looked.get("last_tail") or "")))
    if not board:
        return {**facts, "looked_by": by, "next": first + " " + say("job.next.no_board", id=record["id"], minutes=warm // 60) + nojob}
    if expect_s > warm:
        return {**facts, "looked_by": by, "next": first + " " + say("job.next.leave", id=record["id"], minutes=warm // 60) + nojob}
    return {**facts, "looked_by": by, "next": first + " " + say("job.next.warm", id=record["id"], minutes=warm // 60) + nojob}


def wait(root: Path, watch_id: str, runner: Optional[Callable[[str], Any]] = None, board: Optional[bool] = None, clock: Callable[[], float] = time.monotonic,
         sleep: Callable[[float], None] = time.sleep, lap: Optional[int] = None) -> Dict[str, Any]:
    """Wait warm for one lap (`wait.lap_seconds`), never past `warm_minutes` over all waits on this job. Returns at once when the job ends (and the agent then has it:
    told `wait`). With no board, this looks at the job itself when a look is due."""
    name = watches.task_of(root, watch_id)
    if name is None:
        raise CommandError(say("job.none", id=watch_id or "-"))
    limits = watches.settings_of(root)
    record = watches.find(root, name, watch_id) or {}
    ahead = float(record.get("created") or 0) + float(record.get("expect") or 0) - time.time()  # how long it should still run
    if record.get("state") == watches.WATCHING and ahead > watches.warm_seconds(limits) and (watches.board_alive(root) if board is None else board):
        return {**_facts(root, name, record), "waiting": True, "next": say("job.next.leave", id=watch_id, minutes=watches.warm_seconds(limits) // 60)}  # `job watch` said so too: a wait here only holds the turn
    left = watches.warm_seconds(limits) - int(record.get("warm_used") or 0)
    lap = min(_lap_seconds(root) if lap is None else lap, max(0, left))
    started = clock()
    shown = -1
    try:
        while True:
            record = watches.find(root, name, watch_id)
            if record is None:
                raise CommandError(say("job.none", id=watch_id))
            if record.get("state") != watches.WATCHING:
                return _ended(root, name, record, clock() - started)
            board_now = watches.board_alive(root) if board is None else board
            if not board_now and float(record.get("next_at") or 0) <= time.time():
                watches.look(root, name, watch_id, runner=runner, limits=limits)
                notify.changed(root, name, "wait")
                continue
            spent = clock() - started
            if spent >= lap:
                break
            if int(spent) // 30 != shown:  # a line every 30 seconds, so the terminal shows it is alive
                shown = int(spent) // 30
                print(say("job.round", seconds=int(spent), state=say(watches.STATE_WORDS.get(str(record.get("state")), "job.state.stopped"))), file=sys.stderr, flush=True)
            sleep(min(POLL_SECONDS * 15, max(0.0, lap - spent)) if not board_now else min(POLL_SECONDS, max(0.0, lap - spent)))
    finally:
        watches.add_warm(root, name, watch_id, clock() - started)
    record = watches.find(root, name, watch_id) or record
    used = int(record.get("warm_used") or 0)
    facts = _facts(root, name, record)
    if used >= watches.warm_seconds(limits):
        return {**facts, "waiting": True, "next": say("job.next.spent", id=watch_id, minutes=watches.warm_seconds(limits) // 60)}
    return {**facts, "waiting": True, "again": True, "next": say("job.next.again", id=watch_id, used=watches.short_time(used), minutes=watches.warm_seconds(limits) // 60)}


def _ended(root: Path, task: str, record: Dict[str, Any], seconds: float) -> Dict[str, Any]:
    facts = _facts(root, task, record)
    state = record.get("state")
    if state in watches.TELL:
        lost = state in watches.LOST  # timeout, blind: the wait gives it too (told `wait`), in the words of a job that can no longer be seen
        mine = watches.claim(root, task, [record["id"]], "wait")
        notify.changed(root, task, "wait")
        if not mine:
            return {**facts, **({"exit_code": 1} if lost else {}), "next": say("job.next.told_lost" if lost else "job.next.told_already", id=record["id"])}
        text = watches.wake_text(root, task, [record], lambda key, **values: say(key, **values))
        return {**facts, "seconds": int(seconds), **({"exit_code": 1} if lost else {}), "next": text}
    return {**facts, "exit_code": 1, "next": say("job.next.state", state=say(watches.STATE_WORDS.get(str(state), "job.state.stopped")), why=say(record.get("why") or "job.stopped", system=record.get("system", "")))}


def stop(root: Path, watch_id: str) -> Dict[str, Any]:
    name = watches.task_of(root, watch_id)
    if name is None:
        raise CommandError(say("job.none", id=watch_id or "-"))
    record = watches.set_state(root, name, watch_id, watches.STOPPED, why="job.stopped")
    notify.changed(root, name, "wait")
    return {**_facts(root, name, record or {"id": watch_id}), "next": say("job.next.stopped", id=watch_id)}


def register(subparsers: Any, repo_root: Callable[[], Path]) -> None:
    job = subparsers.add_parser("job", help="watch a job you started on a server (a SQL Agent job, a pipeline run): the board looks at it and wakes this chat once when it ends")
    inner = job.add_subparsers(dest="job_command", required=True)
    watching = inner.add_parser("watch", help="hand a started job over: how to look at it, what output means done and failed, how long it should take")
    watching.add_argument("--label", required=True, help="a short name for the person, e.g. \"DEV load_orders run 4711\"")
    watching.add_argument("--probe", required=True, help="the read-only command of a listed system that shows the job's state, whole, in quotes; it must name THIS run (its id, or a start time after you started it), not the job's last run, and print something while the job runs")
    watching.add_argument("--done", required=True, help="a regular expression: the output means the job ended well")
    watching.add_argument("--fail", default="", help="a regular expression: the output means the job failed (checked first)")
    watching.add_argument("--expect", required=True, help="how long it should take: 20m, 90m, 2h")
    watching.add_argument("--give-up", default="", help="stop looking after this long (default 6h; 24h when --expect is 6h or more; at most 24h)")
    watching.add_argument("--every", default="", help="time between looks (default: --expect / 15, at least 20s for a job of up to 15m, 2m to 15m for a longer one; not under 1m when you give it)")
    watching.add_argument("--then", default="", help="one sentence: what you will do first when it ends (it comes back in the message that wakes you)")
    watching.add_argument("--job", default="", help="the job's fixed name (the SQL Agent job, the ADO release or pipeline definition; never the number of this run): the harness remembers how long it runs, and tells you next time. Without it nothing is kept")
    watching.add_argument("--ran", default="", help="for a job somebody else started: how long it had run when you handed it over (20m, 2h), read from the system; the time kept is that plus the time watched")
    watching.add_argument("--task", default="", help="the task (its name); left out, the one open task")
    watching.set_defaults(handler=lambda a: watch(repo_root(), a.label, a.probe, a.done, a.fail, a.expect, a.give_up, a.every, a.then, a.task, job=a.job, ran=a.ran))
    waiting = inner.add_parser("wait", help="wait warm for a watched job in this turn: one lap (4 minutes), at most 15 minutes over all waits on it")
    waiting.add_argument("id")
    waiting.set_defaults(handler=lambda a: wait(repo_root(), a.id))
    stopping = inner.add_parser("stop", help="stop watching a job (the job itself goes on)")
    stopping.add_argument("id")
    stopping.set_defaults(handler=lambda a: stop(repo_root(), a.id))
