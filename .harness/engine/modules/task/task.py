"""A task: one agent, a task folder, and two approvals by the person (the plan, the promote).

  (tasklife.py)       task new, task open, task upgrade, task list: the life of a task
  task approve-plan   the person approves PLAN.md (terminal only); until then the gate keeps DEV/ closed. Results that
                      do not go back to a repository (an RCA, a design) are written at the top of the task folder and need no plan
  task fetch          a file of a target repository as its base branch has it, copied to DEV/<repo>/<path>; the same
                      bytes are kept under .task/base/ so a diff needs no look into the repository
  task delete         a fetched file is to be deleted in the repository; a file the task made is taken out of DEV/
  task diff           what DEV/ changes against the fetched versions, written to CHANGES.diff
  task promote        checked for every repository, approved by the person, written to a new branch (`promote_target`).
                      A file directly in DEV/ (not under a repository name) is not written back; the plan lists it
  task close          the session lets go of the task; the report is written. The folder stays where it is

The state is `<task>/.task/task.json`; only the CLI writes it.
"""

from __future__ import annotations

import difflib
import hashlib
import os
from datetime import datetime
import re
import shutil
import stat
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple
from urllib.parse import quote

from core import approval, filecache, messages, notify, standards, targets, tasks
from core.lazywork import LazyModule
from core.paths import board_serve_port, cli_command, utc_now
from core.state import admin_on, atomic_write, move_aside, session, state_lock, state_path

from . import common, promote_target
from .common import CommandError, StateRefused

unattended = LazyModule("core.unattended")  # loaded when a next step is asked for, not with the command line (test_cli_imports)

SCHEMA_VERSION = 1
EVENTS_KEPT = 200
SESSIONS_KEPT = 100
SKIP_TOP = ("_deleted",)
RECHECK_AFTER = 3.0  # seconds: an approval answered later than this after its plan was looked at is looked at again before it is kept (a person reading the screen in a terminal)
HINT_NAMES = ("fetch", "refetch", "set_branch", "rename_branch", "drop", "stray")


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, command=cli_command(), **values)


def hints() -> Dict[str, str]:
    """What to do about each kind of promote problem. `fetch` keeps its `{key}` for the file it is about."""
    return {name: messages.table(messages.language()).get(f"promote.hint.{name}", "") for name in HINT_NAMES}


# --- state ---------------------------------------------------------------------------------------


def name_of(task: str) -> str:
    return task.rstrip("/").rsplit("/", 1)[-1]


def default_branch(task: str, number: int, kind: str = "", created: str = "") -> str:
    """`feature/<name>` from the ASCII letters and digits of the name. A name that lost other letters (a Chinese name) and kept
    fewer than 6, or kept none, gets `feature/<kind>_<yyyymmdd>_<4 hex>`; the hex comes from the name, so it is the same every time."""
    name = name_of(task)
    text = re.sub(r"_+", "_", re.sub(r"[^A-Za-z0-9_]", "_", name)).strip("_")[:50].strip("_")
    kept = len(re.sub(r"[^A-Za-z0-9]", "", text))
    if not kept or (kept < 6 and not name.isascii()):
        day = re.sub(r"\D", "", created)[:8] or datetime.now().strftime("%Y%m%d")
        label = re.sub(r"[^a-z0-9]", "", kind.lower())[:20] or "task"
        text = f"{label}_{day}_{hashlib.sha1(name.encode('utf-8')).hexdigest()[:4]}"
    return f"feature/{text}" + (f"_r{number}" if number > 1 else "")


def read(root: Path, task: str) -> Dict[str, Any]:
    data = tasks.read(root, task)
    if data is None:
        refuse_damaged(root, task)
        raise CommandError(say("task.not_started", task=task, name=name_of(task)))
    return data


def refuse_damaged(root: Path, task: str) -> None:
    """W6-22: task.json is there and cannot be read (`tasks.damaged`): every reader says so, and nothing takes it for a task that never started (a fresh file would be written over it)."""
    if tasks.damaged(root, task):
        raise CommandError(say("task.damaged", task=task, file=tasks.state_file(root, task).relative_to(root).as_posix()))


def clear_waiting(data: Dict[str, Any]) -> bool:
    """The one way a wait mark ends because the person (or a new session of theirs) came back: the mark goes, and a stopped autorun run is stamped `answered`, so the next turn end is a plain wait from its own time
    (`tasklife.waiting`). `set_waiting(None)`, `attach` and a reopen all use it. True when something changed."""
    changed = data.get("waiting") is not None
    data["waiting"] = None
    run = data.get("autorun")
    ended = run.get("stopped") if isinstance(run, dict) else None
    if isinstance(ended, dict) and not ended.get("answered"):
        ended["answered"] = utc_now()
        changed = True
    return changed


@contextmanager
def locked(root: Path, task: str) -> Iterator[Dict[str, Any]]:
    """Lock task.json, yield its data, write it back if the block ends without an exception."""
    path = tasks.state_file(root, task)
    if not path.exists():
        read(root, task)
    with state_lock(path):
        data = read(root, task)
        yield data
        data["updated_at"] = utc_now()
        atomic_write(path, data)
    notify.changed(root, name_of(task))  # 1.9.x: after the lock is gone, only for a block that ended well; the notice names the folder, not the path; never raises


def note(data: Dict[str, Any], what: str, detail: str = "", **facts: Any) -> None:
    """One line of the audit trail the report prints. `facts` (F3 AP): what a page reads back instead of the words of `detail` (the code of a call, the files it was approved with)."""
    data.setdefault("events", []).append({"at": utc_now(), "round": data["round"], "what": what, "detail": detail, **({"facts": facts} if facts else {})})
    del data["events"][:-EVENTS_KEPT]


def require_open(data: Dict[str, Any]) -> None:
    if data["status"] != "open":
        raise StateRefused(say("task.closed.bare", name=name_of(data["task"])))


def open_tasks(root: Path) -> List[Dict[str, Any]]:
    found = []
    for name in tasks.folders(root):
        data = tasks.read(root, name)
        if data and data.get("status") == "open":
            found.append(data)
    return found


def resolve(root: Path, raw: str, waiting: Optional[Callable[[Dict[str, Any]], bool]] = None, what: str = "") -> str:
    """The task a command means. `raw` may be the folder path or just its name. Left out: the one open task (that `waiting` picks).

    `what`: which tasks `waiting` picks, for the refusal: `plan`, `promote`, `partial` (`open` when empty).
    """
    text = raw.strip()
    if text:
        if "/" not in text.replace("\\", "/").strip("/"):
            text = f"{tasks.TASKS_DIR}/{text}"
        return common.clean_task(root, text)
    found = [item for item in open_tasks(root) if waiting is None or waiting(item)]
    if not found:
        raise CommandError(say(f"task.resolve.none.{what or 'open'}"))
    if len(found) > 1:
        raise CommandError(say(f"task.resolve.many.{what or 'open'}", tasks=messages.joined(item["task"] for item in found)))
    return found[0]["task"]


def rel(root: Path, path: Path) -> str:
    return common.inside(root, path) or str(path)


# --- start, status, close ------------------------------------------------------------------------


def let_go_chat(root: Path, task: str, went_to: str) -> None:
    """1.9.13: the chat of `task` went on with another task (`task open` there): the task no longer names that chat as its own. A chat the board made is bound by the task's file first (`chat.how = "board"`),
    so the page of the task left behind went on showing the other task's work in Live. The model the person chose for it stays. Never raises: the move itself is done."""
    try:
        path = tasks.state_file(root, task)
        with state_lock(path):
            data = tasks.read(root, task)
            chat = (data or {}).get("chat")
            if not isinstance(chat, dict) or not chat.get("session"):
                return
            if chat.get("model"):
                data["chat"] = {"model": chat["model"]}
            else:
                data.pop("chat", None)
            note(data, "chat-left", went_to)
            atomic_write(path, data)
        notify.changed(root, name_of(task))
    except Exception:  # noqa: BLE001
        pass


