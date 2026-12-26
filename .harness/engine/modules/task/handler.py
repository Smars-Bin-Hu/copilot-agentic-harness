"""task hook behavior: what every prompt is told, which subagent may be called, and the two reminders at Stop.

  SessionStart, UserPromptSubmit   the session id; a session that holds a task: where the task stands, its checks;
                                   a session that holds none: which tasks are open and when to open one.
                                   `[review]=n` in the user's prompt, or the task page, sets the n of the task. Admin mode: the admin rules
  PreToolUse(subagent)             a session that holds a task: the reviewer, only with a check open (`task review start`); the worker and the
                                   read-only `mapper` (a reader), only with the task's Parallel subagents switch on or autorun: at most the switch's
                                   number of them at once, counted together (autorun.py, readers.py). A session that holds none, or is in admin mode: no subagent.
  SubagentStart                    the reviewer is told where its package is; a mapper is told it only reads; the worker of a task in autorun, its task and its rule
  SubagentStop                     the worker's call ends: the `end` line of the run ledger (autorun.py); a reader's call ends (readers.py)
  PreToolUse(ask)                  a task in autorun: the question tool is refused while TODO.md has an open step, and always for the worker; the time a person
                                   takes to answer is added back to the run
  UserPromptSubmit (rewind)        a message of the person: a restore point of the task folder (rewind.py)
  PostToolUse                      a write inside the task is remembered; a write of its REQ.md or PLAN.md is noted with its time (once a prompt
                                   each, for the stages of the report); the reviewer's answer closes the open check
  Stop                             a task in autorun: the next open step, until a fact says stop (autorun.py);
                                   once per prompt: files of the task changed and TASK.md did not;
                                   the files written in this prompt have a problem the person would be
                                   refused for (filesstop.py); once per session: the knowledge base is not built yet, offer the
                                   next step (kb_offer). A Stop that goes through leaves a mark in the task for the board:
                                   the agent stopped, the person is next. The next prompt takes the mark away

Hook failures are fail-open: hook.py rolls back this module's state changes and carries on.
"""

from __future__ import annotations

import json
import re
import time

from typing import Any, Dict, List, Optional

from core import autorunfiles, guardrails, messages, repo_paths, tasks
from core.context import Context
from core.events import Decision, HookEvent
from core.lazywork import LazyModule
from core.paths import cli_command, utc_now
from core.state import atomic_write, state_lock

from . import commitmsg, filesstop, readers
from .policy import POLICY_NAME, validate_policy

unattended = LazyModule("core.unattended")  # loaded at the first hook call that looks for the mark, not with the command line (test_cli_imports)
NAME = "task"
OPEN_TASKS_SHOWN = 5
DOC_WRITES_KEPT = 100  # the moments REQ.md and PLAN.md were written, newest last


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, command=cli_command(), **values)


def open_task(ctx: Context) -> Optional[Dict[str, Any]]:
    """The open task this session holds, or None."""
    return tasks.open_of(ctx.root, ctx.state)


def after_task(ctx: Context) -> Optional[Dict[str, Any]]:
    """The closed task this session checks after the close (`task review after`, 1.8.18), or None. Only while it is closed and the person asked for checks."""
    from . import taskreview

    name = ctx.state.get("after_review")
    if not name:
        return None
    data = tasks.read(ctx.root, name)
    return data if data and taskreview.is_after(data) and taskreview.after_n(data) > 0 else None


def is_subagent_session(ctx: Context) -> bool:
    """A subagent runs in a session of its own, linked to its parent by core."""
    return bool(ctx.state.get("parent_session_id"))


def autorun_running(data: Dict[str, Any]) -> bool:
    """Is a run live for this task: on, or waiting for answers? (`autorun` also holds the worker calls of a task that never ran autorun: its being there says nothing.) No offer is made to a live run."""
    from . import autorun

    return autorun.is_live(data)


def relay(ctx: Context) -> Dict[str, Any]:
    return ctx.module_state(NAME).setdefault("relay", {"wrote": False, "task_file": False, "reminded": False})


# --- what a prompt is told -------------------------------------------------------------------------


def admin_rules(ctx: Context) -> str:
    try:
        locked = guardrails.admin_locked(ctx.policy("gate"))
    except Exception:  # noqa: BLE001 - a broken gate.json must not take the rules away; the gate reports it
        locked = list(guardrails.ADMIN_LOCKED)
    return say("rules.admin", locked=messages.joined(f"`{item}`" for item in locked), session_id=ctx.state["session_id"])


def user_review(event: HookEvent) -> Optional[int]:
    """The n of `[review]=n` in the person's words, or None when they wrote none. Never the text of a skill: a slash command brings it in, with its examples (1.6.109)."""
    from . import taskreview

    return taskreview.marker(event.words)


def keep_review(ctx: Context, data: Dict[str, Any], number: Optional[int]) -> Dict[str, Any]:
    """The marker in a prompt of an open task sets the task's n. It holds until the user writes another."""
    from . import taskreview

    if number is None or number == taskreview.state_of(data)["n"]:
        return data
    return taskreview.set_n(ctx.root, data["task"], number)


# Once the plan is approved, the step text beside the fixed rule says where code, notes and checks go, word for word: the fixed rule leaves that part out then.
# In every other step the fixed rule is whole: "DEV/ after the plan is approved" stays in the rule while the plan is not approved (a command prints the step text alone, so that text keeps it all).
WHERE = {"approved": "task.inject.where.approved", "test": "task.inject.where.test"}  # a test task has no plan: its rule names TEST/scripts/, not DEV/


def task_text(ctx: Context, data: Dict[str, Any]) -> str:
    """Where the task stands, so the rules need not be read again."""
    from . import task as task_ops  # the CLI side of the task; imported late, a hook call rarely needs it
    from . import taskreview

    name = data["task"]
    if data.get("tier") and tasks.task_file(ctx.root, name).is_file():
        head = say(
            "task.inject.head", task=name, round=data["round"],
            kind=messages.text(f"task.kind.{data.get('kind') or 'none'}"), tier=messages.text(f"task.tier.{data['tier']}"),
        )
    else:
        head = say("task.inject.head.plain", task=name, round=data["round"])
    alone = task_ops.alone_text(ctx.root, name, ctx.state.get("parent_session_id") or ctx.state["session_id"])  # the session spoken to, not the one the task names
    if alone:  # nobody at the screen: none of the lines below, which speak of the person (the confirmation, the approval, the board, the checks and workers)
        from . import tasklife  # imported late, as task_ops above

        return "\n".join(line for line in (head + alone, tasklife.skill_hint(ctx.root, data, ctx)) if line)
    lines = [head + task_ops.next_step(ctx.root, name, data)]
    has_req = (tasks.task_dir(ctx.root, name) / tasks.REQ_FILE).is_file()
    if has_req:
        lines.append(say("task.inject.req", task=name))
    if taskreview.state_of(data)["n"]:  # the count needs the digest of every result file: only when checks are on
        info = taskreview.summary(ctx.root, name, data)
        lines.append(say("review.inject", n=info["n"], passes=info["passes"], used=info["checks_used"], limit=info["checks_limit"]) + taskreview.prompt_text(ctx.root, name, data))
        if info["changed"]:  # a pass the work changed after: the count alone reads as if it never passed (1.8.59)
            lines.append(taskreview.changed_text(info["changed"]))
    elif taskreview.state_of(data).get("set"):  # the person set it to 0 on the task page: an agent that was told n before is told it is off
        lines.append(say("review.inject.off"))
    from . import taskqueue  # imported late, as task_ops above

    approved = taskqueue.stage(ctx.root, data) == taskqueue.READY  # W1-06: once the person approved the promote, the rule says to run it, not that promote is not the agent's command
    lines.append(say(WHERE.get(task_ops.step_of(ctx.root, name, data), "task.inject.where"), task=name, req=say("task.inject.where.req") if has_req else "")  # no REQ.md (a fix, a light task): the rule names none
                 + say("task.inject.scope", task=name, decide=say("task.inject.decide.promote" if approved else "task.inject.decide")))
    page = task_ops.page_url(ctx.root, name)
    if page:  # the person follows the task on its page: links to task files can point there
        lines.append(say("task.inject.board", url=page))
    from . import tasklife  # imported late, as task_ops above

    hint = tasklife.skill_hint(ctx.root, data, ctx)  # the skills that fit the task now (a kind, a domain, a repository, a system it has reached): names every prompt, a description the first time
    if hint:
        lines.append(hint)
    run = data.get("autorun") if isinstance(data.get("autorun"), dict) else {}
    if run.get("state") == "on":
        from . import autorun

        model = autorun.model_for_first_step(ctx.root, name)
        lines.append(say("autorun.inject", step=run.get("steps", 0), task=name) + (say("autorun.inject.model", model=model) if model else ""))
    from . import subagents

    workers = subagents.workers_of(data)
    if workers >= 2:
        lines.append(say(subagents.inject_key(ctx.root, name, data), n=workers))

    from . import taskpropose

    told = taskpropose.news(ctx.root, name, data)  # 1.9.10: the person dismissed a task this agent proposed: said once
    if told:
        lines.append(told)
    full = subagents.limit_text(ctx.root, name)  # the Credits limit of the task is reached: wrap up, call no subagent (the person's own messages still go through)
    if full:
        lines.append(full)
    return "\n".join(lines)


