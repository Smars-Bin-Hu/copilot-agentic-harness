"""What the board may do itself for one finished turn of the super agent (1.9). The agent only proposes (`superact`); this module decides, for each proposal, whether the board presses the button (`do`) or the person does (`card`).
A pure function: it reads no file, starts no thread and writes nothing. The caller runs the calls it returns, one `cid` each, and keeps the journal.

  decide(kind, words, raw_items, rows, served, turn_id, picked=None, facts=None, max_checks=5, offset=0) -> [entry]
          `kind`: the turn's kind (`ask`, `summary`, ...). `words`: what the person typed this turn. `raw_items`: what `superact.split` returned. `rows`, `served`: as `superact.check` takes them.
          `picked`: `{ref, task}` when the person pressed a candidate button. `offset`: the index of the first item, so a later call for the remaining items keeps the numbers (and the cids).
          `facts`: what a row does not carry: `{"archive_to": <remembered archive folder, "" if none>, "reopen": {<task>: {"mode": same | new | refused, "round": int}}}`. A row of `taskboard` has `row["reopen"]` itself; `facts["reopen"]` wins. Missing means unknown, and unknown is a card.
  entry   `{n, cid, proposal, verdict, why, calls}`. `cid`: `c-` + 16 hex of SHA-256 of `super:<turn_id>:<n>`. `proposal`: the checked proposal. `calls`: only for `do`: `[{path, body}]` in order, as Table B of the inventory gives them.
          A call with `"wait": "unpaused"` must be followed only when the task is no longer paused (the send after a `resume`).
  verdict `do` (the board presses), `card` (valid, the person presses), `wait` (not valid now; an earlier `do` of the same task in this call may make it valid: call `decide` again for it with fresh rows), `no` (not valid).

Five guards, all for `do`; a failing one is a `card`, never a guess: (1) the turn is `ask`; (2) the person named the task (`superbrief.named`, closed rows too for `archive`, `reopen` and `save report`; a button pick of this task whose `ref` is in the words; or a whole word of ALL_WORDS); (3) `superact.check` says ok now;
(4) the action is in CAN_PRESS; (5) for an action that changes a task's state, the words hold a word of that action (ACTION_WORDS) and hold no question (`is_question`: strict, a question beside an order is a card too). Then what the page would ask is answered, or the item is a card (see `dialog`). Words in a task's files never come in here: only `words` count.
"""

from __future__ import annotations

import hashlib
from typing import Any, Dict, List, Optional, Tuple

from . import superact, superbrief, superview

CAN_PRESS = ("send", "reopen", "steer", "stop", "pause", "resume", "close", "archive", "accept", "autorun off", "review set", "retry", "compact", "rename", "task link", "dismiss action", "save report")
# Card only (a typed code, the person's own decision, or a new task): approve-plan, confirm-req, approve-promote, approve-action, recover, review extend, review waive, review dismiss, autorun on, task allow, confirm, new, pick.
NEEDS_WORD = tuple(name for name in CAN_PRESS if name not in ("send", "steer"))  # they put the person's own words in front of a task; the rest change its state
CLOSED_ACTIONS = ("archive", "reopen", "save report")  # these name a closed task
ALL_WORDS = ("all", "every", "everything", "全部", "所有")
# With "all", stop, pause, resume, retry and autorun off go to every task the action fits: no limit.
ALL_GROUP = ("accept", "close", "archive", "reopen", "save report", "send", "steer")  # with "all" on this many tasks or more they are cards
ALL_GROUP_MIN = 3
ALL_TEXT = ("send", "steer")  # their text is written by the agent: a task named only by "all" gets one only by the person's press, however few tasks there are
AFTER = {"archive": ("accept", "close"), "pause": ("stop",)}  # an item that may wait for an earlier `do` of the same task
QUESTION_STARTS = ("did", "is", "has", "have", "whether", "are", "does", "do", "should", "shall", "was", "were", "what", "why", "how", "when", "which", "who")  # not can / could / would / will: "can you archive A" is an order
QUESTION_ENDS = ("?", "？", "吗", "么", "没有")
QUESTION_MARKS = ("?", "？", "吗", "是不是", "要不要", "能不能", "可不可以", "该不该", "有没有", "了没", "是否", "为什么", "怎么", "什么时候", "哪个", "哪些", "多少")  # anywhere in the words: the person is asking or weighing, not ordering
CLOSE_REASON = 500  # characters of a close reason (`Board.close` cuts there)
HELD_WAITS = ("outbox",)

