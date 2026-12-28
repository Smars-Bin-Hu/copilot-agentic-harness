"""gate hook handler. PreToolUse only. It guards writes and never blocks a read.

  edit / create tools   a guardrail file or a file only the CLI writes is denied; a session that holds a task writes inside the task folder only
  admin mode            the person switched it on for this session (`admin on`): guardrail files are open, except those
                        that stay closed for an admin (the runtime folder). Every other rule here stays as it is
  terminal              a command that writes a guardrail file or is dangerous is denied; some commands ask a person
  git commands          with target repositories configured (A5): a git read passes, a write is refused until a person approves that exact command
                        (`approve-command`), some are never approved (push, clean, reset --hard, branch -D, any force)
  `.git`                a path in a `.git` folder is always denied, in a terminal command too (A4); so is a path a target
                        repository lists in refused_paths

A write tool with no path the gate can read is denied: the gate cannot tell what it would change. Any other call it cannot
read is allowed (AGENTS.md). A tool or a shape never seen is kept for `doctor` (core/unseen.py), by name and shape only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import functools
import json
import os
import re

from core import autorunfiles, calls, config, govern, messages, pinfiles, procenv, reach, repo_paths, connections, targets, tasks, unseen
from core import gitcard as gitcard_core
from core import termcard
from core import systems as systems_mod
from core.paths import board_serve_port, hook_serve_file, hook_serve_port
from core.context import Context
from core.events import Decision, HookEvent, merge
from core.lazywork import LazyModule
from core.logs import log_error

unattended = LazyModule("core.unattended")  # loaded at the first hook call that looks for the mark of a session, not with the command line (test_cli_imports)
drivegate = LazyModule(".drives", __package__)  # loaded where a call may touch a network drive
longjobs, netdrives = LazyModule("core.longjobs"), LazyModule("core.netdrives")
from . import approvals, askturn, builtin, external, failclosed, fallback, gitcard, gitcmd, harnesscmd, keyguard, listrules, outbox, readings, rules, scriptcheck, shellwords, superagent, targetfault, terminal
from . import policy as gate_policy
from .policy import POLICY_NAME, Compiled, validate_policy

NAME = "gate"
WRITE_KINDS = ("edit", "create")


def check_write(event: HookEvent, ctx: Context, compiled: Compiled) -> Optional[Decision]:
    for raw in event.paths:
        spelled = procenv.expandvars(procenv.expanduser(raw)) if raw.strip().startswith(("~", "$", "%")) else raw  # a tool that is given `~/x` or `$HOME/x` may expand it
        for absolute in repo_paths.resolve(raw, ctx.root, event.cwd) + (repo_paths.resolve(spelled, ctx.root, event.cwd) if spelled != raw else []):
            if repo_paths.has_git_folder(absolute):
                return Decision(permission="deny", reason=rules.git_folder(absolute))
            home = compiled.home_match(absolute)
            if home:  # 1.7.38 (C13 FR2 11b): the lists the guardrails trust (`~/.copilot-harness/integrity`) are guarded like a guardrail path, in admin mode too
                return Decision(permission="deny", reason=rules.admin_locked_file(absolute, f"{home}/**") if ctx.admin else rules.guardrail_file(absolute, f"{home}/**"))
            hit = compiled.refused_match(absolute)
            if hit:
                return Decision(permission="deny", reason=rules.target_refused_file(*hit))
            tree = compiled.repo_of(absolute)
            if tree:
                return Decision(permission="deny", reason=rules.target_tree_file(tree[0], tree[1]))
        readings = repo_paths.repo_relative(raw, ctx.root, event.cwd)
        for relative in (item for item in readings if item is not None):
            pattern = compiled.guardrail_match(relative)
            if pattern:
                reason = rules.admin_locked_file(relative, pattern) if ctx.admin else rules.guardrail_file(relative, pattern)
                return Decision(permission="deny", reason=reason)
            if compiled.owned_match(relative):
                return Decision(permission="deny", reason=rules.cli_owned_file(relative))
    return check_task_write(event, ctx)


def check_task_write(event: HookEvent, ctx: Context) -> Optional[Decision]:
    """A session that holds a task: the agent writes inside the task folder only. DEV/ holds what goes back to a target repository
    and opens once the person approved PLAN.md; the rest of the folder needs no approval. REQ/ and REF/ are the person's."""
    task = ctx.state.get("active_task")
    if not task:
        return None
    data = tasks.read(ctx.root, task)
    if data is None or data.get("status") != "open":
        return None  # a task that is gone or closed binds nobody
    approved = tasks.plan_approved(ctx.root, task, data)
    dev = f"{task}/{tasks.DEV_NAME}"
    autorun_on = tasks.autorun_live(data)  # a task in autorun (a run waiting for answers too): who writes what is fixed (the default agent: four files; the worker: not those)
    worker = bool(ctx.state.get("parent_session_id"))
    # workers without autorun (the task's workers switch): a worker session still never writes the four files. A subagent the parent named as another kind (a reviewer, a mapper) is not one.
    subs = data.get("subagents") if isinstance(data.get("subagents"), dict) else {}
    worker_guard = worker and not autorun_on and (autorunfiles.has_open_calls(data) or (isinstance(subs.get("workers"), int) and subs["workers"] >= 2)) and autorunfiles.child_type(ctx.root, event.surface, ctx.state) in ("", "worker")
    for raw in event.paths:
        for relative in repo_paths.repo_relative(raw, ctx.root, event.cwd):
            shown = relative if relative is not None else raw
            if relative is None or not _within(relative, task) or relative.lower() in (task.lower(), dev.lower()):
                return Decision(permission="deny", reason=rules.task_outside(shown, task), facts={"kind": "task-scope"})
            if autorun_on:
                limited = _autorun_write(relative, task, shown, worker)
                if limited:
                    return limited
            elif worker_guard:
                limited = _autorun_write(relative, task, shown, True)
                if limited and limited.facts.get("kind") == "autorun-write":  # not the plan: that refusal is a run's
                    return limited
            if relative.lower() == f"{task}/{tasks.PLAN_NAME}".lower():
                unclear = tasks.req_unclear(ctx.root, task, data)  # 1.8.49: a plan is written on a settled requirement, never beside an open one
                if unclear:
                    return Decision(permission="deny", reason=rules.task_req_unclear(shown, task, unclear), facts={"kind": "task-req-unclear"})
            if _within(relative, dev):
                if not approved:
                    again = tasks.plan_req_changed(ctx.root, task, data)  # approved before, for a requirement that is another one now
                    return Decision(permission="deny", reason=(rules.task_plan_req if again else rules.task_plan_first)(shown, task), facts={"kind": "task-plan-req" if again else "task-plan"})
                continue
            top = relative[len(task) :].strip("/").split("/", 1)[0]
            if top.lower() in tasks.PERSON_DIRS:
                return Decision(permission="deny", reason=rules.task_person_files(shown, task), facts={"kind": "task-scope"})
    return None


AUTORUN_FILES = tuple(name.lower() for name in (tasks.TODO_FILE, tasks.TASK_FILE, tasks.LOG_FILE, autorunfiles.QUESTIONS_FILE))


def _autorun_write(relative: str, task: str, shown: str, worker: bool) -> Optional[Decision]:
    """A task in autorun (design 11, D2). The default agent writes TODO.md, TASK.md, LOG.md and QUESTIONS.md of the task and nothing else: the rest is the worker's. The worker writes
    anything the rules above allow except those four. Nobody writes PLAN.md in a run (`autorun.deny.plan`). Not a stop: the agent parks the step."""
    below = relative[len(task) :].strip("/")
    if below.lower() == tasks.PLAN_NAME.lower():  # the plan is the person's: a change the agent wants goes into QUESTIONS.md as a question (a run never stops for it, and never writes the plan)
        return Decision(permission="deny", reason=messages.text("autorun.deny.plan", task=task, shown=shown), facts={"kind": "autorun-plan"})
    four = "/" not in below and below.lower() in AUTORUN_FILES
    if worker and four:
        return Decision(permission="deny", reason=messages.text("autorun.deny.write_worker", shown=shown), facts={"kind": "autorun-write"})
    if not worker and not four:
        return Decision(permission="deny", reason=messages.text("autorun.deny.write", task=task, shown=shown), facts={"kind": "autorun-write"})
    return None


def _within(relative: str, folder: str) -> bool:
    relative, folder = relative.lower(), folder.lower().rstrip("/")
    return relative == folder or relative.startswith(folder + "/")


def check_terminal(event: HookEvent, ctx: Context, compiled: Compiled, policy: dict, found: Optional[targets.Targets] = None, judged: Optional[Dict[str, Any]] = None, unreadable: Optional[BaseException] = None) -> Optional[Decision]:
    here = terminal.folders(event.cwd or "", ctx.root)  # the terminal's folder when it is not the root (a session opened on a folder below it): a short path is the file it names from there
    absolute = targetfault._absolute(event.command, event, ctx.root) if compiled.tree_writes else ""  # noqa: SLF001 - W8-08: a relative path (`source/...`, `./source/...`) is read from the terminal's folder too
    if terminal.unread(event.command, here) or (absolute and terminal.unread(absolute)):  # with its paths written out from the folders it runs in, the line is more text than the write rules read: it cannot be judged in time, so it does not pass
        return Decision(permission="deny", reason=rules.say("gate.command.toolong.moved"), facts={"kind": "command-length"})
    why = terminal.guardrail_write(event.command, compiled, here)
    if why:
        return Decision(permission="deny", reason=rules.admin_locked_terminal(why) if ctx.admin else rules.guardrail_terminal(why))
    why = terminal.owned_write(event.command, compiled, here)
    if why:
        return Decision(permission="deny", reason=rules.cli_owned_terminal(why))
    why = terminal.git_write(event.command, compiled, here)
    if why:
        return Decision(permission="deny", reason=rules.git_folder_terminal(why))
    why = terminal.tree_write(event.command, compiled) or (terminal.tree_write(absolute, compiled) if absolute else None)
    deleted = None if why else terminal.tree_write(event.command, compiled, here)  # only the terminal's folder says it: `rm -r build` typed in a target repository
    if deleted and not terminal.plain_delete(event.command):
        why = deleted
    if why:
        return Decision(permission="deny", reason=rules.target_tree_terminal(why))
    protect = functools.partial(_protected, found)  # the protected branches of the repository a command runs in (`found` is the target policy: bound now, the name is used again below)
    git = gitcmd.classify(event.command, event.cwd or "", protect)
    if git.kind == gitcmd.NEVER:
        return Decision(permission="deny", reason=rules.git_never(git.why, gitcmd.collapse(event.command)), facts={"kind": "list-refused"})
    said = harnesscmd.check(event.command, compiled)  # 1.7.38 (C13 F2): the harness commands only a person may run, read as the shell reads them (a quote, a variable, `xargs`, `python -m cli` hide nothing)
    if said:
        return Decision(permission="deny", reason=said, facts={"kind": "list-refused"})
    if harnesscmd.runs_wait(event.command) and str(tool_arguments(event).get("mode") or "sync").strip().lower() != "sync":  # 1.9.4 (D4): a `harness wait` in the background ends the turn's sleep with a new turn when the person answers; only the foreground lap is allowed (`async`, or a mode this gate does not know, is refused)
        return Decision(permission="deny", reason=rules.say("gate.wait.background"), facts={"kind": "wait-background"})
    made = harnesscmd.new_task_in(event.command)
    held = str(ctx.state.get("active_task") or "")
    if made is not None and held and (tasks.read(ctx.root, held) or {}).get("status") == "open":  # 1.9.13: a chat that works on an open task makes no second one (it would leave the first without its chat): the agent proposes it, the person starts it with one click
        return Decision(permission="deny", reason=rules.say("task.new.inside", task=held.rsplit("/", 1)[-1], name=made or "<name>"), facts={"kind": "new-task-inside"})
    other = harnesscmd.job_task_refusal(event.command, str(ctx.state.get("active_task") or ""), ctx.root)  # 1.9 (LJ-3): a job is watched for this chat's own task only
    if other:
        return Decision(permission="deny", reason=rules.say("job.other_task", task=other), facts={"kind": "job-other-task"})
    probe = harnesscmd.job_probe_refusal(event.command, ctx.root, (ctx.root / held) if held else None)
    if probe:
        return Decision(permission="deny", reason=rules.say(probe["key"], system=probe["system"]), facts={"kind": "job-probe"})
    asked = [event.command] + shellwords.dialects(event.command)  # the line as the shell reads its escapes: `$SQLCMD` + backslash + new line + `PASSWORD` is one name to bash, `local\host` is `localhost`
    secret = next(filter(None, (_password_read(ctx.root, text, lambda: owned_names(event, ctx)) for text in asked)), "")  # (A10) a variable a connection type keeps a password in, read in any spelling: refused, whatever runs it
    if secret:
        return Decision(permission="deny", reason=rules.say("gate.secret_variable", name=secret, call=event.command), facts={"kind": "list-refused"})
    said = scriptcheck.dynamic_refusal(event.command, policy, admin=bool(ctx.admin))  # hook speed round 3 (red team): a write whose target is built at run time (`d=.harness; printf x > $d/runtime/x.json`) and names a guardrail folder
    if said:
        return Decision(permission="deny", reason=said, facts={"kind": "dynamic-guardrail"})
    task = ctx.state.get("active_task")  # 1.7.38 (C13 FR 17b, FR2 3): a script or code this line runs that writes to a guardrail path is refused (best effort); in the person's admin session only what stays closed there counts
    said = scriptcheck.refusal(event.command, ctx.root, event.cwd or "", (ctx.root / str(task)) if task else None, policy, admin=bool(ctx.admin))
    if said:
        return Decision(permission="deny", reason=said, facts={"kind": "script-guardrail"})
    exempt = listrules.exempt_for(_open_task_dir(ctx), event.cwd or str(ctx.root))  # 1.9.4 (C1): a delete of explicit files inside the task folder does not wait
    verdict = terminal.check(event.command, compiled, network_judged(ctx), exempt)
    if verdict is None or verdict[0] != "deny":  # 1.7.38 (C13 F2): a command string a shell is given (`pwsh -Command '...'`, `bash -c '...'`) goes through the same rules as a bare line; the strictest answer stands
        for inner in external.nested(event.command):
            found = terminal.check(inner, compiled, network_judged(ctx), exempt)
            if found is not None and (verdict is None or (found[0] == "deny" and verdict[0] != "deny")):
                verdict = found
    if verdict is not None and verdict[0] == "deny":
        return Decision(permission="deny", reason=rules.terminal_denied(verdict[1], event.command), facts={"kind": "list-refused"})
    listed = lists_verdict(event, ctx, compiled, protect, exempt, network_judged(ctx))  # 1.9.4 (the decided lists): the readings of the line, the code and the arguments that hide a command, the sensitive-file list
    if listed is not None and listed[0] == "deny":
        return Decision(permission="deny", reason=listed[2], facts={"kind": "list-refused"})
    if listed is not None and verdict is None:
        verdict = (listed[0], listed[1])
    if verdict is None and deleted:  # a delete in a target repository is a card for the person, also when the checker takes over the delete rule: it never passes on its own
        verdict = ("ask", deleted)
    if verdict is None and not compiled.handing:  # 1.9.43: a script that reaches a database and holds a write waits for the person (a card in a task); with the checker on (2026-12-15) the checker judges it, and an opened connection passes it
        said = scriptcheck.db_write(event.command, ctx.root, event.cwd or "", (ctx.root / str(task)) if task else None)
        if said:
            verdict = ("ask", said)
    port = next(filter(None, (asks_board(ctx, text) for text in asked)), 0)
    if port:
        return Decision(permission="deny", reason=rules.board_request(port))
    port = next(filter(None, (asks_hook_service(ctx, text) for text in asked)), 0)
    if port:
        return Decision(permission="deny", reason=rules.say("gate.hookserve.request", port=port), facts={"kind": "hookserve"})
    outside = check_external(event, ctx, judged, policy)
    if outside:
        return outside
    if git.kind == gitcmd.APPROVE and not compiled.handing and not (verdict is not None and verdict[0] == "ask" and _open_task(ctx)):  # a git change with a delete or a network call in the same line is held as the command a rule holds: the person reads the whole line
        return check_git(event, ctx, policy, found, git, unreadable)
    if verdict is None:
        return None
    permission, why = verdict
    if permission == "ask" and any(env in ("PROD", "QAT") for _name, env in drivegate.named(ctx.root, event.command)):  # on a network drive of QAT or PROD the agent only reads: what a rule holds there is refused
        return Decision(permission="deny", reason=rules.terminal_denied(why, event.command), facts={"kind": "drive-refused"})
    if permission == "ask" and _open_task(ctx):
        return check_terminal_ask(event, ctx, policy, why, compiled)  # 1.9.4 (step 4): a command a rule holds is a card of the board; with no task open there is no page to draw it on, and the host asks as before
    reason = rules.terminal_denied(why, event.command) if permission == "deny" else rules.terminal_ask(why)
    return Decision(permission=permission, reason=reason)