def open_tasks_text(ctx: Context) -> str:
    """A session that holds no task is told which tasks are open, so "go on with that task" leads to `task open`."""
    names = []
    for folder in tasks.folders(ctx.root):
        data = tasks.read(ctx.root, folder)
        if data and data.get("status") == "open":
            names.append((data.get("updated_at", ""), data.get("name") or folder.rsplit("/", 1)[-1], data.get("kind", "")))
    if not names:
        return ""
    names.sort(reverse=True)
    shown = messages.joined(say("rules.task.open_item", name=name, kind=messages.text(f"task.kind.{kind or 'none'}")) for _stamp, name, kind in names[:OPEN_TASKS_SHOWN])
    if len(names) > OPEN_TASKS_SHOWN:
        shown += say("rules.task.open_more")
    return say("rules.task.open_list", count=len(names), names=shown)


REPLY = re.compile(r"\[(ZH|EN)\]", re.IGNORECASE)


def reply_marker(prompt: str) -> Optional[str]:
    """`zh` or `en` when the user wrote `[ZH]` or `[EN]`: the language of the replies of this session (the last one wins)."""
    found = REPLY.findall(prompt or "")
    return found[-1].lower() if found else None


def language_text(ctx: Context) -> str:
    """The language rule, and the language of the replies when the user chose one for this session that differs."""
    reply = ctx.module_state(NAME).get("reply")
    if reply in messages.LANGUAGES and reply != messages.language():
        return say("rules.language") + "\n" + say(f"rules.reply.{reply}")
    return say("rules.language")


def prompt_text(ctx: Context, asked: Optional[int] = None) -> str:
    """Injected at session start and with every user prompt. `asked`: the `[review]=n` of this prompt, if any."""
    if ctx.admin:
        return admin_rules(ctx) + "\n" + language_text(ctx)
    lines = [say("rules.session", session_id=ctx.state["session_id"]), language_text(ctx)]
    data = open_task(ctx)
    if data is not None:
        lines.append(task_text(ctx, keep_review(ctx, data, asked)))
        return "\n".join(lines)
    if unattended.state(ctx.root, ctx.state["session_id"]):  # the board's first message says which task to open; no other task is offered and nobody is asked
        lines.append(say("unattended.rules"))
        return "\n".join(lines)
    lines.append(say("rules.task.entry"))
    checked = after_task(ctx)
    if checked is not None:
        from . import task as task_ops, taskreview

        if asked:  # the person's words: the n of the closed task this session checks
            with task_ops.locked(ctx.root, checked["task"]) as again:
                taskreview.set_after(ctx.root, checked["task"], again, asked, "prompt")
        lines.append(say("rules.review.after", task=checked["task"], next=taskreview.after_next(ctx.root, checked["task"], tasks.read(ctx.root, checked["task"]) or checked)))
    elif asked:
        lines.append(say("rules.review.no_task", n=asked, session_id=ctx.state["session_id"]))
    listed = open_tasks_text(ctx)
    if listed:
        lines.append(listed)
    return "\n".join(lines)


def ask_text(ctx: Context, words: str) -> str:
    """A question turn (`/harness-ask`) only reads and leaves the task as it was: it is told what answering needs (that it only reads, the language, the task and the step it is at), not where files go or how a plan is approved.
    The step stays: "how far is it, what waits for me" is the usual question, and without it the agent has to work the state out from the files."""
    reply = reply_marker(words) or ctx.module_state(NAME).get("reply")
    spoken = reply if reply in messages.LANGUAGES else messages.language()
    lines = [say("rules.ask"), say(f"rules.ask.reply.{spoken}")]
    data = open_task(ctx)
    if data is None:
        lines.append(say("rules.ask.none"))
    else:
        from . import task as task_ops  # imported late, as in `task_text`

        lines.append(say("rules.ask.task", task=data["task"], step=task_ops.next_step(ctx.root, data["task"], data).strip()))
    return "\n".join(lines)


def note_harness(ctx: Context, event: HookEvent) -> None:
    """The time of the message the harness sent when it held a Stop, in the task's rewind index (1.6.109): the board offers no rewind to before it. Never in the way."""
    try:
        data = open_task(ctx)
        if data is not None:
            from . import rewind

            rewind.note_harness(ctx.root, data["task"], event.session_id)
    except Exception:  # noqa: BLE001
        pass


def ask_marked(prompt: str) -> bool:
    """The prompt starts with the ask marker (`core/askmark.py`; the gate's `askturn` makes the turn read only)."""
    from core import askmark

    return askmark.is_marker(prompt)


def in_ask_turn(ctx: Context) -> bool:
    """The gate marked this turn as a question: its mark is in the session state, until the next normal prompt. A mark that cannot be read counts as not marked (the gate refuses the writes then)."""
    try:
        return bool(ctx.state["modules"]["gate"]["ask"])
    except (KeyError, TypeError):
        return False


def keep_cancel(ctx: Context, data: Dict[str, Any]) -> None:
    """A question turn after a cancelled turn: Copilot's record has a new prompt then, so the cancel would be read as gone. Keep it as a mark of its own (`cancelled`, since the cancel); a normal prompt clears it like any mark. Never in the way of the hook."""
    try:
        from . import tasklife

        if data.get("waiting") or data.get("paused"):
            return
        since = tasklife.cancelled_at(data)
        if since:
            tasklife.set_waiting(ctx.root, data["task"], {"since": since, "why": "cancelled"})
    except Exception:  # noqa: BLE001 - the mark is for the board
        pass


def end_ask_turn(ctx: Context, data: Dict[str, Any]) -> None:
    """The Stop of a question turn: what the task waited for stays. A task that waited for nothing (it had worked, and the turn that ended was lost to the list) gets the mark of any Stop: the agent is not at work."""
    try:
        from . import tasklife

        if data.get("paused") or tasklife.waiting(ctx.root, data["task"], data)["why"]:
            return
        mark_waiting(ctx, data, True)
    except Exception:  # noqa: BLE001
        pass


def worker_child_prompt(ctx: Context, event: HookEvent) -> None:
    data = open_task(ctx) if ctx.state.get("parent_session_id") else None
    if data is not None and isinstance(data.get("autorun"), dict):
        from . import autorun

        autorun.on_child_prompt(ctx.root, data["task"], event.session_id, event.prompt)
    if data is not None and readers.open_count(data):
        readers.on_child_prompt(ctx.root, data["task"], event.session_id, event.prompt)


def prompt_by(text: Any) -> str:
    """`person`, `board`, `agent` or `super` for a prompt (`promptsource.source_of`); anything that goes wrong is the board's, so it never passes as the person's words."""
    try:
        from . import promptsource

        return promptsource.source_of(str(text or ""))
    except Exception:  # noqa: BLE001 - a mark; never in the way of the prompt
        return "board"