# English entries are the start of a word (`archiv` takes archive, archived, archiving); other entries are found anywhere in the words.
# Only words that mean the action: `check`, `again`, `hold`, `title`, `不要` are in many sentences that order nothing, so they are not here. A missing word costs the person one press of a card.
ACTION_WORDS = {
    "reopen": ("reopen", "re-open", "重开", "重新打开", "重新开"),
    "stop": ("stop", "halt", "interrupt", "停"),
    "pause": ("paus", "aside", "暂停", "放一边", "搁置"),
    "resume": ("resum", "unpaus", "continue", "恢复", "继续"),
    "close": ("clos", "关闭", "关掉", "关了"),
    "archive": ("archiv", "归档"),
    "accept": ("accept", "收下", "验收", "接受"),
    "autorun off": ("autorun", "auto-run", "自动运行", "自动跑"),
    "review set": ("review", "checks", "检查", "评审"),  # `checks` (the board's own word for them), not `check`: "check how A is doing" asks for none
    "retry": ("retry", "重试", "再试"),
    "compact": ("compact", "压缩"),
    "rename": ("renam", "retitle", "改名", "重命名", "改标题"),
    "task link": ("link", "关联", "链接", "挂上", "挂到"),
    "save report": ("report", "报告"),
    "dismiss action": ("dismiss", "reject", "deny", "拒绝", "驳回"),
}

# The `why` of a `card`, `wait` or `no`. A `no` carries the `why` of `superact.check` (unknown, kind, state, n, text, title, ref, checks, fields, empty, long, closed, open, bad, ...), except `reopen-refused` and `bad`.
WHY = {
    "kind": "the turn is not an `ask`",
    "not-pressable": "the action is a card only: a typed code, the person's own decision, or a new task",
    "not-named": "the person's words do not name this task",
    "no-word": "the words hold no word for this action",
    "question": "the words are a question",
    "all-group": "with \"all\": a message the agent wrote, or this action on 3 or more tasks, is one card for the group",
    "held": "the task has held calls that wait for the person's word",
    "todo": "steps of TODO.md are left; the page asks what to do",
    "no-folder": "no archive folder is remembered",
    "reopen-new": "the reopen would open a new round",
    "reopen-unknown": "how the reopen would go is not known",
    "reopen-refused": "the board refuses the reopen",
    "working": "the task's chat works; the page asks before putting it aside",
    "words": "the person's own words are needed for the answer and are empty or too long",
    "codes": "the held calls are not known",
    "pick": "the agent asks which task is meant; the person picks",
    "after": "waits for an earlier step of the same task in this turn",
    "doubt": "the item could not be judged",
}


def cid_of(turn_id: Any, n: int) -> str:
    return "c-" + hashlib.sha256(f"super:{turn_id}:{n}".encode("utf-8")).hexdigest()[:16]


def tokens(text: str) -> List[str]:
    return [token.strip(".-_") for token in superbrief.WORD.findall(text.lower())]


def has_word(text: str, entries: Tuple[str, ...]) -> bool:
    """Is one of `entries` in the text: an ASCII entry at the start of a word, any other entry anywhere."""
    low, found = text.lower(), tokens(text)
    return any((one.isascii() and any(token.startswith(one) for token in found)) or (not one.isascii() and one in low) for one in entries)


def all_said(text: str) -> bool:
    low, found = text.lower(), tokens(text)
    return any((one.isascii() and one in found) or (not one.isascii() and one in low) for one in ALL_WORDS)


def is_question(text: str) -> bool:
    flat = text.strip()
    if not flat:
        return False
    first = tokens(flat)[:1]
    return flat.rstrip(" .!。！…").endswith(QUESTION_ENDS) or flat.endswith(QUESTION_ENDS) or any(mark in flat for mark in QUESTION_MARKS) or bool(first and first[0] in QUESTION_STARTS)


def key_of(proposal: Dict[str, Any]) -> str:
    return str(proposal.get("action") if proposal.get("kind") == "action" else proposal.get("kind"))


def reopen_mode(row: Dict[str, Any], facts: Dict[str, Any]) -> Tuple[str, Any]:
    """(mode, round) of the reopen of a closed row: `same`, `new`, `refused`, or `""` when it is not known."""
    given = facts.get("reopen")
    found = given.get(superview.name_of(row)) if isinstance(given, dict) else None
    if not isinstance(found, dict):
        found = row.get("reopen")
    if not isinstance(found, dict) or found.get("mode") not in ("same", "new", "refused"):
        return "", None
    return str(found["mode"]), found.get("round")


def held_codes(row: Dict[str, Any]) -> List[str]:
    found = row.get("super")
    calls = found.get("calls") if isinstance(found, dict) else None
    return [str(call["code"]) for call in calls if isinstance(call, dict) and isinstance(call.get("code"), str) and call["code"]] if isinstance(calls, list) else []


