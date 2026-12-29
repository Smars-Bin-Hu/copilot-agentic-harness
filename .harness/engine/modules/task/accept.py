"""Closing is the person's acceptance (1.7.38, C12 Q14; C13: the agent closes nothing). The agent never asks "close the task?", and never runs `task close` (the gate refuses it).

  every task, a development task and a look (Q&A) and a chore on a ticket included
                                          the agent writes a short summary and stops: `task deliver --summary "<text>"`. A development task whose promote is done (1.9.4: the work is committed and pushed
                                          to a branch) waits the same way, with no summary of the agent needed: the promote wrote one, and the agent may go on (a pull request, review comments) and deliver later. The task then shows "to accept"
                                          with **Accept and close** (the board closes it: no chat, no tokens) and **Not yet** (the reply box opens). Until then the person may go on
                                          talking in the same task; after it is closed, a new question opens a new task

The mark: `deliver` saves the summary in `task.json`; the Stop hook turns it into the waiting mark `accept` once the agent really stopped; the person's next message takes both away
(`tasklife.set_waiting`). The delivery follows the work, not the chat (2026-12-16): when the agent stops again and the result files are as they were, the delivery is back by itself; changed work is delivered
again. With independent checks on, the delivery opens the check (`completion.after_deliver`) and the task shows "to accept" once it passed. A run the user said not to do goes in `--skipped "<ENV>: <why>"`: it is shown on the card, and for the environment of the open run hand-off or of an R item it takes the
hand-off away and stands for the run, skipped on the user's word (`skip_runs`), so the check may start.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from core import messages, outbox, tasks
from core.paths import cli_command, utc_now

from . import mdtree, reviewcheck, task as task_ops, tasklife
from .common import CommandError, StateRefused

DELIVER_KINDS = tasks.KINDS  # every kind (C13: a look is delivered too)
SUMMARY_CHARS = 1500
SKIPPED_CHARS = 300
SKIPPED_MAX = 6
NOT_RUN = "not_run"  # K2 (walk of 2026-12-21): `{ENV: {at, why, what}}`, the runs the user said not to do: no run, no E<n>, nothing under RUNS/
_SKIP_LINE = re.compile(r"^\s*`?([A-Za-z][A-Za-z0-9_-]{0,39})`?\s*[:：]\s*(\S.*)$")


def skip_runs(data: Dict[str, Any], lines: List[str], wanted: List[str], ran_envs: Optional[List[str]] = None, self_test: str = "") -> List[str]:
    """`--skipped "<ENV>: <why>"` for the environment of the open run hand-off, of an R item of REQ.md (`wanted`), or of the self-test a development task still owes (`self_test`: its environment): that run is not done, on the user's word. The hand-off goes, the task keeps it as
    `not_run` (the check may start: `reviewcheck.missing_runs`), and the line says it plainly. Any other line is a label, as before. Called with the task locked."""
    out: List[str] = []
    for line in lines:
        found = _SKIP_LINE.match(line)
        handed = data.get("handoff") if isinstance(data.get("handoff"), dict) else {}
        env = found.group(1).upper() if found else ""
        ran = bool(env) and handed.get("what") == "run" and str(handed.get("env") or "").upper() == env
        tests = handed.get("what") == "tests" and str(handed.get("env") or "").upper() == env  # a test hand-off is not this (test tasks record their results their own way)
        if not env or tests or not (ran or env == self_test or (env in wanted and env not in (ran_envs or []))):  # an environment with a run saved already needs no skip
            out.append(line)
            continue
        why = found.group(2).strip()
        data.setdefault(NOT_RUN, {})[env] = {"at": utc_now(), "why": why, "what": str(handed.get("detail") or "") if ran else ""}
        if ran:
            data.pop("handoff", None)
        task_ops.note(data, "run-skipped", one_line(f"{env}: {why}", 200))
        out.append(one_line(say("accept.skipped.run", env=env, why=why), SKIPPED_CHARS))
    return out


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, command=cli_command(), **values)


def one_line(text: str, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


def paragraphs(text: str, limit: int) -> str:
    """The summary as written (line breaks kept), cut at `limit`."""
    lines = [line.rstrip() for line in str(text or "").replace("\r\n", "\n").strip().split("\n")]
    return "\n".join(lines)[:limit].strip()


def deliver(root: Path, raw_task: str = "", summary: str = "", skipped: Optional[List[str]] = None, todo_open: str = "") -> Dict[str, Any]:
    """The agent says the work is done and stops for the person to accept it. Allowed after a promote too (1.9.4): the promote no longer closes the task."""
    task = task_ops.resolve(root, raw_task)
    text = paragraphs(summary, SUMMARY_CHARS)
    if not text:
        raise CommandError(say("accept.summary.none"))
    if tasks.autorun_live(task_ops.read(root, task)):  # W12-01: a run that is on, or waits for answers, decides when the work is done; a delivery in the middle put "Accept" beside the run
        raise CommandError(say("accept.autorun"))
    left = task_ops.todo_left(root, task)
    if left and not todo_open.strip():
        shown = "\n".join(f"- {line[:100]}" for line in left[:5]) + (f"\n- ... (+{len(left) - 5})" if len(left) > 5 else "")
        raise CommandError(say("accept.todo", count=len(left), steps=shown, task=task))
    items = reviewcheck.done_items(root, task)
    wanted = sorted({items["envs"].get(name, "") for name in items["R"]} - {""})
    saved = [env for env in wanted if reviewcheck.has_run(root, task, env)]
    from . import completion  # it needs the task modules

    seen = task_ops.read(root, task)
    owed = completion.ENV if seen.get("target_mode") and completion.self_test(root, task, seen)["state"] in ("none", "old") else ""
    with task_ops.locked(root, task) as data:
        task_ops.require_open(data)
        if tasks.autorun_live(data):  # the same, under the lock: a run switched on in between
            raise CommandError(say("accept.autorun"))
        state = task_ops.req_state(root, task) if tasks.needs_req(data) else ""
        if state == "unwritten":  # 1.9.32: a full task (dev, test, kb) and a task of kind `other` stand on a requirement the person confirmed (`tasks.needs_req`); a template REQ.md is no requirement at all
            raise CommandError(say("accept.req_unwritten", task=task_ops.name_of(task)))
        if state in ("open", "changed"):  # written, and it waits for the person's confirmation (the same states as the board's wait `req`)
            raise CommandError(say("accept.req_open", task=task_ops.name_of(task)))
        carried: List[str] = []
        if not skipped and data.get("kind") == "test":  # a test environment skipped on the user's word stays skipped over a later delivery (after "Not yet"); a recorded run of it ends the skip (`taskstages.skipped`)
            before = data.get("deliver") if isinstance(data.get("deliver"), dict) else (data.get(tasklife.TAKEN) or {}).get("deliver") if isinstance(data.get(tasklife.TAKEN), dict) else None
            carried = list((before or {}).get("skipped") or [])  # as they stand: they were read when they were given
        lines = skip_runs(data, [one_line(line, SKIPPED_CHARS) for line in (skipped or []) if one_line(line, SKIPPED_CHARS)][:SKIPPED_MAX], wanted, saved, owed) or carried
        data["deliver"] = {
            "at": utc_now(), "summary": text, "skipped": lines,
            **({"todo_open": one_line(todo_open, 300)} if left else {}),
        }
        data.pop(tasklife.TAKEN, None)
        task_ops.note(data, "deliver", one_line(text, 100))
        links = tasklife.links_hint(root, data, still_open=True)  # a ticket the task names: the agent may offer to update it in its summary
    mark_done(root, task, "accept.status.delivered")  # the Status line says it now, so the Stop hook has no TASK.md to ask the agent for: that was one more turn for every delivery (C12 RB-N4)
    outbox.agent_left(root, task)  # a call it held and never waited on is left behind now: the task shows "to accept", not "waits for your approval" (1.7.38, C12 TB-03)
    return {"task": task, "delivered": True, "next": (completion.after_deliver(root, task) or say("accept.delivered")) + (" " + links if links else "")}


def view(data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """What the task page shows on the card "to accept": the summary, what was skipped. None when the task waits for no acceptance."""
    mark = data.get("waiting") if isinstance(data.get("waiting"), dict) else {}
    found = data.get("deliver") if isinstance(data.get("deliver"), dict) else None
    if data.get("status") != "open" or mark.get("why") != "accept" or not found:
        return None
    return mdtree.drawn({"summary": str(found.get("summary") or ""), "skipped": [str(line) for line in found.get("skipped") or []], "at": str(found.get("at") or ""), "todo_open": str(found.get("todo_open") or ""), "promoted": pushed_view(data)}, "summary", breaks=True)


def pushed_view(data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """After a promote (1.9.4): where the work is, for the card and the hover: `{state: pushed|committed|failed|secret, remote, branch, commit, at, error}`. None when the task was not promoted."""
    record = data.get("promote") if isinstance(data.get("promote"), dict) else {}
    if record.get("state") != "done" or not record.get("branch"):
        return None
    commit = str(record.get("commit") or next((item.get("commit") for item in (record.get("repos") or {}).values() if isinstance(item, dict) and item.get("commit")), ""))
    state = "pushed" if record.get("pushed") else "secret" if record.get("secret") else "failed" if record.get("push_error") else "held" if record.get("held") else "committed"  # held: the person unticked Push
    return {"state": state, "remote": str(record.get("remote") or ""), "branch": str(record.get("branch") or ""), "commit": commit[:12], "at": str(record.get("pushed_at") or record.get("at") or ""), "error": str(record.get("push_error") or "")}


# The labels of the template in both languages, written as escapes (the engine has no Chinese text outside the tables): Status = \u72b6\u6001, Updated = \u66f4\u65b0, the full-width colon = \uff1a
_STATUS_LINE = re.compile(r"^(\s*- \*\*(?:Status|\u72b6\u6001)\*\*\s*[:\uff1a])[^\S\n]*.*$", re.MULTILINE)  # `[^\S\n]`: with an empty value `\s*` went on to the next line and that line was overwritten
_UPDATED_LINE = re.compile(r"^(\s*- \*\*(?:Updated|\u66f4\u65b0)\*\*\s*[:\uff1a])[^\S\n]*.*$", re.MULTILINE)


def mark_done(root: Path, task: str, key: str) -> bool:
    """The Status line of `TASK.md` says where the task stands, when the board or `task deliver` moves it (1.7.38, C12 TB-12, RB-N4): the person accepted, the promote waits for the person's Accept, or the agent delivered.
    The agent wrote the line before it stopped and it said "waiting for the user to check and promote"; nobody was left to change it, and the closed task's Overview showed the old state.
    Only the Status and the Updated line, and only when they are there as the template makes them.
    `key`: `accept.status.accepted`, `accept.status.pushed`, `accept.status.committed` or `accept.status.delivered`. True when the file changed. Never raises: the task is closed whatever happens here."""
    try:
        path = tasks.task_dir(root, task) / tasks.TASK_FILE
        text = path.read_text(encoding="utf-8")
        today = utc_now()[:10]
        done = _STATUS_LINE.sub(lambda found: found.group(1) + " " + messages.text(key, date=today), text, count=1)
        if done == text:
            return False
        done = _UPDATED_LINE.sub(lambda found: found.group(1) + " " + today, done, count=1)
        path.write_text(done, encoding="utf-8")
        return True
    except (OSError, UnicodeDecodeError):
        return False


TITLE_CHARS = 90


DETAIL_CHARS = 60  # the part of a command that tells two calls apart (1.7.38, F3 U3)


def telling_apart(commands: List[str]) -> List[str]:
    """For each command, the part where it first differs from the others in the list, with a few words before it (1.7.38, F3 U3): what a person needs to tell two calls with the same words apart (the start of the
    body of a comment, the statement after the same program and server). The same list gives the same parts. A command that is the start of another gets its own end."""
    lines = [" ".join(str(command).split()) for command in commands]
    out: List[str] = []
    for index, line in enumerate(lines):
        where = 0
        for other, rest in enumerate(lines):
            if other == index:
                continue
            same = 0
            for left, right in zip(line, rest):
                if left != right:
                    break
                same += 1
            where = max(where, same)
        start = max(0, min(where, len(line) - 1) - 12) if where < len(line) else max(0, len(line) - DETAIL_CHARS)
        start = line.rfind(" ", 0, start) + 1 if start else 0  # not in the middle of a word
        piece = line[start : start + DETAIL_CHARS]
        out.append(("\u2026" if start else "") + piece.rstrip() + ("\u2026" if start + DETAIL_CHARS < len(line) else ""))
    return out


def held(root: Path, raw_task: str) -> List[Dict[str, str]]:
    """The calls of this task that still wait for the person, for the question the board asks before it closes the task (1.7.38, C13 FB-4): `[{code, system, env, title, detail}]`, oldest first. `title` is what the call
    says in words, else the start of the command. `detail` (F3 U3) is empty, unless another call has the same system, environment and title: then it is the part of the command that tells it apart."""
    task = task_ops.resolve(root, raw_task)
    from . import taskdesk  # it reads this module

    said = {str(item.get("code")): item for item in taskdesk.outbox_view(root, task)}
    out: List[Dict[str, str]] = []
    commands: List[str] = []
    for entry in outbox.pending_for(root, task):  # the entries decide what waits; the page's view only gives the words
        item = said.get(str(entry.get("code"))) or {}
        words = " \u00b7 ".join(str(line) for line in item.get("says") or [] if line) or taskdesk.cut_command(entry.get("command") or "", TITLE_CHARS)
        out.append({"code": str(entry.get("code") or ""), "system": str(entry.get("system") or ""), "env": str(entry.get("env") or ""), "title": words[:200], "detail": ""})
        commands.append(str(entry.get("command") or ""))
    for index, call in enumerate(out):
        twins = [other for other, one in enumerate(out) if (one["system"], one["env"], one["title"]) == (call["system"], call["env"], call["title"])]
        if len(twins) > 1:
            call["detail"] = telling_apart([commands[other] for other in twins])[twins.index(index)]
    return out


def unseen(waiting: List[Dict[str, str]], void: bool, seen: Any) -> bool:
    """Do calls wait that the person has not said yes to void (1.7.38, F3 M2)? No `void`: any waiting call. With `void` and the codes the page listed (`seen`): a call that came after the list was drawn. A page that
    sends no list (older) is held to `void` only."""
    if not waiting:
        return False
    if not void:
        return True
    if not isinstance(seen, (list, tuple)):
        return False
    listed = {str(code) for code in seen}
    return any(call["code"] not in listed for call in waiting)


def accept(root: Path, raw_task: str, void: bool = False, seen: Any = None) -> Dict[str, Any]:
    """The person accepts the delivered work on the board: the task closes (the report is written, the session lets go). Nothing is sent to the chat. Refused unless the task waits for acceptance.
    Calls of the task that still wait for the person are void when it closes (1.7.38, C13 FB-4): the board lists them and asks first, and `void` says the person said yes; without it the acceptance is refused
    and the answer says how many wait, so a page that was not told cannot void a call the person never saw."""
    task = task_ops.resolve(root, raw_task)
    data = tasks.read(root, task) or {}
    if tasklife.waiting(root, task, data)["why"] != "accept":
        raise StateRefused(say("accept.not_waiting", name=task_ops.name_of(task)))
    waiting = held(root, task)
    if unseen(waiting, void, seen):
        raise CommandError(say("accept.held", count=len(waiting)))
    left = (data.get("deliver") or {}).get("todo_open") or ""
    result = task_ops.close(root, task, say("accept.reason"), check_todo=False, todo_note=left or say("accept.reason"), void_note=say("accept.void"))
    mark_done(root, task, "accept.status.accepted")
    return result