TICKS_SHOWN = 12  # ids of hand-ticked questions a prompt note names


def ticks_before(ctx: Context, data: Dict[str, Any], head: Dict[str, Any]) -> List[str]:
    """1.9.15: at a prompt, keep the ids of the questions that are ticked `[x]` in QUESTIONS.md and do not count as answered (`head["ticked"]`): they are not this turn's ticks. Returns them.
    A file that cannot be read leaves no list: then no tick of this turn is taken either (`autorun.adopt_ticks`)."""
    try:
        head["ticked"] = autorunfiles.loose_ticks(ctx.root, data["task"], data)
        return list(head["ticked"])
    except Exception:  # noqa: BLE001 - a mark; never in the way of the prompt
        head.pop("ticked", None)
        return []


def take_ticks(ctx: Context, data: Dict[str, Any]) -> List[str]:
    """1.9.15: in a turn the person started with their own words, the questions the agent ticked `[x]` in QUESTIONS.md in this turn count as answered (work PC, 2026-12-07: the person said "update the
    questions with my answers", the agent edited the file, and the page went on asking all 55). Not in a subagent's session, an admin session, a question turn, a turn the board or a run started,
    or the rest of a turn after a run pushed the agent on (`pushed`: from there the agent works on its own)."""
    if is_subagent_session(ctx) or ctx.admin or in_ask_turn(ctx):
        return []
    head = ctx.module_state(NAME).get("prompt")
    if not isinstance(head, dict) or head.get("by") != "person" or head.get("pushed"):
        return []
    from . import autorun

    return autorun.adopt_ticks(ctx.root, data["task"], head.get("ticked"))


BOARD_NAME_LINE = re.compile(r"^- Task name: ([a-z][a-z0-9]*(?:-[a-z0-9]+)*)[ \t\r]*$", re.MULTILINE)  # the line of the board's first message (`chatnew.first_message`); a name of the shape `task new` takes


def mark_early(ctx: Context, event: HookEvent) -> None:
    """VS Code way: the board cannot mark the session before its first message, so the mark is written when that message arrives, not only at `task new`. A wrong mark only makes a session stricter.
    A message without the board's line costs this one search."""
    found = BOARD_NAME_LINE.search(str(event.prompt or ""))
    if found is None or unattended.state(ctx.root, event.session_id):
        return
    from . import tasklife

    name = found.group(1)
    run = tasklife.kept_run(ctx.root, name)
    if run is not None:
        tasklife.mark_run(ctx.root, name, event.session_id, run)  # not written: `task new` tries again and makes no task without it


def own_run(ctx: Context, event: HookEvent) -> None:
    """A chat of an event is no subagent. Core takes a new chat for one when its first prompt arrives while another chat's subagent is starting; a subagent has no mark of its own, so a session that has one
    (or whose prompt gets it here) is taken out of that link, and its own mark judges it."""
    if not event.from_subagent or not ctx.state.get("parent_session_id"):
        return
    mark_early(ctx, event)
    if unattended.state(ctx.root, event.session_id):
        ctx.state.pop("parent_session_id")
        ctx.state.pop("active_task", None)  # the other chat's
        event.from_subagent = False


def on_user_prompt(event: HookEvent, ctx: Context) -> Optional[Decision]:
    own_run(ctx, event)
    if event.from_subagent or event.continuation:
        # A subagent call message, or the reason of a Stop block fed back by the engine. Not the user.
        if event.from_subagent and not ctx.admin:
            worker_child_prompt(ctx, event)  # a worker session: the subagent of the call whose message this is
        if event.continuation and not ctx.admin:
            note_harness(ctx, event)
        return None
    if not ctx.admin and ask_marked(event.prompt):
        # 1.8.2: a question from the person through the board (`/harness-ask`). The turn is read-only and leaves the task as it was: no wait or delivery cleared, no resume, no restore point, no new count.
        data = open_task(ctx)
        if data is not None:
            keep_cancel(ctx, data)
        return Decision(context=ask_text(ctx, event.words), facts={"kind": "task", "task": data["task"]} if data is not None else {})
    asked = user_review(event)
    state = ctx.module_state(NAME)
    state["relay"] = {"wrote": False, "task_file": False, "reminded": False, "at": time.time()}  # a new prompt, a new count
    state["prompt"] = {"by": prompt_by(event.prompt), "at": time.time()}  # 1.9.13: who wrote the prompt that started this turn (never its words: nothing keeps the person's prompts); `autorun.answer` asks
    state["review_n"] = asked  # for a task this prompt goes on to make or open
    reply = reply_marker(event.words)
    if reply:
        state["reply"] = reply  # `[ZH]` or `[EN]`: the replies of this session; the files keep the language setting
    data = open_task(ctx) if not ctx.admin else None
    if data is None and not ctx.admin:
        mark_early(ctx, event)
    if data is not None and data.get("paused"):
        try:
            from . import tasklife

            tasklife.resume_on_prompt(ctx.root, data["task"])  # the person is back at a task they had put aside
        except Exception:  # noqa: BLE001 - a mark for a list; never in the way of the prompt
            pass
    loose = ticks_before(ctx, data, state["prompt"]) if data is not None else []
    delivered = ""
    if data is not None and was_delivered(data):  # read before the mark below takes the delivery aside
        from . import tasklife

        delivered = "task.delivered.before" if tasklife.delivery_stands(ctx.root, data["task"], data) else "task.delivered.changed"
    if data is not None and (data.get("waiting") or data.get("deliver")):
        mark_waiting(ctx, data, False)  # the person answered (and what was delivered is not, any more)
    if data is not None:
        wait_new_turn(ctx, data)
        if data.get("halt") and not event.agent_id:  # (a subagent's own first prompt is not the person)
            from . import autorun

            if autorun.standing(data):
                autorun.halt(ctx.root, data["task"], on=False)  # K1: a new turn of the main chat: the person started again (the subagents of before the stop stay refused)
                autorun.end_halted(ctx.root, data["task"])  # and hold no worker of the new run back
        try:  # the restore point a rewind goes back to (1.6.109); a point that cannot be taken never holds up the message
            from . import rewind

            rewind.take(ctx.root, data["task"], event.session_id)
        except Exception:  # noqa: BLE001
            pass
    context = prompt_text(ctx, asked)
    if data is not None:
        if delivered:  # said before it acts, not by a Stop after it answered
            context = (context + "\n\n" if context else "") + say(delivered)
        news = watched_news(ctx, data, "prompt", "job.prompt.note", "job.prompt.note.lost")  # 1.9: a watched job ended and the person writes first: the result comes with the message
        if news:
            context = (context + "\n\n" if context else "") + news
        if isinstance(data.get("autorun"), dict) and data["autorun"].get("state") == "off":
            from . import autorun

            left = autorun.blocked_later(ctx.root, data["task"], data, str(event.prompt or ""))
            if left:
                context = (context + "\n\n" if context else "") + left
        if loose and state["prompt"].get("by") == "person":  # 1.9.15: lines ticked by hand in an earlier turn do not count; the agent is told the one way they can, before it acts
            shown = ", ".join(loose[:TICKS_SHOWN]) + (", …" if len(loose) > TICKS_SHOWN else "")
            context = (context + "\n\n" if context else "") + say("autorun.ticks.note", count=len(loose), ids=shown, name=data["task"].rsplit("/", 1)[-1])
    # `task`: the log says whose prompt this was, so a report can add up the task's time
    return Decision(context=context, facts={"kind": "task", "task": data["task"]} if data is not None else {})


# --- subagents -------------------------------------------------------------------------------------