def _protected(found: Optional[targets.Targets], directory: Optional[str]) -> List[str]:
    return targets.protected_for(found, directory)


def _open_task_dir(ctx: Context) -> Optional[Any]:
    data = _open_task(ctx)
    return (ctx.root / str(data["task"])) if data else None


def _judge_line(line: str, event: HookEvent, compiled: Compiled, protect: Any, exempt: Any, judged: Any = None, deny_only: bool = False) -> Optional[Tuple[str, str, str]]:
    """`(permission, why, reason)` of one command line as if it were written directly: the rules of the terminal (and of the shells in it), a git command that is never approved, a command only a person runs, the sensitive-file list."""
    verdict = terminal.check(line, compiled, judged, exempt)
    for inner in external.nested(line):
        other = terminal.check(inner, compiled, judged, exempt)
        if other is not None and (verdict is None or (other[0] == "deny" and verdict[0] != "deny")):
            verdict = other
    if verdict is not None and verdict[0] == "deny":
        return "deny", verdict[1], rules.terminal_denied(verdict[1], line)
    git = gitcmd.classify(line, event.cwd or "", protect)
    if git.kind == gitcmd.NEVER:
        return "deny", git.why, rules.git_never(git.why, gitcmd.collapse(line))
    said = harnesscmd.check(line, compiled)
    if said:
        return "deny", said, said
    if deny_only:  # a reading to look for a refusal in (a script block): a hold of it is for the line as written to say
        return None
    if git.kind == gitcmd.APPROVE and not compiled.handing:
        return "ask", git.why, ""
    if verdict is not None:
        return verdict[0], verdict[1], ""
    sensitive = listrules.sensitive(line)
    return ("ask", sensitive, "") if sensitive else None


def _password_read(root: Path, command: str, owned: Callable[[], set] = set) -> str:
    """(A10) The name of a variable that holds a password (`auth.*.env` of a connection type: field `password` or `token`) the command reads, or "". A connection's own call
    may hand its program its own variable (`owned`) as the argument of a password option (`--token "$T"`, `-P "$T"`), never in a statement or a text (`-Q "SELECT '$T'"` would print it, `--comment "$T"` would post it)."""
    if not re.search(r"pass|token", command, re.IGNORECASE):
        return ""
    names = {"SQLCMDPASSWORD"}
    try:
        for kind in connections.types(root, guard=True).values():
            for way in (kind.get("auth") or {}).values():
                env = way.get("env") if isinstance(way, dict) else None
                names.update(var for var, field in (env or {}).items() if field in ("password", "token"))
    except Exception:  # noqa: BLE001 - the one word still stands
        pass
    for name in sorted(names):
        for found in re.finditer(r"\$\(\s*" + re.escape(name) + r"\s*\)|\$\{?" + re.escape(name) + r"\b\}?|\$env:" + re.escape(name) + r"\b|%" + re.escape(name) + "%", command, re.IGNORECASE):
            before, after = command[:found.start()], command[found.end():]
            whole = not found.group(0).startswith("$(") and re.search(r"(?:^|\s)(?:-P|--?(?:[\w-]+-)?(?:password|passwd|pwd|token|pat|secret))[\s=]+\"?$", before, re.IGNORECASE) and re.match(r"\"?(?=\s|$)", after)
            if not (whole and name in owned()):
                return name
    return ""


def lists_verdict(event: HookEvent, ctx: Context, compiled: Compiled, protect: Any, exempt: Any, judged: Any) -> Optional[Tuple[str, str, str]]:
    """The decided lists (1.9.4, `listrules.py`, `readings.py`) that a pattern of `gate.json` cannot say, as `(permission, why, reason)` or None: a refusal first, else the strictest hold.
    A: the line read as its variables, aliases and functions say (A14); code and arguments that hide a command, judged as if written directly (A5, A12); a file of the sensitive-file list (A1-A3).
    B3: statements that write sent into a program that reads statements."""
    command = event.command or ""
    held: Optional[Tuple[str, str, str]] = None

    def keep(got: Optional[Tuple[str, str, str]]) -> bool:
        nonlocal held
        if got is None:
            return False
        if got[0] == "deny":
            held = got
            return True
        if held is None:
            held = got
        return False

    shown = [command] + shellwords.dialects(command)  # the line as the shell reads its escapes (`` c`hmod ``, `c\hmod`, a word that goes on behind a backslash at the end of a line): one reading more for the lists that read the line as written
    for text in dict.fromkeys(inner for line in shown for inner in [line] + external.nested(line)):
        why = listrules.reader_fed(text)
        if why:
            return "deny", why, rules.terminal_denied(why, command)
        rights = listrules.rights_change(text)
        if rights:
            keep(("ask", rights, ""))
    expression = listrules.call_expression(command)  # 1.9.4 review (blocker 2): `& (Get-Command git) push`, `& ("g"+"it") push`, an alias to such an expression: the program is not known, so the line is held (a refusal of a reading below still stands)
    if expression:
        keep(("ask", expression, ""))
    for text in readings.of(command)[1:]:  # a program named by a variable or an alias is judged as that program (A14)
        if keep(_judge_line(text, event, compiled, protect, exempt, judged)):
            return held
    for text in readings.blocks(command):  # a script block is read as the commands in it, for a refusal
        if keep(_judge_line(text, event, compiled, protect, exempt, judged, deny_only=True)):
            return held
    sensitive = next(filter(None, (listrules.sensitive(text) or listrules.sensitive_glob(text, posix=not power_shell(event)) for text in shown)), None)  # 1.9.4 review (10): a glob that could name a file of the list is held like the file; a pattern of marks in quotes (`grep -c '.*'`) is no file name to a POSIX shell
    if sensitive:
        keep(("ask", sensitive, ""))
    deleted = listrules.api_deletes(command)  # 1.9.4 review (8): `python -c "shutil.rmtree('/')"`, `node -e "fs.rmSync(...)"`
    if deleted:
        if deleted[0] == "deny":
            return "deny", deleted[1], rules.terminal_denied(deleted[1], command)
        if not compiled.handing:  # (2026-12-17) with the checker on it reads the code like `rm`: a delete in the task's DEV/ passes, any other waits; the root or a system folder stays refused above
            keep(("ask", deleted[1], ""))
    if readings.failed(command):  # 1.9.4 review (10): a reading that raised is not skipped: pass is strict
        keep(("ask", messages.text("gate.list.unreadable"), ""))
    lines, unreadable = listrules.hidden_lines(command)
    for line in lines:
        port = asks_board(ctx, line)  # 1.9.4 review (9): a request to the board written in code, in pieces
        if port:
            return "deny", rules.board_request(port), rules.board_request(port)
        if keep(_judge_line(line, event, compiled, protect, exempt, judged)):
            return held
    if unreadable:
        keep(("ask", unreadable, ""))
    return held


_FOLDER_ONLY = frozenset(["cd", "pushd", "popd", "chdir", "set-location", "sl", "push-location", "pop-location"])  # a command that only changes folder is never the "what" of a card


