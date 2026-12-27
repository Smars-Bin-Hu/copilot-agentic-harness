"""Proposals of the super agent (1.8.3): the agent never does anything; it may end an answer with one block and the page draws a card from it, with the board's own buttons.

  split   `split(text) -> (shown, raw_items)`: the text without any block, and the items of the last block (None when the answer has no block; `[None]` when the block is broken or has too many items).
  check   `check(raw_items, rows, served_actions) -> [proposal]`: each item checked against the rows of the board as they are now. A proposal is `{kind, task, ..., ok, why?}`; what is not ok has a `why` and no button.
          `rows`: the `rows` of `BoardServer.rows()`; `served_actions`: what the board server runs (None: not known, `review set` is then judged by the row alone).
          `kind` `action`: ok when the task is a row of the board and the board offers the action for that row now (its `actions`), or `review set` (open task, `n` 0-9), or `steer` / `stop` (open task that works).
          `kind` `action` judged from the row state, not from its `actions`: `compact` (open, bound chat, idle), `retry` (open, chat in error that can be resumed), `rename` (`title` 1-200 characters; open or closed), `autorun off` (open, `row["autorun"]` is true: a run that is on or waits for answers), `task link` (open; `ref` is `<type>:<id>`, as the task page takes it), `dismiss action` (open; held calls in `row["super"]["calls"]` or `waiting_why` outbox), `save report` (a row of the board, open or closed: the board writes the task's report page to its reports folder).
          `kind` `send`: ok for an open task, paused or not, with or without a chat; the text up to 10000 characters. It carries `steps`, what the card does in order, and `new_chat` (true when `new-chat` is a step): `resume` (paused), `new-chat` (no bound chat, or `new_chat` true), `send`. `/api/super/send` still refuses a paused task: the card resumes first. `kind` `reopen` (1.8.17): `{task, text, checks?}`, ok for a task that is closed and still on the board (an open one is `why: open`: use `send`); `checks` 0-9, else `why: checks`. `kind` `new`: ok for a free, valid folder name; `files` (1.9.11, optional): the paths of files the person attached that go with it (at most 10, `superfiles.refs_of`). `presets` (1.9.18): what it fills in the New task form (`supernew.of`: fork `source`, `domains`, `links`, `title`, `lang`, `settings`), unjudged here. `kind` `pick` (1.9): `{ref, tasks}`, ok for a `ref` of 1-80 characters and 1-3 different names of rows (`why`: `ref`, `tasks`, `unknown`); never an action. `send` and `reopen` take `fields` `{goal, scope, done}` (each up to 600 characters, `goal` not empty) in place of `text`: the proposal then carries `fields` and a `text` built from them (`fields_text`); `why: fields` when they are not valid. Limits follow the board: `rename` up to 80 characters, `review set` `n` and `reopen` `checks` up to `max_checks` (the `review.max_n` setting, default 5), at most 12 items. `kind` `follow` (step 21): `{task, wait: done | time, at?}`, ok for an open task; `time` needs an `at` (`HH:MM` or an ISO time; `why: at`), `wait` is `done` or `time` (`why: wait`), `why: closed` for a task that is not open. It changes no task: pressing it only opens a follow-up in the book of the board (`superloops`). `kind` `routine` (delivery 3): `{task, name, steps, trial}` as `superlearn.expand` leaves it, a card (never pressed by the board). Anything else is `{kind: bad, ok: false, why: bad}`.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from core import connections, tasks

from . import superfiles, superloops, supernew, superview, tasklife
from .common import CommandError

OPEN, CLOSE = "<harness-proposals>", "</harness-proposals>"
MAX_ITEMS = 12
MAX_TEXT = 2000
MAX_SEND = 10000  # characters of a `send` proposal: it goes to `/api/super/send`, which takes this much
MAX_BLOCK = 40000  # characters of one block: more is one bad item, not parsed
TASK_KINDS = tasks.KINDS
BOARD_ACTIONS = {"confirm-req", "approve-plan", "approve-promote", "recover", "review extend", "review waive", "approve-action", "send", "answer", "accept", "review dismiss", "review set",
                 "autorun on", "pause", "resume", "close", "archive", "confirm", "question", "steer", "stop", "dismiss action", "task allow", "task link",
                 "compact", "retry", "rename", "autorun off", "save report"}
MAX_TITLE = 80  # `boardserve.TITLE_MAX`: a longer title passes the check and fails on the board (a test keeps the two equal)
MAX_CHECKS = 5  # the server's default `review.max_n`; the caller passes the real setting to `check`
MAX_FIELD = 600  # characters of one of `fields` (goal, scope, done)
MAX_REF = 80  # characters of the `ref` of a `pick`
MAX_PICK = 3  # tasks of one `pick`
LINK_FORM = re.compile(r"^[a-z][a-z0-9]{0,15}:[A-Za-z0-9._#/-]{1,64}$")
BAD = {"kind": "bad", "ok": False, "why": "bad"}


def split(text: Any) -> Tuple[str, Optional[List[Any]]]:
    """The text the person sees, and the raw items of the last block. A block that is not closed (the answer is still written) is cut out too and gives no items.
    One pass over the text with `find` (no regex): an answer full of opening tags costs the same as any other text."""
    whole = str(text or "")
    parts: List[str] = []
    blocks: List[str] = []
    pos = 0
    while True:
        at = whole.find(OPEN, pos)
        if at < 0:
            parts.append(whole[pos:])
            break
        parts.append(whole[pos:at])
        end = whole.find(CLOSE, at + len(OPEN))
        if end < 0:
            break  # not closed: the rest is cut out
        blocks.append(whole[at + len(OPEN):end])
        pos = end + len(CLOSE)
    shown = "".join(parts).replace(CLOSE, "").strip()  # a stray closing tag (a nested block) is not shown either
    if not blocks:
        return shown, None
    if len(blocks[-1]) > MAX_BLOCK:
        return shown, [None]
    try:
        found = json.loads(blocks[-1])
    except Exception:  # noqa: BLE001 - not JSON, or nested too deep (RecursionError): one bad item, never an error of the whole talk
        return shown, [None]
    if not isinstance(found, list) or len(found) > MAX_ITEMS:
        return shown, [None]
    return shown, found


def words(item: Dict[str, Any], key: str = "text") -> str:
    value = item.get(key)
    return value.strip() if isinstance(value, str) else ""


def row_of(rows: List[Dict[str, Any]], name: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(name, str) or not name:
        return None
    return next((row for row in rows if isinstance(row, dict) and superview.name_of(row) == name), None)


def action_of(item: Dict[str, Any], rows: List[Dict[str, Any]], served: Optional[Any], max_checks: int = MAX_CHECKS) -> Dict[str, Any]:
    task, action = item.get("task"), item.get("action")
    out: Dict[str, Any] = {"kind": "action", "task": task if isinstance(task, str) else "", "action": action if isinstance(action, str) else "", "ok": False}
    row = row_of(rows, task)
    if row is None:
        return dict(out, why="unknown")
    if action not in BOARD_ACTIONS:
        return dict(out, why="kind")
    open_row = row.get("status") == "open"
    if action == "review set":
        n = item.get("n")
        if not isinstance(n, int) or isinstance(n, bool) or not 0 <= n <= max_checks:
            return dict(out, why="n")
        if not open_row or (served is not None and action not in served):
            return dict(out, why="state")
        return dict(out, n=n, ok=True)
    if action in ("steer", "stop"):
        if not open_row or row.get("state") != "working":
            return dict(out, why="state")
        if action == "stop":
            return dict(out, ok=True)
        text = words(item)
        if not text or len(text) > MAX_TEXT:
            return dict(out, why="text")
        return dict(out, text=text, ok=True)
    if action in STATE_ACTIONS:
        return STATE_ACTIONS[action](out, item, row)
    if not any(isinstance(one, dict) and one.get("action") == action for one in row.get("actions") or []):
        return dict(out, why="state")
    if action == "close" and words(item):
        return dict(out, text=words(item)[:MAX_TEXT], ok=True)  # why it is closed, in the agent's words: the close reason (`superexec.calls_of`)
    if action == "autorun on":
        return dict(out, ok=True, **preset_of(item))  # the Start form opens filled in with what the person said; they read it and type the code
    return dict(out, ok=True)


MODEL_FORM = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$")


def preset_of(item: Dict[str, Any]) -> Dict[str, Any]:
    """What an `autorun on` item may fill in on the Start form: `model` (a model id). No spend limit is filled in: the limit of a task is set in the Subagents window. Anything else is left out, never an error."""
    out: Dict[str, Any] = {}
    model = item.get("model")
    if isinstance(model, str) and MODEL_FORM.match(model):
        out["model"] = model
    return {"preset": out} if out else {}


def chat_of(row: Dict[str, Any]) -> Dict[str, Any]:
    chat = row.get("chat")
    return chat if isinstance(chat, dict) else {}


def compact_of(out: Dict[str, Any], item: Dict[str, Any], row: Dict[str, Any]) -> Dict[str, Any]:
    chat = chat_of(row)
    if row.get("status") == "open" and chat.get("bound") is True and chat.get("state") == "idle":
        return dict(out, ok=True)
    return dict(out, why="state")


def retry_of(out: Dict[str, Any], item: Dict[str, Any], row: Dict[str, Any]) -> Dict[str, Any]:
    chat = chat_of(row)
    error = chat.get("error")
    if row.get("status") == "open" and chat.get("bound") is True and chat.get("state") == "error" and isinstance(error, dict) and error.get("resumable") is not False:
        return dict(out, ok=True)
    return dict(out, why="state")


def rename_of(out: Dict[str, Any], item: Dict[str, Any], row: Dict[str, Any]) -> Dict[str, Any]:
    title = words(item, "title")
    if not 1 <= len(title) <= MAX_TITLE:
        return dict(out, why="title")
    return dict(out, title=title, ok=True)


def autorun_off_of(out: Dict[str, Any], item: Dict[str, Any], row: Dict[str, Any]) -> Dict[str, Any]:
    # `row["autorun"]` is a bool: True when a run is live, "on" or "questions" (tasklife.task_row)
    return dict(out, ok=True) if row.get("status") == "open" and row.get("autorun") is True else dict(out, why="state")


def link_of(out: Dict[str, Any], item: Dict[str, Any], row: Dict[str, Any]) -> Dict[str, Any]:
    if row.get("status") != "open":
        return dict(out, why="state")
    ref = words(item, "ref")
    if not LINK_FORM.match(ref):  # the form the task page takes (`desk.js` LINK_FORM): `<type>:<id>`
        return dict(out, why="ref")
    return dict(out, ref=ref, ok=True)


def dismiss_of(out: Dict[str, Any], item: Dict[str, Any], row: Dict[str, Any]) -> Dict[str, Any]:
    found = row.get("super")
    calls = found.get("calls") if isinstance(found, dict) else None
    if row.get("status") == "open" and ((isinstance(calls, list) and calls) or row.get("waiting_why") == "outbox"):
        return dict(out, ok=True)
    return dict(out, why="state")


def report_of(out: Dict[str, Any], item: Dict[str, Any], row: Dict[str, Any]) -> Dict[str, Any]:
    return dict(out, ok=True)  # any row of the board: the report of a closed task is read later


STATE_ACTIONS = {"save report": report_of, "compact": compact_of, "retry": retry_of, "rename": rename_of, "autorun off": autorun_off_of, "task link": link_of, "dismiss action": dismiss_of}


FIELD_LABELS = (("goal", "Goal"), ("scope", "Scope"), ("done", "Done when"))


def fields_of(item: Dict[str, Any]) -> Optional[Dict[str, str]]:
    """The `fields` of a send or reopen, trimmed: `{goal, scope, done}`. None: the item gives none. `{}`: given but not valid (`goal` empty, a value that is not a string, one over MAX_FIELD)."""
    found = item.get("fields")
    if found is None:
        return None
    if not isinstance(found, dict):
        return {}
    out: Dict[str, str] = {}
    for key, _label in FIELD_LABELS:
        value = found.get(key)
        if value is not None and not isinstance(value, str):
            return {}
        out[key] = (value or "").strip()
        if len(out[key]) > MAX_FIELD:
            return {}
    return out if out["goal"] else {}


def fields_text(fields: Dict[str, str]) -> str:
    """The message of valid `fields`: one line each, an empty one left out. A later step replaces this with the task kind's template."""
    return "\n".join(f"{label}: {fields[key]}" for key, label in FIELD_LABELS if fields.get(key))