def on_subagent_call(event: HookEvent, ctx: Context) -> Optional[Decision]:
    """Only the reviewer of a task that has a check open. Everything else is refused, with what to do instead."""
    from . import taskreview

    if is_subagent_session(ctx):
        return None  # the platform does not nest subagents; a subagent's own tools are not this module's business
    if unattended.state(ctx.root, unattended.session_of(event)):
        return Decision(permission="deny")  # no subagent with nobody at the screen; the gate says why, and what this module says (open a check, call the reviewer) is for a person's run
    called = event.subagent_target.strip() or say("rules.subagent.generic")
    if ctx.admin:
        return Decision(permission="deny", reason=say("rules.subagent.admin", called=called), facts={"kind": "subagent"})
    data = open_task(ctx)
    if data is not None:
        from . import subagents

        full = subagents.call_refusal(ctx.root, data["task"])  # the task's one Credits limit: every subagent call (worker, reviewer, mapper) is looked at first
        if full:
            from . import autorun

            left = autorun.stop_at_limit(ctx.root, data["task"])  # a run that is on ends here, with the reason `budget`: the limit is the task's
            return Decision(permission="deny", reason=autorun.joined(full, left), facts={"kind": "task-subagent"})
    if called.lower() == readers.AGENT:
        if data is None:
            return Decision(permission="deny", reason=say("readers.deny.no_task", agent=readers.AGENT), facts={"kind": "subagent"})
        refused = readers.admit(ctx.root, data["task"], tool_input_of(event), subcalls_id(event))
        return Decision(permission="deny", reason=refused, facts={"kind": "task-subagent"}) if refused else None
    if data is None:
        checked = after_task(ctx) if called.lower() == taskreview.AGENT else None
        if checked is None:
            return Decision(permission="deny", reason=say("rules.subagent.no_task", called=called, agent=taskreview.AGENT), facts={"kind": "subagent"})
        if taskreview.pending(checked, True) is None:  # a check after the close (1.8.18): only with its round open, as for an open task
            return Decision(permission="deny", reason=say("review.call.no_round", agent=taskreview.AGENT), facts={"kind": "task-subagent"})
        return None
    if called.lower() == WORKER:
        return worker_call(event, ctx, data)
    if called.lower() != taskreview.AGENT:
        return Decision(permission="deny", reason=say("review.call.other", agent=taskreview.AGENT, called=called), facts={"kind": "task-subagent"})
    if taskreview.state_of(data)["n"] == 0:
        return Decision(permission="deny", reason=say("review.off"), facts={"kind": "task-subagent"})
    if taskreview.pending(data) is None:
        return Decision(permission="deny", reason=say("review.call.no_round", agent=taskreview.AGENT), facts={"kind": "task-subagent"})
    from . import autorun

    given = tool_input_of(event)
    filled: Dict[str, Any] = {}
    weaker = autorun.reviewer_refusal(ctx.root, data["task"], data, given, filled)  # a run whose models the routing picked: never below the workers it checks
    if weaker:
        return Decision(permission="deny", reason=weaker, facts={"kind": "autorun-call"})
    return Decision(args=dict(given, model=filled["model"])) if filled.get("model") else None  # a call with no model runs on the one it has to: Copilot gets it as the call's model


WORKER = "worker"  # autorun.WORKER; the name is needed before autorun.py is imported


def tool_input_of(event: HookEvent) -> Dict[str, Any]:
    given = event.raw.get("tool_input", event.raw.get("toolArgs"))
    if isinstance(given, str):
        try:
            given = json.loads(given)
        except ValueError:
            given = {}
    return given if isinstance(given, dict) else {}


def worker_call_return(event: HookEvent, ctx: Context, failed: bool = False) -> None:
    """The `Agent` tool call of a worker came back in the main chat. On Copilot CLI that is only "started in background" (the call names its subagent and stays open: the subagent's own Stop ends it);
    in VS Code it is the end of the subagent's work. A call that failed never started. Which of them it is, `subcalls` tells from the result."""
    data = open_task(ctx)
    if data is None or not isinstance(data.get("autorun"), dict):
        return
    from . import autorun, subcalls

    autorun.on_call_return(ctx.root, data["task"], subcalls.tool_use_id_of(event.raw), event.subagent_prompt, event.tool_response, failed)


def subcalls_id(event: HookEvent) -> str:
    from . import subcalls

    return subcalls.tool_use_id_of(event.raw)


def reader_call_return(event: HookEvent, ctx: Context, failed: bool = False) -> None:
    """The `Agent` tool call of a reader came back in the main chat (readers.on_return says what that ends)."""
    data = open_task(ctx)
    if data is not None and readers.open_count(data):
        readers.on_return(ctx.root, data["task"], subcalls_id(event), event.subagent_prompt, event.tool_response, failed)


def reply_of(raw: Dict[str, Any]) -> Any:
    """What a subagent's end says: its reply, and why it ended. Copilot (recorded 2026-11-17): the reply is `response` and the end is `stopReason`/`stop_reason`; `last_assistant_message` is the Claude Code name."""
    message = next((str(raw[key]) for key in ("response", "last_assistant_message", "lastAssistantMessage") if raw.get(key)), "")
    stop = next((str(raw[key]) for key in ("stop_reason", "stopReason") if raw.get(key)), "")
    return message, stop


def worker_call(event: HookEvent, ctx: Context, data: Dict[str, Any]) -> Optional[Decision]:
    """The worker is called (autorun.py has the checks). A refusal here is not a gate refusal and does not end the run. A call that is let through opens a line of the run ledger. With autorun off it is
    let through only when the task's workers switch is 2 or more (`task subagents set --workers 2`); otherwise it is refused."""
    from . import autorun

    given = tool_input_of(event)
    from . import subcalls

    placed: Dict[str, Any] = {}
    text = autorun.on_subagent_call(ctx.root, data["task"], given, subcalls.tool_use_id_of(event.raw), placed)
    if text:
        return Decision(permission="deny", reason=text, facts={"kind": "autorun-call"})
    if placed.get("model"):  # the call named no model: it runs on the one the run wants (`autorun.admit`), and the ledger keeps that one (a reviewer's floor reads it)
        given = dict(given, model=placed["model"])
    autorun.ledger_start(ctx.root, data["task"], given, event.session_id, placed.get("n"), str(placed.get("key") or ""))
    return Decision(args=given) if placed.get("model") else None


def on_subagent_start(event: HookEvent, ctx: Context) -> Optional[Decision]:
    from . import taskreview

    started = open_task(ctx) if event.agent_id and not event.checker else None
    if started is not None and isinstance(started.get("halt"), dict) and started["halt"].get("lifted"):
        from . import task as task_ops

        try:
            with task_ops.locked(ctx.root, started["task"]) as fresh:
                from . import autorun

                autorun.note_fresh(fresh, event.agent_id)  # K1: started after the person started again: not one they stopped
        except Exception:  # noqa: BLE001 - a helper
            pass

    if event.agent_type.strip().lower() == readers.AGENT:
        found = open_task(ctx)
        if found is not None and event.agent_id:
            readers.on_agent_start(ctx.root, found["task"], event.agent_id)  # the reader has a name now
        return Decision(context=say("readers.start.context") + "\n" + say("rules.language"))
    data = open_task(ctx)
    if data is not None and event.agent_type.strip().lower() == WORKER:
        from . import autorun, tasklife

        # a subagent's prompt gets no task lines: the skills that fit the task, each with its description (the same limits as a prompt), go here: Copilot lists none of them. A worker is a chat of its own: nothing is remembered
        skills = tasklife.skill_hint(ctx.root, data, ctx, reasons=True, remember=False)
        if not autorun.in_work(data):
            return Decision(context=skills) if skills else None
        if event.agent_id:
            autorun.on_agent_start(ctx.root, data["task"], event.agent_id)  # the subagent has a name now: it is the call that has none
        return Decision(context="\n".join(line for line in (say("autorun.start.worker", task=data["task"]), skills, say("rules.language")) if line))
    if event.agent_type.strip().lower() != taskreview.AGENT:
        return None
    after = False
    if data is None:
        data, after = after_task(ctx), True
    if data is None:
        return None
    waiting = taskreview.pending(data, after)
    if waiting is None:
        return None
    package = f"{taskreview.round_dir(data['task'], waiting['number'])}/{taskreview.PACKAGE}"
    return Decision(context=say("review.start.context", package=package) + "\n" + say("rules.language"))


