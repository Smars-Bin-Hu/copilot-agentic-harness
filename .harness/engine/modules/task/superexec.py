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
import json
import re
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
WORDS_MAX = 2000  # characters of the words that are cut into parts
CLAUSE_CUT = re.compile(r"[,;!?，；！？。\n]+|\.(?=\s|$)|\s+(?:then|but|also)\s+|然后|并且|但是|另外")  # one pass, no nested repeat; not "and" / 和: "pause alpha and beta" is one part
NEG_TOKENS = ("don't", "dont", "never", "not", "nothing", "no", "nope", "nah", "skip", "ignore")  # "no" as a whole word ("no need")
NEG_PHRASES = ("n't", "取消", "无须", "无需", "不需要", "don't", "don\u2019t", "dont ", "do not", "no need", "不要", "不用", "无需", "不必", "先不", "没必要", "别动", "别把", "别再", "别关", "别停", "别归档", "别发")
SEND_WORDS = ("tell", "ask", "send", "say", "reply", "answer", "let", "have", "告诉", "让", "叫", "问", "回复", "回答", "说", "跟", "转告", "发给")
STEER_WORDS = ("steer", "redirect", "instead", "switch", "change", "改成", "改为", "转向", "纠正", "插话", "换成")
OFF_WORDS = ("off", "stop", "disable", "end", "关", "停")  # "autorun off" needs one of them: "turn autorun on" must not turn it off
SAVE_WORDS = ("save", "keep", "store", "export", "write", "存", "保存", "导出", "留")  # "save report" needs one of them: "the report is wrong" orders nothing
DOUBT_TOKENS = ("if", "once", "when", "whenever", "after", "later", "until", "unless", "before", "except", "besides", "excluding", "instead", "actually", "maybe", "might", "already", "alone", "why", "otherwise", "wait", "cancel", "leave", "tomorrow", "tonight", "eventually", "someday", "remember", "because", "since")
DOUBT_PHRASES = ("all but", "不包括", "明天", "下周", "昨天", "被", "不了", "no wait", "too early", "too soon", "but not", "other than", "never mind", "hold on", "hold off", "rather than", "如果", "要是", "假如", "万一", "等到", "之后", "以后", "再说", "除了", "除外", "不对", "算了", "可能", "也许", "已经", "太早", "先别", "回头", "晚点", "过会")
BIE = "别"  # "don't" in Chinese when the next character is not one of BIE_NOT
BIE_NOT = ("的", "人", "处")  # "other", "others", "elsewhere"
WAIT_THEN = ("等", "再")  # "wait for ... then ..." in Chinese: a later time
ALL_ZH = ("全部", "所有")  # with the action in the same part, every task
NO_CHECKS = ("no checks", "without checks", "不要检查", "不检查", "关掉检查")  # "set the checks to 0" said in words
HEAD = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}\s*[:：]")  # "orders-count-check: yes ..." (a name, then a colon) is a message to that task
CLOSE_REASON = 500  # characters of a close reason (`Board.close` cuts there)
HELD_WAITS = ("outbox",)