def message_of(item: Dict[str, Any], out: Dict[str, Any]) -> Optional[str]:
    """Put the words of a send or reopen into `out`: `fields` win over `text`. Returns the `why` when `fields` are not valid, else None."""
    fields = fields_of(item)
    if fields is None:
        return None
    if not fields:
        return "fields"
    out["fields"] = fields
    out["text"] = fields_text(fields)
    return None


def send_of(item: Dict[str, Any], rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    task = item.get("task")
    text = words(item)
    out: Dict[str, Any] = {"kind": "send", "task": task if isinstance(task, str) else "", "text": text, "ok": False}
    row = row_of(rows, task)
    if row is None:
        return dict(out, why="unknown")
    if row.get("status") != "open":
        return dict(out, why="closed")
    bad = message_of(item, out)
    if bad:
        return dict(out, why=bad)
    text = out["text"]
    if not text:
        return dict(out, why="empty")
    if len(text) > MAX_SEND:
        return dict(out, why="long")
    fresh = item.get("new_chat") is True or chat_of(row).get("bound") is not True
    steps = (["resume"] if row.get("paused_since") else []) + (["new-chat"] if fresh else []) + ["send"]
    return dict(out, steps=steps, new_chat=fresh, ok=True)


def reopen_of(item: Dict[str, Any], rows: List[Dict[str, Any]], max_checks: int = MAX_CHECKS) -> Dict[str, Any]:
    task = item.get("task")
    text = words(item)
    out: Dict[str, Any] = {"kind": "reopen", "task": task if isinstance(task, str) else "", "text": text, "ok": False}
    checks = item.get("checks")
    if checks is not None:
        out["checks"] = checks if isinstance(checks, int) and not isinstance(checks, bool) else None
    row = row_of(rows, task)
    if row is None:
        return dict(out, why="unknown")
    if row.get("status") == "open":
        return dict(out, why="open")
    if row.get("status") != "closed":
        return dict(out, why="state")
    if checks is not None and (out["checks"] is None or not 0 <= checks <= max_checks):
        return dict(out, why="checks")
    bad = message_of(item, out)
    if bad:
        return dict(out, why=bad)
    text = out["text"]
    if not text:
        return dict(out, why="empty")
    if len(text) > MAX_SEND:
        return dict(out, why="long")
    return dict(out, ok=True)


def new_of(item: Dict[str, Any], rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    name, text = item.get("name"), words(item)
    kind = item.get("task_kind")
    out: Dict[str, Any] = {"kind": "new", "name": name if isinstance(name, str) else "", "task_kind": kind if kind in TASK_KINDS else "dev", "text": text, "ok": False}
    if not isinstance(name, str):
        return dict(out, why="name")
    try:
        clean = tasklife.clean_name(name)
    except CommandError:
        return dict(out, why="name")
    if clean != name:
        return dict(out, why="name")
    if any(isinstance(row, dict) and superview.name_of(row) == name for row in rows):
        return dict(out, why="taken")
    if not text:
        return dict(out, why="empty")
    if len(text) > MAX_TEXT:
        return dict(out, why="long")
    refs = superfiles.refs_of(item.get("files"))  # 1.9.11: the paths of the person's files that go with the new task (superbrain.shown checks them and adds the turn's when none is named)
    presets = supernew.of(item)  # 1.9.18: what it fills in the New task form; superbrain.shown judges each one now
    return dict(out, ok=True, **({"files": refs} if refs else {}), **({"presets": presets} if presets else {}))


def pick_of(item: Dict[str, Any], rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """`{kind: pick, ref, tasks}`: the person's words did not name a task; the agent asks which one of up to MAX_PICK. Never an action."""
    ref, found = item.get("ref"), item.get("tasks")
    names = [one for one in found if isinstance(one, str)] if isinstance(found, list) else []
    out: Dict[str, Any] = {"kind": "pick", "ref": ref.strip() if isinstance(ref, str) else "", "tasks": names, "ok": False}
    if not out["ref"] or len(out["ref"]) > MAX_REF:
        return dict(out, why="ref")
    if not isinstance(found, list) or len(names) != len(found) or not 1 <= len(names) <= MAX_PICK or len(set(names)) != len(names):
        return dict(out, why="tasks")
    if any(row_of(rows, name) is None for name in names):
        return dict(out, why="unknown")
    return dict(out, ok=True)


def follow_of(item: Dict[str, Any], rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """`{kind: follow, task, wait, at?}`: the person asked to be told later (when the task finishes, or at a time). The board keeps it; no task is changed.
    `wait: outside`: `{on: "<form>:<number>", connection?, task?}` (something the board does not hold; which forms exist is judged when it is opened, `superfollow.resolve`)."""
    task, wait = item.get("task"), item.get("wait")
    out: Dict[str, Any] = {"kind": "follow", "task": task if isinstance(task, str) else "", "wait": wait if isinstance(wait, str) else "", "ok": False}
    row = row_of(rows, task)
    if wait == "outside":
        out.update(on=words(item, "on"), connection=words(item, "connection"))
        if not superloops.ON_FORM.match(out["on"]):
            return dict(out, why="on")
        if out["connection"] and not connections.ALIAS.fullmatch(out["connection"]):
            return dict(out, why="connection")
        if task and (row is None or row.get("status") != "open"):
            return dict(out, why="unknown" if row is None else "closed")
        return dict(out, ok=True)
    if row is None:
        return dict(out, why="unknown")
    if row.get("status") != "open":
        return dict(out, why="closed")
    if wait not in superloops.FOLLOWS:
        return dict(out, why="wait")
    if wait == "time":
        at = words(item, "at")
        if not superloops.valid_at(at):
            return dict(out, why="at")
        out["at"] = at
    return dict(out, ok=True)


def routine_of(item: Dict[str, Any], rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """A routine of the super agent's home (`superlearn`): `{kind, task, name, steps?, trial?, ok, why?}`. `superlearn.expand` has put the board's own steps in the item (the agent's own are never there); a routine in trial is a card:
    `superexec` never presses it. `why`: `unknown` (no such task), `routine` (no such routine, an archived one, or steps that are not the board's)."""
    task, name = item.get("task"), item.get("name")
    out: Dict[str, Any] = {"kind": "routine", "task": task if isinstance(task, str) else "", "name": name if isinstance(name, str) else "", "ok": False}
    if row_of(rows, task) is None:
        return dict(out, why="unknown")
    steps = item.get("steps")
    if item.get("missing") or item.get("trial") is not True or not out["name"] or not isinstance(steps, list) or not 2 <= len(steps) <= 5 or not all(isinstance(one, str) and one in BOARD_ACTIONS for one in steps):
        return dict(out, why="routine")
    return dict(out, steps=list(steps), trial=True, ok=True)


def check(raw_items: Optional[List[Any]], rows: Any, served_actions: Optional[Any] = None, max_checks: int = MAX_CHECKS) -> List[Dict[str, Any]]:
    """The proposals of one answer (see the head). What cannot be judged is not ok."""
    if raw_items is None:
        return []
    if not isinstance(raw_items, list) or len(raw_items) > MAX_ITEMS or not isinstance(rows, list):
        return [dict(BAD)]
    found: List[Dict[str, Any]] = []
    for item in raw_items:
        kind = item.get("kind") if isinstance(item, dict) else None
        if kind is None and isinstance(item, dict) and item.get("do") == "follow":
            kind = "follow"
        try:
            if kind == "action":
                found.append(action_of(item, rows, served_actions, max_checks))
            elif kind == "send":
                found.append(send_of(item, rows))
            elif kind == "reopen":
                found.append(reopen_of(item, rows, max_checks))
            elif kind == "new":
                found.append(new_of(item, rows))
            elif kind == "pick":
                found.append(pick_of(item, rows))
            elif kind == "follow":
                found.append(follow_of(item, rows))
            elif kind == "routine":
                found.append(routine_of(item, rows))
            else:
                found.append(dict(BAD))
        except Exception:  # noqa: BLE001 - an item that cannot be judged does not pass
            found.append(dict(BAD))
    return found