# --- what happened, and the reminders at Stop ----------------------------------------------------


def on_worker_write(event: HookEvent, ctx: Context) -> Optional[Decision]:
    """With several workers at once (the task's workers switch is 2 or more, or two calls are open), a worker's write to a file another open worker holds (its step's files, or the first it wrote) is refused:
    the file is that worker's until it ends. Not looked at with one worker at a time."""
    if event.event != "PreToolUse" or event.tool_kind not in ("edit", "create") or not is_subagent_session(ctx) or ctx.admin:
        return None
    data = open_task(ctx)
    from . import autorun

    if data is None or not autorun.guards_writes(data):
        return None

    name = data["task"].lower().rstrip("/")
    paths = [relative[len(name) + 1 :] for raw in event.paths for relative in repo_paths.repo_relative(raw, ctx.root, event.cwd) if relative is not None and relative.lower().startswith(name + "/")]
    text = autorun.on_writes(ctx.root, data["task"], event.session_id, paths, autorunfiles.child_type(ctx.root, event.surface, ctx.state))
    return Decision(permission="deny", reason=text, facts={"kind": "autorun-claim"}) if text else None


def on_task_write(event: HookEvent, ctx: Context) -> None:
    """A write that went through, inside the task of this session: remember it, and whether it was TASK.md."""
    data = open_task(ctx)
    if data is None or event.tool_kind not in ("edit", "create"):
        return
    name = data["task"].lower().rstrip("/")
    from . import autorun

    kind = autorunfiles.child_type(ctx.root, event.surface, ctx.state) if is_subagent_session(ctx) else ""
    worker = is_subagent_session(ctx) and autorun.in_work(data) and kind in ("", autorun.WORKER)  # a reviewer or a mapper is no worker: its writes are not a call's
    for raw in event.paths:
        for relative in repo_paths.repo_relative(raw, ctx.root, event.cwd):
            if relative is None or not relative.lower().startswith(name + "/"):
                continue
            if worker:
                bound = autorun.bind_writer(ctx.root, data["task"], event.session_id, kind)
                if bound is not None or autorun.is_on(data):  # not bound to a call: only a run (one worker at a time) falls back to the call that is open
                    autorun.tally_add(ctx.root, data["task"], "files", relative[len(name) + 1 :], call=bound)  # what this worker call changed, for its `end` line (the call of this subagent; else the one that is open)
            state = relay(ctx)
            state["wrote"] = True
            if relative.lower() == f"{name}/{tasks.TASK_FILE}".lower():
                state["task_file"] = True
            if relative.lower() == f"{name}/{autorunfiles.QUESTIONS_FILE}".lower():
                take_ticks(ctx, data)  # 1.9.15: the page follows the file at once, in the person's turn
            doc = filesstop.doc_of(name, relative.lower())  # REQ.md, PLAN.md, TEST-GUIDE.md, COMMIT-MESSAGE.md, TODO.md and anything under DEV/ (the files push at Stop reads them)
            if doc and doc not in state.setdefault("docs", []):
                state["docs"].append(doc)
                if doc in ("req", "plan"):
                    note_doc_write(ctx, data["task"], doc)


def note_doc_write(ctx: Context, task: str, doc: str) -> None:
    """REQ.md (`req`) or PLAN.md (`plan`) of the task was written (1.6.109): the moment, once a prompt for each. The report reads the stages from them: the agent began the plan, or
    went back to the requirement. Kept apart from the events (the history keeps its last lines only) and written without a new `updated_at`, like a binding."""
    path = tasks.state_file(ctx.root, task)
    if not path.exists():
        return
    with state_lock(path):
        data = tasks.read(ctx.root, task)
        if data is None:
            return
        writes = data.setdefault("doc_writes", [])
        writes.append({"at": utc_now(), "doc": doc})
        del writes[:-DOC_WRITES_KEPT]
        atomic_write(path, data)


def on_review_done(event: HookEvent, ctx: Context) -> Optional[Decision]:
    """The reviewer's call has finished: what it said closes the open check."""
    from . import taskreview

    if event.tool_kind != "subagent" or event.subagent_target.strip().lower() != taskreview.AGENT:
        return None
    data = open_task(ctx) or after_task(ctx)
    if data is None:
        return None
    info = taskreview.record(ctx.root, data["task"], event.tool_response)
    if info is None:
        return None
    return Decision(facts={"judge": "reviewer", "verdict": info["verdict"], "kind": "task-review"})


def was_delivered(data: Dict[str, Any]) -> bool:
    """The agent delivered the work in this round and it is not written back: what the person writes now is a question about it, or a "not yet"."""
    from . import autorun

    if autorun.is_live(data) or (data.get("promote") or {}).get("state") == "done":
        return False
    last = next((item for item in reversed(data.get("events") or []) if item.get("what") == "deliver"), None)
    return last is not None and last.get("round") == data.get("round")


# A field of TASK.md that still holds the template's text: `- **Status**: <...>` (\uff1a: the full-width colon of the Chinese template). The template has TASK_FILE_FIELDS of them
_FIELD_UNWRITTEN = re.compile(r"^- \*\*[^*\n]+\*\*[ \t]*[:\uff1a][ \t]*<[^>\n]+>[ \t]*$", re.MULTILINE)
TASK_FILE_FIELDS = 4  # updated, status, doing now, next step
MADE_SECONDS = 2.0  # `task new` writes the files of a task one after the other: what is this close to a TASK.md nobody wrote yet came with it


def task_file_behind(ctx: Context, data: Dict[str, Any], state: Dict[str, Any]) -> bool:
    """Work was written in this prompt and TASK.md was not. The files are looked at, not only the tool (2026-12-16): a shell command gives the hook no path, so a TASK.md written by one was asked for again,
    and work written by one was never asked about. Work is a result file (`tasksnap.is_result`), TODO.md or LOG.md: not the person's folders, nor what the harness or a tool leaves there. With an autorun, not TODO.md: the run parks and reopens its steps itself."""
    task = data["task"]
    if state["task_file"]:
        return False
    since = float(state.get("at") or 0)
    if not since:  # no prompt of the person was seen in this session: only what the tools said
        return bool(state["wrote"])
    from . import tasksnap

    path = tasks.task_file(ctx.root, task)
    try:
        written = path.stat().st_mtime
        made = len(_FIELD_UNWRITTEN.findall(path.read_text(encoding="utf-8-sig", errors="replace"))) >= TASK_FILE_FIELDS
    except OSError:
        return bool(state["wrote"])
    if written >= since and not made:
        return False
    if state["wrote"]:
        return True
    if made:
        since = max(since, written + MADE_SECONDS)
    folder = tasks.task_dir(ctx.root, task)
    kept = [tasks.LOG_FILE] if isinstance(data.get("autorun"), dict) else [tasks.TODO_FILE, tasks.LOG_FILE]
    for found in [folder / name for name in kept] + [item for _relative, item in tasksnap.result_files(ctx.root, task)]:
        try:
            if found.stat().st_mtime >= since:
                return True
        except OSError:
            continue
    return False


def task_file_stop(ctx: Context, data: Dict[str, Any]) -> Optional[Decision]:
    """Task files were written in this prompt and TASK.md was not (M11-8)."""
    policy = ctx.policy(POLICY_NAME)
    validate_policy(policy)  # a broken policy raises: hook.py logs it and the reminder does not run (fail-open)
    if not policy.get("task_file_reminder", True) or not tasks.task_file(ctx.root, data["task"]).is_file():
        return None
    if isinstance(data.get("deliver"), dict):
        return None  # `task deliver` wrote the Status line of TASK.md itself; the person's next message takes the delivery away (C12 RB-N4)
    state = relay(ctx)
    if state["reminded"] or not task_file_behind(ctx, data, state):
        return None
    state["reminded"] = True
    return Decision(block=True, reason=say("task.relay.update", task=data["task"]), facts={"kind": "task_file_not_updated"})