def attach(root: Path, raw_task: str, session_id: str, surface: str = "vscode", branch: str = "", kind: str = "", tier: str = "") -> Dict[str, Any]:
    """The session picks the task up: the first time, again, or for a new round after a promote. Called by `task new` and `task open`.

    A session holds one task at a time. The one it leaves for this one stays open.
    """
    task = resolve(root, raw_task) if raw_task.strip() else ""
    if not task:
        raise CommandError(say("task.place", tasks_dir=tasks.TASKS_DIR))
    found = common.load_targets(root)
    branch_name = common.clean_branch(branch)
    if not state_path(root, surface, session_id).exists():
        raise CommandError(say("task.session.missing", session_id=session_id))
    path = tasks.state_file(root, task)
    path.parent.mkdir(parents=True, exist_ok=True)
    with session(root, surface, session_id) as state:
        if state.get("parent_session_id"):
            raise CommandError(say("task.session.subagent.open"))
        if admin_on(state):
            raise CommandError(say("task.session.admin.open"))
        other = state.get("active_task")
        left = other if other and other != task and (tasks.read(root, other) or {}).get("status") == "open" else ""
        with state_lock(path):
            data = tasks.read(root, task)
            resumed, new_round = data is not None, False
            if data is None:
                refuse_damaged(root, task)
                now = utc_now()
                data = {
                    "schema_version": SCHEMA_VERSION, "task": task, "name": name_of(task), "session_id": session_id, "surface": surface,
                    "status": "open", "created_at": now, "updated_at": now, "round": 1, "round_started_at": now,
                    "target_mode": found.configured, "branch": "", "targets": {}, "target_files": {}, "deletes": [],
                    "plan": {}, "promote": {"state": "none"}, "rounds": [], "events": [],
                    "kind": kind, "tier": tier, "waiting": None,
                }
                note(data, "start", say("task.note.session", session_id=session_id))
            else:
                state_now = data["promote"]["state"]
                if state_now == "partial":
                    raise CommandError(say("task.promote.partial.first", task=task))
                if data.get("status") == "closed" and state_now == "done":
                    from . import taskreopen  # it needs this module

                    if taskreopen.checks_running(data):  # a new round would move DEV/ away under the check after the close (review 1 of 1.8.21)
                        raise CommandError(say("reopen.refused.checks", task=name_of(task)))
                if data.get("status") == "closed":
                    data.pop("deliver_taken", None)  # `tasklife.TAKEN`
                    data.pop("deliver", None)  # 1.9.32: the delivery belonged to the round that was closed; a Stop of the reopened task must not offer it again
                if state_now == "done":
                    new_round = True
                    archive_round(root, task, data)
                # `task`: a folder the person moved (from the place of before 1.1.0) keeps its state and gets its new path
                data.update(task=task, name=name_of(task), status="open", session_id=session_id, surface=surface, target_mode=found.configured)
                note(data, "new-round" if new_round else "resume", say("task.note.session", session_id=session_id))
            # Every pick-up, for the report: which sessions' logs hold this task's time.
            data.setdefault("sessions", []).append({"session_id": session_id, "surface": surface, "at": utc_now()})
            del data["sessions"][:-SESSIONS_KEPT]
            clear_waiting(data)  # a session picks it up: the person is back, in this chat or a new one
            if data.get("paused"):  # a session picks it up: it is no longer put aside
                data["paused"] = None
                note(data, "unpause", say("task.note.session", session_id=session_id))
            asked = (state["modules"].get("task") or {}).get("review_n")
            if isinstance(asked, int) and not isinstance(asked, bool):
                from . import taskreview  # it needs this module

                asked = min(asked, taskreview.settings(root)["max_n"])
                # The user wrote [review]=n in the prompt that goes on to make or open the task: it holds for the whole task.
                review = data.setdefault("review", {"n": 0, "rounds": [], "extra": 0, "waived": None})
                if review.get("n") != asked:
                    review["n"] = asked
                    note(data, "review", f"n={asked}")
            if branch_name:
                data["branch"] = branch_name
            elif found.configured and not data["branch"]:
                data["branch"] = default_branch(task, data["round"], str(data.get("kind") or ""), str(data.get("created_at") or ""))
            if data.get("tier") == "full":
                tasks.dev_dir(root, task).mkdir(parents=True, exist_ok=True)
            data["updated_at"] = utc_now()
            halted = False
            if data.get("halt"):
                from . import autorun  # noqa: PLC0415 - it needs this module

                halted = autorun.standing(data)  # a halt lifted before is over: the workers that run now are not the stopped ones
                autorun.lift(data)  # K1: the task picked up in a chat (a new chat after a Stop): its subagents from now on run
            atomic_write(path, data)
        state["active_task"] = task
        state.pop("after_review", None)  # a task picked up ends the checks after the close this session was doing (1.8.18)
        from . import tasklife  # noqa: PLC0415 - it needs this module

        told = tasklife.skill_hint(root, data, state, reasons=True)  # the turn that opens the task has had no prompt of the task yet, so the skills that fit it are named here, with what each is for; the chat remembers it was told
        head = (state["modules"].get("task") or {}).get("prompt")
        if isinstance(head, dict):  # 1.9.15: the turn that picks the task up: the lines of its QUESTIONS.md ticked before now are not this turn's (`autorun.adopt_ticks`); the prompt came before the task was this session's
            try:
                from core import autorunfiles

                head["ticked"] = autorunfiles.loose_ticks(root, task)
            except Exception:  # noqa: BLE001 - not known: no tick of this turn is taken
                head.pop("ticked", None)
    if halted:
        autorun.end_halted(root, task)
    notify.changed(root, name_of(task))  # 1.9.x: `task open` wrote task.json and told nobody; the board watches that file slowly now (the notice names the folder; never raises)
    if left:
        let_go_chat(root, left, name_of(task))
    approved = tasks.plan_approved(root, task, data)
    result: Dict[str, Any] = {
        "task": task, "round": data["round"], "resumed": resumed and not new_round, "new_round": new_round,
        "plan_approved": approved, "kind": data.get("kind", ""), "tier": data.get("tier", ""), "left_open": left,
        "next": next_step(root, task, data),
    }
    if found.configured:
        result.update(branch=data["branch"], target_repos=found.names())
    if told:
        result["skills"] = told
        result["kind_skills"] = told  # the key of 1.9, the same text
    return result


def keep_diff(root: Path, task: str, data: Dict[str, Any], number: int) -> str:
    """Save what the round changed as `CHANGES_r<n>.diff` (the same diff as `task diff`); the path, or "" when there is none to keep."""
    path = tasks.task_dir(root, task) / f"{Path(tasks.CHANGES_NAME).stem}_r{number}{Path(tasks.CHANGES_NAME).suffix}"
    try:
        items, text = changes(root, task, data)
        if not any(item["action"] != "unchanged" for item in items):
            return ""
        common.write_text(path, text)
        return rel(root, path)
    except Exception:  # noqa: BLE001 - a diff that cannot be made must not stop the new round
        return ""


def _move(root: Path, task: str, source: Path, target: Path) -> None:
    """Move a part of the old round aside. Still refused after the retries: a plain error (which folder, why, try again) and task.json is not written."""
    try:
        move_aside(source, target)
    except PermissionError as error:
        raise CommandError(say("task.round.move_refused", what=rel(root, source), to=rel(root, target), task=name_of(task))) from error


def archive_round(root: Path, task: str, data: Dict[str, Any]) -> None:
    """A promoted task that is started again begins a new round: the old result moves aside, the plan needs a new approval."""
    number = data["round"]
    dev = tasks.dev_dir(root, task)
    kept = dev.parent / f"{tasks.DEV_NAME}_r{number}"
    diff_file = keep_diff(root, task, data, number)  # before the base goes: the round's diff cannot be made again after that
    plan = tasks.plan_file(root, task)
    old_plan = plan.with_name(f"{plan.stem}_r{number}{plan.suffix}")
    moved_plan = plan.is_file() and not old_plan.exists()
    if moved_plan:
        _move(root, task, plan, old_plan)  # the new round starts without a plan, so the old one cannot be approved again by mistake
    if dev.is_dir() and any(dev.iterdir()) and not kept.exists():
        try:
            _move(root, task, dev, kept)
        except CommandError:
            if moved_plan:
                try:
                    move_aside(old_plan, plan)  # put the plan back: the task stays as it was, and the person can try again
                except OSError:
                    pass
            raise
    shutil.rmtree(str(tasks.base_dir(root, task)), ignore_errors=True)  # only after the moves: a refused move leaves the round whole
    req_before = unconfirm_req(root, task, data, number)
    data["rounds"].append({
        "round": number, "started_at": data.get("round_started_at", ""), "plan": data.get("plan", {}), "promote": data["promote"],
        "branch": data["branch"], "dev": rel(root, kept), "diff_file": diff_file, "plan_file": rel(root, old_plan) if old_plan.exists() else "", "files": sorted(data["target_files"]) + sorted(data.get("manual_files") or {}), "deletes": list(data["deletes"]),
        **({"req": req_before} if req_before else {}),
    })
    data.update(round=number + 1, round_started_at=utc_now(), targets={}, target_files={}, manual_files={}, deletes=[], plan={}, promote={"state": "none"}, branch="")


def unconfirm_req(root: Path, task: str, data: Dict[str, Any], number: int) -> Dict[str, Any]:
    """A new round asks the person to confirm REQ.md again (1.8.21): the harness, which filled the confirmation line, sets it back to "not yet", keeping what it said in brackets,
    and forgets what was confirmed (`data["req"]`). Returns what round `number` had (`confirmed_at`, `confirmed_sha256`, `line`), for its record; {} when nothing was confirmed.
    A REQ.md that cannot be read or written is left as it is: the round is archived all the same (the confirmation then still shows, as before 1.8.21)."""
    before = dict(data.get("req") or {})
    path = tasks.task_dir(root, task) / tasks.REQ_FILE
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return before
    lines = text.splitlines(keepends=True)
    for index, line in enumerate(lines):
        found = _CONFIRM_LINE.match(line)
        if not found:
            continue
        value = found.group(2).strip()
        from . import taskreview  # it needs this module

        if not taskreview.confirm_line_filled(line):
            break
        word = "zh" if "确认" in found.group(1) else "en"  # the language of the line, not of the setting (as `fill_confirmation`)
        again = messages.table(word)["req.unconfirm.line"].format(round=number, value=value)
        lines[index] = f"{found.group(1)}{again}{found.group(3)}"
        try:
            path.write_text("".join(lines), encoding="utf-8")
        except OSError:
            return before
        before["line"] = value
        data.pop("req", None)
        note(data, "unconfirm-req", say("task.note.unconfirm_req", round=number))
        return before
    return before if data.pop("req", None) is not None else {}


def page_url(root: Path, task: str) -> str:
    """The address of the task's page while the board runs, else an empty string."""
    port = board_serve_port(root)
    return f"http://127.0.0.1:{port}/task/{quote(name_of(task))}" if port else ""


def alone_text(root: Path, task: str, session_id: Any) -> str:
    """What a session with nobody at the screen (`core.unattended`, on or ended) is told in place of the next step, or "" for an ordinary session."""
    if not unattended.state(root, str(session_id or "")):
        return ""
    return say("unattended.next", task=task) + " " + say("unattended.rules")


def next_step(root: Path, task: str, data: Dict[str, Any]) -> str:
    """What the agent does next. While REQ.md still holds the template's text, that comes first (1.7.20): finish it before anyone is asked to confirm."""
    alone = alone_text(root, task, data.get("session_id"))
    if alone:
        return alone
    sections = [] if data.get("kind") in tasks.NO_REQ_KINDS else req_unfilled(root, task)  # a fix confirms no requirement: a REQ.md that came with it is not to be finished
    note = say("req.unfilled.agent", req=f"{task}/{tasks.REQ_FILE}", sections=", ".join(sections)) if sections else ""
    return note + _next_step(root, task, data)


