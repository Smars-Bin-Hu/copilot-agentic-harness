"""The super agent view (1.8.1): what waits for the person across all open tasks, as a list of short items, from the rows the board already computed (`BoardServer.rows()`). A pure function: no file, no model, no text of its own.

Order of `items`: three groups, then the longest wait first inside a group (`waited_s`, then `since`; a wait with no time goes last, then board order).
1. blocks running work: the chat asks or waits for a tool confirmation (`confirm`, `question`, `asking`), a held outside call (`outbox`), autorun that stopped (`autorun`);
2. decisions: `req`, `plan`, `promote`, `review`, `recover`, `accept`;
3. the rest (hand-offs, `commit`, `stopped`, `cancelled`).
Aging (1.8.4): `build(result, age_up)` moves an item that has waited `age_up` seconds or more up one group (group 1 joins group 0, group 2 joins group 1), so held calls cannot starve the decisions; the item says `aged: true`. The order inside a group stays the longest wait first. `age_up=None` is no aging (the order above).
`go-*` marks (1.9.2, U8): an item of group 3 like the list's "Waits": the board sends the go-on itself, and the mark is still there only when that did not work, so its button (`send`) is the person's. The rows come held (`tasklife.hold_while_working`, 1.8.49): while the agent works, only what holds it (a tool to allow, a question, a held call) is a wait.
A row has one `waiting_why`, so a task has at most one item of its own wait (1.9.10: and one more of the kind `propose` for each task its agent proposed and the person has not answered). A closed task is left out; a task put aside waits for nothing.

1.8.4: two items that are not waits of the task's own. `error` (group 0): the chat's last turn ended in an error and the row waits as `stopped` or for nothing; it takes the place of that wait; `resumable` says whether Try again can run it. `stuck` (group 0): the chat runs a turn and the session log
has been quiet for `board.stuck_seconds`; `idle_s` is the quiet, and its actions are `steer` and `stop`, the actions of the mate menu. A task that waits for the person for another reason is not stuck: its item is that wait.
The more an item says (`calls` of `outbox`, `question` of `asking`, `deliver` of `accept`) and the two above are facts the caller puts on the rows before `build`: `row["super"]` (`superfacts.put`, which reads the task folders and the logs). `build` stays a pure function of the rows; with no `row["super"]` it gives
the items of 1.8.3 and no more.
1.9.2 (U8): the state of a task is the row's own (`state`, `state_why`, `state_v`, `working_since`, put by `Board.show_row`; `tasklife.view_state` for a row that has none), never worked out again here. `stuck` and `error` come from it (a stuck turn is `state_why` "stuck"), so a list of rows with no `row["super"]` gives them too (the digest of the Super agent builds from such rows). A mate says `row_state`, `state_why`, `state_v` and `working_since` of its row; its old `state` (`you`, `work`, `start`, `idle`, `error`, `stuck`) stays until the page reads the new fields. `status` says `resting` (quiet, no session, paused: what the old "idle" group held), `paused` (only those put aside: the list's Paused filter counts the same), `quiet` and `unheld`; `idle` is kept as `resting`.
`status` also says `oldest_s` (the longest wait among the items, or None), `stuck` and `error` (how many items are of that kind). A mate is `stuck` or `error` when it has such an item, else `you` (it has another), `work` or `idle`; `status.waiting` counts the `you` mates.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from . import mdtree, taskboard, tasklife

BLOCKS = ("confirm", "question", "auth", "asking", "outbox", "autorun", "error", "stuck")
DECISIONS = ("req", "plan", "promote", "review", "recover", "accept", "propose")
ANSWERS = {name for names in taskboard.ACTIONS_BY_WAIT.values() for name in names} | {"confirm", "question", "send", "answer", "accept", "review dismiss"}  # the actions that answer a wait; pause, close, steer and the like stay on the task page


def group_of(why: str) -> int:
    return 0 if why in BLOCKS else 1 if why in DECISIONS else 2


def name_of(row: Dict[str, Any]) -> str:
    """The task's short name (the folder name), as the page shows it and `/task/<name>` takes it; `task` of a row is its path."""
    return str(row.get("name") or row["task"])


CHAT_ACTIONS = ("steer", "stop")  # what a person may do to a chat that runs: the mate menu's two calls


def kind_of(row: Dict[str, Any]) -> str:
    """`stuck` or `error` when the row's state says so (U8: the state decides, `row["super"]` only adds words), else the kind `row["super"]` names (a hand-made row), else empty. An error takes the place of a wait only when
    the row waits for nothing or for `stopped`; a chat in error that waits for something else keeps that wait as its item (its mate is red all the same)."""
    state, why = tasklife.view_state(row)
    if why == "stuck":
        return "stuck"
    if state == "error" and str(row.get("waiting_why") or "") in ("", "stopped"):
        return "error"
    facts = row.get("super") if isinstance(row.get("super"), dict) else {}
    return str(facts.get("kind") or "") if facts.get("kind") in ("error", "stuck") and "state_why" not in row else ""