def files_stop(ctx: Context, data: Dict[str, Any]) -> Optional[Decision]:
    """The files the agent wrote in this prompt have problems the person would be refused for (REQ.md still the template's, an approval that lapsed, a guide with no part for the environment, a promote plan
    that moved, an autorun that cannot start, a test run saved and not recorded): said once per prompt, one line for each (`filesstop.py`). Not for a delivered task, a run that is on, a question to the person."""
    if isinstance(data.get("deliver"), dict) or autorun_running(data) or (data.get("waiting") or {}).get("why") == "asking":
        return None
    policy = ctx.policy(POLICY_NAME)
    validate_policy(policy)  # a broken policy raises: hook.py logs it and the reminder does not run (fail-open)
    if not policy.get("files_reminder", True):
        return None
    state = relay(ctx)
    if state.get("files_reminded"):
        return None
    found = filesstop.problems(ctx.root, data["task"], data, state)
    if not found:
        return None
    state["files_reminded"] = True
    return Decision(block=True, reason="\n".join(found), facts={"kind": "task_files_problem"})


def ticket_note_stop(ctx: Context, data: Dict[str, Any]) -> Optional[Decision]:
    """(smars-beta) Notes for people that the task owes its linked items, by the events of `task.json` and the packs that give notes (`ticketnotes.py`): said once per prompt,
    one line each with its whole command, so a chat that was compacted still knows. Also for a delivered task: a promote and a delivery are milestones. Never for a question to the person
    or a run that is on (autorun pushes its own steps). A reminder only: the next Stop lets the agent stop."""
    if autorun_running(data) or (data.get("waiting") or {}).get("why") == "asking":
        return None
    if not ((data.get("allow_links") or {}).get("refs") if isinstance(data.get("allow_links"), dict) else None):
        return None  # no linked item open: nothing can be owed, and nothing more is loaded (the hook's imports stay as they were)
    state = relay(ctx)
    if state.get("notes_reminded"):
        return None
    from . import ticketnotes  # noqa: PLC0415 - only a task with open linked items loads it

    text = ticketnotes.reminder(ctx.root, data["task"], data)
    if not text:
        return None
    state["notes_reminded"] = True
    return Decision(block=True, reason=text, facts={"kind": "ticket_note_owed"})


def write_back_stop(ctx: Context, data: Dict[str, Any]) -> Optional[Decision]:
    """The write-back is done and the task still has loose ends the agent leaves behind: steps of TODO.md not ticked, no COMMIT-MESSAGE.md for the person to copy.
    Said once in a session (never in autorun, which pushes the steps itself). Only the facts of the files are looked at."""
    if (data.get("promote") or {}).get("state") != "done" or autorun_running(data):
        return None
    state = ctx.module_state(NAME)
    if state.get("done_reminded"):
        return None
    from . import task as task_ops  # it needs this module

    left = task_ops.todo_left(ctx.root, data["task"])
    path = tasks.task_dir(ctx.root, data["task"]) / commitmsg.FILE
    no_message = bool(commitmsg.to_commit(data)) and not (path.is_file() and path.read_text(encoding="utf-8-sig", errors="replace").strip())
    if not left and not no_message:
        return None
    state["done_reminded"] = True
    parts = []
    if left:
        parts.append(say("task.done.todo", count=len(left), steps="; ".join(text[:80] for text in left[:3]), task=data["task"]))
    if no_message:
        parts.append(say("task.done.commit", file=commitmsg.FILE))
    return Decision(block=True, reason=" ".join(parts), facts={"kind": "write_back_open"})


def wait_new_turn(ctx: Context, data: Dict[str, Any]) -> None:
    """The person sent a message: the held calls of the task may be waited for again, from the first lap (`harness wait --approval` counts them for one turn). Never in the way of the prompt."""
    from core import approvals, config

    try:
        approvals.wait_new_turn(ctx.root, data["task"], approvals.minutes(config.policy_or_empty(ctx.root, "gate")), file=approvals.ACTIONS)
    except Exception:  # noqa: BLE001 - a count that cannot be reset only ends a wait early
        pass


def wait_stop(ctx: Context, data: Dict[str, Any]) -> Optional[Decision]:
    """A call of this prompt waits for the person's approval and the agent ends its turn without waiting for it (LW-3): said once in a prompt, with the wait to run. The person who approves a few minutes
    later would otherwise wake a chat that has gone cold. Only a call held since the person's last message (an older one was left before, and the person has spoken since), and only one the agent can
    still wait for: not one whose laps are used up (the wait itself told the agent to end its turn), not one it waits on now."""
    from core import approvals, config, outbox

    state = relay(ctx)
    if state.get("wait_reminded") or isinstance(data.get("deliver"), dict):
        return None
    try:
        since = float(state.get("at") or 0)
        laps = approvals.wait_settings(config.policy_or_empty(ctx.root, "gate"))["laps"]
        now = time.time()
        open_calls = []
        for item in outbox.pending_all(ctx.root, data["task"]):  # one it went past can still be waited for now; the next Stop withdraws it
            wait = item.get("wait") if isinstance(item.get("wait"), dict) else {}
            if not since or float(item.get("at") or 0) < since:
                continue
            if wait.get("state") == "timeout" or approvals.wait_laps(item) >= laps or outbox.running_wait(item, now):
                continue
            open_calls.append(item)
    except Exception:  # noqa: BLE001 - a reminder is not worth a failed Stop
        return None
    if not open_calls:
        return None
    state["wait_reminded"] = True
    first = open_calls[0]
    return Decision(block=True, reason=say("task.wait.reminder", count=len(open_calls), call=one_line(first.get("command"), 200), code=approvals.ref(first)), facts={"kind": "held_call_not_waited"})  # 1.9.2 (U12): the handle of the call, not the code the person types


def watched_news(ctx: Context, data: Dict[str, Any], how: str, note: str = "", lost_note: str = "") -> str:
    """1.9, the long job watch (LJ-16): the watched jobs of this task that ended, or that the board can no longer see (timeout, blind), and that the agent has not been told of,
    marked told (`how`: `stop` or `prompt`), as the text that tells it. Empty when there are none, or when another route (the warm wait, the board) took them first.
    `note`: the message key of the line put before it; `lost_note` when none of them ended (the line must not say "ended")."""
    try:
        from core import notify, watches

        found = watches.untold(ctx.root, data["task"])
        if not found:
            return ""
        mine = watches.claim(ctx.root, data["task"], [item["id"] for item in found], how)
        if not mine:
            return ""
        notify.changed(ctx.root, str(data["task"]).replace("\\", "/").rsplit("/", 1)[-1], "wait")
        text = watches.wake_text(ctx.root, data["task"], mine, lambda key, **values: say(key, **values))
        return say(lost_note if lost_note and watches.only_lost(mine) else note, text=text) if note else text
    except Exception:  # noqa: BLE001 - a helper: the board tells it later
        return ""


def watch_stop(ctx: Context, data: Dict[str, Any]) -> Optional[Decision]:
    """A watched job ended while the agent worked on something else (Q6): at the end of its turn it is told, and goes on in a new turn while the cache is warm."""
    text = watched_news(ctx, data, "stop", "job.stop.note", "job.stop.note.lost")
    if not text:
        return None
    return Decision(block=True, reason=text, facts={"kind": "watched_job_ended"})


