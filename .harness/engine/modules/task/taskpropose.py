"""`task propose` (1.9.10): an agent that sees work that is a task of its own proposes it; the person says yes with one click on the board.

The agent runs `harness task propose <name> --kind <kind> --text "<the first message>" [--why "<one line>"] [--from <this task>]`. The proposal is kept in the task that made it (`proposals` in
task.json), as `{id, name, kind, text, why, from, at, state}`:

  state     `open` (a card on the board), `started` (the person pressed Start: the task was made by the board's New task flow, or its fork flow with `from`), `dismissed` (the person pressed Dismiss).
  from      the name of the task whose conclusions the new task takes (`task fork`: they are copied into `REF/from-<old>/`), or empty.
  told      a dismissed proposal: the agent was told at its next prompt (`news`), once.

The card is shown on the task page (Live, next to the other cards that wait for the person) and in the Super view (a wait of the kind `propose`: "New task?"). The agent never starts the task itself:
the board makes the chat and sends the first message, which counts as the person's own words (`promptsource`: it is the first message of New task). No board running: the command prints what a person types.
A refusal says why; nothing is stored then. A name that is a task already (open or closed) is refused; so is a second open proposal with the same name. The name of an archived task is free (1.9.15).
"""

from __future__ import annotations

import secrets
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from core import messages, tasks
from core.paths import cli_command, utc_now
from core.state import read_snapshot, state_path

from . import chatnew, mdtree, task as task_ops, tasklife
from .common import CommandError

OPEN, STARTED, DISMISSED = "open", "started", "dismissed"
MAX_OPEN = 5  # open proposals one task may have: a task that proposes more is asked to wait for the person
MAX_KEPT = 30  # proposals kept in a task (the newest)
MAX_WHY = 300
SHOWN_TEXT = 1000  # characters of the first message the cards carry (the whole text is kept; Start uses it)
KINDS = tuple(kind for kind in tasks.KINDS if kind != "qa")  # a Q&A is a question, not a task to start
THIS = "@this"  # what a bare `--from` means (it cannot be a task name): the proposing task itself
START_LOCK = threading.Lock()  # one Start at a time in the board's process: a double click makes one task


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, command=cli_command(), **values)


def one_line(text: Any, size: int) -> str:
    line = " ".join(str(text or "").split())
    return line if len(line) <= size else line[: size - 1].rstrip() + "…"


def session_task(root: Path, session_id: str, surface: str) -> str:
    """The open task this session holds (the proposal belongs to it). Refused for a session with no task, a subagent's session and an admin session."""
    tasklife.check_session(root, session_id, surface)
    found = tasks.open_of(root, read_snapshot(state_path(root, surface, session_id), surface, session_id))
    if found is None:
        raise CommandError(say("propose.no_task", session_id=session_id))
    return str(found["task"])


def taken_names(root: Path) -> List[str]:
    return [item.lower() for item in chatnew.known_names(root)]  # 1.9.15: the name of an archived task is free again


def has_mark(text: str) -> bool:
    """`[review]=n`, `[ZH]` or `[EN]`: the switches only the person writes, found the way the prompt hook finds them."""
    from . import taskreview
    from .handler import reply_marker

    return taskreview.marker(text) is not None or reply_marker(text) is not None


def checked(root: Path, raw_name: str, kind: str, text: str, why: str) -> Dict[str, str]:
    """The name, kind, first message and reason as they are kept, or the refusal (the words of New task's own checks where it has them)."""
    name = tasklife.clean_name(raw_name)
    if name.lower() in taken_names(root):
        raise CommandError(say("propose.exists", name=name, free=chatnew.free_name(name, taken_names(root))))
    if kind not in KINDS:
        raise CommandError(say("propose.kind", kinds=", ".join(KINDS)))
    words = str(text or "").strip()
    if not words:
        raise CommandError(say("propose.text.empty"))
    if len(words) > chatnew.MAX_TEXT:
        raise CommandError(say("propose.text.long", limit=chatnew.MAX_TEXT))
    if any(ord(char) < 32 and char not in "\n\r\t" for char in words):
        raise CommandError(say("propose.text.bad"))
    if has_mark(words):  # 1.9.12: Start sends this text as the person's own message, and the prompt hook would take a mark in it as their switch
        raise CommandError(say("propose.text.mark"))
    reason = " ".join(str(why or "").split())
    if len(reason) > MAX_WHY:
        raise CommandError(say("propose.why.long", limit=MAX_WHY))
    return {"name": name, "kind": kind, "text": words, "why": reason}