def finish_text(task: str, data: Dict[str, Any]) -> str:
    """How this kind of task ends, in one rule for the agent (1.7.38, C12 Q14; C13): closing is the person's acceptance, and the agent never closes a task or asks "close the task?". A development task is accepted by its
    promote; any other task, a look included, is delivered with a short summary and accepted on the board. The rule is in the skill `harness-my-task`; this is its one sentence for the prompt."""
    kind = data.get("kind")
    if kind == "qa":
        return say("task.finish.qa", name=name_of(task))
    if kind in tasks.WRITES_BACK and data.get("target_mode"):
        return say("task.finish.dev")
    if kind == "fix":  # a fix with no target to promote to: its standard is fixed, there is no REQ.md (2026-12-14)
        return say("task.finish.fix", name=name_of(task))
    if kind == "test":  # 2026-12-21: no REQ.md: the guide's cases are the standard
        return say("task.finish.test", name=name_of(task))
    if kind in tasks.CONFIRM_KINDS and data.get("tier") == "medium":  # 1.9.32: no fixed standard: the person confirms "Done when" first (a full task's plan step says so already; a light one has no REQ.md)
        return say("task.finish.other") + say("task.finish.deliver", name=name_of(task))
    return say("task.finish.deliver", name=name_of(task))


def step_of(root: Path, task: str, data: Dict[str, Any]) -> str:
    """Which step `next_step` gives: handoff, test, plan, approve_req, approve, promote_done or approved. The prompt's rules leave out of the task's fixed rules what this step already says."""
    handed = data.get("handoff") if isinstance(data.get("handoff"), dict) else {}
    if handed.get("what"):  # handed to the person: their result comes before any next step
        return "handoff"
    if data.get("kind") == "test":  # a test task writes nothing back: it has no plan and no DEV/ (the board asks for none either, tasklife B65)
        return "test"
    if not tasks.plan_digest(root, task):
        return "plan"
    if not tasks.plan_approved(root, task, data):
        return "approve_req" if req_waits(root, task, data) else "approve"  # the requirement first, then the plan (1.8.49: no code for both)
    from . import commitmsg  # it needs this module's neighbours

    if (data.get("promote") or {}).get("state") == "done" and commitmsg.to_commit(data):
        return "promote_done"
    return "approved"


def plan_todo_text(root: Path, task: str) -> str:
    """The part of the plan step about TODO.md: the steps are written with the plan, in the form a worker or a run takes them. Empty for a task that has no TODO.md (below the full tier)."""
    return say("task.step.plan.todo", todo=f"{task}/{tasks.TODO_FILE}") if (tasks.task_dir(root, task) / tasks.TODO_FILE).is_file() else ""


def _next_step(root: Path, task: str, data: Dict[str, Any]) -> str:
    plan, dev = f"{task}/{tasks.PLAN_NAME}", f"{task}/{tasks.DEV_NAME}"
    finish = finish_text(task, data)
    step = step_of(root, task, data)
    if step == "handoff":
        handed = data["handoff"]
        return say("task.step.handoff", env=handed.get("env", ""), what=handed.get("detail") or handed.get("what", ""), task=task)
    opened = sorted(data["allow_conn"]) if isinstance(data.get("allow_conn"), dict) else []
    page = say("task.step.allow_conn", names=", ".join(opened)) if opened else ""
    if step == "test":
        return say("task.step.test", task=task) + finish + " " + page  # the step never changes for a test task, so it also says how the task ends (deliver, `--skipped`)
    if step == "plan":
        return say("task.step.plan", plan=plan, dev=dev, task=task, finish=finish, todo=plan_todo_text(root, task)) + page
    if step == "approve_req":
        return say("task.step.approve_req", plan=plan, req=f"{task}/{tasks.REQ_FILE}", dev=dev, task=task, name=name_of(task)) + page
    if step == "approve":
        return say("task.step.approve", plan=plan, dev=dev, task=task) + page
    if step == "promote_done":
        return say("promote.done.person").strip()  # a promote from before 1.9.4 (written, not committed): the person commits; closing now would take the wait off the board
    text = say("task.step.approved", dev=dev, task=task)
    if data.get("target_mode"):
        text += say("task.step.fetch")
        if data.get("kind") in standards.KINDS and standards.plugged_in(root):
            text += say("task.step.standards", file=standards.shown(root), table=f"{task}/{standards.CHECK_FILE}")
    return text + say("task.step.close", finish=finish)


def status(root: Path, raw_task: str = "") -> Dict[str, Any]:
    task = resolve(root, raw_task)
    data = read(root, task)
    return {
        "task": task, "status": data["status"], "round": data["round"], "branch": data.get("branch", ""),
        "plan_written": bool(tasks.plan_digest(root, task)), "plan_approved": tasks.plan_approved(root, task, data),
        "fetched": sorted(data["target_files"]), "by_hand": sorted(data.get("manual_files") or {}), "deletes": data["deletes"], "promote": data["promote"]["state"],
        "next": next_step(root, task, data) if data["status"] == "open" else "",
    }


def set_branch(root: Path, raw_task: str, branch: str) -> Dict[str, Any]:
    name = common.clean_branch(branch)
    if not name:
        raise CommandError(say("branch.empty"))
    task = resolve(root, raw_task)
    with locked(root, task) as data:
        require_open(data)
        if not data.get("target_mode"):
            raise CommandError(say("branch.no_target"))
        if data["promote"]["state"] in ("done", "partial"):
            raise CommandError(say("branch.too_late"))
        reset = data["promote"]["state"] == "dry_run"
        if reset:
            data["promote"] = {"state": "none"}  # the plan names the branch: a new name needs a new dry-run and a new approval
        data["branch"] = name
        note(data, "set-branch", name)
    return {"task": task, "branch": name, "promote_plan_reset": reset}


def todo_left(root: Path, task: str) -> List[str]:
    """The steps of TODO.md that are not ticked (a task without a TODO.md has none)."""
    from . import autorun  # it needs this module

    return [step["text"] for step in autorun.steps_of(root, task) if not step["done"] and not step.get("dropped")]


def close(root: Path, raw_task: str = "", reason: str = "", todo_open: str = "", check_todo: bool = True, todo_note: str = "", void_note: str = "") -> Dict[str, Any]:
    """Close the task. Steps of TODO.md not ticked stop it (`check_todo`) unless `todo_open` says why they stay: tick what is done, or say why not.
    The person closing on the board page decides for themselves: the page shows how many are left, and passes `check_todo=False`; `todo_note` keeps their words in TODO.md.
    A call of the task that still waits for the person is void when it closes (1.7.38, C13 FB-4): it goes to the history with `void_note` (default: the task was closed) and can never be approved or run."""
    task = resolve(root, raw_task)
    left = todo_left(root, task)
    if check_todo and left and not todo_open.strip():
        shown = "\n".join(f"- {text[:100]}" for text in left[:5]) + (f"\n- ... (+{len(left) - 5})" if len(left) > 5 else "")
        raise CommandError(say("task.close.todo", count=len(left), steps=shown, task=task))
    with locked(root, task) as data:
        if data["promote"]["state"] == "partial":
            raise CommandError(say("task.promote.partial.open", task=task))
        data["status"] = "closed"
        data.pop("deliver_taken", None)  # `tasklife.TAKEN`
        from core import autorunfiles

        autorunfiles.close_held(root, task, data, autorunfiles.TASK_CLOSED)  # a command a worker could not run ends with the task
        note(data, "close", reason.strip() + (f" ({len(left)} TODO step(s) not ticked: {todo_open.strip()})" if left else ""))
        if left and todo_note.strip():
            with open(tasks.task_dir(root, task) / tasks.TODO_FILE, "a", encoding="utf-8") as handle:
                handle.write("\n> " + say("task.close.note", count=len(left), words=" ".join(todo_note.split())) + "\n")
        surface, session_id = data.get("surface", "vscode"), data["session_id"]
    released = False
    if state_path(root, surface, session_id).exists():
        with session(root, surface, session_id) as state:
            if state.get("active_task") == task:
                state["active_task"] = None
                released = True
    result: Dict[str, Any] = {"task": task, "status": "closed", "session_released": released}
    from core import logs  # 1.9.8: the task keeps its own copy of its sessions' hook logs (the cleanup deletes the runtime ones after a while)

    logs.keep_task_logs(root, tasks.task_dir(root, task), tasks.read(root, task) or {})
    from . import tasklife  # it imports this module

    hint = tasklife.links_hint(root, tasks.read(root, task) or {})
    from core import outbox  # a held write shows on the page only while the task is open (1.7.20: a Q&A chore on a ticket may leave one)

    voided = outbox.void_for_task(root, task, void_note or say("task.close.void"))  # 1.7.38, C13 FB-4: they are void now, not left to be approved later
    held = len(voided)
    if held:
        with locked(root, task) as again:
            note(again, "void", say("task.close.void.record" if held != 1 else "task.close.void.record.one", count=held, note=void_note or say("task.close.void")))  # "3 calls voided: task closed", not "3: task closed" (1.7.38, F1 L4)
        result["voided"] = held
        hint = say("task.close.held", count=held, name=name_of(task)) + hint
    if hint:
        result["next"] = hint
    if left:
        result["todo_not_ticked"] = len(left)
    try:
        from . import chatrounds  # it needs this module

        result["transcript_rounds"] = chatrounds.save(root, task)
    except Exception:  # noqa: BLE001 - the task is closed; the rounds are still in Copilot's own record
        result["transcript_rounds"] = 0
    try:
        from . import task_report  # it needs this module

        result["report"] = task_report.generate(root, task)["report"]
    except Exception as error:  # the task is closed; a missing report must not undo that
        result["report_error"] = f"{type(error).__name__}: {error}"
    return result


# --- plan approval -------------------------------------------------------------------------------


def require_plan(root: Path, task: str, data: Dict[str, Any]) -> None:
    if not tasks.plan_approved(root, task, data):
        raise CommandError(next_step(root, task, data) + say("task.step.then"))


def person(command: str, interactive: Optional[bool], typed: bool = True) -> None:
    try:
        approval.require_person(command, interactive, typed)
    except approval.Refused as error:
        raise CommandError(str(error)) from error


def typed(question: str, digest: str, refusal: str, reader: Optional[Callable[[str], str]]) -> None:
    try:
        approval.ask(question, digest, refusal, reader)
    except approval.Refused as error:
        raise CommandError(str(error)) from error