def kb_offer_stop(ctx: Context, data: Dict[str, Any]) -> Optional[Decision]:
    """The knowledge base is not built yet (M28): once per session, at a stop of a task that is not itself about the
    knowledge base, the agent offers the next step in one line. Only where the code repositories and a knowledge base
    are set up (a team that registered none has not chosen to build one; doctor says so), never in autorun (nobody is
    there to answer), and no longer once a first domain is learned. `kb_offer: false` in task.json turns it off. Looks only at which files exist."""
    if not ctx.policy(POLICY_NAME).get("kb_offer", True) or data.get("kind") == "kb" or autorun_running(data):
        return None
    state = ctx.module_state(NAME)
    if state.get("kb_offered"):
        return None
    try:
        from core import kbstatus

        found = kbstatus.status(ctx.root, deep=False)
    except Exception:  # noqa: BLE001 - an offer is not worth a failed Stop
        return None
    if found["stage"] in ("targets", "kb_repo", "maintain"):
        return None
    if any(item["done"] for item in found["domains"]):  # a first domain is learned: the rest are learned when the team wants
        return None
    state["kb_offered"] = True
    return Decision(block=True, reason=say("kbstatus.stop", step=found["step"], of=found["of"], next=found["next"]), facts={"kind": "kb_offer"})


def mark_waiting(ctx: Context, data: Dict[str, Any], stopped: bool) -> None:
    """The board's mark (M12-1): the agent of this task stopped, so the person is next. Never in the way of the hook."""
    from core.paths import utc_now

    from core import outbox

    from . import tasklife

    try:
        tasklife.set_waiting(ctx.root, data["task"], {"since": utc_now(), "why": "accept" if data.get("deliver") else "stopped"} if stopped else None)  # delivered, then stopped: the person accepts (1.7.38)
        if stopped and data.get("deliver"):
            outbox.agent_left(ctx.root, data["task"], str((data.get("deliver") or {}).get("at") or ""))  # a call held between the delivery and the stop that the agent never waited on: withdrawn now (F3 U4)
        elif stopped:
            outbox.agent_ended(ctx.root, data["task"])  # 1.9.7 (B1): it stopped on a held call with no wait: the call still waits for the person, it is not "went on" two minutes later
    except Exception:  # noqa: BLE001 - the mark is for a list; losing it must not turn a Stop into an error
        pass


ASK_TOOLS = ("ask_user", "askuserquestion")  # the tool that asks the person a question (1.7.20): `ask_user` in a Copilot SDK session (recorded in events.jsonl), `AskUserQuestion` in older recordings


ASK_MESSAGE_CHARS = 600  # the question kept in the `asking` mark (1.8.4): the super view shows it, so the person need not open VS Code to read what is asked
ASK_OPTIONS_MAX = 8
ASK_OPTION_CHARS = 80
ASK_FIELDS_SCANNED = 12  # the properties of the form that are looked at: a form with more is cut, not read to the end


def one_line(text: Any, size: int) -> str:
    """`text` on one line, cut to `size` characters with a mark."""
    line = " ".join(str(text).split())
    return line if len(line) <= size else line[: size - 1].rstrip() + "\u2026"


def ask_options(schema: Any) -> List[str]:
    """The titles of the choices in the form of an `ask_user` call (`requestedSchema`), at most `ASK_OPTIONS_MAX`: the `enum` of a property (plain strings), or its `oneOf` (the `title` of each entry, else its `const`).
    One bounded pass over the first `ASK_FIELDS_SCANNED` properties; anything that is not the expected shape is one entry skipped, never an error."""
    found: List[str] = []
    props = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(props, dict):
        return found
    for _name, prop in list(props.items())[:ASK_FIELDS_SCANNED]:
        if not isinstance(prop, dict):
            continue
        listed = prop.get("enum") if isinstance(prop.get("enum"), list) else []
        titled = prop.get("oneOf") if isinstance(prop.get("oneOf"), list) else []
        for entry in (listed + titled)[:ASK_OPTIONS_MAX * 2]:
            text = entry if isinstance(entry, str) else (entry.get("title") or entry.get("const")) if isinstance(entry, dict) else None
            if isinstance(text, (str, int, float)) and not isinstance(text, bool) and str(text).strip():
                found.append(one_line(text, ASK_OPTION_CHARS))
            if len(found) >= ASK_OPTIONS_MAX:
                return found
    return found


def ask_mark(event: HookEvent, since: str) -> Dict[str, Any]:
    """The `asking` mark with what the agent asks (1.8.4): `question` (the message, one line, at most `ASK_MESSAGE_CHARS`) and `options` (the titles of the choices). A call whose input cannot be read gives the bare mark of before."""
    mark: Dict[str, Any] = {"since": since, "why": "asking"}
    try:
        given = tool_input_of(event)
        message = given.get("message") if isinstance(given.get("message"), str) else given.get("question")
        if isinstance(message, str) and message.strip():
            mark["question"] = one_line(message, ASK_MESSAGE_CHARS)
            mark["options"] = ask_options(given.get("requestedSchema"))
    except Exception:  # noqa: BLE001 - the words are help; the mark itself must stay
        pass
    return mark


def note_asking(event: HookEvent, ctx: Context) -> None:
    """While the agent waits in the ask-the-person tool it makes no hook call and has not stopped: the board would say "working" for minutes and refuse a held call's Approve (1.7.20).
    The call before the tool leaves the mark `asking` (the person is next); the call after it, or any other tool call, takes it away. Never in the way of the hook.
    1.8.4: the mark keeps the question and the titles of its choices (`ask_mark`), for the super view. A mark of an older version has neither."""
    try:
        if is_subagent_session(ctx) or ctx.admin or event.event not in ("PreToolUse", "PostToolUse"):
            return
        data = open_task(ctx)
        if data is None:
            return
        mark = data.get("waiting") if isinstance(data.get("waiting"), dict) else {}
        asking = event.tool_name.strip().lower() in ASK_TOOLS
        from core.paths import utc_now

        from . import tasklife

        if asking and event.event == "PreToolUse":
            if mark.get("why") != "asking":
                tasklife.set_waiting(ctx.root, data["task"], ask_mark(event, utc_now()))
        elif mark.get("why") == "asking":
            delivered = data.get("deliver") if isinstance(data.get("deliver"), dict) else None  # 1.7.38 (C13 FR 24): a delivered task is still to accept after a question and its answer, until the person accepts or the agent delivers again
            tasklife.set_waiting(ctx.root, data["task"], {"since": str(delivered.get("at") or utc_now()), "why": "accept"} if delivered else None)  # answered (or the agent went on): it is at work again
    except Exception:  # noqa: BLE001 - the mark is for the board; losing it must not turn a tool call into an error
        pass


def autorun_stop(ctx: Context, data: Dict[str, Any], active: bool = False) -> Optional[Decision]:
    """A task in autorun (M13-1): the facts say whether the agent is pushed on to the next step or may stop. `active` is `stop_hook_active` of the Stop event: the count of blocks in a row starts again when it is false."""
    if not (isinstance(data.get("autorun"), dict) and data["autorun"].get("state") == "on"):
        return None
    from . import autorun

    text = autorun.on_stop(ctx.root, data["task"], active)
    if text is None:
        return None  # it ends here; the task says why, and the Stop goes on as any other
    return Decision(block=True, reason=text, facts={"kind": "autorun"})


def autorun_goes_on(ctx: Context, data: Dict[str, Any]) -> bool:
    """The task was in autorun at this Stop and still is: `on_stop` let the Stop through without ending the run. Nothing is read for a task that was not."""
    if not (isinstance(data.get("autorun"), dict) and data["autorun"].get("state") == "on"):
        return False
    found = tasks.read(ctx.root, data["task"])
    return bool(found) and isinstance(found.get("autorun"), dict) and found["autorun"].get("state") == "on"


def on_ask_call(event: HookEvent, ctx: Context) -> Optional[Decision]:
    """The question tool in a task in autorun. Refused while TODO.md has an open step, and always for the worker; not a gate refusal and never a reason to stop.
    Let through when no step is open (a run has no time limit: the time a person takes moves nothing). In an unattended session nobody answers: always refused (a run that has ended has the gate's words)."""
    state = unattended.state(ctx.root, unattended.session_of(event, ctx.state.get("parent_session_id") or ""))
    if state:
        return Decision(permission="deny", reason=say("unattended.no_answer") if state == "on" else "", facts={"kind": unattended.KIND})
    if ctx.admin:
        return None
    data = open_task(ctx)
    from . import autorun

    if data is None or not autorun.is_live(data):
        return None
    if is_subagent_session(ctx):
        return Decision(permission="deny", reason=say("autorun.deny.ask_worker"), facts={"kind": "autorun-ask"})
    if autorun.open_steps_of(autorun.steps_of(ctx.root, data["task"])):
        return Decision(permission="deny", reason=say("autorun.deny.ask", task=data["task"]), facts={"kind": "autorun-ask"})
    return None