def propose(root: Path, raw_name: str, kind: str, text: str, why: str, source: str, session_id: str, surface: str = "vscode") -> Dict[str, Any]:
    """Keep the proposal in the session's open task, and say what happens next."""
    task = session_task(root, session_id, surface)
    here = task_ops.name_of(task)
    if source and source != THIS and source.strip().lower() not in (here.lower(), task.lower()):
        raise CommandError(say("propose.from", task=here))
    made = checked(root, raw_name, kind, text, why)
    entry = {"id": "p" + secrets.token_hex(3), **made, "from": here if source else "", "at": utc_now(), "state": OPEN}
    from core import unattended  # noqa: PLC0415 - loaded when a task is proposed, not with the command line

    if unattended.state(root, session_id):
        entry["unattended"] = True  # nobody watched when it was proposed: its card says so, also after a person has taken the task over
    with task_ops.locked(root, task) as data:
        task_ops.require_open(data)
        items = data.setdefault("proposals", [])
        if any(isinstance(item, dict) and item.get("state") == OPEN and str(item.get("name", "")).lower() == made["name"].lower() for item in items):
            raise CommandError(say("propose.open.same", name=made["name"]))
        if sum(1 for item in items if isinstance(item, dict) and item.get("state") == OPEN) >= MAX_OPEN:
            raise CommandError(say("propose.open.many", limit=MAX_OPEN))
        items.append(entry)
        del items[:-MAX_KEPT]
        task_ops.note(data, "propose", made["name"])
    result: Dict[str, Any] = {"proposed": made["name"], "id": entry["id"], "kind": made["kind"], "from": entry["from"], "task": here}
    page = task_ops.page_url(root, task)
    if page:  # the board runs: the card is there, and only the person starts it
        result["board"] = True
        result["next"] = say("propose.next.board", name=made["name"])
    else:
        result["board"] = False
        result["next"] = say("propose.next.person", name=made["name"])  # the proposal is kept: its card is there when the board runs (no command for the person)
    return result


def entries(data: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    found = data.get("proposals") if isinstance(data, dict) else None
    return [item for item in found if isinstance(item, dict) and item.get("id")] if isinstance(found, list) else []


def view(data: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The open proposals of a task, oldest first, as the cards show them: `{id, name, kind, from, text, why, at}` (the text cut; the whole one stays in the task)."""
    out = []
    for item in entries(data):
        if item.get("state") != OPEN:
            continue
        card = {"id": str(item["id"]), "name": str(item.get("name") or ""), "kind": str(item.get("kind") or ""), "from": str(item.get("from") or ""),
                "text": str(item.get("text") or "")[:SHOWN_TEXT], "why": str(item.get("why") or ""), "at": str(item.get("at") or "")}
        if item.get("unattended"):
            card.update(origin=say("events.run.proposed"), origin_tip=say("events.run.proposed.tip"))
        out.append(mdtree.drawn(card, breaks=True))
    return out


def find_open(data: Dict[str, Any], ident: str) -> Dict[str, Any]:
    """The open proposal with this id, or the refusal (it was started or dismissed already, or there is none)."""
    for item in entries(data):
        if item["id"] == ident:
            if item.get("state") != OPEN:
                raise CommandError(say("propose.done", name=str(item.get("name") or ""), state=str(item.get("state") or "")))
            return dict(item)
    raise CommandError(say("propose.gone"))


def mark(root: Path, task: str, ident: str, state: str, **facts: Any) -> None:
    """Set the state of one proposal (Start made the task, or Dismiss) and put one line on the history."""
    with task_ops.locked(root, task) as data:
        for item in data.get("proposals") or []:
            if isinstance(item, dict) and item.get("id") == ident:
                item.update(state=state, decided_at=utc_now(), **facts)
                task_ops.note(data, "propose-started" if state == STARTED else "propose-dismissed", str(item.get("name") or ""))  # written out, so the record words test finds each kind
                return
    raise CommandError(say("propose.gone"))


def dismiss(root: Path, task: str, ident: str) -> Dict[str, Any]:
    """The person says no: the card goes, and the agent is told at its next prompt (`news`)."""
    found = find_open(task_ops.read(root, task), ident)
    mark(root, task, ident, DISMISSED, told=False)
    return {"dismissed": True, "name": found["name"]}


def news(root: Path, task: str, data: Dict[str, Any]) -> str:
    """The line for the next prompt of the agent that proposed: what the person dismissed, once. Empty when there is nothing new. Never raises: it is help for the agent."""
    try:
        pending = [item for item in entries(data) if item.get("state") == DISMISSED and not item.get("told")]
        if not pending:
            return ""
        with task_ops.locked(root, task) as again:
            names = []
            for item in again.get("proposals") or []:
                if isinstance(item, dict) and item.get("state") == DISMISSED and not item.get("told"):
                    item["told"] = True
                    names.append(str(item.get("name") or ""))
        return say("propose.dismissed", names=", ".join(f"`{name}`" for name in names)) if names else ""
    except Exception:  # noqa: BLE001 - the agent is told at a later prompt
        return ""