def _require_conns(root: Path, task: str) -> None:
    """A plan says which connections it uses: a readable `Connections:` line (`planconns.read`). The agent writes it with `task conns`."""
    from . import planconns  # noqa: PLC0415 - only a plan being approved reads its connections line

    found = planconns.read(root, task)
    if found["state"] in ("ok", "none"):
        return
    key = "plan.conns.bad" if found["state"] == "bad" else "plan.conns.missing"
    raise CommandError(say(key, plan=f"{task}/{tasks.PLAN_NAME}", task=name_of(task), bad="; ".join(f"`{part}`" for part in found["bad"])))


def approve_plan(
    root: Path, raw_task: str = "", reader: Optional[Callable[[str], str]] = None, interactive: Optional[bool] = None, out: Any = None,
) -> Dict[str, Any]:
    """The person approves PLAN.md as it is now. The screen names the file; the person reads it in the editor.
    A plan stands on a confirmed requirement (1.5.30): while REQ.md is written but not confirmed, or changed since, the plan is refused. 1.8.49: there is no code for both at once;
    the person confirms the requirement first, then approves the plan."""
    person("approve-plan", interactive)
    task = resolve(root, raw_task, lambda item: bool(tasks.plan_digest(root, item["task"])) and not tasks.plan_approved(root, item["task"], item), "plan")
    data = read(root, task)
    require_open(data)
    current = tasks.plan_digest(root, task)
    plan = tasks.plan_file(root, task)
    if not current or not plan.read_text(encoding="utf-8", errors="replace").strip():
        raise CommandError(say("plan.missing", plan=f"{task}/{tasks.PLAN_NAME}"))
    lines = len(plan.read_text(encoding="utf-8", errors="replace").splitlines())
    req = f"{task}/{tasks.REQ_FILE}"
    state = req_state(root, task) if tasks.needs_req(data) else ""  # an RCA or a design confirms none: the plan approval is the person's look
    if state == "unwritten":
        raise CommandError(say("plan.req.unwritten", req=req))
    if state in ("open", "changed"):
        raise CommandError(say("plan.req.unconfirmed", req=req, task=name_of(task)))
    _require_conns(root, task)
    approval.say(
        out,
        say("plan.screen.head", task=task, round=data["round"]),
        say("plan.screen.file", lines=lines, plan=f"{task}/{tasks.PLAN_NAME}"),
        say("plan.screen.after", dev=f"{task}/{tasks.DEV_NAME}"),
    )
    typed(say("plan.question"), current, say("plan.refused"), reader)
    with locked(root, task) as again:
        require_open(again)
        if tasks.plan_digest(root, task) != current:
            raise CommandError(say("plan.changed"))
        if req_waits(root, task, again):
            raise CommandError(say("plan.req.unconfirmed", req=req, task=name_of(task)))
        _require_conns(root, task)
        again["plan"] = {"approved_sha256": current, "approved_at": utc_now(), "req_sha256": tasks.req_digest(root, task)}  # for this requirement, when the task stands on one
        note(again, "approve-plan", current[:12])
        again["waiting"] = {"since": utc_now(), "why": "go-plan"}  # nobody told the agent: the board says so until the next prompt
    from . import tasksnap  # it needs this module

    snapshot = tasksnap.take(root, task, "plan")["snapshot"]
    return {"approved": True, "task": task, "snapshot": snapshot, "plan": f"{task}/{tasks.PLAN_NAME}", "next": say("plan.next")}


# --- the requirement: the person confirms what REQ.md says ----------------------------------------

_CONFIRM_LINE = re.compile(r"^(\s*(?:[-*]\s*)?\*{0,2}(?:用户确认|user confirmed)\*{0,2}\s*[:：]\*{0,2}[^\S\r\n]*)(.*?)(\r?\n?)$", re.IGNORECASE)  # the blanks after the colon stop at the line's end: with an empty value `\s*` took the line break, and the date went to the line below
_REQ_UNWRITTEN = ("<One or two paragraphs", "<一两段")  # the template's own first words: the agent has not written the requirement yet


_PLACEHOLDER = tasks.PLACEHOLDER  # moved to core (1.8.49): the gate judges REQ.md too


def _req_unfilled(root: Path, task: str) -> List[Tuple[str, int]]:
    """[(section heading, lines still the template's)] of REQ.md (`tasks.req_unfilled_sections`)."""
    return tasks.req_unfilled_sections(root, task)


_FIELD_PLACEHOLDER = re.compile(r"^\s*[-*]\s+\*\*[^*\n]+\*\*\s*[:：]\s*<[^<>\n]+>\s*$")  # `- **Updated**: <yyyy-mm-dd>`


def without_placeholders(text: str) -> str:
    """A document of the task as a person reads it on the page (1.7.38, C11 T2-05): the lines that are still the template's `<...>` are left out, and a heading that this empties goes too.
    The file is not changed; what the agent never filled in is not shown as if it were an answer."""
    lines = text.splitlines()
    gone = [False] * len(lines)
    fence = False
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("```"):
            fence = not fence
        elif not fence and (_FIELD_PLACEHOLDER.match(line) or re.match(r"^<[^<>\n]+>$", stripped)):
            gone[index] = True
    for index, line in enumerate(lines):
        if gone[index] or not re.match(r"^#{2,6}\s+\S", line.strip()):
            continue
        rest = [(other, dropped) for other, dropped in zip(lines[index + 1:], gone[index + 1:]) if dropped or other.strip()]
        body = []
        for other, dropped in rest:
            if re.match(r"^#{1,6}\s+\S", other.strip()) and not dropped:
                break
            body.append(dropped)
        if body and all(body):  # everything under it was the template's
            gone[index] = True
    kept = [line for line, dropped in zip(lines, gone) if not dropped]
    return "\n".join(kept) + ("\n" if text.endswith("\n") else "")


def req_placeholders(root: Path, task: str) -> int:
    """How many lines of REQ.md are still the template's `<...>` (the agent left them instead of writing the answer, or "none"). 0 when there is no REQ.md."""
    return sum(count for _heading, count in _req_unfilled(root, task))


def req_unfilled(root: Path, task: str) -> List[str]:
    """The sections of REQ.md that still hold the template's text (1.7.20), by their headings. Empty when there is no REQ.md or all is written."""
    return [heading for heading, _count in _req_unfilled(root, task) if heading]


def req_state(root: Path, task: str) -> str:
    """`none`: no REQ.md, no confirmation line, or a kind that confirms none (`tasks.NO_REQ_KINDS`). `unwritten`: the template is still empty. `open`: written, not confirmed.
    `changed`: confirmed, and what it asks for is different now. `confirmed`."""
    from . import taskreview

    if (tasks.read(root, task) or {}).get("kind") in tasks.NO_REQ_KINDS:  # a fix confirms no requirement, also when a REQ.md came with it (a Q&A task raised to a fix, a file somebody wrote): nothing waits, nothing is offered
        return "none"
    confirmed = taskreview.req_confirmed(root, task)
    if confirmed is None:
        return "none"
    if confirmed:
        return "confirmed"
    if taskreview.req_changed(root, task):
        return "changed"
    try:
        text = filecache.read_text(tasks.task_dir(root, task) / tasks.REQ_FILE, "utf-8", "replace")
    except OSError:
        return "none"
    return "unwritten" if any(mark in text for mark in _REQ_UNWRITTEN) else "open"


def req_waits(root: Path, task: str, data: Dict[str, Any]) -> bool:
    """The task stands on a confirmed requirement (`tasks.needs_req`), REQ.md is written, and the person has not confirmed it as it is now."""
    return tasks.needs_req(data) and req_state(root, task) in ("open", "changed")


def confirm_req(
    root: Path, raw_task: str = "", reader: Optional[Callable[[str], str]] = None, interactive: Optional[bool] = None, out: Any = None,
) -> Dict[str, Any]:
    """The person confirms REQ.md as it is now: the harness fills the confirmation line, which the agent never does.
    The code to type belongs to this version of the file: a change after the person read it needs a new look."""
    person("confirm-req", interactive)
    task = resolve(root, raw_task, lambda item: req_state(root, item["task"]) in ("open", "changed"), "req")
    data = read(root, task)
    require_open(data)
    state = req_state(root, task)
    req = f"{task}/{tasks.REQ_FILE}"
    if state in ("none", "unwritten"):
        raise CommandError(say("req.missing", req=req))
    if state == "confirmed":
        raise CommandError(say("req.done", req=req))
    path = tasks.task_dir(root, task) / tasks.REQ_FILE
    text = path.read_text(encoding="utf-8", errors="replace")
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    approval.say(out, say("req.screen.head", task=task, round=data["round"]), say("req.screen.file", lines=len(text.splitlines()), req=req), say("req.screen.after"))
    typed(say("req.question"), digest, say("req.refused"), reader)
    with locked(root, task) as again:
        require_open(again)
        now = path.read_text(encoding="utf-8", errors="replace")
        if hashlib.sha256(now.encode("utf-8")).hexdigest() != digest:
            raise CommandError(say("req.changed"))
        fill_confirmation(root, task, path, now, again, digest)
        if not tasks.plan_digest(root, task) and not isinstance(again.get("deliver"), dict):  # a delivered task waits for its acceptance: confirming does not tell the agent to go on, nor take that away (1.7.38, C12 TB-01)
            again["waiting"] = {"since": utc_now(), "why": "go-req"}  # no plan yet, and nobody told the agent: the page gives the message to send (1.5.34)
    return {"confirmed": True, "task": task, "req": req, "next": say("req.next")}