def on_subagent_stop(event: HookEvent, ctx: Context) -> Optional[Decision]:
    """The worker's call ended: the `end` line of the run ledger. A reader's call ended: one less is counted."""
    if event.agent_type.strip().lower() == readers.AGENT:
        found = open_task(ctx)
        if found is not None:
            readers.on_stop(ctx.root, found["task"], event.agent_id, "subagent_stop")
        return None
    if event.agent_type.strip().lower() != WORKER:
        return None
    data = open_task(ctx)
    if data is None or not isinstance(data.get("autorun"), dict):
        return None  # (the run may have ended while the worker went on: its call still gets its `end` line)
    from . import autorun

    message, stop = reply_of(event.raw)
    autorun.ledger_end(ctx.root, data["task"], message, "stopped" if autorun.halted(data, event.agent_id) else stop, event.agent_id)  # K1: a call the person stopped is not `done`
    return None


def worker_child_stop(ctx: Context, event: HookEvent) -> None:
    data = open_task(ctx)
    if data is not None and readers.open_count(data):
        readers.on_stop(ctx.root, data["task"], event.session_id, "stop")  # a reader's own Stop (a session that is no reader's ends nothing)
    if data is not None and isinstance(data.get("autorun"), dict):
        from . import autorun

        message, stop = reply_of(event.raw)
        autorun.on_child_stop(ctx.root, data["task"], event.session_id, message, "stopped" if autorun.halted(data, event.agent_id) else stop)  # K1


def on_stop(event: HookEvent, ctx: Context) -> Optional[Decision]:
    if is_subagent_session(ctx) and not ctx.admin:
        worker_child_stop(ctx, event)
    if is_subagent_session(ctx) or ctx.admin:
        return None  # a subagent finishing; admin mode has no task
    data = open_task(ctx)
    if data is None:
        if not event.agent_id and unattended.state(ctx.root, event.session_id) == "on":
            unattended.end(ctx.root, event.session_id, "no_task")  # the turn of an unattended run ended and `task new` never made its task
        return None
    alone = unattended.state(ctx.root, event.session_id)  # nobody at the screen: no held call to wait for, nothing to offer, nothing said for the person's sake (the files push, the ticket notes); a run that has ended is not held back
    if alone == "ended":
        mark_waiting(ctx, data, True)
        return None
    if in_ask_turn(ctx):
        end_ask_turn(ctx, data)
        return None  # the end of a question turn: the task waits for what it waited for, and nothing is asked of the agent
    if take_ticks(ctx, data):  # 1.9.15: a tick written with a shell command is seen here, at the end of the person's turn
        data = open_task(ctx) or data  # the run may be on again
    pushed = autorun_stop(ctx, data, event.stop_hook_active)
    if pushed is not None:
        head = ctx.module_state(NAME).get("prompt")
        if isinstance(head, dict):
            head["pushed"] = True  # 1.9.15: from here the turn is the run's, not the person's: no answer of the agent's own counts (`take_ticks`, `autorun.asked_by_person`)
        return pushed  # autorun: on to the next step, however often the agent has been pushed before
    if autorun_goes_on(ctx, data):
        mark_waiting(ctx, data, True)  # the cap of blocks in a row, or a pit stop: no block; the board wakes the agent. The run stays on
        return None
    if event.stop_hook_active:
        mark_waiting(ctx, data, True)  # the second Stop of a block: this time the agent does stop
        return None
    blocks: List[Decision] = [item for item in (None if alone else wait_stop(ctx, data), task_file_stop(ctx, data), None if alone else files_stop(ctx, data), write_back_stop(ctx, data), None if alone else ticket_note_stop(ctx, data), watch_stop(ctx, data)) if item is not None]
    if not blocks and not alone:  # an offer waits until nothing else is asked of the agent
        blocks = [item for item in (kb_offer_stop(ctx, data),) if item is not None]
    if not blocks:
        mark_waiting(ctx, data, True)
        return None
    facts: Dict[str, Any] = {}
    for item in reversed(blocks):
        facts.update(item.facts)
    return Decision(block=True, reason="\n".join(item.reason for item in blocks), facts=facts)


def halted_call(event: HookEvent, ctx: Context) -> Optional[Decision]:
    """K1: a tool call of a subagent (worker, reviewer, mapper) of a task the person stopped (`autorun.halt`) is refused until the main chat's next turn, and the refusal asks the extension to cancel the
    session's running subagents (`harnessStopWorkers`). The call that already runs ends; nothing after it does. A subagent is a session of its own (VS Code), or a call that names its agent (Copilot CLI: the
    parent's session id and `agentId`)."""
    if event.event != "PreToolUse" or not (is_subagent_session(ctx) or event.agent_id) or ctx.admin:
        return None
    data = open_task(ctx)
    if data is None or not data.get("halt"):
        return None
    from . import autorun

    if not autorun.halted(data, event.agent_id):
        return None
    standing = autorun.standing(data)
    if standing:
        autorun.end_halted(ctx.root, data["task"])  # the cancelled subagent sends no SubagentStop
    return Decision(permission="deny", reason=say("autorun.deny.halted"), facts={"kind": "halted"}, stop_workers=standing)  # lifted: the cancel takes every subagent of the session, the new ones too


def handle(event: HookEvent, ctx: Context) -> Optional[Decision]:
    halted = halted_call(event, ctx)
    if halted is not None:
        return halted
    if event.event in ("PostToolUse", "PostToolUseFailure") and (event.tool_kind == "terminal" or event.tool_name in ("read_bash", "read_powershell")):
        from core import outbox

        outbox.note_written(ctx.root, event.session_id, "" if event.tool_name in outbox.READERS else event.command, event.tool_response or event.error, event.raw.get("tool_input") or event.raw.get("toolArgs"))  # an approved write the program did not make: the card says it
    if event.event == "PostToolUseFailure":  # a call that failed to start has no SubagentStop
        if event.tool_kind == "subagent" and not is_subagent_session(ctx) and not ctx.admin:
            if event.subagent_target.strip().lower() == WORKER:
                worker_call_return(event, ctx, failed=True)
            elif event.subagent_target.strip().lower() == readers.AGENT:
                reader_call_return(event, ctx, failed=True)
        return None
    if event.event == "PreToolUse" and event.tool_kind == "ask":
        refused = on_ask_call(event, ctx)
        if refused is not None:
            return refused  # refused: the person is not asked, so the board is not told "asking"
    claimed = on_worker_write(event, ctx)
    if claimed is not None:
        return claimed
    note_asking(event, ctx)
    if event.event == "SubagentStop":
        return on_subagent_stop(event, ctx)
    if event.event == "SessionStart":
        return Decision(context=prompt_text(ctx))
    if event.event == "UserPromptSubmit":
        return on_user_prompt(event, ctx)
    if event.event == "PreToolUse" and event.tool_kind == "subagent":
        return on_subagent_call(event, ctx)
    if event.event == "SubagentStart":
        return on_subagent_start(event, ctx)
    if event.event == "PostToolUse" and event.tool_kind == "subagent" and event.subagent_target.strip().lower() == WORKER and not is_subagent_session(ctx):
        worker_call_return(event, ctx)  # the worker's tool call came back: it ends the call (VS Code) or only names the subagent (Copilot CLI: the subagent runs on)
    if event.event == "PostToolUse" and event.tool_kind == "subagent" and event.subagent_target.strip().lower() == readers.AGENT and not is_subagent_session(ctx):
        reader_call_return(event, ctx)
    if event.event == "PostToolUse":
        on_task_write(event, ctx)
        return on_review_done(event, ctx)
    if event.event == "Stop":
        return on_stop(event, ctx)
    return None