def has_held(row: Dict[str, Any]) -> bool:
    found = row.get("super")
    calls = found.get("calls") if isinstance(found, dict) else None
    return bool(calls) or row.get("waiting_why") in HELD_WAITS


def works(row: Dict[str, Any]) -> bool:
    chat = row.get("chat") if isinstance(row.get("chat"), dict) else {}
    return row.get("state") == "working" or row.get("active") is True or chat.get("state") in ("busy", "working")


OWN_WORDS = ("question", "asking", "stopped")  # the chat waits for the person's answer: in its ask tool as the host tells it (`question`), as the hook marked it (`asking`: the row says this while the
# link has not seen the request), or after it stopped. `superdirect.send` then says the text to the chat as the answer, whatever the row says: it must be the person's own words


def put(task: str, path: str, **body: Any) -> Dict[str, Any]:
    return {"path": path, "body": dict(body, task=task)}


def act_call(task: str, action: str, **more: Any) -> Dict[str, Any]:
    return put(task, "/api/act", action=action, step="act", **more)


def calls_of(key: str, proposal: Dict[str, Any], row: Dict[str, Any], words: str, facts: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The calls the page would send for this proposal (Table B of the inventory). The caller has checked that it may press."""
    task = proposal["task"]
    if key == "send":
        text = words.strip() if row.get("waiting_why") in OWN_WORDS else proposal["text"]  # the answer to the task's own question is the person's own words
        body: Dict[str, Any] = {"text": text}
        if proposal.get("new_chat") is True:
            body["new_chat"] = True
        first = [dict(act_call(task, "resume"), wait="unpaused")] if row.get("paused_since") else []
        return first + [put(task, "/api/super/send", **body)]
    if key == "reopen":
        mode, number = reopen_mode(row, facts)
        body = {"text": proposal["text"]}
        if "checks" in proposal:
            body["checks"] = proposal["checks"]
        if mode:
            body["seen"] = {"mode": mode, "round": number}
        return [put(task, "/api/super/send", **body)]
    if key == "steer":
        return [put(task, "/api/steer", text=proposal["text"], lang="")]
    if key == "stop":
        return [put(task, "/api/stop")]
    if key in ("pause", "resume", "accept"):
        return [act_call(task, key)]
    if key == "close":
        return [put(task, "/api/close", reason=words.strip()[:CLOSE_REASON])]
    if key == "archive":
        return [{"path": "/api/archive", "body": {"tasks": [task], "to": str(facts.get("archive_to") or ""), "remember": False, "step": "act"}}]
    if key == "autorun off":
        return [put(task, "/api/autorun/stop")]
    if key == "review set":
        return [act_call(task, "review set", n=proposal["n"])]
    if key == "retry":
        return [put(task, "/api/resume")]
    if key == "compact":
        return [put(task, "/api/compact")]
    if key == "rename":
        return [put(task, "/api/title", title=proposal["title"])]
    if key == "task link":
        return [act_call(task, "task link", env=proposal["ref"], runner="on")]
    if key == "save report":
        return [put(task, "/api/report/save")]
    if key == "dismiss action":
        return [act_call(task, "dismiss action", code=code, reason="", note="") for code in held_codes(row)]
    return []


def dialog(key: str, proposal: Dict[str, Any], row: Dict[str, Any], words: str, facts: Dict[str, Any]) -> Tuple[str, str]:
    """What the page would ask before this action, and code cannot answer: ("card", why). A refused reopen is ("no", why). ("", "") when nothing stands in the way."""
    if key in ("accept", "close") and has_held(row):
        return "card", "held"
    if key == "close" and row.get("todo_left") not in (None, 0):
        return "card", "todo"
    if key == "archive" and not str(facts.get("archive_to") or "").strip():
        return "card", "no-folder"
    if key == "reopen":
        mode, _number = reopen_mode(row, facts)
        if mode == "refused":
            return "no", "reopen-refused"
        if not mode:
            return "card", "reopen-unknown"
        if mode == "new" and not proposal.get("checks"):  # checks above 0 do not reopen: the task stays closed
            return "card", "reopen-new"
    if key == "pause" and works(row):
        return "card", "working"
    if key == "send" and row.get("waiting_why") in OWN_WORDS and not 0 < len(words.strip()) <= superact.MAX_SEND:
        return "card", "words"
    if key == "dismiss action" and not held_codes(row):
        return "card", "codes"
    return "", ""


def guard(kind: str, key: str, proposal: Dict[str, Any], words: str, rows: List[Dict[str, Any]], picked: Any, said_all: bool) -> Tuple[str, bool]:
    """The first guard that fails, as its `why` ("" when all pass), and whether the task is named only by "all"."""
    if kind != "ask":
        return "kind", False
    if key not in CAN_PRESS:
        return "not-pressable", False
    task = proposal["task"]
    pool = rows if key in CLOSED_ACTIONS else [row for row in rows if isinstance(row, dict) and row.get("status") == "open"]
    by_name = any(superview.name_of(row) == task for row in superbrief.named(words, pool))
    by_pick = isinstance(picked, dict) and picked.get("task") == task and isinstance(picked.get("ref"), str) and bool(picked["ref"]) and picked["ref"].lower() in words.lower()
    if not by_name and not by_pick and not said_all:
        return "not-named", False
    if key in NEEDS_WORD:
        if not has_word(words, ACTION_WORDS[key]):
            return "no-word", False
        if is_question(words):
            return "question", False
    return "", said_all and not by_name and not by_pick


def judge(kind: str, words: str, proposal: Dict[str, Any], rows: List[Dict[str, Any]], picked: Any, facts: Dict[str, Any], said_all: bool) -> Dict[str, Any]:
    """The first verdict of one item, before the group and wait rules: {verdict, why, calls, key, via_all, ready} (`ready`: all guards pass, so an earlier step may make a `no` valid)."""
    key = key_of(proposal)
    out: Dict[str, Any] = {"verdict": "card", "why": "", "calls": [], "key": key, "via_all": False, "ready": False}
    if proposal.get("kind") == "bad":
        return dict(out, verdict="no", why="bad")
    if key == "pick":
        return dict(out, verdict="card", why="pick") if proposal.get("ok") else dict(out, verdict="no", why=str(proposal.get("why") or "bad"))
    failed, via_all = guard(kind, key, proposal, words, rows, picked, said_all)
    out["via_all"] = via_all
    if proposal.get("ok") is not True:
        return dict(out, verdict="no", why=str(proposal.get("why") or "bad"), ready=not failed)
    if failed:
        return dict(out, why=failed)
    row = superact.row_of(rows, proposal.get("task"))
    if row is None or not proposal.get("task"):
        return dict(out, why="doubt")
    verdict, why = dialog(key, proposal, row, words, facts)
    if verdict:
        return dict(out, verdict=verdict, why=why, ready=why == "working")
    return dict(out, verdict="do", calls=calls_of(key, proposal, row, words, facts), ready=True)


def decide(kind: str, words: Any, raw_items: Optional[List[Any]], rows: Any, served: Optional[Any], turn_id: Any, picked: Optional[Dict[str, Any]] = None, facts: Optional[Dict[str, Any]] = None,
           max_checks: int = superact.MAX_CHECKS, offset: int = 0) -> List[Dict[str, Any]]:
    """One entry for each raw item, in order (see the head). Never raises; an item that cannot be judged is a card."""
    if not isinstance(raw_items, list):
        return []
    text = words if isinstance(words, str) else ""
    board = [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    given = facts if isinstance(facts, dict) else {}
    said_all = all_said(text)
    too_many = len(raw_items) > superact.MAX_ITEMS
    firsts: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
    for item in raw_items:
        try:
            proposal = dict(superact.BAD) if too_many else superact.check([item], board, served, max_checks)[0]
            firsts.append((proposal, judge(kind, text, proposal, board, picked, given, said_all)))
        except Exception:  # noqa: BLE001 - an item that cannot be judged does not pass
            firsts.append((dict(superact.BAD), {"verdict": "card", "why": "doubt", "calls": [], "key": "bad", "via_all": False, "ready": False}))
    counts: Dict[str, int] = {}
    for _proposal, found in firsts:
        if found["verdict"] == "do" and found["via_all"] and found["key"] in ALL_GROUP:
            counts[found["key"]] = counts.get(found["key"], 0) + 1
    entries: List[Dict[str, Any]] = []
    pressed: Dict[str, List[str]] = {}  # task -> actions the board presses in this call, in order
    for index, (proposal, found) in enumerate(firsts):
        verdict, why, calls = found["verdict"], found["why"], found["calls"]
        task = str(proposal.get("task") or "")
        if verdict == "do" and found["via_all"] and (found["key"] in ALL_TEXT or counts.get(found["key"], 0) >= ALL_GROUP_MIN):
            verdict, why, calls = "card", "all-group", []
        elif found["ready"] and found["key"] in AFTER and any(one in AFTER[found["key"]] for one in pressed.get(task, [])) and (verdict == "no" or why == "working"):
            verdict, why, calls = "wait", "after", []
        if verdict == "do":
            pressed.setdefault(task, []).append(found["key"])
        n = offset + index
        entries.append({"n": n, "cid": cid_of(turn_id, n), "proposal": proposal, "verdict": verdict, "why": why, "calls": calls})
    return entries