def item_of(row: Dict[str, Any]) -> Dict[str, Any]:
    """The item of the row's wait, or, when the row's state says the chat failed or is stuck, that item (an `error` takes the place of `stopped`)."""
    facts = row.get("super") if isinstance(row.get("super"), dict) else {}
    why, since = str(row.get("waiting_why") or ""), str(row.get("waiting_since") or "")
    kind = kind_of(row)
    if kind in ("error", "stuck"):
        why = kind
        idle_at, idle_s = facts.get("idle_at") or row.get("idle_at"), facts.get("idle_s") if facts.get("idle_s") is not None else row.get("idle_s")  # the stuck turn's quiet: the row's own (the same for every reader), else the facts'
        since = str(idle_at or since) if kind == "stuck" or not since else since  # an error keeps the time the row waits since; with none, the time of the last hook call
        wanted = CHAT_ACTIONS if kind == "stuck" else None
        waited = idle_s if kind == "stuck" or row.get("waited_s") is None else row.get("waited_s")
        item = {"id": f"{name_of(row)}|{why}|{since}", "task": name_of(row), "label": str(row.get("title") or ""), "why": why, "since": since, "waited_s": waited, "title": facts.get("title") or "", "detail": facts.get("detail") or "",
                "actions": [dict(action) for action in row.get("actions") or [] if action.get("action") in (wanted or ANSWERS)]}
        if kind == "error":
            item["resumable"] = bool(facts.get("resumable"))
        else:
            item["idle_s"] = idle_s
        return item
    item = {
        "id": f"{name_of(row)}|{why}|{since}", "task": name_of(row), "label": str(row.get("title") or ""), "why": why, "since": since, "waited_s": row.get("waited_s"), "promoted": str(row.get("promoted_wait") or ""), "stopping": why == "cancelled" and row.get("waiting_kind") == "stopping",
        "title": row.get("waiting") or "", "detail": row.get("waiting_tip") or "",
        "actions": [dict(action) for action in row.get("actions") or [] if action.get("action") in ANSWERS or (why == "autorun" and action.get("action") == "autorun on")],  # a stopped autorun may be started again from its card; no other wait offers it
    }
    if why == "outbox" and "calls" in facts:
        item["calls"] = [dict(call) for call in facts["calls"] if isinstance(call, dict)]
    elif why == "asking" and facts.get("question"):
        item["question"] = mdtree.drawn({"message": str(facts["question"].get("message") or ""), "options": list(facts["question"].get("options") or [])}, "message", breaks=True)
    elif why == "accept" and facts.get("deliver"):
        item["deliver"] = mdtree.drawn(dict(facts["deliver"]), "summary", breaks=True)
    return item


def proposals_of(row: Dict[str, Any]) -> List[Dict[str, Any]]:
    """1.9.10: the items of the open proposals of a row (`row["super"]["proposals"]`, put by `superfacts`): a task the agent proposes, for the person to Start or Dismiss. A proposal is not the task's own wait: the
    task may work or wait for something else, and each proposal is an item. `id` carries the proposal's id (a task may have several, each with the time it was made as its `since`)."""
    facts = row.get("super") if isinstance(row.get("super"), dict) else {}
    out = []
    for one in facts.get("proposals") or []:
        if not isinstance(one, dict) or not one.get("id"):
            continue
        out.append({"id": f"{name_of(row)}|propose|{one['id']}", "task": name_of(row), "label": str(row.get("title") or ""), "why": "propose", "since": str(one.get("at") or ""), "waited_s": one.get("waited_s"), "promoted": "",
                    "title": str(one.get("text") or ""), "detail": "", "actions": [],  # the why is on the card itself (super.js), not a second time under Details
                    "propose": mdtree.drawn({key: str(one.get(key) or "") for key in ("id", "name", "kind", "from", "text", "why")}, breaks=True)})
    return out


def counts(row: Dict[str, Any]) -> bool:
    """Does this row have an item? A wait of its own (a `go-*` mark too: its button is the person's, U8), not put aside, or an error or stuck chat."""
    if row.get("paused_since"):
        return False
    why = str(row.get("waiting_why") or "")
    return bool(kind_of(row) or (why and (not why.startswith("go-") or tasklife.view_state(row)[0] == "waiting")))  # a `go-*` mark of a row that works is the turn's to answer


def is_aged(item: Dict[str, Any], age_up: Optional[int]) -> bool:
    """Has the item waited `age_up` seconds or more, and is it above the top group to move up from? None: no aging."""
    waited = item.get("waited_s")
    return age_up is not None and isinstance(waited, (int, float)) and waited >= age_up and group_of(item["why"]) > 0


def order_key(entry: Tuple[int, Dict[str, Any]], age_up: Optional[int] = None) -> Tuple[Any, ...]:
    index, item = entry
    waited = item["waited_s"]
    return (group_of(item["why"]) - (1 if is_aged(item, age_up) else 0), waited is None, -(waited or 0), item["since"], index)