def held_program(command: str, compiled: Optional[Compiled], why: str) -> str:
    """The program the card's "what" names (fix/gate-false-holds, W8-01, W9-17): the one the `ask` rule of `gate.json` that held the line matched (`curl` in `cd x && curl ...`, in `cat a; curl ...`), else the first program
    of the line that does more than change folder (`python3` in `cd x && python3 - <<EOF`). "" when none can be read."""
    text = terminal.normalize(command)
    for regex, said in (compiled.ask if compiled is not None else []):
        if said != why or said in getattr(compiled, "shares", ()):  # (1.9.48) that pattern finds the folder, not the program
            continue
        for found in regex.finditer(text):
            name = termcard.program_of(text[found.start():].lstrip(" \t\r\n;&|({!"))
            if name:
                return name
    try:
        segments = gitcmd.split_segments(command, plain=True)
    except Exception:  # noqa: BLE001 - the first word of the line is said, as before
        segments = []
    for segment in segments:
        words = [word for word in segment if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", word)]
        if words and shellwords.name(words[0]) not in _FOLDER_ONLY:
            return termcard.program_of(words[0])
    return termcard.program_of(command)


WORKER_REFUSALS = 3  # (autorun fence) refusals in a row of this kind (a call only the person could approve) after which the worker is told to stop the step and say so
HELD_ROW = "worker_held_row"  # the count of them, in the subagent session's gate state: a call the gate lets through sets it back to 0


def worker_no_card(event: HookEvent, ctx: Context, why: str) -> Optional[Decision]:
    """(autorun fence) A subagent's call that a rule gives to the person is never a card: the approval would be bound to the subagent's session, which ends with its call, so nobody could use it,
    and the card would stand on the board as a wait for nothing. The call is refused and the subagent is told to find another way; at the `WORKER_REFUSALS`th such refusal in a row (other refusals do not
    count; a call the gate lets through starts the count again), to stop and end its reply with a `REFUSED:` line that names the command. The step is parked when the worker's call ends with no `DONE:`
    (`autorun.park_if_refused`); with no autorun the main agent reads the reply and runs the command itself: then its card is the main agent's and the person can approve it. The main agent's calls are
    not touched (None). Every card the gate makes for a person passes here first: `check_terminal_ask`, `check_git`; an outside call of a subagent is refused before (`external-subagent`)."""
    if not ctx.state.get("parent_session_id"):
        return None
    mine = ctx.module_state(NAME)
    count = int(mine.get(HELD_ROW) or 0) + 1
    mine[HELD_ROW] = count
    command = approvals.exact(event.command or "")
    key = "gate.worker.held.stop" if count >= WORKER_REFUSALS else "gate.worker.held"
    return Decision(permission="deny", reason=rules.say(key, why=why, command_line=command, count=count), facts={"kind": "worker-held", "refusals": count, "why": why})


def unattended_no_card(ctx: Context, why: str) -> Optional[Decision]:
    """An unattended session leaves no held call behind: what would be a card is refused before anything is stored (`_unattended` gives it its words and counts it). None in every other session."""
    if not getattr(ctx, "unattended", False):
        return None
    return Decision(permission="deny", reason=why, facts={"kind": unattended.KIND, "why": why})


def check_terminal_ask(event: HookEvent, ctx: Context, policy: dict, why: str, compiled: Optional[Compiled] = None, offers: Optional[List[Dict[str, Any]]] = None) -> Decision:
    """A terminal command that a rule of `gate.json` holds (a delete, the network, an install) waits for a person (1.9.4, step 4): the same card as a git change. An entry of the action approvals with `system: "terminal"`
    (`core.termcard`); the agent is told the handle only, runs `harness wait --approval <handle>` and, once the person approved on the board, the same command once more (`kind: terminal-approved`, noted by `note_held_run`)."""
    refused = unattended_no_card(ctx, why) or worker_no_card(event, ctx, why)
    if refused is not None:
        return refused
    minutes = approvals.minutes(policy)
    used = approvals.consume(ctx.root, event.session_id, event.command, minutes, file=approvals.ACTIONS)
    if used:
        return Decision(facts={"kind": "terminal-approved", "git_handle": approvals.ref(used), "git_verb": str(used.get("verb") or "")})  # no permission: the call goes on; the facts are logged
    data = _open_task(ctx)
    task = data["task"] if data else None
    cwd = event.cwd or ""
    extra = {"system": termcard.SYSTEM, "env": "", "verb": held_program(event.command, compiled, why) or "run", "target": "", "task": task or "", "cwd": cwd, "named": True, "holds": [], "why": why, "folder": termcard.folder_of(cwd)}
    if offers and task:  # a network drive the task has not opened: the card's Open button opens it
        extra["offers"] = offers
    try:
        code = approvals.request(ctx.root, event.surface, event.session_id, event.command, minutes, file=approvals.ACTIONS, extra=extra, call_id=event.call_id)
    except approvals.TooManyWaiting as full:
        return Decision(permission="deny", reason=rules.too_many_waiting(str(full)), facts={"kind": "terminal-too-many"})
    handle = approvals.ref_of(ctx.root, code, file=approvals.ACTIONS)
    return Decision(permission="deny", reason=rules.terminal_needs_approval(why, approvals.exact(event.command), handle, minutes), facts={"kind": "terminal-approval"})


def check_git(event: HookEvent, ctx: Context, policy: dict, found: Optional[targets.Targets], git: Any, unreadable: Optional[BaseException] = None) -> Decision:
    """A git command that changes a repository waits for a person (1.9.4, step 3): the same card as an outside call. The call is an entry of the action approvals with `system: "git"` (`core.gitcard`); the agent is told the handle only,
    runs `harness wait --approval <handle>` and, once the person approved on the board, the same command once more. An approval that is there is used up and the call goes through (`kind: git-approved`: the run is noted at the end of the
    judgement, `note_git_run`). A call that the target policy being unreadable would refuse is refused here, before anything is stored (a request for a call that ends refused would be a card nobody can answer)."""
    refused = unattended_no_card(ctx, getattr(git, "why", "") or "") or worker_no_card(event, ctx, getattr(git, "why", "") or "")
    if refused is not None:
        return refused
    minutes = approvals.minutes(policy)
    used = approvals.consume(ctx.root, event.session_id, event.command, minutes, file=approvals.ACTIONS)
    if used:
        return Decision(facts={"kind": "git-approved", "git_handle": approvals.ref(used), "git_verb": str(used.get("verb") or "")})  # no permission: the call goes on; the facts are logged
    if unreadable is not None:
        refused = target_refusal(event, ctx, policy, unreadable)
        if refused:
            return refused
    data = _open_task(ctx)
    task = data["task"] if data else None
    extra = gitcard.entry_extra(event, git, found, task, targets.protected_for(found, event.cwd or None))
    try:
        code = approvals.request(ctx.root, event.surface, event.session_id, event.command, minutes, file=approvals.ACTIONS, extra=extra, call_id=event.call_id)
    except approvals.TooManyWaiting as full:
        return Decision(permission="deny", reason=rules.too_many_waiting(str(full)), facts={"kind": "git-too-many"})
    handle = approvals.ref_of(ctx.root, code, file=approvals.ACTIONS)  # the agent is told the handle; the code the person types stays in the entry
    return Decision(permission="deny", reason=rules.git_needs_approval(git.why, approvals.exact(event.command), handle, minutes), facts={"kind": "git-approval"})


def target_refusal(event: HookEvent, ctx: Context, policy: dict, unreadable: BaseException) -> Optional[Decision]:
    """The refusal of a call that may reach a target repository while the target policy cannot be read (1.7.38, C13 F2b), or None."""
    try:
        file, problem = targets.diagnose(ctx.root, unreadable)
    except Exception:  # noqa: BLE001 - a name for the text
        file, problem = f"{targets.POLICY_NAME}.json", str(unreadable)[:200]
    return targetfault.check(event, ctx, policy, WRITE_KINDS, file, problem)


HELD_KINDS = ("git-approval", "terminal-approval", "worker-held")  # the gate's `kind` of a call it holds as a card of its own (not an outside call)


def note_git_run(event: HookEvent, ctx: Context, decided: Optional[Decision]) -> None:
    """A git command the person approved went through: the task keeps the line (`calls.jsonl`, `how: approved`, the handle, the command), as for an outside call. Never in the way of the call."""
    try:
        kind = (decided.facts or {}).get("kind") if decided is not None else ""
        if decided is None or decided.permission or kind not in ("git-approved", "terminal-approved"):
            return
        data = _open_task(ctx)
        if data:
            calls.note(ctx.root, data["task"], event.command, gitcard_core.SYSTEM if kind == "git-approved" else termcard.SYSTEM, "", str((decided.facts or {}).get("git_verb") or "git"), "approved", str((decided.facts or {}).get("git_handle") or ""), floor=False)
    except Exception:  # noqa: BLE001 - a note must not stop the call
        return


FILE_OPTIONS = re.compile(r"(?:^|\s)(?:-[A-Za-z]*[oODK]|--(?:output|remote-name|remote-header-name|dump-header|trace|trace-ascii|stderr|config|create-dirs|libcurl)\b)")
WEB_PROGRAM = re.compile(r"(?:^|[\s/])(curl|wget|invoke-webrequest|iwr|invoke-restmethod|irm)(?:\.exe)?(?=\s|$)", re.IGNORECASE)
WGET_STDOUT = re.compile(r"(?:^|\s)(?:-[A-Za-z]*O\s*-(?=\s|$)|--output-document(?:=|\s+)-(?=\s|$))")  # wget prints to the terminal only when its output file is `-`; otherwise it saves a file named after the address
WGET_FILES = re.compile(r"(?:^|\s)(?:-[A-Za-z]*[oaPrmxcNi]|--(?:output-file|append-output|directory-prefix|recursive|mirror|input-file|force-directories|continue|timestamping|warc-file|save-cookies|save-headers|post-file|body-file|config|ca-certificate)\b)")
POWERSHELL_FILE = re.compile(r"(?:^|\s)-o[a-z]*(?=[\s:=]|$)", re.IGNORECASE)  # -OutFile and its short forms (-OutVariable too: it asks, which is safe)


def writes_a_file(segment: str) -> bool:
    """(1.7.38, D1-7) Does this web call save to a file? `curl -o`, `wget` unless its output is `-`, PowerShell `-OutFile`. Such a call could write a guardrail file, so the rule of the network still asks, whatever the address."""
    found = WEB_PROGRAM.search(segment)
    program = found.group(1).lower() if found else "curl"
    args = segment[found.end():] if found else segment
    if program == "wget":
        return not WGET_STDOUT.search(args) or bool(WGET_FILES.search(args))
    if program != "curl":
        return bool(POWERSHELL_FILE.search(args))  # PowerShell's own commands: curl's letters (`-Method` has an `o` and a `d`) mean nothing there
    return bool(FILE_OPTIONS.search(args) or POWERSHELL_FILE.search(args))


def network_judged(ctx: Context) -> Optional[Any]:
    """For the ask rule of the network (1.7.38, Q20): says of one command whether a system the gate knows has judged it, so a `curl` to an Azure DevOps address is not asked about twice. A curl owns by the
    addresses it names only when every one is the system's (`external.addresses_fit`): a curl to the cloud that also names another place is judged as any other curl. Nothing when the list cannot be read."""
    try:
        listed = ctx.policy("tools").get("systems") or {}
        if not listed or external.validate(listed):
            return None
    except Exception:  # noqa: BLE001 - the rule asks as before
        return None

    def judged(segment: str) -> bool:
        if writes_a_file(segment):  # a web call that writes a file (`curl -o`, `-O`, `--output`, `-D`, a config file, `wget` that does not print, `-OutFile`) could write a guardrail file: it asks, as before
            return False
        try:
            found = external.classify(segment, listed)
            if not found or not all(action.system for action, _decision in found):
                return False
            return True  # a program that only an address makes a call is owned only when every address it names is the system's (external.addresses_fit)
        except Exception:  # noqa: BLE001 - when in doubt, ask
            return False

    return judged


def power_shell(event: HookEvent) -> bool:
    """1.9.2-beta.1: is the line run by PowerShell? The terminal tool of a Copilot session on Windows is named for it (`powershell`, `PowerShell`); VS Code's own terminal tool runs PowerShell there by default. Read
    only to know that `$e = "..."` sets a variable (`external._power_assignment`); a POSIX shell runs the program in `$e`, so anything else keeps the strict reading."""
    name = (event.tool_name or "").lower()
    return name == "powershell" or (os.name == "nt" and name == "run_in_terminal")


def judge_external(event: HookEvent, ctx: Context) -> Optional[Dict[str, Any]]:
    """A call to a system the company listed under `systems` (tools.override.json), or None.

    `{action, decision, passes, approved}`. `decision` is what the policy says (external.py); `passes` is whether the call goes
    through: `allow`, or `task` in a task whose plan the person approved, or in a test task for an environment the person let the agent run (an `outbox` call passes later, when `check_external`
    finds the person's approval: then `approved` is set). No list, or a list that does not validate, means no rule here:
    doctor and `tools check` report the break, and the gate does not guess what a broken policy meant (a hook that fails
    itself must not hurt normal work).

    A command line of several commands is judged one command at a time (1.7.21): it goes through only when every command does; the answer is the one that stops it, the strictest first.
    """
    try:
        systems = ctx.policy("tools").get("systems") or {}
        invalid = external.validate(systems) if systems else []
        if invalid:  # 1.7.38 (C13 F2): a list the gate cannot trust judges nothing, so a line that names a program a tool pack governs is refused (the old way passed every call)
            return failclosed.refusal(ctx.root, event.command, invalid[0], "invalid")
        govern.remember(ctx.root)  # 1.7.38 (C13 F2c): a note for the day the list of knowledge bases cannot be read
        bare = connections.unconnected(ctx.root, systems)  # 1.7.38 (C13 F2b): the programs a tool pack declares that no connection lists: a call of one is refused, it names no place to be judged for
        if not systems and not bare:
            return None
        task = ctx.state.get("active_task")
        scanned = bool(systems) or any(not item.get("direct_only") for item in bare.values())  # 1.7.38 (C13 F2c): the names in scripts and words of the line are read only when a system the gate reads is there; the programs of a pack that is off and that no connection uses are refused when called directly, nothing more
        every = external.classify(event.command, {**systems, **bare}, unseen=scanned, root=ctx.root, cwd=event.cwd or "", folder=(ctx.root / str(task)) if task else None, power=power_shell(event))
        results = [_judge_one(event, ctx, {**systems, **bare}, action, decision) for action, decision in every]
    except Exception as error:  # noqa: BLE001 - 1.7.38 (C13 F2): the gate failed on this line: refused when the line names a program a tool pack governs, as before (no opinion) when it names none
        return failclosed.refusal(ctx.root, event.command, error)
    if not results:
        return None
    stopped = [item for item in results if not item["passes"]]
    pool = stopped or results
    best = pool[0]
    for item in pool:
        rank = (external.DECISIONS.index(item["decision"]), _worst_zone(item["action"]))  # the strictest decision; of equal ones the part that opening a connection cannot pass (a statement on no list, a faulty file) speaks for the line (1.7.38, F1 M6)
        if rank > (external.DECISIONS.index(best["decision"]), _worst_zone(best["action"])):
            best = item
    offers = [item["offer"] for item in stopped if item.get("offer")]
    if len(stopped) > 1 and len(offers) < len(stopped):  # a line is let through only when every part is: opening what can be opened would still leave a part held, so the card offers nothing and says which part still needs the person
        offers = []
    best["offers"] = _offers(offers)
    if len(stopped) > 1:  # why each part of the line is held (the card names each system and says why)
        best["holds"] = [{"system": item["action"].system, "env": item["action"].env, "zone": getattr(item["action"], "zone", ""), "note": getattr(item["action"], "note", ""), "opens": bool(item.get("offer"))} for item in stopped]
    best["all"] = results  # (1.9.43) every part of the line: each write that goes through leaves its own pass (`_leave_passes`)
    best["hint"] = (({**systems, **bare}).get(best["action"].system) or {}).get("hint")  # what to do instead: the system may be one made for a pack that is off, which the tools policy does not list
    best["systems"] = {**systems, **bare}  # (A9) the programs whose calls the gate judges: a part of the line made only of these goes to no checker
    return best


def _leave_passes(ctx: Context, judged: Dict[str, Any], data: Optional[Dict[str, Any]]) -> None:
    """(1.9.43, checkpoint 2) The line goes through: each write or run of a pack's program in it leaves one pass (`core.writepass`), which the program takes right before it writes.
    A write the gate did not let through as written (from a script, another program, a model's approval in the gate's place) finds no pass, and the program does not write. Never raises."""
    from core import writepass  # loaded here: only a call that a pack's system lets through needs it, and every module costs a hook process and `harness` (test_cli_imports)

    try:
        minutes = approvals.minutes(ctx.policy(POLICY_NAME))
    except Exception:  # noqa: BLE001 - the default time
        minutes = writepass.DEFAULT_MINUTES
    for item in judged.get("all") or [judged]:
        action = item.get("action")
        if action is None or action.verb not in (external.WRITE, external.EXEC) or not action.argv or not action.call:
            continue
        writepass.leave(ctx.root, action.call.split(" ", 1)[0], action.argv, str(item.get("how") or judged.get("how") or ""), str((data or {}).get("task") or ""), minutes, str(item.get("code") or judged.get("code") or ""))


def _worst_zone(action: Any) -> int:
    """How far a part of a held line is from passing: a statement on no list or a faulty file (3, 2: never opened), the write list of a connection that is not open (1), the rest (0)."""
    return {"broken": 3, "ask": 2, "write": 1}.get(getattr(action, "zone", ""), 0)


def _offers(found: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One offer for each connection of a held line (the same connection twice is one offer; its linked items are joined)."""
    out: Dict[str, Dict[str, Any]] = {}
    for item in found:
        have = out.setdefault(item["system"], dict(item))
        if item.get("refs"):
            have["refs"] = sorted(set(have.get("refs") or []) | set(item["refs"]))
    return list(out.values())


def _judge_one(event: HookEvent, ctx: Context, systems: Dict[str, Any], action: external.Action, decision: str) -> Dict[str, Any]:
    passes = decision == external.ALLOW
    how = "allow" if passes else ""  # what let it through (core.calls): the evidence says it (1.7.9)
    if action.unseen and action.why == "prefix":  # `S='sqlcmd ...' $S ...`: the shell fills in `$S` before it is set, so the line does not run what it says; the gate knows that: refused, with why
        return {"action": action, "decision": external.DENY, "passes": False, "approved": False, "opened": False, "how": "", "code": "", "unseen": True, "refused": "prefix"}
    if action.unseen or (action.zone == "blocked" and action.why != "failed") or (action.zone == "unpinned" and not action.note):  # (A10) the gate is not sure: a program it cannot read or
        # judge, a call whose connection it cannot tell. Held, whatever the task allows: the checker reads it, or the person (`unseen_way`). A gate that failed, or a statement of the refuse list, stays refused
        return {"action": action, "decision": external.HUMAN, "passes": False, "approved": False, "opened": False, "how": "", "code": "", "unseen": True, "unsure": True}
    if action.zone in ("unpinned", "blocked"):  # 1.7.38 (C13 F2): a call that reaches no connection the gate can name, or a program it cannot judge: refused, nothing to approve
        return {"action": action, "decision": external.DENY, "passes": False, "approved": False, "opened": False, "how": "", "code": "", "refused": action.zone}
    if action.file_why == "missing":  # (1.9.48) the file the call runs is not there: nothing to approve, the agent is told the closest name
        return {"action": action, "decision": external.DENY, "passes": False, "approved": False, "opened": False, "how": "", "code": "", "missing": action.file}
    if action.why == "command":  # the pack's own program has no such command (1.7.38): nothing to approve, nothing runs
        return {"action": action, "decision": external.DENY, "passes": False, "approved": False, "opened": False, "how": "", "code": "", "unknown": action.target}
    if event.agent_type.strip():  # a subagent (the reviewer, the mapper) reads only: the person's leave (a plan, a grant, an open connection, an approval) is the main agent's, never its own (1.7.9)
        return {"action": action, "decision": decision, "passes": passes, "approved": False, "opened": False, "how": how, "code": "", "subagent": not passes}
    opened = False
    system = systems.get(action.system) or {}
    conn = str(system.get("base") or action.system)  # (smars-beta 2.0.18) a rider's system (`ssis` on a `sqlserver` connection) is opened with its connection
    scope = systems_mod.open_scope(system, action.env)  # 1.7.38: how far the person may open this connection: all, items or no (prod is always no)
    whole = not systems_mod.may_open(system, action.env)  # 1.8.51: the person may open this connection whole (QAT and PROD only when declared read-only)
    seen = not getattr(action, "blind", False) and getattr(action, "file_why", "") in ("", "destroy")  # 1.8.51: the gate saw all the call does (no unread file, no unseen input, no stray output file)
    grave = getattr(action, "grave", "")  # (the fence experiment, 2026-12-15) a whole database, a schema, a user or a login dropped: the person's, opened or not; the type's rule decides
    if not passes and whole and seen and not grave and getattr(action, "zone", "") not in ("refuse", "broken"):  # 1.8.51: an opened connection passes every call, whatever its rule says; the account it signs in with protects it.
        data = _open_task(ctx)  # Never the refuse list, a broken pack, nor what reaches no connection the gate can name (those were answered above)
        if data and _conn_opened(data, conn, action.env):
            return {"action": action, "decision": decision, "passes": True, "approved": False, "opened": True, "how": "opened", "code": ""}
    if decision == external.TASK:
        data = _open_task(ctx)
        if data and _test_granted(data, action.env):
            passes, how = True, "runner"
        elif data and tasks.plan_approved(ctx.root, data["task"], data):
            passes, how = True, "plan"
    scoped = _item_scope(action.call or action.text, system, action.verb, _open_task(ctx)) if decision in (external.TASK, external.OUTBOX, external.HUMAN) else None
    if scoped and scoped[0] == "unlinked":  # a write to an item the task does not name: refused, with the line that links it (1.7.18)
        return {"action": action, "decision": external.DENY, "passes": False, "approved": False, "opened": False, "how": "", "code": "", "unlinked": scoped[1]}
    if scoped and scoped[0] == "opened" and scope in (systems_mod.ITEMS, systems_mod.ALL):  # a write to an item the task names, and the person opened it (`task allow --links`, with the items named then)
        return {"action": action, "decision": decision, "passes": True, "approved": False, "opened": True, "how": "opened", "code": ""}
    if scoped and scoped[0] == "opened":  # the person opened the linked items, but this connection's type does not let them through (a company lowered it to `no`): held as before
        scoped = ("linked", scoped[1])
    held = decision in (external.TASK, external.OUTBOX, external.HUMAN) and not passes
    unjudged = getattr(action, "zone", "") in ("ask", "broken")  # a call of a type with lists that is in no list (a script the gate could not read, a statement off the write list): opening the connection does not let it through, each run waits for the person
    listed_write = getattr(action, "zone", "") == "write"  # every statement is on the type's read or write list (1.7.38, C13 SQL): a destroy that the write list names (`DROP TABLE`, `TRUNCATE TABLE` on DEV) passes an opened connection too
    if held and not whole and systems_mod.may_open(system, action.env) != "read-only" and scope == systems_mod.ALL and (action.verb != external.DESTROY or listed_write) and not unjudged and not grave:  # a system written by hand opened before 1.8.51 by its old rule: its listed writes still pass
        data = _open_task(ctx)
        opened = bool(data and _conn_opened(data, conn, action.env))
        passes = opened
        how = "opened" if opened else ""
    result = {"action": action, "decision": decision, "passes": passes, "approved": False, "opened": opened, "how": how, "code": ""}
    if not passes and (unjudged or not seen or not action.named) and action.zone not in ("broken", "refuse") and action.file_why not in ("refuse", "destroy"):  # (A10) a statement on no list, input the gate cannot see, a verb it could not name: not sure, the checker reads it
        result["unsure"] = True
    if decision == external.OUTBOX and not passes:  # what the card can offer: open this connection (or its linked items) for the task. A line with writes to two connections has one offer for each
        if scope == systems_mod.ITEMS and scoped and scoped[0] == "linked":  # a write to a linked ticket: the card opens the linked items, as before (the whole connection is ticked in the pop, 1.8.51)
            result["offer"] = {"system": conn, "env": action.env, "scope": systems_mod.ITEMS, "refs": [scoped[1]]}
        elif whole and seen and not grave and getattr(action, "zone", "") != "broken":  # 1.8.51: the card opens the connection whole, as the pop does (not for a call opening would not pass)
            result["offer"] = {"system": conn, "env": action.env, "scope": systems_mod.ALL}
        elif scope == systems_mod.ALL and systems_mod.may_open(system, action.env) != "read-only" and (action.verb != external.DESTROY or listed_write) and not unjudged and not grave:
            result["offer"] = {"system": conn, "env": action.env, "scope": systems_mod.ALL}
    return result


def check_mcp(event: HookEvent, ctx: Context) -> Optional[Decision]:
    """An MCP tool an installed tool pack names (1.7.14): a read goes through, a write or an exec waits for the person's yes in Copilot (`ask`), a destroy
    is refused, and a subagent may only read. Logged as a call to the tool pack. A tool no tool pack names is left as it was."""
    try:
        from core import toolpacks

        found = toolpacks.mcp_verb(ctx.root, event.tool_name)
    except Exception as error:  # noqa: BLE001 - 1.7.38 (C13 F2): a tool pack that cannot be read must not let its own MCP tool through: refused when the tool is one the packs' files name, left as it was when none does
        return failclosed.decision(ctx.root, event, error)
    if not found:
        return None
    facts = {"external": {"system": found["toolpack"], "env": "none", "verb": found["verb"], "target": event.tool_name, "mcp": True}}
    if found["verb"] == "read":
        return Decision(facts=facts)
    if found["verb"] == "destroy" or event.agent_type.strip():
        return Decision(permission="deny", reason=rules.say("gate.mcp.deny", tool=event.tool_name, toolpack=found["toolpack"], verb=rules.word(found["verb"])), facts=facts)
    return Decision(permission="ask", reason=rules.say("gate.mcp.ask", tool=event.tool_name, toolpack=found["toolpack"], verb=rules.word(found["verb"])), facts=facts)


def _item_scope(call: str, system: Dict[str, Any], verb: str, data: Optional[Dict[str, Any]]) -> Optional[Tuple[str, str]]:
    """A write that names one item of a tool (a work item, a ticket), when the system says how to find it (`item`, its first group) and which link type
    names it (`link`) (1.7.18). `call` is one command from its program on, and the pattern must match from its first word: the words after it are not read for an
    item (a title that spells another command names nothing; 1.7.21). Answers `(state, ref)`. "unlinked": the task does not name that item; "opened": it
    does and the person opened it (`task allow --links` lists the items named at that time; 1.7.21); "linked": it does, not opened (held as before); None: not
    such a write (a read, a new item, no `item` pattern)."""
    if verb != external.WRITE or not system.get("item") or not system.get("link"):
        return None
    patterns = system["item"] if isinstance(system["item"], list) else [system["item"]]
    ids: List[str] = []
    try:
        for index, pattern in enumerate(patterns):
            # the first pattern must match from the program's first word; the others (1.7.25: `--to <id>`) are looked for anywhere in the command, every place they match
            matches = [re.match(str(pattern), call, re.IGNORECASE)] if index == 0 else list(re.finditer(str(pattern), call, re.IGNORECASE))
            for found in matches:
                if found and found.groups():
                    ids.extend(group for group in found.groups() if group)
    except re.error:
        return None
    if not ids:
        return None
    from core import toolpacks

    refs_named = list(dict.fromkeys(toolpacks.normal_ref(f"{system['link']}:{item}") for item in ids))  # every item this command writes
    names = {toolpacks.normal_ref(str(item.get("ref"))) for item in ((data or {}).get("links") or []) if isinstance(item, dict)}
    for ref in refs_named:
        if ref not in names:
            return "unlinked", ref
    opened = (data or {}).get("allow_links")
    refs = {toolpacks.normal_ref(str(item)) for item in ((opened or {}).get("refs") or [])} if isinstance(opened, dict) else set()
    shut = [ref for ref in refs_named if ref not in refs]
    return ("linked", shut[0]) if shut else ("opened", refs_named[0])


def _conn_opened(data: Dict[str, Any], name: str, env: str = "") -> bool:
    """The person opened this connection for the task (`task allow --conn <name> --on`, or the button on a held card, 1.7.38: `allow_conn` in task.json, written by tasklife.set_allow).
    A gate module reads the task's data only. The old `allow_env` (environments, before 1.7.38) is not read: nothing is opened by it."""
    found = data.get("allow_conn") if isinstance(data.get("allow_conn"), dict) else {}
    held = found.get(str(name))
    if held is None:
        return False
    kept = str((held or {}).get("env") or "").lower() if isinstance(held, dict) else ""
    return not kept or kept == str(env).lower()  # a system of several environments opened from a card is open there only; a connection has one environment


def _test_granted(data: Dict[str, Any], env: str) -> bool:
    """A test task has no plan: the person's grant of an environment to the agent (`task test runner --agent`, 1.7.2) is what lets a `task`-level call of that environment through."""
    found = data.get("test_runner") if isinstance(data.get("test_runner"), dict) else {}
    return data.get("kind") == "test" and found.get(str(env).upper()) == "agent"


def _open_task(ctx: Context) -> Optional[Dict[str, Any]]:
    task = ctx.state.get("active_task")
    data = tasks.read(ctx.root, task) if task else None
    return dict(data, task=task) if data and data.get("status") == "open" else None


def external_facts(judged: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """What the log keeps of an outside call: the action and what the policy decided. Never what it returned."""
    if not judged:
        return {}
    found = {**judged["action"].facts(), "decision": judged["decision"]}
    if judged["approved"]:
        found["approved"] = True  # an outbox call the person approved: it went through once
    if judged.get("opened"):
        found["opened"] = True  # the person opened this environment for the task: it went through on that
    return {"external": found}


UNSEEN_KEYS = {"file": "gate.external.unreadable_file", "encoded": "gate.external.encoded", "prefix": "gate.external.unseen_prefix"}


def _unsure(item: Dict[str, Any]) -> bool:
    return bool(item.get("unsure") or (item["action"].unseen and item.get("refused") != "prefix"))


def _unseen_reason(judged: Dict[str, Any], command: str, card: bool = False) -> str:
    """The words for the part of the line the gate is not sure of: why it is refused, or (`card`) why the person decides."""
    parts = [item["action"] for item in judged.get("all") or [judged] if item["action"].unseen or (not item["passes"] and _unsure(item))]
    parts.sort(key=lambda one: one.zone not in ("blocked", "unpinned"))  # a part with words on what to do instead speaks first
    action = parts[0] if parts else judged["action"]
    if action.zone == "blocked":
        return action.reason if card and action.reason else rules.external_blocked(action, command)
    if action.zone == "unpinned":
        why = rules.say(f"gate.external.unpinned.why.{action.why}", value=action.target, option=action.option)
        return rules.say("gate.external.unsure_unpinned", program=action.call.split(" ", 1)[0], why=why) if card else rules.external_unpinned(action, command)
    named = action.target if action.unseen else ""
    key = UNSEEN_KEYS.get(action.why) or ("gate.external.unreadable" if named else "gate.external.unseen")
    return rules.say(key, call=command, program=named, path=named, name=named)


def _seen(command: str, judged: Optional[Dict[str, Any]]) -> str:
    """The line and the scripts the gate read for it (`Action.seen`): where a PROD or QAT server counts as named."""
    return "\n".join([command] + [item["action"].seen for item in (judged or {}).get("all") or ([judged] if judged else []) if getattr(item["action"], "seen", "")])


def _names_locked(root: Path, command: str) -> bool:
    """(1.9.48, A10) The line names a connection of PROD or QAT (its name or a server field, `checker.reached`): there only a read passes, and what the gate is not sure of is
    refused when the checker cannot read it. A registry that cannot be read names none: the other floors still stand."""
    from . import checker

    return any(env in ("PROD", "QAT") for _name, env in checker.reached(root, command))


def unseen_way(event: HookEvent, judged: Optional[Dict[str, Any]], root: Optional[Path] = None) -> str:
    """(A10) What a line with parts the gate is not sure of gets (`_unsure`: a program it cannot read or judge, a connection it cannot tell, a statement on no list, input it
    cannot see): "" (none such, a part refused for sure, or a subagent's call), "checker" (every part the gate stops is one it is not sure of: the checker reads them, in every
    environment), "card" (another part is held for sure: the person reads the whole line). With no checker, `check_external` makes the first two a card, or a refusal on PROD."""
    if not judged or judged["passes"] or event.agent_type.strip():
        return ""
    stopped = [item for item in judged.get("all") or [judged] if not item["passes"]]
    unsure = [item for item in stopped if _unsure(item)]
    if not unsure or any(item["decision"] == external.DENY for item in stopped if not _unsure(item)):
        return ""
    return "card" if len(unsure) < len(stopped) else "checker"


def unseen_through(ctx: Context, event: HookEvent, judged: Dict[str, Any], code: str = "") -> None:
    """(1.9.48) A line with an unseen part goes through (the checker read it, or the person approved it): each part that is a pack's call is noted for the task and leaves its pass, as a call
    the gate let through does. A part that waited for the person is noted as approved."""
    data = _open_task(ctx)
    for item in judged.get("all") or [judged]:
        action = item["action"]
        if action.unseen or not action.system:
            continue
        if not item["passes"]:
            item["how"], item["code"] = "approved", code
        if data:
            calls.note(ctx.root, data["task"], event.command, action.system, action.env, action.verb, item.get("how", ""), item.get("code", ""), floor=not action.named)
    _leave_passes(ctx, judged, data)


def check_external(event: HookEvent, ctx: Context, judged: Optional[Dict[str, Any]], policy: dict) -> Optional[Decision]:
    if not judged or judged["passes"]:
        return None
    if judged.get("to_checker"):  # (1.9.48) only unseen parts stop the line and the checker can read it: `_handle_call` asks it
        return None
    action, decision = judged["action"], judged["decision"]
    command = event.command.replace("\r\n", "\n").strip()  # as it was written, with its line breaks (1.9.2, F1): the agent is told to run exactly this again, and `S='...'` then `$S ...` on the next line is not `S='...' $S ...` on one (the approval compares the collapsed text; what runs is what was approved only when it is sent as it was)
    data = _open_task(ctx)
    facts = {"kind": "external", **external_facts(judged)}
    if judged.get("subagent"):  # no code, no draft: the person is not asked for a subagent's write
        return Decision(permission="deny", reason=rules.external_subagent(action, command, event.agent_type.strip()), facts=dict(facts, kind="external-subagent"))
    if decision in (external.OUTBOX, external.HUMAN) and data and tasks.autorun_live(data):
        return Decision(permission="deny", reason=rules.external_autorun(action, command), facts=facts)  # nobody is there to approve
    if decision == external.OUTBOX or (decision == external.HUMAN and not judged.get("unseen")):  # 1.9.4 (step 4): a call the rules give to a person (an exec) is the same card as a write: no `task handoff run`, the agent waits on the handle
        refused = unattended_no_card(ctx, messages.text("unattended.why.write", system=action.system))
        if refused is not None:
            refused.facts.update(external_facts(judged))
            return refused
        minutes = approvals.minutes(policy)
        changed = _changed_files(ctx, event, minutes)  # the person approved the command with the files it names as they were then (1.7.38, C12 TB-05)
        used = approvals.consume(ctx.root, event.session_id, event.command, minutes, file=approvals.ACTIONS)
        if used and not changed:
            judged["approved"], judged["how"], judged["code"] = True, "approved", str(used.get("code", ""))
            outbox.mark(ctx.root, outbox.draft_of(used), "sent")
            for one in used.get("over") or []:
                outbox.mark(ctx.root, outbox.draft_of(one), "over")
            return None  # the person read this command and approved it: it runs once
        task = data["task"] if data else None
        offers = (judged.get("offers") or []) if task else []  # an opening is for a task: with no task open, the card offers none
        holds = judged.get("holds") or []
        cwd = event.cwd or ""
        try:
            code = outbox.merge_into_waiting(ctx.root, task or "", event.session_id, event.command, action, minutes, offers, cwd, holds, event.call_id) or approvals.request(ctx.root, event.surface, event.session_id, event.command, minutes, file=approvals.ACTIONS, extra=outbox.entry_extra(action, task, offers, cwd, holds), call_id=event.call_id)
        except approvals.TooManyWaiting as full:  # 1.7.38, C13 M1: no older card is dropped to make room; this call is not held, and the agent is told why
            return Decision(permission="deny", reason=rules.too_many_waiting(str(full)), facts=dict(facts, kind="external-too-many"))
        handle = approvals.ref_of(ctx.root, code, file=approvals.ACTIONS)  # 1.9.2 (U12): the agent is told the handle; the code the person types stays in the entry
        draft = outbox.write_draft(ctx.root, task, handle, action, command, event.session_id, minutes) if task else ""
        return Decision(permission="deny", reason=rules.external_outbox(action, command, handle, minutes, draft, offers, changed), facts=dict(facts, kind="external-outbox", **({"changed": changed} if changed else {})))
    if judged.get("refused") == "unpinned":
        return Decision(permission="deny", reason=rules.external_unpinned(action, command), facts=dict(facts, kind="external-unpinned"))
    if judged.get("refused") == "blocked":
        return Decision(permission="deny", reason=rules.external_blocked(action, command), facts=dict(facts, kind="external-blocked"))
    if judged.get("unseen"):
        if unseen_way(event, judged, ctx.root) and data and not _names_locked(ctx.root, _seen(event.command, judged)):  # (A10) no checker: what the gate is not sure of is a card (the whole line), refused on PROD and QAT
            carded = check_terminal_ask(event, ctx, policy, _unseen_reason(judged, command, card=True))
            if carded.permission and action.zone == "unpinned":  # the agent can put this right itself, with no click of the person
                carded.reason += messages.gap() + rules.say("gate.external.unsure_unpinned.way", words=action.via or "<words>")
            if carded.facts.get("kind") == "terminal-approved":
                judged["through"] = str(carded.facts.get("git_handle") or "")
            return carded
        return Decision(permission="deny", reason=_unseen_reason(judged, command), facts=dict(facts, kind="external-unseen"))
    if judged.get("missing"):
        near = rules.say("gate.external.input_near", name=action.note) if action.note else ""
        return Decision(permission="deny", reason=rules.say("gate.external.input_missing", file=action.file, near=near, call=command), facts=dict(facts, kind="external-missing"))
    if judged.get("unknown"):
        program = (action.call.split(" ", 1)[0] if action.call else "") or action.system
        return Decision(permission="deny", reason=rules.say("gate.external.unknown_command", program=program, word=judged["unknown"], call=command), facts=dict(facts, kind="external-unknown"))
    if judged.get("unlinked"):
        return Decision(permission="deny", reason=rules.say("gate.external.unlinked", system=action.system, ref=judged["unlinked"], call=command, step=_link_step(ctx, judged["unlinked"], data)), facts=dict(facts, kind="external-unlinked"))
    reason = {external.DENY: rules.external_refused if action.zone == "refuse" else rules.external_denied_file if action.file_why == "destroy" else rules.external_denied, external.TASK: rules.external_task}.get(decision, rules.external_denied)(action, command)
    if decision == external.DENY and not action.zone and not action.file_why:  # 1.7.38 (D1-7): a system may say what to do instead of the refused call (`hint`)
        hint = judged.get("hint") or ((ctx.policy("tools").get("systems") or {}).get(action.system) or {}).get("hint")
        if hint:
            reason = rules.external_denied(action, command, hint)
    return Decision(permission="deny", reason=reason, facts=facts)


def _changed_files(ctx: Context, event: HookEvent, minutes: int) -> List[str]:
    """The files this command names, inside its task, that are not as they were when the person approved it: changed, gone, or new (`core.pinfiles`). Empty when no approval is waiting for the command,
    when it was approved with no files kept (before 1.7.38), or when all are the same. Never raises. A read of the files that fails (1.7.38, C13 F2) says they changed: the approval is for the files as the person saw them,
    and a gate that cannot tell does not let the call through on it; the card is asked again."""
    try:
        text = approvals.exact(event.command)  # the entry holds the command as it was held, line breaks kept (1.9.2, F1b): the collapsed text would find none, and the file check would be skipped
        entry = next((item for item in approvals.approved(ctx.root, event.session_id, minutes, file=approvals.ACTIONS) if item.get("command") == text), None)
        if entry is None or entry.get("files") is None:
            return []
    except Exception:  # noqa: BLE001 - nothing approved can be found: there is nothing to compare, and the approval is not used either
        return []
    try:
        return pinfiles.changed(entry["files"], pinfiles.pins(event.command, ctx.root, str(entry.get("task") or ""), event.cwd or str(entry.get("cwd") or "")))
    except Exception:  # noqa: BLE001 - see above
        return ["?"]


def settle_opened(ctx: Context, command: str) -> None:
    """The agent runs again a command whose connection the person opened from its card (1.7.38): the green card of the page has done its work. Never in the way of the call."""
    try:
        data = _open_task(ctx)
        if data:
            outbox.settle_opened(ctx.root, data["task"], command)
    except Exception:  # noqa: BLE001 - a card that stays a little longer is no harm
        pass


def _link_step(ctx: Context, ref: str, data: Optional[Dict[str, Any]]) -> str:
    """What to do to write an item the task does not name (1.7.21): no task open yet: open a Q&A one first; several open: name the task."""
    if not data:
        return rules.say("gate.external.unlinked.none", ref=ref)
    many = len(tasks.folders(ctx.root)) > 1 and sum(1 for name in tasks.folders(ctx.root) if (tasks.read(ctx.root, name) or {}).get("status") == "open") > 1
    return rules.say("gate.external.unlinked.some", ref=ref, task=str(data["task"]).replace("\\", "/").rsplit("/", 1)[-1]) if many else rules.say("gate.external.unlinked.one", ref=ref)


def approved_context(event: HookEvent, ctx: Context) -> Optional[Decision]:
    """At a prompt: the outside calls the person approved for this session and that are not used yet, so the agent runs them."""
    try:
        waiting = approvals.approved(ctx.root, event.session_id, approvals.minutes(ctx.policy(POLICY_NAME)), file=approvals.ACTIONS)
    except Exception:  # noqa: BLE001 - a reminder must not get in the way
        return None
    if not waiting:
        return None
    return Decision(context=rules.external_approved([item["command"] for item in waiting]))


def named_line(ctx: Context, one: Dict[str, str]) -> str:
    """One connection a prompt names (1.7.20): its fields and the tool pack's skills and program. With no tool pack skill to point at, the call line is all there is."""
    try:
        info = connections.brief(ctx.root, one["alias"])
    except Exception:  # noqa: BLE001 - a line must not be lost for one broken type
        info = {"alias": one["alias"], "env": one["env"], "fields": {}, "skills": [], "program": "", "toolpack": "", "label": "", "call": one["call"]}
    info.setdefault("missing", [])
    info.setdefault("signin", False)
    info.setdefault("about", "")
    env = "" if info["env"] in ("", "none") else f" ({info['env'].upper()})"
    fields = "; ".join(f"{key}: {value}" for key, value in info["fields"].items())
    how = one["call"] or info["call"]  # 1.7.38 (C13 FR 9): how to call it comes first; the fields are facts about it, written so that they are not taken for options (`url=` was written as `--url`)
    head = f"- {info['alias']}{env}" + (f": {info['label']}" if info["label"] else "") + (rules.say("connections.named.call", call=how) if how else "") + (rules.say("connections.named.fields", fields=fields) if fields else "") + (rules.say("connections.named.about", about=info["about"]) if info.get("about") else "")
    wrap = rules.say("connections.named.wrap", alias=info["alias"]) if one["call"].startswith(f"harness as {info['alias']} --") else ""
    lacks = "".join(messages.gap() + rules.say("connections.named.missing", program=program) for program in info["missing"])  # 1.7.37: a program the pack needs is not on this computer
    lacks += messages.gap() + rules.say("connections.named.signin", alias=info["alias"]) if info["signin"] else ""
    lacks += open_text(ctx, info["alias"], info["env"])
    lacks += long_jobs_text(ctx, info["alias"])
    if info["skills"]:
        return head + rules.say("connections.named.pack", toolpack=info["toolpack"], skills=", ".join(info["skills"]), program=info["program"] or "-") + wrap + lacks
    return head + rules.say("connections.named.noskill") + wrap + lacks


def long_jobs_text(ctx: Context, alias: str) -> str:
    """The long jobs the harness remembers for this connection (core.longjobs), after its details. Nothing when there are none."""
    line = longjobs.connection_line(ctx.root, alias)
    return messages.gap() + line if line else ""


def long_job_prompt(event: HookEvent, ctx: Context) -> Optional[Decision]:
    """At a prompt: a job of the file named in it, once for each job in a chat. Reads the file only in a chat that has named or reached a connection (`named_servers` runs first and marks it)."""
    state = ctx.module_state(NAME)
    if not state.get("told"):
        return None
    line = longjobs.names_in(ctx.root, state.setdefault("jobs", {}), event.words or event.prompt)
    return Decision(context=line) if line else None


def open_text(ctx: Context, alias: str, env: str) -> str:
    """Layer 2 (1.7.38): whether the person opened this connection for the task in hand, in a few words. Nothing when it is not open (a held call says what to do)."""
    try:
        data = _open_task(ctx)
        if not data:
            return ""
        if _conn_opened(data, alias, env):
            return rules.say("connections.named.opened")
        system = (ctx.policy("tools").get("systems") or {}).get(alias) or {}
        if data.get("allow_links") and system.get("item") and systems_mod.open_scope(system, env) in (systems_mod.ITEMS, systems_mod.ALL):
            return rules.say("connections.named.items")
    except Exception:  # noqa: BLE001 - a line of help must not be lost for this
        pass
    return ""


def named_servers(event: HookEvent, ctx: Context) -> Optional[Decision]:
    """At a prompt that names a server by its alias: a command that reaches it, so the agent does not search for its host and port. Only those named."""
    text = event.words or event.prompt
    if not text:
        return None
    try:
        drives = set(netdrives.saved(ctx.root))
        found = [one for one in connections.calls(ctx.root, every=True) if one["alias"] not in drives and re.search(rf"(?<![A-Za-z0-9_-]){re.escape(one['alias'])}(?![A-Za-z0-9_-])", text, re.IGNORECASE)]
    except Exception:  # noqa: BLE001 - a reminder must not get in the way
        return None
    told = ctx.module_state(NAME).setdefault("told", [])
    drive_text = drivegate.told(ctx.root, text, told, prompt=True)  # a network drive the prompt names by its letter, server, folder or name
    if not found:
        return Decision(context=drive_text) if drive_text else None
    told.extend(one["alias"] for one in found if one["alias"] not in told)  # the details are given: the first call to it needs not give them again
    return Decision(context=rules.say("connections.named.context", lines="\n".join(named_line(ctx, one) for one in found)) + (("\n" + drive_text) if drive_text else ""))


def first_reach(event: HookEvent, ctx: Context) -> Optional[Decision]:
    """Layer 2 (1.7.38): the first time a command of the agent that reached a connection has run in a chat (read after it ran, whether it worked or not), the connection's details once: fields, the
    tool pack's skill and program, whether the sign-in is saved, and whether the person opened it for this task. A connection a prompt named has had them already. A call that was held did not
    run: the card and the hold message speak then, and the details come with the next call that does. Also (2.0, core.longjobs) after a command that reached a connection: a long job it names, and the
    third run of the same read, each once. Never in the way of anything."""
    try:
        drive_text = drivegate.told(ctx.root, event.command or "", ctx.module_state(NAME).setdefault("told", []))  # a network drive the command reached, once
    except Exception:  # noqa: BLE001
        drive_text = ""
    found = _first_reach(event, ctx)
    if drive_text:
        return merge([found, Decision(context=drive_text)])
    return found


def _first_reach(event: HookEvent, ctx: Context) -> Optional[Decision]:
    try:
        listed = ctx.policy("tools").get("systems") or {}
        if not listed or external.validate(listed):
            return None
        known = connections.listed(ctx.root)
        judged = external.classify(event.command, listed)
        names = list(dict.fromkeys(action.system for action, _decision in judged if action.system in known))
        if not names:
            return None
        state = ctx.module_state(NAME)
        told = state.setdefault("told", [])
        fresh = [name for name in names if name not in told]
        first: Optional[Decision] = None
        if fresh:
            calls_of = {one["alias"]: one for one in connections.calls(ctx.root, every=True)}
            told.extend(fresh)
            lines = [named_line(ctx, calls_of.get(name) or {"alias": name, "env": str(known[name].get("env") or ""), "call": ""}) for name in fresh]
            first = Decision(context=rules.say("connections.first.context", names=", ".join(fresh), lines="\n".join(lines)))
        jobs = state.setdefault("jobs", {})
        hints = [longjobs.names_in(ctx.root, jobs, event.command, names)]
        if all(action.verb == external.READ for action, _decision in judged):
            hints.append(longjobs.repeated(jobs, event.command))
        hint = "\n".join(line for line in hints if line)
        both = merge([first, Decision(context=hint) if hint else None])
        return None if both.is_empty() else both
    except Exception:  # noqa: BLE001 - details are help; nothing is stopped for them
        return None


USER_TEXT_TOOLS = ("ask_user", "askuserquestion")  # tools whose input is text shown to the person: a question, with its choices. They call no address


def asks_hook_service(ctx: Context, text: str) -> int:
    """The port, when `text` sends a request to the hook service of this copy (1.8.58): it judges the agent's calls for the gate, so a request from the agent could ask for a judgement or leave a record the
    agent wrote. The same net as `asks_board`: the key in `hookserve.json` is the other half (`check_secrets`)."""
    port = hook_serve_port(ctx.root)
    if port and re.search(rf"(?:127\.0\.0\.1|localhost|\[?::1\]?|0\.0\.0\.0)\W{{0,4}}\s*[:,]\s*{port}\b", text, re.IGNORECASE):  # `host:port`, and `('localhost', port)` of a socket call
        return port
    return 0


def asks_board(ctx: Context, text: str) -> int:
    """The port, when `text` sends a request to the board server that runs from this copy: its buttons are the person's."""
    port = board_serve_port(ctx.root)
    if not port:
        return 0
    host = r"(?:127(?:\.\d{1,3}){1,3}|localhost\.?|0\.0\.0\.0|0|\[(?:::1?|(?:0{1,4}:){7}0{0,3}1|::ffff:127(?:\.\d{1,3}){3})\]|2130706433|0x7f[0-9a-f]{6}|0?17700000001)"  # the spellings of this computer (1.9.4 review, 9)
    lead = r"(?<![\w.\[:-])"
    if re.search(rf"{lead}{host}(?:\s*:\s*|[\"']?\s*,\s*){port}\b", text, re.IGNORECASE):  # `host:port`, and a tuple `('localhost', 8765)`
        return port
    if re.search(rf"\b(?:nc|ncat|netcat|telnet|socat)(?:\.exe)?\b[^;&|\n]*?{lead}{host}\s+{port}\b", text, re.IGNORECASE):  # `nc localhost 8765`
        return port
    return 0


def load_targets(ctx: Context) -> Optional[targets.Targets]:
    """The target repositories. A target policy that cannot be read gives None (`read_targets` says why): the `.git` floor still holds, a write that may reach a target is refused (`targetfault`, 1.7.38 F2b), and doctor reports it."""
    return read_targets(ctx)[0]


def read_targets(ctx: Context) -> Tuple[Optional[targets.Targets], Optional[BaseException]]:
    """`(targets, None)`, or `(None, the error)` when the target policy cannot be read or is not valid: the gate does not know where the target repositories are then."""
    try:
        return targets.load(ctx.root), None
    except Exception as error:  # noqa: BLE001 - the gate must not fail on a bad target.json; it refuses what may write into a target instead (targetfault)
        return None, error


def watch_reach(event: HookEvent, ctx: Context) -> None:
    """Can the agent reach each environment from VS Code (core.reach, 1.7.9)? The hook runs in VS Code's identity: at the start of a chat it starts the
    pack's probes in a process of their own (the chat does not wait); after a call of a listed system it reads what the terminal printed. Never stops anything."""
    try:
        listed = ctx.policy("tools").get("systems") or {}
        if not listed or external.validate(listed):
            return
        if event.event == "SessionStart":
            reach.start(ctx.root, listed)
            return
        answer = event.tool_response or str((event.raw or {}).get("tool_response") or "")
        for action, _decision in external.classify(event.command, listed):
            reach.note_call(ctx.root, action.system, listed[action.system], action.env, answer, event.event == "PostToolUseFailure")
    except Exception:  # noqa: BLE001 - a look at the way in must not hurt the chat
        return


SECRET_FILE = re.compile(r"\.harness[\\/]+\.env(?![\w.-])", re.IGNORECASE)
MAX_COMMAND = 32000  # (hook speed round 3, red team N1) the longest terminal command the gate reads: the limit `harness as <alias> -- ...` tells of (`netonly.run`, 1.8.51: a longer line does not fit a variable of the environment). The rules over a line take time in proportion to its length (the quadratic ones were made linear: `terminal._SPLIT`, `policy.COMMAND_START`, `core/redact.py`), so a longer one cannot be judged in the time the host waits for a hook, and it is refused


def unreadable_command(command: str) -> bool:
    """A command the gate does not read: longer than `MAX_COMMAND`. It is refused, not passed: a gate that cannot judge in time lets a call run (a host runs a call whose hook is too slow)."""
    return len(command) > MAX_COMMAND


DUMP_ALL = re.compile(r"(?:^|[;&|(]\s*)(?:env|printenv|set|export\s+-p|Get-ChildItem\s+env:|gci\s+env:|dir\s+env:|ls\s+env:)\s*(?:$|[;&|)>])", re.IGNORECASE)


def dumps_environment(command: str, root: Path) -> bool:
    """Does the line run `env`, `printenv`, `set`... for the whole environment, itself or in a string it gives a shell (`bash -c 'env'`)? A word of a search pattern (`grep -E '(server|env)'`) and the text of a
    here-document that is only data (`| server | env |` in a TASK.md) are no command; whatever is not surely one of the two is read as one."""
    shown = listrules._without_data(command)  # noqa: SLF001
    texts = [text for line in [shown] + shellwords.dialects(shown) for text in [line] + external.nested(line)]
    found = [text for text in texts if DUMP_ALL.search(text)]
    if not found:
        return False
    from . import plainread  # loaded here: few lines get this far (test_cli_imports)

    return any(DUMP_ALL.search(plainread.without_patterns(text, root)) for text in found)


def secret_names(ctx: Context) -> list:
    """The variables that carry an identity (the kinds' `auth.env`, and the harness's own keys): no kind is known by name here."""
    names = {connections.PREFIX}
    for kind in connections.types(ctx.root, guard=True).values():  # also the kinds of an off pack a connection uses (1.7.38)
        for auth in (kind.get("auth") or {}).values():
            names.update(str(name) for name in ((auth or {}).get("env") or {}))
    return sorted(names)


def check_secrets(event: HookEvent, ctx: Context) -> Optional[Decision]:
    """The person's identities stay out of the agent's hands (1.7.10): no read of `.harness/.env`, no print of a variable that carries one, no dump of
    the whole environment. A net, not a wall: the person's account is the real limit (docs/03-configure.md)."""
    secret = (ctx.root / connections.ENV_FILE).resolve()
    for path in event.paths or []:
        try:
            target = (ctx.root / path).resolve() if not path.startswith(("/", "\\")) and ":" not in path[:3] else type(ctx.root)(path).resolve()
        except (OSError, ValueError):
            target = None
        if target is not None and target == secret:
            return Decision(permission="deny", reason=rules.say("gate.connections.secret"), facts={"kind": "secret"})
        if target is not None and target == hook_serve_file(ctx.root).resolve():
            return Decision(permission="deny", reason=rules.say("gate.hookserve.secret"), facts={"kind": "secret"})
        kind = guarded(event, keyguard.path_kind(ctx.root, path))  # (1.8.58, red team F2) the same file in another case, another spelling or through a link, a Windows short name
        if kind:
            return secret_refusal(kind)
    if event.tool_kind != "terminal":  # 1.9.4 (LISTS A1-A3): an editor tool that reaches a file of the sensitive-file list is refused with the way to ask: the same read in the terminal waits for the person on a card
        for path in event.paths or []:
            why = listrules.sensitive(str(path))
            if why:
                return Decision(permission="deny", reason=rules.say("gate.list.sensitive.tool", why=why, path=str(path)), facts={"kind": "sensitive"})
    if event.tool_kind != "terminal":  # (hook speed round 3, F2) a `file://` address in any tool's arguments (a `url`, a `uri`, a path written as an address) of one of the files
        kind = guarded(event, keyguard.url_kind(ctx.root, tool_arguments(event)))
        if kind:
            return secret_refusal(kind)
    if event.tool_kind == "search":  # (1.8.58) a search that aims at the files, a folder that holds them or a glob that reaches them
        kind = guarded(event, keyguard.search_kind(ctx.root, event.tool_name, tool_arguments(event)))
        if kind:
            return secret_refusal(kind)
    if event.tool_kind == "terminal" and event.command:
        for text in [event.command] + shellwords.dialects(event.command):  # 1.7.38 (C13 FR3): a PowerShell escape (`` cat .harness/.e`nv ``) hides the name from the text, and so does a backslash at the end of a line: the line is read with each taken away too
            named = {name for name in secret_names(ctx) if re.search(r"(?<![\w])" + re.escape(name), text)}
            if SECRET_FILE.search(text) or (named and not named <= owned_names(event, ctx)):
                return Decision(permission="deny", reason=rules.say("gate.connections.secret"), facts={"kind": "secret"})
        if dumps_environment(event.command, ctx.root):
            return Decision(permission="deny", reason=rules.say("gate.connections.secret"), facts={"kind": "secret"})
        kind = keyguard.command_kind(event.command)  # (1.8.58) `.harness/runtime` named and read, with a wildcard or a program that reads, in any case and quoting
        if kind == "approvals":  # 1.9.2 (U12): a command that writes a record (`rm`, `echo x >`) is refused by the guardrail with its words about writes (as before); one that may read it, with these
            why = terminal.guardrail_write(event.command, Compiled(builtin.policy(), root=ctx.root, admin=ctx.admin))
            if why:
                return Decision(permission="deny", reason=rules.admin_locked_terminal(why) if ctx.admin else rules.guardrail_terminal(why))
        if kind:
            return secret_refusal(kind)
    return None


CHAT_LOCK = re.compile(r"autoapprove|chat/configchanged", re.IGNORECASE)  # (hook extension, stage 2) the words that switch a chat to Allow all: the setting `chat.tools.global.autoApprove` / `chat.tools.autoApprove`, the `autoApprove` of a chat's config, the `chat/configChanged` event that carries it
READERS = frozenset({"grep", "egrep", "fgrep", "rg", "ag", "cat", "head", "tail", "less", "more", "wc", "ls", "diff", "cmp", "git", "type", "findstr", "select-string", "get-content", "sls"})  # commands that only read a file: naming the words to them changes nothing
QUIET_REDIRECT = re.compile(r"\d?>&\d|\d?>>?\s*(?:/dev/null|nul)\b", re.IGNORECASE)


def check_chat_lock(event: HookEvent, ctx: Context) -> Optional[Decision]:
    """(hook extension, stage 2) An agent may not switch a board chat to Allow all: a terminal command or a file write whose text holds one of the words is refused. A read (`grep autoApprove file`) passes. In the person's admin session the check is off:
    the engine's own files hold these words."""
    if ctx.admin:
        return None
    if event.tool_kind in WRITE_KINDS:
        text = json.dumps(tool_arguments(event) or event.raw, ensure_ascii=False, default=str)
        return Decision(permission="deny", reason=rules.say("gate.chatlock.refused"), facts={"kind": "chat-lock"}) if CHAT_LOCK.search(text) else None
    if event.tool_kind != "terminal" or not event.command or not CHAT_LOCK.search(event.command):
        return None
    for tokens in gitcmd.split_segments(event.command):
        if not any(CHAT_LOCK.search(token) for token in tokens):
            continue
        words = [token for token in tokens if not re.match(r"[A-Za-z_]\w*=", token)]
        program = shellwords.name(words[0]).lower() if words else ""
        if program not in READERS or any(">" in QUIET_REDIRECT.sub("", token) for token in tokens):
            return Decision(permission="deny", reason=rules.say("gate.chatlock.refused"), facts={"kind": "chat-lock"})
    return None


def guarded(event: HookEvent, kind: str) -> str:
    """The kind of secret file a call reaches, as `check_secrets` refuses it. A write tool that reaches the approval records (1.9.2, U12) is not refused here: the runtime folder is a guardrail path, and its refusal says that the folder
    is closed to writes (in an admin session too); these words are about reading."""
    return "" if kind == "approvals" and event.tool_kind in WRITE_KINDS else kind


SECRET_MESSAGES = {"env": "gate.connections.secret", "approvals": "gate.approvals.secret"}  # 1.9.2 (U12): the board's approval records have their own words; the key of the hook service is the rest


def secret_refusal(kind: str) -> Decision:
    return Decision(permission="deny", reason=rules.say(SECRET_MESSAGES.get(kind, "gate.hookserve.secret")), facts={"kind": "secret"})


def tool_arguments(event: HookEvent) -> Dict[str, Any]:
    """What the tool was given, as the adapter reads it (`tool_input`, or `toolArgs` as text)."""
    given = (event.raw or {}).get("tool_input", (event.raw or {}).get("toolArgs"))
    if isinstance(given, str):
        try:
            given = json.loads(given)
        except ValueError:
            return {}
    return given if isinstance(given, dict) else {}


def owned_names(event: HookEvent, ctx: Context) -> set:
    """The secret variables a command may name: those of the kinds of the servers it calls, and only when every call in it is one of those servers
    (curl needs `$TOKEN` on its own command line; `echo $TOKEN` or a call elsewhere does not get it)."""
    try:
        listed = ctx.policy("tools").get("systems") or {}
        found = external.classify(event.command, listed)
        known, servers_of = connections.types(ctx.root, guard=True), connections.listed(ctx.root)
        if not found or any(action.system not in servers_of for action, _decision in found):
            return set()
        if len(gitcmd.split_segments(event.command)) != len(found):  # another command beside the calls (an `echo`, a pipe to elsewhere): nothing named
            return set()
        names: set = set()
        for action, _decision in found:
            kind = known.get(str(servers_of[action.system].get("type"))) or {}
            for auth in (kind.get("auth") or {}).values():
                names.update(str(name) for name in ((auth or {}).get("env") or {}))
        return names
    except Exception:  # noqa: BLE001 - when in doubt, nothing is allowed
        return set()


def check_wrapped(event: HookEvent, ctx: Context, judged: Optional[Dict[str, Any]]) -> Optional[Decision]:
    """A server whose identity the agent host does not hold is reached through `harness as <alias> --` (1.7.10): a call without it, or with another alias, is refused with the line to run."""
    if not judged or judged["action"].zone in ("unpinned", "blocked"):
        return None
    alias = judged["action"].system
    wrapped = set(connections.state(ctx.root).get("wrap") or [])
    given = next((found for found in (external.as_run(tokens) for tokens in gitcmd.split_segments(event.command)) if found), None)
    if given and given[0] != alias and alias not in connections.listed(ctx.root):  # 1.7.38 (C13 F2, U1): a system of a tool pack (`ado-web`) is no connection: the text names the connections that own it, never the system
        owners = connections.serving(ctx.root, (ctx.policy("tools").get("systems") or {}).get(alias) or {})
        if given[0] in owners:
            return Decision(permission="deny", reason=rules.say("gate.connections.wrap.web", given=given[0]), facts={"kind": "wrap"})
        if owners:
            return Decision(permission="deny", reason=rules.say("gate.connections.wrap.other", given=given[0], alias=" or ".join(owners)), facts={"kind": "wrap"})
        return Decision(permission="deny", reason=rules.say("gate.connections.wrap.none", given=given[0]), facts={"kind": "wrap"})
    if given and given[0] != alias:
        return Decision(permission="deny", reason=rules.say("gate.connections.wrap.other", given=given[0], alias=alias), facts={"kind": "wrap"})
    if alias in wrapped and not given:
        return Decision(permission="deny", reason=rules.say("gate.connections.wrap", alias=alias, call=f"harness as {alias} -- {gitcmd.collapse(event.command)}"), facts={"kind": "wrap"})
    return None


def wrapped_context(ctx: Context) -> Optional[Decision]:
    """At the start of a chat: one line with the kinds of connection and how many of each (1.7.38; before it listed every name), all of them (C12 FB-3), and which go through `harness as`
    (H6: the agent host holds every saved identity it can; a second Windows account goes through the prefix).
    The connection a task needs is found with `harness connections find` (layer 1); its details come when a prompt names it (`named_servers`) or at the first call that reaches it (`first_reach`).
    A session already marked as unattended is not told to ask: the sentence of `connections find` for a run stands where that one does."""
    try:
        found = connections.calls(ctx.root, every=True)
    except Exception:  # noqa: BLE001 - a server list that cannot be read must not stop the chat
        found = []
    wrapped = connections.state(ctx.root).get("wrap") or []
    parts = [rules.say("connections.kinds.context", kinds=connections.kind_counts(ctx.root, [one["alias"] for one in found]))] if found else []  # layer 0 (1.7.38): kinds and counts, not names
    if parts and unattended.state(ctx.root, str(ctx.state.get("parent_session_id") or ctx.state.get("session_id") or "")):
        parts = [parts[0].replace(rules.say("connections.kinds.ask"), "").rstrip() + messages.gap() + rules.say("connections.find.alone")]
    if wrapped:
        parts.append(rules.say("connections.wrap.context", aliases=", ".join(wrapped), first=wrapped[0]))
    return Decision(context="\n".join(parts)) if parts else None


UNATTENDED_KINDS = ("terminal", "read", "edit", "create", "search", "skill", "meta")  # meta: the host's own bookkeeping (task_complete, tool_search_tool), nothing leaves the computer
UNATTENDED_ENDED = {"deadline": "unattended.why.deadline", "refusals": "unattended.why.refusals", "broken": "unattended.why.broken", "no_task": "unattended.why.no_task", "stopped": "unattended.why.stopped", "restart": "unattended.why.restart"}
UNATTENDED_SUBAGENTS = ("task", "search_code_subagent")  # they start a session of their own too, under a name of another kind: a child that is not mapped to the mark would be judged as an ordinary chat
UNATTENDED_TOOLS = ("read_bash", "read_powershell", "read_agent", "list_bash", "stop_bash")  # no kind of their own: the output of a command the agent started, the answer of a subagent it called, its own commands listed or stopped. Not `write_bash`: what it types into a running program is read by nobody


def _of_the_run(hits: list) -> bool:
    """Is a file, at these places inside the task folder, one the run writes? Not the record of the task (`task.json`, `.task/`), and nothing under a `.harness`: `harness` would take an engine there."""
    named = [hit for hit in hits if hit != "."]
    return bool(named) and not any({".harness", ".task"} & set(hit.casefold().split("/")) or hit.casefold() == "task.json" for hit in named)


def _outside_task(event: HookEvent, ctx: Context, session: str) -> str:
    """Why this write does not pass with nobody at the screen, or "": every file it names lies inside the folder of the run's task, which this session holds (`task new` made it under the board's name).
    Each reading of a path (as written, through links) must be inside."""
    wanted = str((unattended.read(ctx.root, session) or {}).get("task") or "")
    held = str(ctx.state.get("active_task") or "").replace("\\", "/").rstrip("/")
    given = (event.raw or {}).get("tool_input", (event.raw or {}).get("toolArgs"))
    arguments = tool_arguments(event) or ({"input": given} if isinstance(given, str) else {})  # the patch of a GPT model comes as plain text
    targets = unattended.write_targets(event.tool_name, arguments, event.paths)
    if not wanted or held != f"{tasks.TASKS_DIR}/{wanted}" or tasks.read(ctx.root, held) is None or not targets:
        return messages.text("unattended.why.outside", path=", ".join(targets or event.paths)[:200] or event.tool_name)
    for raw in targets:
        readings = repo_paths.resolve(raw, ctx.root, event.cwd) if unattended.plain_target(raw) else []
        if not readings or not all(_of_the_run(repo_paths.inside(reading, ctx.root / held)) for reading in readings):
            return messages.text("unattended.why.outside", path=raw[:200])
    return ""


def _short_why(decided: Decision) -> str:
    """The reason of a rule, short: what it says of itself (`facts.why`), else the first sentence of its words."""
    why = str((decided.facts or {}).get("why") or "") or re.split(r"(?<=[.!?])\s|\n|(?<=。)", str(decided.reason or "").strip(), maxsplit=1)[0]
    return why[:200] or messages.text("unattended.why.approval")


def _more_than_a_read(event: HookEvent, ctx: Context, decided: Optional[Decision], judged: Optional[Dict[str, Any]]) -> str:
    """Why a terminal line the gate lets through does not pass in a run that only reads, or "": the gate reads every part of it itself (a plain read, a read of a system, a harness command), or the
    checker found that each part it was asked about reads. The checker lets a write of a local file through for a person at the screen; here it could take the run's own mark away."""
    from . import segments

    said = (decided.facts if decided else {}).get("checker")
    if isinstance(said, dict):
        kind = next((str(part.get("kind")) for part in said.get("segments") or [said] if part.get("kind") != "read"), "")
        return messages.text("unattended.why.changes", kind=kind) if kind else ""
    if _plain_read(event.command or "", ctx.root, event.cwd or ""):
        return ""
    power = power_shell(event)
    parts = segments.cut(event.command or "", event.cwd or str(ctx.root), power)
    return messages.text("unattended.why.unsure") if segments.asked(parts, (judged or {}).get("systems") or {}, ctx.root, power) else ""


def _unattended(event: HookEvent, ctx: Context, session: str, state: str) -> Decision:
    """A tool call with nobody at the screen. The gate and the checker of every session judge it (`_attended`: what is surely safe passes, what is surely dangerous is refused, the rest is asked of
    the checker); here is only what differs: nobody can approve, so what would wait for a person is refused, and the run only reads, so a command passes when it is known to read
    (`_more_than_a_read`) and a file is written only in the task's own folder. Every refusal is counted and worded for nobody at the screen. A run that has ended refuses everything."""
    ctx.unattended = True
    judged: Optional[Dict[str, Any]] = None
    try:
        if state != "on":
            record = unattended.read(ctx.root, session) or {}
            why = record.get("ended") or ("broken" if record.get("broken") else "refusals" if record.get("refusals", 0) >= record.get("limit", 0) else "deadline")
            why = messages.text(UNATTENDED_ENDED.get(why, "unattended.why.stopped"))
            return Decision(permission="deny", reason=messages.text("unattended.ended", why=why), facts={"kind": unattended.KIND, "why": why})
        if event.tool_kind == "ask":  # the task module says what to do instead of asking (`unattended.no_answer`); the gate only counts it
            return _refuse_unattended(event, ctx, session, messages.text("unattended.why.tool", tool=event.tool_name), ask=True)
        why = wrong = ""
        if event.tool_kind == "terminal" and not unreadable_command(event.command or ""):  # a line too long to judge in time is not read here either: the gate refuses it
            wanted = str((unattended.read(ctx.root, session) or {}).get("task") or "")
            held = str(ctx.state.get("active_task") or "").replace("\\", "/").rstrip("/")
            own = (wanted, held.rsplit("/", 1)[-1], str(ctx.root), {session, event.session_id})
            judged = judge_external(event, ctx)
            called, lost = harnesscmd.call_words(event.command or "")
            other = next((args for args in called if not harnesscmd.unattended_call(args, *own)), None)
            if lost or other is not None:  # a call of the harness that is not the run's, or that cannot be read
                wrong, name, has = harnesscmd.extra_option(other) if other is not None and not lost else ("", "", "")
                if other is not None and not lost and wanted and harnesscmd.nameless(other):
                    wrong, why = "name", messages.text("unattended.why.taskname", task=wanted)
                else:
                    why = messages.text("unattended.why.option", option=wrong[:60], name=name, has=has or "-") if wrong else messages.text("unattended.why.harness", what=(lost or " ".join(other or []))[:200])
        elif event.tool_name in UNATTENDED_SUBAGENTS or (event.tool_kind not in UNATTENDED_KINDS and event.tool_name not in UNATTENDED_TOOLS):
            from core import toolpacks

            if event.tool_kind != "other" or not toolpacks.mcp_verb(ctx.root, event.tool_name):
                why = messages.text("unattended.why.tool", tool=event.tool_name)
        elif event.tool_kind in WRITE_KINDS and event.tool_name not in unattended.WRITE_TOOLS:
            why = messages.text("unattended.why.tool", tool=event.tool_name)
        parts = (judged.get("all") or [judged]) if judged else []
        writes = [item for item in parts if item["action"].verb != external.READ]  # a call to a system that is not a read, whatever the task or an opened connection would allow
        if writes:
            said = messages.text("unattended.why.write", system=writes[0]["action"].system or writes[0]["action"].target)
            if all(item["passes"] for item in writes):
                why = why or said
        if why:
            return _refuse_unattended(event, ctx, session, why, judged=judged, final=not wrong or bool(writes))
        decided = _attended(event, ctx)
        permission = decided.permission if decided else None
        if permission == "check" and not writes:  # not an answer: the extension asks the checker and calls again, and that call is judged here
            return decided
        outside = _outside_task(event, ctx, session) if event.tool_kind in WRITE_KINDS and permission != "deny" else ""  # after the rules of today, whose refusal stays
        if outside:
            return _refuse_unattended(event, ctx, session, outside, judged=judged)
        if permission in ("deny", "ask"):
            refusal = _refuse_unattended(event, ctx, session, _short_why(decided), judged=judged)
            found = decided.facts.get("external")
            if isinstance(found, dict):  # nothing waits for a person in this run: the page counts it as refused, not held
                refusal.facts["external"] = dict(found, decision=external.DENY)
            return refusal
        if permission == "leave":
            return _refuse_unattended(event, ctx, session, messages.text("unattended.why.leave"), judged=judged)
        if writes:
            return _refuse_unattended(event, ctx, session, said, judged=judged)
        if event.tool_kind == "terminal":
            more = _more_than_a_read(event, ctx, decided, judged)
            if more:
                return _refuse_unattended(event, ctx, session, more, judged=judged)
        decided = decided or Decision()
        decided.permission = "allow"
        return decided
    except Exception as error:  # noqa: BLE001 - a gate that cannot judge the call does not pass it
        log_error(ctx.root, "module:gate:unattended", error)
        return _refuse_unattended(event, ctx, session, messages.text("unattended.why.error"), judged=judged)


def _refuse_unattended(event: HookEvent, ctx: Context, session: str, why: str, ask: bool = False, judged: Optional[Dict[str, Any]] = None, final: bool = True) -> Decision:
    """The refusal of a call because nobody is at the screen, counted in the mark. `final` False: only an option or the place of the task's name was wrong, and the call may be sent again put right. A count that cannot be written changes nothing: the call is refused."""
    record: Dict[str, Any] = {}
    try:
        what = event.command or ", ".join(event.paths) or event.tool_name
        record = unattended.refused(ctx.root, session, {"tool": event.tool_name, "what": what, "why": why})
    except Exception as error:  # noqa: BLE001
        log_error(ctx.root, "module:gate:unattended", error)
    facts: Dict[str, Any] = {"kind": unattended.KIND, "why": why}
    found = external_facts(judged).get("external") if judged and judged.get("action") else None
    if found:
        facts["external"] = dict(found, decision=external.DENY)
    if ask:
        reason = messages.text("unattended.ended", why=messages.text("unattended.why.refusals")) if record.get("ended") else ""
    else:
        reason = messages.text("unattended.refused" if final else "unattended.respell", why=why)
    return Decision(permission="deny", reason=reason, facts=facts)


def handle(event: HookEvent, ctx: Context) -> Optional[Decision]:
    """The gate. A tool call of a session with the unattended mark (`core.unattended`) is judged by `_unattended`; every other call as `_attended` says."""
    if event.event == "PreToolUse":
        session = unattended.session_of(event, ctx.state.get("parent_session_id") or "")
        state = unattended.state(ctx.root, session)
        if state:
            return _unattended(event, ctx, session, state)
    return _attended(event, ctx)


def _attended(event: HookEvent, ctx: Context) -> Optional[Decision]:
    """The gate as for a person at the screen. When the whole handler raises (hook.py then counts the gate as having no opinion, and the call goes through), a call to a program or an MCP tool of a tool pack is refused instead (1.7.38, C13 F2)."""
    try:
        decided = _handle(event, ctx)
    except Exception as error:  # noqa: BLE001 - see above; everything else is left as it was: the error is raised again
        refused = failclosed.decision(ctx.root, event, error)
        if refused is not None:
            return refused
        raise
    if decided is not None and decided.permission == "ask" and event.event == "PreToolUse" and not getattr(ctx, "unattended", False):
        decided = no_ask(ctx, decided)
    if decided is not None and decided.permission in ("deny", "ask") and event.event == "PreToolUse" and ctx.state.get("parent_session_id"):
        park_worker_call(event, ctx, decided)
    elif event.event == "PreToolUse" and ctx.state.get("parent_session_id") and ((ctx.state.get("modules") or {}).get(NAME) or {}).get(HELD_ROW):  # read only: no write while it is 0
        ctx.module_state(NAME)[HELD_ROW] = 0  # (autorun fence) the gate let a call of the subagent through: the refusals in a row start again
    return decided


CHECKER_WHY = {  # (1.9.43) the reason the harness gives for what it made of the checker's answer (`checker.verdict`)
    "error": "gate.checker.why.error",
    "prod_named": "gate.checker.why.prod_named",
    "prod": "gate.checker.why.prod",
    "unknown_system": "gate.checker.why.unknown_system",
    "closed": "gate.checker.why.closed",
    "destroy": "gate.checker.why.destroy",
    "exec": "gate.checker.why.exec",
    "unsure": "gate.checker.why.unsure",
    "locked": "gate.checker.why.locked",
    "locked_named": "gate.checker.why.locked_named",
    "prod_write": "gate.checker.why.prod_write",
    "cut": "gate.checker.why.cut",
    "deletes": "gate.checker.why.deletes",
    "outside": "gate.checker.why.outside",
    "network": "gate.checker.why.network",
    "remote": "gate.checker.why.remote",
    "later": "gate.checker.why.later",
}


def _terminal_decided(event: HookEvent, ctx: Context, compiled: Compiled, policy: dict, found: Optional[targets.Targets], judged: Optional[Dict[str, Any]], unreadable: Optional[BaseException]) -> Optional[Decision]:
    decided = check_terminal(event, ctx, compiled, policy, found=found, judged=judged, unreadable=unreadable)
    facts = external_facts(judged)  # after check_terminal: an approved outbox call is marked there
    if facts:  # every call to a listed system leaves its line, whatever rule decided it and also when it went through
        decided = decided or Decision()
        decided.facts.update(facts)
    return decided


def _plain_read(command: str, root: Any, cwd: str) -> bool:
    from . import plainread  # loaded here: only `checker` or `assisted` on needs it (test_cli_imports)

    return plainread.plain(command, root, cwd)


def checker_may(event: HookEvent) -> bool:
    """True when the checker can judge this call: the extension can ask it (the first call), or this is its answer (the second); an answer that it cannot run is not."""
    from . import checker  # loaded here and in check_with_model: only `checker` on needs it (test_cli_imports)

    raw = event.raw.get("harness_checker") if isinstance(event.raw, dict) else None
    if checker.can_ask(raw):
        return True
    answer = checker.answer_of(raw, event.command, event.cwd or "", ())
    return answer is not None and not answer["unavailable"]


RANK = {"pass": 0, "card": 1, "deny": 2}


def _checked_line(event: HookEvent, ctx: Context, policy: dict, compiled: Compiled, found: Optional[targets.Targets], judged: Optional[Dict[str, Any]], unreadable: Optional[BaseException]) -> Tuple[Optional[Decision], bool]:
    """(A9) `checker` on and the extension can ask it. The rules the checker does not take decide first (a refusal, a card, a pack's call held): the checker never loosens them.
    Then the line is cut into parts (`segments.cut`); a part the gate reads itself (a plain read, a pack's call, a harness command, a plain set) needs no checker, and the
    others go to it in one request. A part the gate cannot read all of (`unseen_way` "checker") is one of these. The line gets the strictest answer of its parts.
    The checker not asked or not able to answer: the gate's own rules, as with it off. Returns the decision and whether an unseen part went through by the checker."""
    from . import segments

    deferred = unseen_way(event, judged, ctx.root) == "checker"  # what stops the line is only what the gate cannot read: the checker reads that part
    if deferred and _names_locked(ctx.root, _seen(event.command, judged)) and (_gate_holds(event, ctx, compiled.handed(), found, [segments.Part("1", event.command)]) or lists_verdict(event, ctx, compiled.handed(), functools.partial(_protected, found), listrules.exempt_for(_open_task_dir(ctx), event.cwd or str(ctx.root)), network_judged(ctx))):
        deferred = False  # (A10) another rule holds the line for the person: on PROD and QAT what the gate is not sure of is refused, never a card
    if deferred:
        judged["to_checker"] = True
    try:
        decided = _terminal_decided(event, ctx, compiled.handed(), policy, found, judged, unreadable)
    finally:
        if deferred:
            judged.pop("to_checker", None)
    if decided is not None and (decided.permission or decided.facts.get("kind") in ("git-approved", "terminal-approved")):
        return decided, False  # held, refused, or the person approved this exact line
    if judged and (judged.get("approved") or "through" in judged):
        return decided, False
    cwd = event.cwd or str(ctx.root)
    power = power_shell(event)
    parts = segments.cut(event.command, cwd, power)
    systems = (judged or {}).get("systems") or {}
    asked = segments.asked(parts, systems, ctx.root, power)
    if len(parts) > 1 and any(segments.set_kind(part.text, power) == "reach" for part in parts):  # (A10) a set that may change what a later part runs: the line is one part
        parts = asked = [segments.Part("1", event.command.replace("\r\n", "\n").strip(), cwd=cwd)]
    if deferred:  # (A10) a pack's call the gate is not sure of (`Invoke-Sqlcmd`, input it cannot see) goes along: each part is judged alone
        asked = [part for part in parts if part in asked or _unsure_part(event, ctx, part.text)] or parts
    asked = [part for part in parts if part in asked or terminal.shared_held(part.text.replace("\\", "/"))]  # (A10) a part that names a shared folder and is no plain read: not sure
    task_dir = _open_task_dir(ctx)
    asked = [part for part in asked if not listrules.task_file_delete(part.text, task_dir, part.cwd or cwd, nested=True)]  # (A10) a delete of explicit files in a folder of the task folder: the decided list (C1) passes it
    if asked and not _gate_holds(event, ctx, compiled, found, [part for part in parts if part not in asked]):
        checked = check_with_model(event, ctx, policy, decided, parts, asked)
        if checked is not None:
            return checked, deferred and not checked.permission
    return _terminal_decided(event, ctx, compiled, policy, found, judged, unreadable), False


def _unsure_part(event: HookEvent, ctx: Context, text: str) -> bool:
    import dataclasses

    judged = judge_external(dataclasses.replace(event, command=text), ctx)
    return bool(judged) and any(_unsure(item) for item in judged.get("all") or [judged] if not item["passes"])


def _gate_holds(event: HookEvent, ctx: Context, compiled: Compiled, found: Optional[targets.Targets], parts: List[Any]) -> bool:
    """(A9) A part the gate reads itself that a rule the checker takes would hold (a delete, the network, a git change): the line is the person's, as with the checker off."""
    protect = functools.partial(_protected, found)
    exempt = listrules.exempt_for(_open_task_dir(ctx), event.cwd or str(ctx.root))
    return any(_judge_line(part.text, event, compiled, protect, exempt, network_judged(ctx)) is not None for part in parts)


def check_with_model(event: HookEvent, ctx: Context, policy: dict, decided: Optional[Decision], parts: List[Any], asked: List[Any]) -> Optional[Decision]:
    """(1.9.43; A9 by parts) The first call asks the extension to ask the checker about the parts `asked` (`check`), the second decides each from its answer and the line gets
    the strictest. None: nothing can ask (no extension, or the extension says the checker cannot run), and the gate does what it does with `checker` off. An approval the
    person gave for this exact line is used first."""
    if not config.checker(policy):
        return None
    from . import checker

    raw = event.raw.get("harness_checker") if isinstance(event.raw, dict) else None
    cwd = event.cwd or ""
    answer = checker.answer_of(raw, event.command, cwd, [part.id for part in asked])
    known = dict(decided.facts) if decided else {}
    if answer is None:
        if not checker.can_ask(raw):
            return None
        used = approvals.consume(ctx.root, event.session_id, event.command, approvals.minutes(policy), file=approvals.ACTIONS)
        if used:
            return Decision(facts={**known, "kind": "terminal-approved", "git_handle": approvals.ref(used), "git_verb": str(used.get("verb") or "")})
        return Decision(permission="check", check=checker.request(event.command, ctx.root, cwd, asked), facts={**known, "kind": "check"})
    if answer["unavailable"]:
        return None
    judged = [_judge_part(ctx, part, answer["parts"][part.id], cwd, event.command) for part in asked]
    worst = max(judged, key=lambda item: RANK[item["outcome"]])  # the first of the strictest
    outcome = worst["outcome"]
    noted = {**known, **checker.facts(worst, judged, answer["ms"], answer["model"], event.command), "kind": "checker-" + outcome}
    if outcome == "pass":
        return Decision(facts=noted)
    said = rules.say("gate.checker.why_error", why=rules.say(CHECKER_WHY[worst["why"]])) if worst["kind"] == "error" else rules.say("gate.checker.why", kind=worst["kind"], why=rules.say(CHECKER_WHY[worst["why"]], paths=", ".join(worst["strays"][:3]) or "-"), reason=worst["reason"] or "-")  # an answer that cannot be used: no raw kind, no English reason
    if len(parts) > 1:  # the card and the refusal are for the whole line, which is what runs: they say which part decided it
        said = rules.say("gate.checker.part", id=worst["id"], count=len(parts), text=" ".join(worst["text"].split())[:200]) + " " + said
    if outcome == "deny":
        return Decision(permission="deny", reason=said, facts=noted)
    carded = check_terminal_ask(event, ctx, policy, said)
    if carded.permission and worst["why"] == "unknown_system":
        carded.reason += messages.gap() + rules.say("gate.external.unsure_unpinned.way", words="<words>")
    carded.facts = {**noted, **carded.facts, "kind": carded.facts.get("kind") or "checker-card"}
    return carded


FLOOR_WRITES = re.compile(r"\btruncate\s+(?!table\b)[\w\[\].]+|\bbcp\b[^\n]*\s(?:in|format)\s|\.to_sql\s*\(|\bexec(?:ute)?\s+(?:dbo\.)?usp_\w+", re.IGNORECASE)  # (A10) the floor's own words, beside `scriptcheck.DB_WRITES`


def _judge_part(ctx: Context, part: Any, said: Dict[str, Any], cwd: str, line: str = "") -> Dict[str, Any]:
    """(A9) One part, from the checker's answer for it and what the code finds. The environments are found in the part, the sets before it that it names, its files and the
    systems the model named (`own`), so a local delete does not borrow the opened DEV of another part; a PROD server set anywhere before the part counts too (`before`).
    The kind is the model's, never changed here: a file it only names or writes to (a log that mentions `sqlcmd` and a server) is no evidence of what it does (2026-12-17)."""
    from . import checker

    where = part.cwd or cwd
    own = "\n".join(tuple(part.own) + (part.text,))
    before = "\n".join(tuple(part.before) + (part.text,))
    read = checker.read_for(part, ctx.root, cwd)
    systems = "\n".join(said["systems"])
    text = checker.blob(own, read) + ("\n" + where if drivegate.remote(where) else "")  # a part run in a folder of a network drive reaches that drive
    envs = checker.environments(ctx.root, text + "\n" + systems)
    if "PROD" not in envs and checker.is_prod(checker.environments(ctx.root, before + "\n" + systems)):
        envs.append("PROD")
    line_envs = checker.environments(ctx.root, before + "\n" + systems)
    locked = checker.is_prod(envs) or "QAT" in envs
    floor = bool(scriptcheck.DB_WRITES.search(checker.blob(own, read)) or FLOOR_WRITES.search(checker.blob(own, read)))
    floor = floor or bool(drivegate.WRITE_WORDS.search(text) and any(env in ("PROD", "QAT") for _name, env in drivegate.named(ctx.root, text)))  # the same floor for a drive of PROD or QAT
    outcome, why = checker.verdict(said, envs, line_envs, _checker_opened(ctx, text, said))
    if outcome == "pass" and said["kind"] == "read" and not envs and scriptcheck.DB_WAYS.search(checker.blob(own, read)) and checker.unplaced(ctx.root, [one for one in said["systems"] if one.lower() != "this computer"]):
        outcome, why = "card", "unknown_system"  # (A10) a read of a database server no connection has: its environment is unknown, it may be PROD
    if outcome == "pass" and said["kind"] == "read" and locked and (floor or checker.unseen_statement(line or part.text, part.text)):  # (A10) the floor: PROD or QAT and a write the code finds, and the model says it reads
        outcome, why = "card", "prod_write"
    if outcome == "pass":  # (2026-12-17) its kind passes; a delete outside DEV/, another host, another computer or a changed PATH is still the person's
        kept = checker.held(ctx.root, said, _open_task_dir(ctx), before + "\n" + text)
        if kept:
            outcome, why = "card", kept
    if len(part.text) > checker.MAX_COMMAND and outcome != "deny":  # (A10) the checker saw the part cut: at best a card, refused on PROD and QAT
        outcome, why = ("deny", "prod" if checker.is_prod(envs) else "locked") if locked else ("card", "cut")
    return {"id": part.id, "text": part.text, **said, "envs": envs, "files": [item["name"] for item in read], "strays": checker.strays(ctx.root, said, before + "\n" + text) if why == "outside" else [], "outcome": outcome, "why": why}


def _checker_opened(ctx: Context, text: str, answer: Dict[str, Any]) -> bool:
    """(the fence experiment, 2026-12-15) For `checker.verdict`: the call reaches connections, every one of them the person opened for the open task and none in PROD; the model
    named no system the code cannot place; and neither the model nor the types' `grave` lists found a dropped database, schema, user or login. False when any of it is not so,
    and when no task is open (nothing is opened then). A delete passes only where the model names a connection it lands on; a change with no place named only when the code holds a
    way to a database. `text`: the part, the sets it names and its files (A9: never another part's). Never raises: what cannot be read is False."""
    from . import checker  # (1.9.48) outside the `try`: in 1.9.47 the name was missing, the NameError was read as "not opened", and every such script got a card

    try:
        data = _open_task(ctx)
        if not data or answer.get("grave") is not False:
            return False
        if answer["kind"] == "destroy" and not any(checker.reached(ctx.root, system) for system in answer["systems"]):  # the model itself names where the delete lands: a name in the text is no evidence
            return False
        if answer["kind"] == "external_write" and not answer["systems"] and not scriptcheck.DB_WAYS.search(text):  # nowhere named and no way to a database in the code
            return False
        reach = checker.reached(ctx.root, text + "\n" + "\n".join(answer["systems"]))
        if not reach or any(env == "PROD" for _name, env in reach) or checker.unplaced(ctx.root, answer["systems"]):
            return False
        if not all(_conn_opened(data, name, env) for name, env in reach):
            return False
        return not checker.grave_by_code(ctx.root, [name for name, _env in reach], text)
    except Exception:  # noqa: BLE001 - see above
        return False


def no_ask(ctx: Context, decided: Decision) -> Decision:
    """(1.9.43) With `assisted` on, Copilot's model may answer an ask in the person's place (a trial: 3 of 3), so what must be the person's is refused, with the way to them:
    with no task open, open one (a call a rule holds is then a card on the task page); in a task, tell the person. A policy that cannot be read keeps the ask, as before."""
    try:
        if not config.assisted(ctx.policy(POLICY_NAME)):
            return decided
    except Exception:  # noqa: BLE001 - see above
        return decided
    way = rules.say("gate.assisted.ask.task" if _open_task(ctx) else "gate.assisted.ask.none")
    return Decision(permission="deny", reason=f"{decided.reason} {way}".strip(), facts={**decided.facts, "kind": decided.facts.get("kind") or "assisted-ask"})


# What the worker may not do and the agent that called it must not hand to a person: nothing to decide there.
NOT_PARKED = ("autorun-write", "autorun-plan", "task-scope", "write-no-path")


def park_worker_call(event: HookEvent, ctx: Context, decided: Decision) -> None:
    """The gate held (or refused) a call of the worker of a task in autorun: it goes to QUESTIONS.md as a held line, and into the tally of the call. Never in the way of the gate."""
    try:
        task = ctx.state.get("active_task")
        data = tasks.read(ctx.root, task) if task else None
        if data is None:
            return
        kind = str(decided.facts.get("kind") or "")
        call = autorunfiles.worker_call_of(data, event.session_id)  # the worker call of this subagent: with several at once, the refusal is counted in its own tally (None: the call that is open, as before)
        held = decided.permission == "ask" or kind in HELD_KINDS or (isinstance(decided.facts.get("external"), dict) and decided.facts["external"].get("decision") in ("outbox", "human"))
        if not tasks.autorun_live(data):
            if call is not None:  # workers without autorun: the refusal or hold counts in the tally of its call; nothing is written for the person (QUESTIONS.md is a run's)
                autorunfiles.tally_add(ctx.root, task, "held" if held and kind not in NOT_PARKED else "denied", call=call)
            return
        if kind in NOT_PARKED:
            autorunfiles.tally_add(ctx.root, task, "denied", call=call)
            return
        summary = event.command or ", ".join(event.paths) or event.tool_name
        worker_held = kind == "worker-held"  # (autorun fence) a call only the person could approve: the call is marked, and its step is parked when it ends with no `DONE:`
        parks = worker_held and autorunfiles.child_type(ctx.root, event.surface, ctx.state) in ("", "worker")  # a reviewer's or a reader's refusal parks no step
        autorunfiles.park_held_call(ctx.root, task, event.tool_name, summary, denied=not held, call=call, why=str(decided.facts.get("why") or "") if worker_held else "", park=parks)
    except Exception:  # noqa: BLE001
        pass


def _handle(event: HookEvent, ctx: Context) -> Optional[Decision]:
    if event.event == "PreToolUse" and event.tool_kind == "terminal" and unreadable_command(event.command or ""):
        return Decision(permission="deny", reason=rules.say("gate.command.toolong", limit=MAX_COMMAND, length=len(event.command or "")), facts={"kind": "command-length"})  # cannot be judged in time: it does not pass (a host runs a call whose hook takes too long)
    superagent.mark(event, ctx)  # 1.8.1: the chat the board opens to talk about the tasks is known by its first message
    refused_super = superagent.check(event, ctx)
    if refused_super is not None:
        return refused_super
    askturn.mark(event, ctx)  # 1.8.2: a question to a task through the board makes that one turn read-only
    refused_ask = askturn.check(event, ctx)
    if refused_ask is not None:
        return refused_ask
    if event.event == "SessionStart" or (event.event in ("PostToolUse", "PostToolUseFailure") and event.tool_kind == "terminal"):
        watch_reach(event, ctx)
        return wrapped_context(ctx) if event.event == "SessionStart" else first_reach(event, ctx)
    if event.event == "UserPromptSubmit":
        told = merge([approved_context(event, ctx), named_servers(event, ctx), long_job_prompt(event, ctx)])
        return None if told.is_empty() else told
    if event.event == "PreToolUse" and event.tool_kind != "terminal":
        # A web fetch, a browser or an MCP tool, whatever its name: its input names the address of the board server.
        port = 0 if event.tool_name.strip().lower() in USER_TEXT_TOOLS else asks_board(ctx, json.dumps(event.raw, ensure_ascii=False, default=str))  # 1.7.38 (C13 FR 26): the tool that only shows a question to the person sends no request: its text may hold the address of the board (a link to the task page)
        if port:
            return Decision(permission="deny", reason=rules.board_request(port))
        port = 0 if event.tool_name.strip().lower() in USER_TEXT_TOOLS else asks_hook_service(ctx, json.dumps(event.raw, ensure_ascii=False, default=str))
        if port:
            return Decision(permission="deny", reason=rules.say("gate.hookserve.request", port=port), facts={"kind": "hookserve"})
        if event.tool_kind == "other":  # an MCP or browser tool: no file and no command line
            judged = check_mcp(event, ctx)
            if judged:
                return judged
    if event.event == "PreToolUse":
        unseen.note_call(ctx.root, event)
        refused = check_secrets(event, ctx)
        if refused:
            return refused
        refused = check_chat_lock(event, ctx)
        if refused:
            return refused
    if event.event != "PreToolUse" or event.tool_kind not in WRITE_KINDS + ("terminal",):
        return None
    found, unreadable = read_targets(ctx)
    repos = [(repo.name, repo.path, repo.refused_paths) for repo in found.repos.values()] if found else None
    broken: Optional[BaseException] = None
    try:
        policy = ctx.policy(POLICY_NAME)
        validate_policy(policy, floor=False)
        compiled = Compiled(policy, repos, admin=ctx.admin, root=ctx.root)
    except Exception as error:  # noqa: BLE001 - 1.7.38 (C13 F2c): the gate's own policy cannot be read: it runs on a built-in copy of the shipped one, and a write that is not inside the task folder and a git write are refused (`fallback`)
        broken = error
        policy = builtin.policy()
        compiled = Compiled(policy, repos, admin=ctx.admin, root=ctx.root)
    decided = _handle_call(event, ctx, policy, compiled, found, unreadable)
    if broken is not None:
        file, problem = gate_policy.diagnose(ctx.root, broken)
        decided = fallback.refine(event, ctx, decided, file, problem, WRITE_KINDS)
    held = bool(decided and decided.permission == "deny" and (decided.facts or {}).get("kind") in HELD_KINDS)  # 1.9.4: a git write or a command a rule holds that waits for a person is not an answer yet: while the target policy cannot be read, a git write elsewhere is refused, not approvable
    if unreadable is not None and not (decided and decided.permission == "deny" and not held):  # 1.7.38 (C13 F2b): the target policy cannot be read, so the gate does not know where the target repositories are: a call that may write into one does not pass
        refused = target_refusal(event, ctx, policy, unreadable)
        if refused:
            return refused
    note_git_run(event, ctx, decided)  # the call goes through: a git command the person approved is noted for its task
    return decided


def _went_through(ctx: Context, event: HookEvent, judged: Optional[Dict[str, Any]], decided: Optional[Decision], unseen_ok: bool) -> None:
    """The line may go through now: the task keeps what let each pack call of it through, so a run the agent records can say it (core.calls, 1.7.9), and each write leaves its
    pass (1.9.43). Nothing when the line is refused or waits on a card. A line with an unseen part went through by the checker or by the person's approval (`unseen_through`)."""
    if not judged or (decided is not None and decided.permission == "deny"):
        return
    open_way = decided is None or not decided.permission
    if open_way and ("through" in judged or unseen_ok):
        unseen_through(ctx, event, judged, judged.get("through") or str((decided.facts if decided else {}).get("git_handle") or ""))
        return
    if judged["passes"] or judged["approved"]:
        data = _open_task(ctx)
        if data:
            calls.note(ctx.root, data["task"], event.command, judged["action"].system, judged["action"].env, judged["action"].verb, judged.get("how", ""), judged.get("code", ""), floor=not judged["action"].named)
        _leave_passes(ctx, judged, data)  # (1.9.43) with or without a task: the program checks the pass before it writes


def _handle_call(event: HookEvent, ctx: Context, policy: dict, compiled: Compiled, found: Optional[targets.Targets], unreadable: Optional[BaseException] = None) -> Optional[Decision]:
    if event.tool_kind == "terminal":
        drive = _drive_line(event, ctx, policy, compiled, found, unreadable)
        if drive is not None:
            return drive
        return _terminal_call(event, ctx, policy, compiled, found, unreadable)
    if not event.paths:
        return Decision(permission="deny", reason=rules.write_no_path(event.tool_name), facts={"kind": "write-no-path"})
    return check_write(event, ctx, compiled)


def _drive_line(event: HookEvent, ctx: Context, policy: dict, compiled: Compiled, found: Optional[targets.Targets], unreadable: Optional[BaseException]) -> Optional[Decision]:
    """A line that names a saved network drive (`gate.drives`). The closed list decides it (the rules the table does not take still hold it first: a protected file,
    a refused program); a line the list does not hold goes on as any other (the checker reads it part by part). With no checker such a line is a card, refused when it names a drive
    of QAT or PROD and is no plain read. None: the line goes on as any other."""
    drivegate.begin()
    task = _open_task(ctx)
    try:
        drive = drivegate.judge(event.command or "", ctx.root, task, event.cwd or str(ctx.root))
    except Exception:  # noqa: BLE001 - the rule of shared folders holds the line as before
        return None
    if drive is None:
        return None
    facts = {"drives": drive["drives"]}
    if drive["verdict"] == "unsure":
        if drive["locked"] and not (config.checker(policy) and checker_may(event)) and not _plain_read(event.command, ctx.root, event.cwd or ""):
            locked = drive["locked"]
            why = rules.say("gate.drive.refused.unknown", alias=locked["alias"], env=locked["env"].upper(), place=locked["letter"] or locked["share"])
            return Decision(permission="deny", reason=rules.terminal_denied(why, event.command), facts=dict(facts, kind="drive-refused"))
        return None
    if drive["verdict"] == "refuse":
        return Decision(permission="deny", reason=rules.terminal_denied(drive["why"], event.command), facts=dict(facts, kind="drive-refused"))
    decided = None if drive["whole"] else _terminal_decided(event, ctx, compiled.without_shares().handed(), policy, found, judge_external(event, ctx), unreadable)  # a whole drive: the table's card, not the refusal of a whole disk
    if decided is not None and decided.permission:
        return decided
    if drive["verdict"] == "card":
        if task:
            return check_terminal_ask(event, ctx, policy, drive["why"], compiled, offers=drive["offers"])
        return Decision(permission="ask", reason=rules.terminal_ask(drive["why"]), facts=dict(facts, kind="drive-ask"))
    decided = decided or Decision()
    decided.facts.update(facts, kind="drive-opened")
    return decided


def _terminal_call(event: HookEvent, ctx: Context, policy: dict, compiled: Compiled, found: Optional[targets.Targets], unreadable: Optional[BaseException] = None) -> Optional[Decision]:
    """A terminal call."""
    judged = judge_external(event, ctx)
    if judged:
        settle_opened(ctx, event.command)
    wrong = check_wrapped(event, ctx, judged)
    if wrong:
        return wrong
    plain = (config.checker(policy) or config.assisted(policy)) and _plain_read(event.command, ctx.root, event.cwd or "")
    if config.checker(policy) and checker_may(event):  # (1.9.43, A9) the checker takes the parts of the line the gate cannot tell, a delete, the network and a git change among them
        decided, unseen_ok = _checked_line(event, ctx, policy, compiled, found, judged, unreadable)
    else:
        decided, unseen_ok = _terminal_decided(event, ctx, compiled, policy, found, judged, unreadable), False
        if not judged and (decided is None or decided.is_empty()) and config.assisted(policy) and not harnesscmd.only_harness(event.command) and not plain:
            return Decision(permission="leave", facts={**(decided.facts if decided else {}), "kind": "leave"})  # (1.9.43) Copilot's model judges it
    _went_through(ctx, event, judged, decided, unseen_ok)
    if plain and (decided is None or not decided.permission):  # (1.9.43) the read list let it through, with no model: the Agent actions tab says so
        decided = decided or Decision()
        decided.facts.setdefault("kind", "plain-read")
    return decided