def fill_confirmation(root: Path, task: str, path: Path, text: str, data: Dict[str, Any], digest: str) -> None:
    """The harness fills the confirmation line of REQ.md and keeps what the person read (a later change is seen). Called under the task's lock."""
    from . import taskreview  # it needs this module

    lines = text.splitlines(keepends=True)
    for number, line in enumerate(lines):
        found = _CONFIRM_LINE.match(line)
        if found:
            word = "已确认" if "确认" in found.group(1) else "confirmed"
            lines[number] = f"{found.group(1).rstrip()} {word} {datetime.now().strftime('%Y-%m-%d')}{found.group(3)}"
            break
    filled = "".join(lines)
    if not taskreview.confirm_line_filled(filled):  # judged as the board reads it: a confirmation it would not see is not reported as given
        raise CommandError(say("req.missing", req=f"{task}/{tasks.REQ_FILE}"))
    path.write_text(filled, encoding="utf-8")
    data["req"] = {"confirmed_sha256": tasks.req_digest(root, task), "confirmed_at": utc_now()}
    note(data, "confirm-req", digest[:12])


# --- fetch, delete, diff -------------------------------------------------------------------------


def fetch(root: Path, raw_task: str, specs: List[str], overwrite: bool = False, rebase: bool = False, source: str = "", read: bool = False) -> Dict[str, Any]:
    """`overwrite`: take the base version again over a file changed in DEV/. `rebase`: also fix the base again at what main is now (the file changed on main since): the version
    is the new one, and what was changed in DEV/ is dropped, the agent makes the change again. `source`: the file a `_server/<path>` is taken from. `read`: only to read it (1.7.42)."""
    if not specs:
        raise CommandError(say("fetch.empty"))
    if read:
        if source.strip() or overwrite or rebase or any(tasks.is_manual(spec.strip()) for spec in specs):
            raise CommandError(say("fetch.read.alone"))
        return fetch_to_read(root, raw_task, specs)
    if source.strip() or any(tasks.is_manual(spec.strip()) for spec in specs):
        return fetch_by_hand(root, raw_task, specs, source, overwrite)
    overwrite = overwrite or rebase
    task = resolve(root, raw_task)
    limit = common.policy(root)["fetch"]["max_files"]
    base, dev = tasks.base_dir(root, task), tasks.dev_dir(root, task)
    fetched: List[str] = []
    kept: List[str] = []
    with locked(root, task) as data:
        require_open(data)
        try:
            require_plan(root, task, data)
        except CommandError as error:
            hint = say("fetch.plan.read")  # F2: the way to only read; the refusal itself is unchanged
            raise CommandError(f"{error} {hint}") from error
        if data["promote"]["state"] in ("done", "partial"):
            raise CommandError(say("fetch.promoted"))
        found = common.load_targets(root)
        for spec in specs:
            name, _, rest = spec.strip().replace("\\", "/").partition("/")
            if name in found.repos and rest.strip("/"):
                common.check_target_output(found, f"{name}/{rest.strip('/')}", "fetch")
        synced: List[str] = []
        entries = common.copy_from_target(root, data, specs, base, limit, "base", synced, rebase)
        for entry in entries:
            key = entry["source"]
            source, destination = base / key, dev / key
            if destination.exists() and not overwrite and common.sha256_file(destination) != entry["sha256"]:
                kept.append(key)  # the agent's edits stay; `--overwrite` takes the base version again
            else:
                common.copy_file(source, destination)
                fetched.append(key)
            if key in data["deletes"]:
                data["deletes"].remove(key)
        if fetched or kept:
            data["promote"] = {"state": "none"} if data["promote"]["state"] == "dry_run" else data["promote"]
            note(data, "fetch", messages.joined(fetched + kept) + (" (rebase)" if rebase else ""))
    result: Dict[str, Any] = {"task": task, "fetched": [f"{task}/{tasks.DEV_NAME}/{key}" for key in fetched], "total_fetched": len(data["target_files"])}
    if synced:
        result["base_sync"] = synced
    if kept:
        result["kept"] = kept
        result["note"] = say("fetch.kept")
    from core import kbstd  # read only when something was fetched

    cards = kbstd.knowledge_for(root, fetched + kept)
    if cards:
        result["kb_cards"] = cards
        stale = [item["id"] for item in cards if item["stale"]]
        result["kb_note"] = say("fetch.kb.stale", ids=", ".join(stale)) if stale else say("fetch.kb.cards")
    return result


def fetch_to_read(root: Path, raw_task: str, specs: List[str]) -> Dict[str, Any]:
    """`task fetch --read` (1.7.42): files of a target repository as its base branch has them, copied to READ/<repo>/<path> to be read only (the code a knowledge base card is
    written from). The lines are those of the base, as `kb map` read them. Not DEV/: promote never sees them, so a copy only read does not hold a write-back back, and no plan is needed."""
    task = resolve(root, raw_task)
    limit = common.policy(root)["fetch"]["max_files"]
    synced: List[str] = []
    with locked(root, task) as data:
        require_open(data)
        found = common.load_targets(root)
        for spec in specs:
            name, _, rest = spec.strip().replace("\\", "/").partition("/")
            if name in found.repos and rest.strip("/"):
                common.check_target_output(found, f"{name}/{rest.strip('/')}", "fetch")
        entries = common.copy_from_target(root, data, specs, tasks.read_dir(root, task), limit, "read", synced, record=False)
        keys = [entry["source"] for entry in entries]
        if keys:
            note(data, "fetch", messages.joined(keys) + " (read)")
    result: Dict[str, Any] = {"task": task, "read": [f"{task}/{tasks.READ_NAME}/{key}" for key in keys], "note": say("fetch.read.note")}
    if synced:
        result["base_sync"] = synced
    from core import kbstd  # read only when something was fetched

    cards = kbstd.knowledge_for(root, keys)
    if cards:
        result["kb_cards"] = cards
        stale = [item["id"] for item in cards if item["stale"]]
        result["kb_note"] = say("fetch.kb.stale", ids=", ".join(stale)) if stale else say("fetch.kb.cards")
    return result


def fetch_by_hand(root: Path, raw_task: str, specs: List[str], source: str, overwrite: bool) -> Dict[str, Any]:
    """`task fetch _server/<path> --from <file>` (1.6.110): a script run on a server, as it is now (they put it in REF/, or it is on a share), becomes the base
    of `DEV/_server/<path>`, so the Changes tab shows what the task changes in it. No repository is read and nothing of it is promoted."""
    if len(specs) != 1 or not tasks.is_manual(specs[0].strip()) or not source.strip():
        raise CommandError(say("fetch.manual.one"))
    key = common.relative_name(specs[0])
    if not key.partition("/")[2]:
        raise CommandError(say("fetch.manual.one"))
    task = resolve(root, raw_task)
    origin = Path(source.strip())
    origin = origin if origin.is_absolute() else root / origin
    if not origin.is_file():
        raise CommandError(say("fetch.manual.missing", source=source.strip()))
    if any(common.inside(folder, origin) is not None for folder in (tasks.dev_dir(root, task), tasks.base_dir(root, task))):
        raise CommandError(say("fetch.manual.dev", source=source.strip()))
    shown = common.inside(root, origin) or str(origin)
    base, dev = tasks.base_dir(root, task) / key, tasks.dev_dir(root, task) / key
    with locked(root, task) as data:
        require_open(data)
        require_plan(root, task, data)
        content = origin.read_bytes()
        base.parent.mkdir(parents=True, exist_ok=True)
        if base.exists():
            common.writable(base)
        base.write_bytes(content)
        digest = common.sha256_file(base)
        kept = dev.exists() and not overwrite and common.sha256_file(dev) != digest  # the agent's edits stay; `--overwrite` takes the file again
        if not kept:
            common.copy_file(base, dev)
        data.setdefault("manual_files", {})[key] = {"from": shown, "sha256": digest}
        note(data, "fetch", f"{key} <- {shown}")
    result: Dict[str, Any] = {"task": task, "fetched": [] if kept else [f"{task}/{tasks.DEV_NAME}/{key}"], "from": shown, "next": say("fetch.manual.next", task=task)}
    if kept:
        result["kept"] = [key]
        result["note"] = say("fetch.kept")
    return result


def _on_base(found: targets.Targets, data: Dict[str, Any], key: str) -> Tuple[List[Tuple[str, str]], str]:
    """((mode, path in the repository) of what the base branch has at `key`: that file, or every file under that folder; the name of that branch). Asked the way `task fetch`
    reads: at the commit the task fixed for the repository, else at what the branch is now. So "fetch it first" is said only of a file that `task fetch` will find."""
    name, _, relative = key.partition("/")
    repo = common.target_repo(found, name)
    try:
        commit = str(((data.get("targets") or {}).get(name) or {}).get("base_commit") or "") or targets.ref_commit(repo, found.timeout)
        return [(mode, path) for mode, _blob, path in targets.tracked_files(repo, commit, relative, found.timeout)] if commit else [], repo.base_ref
    except targets.TargetError as error:
        raise CommandError(str(error)) from error