def build(result: Dict[str, Any], age_up: Optional[int] = None) -> Dict[str, Any]:
    """`result`: what `BoardServer.rows()` returns; `age_up`: seconds after which an item moves up one group (None: no aging). Returns `status`, `mates` (one per open task, in board order) and `items`."""
    open_rows = [row for row in result.get("rows") or [] if row.get("status") == "open"]
    wanted = [(index, item_of(row)) for index, row in enumerate(open_rows) if counts(row)]
    wanted += [(index, item) for index, row in enumerate(open_rows) for item in proposals_of(row)]  # 1.9.10: a proposal is an item of its own, beside the task's wait
    found = sorted(wanted, key=lambda entry: order_key(entry, age_up))
    for _index, item in found:
        if is_aged(item, age_up):
            item["aged"] = True
    items = [item for _index, item in found]
    per_task: Dict[str, int] = {}
    kinds: Dict[str, str] = {}
    for item in items:
        per_task[item["task"]] = per_task.get(item["task"], 0) + 1
        if item["why"] in ("error", "stuck"):
            kinds[item["task"]] = item["why"]
    mates: List[Dict[str, Any]] = []
    for row in open_rows:
        count = per_task.get(name_of(row), 0)
        starting = row.get("starting") if isinstance(row.get("starting"), dict) else None
        row_state, state_why = tasklife.view_state(row)
        state = kinds.get(name_of(row)) or ("error" if row_state == "error" else "you" if count else "start" if starting and not starting.get("late") else "work" if row_state == "working" else "idle")  # error (1.8.5): the chat failed while the task waited for something: red, not "you"  # start (1.8.5): the board sent something, the agent is not seen to work yet
        mate = {"task": name_of(row), "label": str(row.get("title") or ""), "kind": row.get("kind") or "", "state": state, "count": count,
                "row_state": row_state, "state_why": state_why, "state_v": row.get("state_v"), "working_since": str(row.get("working_since") or "")}  # 1.9.2 (U8): the row's own words; `state` is the old name, kept until the page reads these
        if starting:
            mate["starting"] = dict(starting)
        mates.append(mate)
    tally = [mate["state"] for mate in mates]
    kept = [mate["row_state"] for mate in mates]
    waited = [item["waited_s"] for item in items if isinstance(item["waited_s"], (int, float))]
    status = {"watching": len(mates), "working": tally.count("work") + tally.count("start"), "waiting": tally.count("you"), "idle": tally.count("idle"), "as_of": result.get("as_of") or "",
              "oldest_s": max(waited) if waited else None, "stuck": sum(1 for item in items if item["why"] == "stuck"), "error": tally.count("error"),
              "resting": tally.count("idle"), "paused": kept.count("paused"), "quiet": sum(1 for mate in mates if mate["state"] == "idle" and mate["row_state"] == "quiet"), "unheld": sum(1 for mate in mates if mate["state"] == "idle" and mate["row_state"] == "unheld")}  # 1.9.2 (U8): `resting` is what the "idle" group held (quiet, no session, paused); `paused` alone is what the list's Paused filter counts  # an avatar in error counts, also one whose card waits for something else (real run 2026-11-29: a chat in error with an `asking` card made the header say "nothing waits")
    return {"status": status, "mates": mates, "items": items}


def handed_of(rows: Any) -> List[Dict[str, Any]]:
    """1.8.50: the closed tasks just handed to an agent (Reopen and hand to the agent, checks after the close: `row.starting` of `Board.settle`), as "being created" items of the strip
    (`{name, kind, since, stage, stage_since, slow, error, warn}`), so the view shows the turning circle and the time until the agent opens the task. A pure function."""
    out = []
    for row in rows if isinstance(rows, list) else []:
        starting = row.get("starting") if isinstance(row, dict) and row.get("status") == "closed" else None
        if isinstance(starting, dict) and starting.get("what") in ("reopen", "after") and not starting.get("late"):
            out.append({"name": name_of(row), "kind": str(row.get("kind") or ""), "since": str(starting.get("since") or ""), "stage": str(starting.get("stage") or "asking"),
                        "stage_since": str(starting.get("since") or ""), "slow": False, "error": "", "warn": ""})
    return out


def closed_of(rows: Any, limit: Optional[int] = None) -> List[Dict[str, Any]]:
    """The closed tasks of the board's rows, newest first (by `closed_at`, else `updated_at`): `{task, kind, closed_at, title}`. The rows hold at most `closed_shown` of them (the board cuts them), so the list is as long as the board's own; `limit` only cuts it more. A pure function; what is not a row is left out."""
    found = [row for row in rows if isinstance(row, dict) and row.get("status") == "closed" and row.get("task")] if isinstance(rows, list) else []
    found.sort(key=lambda row: str(row.get("closed_at") or row.get("updated_at") or ""), reverse=True)
    return [{"task": name_of(row), "kind": str(row.get("kind") or ""), "closed_at": str(row.get("closed_at") or row.get("updated_at") or ""), "title": str(row.get("title") or ""),
             "reopen": row.get("reopen") if isinstance(row.get("reopen"), dict) else None} for row in (found if limit is None else found[:limit])]  # 1.8.21: the mode mark of the Closed list