# English entries are the start of a word (`archiv` takes archive, archived, archiving); other entries are found anywhere in the words.
# Only words that mean the action: `check`, `again`, `hold`, `title`, `不要` are in many sentences that order nothing, so they are not here. A missing word costs the person one press of a card.
ACTION_WORDS = {
    "reopen": ("reopen", "re-open", "重开", "重新打开", "重新开"),
    "stop": ("stop", "halt", "interrupt", "停下", "停掉", "停止", "叫停", "停一下"),  # not the one-character "stop" alone: it is inside the word for pause
    "pause": ("paus", "aside", "暂停", "放一边", "搁置"),
    "resume": ("resum", "unpaus", "continue", "恢复", "继续"),
    "close": ("clos", "关闭", "关掉", "关了", "关一下", "关上"),
    "archive": ("archiv", "归档"),
    "accept": ("accept", "收下", "验收", "接受"),
    "autorun off": ("autorun", "auto-run", "自动运行", "自动跑"),  # and a word of OFF_WORDS in the same part (`order_in`)
    "review set": ("review", "checks", "检查", "评审"),  # `checks` (the board's own word for them), not `check`: "check how A is doing" asks for none
    "retry": ("retry", "重试", "再试"),
    "compact": ("compact", "压缩"),
    "rename": ("renam", "retitle", "改名", "重命名", "改标题"),
    "task link": ("link", "关联", "链接", "挂上", "挂到"),
    "save report": ("report", "报告"),  # and a word of SAVE_WORDS in the same part (`order_in`)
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
    "negated": "the part of the words that names the task says not to (don't, never, no need, or the same in Chinese)",
    "param": "what the agent filled in (a ticket, a number of checks, a title) is not in the person's words",
    "new-chat": "a message in a new chat starts the task's chat again: the person presses",
    "doubt-words": "the words hold a condition, a later time, an exception, a change of mind or a guess",
    "paused": "the task is put aside; a message would resume it first",
    "after-close": "an earlier item of this turn accepts or closes the task; a message would open it again",
    "dup": "the same item twice in one answer",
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
    return flat.rstrip(" .!。！…").endswith(QUESTION_ENDS) or flat.endswith(QUESTION_ENDS) or any(mark in flat for mark in QUESTION_MARKS) or bool(first and first[0] in QUESTION_STARTS) or "why" in tokens(flat)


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


def clauses(text: str) -> List[str]:
    """The person's words cut into short parts at , ; . ! ? (also the Chinese ones), line ends, and "then / but / also" (然后 并且 但是 另外): an action counts only for a
    task named in the same part (review 2026-11-29: "accept alpha, close beta" must not close alpha). A dot inside a name (v1.2) does not cut. Bounded: WORDS_MAX characters."""
    cut = CLAUSE_CUT.split(text[:WORDS_MAX])
    return [part.strip() for part in cut if part and part.strip()]


LINK_WORDS = ("and", "&", "plus", "also", "all", "和", "以及", "跟", "还有")  # "accept A, B, C and all"
PRONOUNS = ("it", "them", "this", "that", "它", "它们", "这个", "那个")


def scoped(parts: List[str], pool: List[Dict[str, Any]]) -> List[Tuple[str, List[str]]]:
    """Each part with the tasks it is about: its own names; a part that holds only names (and "and") belongs to the part before ("accept A, B and C"); a part with no name
    but "it" / "them" / 它 is about the names of the part before ("accept A, then archive it")."""
    out: List[Tuple[str, List[str]]] = []
    for part in parts:
        names = names_in(part, pool)
        rest = [token for token in tokens(part) if token and token not in {name.lower() for name in names} and token not in LINK_WORDS]
        if names and not rest and out:
            text, before = out[-1]
            out[-1] = (text + ", " + part, before + [name for name in names if name not in before])
            continue
        if not names and out and (any(token in PRONOUNS for token in tokens(part)) or any(one in part for one in PRONOUNS if not one.isascii())):
            names = list(out[-1][1])
        out.append((part, names))
    return out


def negated(part: str) -> bool:
    """The part says not to: "don't", "do not", "never", "no need", 不要, 不用, 别 + a verb ... Then nothing in it is pressed."""
    low, found = part.lower(), tokens(part)
    plain_bie = any(low[at + 1:at + 2] not in BIE_NOT for at in range(len(low)) if low[at] == BIE)  # "don't" in Chinese, not "other"
    return any(one in found for one in NEG_TOKENS) or any(one in low for one in NEG_PHRASES) or plain_bie


def names_in(part: str, pool: List[Dict[str, Any]]) -> List[str]:
    """The tasks a part names (`superbrief.named`), with two changes: a word that only starts a name but is an action word or a word of "all" names nothing ("close" is not
    `closeout-notes`), and a name followed by a dot or a colon still counts."""
    names = {superview.name_of(row).lower() for row in pool}
    words_ok = []
    for token in superbrief.WORD.findall(part.lower()):
        token = token.strip(".:,;-_")
        if not token:
            continue
        if token not in names and (any(token.startswith(one) for entries in ACTION_WORDS.values() for one in entries if one.isascii()) or token in ALL_WORDS or token in SEND_WORDS or token in STEER_WORDS):
            continue
        words_ok.append(token)
    return [superview.name_of(row) for row in superbrief.named(" ".join(words_ok), pool)]


def order_in(part: str, key: str) -> bool:
    """The part orders this action: a word of it (an English word that starts with it but is past or ongoing, "stopped", "closing", is a report, not an order), and for
    `autorun off` a word of off, for `save report` a word of saving (review round 2, 2026-11-29: "turn autorun on" turned it off; "A's report is wrong" saved one)."""
    entries = ACTION_WORDS.get(key, ())
    found, low = tokens(part), part.lower()
    hit = any((one.isascii() and any(token.startswith(one) and len(token) - len(one) <= 2 and not token.endswith(("ed", "ing")) for token in found)) or (not one.isascii() and one in low) for one in entries)  # the word or a short form of it ("acceptance" is not "accept")
    if key == "autorun off":
        return hit and has_word(part, OFF_WORDS)
    if key == "save report":
        return hit and has_word(part, SAVE_WORDS)
    return hit


def doubtful(words: str) -> bool:
    """The words hold a condition, a later time, an exception, a change of mind or a guess ("once the tests pass", "except B", "actually, don't", 等…再, 除了, 算了): then
    nothing in them is pressed, every proposal is a card (review round 2, 2026-11-29). Too long to read whole: also a card."""
    if len(words) > WORDS_MAX:
        return True
    found, low = tokens(words), words.lower()
    return any(one in found for one in DOUBT_TOKENS) or any(one in low for one in DOUBT_PHRASES) or all(one in low for one in WAIT_THEN)


def all_in(part: str, key: str, words: str = "") -> bool:
    """The part means every task for this action: "all tasks", "all of them", "every task", "everything", "<action> all", 全部 / 所有 with the action in the same part.
    "run all the tests" does not (review 2026-11-29)."""
    low, found, whole = part.lower(), tokens(part), words
    words = ACTION_WORDS.get(key, ()) or (SEND_WORDS if key == "send" else STEER_WORDS if key == "steer" else ())
    if any(one in low for one in ALL_ZH):
        return has_word(part, words)
    if any(phrase in low for phrase in ("all tasks", "all the tasks", "all of them", "every task", "each task")) or "everything" in found:
        return has_word(whole or part, words)  # an explicit "every task" may stand apart from its verb ("turn off autorun everywhere, every task")
    for at, token in enumerate(found[:-1]):
        if found[at + 1] == "all" and any(token.startswith(one) for one in words if one.isascii()):
            return True
    return False


def param_said(key: str, proposal: Dict[str, Any], words: str) -> bool:
    """What the agent filled in is in the person's words: the ticket of a link, the number of checks, the new title (review 2026-11-29: they were taken as given)."""
    low = words.lower()
    if key == "task link":
        ref = str(proposal.get("ref") or "").lower()
        return bool(ref) and re.search(r"(?<![\w:])" + re.escape(ref) + r"(?![\w])", low) is not None  # the whole ticket, its type too: ado:1234 is not ado:12345 nor jira:1234
    if key == "review set":
        return str(proposal.get("n")) in tokens(words) or (proposal.get("n") == 0 and any(one in low for one in NO_CHECKS))
    if key == "rename":
        title = " ".join(str(proposal.get("title") or "").split()).lower()
        return len(title) >= 3 and title in " ".join(low.split())
    return True


def guard(kind: str, key: str, proposal: Dict[str, Any], words: str, rows: List[Dict[str, Any]], picked: Any, said_all: bool) -> Tuple[str, bool]:
    """The first guard that fails, as its `why` ("" when all pass), and whether the task is named only by "all". `said_all` is kept for the callers; "all" is judged per part here.
    An action counts only in a part of the words that names its task (by name, by the person's pick, or by "all") and holds a word of the action and no "not" (review 2026-11-29)."""
    if kind != "ask":
        return "kind", False
    if key not in CAN_PRESS:
        return "not-pressable", False
    task = proposal["task"]
    pool = rows if key in CLOSED_ACTIONS else [row for row in rows if isinstance(row, dict) and row.get("status") == "open"]
    parts = clauses(words)
    about = scoped(parts, pool)
    ref = picked.get("ref") if isinstance(picked, dict) and picked.get("task") == task and isinstance(picked.get("ref"), str) and picked.get("ref") else ""
    by_name = [part for part, names in about if task in names]
    by_pick = [part for part, _names in about if len(ref) >= 3 and re.search(r"(?<!\w)" + re.escape(ref.lower()) + r"(?!\w)", part.lower())] if ref else []  # a whole word of 3+ characters: an agent-written "o" names nothing
    by_all = [part for part, _names in about if all_in(part, key, words)]
    if not by_name and not by_pick and not by_all:
        return "not-named", False
    mine = by_name + [part for part in by_pick if part not in by_name]
    if is_question(words):
        return "question", False
    if doubtful(words):
        return "doubt-words", False
    if key in NEEDS_WORD:
        if not any(order_in(part, key) for part in parts):
            return "no-word", False
        good = [part for part in mine if order_in(part, key)] if mine else [part for part in by_all if not negated(part)] or by_all
        if not good:
            return "no-word", False  # the word is there, but in a part about another task
        if all(negated(part) for part in good):
            return "negated", False
        if not param_said(key, proposal, " / ".join(good)):  # in the part that orders it, not anywhere in the words
            return "param", False
    else:  # send, steer: the person's words go to the task, or the agent's text made from them
        if not mine:
            return "", True  # by "all" only: `decide` makes it one card for the group (ALL_TEXT)
        if any(negated(part) for part in mine):
            return "negated", False
        row = superact.row_of(rows, task)
        chat = row.get("chat") if isinstance(row, dict) and isinstance(row.get("chat"), dict) else {}
        if key == "send" and proposal.get("new_chat") and chat.get("bound") is True:
            return "new-chat", False  # the task has a chat and the agent asks for a new one: the person decides
        if key == "send" and isinstance(row, dict) and row.get("waiting_why") in OWN_WORDS and any(other != task for part in parts for other in names_in(part, pool)):
            return "words", False  # the whole sentence would be the task's answer, and it names another task too (review 2026-11-29, S5)
        wanted = SEND_WORDS if key == "send" else STEER_WORDS
        if not any(has_word(part, wanted) or HEAD.match(part.strip()) for part in mine):
            return "no-word", False
    if any(negated(part) for part in parts):
        return "doubt-words", False  # a "not" in another part may take this back ("accept A. do not", "pause A. no, leave it"): the person presses
    return "", not by_name and not by_pick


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
    seen: set = set()  # the items pressed in this call (`dup`)
    for index, (proposal, found) in enumerate(firsts):
        verdict, why, calls = found["verdict"], found["why"], found["calls"]
        task = str(proposal.get("task") or "")
        if verdict == "do" and found["via_all"] and (found["key"] in ALL_TEXT or counts.get(found["key"], 0) >= ALL_GROUP_MIN):
            verdict, why, calls = "card", "all-group", []
        elif found["ready"] and found["key"] in AFTER and any(one in AFTER[found["key"]] for one in pressed.get(task, [])) and (verdict == "no" or why == "working"):
            verdict, why, calls = "wait", "after", []
        if verdict == "do" and found["key"] in ("send", "steer", "reopen") and any(one in ("accept", "close", "archive") for one in pressed.get(task, [])):
            verdict, why, calls = "card", "after-close", []  # a message to a task this turn closes would open it again (review round 2: accept, then send, undid the accept)
        sig = json.dumps([found["key"], task, proposal.get("text") or "", proposal.get("ref") or "", proposal.get("n"), proposal.get("title") or ""], sort_keys=True)
        if verdict == "do" and sig in seen:
            verdict, why, calls = "no", "dup", []  # the same item twice in one answer is pressed once
        if verdict == "do":
            seen.add(sig)
            pressed.setdefault(task, []).append(found["key"])
        n = offset + index
        entries.append({"n": n, "cid": cid_of(turn_id, n), "proposal": proposal, "verdict": verdict, "why": why, "calls": calls})
    return entries