def delete(root: Path, raw_task: str, specs: List[str]) -> Dict[str, Any]:
    """A file fetched from the base branch is marked: the promote deletes it in the repository. A file the task made itself (the base branch does not have it) is only taken out of
    `DEV/`, so it is no longer written back; `task fetch` cannot take such a file, and the two commands used to send the agent to each other. Every path is checked first: a bad one changes nothing."""
    if not specs:
        raise CommandError(say("delete.empty"))
    task = resolve(root, raw_task)
    dev = tasks.dev_dir(root, task)
    with locked(root, task) as data:
        require_open(data)
        require_plan(root, task, data)
        if not data.get("target_mode"):
            raise CommandError(say("delete.no_target"))
        found = common.load_targets(root)
        wanted: Dict[str, str] = {}  # key -> the path as it was given
        made: Optional[set] = None  # the result files of DEV/ by their names on disk, as the diff and the promote list them; read at the first path that was not fetched
        for spec in specs:
            key = common.relative_name(spec, "delete.what")
            common.check_target_output(found, key, "delete")
            if key not in data["target_files"]:
                there, base_ref = _on_base(found, data, key)
                if (dev / key).is_dir() or any(path.startswith(key.partition("/")[2] + "/") for _mode, path in there):  # a fetch of the folder takes its files: "fetch it first" would be said again after it
                    raise CommandError(say("delete.folder", key=key))
                if any(mode not in targets.REGULAR_FILE_MODES for mode, _path in there):  # `task fetch` refuses it as well
                    raise CommandError(say("promote.file.not_regular", key=key, base_ref=base_ref))
                if there:  # the task does not hold the version it would delete
                    raise CommandError(say("delete.not_fetched", key=key, base_ref=base_ref))
                made = {name for name, _path in dev_files(root, task)} if made is None else made
                if key not in made:  # not `is_file()`: where letter case does not count, a path in other letters is a fetched file, and a linked folder leads out of DEV/
                    raise CommandError(say("delete.no_file", key=key, base_ref=base_ref))
                if data["promote"]["state"] in ("done", "partial"):  # it is written back already: out of DEV/ would not be out of the repository
                    raise CommandError(say("fetch.promoted"))
            wanted.setdefault(key, spec)
        marked: List[str] = []
        removed: List[str] = []
        for key, spec in wanted.items():
            copy = dev / key
            if key not in data["target_files"]:  # in the list of DEV/: a file, or a link (the link goes; what it points at is not touched)
                if not copy.is_symlink():
                    common.writable(copy)
                copy.unlink()
                removed.append(key)
                continue
            if copy.is_file():
                common.writable(copy)
                copy.unlink()
            marked.append(spec)
            if key not in data["deletes"]:
                data["deletes"].append(key)
        if data["promote"]["state"] == "dry_run":
            data["promote"] = {"state": "none"}
        if marked:
            note(data, "delete", messages.joined(marked))
    result: Dict[str, Any] = {"task": task, "deletes": data["deletes"]}
    if marked:
        result["next"] = say("delete.next")
    if removed:
        result["removed"] = removed
        result["removed_note"] = say("delete.removed")
    return result


def dev_files(root: Path, task: str) -> List[Tuple[str, Path]]:
    """(key, file) of every result file under DEV/, sorted. Backups promote put there (`_deleted/`, `*.patch`) are not results."""
    dev = tasks.dev_dir(root, task)
    found: List[Tuple[str, Path]] = []
    for current, folders, files in os.walk(str(dev)):
        top = Path(current) == dev
        folders[:] = sorted(name for name in folders if name not in common.SKIP_NAMES and not (top and name in SKIP_TOP))
        for name in sorted(files):
            if name in common.SKIP_NAMES or (top and name.endswith(".patch")):
                continue
            path = Path(current) / name
            found.append((path.relative_to(dev).as_posix(), path))
    return found


def _text(blob: bytes) -> Optional[List[str]]:
    try:
        return blob.decode("utf-8").splitlines()
    except UnicodeDecodeError:
        return None


def _same_as_fetched(path: Path, old_path: Path) -> bool:
    """1.9.x, only where the board keeps its walks (`filecache.keeping`): True when `path` and its fetched copy are the same bytes, from one stat each and the digests kept by the
    file's stamp, so a file that did not move is not opened (a task of 700 files: about 3,600 file checks and some 1,400 opens for each rebuild of the Changes part, now two stats a file).
    False means "not known to be the same" (different size, different digest, not a plain file, a file that cannot be read): the caller then reads both as it always did, and gets
    the same result or the same error as before. Equal digests are taken as equal bytes."""
    try:
        new_info, old_info = os.stat(path), os.stat(old_path)
        if not (stat.S_ISREG(new_info.st_mode) and stat.S_ISREG(old_info.st_mode)) or new_info.st_size != old_info.st_size:
            return False
        return filecache.sha256_known(path, new_info) == filecache.sha256_known(old_path, old_info)
    except OSError:
        return False


def changes(root: Path, task: str, data: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], str]:
    """What DEV/ changes against the fetched versions: one entry per file, and the whole thing as a unified diff."""
    base = tasks.base_dir(root, task)
    items: List[Dict[str, Any]] = []
    out: List[str] = [say("diff.header", task=task, round=data["round"])]
    keeping = filecache.keeping()  # 1.9.x: a pass of the board that keeps its walks; the command line, a hook and the gate read every file as before
    for key, path in dev_files(root, task):
        old_path = base / key
        fetched = key in data["target_files"] or key in (data.get("manual_files") or {})
        if keeping and fetched and _same_as_fetched(path, old_path):
            items.append({"path": key, "action": "unchanged", "added": 0, "removed": 0})
            continue
        new = path.read_bytes()
        old = old_path.read_bytes() if old_path.is_file() and fetched else None
        if old == new:
            items.append({"path": key, "action": "unchanged", "added": 0, "removed": 0})
            continue
        before, after = (_text(old) if old is not None else []), _text(new)
        out.append(f"diff --git a/{key} b/{key}")
        if before is None or after is None:
            out.append(say("diff.binary"))
            items.append({"path": key, "action": "modify" if old is not None else "create", "added": 0, "removed": 0})
            continue
        if old is None:
            out += ["--- /dev/null", f"+++ b/{key}"] + ["+" + line for line in after]
            items.append({"path": key, "action": "create", "added": len(after), "removed": 0})
            continue
        lines = list(difflib.unified_diff(before, after, f"a/{key}", f"b/{key}", lineterm="", n=3))
        out += lines
        added, removed = common.changed_lines(lines)
        items.append({"path": key, "action": "modify", "added": added, "removed": removed})
    for key in data["deletes"]:
        old_path = base / key
        before = _text(old_path.read_bytes()) if old_path.is_file() else []
        out += [f"diff --git a/{key} b/{key}", "deleted file", f"--- a/{key}", "+++ /dev/null"]
        out += ["-" + line for line in before] if before is not None else [say("diff.binary.content")]
        items.append({"path": key, "action": "delete", "added": 0, "removed": len(before or [])})
    return items, "\n".join(out) + "\n"


def manual_changes(root: Path, task: str, data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """1.9.x, for the board's Scripts part: the `{path, action}` that `changes` gives for the files of `DEV/_server/` (and `DEV/_manual/`) and for the deletes, and for no other file: each is compared with its
    fetched copy as `changes` compares it (equal bytes: left out; no fetched copy: create; else modify), the whole diff is not made and no other file of DEV/ is looked at. A path the page cannot use is left out
    as `changes` leaves it. Like `changed` of the page, a failure gives an empty list (no marks)."""
    try:
        base, dev = tasks.base_dir(root, task), tasks.dev_dir(root, task)
        data["round"]  # noqa: B018 - `changes` needs it for its header: a task without it has no marks
        keeping = filecache.keeping()
        items: List[Dict[str, Any]] = []
        for top in sorted((tasks.SERVER_NAME, *tasks.OLD_SERVER_NAMES)):
            where = dev / top
            if not where.is_dir() or where.is_symlink():
                continue
            for current, folders, files in os.walk(str(where)):
                folders[:] = sorted(name for name in folders if name not in common.SKIP_NAMES)
                for name in sorted(files):
                    if name in common.SKIP_NAMES:
                        continue
                    path = Path(current) / name
                    key = path.relative_to(dev).as_posix()
                    old_path = base / key
                    fetched = key in data["target_files"] or key in (data.get("manual_files") or {})
                    if keeping and fetched and _same_as_fetched(path, old_path):
                        continue
                    new = path.read_bytes()
                    old = old_path.read_bytes() if old_path.is_file() and fetched else None
                    if old != new:
                        items.append({"path": key, "action": "create" if old is None else "modify"})
        items += [{"path": key, "action": "delete"} for key in data["deletes"]]
        return items
    except Exception:  # noqa: BLE001 - the same as the page's Changes data: a task that cannot be compared has no marks
        return []


def diff(root: Path, raw_task: str = "") -> Dict[str, Any]:
    task = resolve(root, raw_task)
    data = read(root, task)
    items, text = changes(root, task, data)
    path = tasks.task_dir(root, task) / tasks.CHANGES_NAME
    common.write_text(path, text)
    changed = [item for item in items if item["action"] != "unchanged"]
    return {
        "task": task, "files": changed, "unchanged": len(items) - len(changed) + 0, "diff_file": rel(root, path),
        "next": say("diff.next"),
    }


# --- promote -------------------------------------------------------------------------------------


def review_path(root: Path, task: str) -> Path:
    return tasks.task_dir(root, task) / tasks.REVIEW_NAME


def approve_command(task: str) -> str:
    return f"{cli_command()} task approve-promote --task {task}"


def recover_command(task: str) -> str:
    return f"{cli_command()} task recover --task {task}"


def patch_name(data: Dict[str, Any]) -> str:
    return data["name"] + (f"_r{data['round']}" if data["round"] > 1 else "") + ".patch"


def header(task: str, data: Dict[str, Any]) -> str:
    return f"# task {task}, round {data['round']}, branch {data.get('branch', '')}"


def make_plan(root: Path, task: str, data: Dict[str, Any], sync: bool = False) -> Dict[str, Any]:
    """`sync` (a dry run): the base branches are first brought up to their remotes (basesync)."""
    from core import skillintake  # noqa: PLC0415 - a task that takes a skill in is promoted only when its conflicts are settled and its original is as it was scanned

    skillintake.require_promotable(root, task)
    found = dev_files(root, task)
    if not data.get("target_mode"):
        manual = [key for key, _path in found if tasks.is_manual(key)]  # a script run on a server needs no target repository
        raise CommandError(say("promote.no_target") + (say("promote.nothing.manual", count=len(manual), task=task) if manual else ""))
    loose = [key for key, _path in found if "/" not in key]  # directly in DEV/: under no repository, so it is not written back
    by_hand = [key for key, _path in found if tasks.is_manual(key)]  # DEV/_server/: run on a server, not written back
    items: List[Dict[str, Any]] = [{"key": key, "source": path, "sha256": common.sha256_file(path), "delete": False} for key, path in found if "/" in key and not tasks.is_manual(key)]
    base = tasks.base_dir(root, task)
    untouched = [item["key"] for item in items if (base / item["key"]).is_file() and common.sha256_file(base / item["key"]) == item["sha256"]]  # 1.7.42: as fetched, only read: nothing to write, and its repository is not checked
    items = [item for item in items if item["key"] not in untouched]
    clash = [item["key"] for item in items if item["key"] in data["deletes"]]
    if clash:
        raise CommandError(say("promote.clash", key=clash[0]))
    items += [{"key": key, "source": None, "sha256": "", "delete": True} for key in data["deletes"]]
    if not items:
        raise CommandError(say("promote.nothing") + (say("promote.nothing.loose", loose=messages.joined(loose)) if loose else "")
                           + (say("promote.nothing.manual", count=len(by_hand), task=task) if by_hand else "")
                           + (say("promote.nothing.untouched", count=len(untouched)) if untouched else ""))
    branch = data.get("branch", "")
    notes: Optional[List[str]] = [] if sync else None
    repos, files = promote_target.plan_files(root, items, data["target_files"], branch, hints(), notes)
    promote_target.commit_messages(root, task, repos)  # 1.9.4: the promote commits: a missing COMMIT-MESSAGE.md stops it here, at the dry run
    result: Dict[str, Any] = {
        "task": task, "round": data["round"], "branch": branch, "repos": repos, "files": files,
        "plan_sha256": promote_target.plan_digest(branch, repos, files),
    }
    if notes:
        result["base_sync"] = notes
    if loose:
        result["not_promoted"] = loose
        result["not_promoted_note"] = say("promote.loose.note")
    if by_hand:
        result["by_hand"] = by_hand
        result["by_hand_note"] = say("promote.manual.note")
    if untouched:
        result["untouched"] = untouched
        result["untouched_note"] = say("promote.untouched.note")
    return result


def write_review(root: Path, task: str, data: Dict[str, Any], result: Dict[str, Any]) -> str:
    path = review_path(root, task)
    common.write_text(path, promote_target.full_patch(root, result, header(task, data)))
    return rel(root, path)


def require_promotable(root: Path, task: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """The task is open, its plan is approved and it was not promoted yet. Its promote record."""
    require_open(data)
    require_plan(root, task, data)
    record = data["promote"]
    if record["state"] == "done":
        raise CommandError(say("promote.done_already"))
    if record["state"] == "partial":
        raise CommandError(say("promote.partial.before", recover=recover_command(task)))
    return record


def run_promote(root: Path, raw_task: str, dry_run: bool) -> Dict[str, Any]:
    from . import completion, standardscheck, taskreview, tasksnap  # they need this module

    task = resolve(root, raw_task)
    if dry_run:  # the completion point of a task that writes back: the check is opened here, not by a Stop (`completion.py`)
        data = read(root, task)
        require_promotable(root, task, data)
        standardscheck.require(root, task, data)  # with the checks off and in an autorun too
        opened = completion.before_promote(root, task, data)
        if opened:
            return opened
    with locked(root, task) as data:
        record = require_promotable(root, task, data)

        if dry_run:
            taskreview.require(root, task, data)
        result = make_plan(root, task, data, sync=dry_run)
        if dry_run:
            result["snapshot"] = tasksnap.take(root, task, "promote")["snapshot"]
            new = {"state": "dry_run", "plan_sha256": result["plan_sha256"], "at": utc_now(), **({"direct": True} if any(repo.get("direct") for repo in result["repos"]) else {})}  # a knowledge base: committed, not left on a branch
            if record.get("approved_plan_sha256") == result["plan_sha256"]:
                new.update(approved_plan_sha256=record["approved_plan_sha256"], approved_at=record["approved_at"])  # same plan: keep the approval, and the person's choices with it
                new.update({key: record[key] for key in ("push", "pr") if key in record})
            data["promote"] = new
            note(data, "promote-dry-run", result["plan_sha256"][:12])
            result["approved"] = "approved_plan_sha256" in new
            result["review_file"] = write_review(root, task, data, result)
            result["next"] = (
                say("promote.dry.approved")
                if result["approved"]
                else say("promote.dry.ask", review_name=tasks.REVIEW_NAME, review_file=result["review_file"], approve=approve_command(task))
            )
            untested = completion.self_test(root, task, data) if not taskreview.state_of(data)["n"] else {"state": ""}
            if untested["state"] == "none":  # no check is asked for, so nothing held the dry run: the person who approves is told
                result["next"] += " " + say("promote.selftest.untold")
            result["next"] += standardscheck.failed_text(root, task, data)
            return {"dry_run": True, **common.shown(result)}
        if record["state"] != "dry_run" or record.get("plan_sha256") != result["plan_sha256"]:
            raise CommandError(say("promote.no_dry_run"))
        if record.get("approved_plan_sha256") != result["plan_sha256"]:
            raise CommandError(say("promote.not_approved", approve=approve_command(task)))
        new, failed = promote_target.run_result(
            root, result, tasks.dev_dir(root, task), patch_name(data), record, recover_command(task), header(task, data),
        )
        data["promote"] = new  # a `partial` record is saved too: the lock writes it back, the error is raised after
        note(data, "promote" if not failed else "promote-partial", result["branch"])
        if not failed:
            from . import tasklife  # it imports this module

            hint = tasklife.links_hint(root, data, still_open=True)  # the task stays open for the person's Accept: a ticket it names is asked about now
            result["next"] = promoted_text(result, new, data.get("links"), task=task, test_proposed=wants_no_test_card(data)) + (" " + hint if hint else "")
            data["deliver"] = {"at": utc_now(), "summary": promoted_summary(result, new), "skipped": [], "promoted": True}  # 1.9.4: not closed: the task waits for the person's Accept, as a delivered one does
            result["push"] = {name: {key: item[key] for key in ("remote", "pushed", "pushed_at", "push_error") if key in item} for name, item in new["repos"].items()}
            result["commit"] = new.get("commit", "")
        failure = promote_target.partial_message(new) if failed else ""
    if failure:
        raise CommandError(failure)
    from . import accept  # it imports this module

    accept.mark_done(root, task, "accept.status.pushed" if new.get("pushed") else "accept.status.committed")
    from core import outbox  # noqa: PLC0415 - only a promote that went through needs it

    outbox.agent_left(root, task)  # 1.9.32 (W2-12): the promote is a delivery (`deliver` above): a call held before it is waited for no more, so the task shows "to accept", not the old cards
    return {"dry_run": False, **common.shown(result)}


def promoted_text(result: Dict[str, Any], record: Dict[str, Any], links: Optional[List[Dict[str, Any]]] = None, task: str = "", test_proposed: bool = False) -> str:
    """What to tell the agent after a promote (1.9.4): where the work is (a branch, committed; pushed, or why not), and that the task stays open for the person's Accept."""
    parts: List[str] = []
    for repo in result["repos"]:
        item = (record.get("repos") or {}).get(repo["name"]) or {}
        commit = str(repo.get("commit", ""))[:12]
        if repo.get("direct"):
            parts.append(say("promote.done.kb.local", name=repo["name"], base_ref=repo["base_ref"], commit=commit))
        elif item.get("pushed"):
            parts.append(say("promote.done.pushed", name=repo["name"], branch=result["branch"], remote=item.get("remote", ""), commit=commit))
        elif item.get("secret"):
            parts.append(say("promote.done.secret", name=repo["name"], branch=result["branch"], commit=commit, places=messages.joined(item["secret"][:5])))
        elif item.get("held"):
            parts.append(say("promote.done.held", name=repo["name"], branch=result["branch"], commit=commit, remote=item.get("remote", "")))
        elif item.get("push_error"):
            parts.append(say("promote.done.push_failed", name=repo["name"], branch=result["branch"], commit=commit, remote=item.get("remote", ""), error=item["push_error"]))
        else:
            parts.append(say("promote.done.committed", name=repo["name"], branch=result["branch"], commit=commit))
    if record.get("pr"):  # the person ticked Open a pull request: the pack that provides it does the rest, in its own way (docs/13, section 4); one repository at a time
        refs = [str(one.get("ref")) for one in (links or []) if isinstance(one, dict) and one.get("ref")]
        for one in record["pr"]:
            if ((record.get("repos") or {}).get(one["repo"]) or {}).get("pushed"):
                parts.append(say("promote.done.pr", repo=one["repo"], skill=one["skill"], pack=one["pack"], branch=result["branch"], base_ref=one["base_ref"], remote=one["remote"], links=", ".join(refs) or say("promote.done.pr.nolinks")))
            else:
                parts.append(say("promote.done.pr.notpushed", repo=one["repo"]))
    elif record.get("pushed"):
        parts.append(say("promote.done.nopr"))
    offer = ""
    if not test_proposed and any(not repo.get("direct") for repo in result["repos"]):  # the test task is a task of its own: the agent puts its card at once, with --from (2026-12-13); last, so it is the step the agent does now. One card per task: never again once it proposed one
        name = name_of(task) if task else "<task>"
        offer = say("promote.done.test_offer", name=name, test_name=proposed_test_name(name))
    return "".join(parts) + say("promote.done.patch", patch=record["patch"]) + say("promote.done.accept") + offer


def wants_no_test_card(data: Dict[str, Any]) -> bool:
    """The promote's output gives no test card: the task proposed one already (`proposed_a_test`), or it is a fix, whose retest is in the task that found the defect: the person goes back there (2026-12-14)."""
    return data.get("kind") == "fix" or proposed_a_test(data)


def proposed_a_test(data: Dict[str, Any]) -> bool:
    """This task proposed a test task once already, in any state (open, started, dismissed) and in any round: a later promote asks for no second card.
    A dismissed card was the person's no; a started one made the test task; an open one still waits."""
    from . import taskpropose  # it imports this module

    return any(str(item.get("kind") or "") == "test" for item in taskpropose.entries(data))


def proposed_test_name(name: str) -> str:
    """The name the promote text proposes for the test task: `test-<name>`, cut to the 48 characters a task name may have."""
    return f"test-{name}"[:48].rstrip("-")


def promoted_summary(result: Dict[str, Any], record: Dict[str, Any]) -> str:
    """The summary the Accept card shows after a promote: one line for each repository, where its work is."""
    lines: List[str] = []
    for repo in result["repos"]:
        item = (record.get("repos") or {}).get(repo["name"]) or {}
        commit = str(repo.get("commit", ""))[:12]
        if repo.get("direct"):
            lines.append(say("promote.summary.local", name=repo["name"], base_ref=repo["base_ref"], commit=commit))
        elif item.get("pushed"):
            lines.append(say("promote.summary.pushed", name=repo["name"], branch=result["branch"], remote=item.get("remote", ""), commit=commit))
        elif item.get("secret"):
            lines.append(say("promote.summary.secret", name=repo["name"], branch=result["branch"], commit=commit, places=messages.joined(item["secret"][:5])))
        elif item.get("held"):
            lines.append(say("promote.summary.held", name=repo["name"], branch=result["branch"], commit=commit))
        elif item.get("push_error"):
            lines.append(say("promote.summary.failed", name=repo["name"], branch=result["branch"], commit=commit, error=item["push_error"]))
        else:
            lines.append(say("promote.summary.committed", name=repo["name"], branch=result["branch"], commit=commit))
    return "\n".join(lines)


def promote_options(root: Path, result: Dict[str, Any]) -> Dict[str, Any]:
    """What the approval window may offer (docs/13, section 4): `push` when a repository has a remote to push to; `pr` when every one of them has a tool pack that is on and
    `provides` `pull_request` for its remote's host (`providers`, one per repository), else `pr_why`. The harness names no pack here: the pack's manifest decides."""
    from core import toolpacks

    remote = [repo for repo in result["repos"] if not repo.get("direct") and repo.get("remote")]
    if not remote:
        return {"push": False, "pr": False, "pr_why": say("promote.option.nopush")}
    held = [repo["name"] for repo in remote if repo.get("secret")]  # a secret-looking line holds that push at the promote: no pull request for it
    if held:
        return {"push": True, "pr": False, "pr_why": say("promote.option.secret", repos=messages.joined(held))}
    pushable = remote
    providers: List[Dict[str, str]] = []
    lacking: List[str] = []
    for repo in pushable:
        code, said = targets.run_step(Path(repo["path"]), ["remote", "get-url", str(repo["remote"])], 15)
        found = toolpacks.provider(root, "pull_request", said.strip().splitlines()[0] if code == 0 and said.strip() else "")
        if found:
            providers.append({"repo": repo["name"], "base_ref": str(repo.get("base_ref") or ""), "remote": str(repo["remote"]), **found})
        else:
            lacking.append(repo["name"])
    if lacking:
        return {"push": True, "pr": False, "pr_why": say("promote.option.nopr", repos=messages.joined(lacking))}
    return {"push": True, "pr": True, "providers": providers, "pr_by": messages.joined(sorted({one["pack"] for one in providers}))}


def approve_promote(
    root: Path, raw_task: str = "", reader: Optional[Callable[[str], str]] = None, interactive: Optional[bool] = None, out: Any = None,
    push: Optional[bool] = None, pr: Optional[bool] = None,
) -> Dict[str, Any]:
    """The person approves the plan of the last promote dry run. `push` and `pr` are the two choices of the board's window (docs/13, section 4); the terminal gives neither:
    push as always, no pull request."""
    person("approve-promote", interactive)
    task = resolve(root, raw_task, lambda item: item["promote"]["state"] == "dry_run" and "approved_plan_sha256" not in item["promote"], "promote")
    data = read(root, task)
    require_open(data)
    if data["promote"]["state"] != "dry_run":
        raise CommandError(say("promote.approve.none"))
    require_plan(root, task, data)  # a write-back stands on an approved plan: not on one that changed, or whose requirement did
    result = make_plan(root, task, data)
    checked = time.monotonic()
    if result["plan_sha256"] != data["promote"]["plan_sha256"]:
        raise CommandError(say("promote.approve.changed"))
    review = write_review(root, task, data, result)  # written again now: it is what gets approved
    lines = [say("promote.screen.head", task=task, round=data["round"])]
    push_lines: List[int] = []  # the lines that say a push: the window changes them when Push is unticked
    for repo in result["repos"]:
        if repo.get("direct"):
            lines.append(say("promote.screen.kb", name=repo["name"], path=repo["path"], base_ref=repo["base_ref"], commit=repo["base_commit"][:12]))
            continue
        count = promote_target.written_count(repo)
        subject = str(repo.get("message") or "").strip().splitlines()[0] if repo.get("message") else ""
        lines.append(say("promote.screen.repo", name=repo["name"], path=repo["path"], base_ref=repo["base_ref"], commit=repo["base_commit"][:12], branch=result["branch"]))
        lines.append(say("promote.screen.step.write", count=count, branch=result["branch"], base_ref=repo["base_ref"]))
        lines.append(say("promote.screen.step.commit", subject=subject[:90]))
        if repo.get("secret"):
            lines.append(say("promote.screen.step.secret", places=messages.joined(repo["secret"][:5])))
        elif repo.get("remote"):
            lines.append(say("promote.screen.step.push", remote=repo["remote"]))
            push_lines.append(len(lines) - 1)
        else:
            lines.append(say("promote.screen.step.nopush"))
    if any(item["action"] == "delete" for item in result["files"]):
        lines.append(say("promote.screen.delete"))
    lines += [f"  {item['action']:9} {item['path']}  (+{item['added']} -{item['removed']})" for item in result["files"]]
    if result.get("not_promoted"):
        lines.append(say("promote.screen.loose", loose=messages.joined(result["not_promoted"])))
    if result.get("by_hand"):
        lines.append(say("promote.screen.manual", count=len(result["by_hand"])))
    lines.append(say("promote.screen.nothing_merged", base_refs=messages.joined(sorted({repo["base_ref"] for repo in result["repos"] if not repo.get("direct")}))) if any(not repo.get("direct") for repo in result["repos"]) else "")
    lines.append(say("promote.screen.file", review=review))
    stepped = [index for index, line in enumerate(lines) if re.match(r"^\s+[1-3]\. ", line)]
    steps = [lines[index] for index in stepped]
    merged = lines[-2] if len(lines) > 1 and any(not repo.get("direct") for repo in result["repos"]) else ""
    options = promote_options(root, result)
    push = options["push"] if push is None else bool(push) and options["push"]
    if pr and not (push and options["pr"]):  # the window greys it out; a request that still asks is refused, with the reason
        raise CommandError(options.get("pr_why") or say("promote.option.pr_needs_push"))
    try:  # the board's window draws the steps and the note above the plan text (prototype H); the terminal still shows all of it
        out.steps, out.note, out.options = steps, merged, dict(options, push_steps=[stepped.index(index) for index in push_lines])
    except AttributeError:
        pass
    approval.say(out, *[line for line in lines if line])
    typed(say("promote.question"), result["plan_sha256"], say("promote.refused"), reader)
    with locked(root, task) as again:
        require_open(again)
        check = make_plan(root, task, again) if time.monotonic() - checked > RECHECK_AFTER else result  # 1.7.43: the board's code comes at once (the person read the plan in its preview): no second look then; the promote itself looks again
        if check["plan_sha256"] != result["plan_sha256"] or again["promote"].get("plan_sha256") != result["plan_sha256"]:
            raise CommandError(say("promote.changed"))
        again["promote"]["approved_plan_sha256"] = result["plan_sha256"]
        again["promote"]["approved_at"] = utc_now()
        again["promote"]["push"] = bool(push) or not options["push"]  # False only when the person unticked it: with no remote there is nothing to choose
        again["promote"].pop("pr", None)
        if pr:
            again["promote"]["pr"] = options["providers"]
        note(again, "approve-promote", result["plan_sha256"][:12] + ("" if push else " no-push") + (" pr" if pr else ""))
        again["waiting"] = {"since": utc_now(), "why": "go-promote"}
    return {"approved": True, "task": task, "files": len(result["files"]), "review_file": review, "next": say("promote.next")}


def recover(
    root: Path, raw_task: str = "", reader: Optional[Callable[[str], str]] = None, interactive: Optional[bool] = None, out: Any = None,
) -> Dict[str, Any]:
    """The person puts the repositories back after a task promote that stopped halfway. """
    person("recover", interactive)
    task = resolve(root, raw_task, lambda item: item["promote"]["state"] == "partial", "partial")
    data = read(root, task)
    record = data["promote"]
    if record["state"] != "partial":
        raise CommandError(say("recover.not_needed"))
    if not all(record.get(key) for key in ("plan_sha256", "branch")) or "recovery_steps" not in record:
        raise CommandError(say("recover.broken", task=task))  # the record is not the one a promote writes: nothing to replay
    lines = [say("recover.screen.head", task=task, repo=record.get("repo_failed", ""), error=record.get("error", ""))]
    lines += [f"  {command}" for command in record.get("recovery", [])] or [say("recover.screen.none")]
    found = common.load_targets(root)
    edits = promote_target.edits_at_risk(record["recovery_steps"], record["branch"], found.timeout)
    if edits:  # first: a list of commands can be longer than the window that shows it
        lines.insert(0, say("recover.screen.edited", files=", ".join(f"{Path(repo).name}/{relative}" for repo, relative in edits)))
    approval.say(out, *lines)
    typed(say("recover.question"), record["plan_sha256"], say("recover.refused"), reader)
    edits = promote_target.edits_at_risk(record["recovery_steps"], record["branch"], found.timeout)  # the person read the screen for a while
    kept = f"REF/recovered-{datetime.now().strftime('%Y%m%d-%H%M%S')}" if edits else ""
    if edits:
        promote_target.keep_edits(edits, tasks.task_dir(root, task) / kept)
    results = promote_target.run_recovery(record["recovery_steps"], record["branch"], found.timeout)
    approval.say(out, *[f"  [{item['status']}] {item['command']}" + (f"  {item['message']}" if item["message"] else "") for item in results])
    failed = [item for item in results if item["status"] == "failed"]
    if failed:
        raise CommandError(say("recover.failed", count=len(failed)))
    with locked(root, task) as again:
        again["promote"] = {"state": "none", "recovered_at": utc_now()}
        note(again, "recover", kept)
        again["waiting"] = {"since": utc_now(), "why": "go-recover"}
    counts = {name: sum(1 for item in results if item["status"] == name) for name in ("done", "skipped")}
    return {"recovered": True, "task": task, **counts, "kept": kept, "next": say("recover.next") + (" " + say("recover.kept", folder=kept) if kept else "")}
