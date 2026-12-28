"""The super agent chat (1.8.1, steps 5 and 7): one Copilot chat that the board opens and owns. It only talks to the person about their tasks; it never works. Code decides when to call it and what to send.

  digest   `digest(view)`: one short text from `superview.build(rows)`, at most DIGEST_CHARS. Names, states, what waits and for how long; no file body, no long text.
  chat     one a local day (the next day, a new one), made with the custom agent `.github/agents/super.agent.md` and Claude Haiku 5.5, Allow all. The link (`vslink`) makes it and sends to it on its thread;
           the chat stays subscribed, so replies are read from the link's cache. What is kept of it: `.harness/runtime/super.json` (the chat, the conversation of the day, what each turn cost).
  queue    while a turn runs, `ask(text)` keeps the words in `queued` of the day's record and answers `{ok: true, queued: true, id}`. When `sync` finds the turn ended, `ended` sends all queued words as ONE next turn (one sentence as typed; several marked `1) ...`).
           Words that cannot go out (asleep, limit, error) stay queued and are tried again at a later `sync`. `unqueue(id)` takes one back. At most MAX_QUEUED sentences.
  act      (1.9) `sync` only notices that a turn ended (an `ask` turn gets `act: true` on its exchange). `tick()` does the rest, with no page open: it carries out what the person's words asked (`run`, outside the lock, a minute at most;
           its results are kept on the exchange as `did`), and then sends the queued words. A thread of its own calls `tick()` while something is pending; `threaded=False` leaves that to the caller (the tests). The pairing token of the browser that typed
           (`ask(text, token)`) is kept in memory only (`self.pairing`), never in a file.
  turn     `ask(text)` / `summary()`: `/harness-super` (the mark the gate knows the chat by), the digest, then the person's words. Refused, with the reason in `why`, when VS Code is not linked (`asleep`),
           when the day's spend reached the limit (`limit`), or when a turn is running (`busy`). `empty`, `long`, `timeout` and `error` are the other reasons.
  context  (step 17, `supercontext`) a turn that opens a chat carries the stable block of the home (rules, memory index, skill names, the names the person uses) and the last 8 exchanges; later turns carry the block again only when it changed, or after a compaction.
           A chat is left in the same day by its size and its cache (1.9.20, `superspare`: cold and over 70,000 tokens goes to the standby chat; warm and at the price step is compacted after its turn). Before each turn code tidies the names, takes a file edited outside as known (a line with a restore), and on the first `ask` of a day gives the review line.
           The lines are kept in `lines` of the day's record and `talk()` returns them (`lines`), judged against the files now.
  talk     `talk()`: the state (`asleep`, `thinking`, `tired`, `idle`), the Credits spent today, the limit, and the conversation read back from the turns of the chat.
  history  When a new day starts, the conversation of the day before is kept in `.harness/runtime/super-history/<day>.json` (what was said, and what the day spent) before `super.json` starts again.
           `history()` lists the days, newest first; `history_day(day)` reads one back; `history_act(day, action)` archives one (into `archived/`, hidden from the list), restores it, or deletes it.
           Today is never in the history: its record holds the spend of the day, so the daily limit cannot be undone by a delete. Nothing is deleted by itself.
  spend    The Credits of the day: the sum of the `usage._meta.copilotUsage.totalNanoAiu` of the turns that ended, or what the events file of the chat's Copilot session says (read from where it was last read,
           `autorun_spend.lines_of`), whichever is more. The limit is `super.daily_credits` of `policies/task.json` (50). At the limit nothing new is sent; code notices are not affected.
"""

from __future__ import annotations

import base64
import copy
import json
import os
import re
import shutil
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from core import acpbridge, ahp, config, copilot_events, meter
from core import messages as core_messages
from core.paths import runtime_dir, utc_now
from core.state import atomic_write

from . import superpower
from . import autorun_spend, chatctx, chatsend, superaccounts, superadvice, supercontext, superhome, superact, superbrief, supercand, superchats, superevents, superexec, superfiles, superfollow, superjournal, superlearn, superloops, supermemory, superspare, thinkfacts, thinklevel, supernames, supernew, superprompt, superroute, superskills, superstops, superundo, superview, taskreview, vslink

MARKER = "/harness-super"  # the same as `modules/gate/superagent.MARKER`: the gate knows the chat by its first message
AGENT_FILE = ".github/agents/super.agent.md"
MODEL_ID = "claude-haiku-5.5"  # the Copilot account's Haiku; `model_of` picks the person's own key first when Copilot CLI offers it
APPROVE = "default"  # `config.autoApprove` of the host: the host's default (hook extension: no chat of the board runs on Allow all; the extension judges its calls)
DIGEST_CHARS = 2000
MAX_TEXT = 1000  # characters of what the person types
MAX_EXTRA = 3000  # characters of what a queued sentence carries for the agent only (the reply-language line, the paths of attached files)
MAX_QUEUED = 5  # sentences the person can type while a turn runs; more are refused (`queue-full`)
MAX_QUEUE_CHARS = 3000  # and all of them together
GUARDED = "unguarded"  # (hook extension) the link's refusal of a turn nobody could judge (`vslink._unguarded`): the person's words wait, and the page shows the guard's reason with its button
RETRY_AFTER = 10.0  # seconds between two tries to send the queue after an error or a timeout (asleep and limit are only looked at, so they need no wait)
SEVERAL = "The person sent these messages while you were answering. Answer each one, in order."
CLIP_NAME, CLIP_TITLE = 60, 100
DEFAULT_LIMIT = 50.0  # Credits a local day
RECHARGES = (25, 50)  # the Credits one press of the recharge button adds
EXTRA_MAX = 200.0  # the most a person can add in one day
LOST_AFTER = 180.0  # seconds after which a turn that the chat does not show and that does not run is given up
NANO = copilot_events.NANO
LANG_LINES = {"en": "The person chose English for this reply: answer in English.", "zh": "The person chose Chinese for this reply: answer in Chinese."}  # 1.9.2 (N1): a fixed line after the words, only when the person picked a reply language in the options menu
FILES_DIR = superfiles.FILES_DIR  # in `.harness/runtime/`: the files the person attached to words for the super agent, one folder a day; the words name them by path
FILES_KEEP_DAYS = 7
FILES_ONLY = "Please look at the attached files."
RELAY_ASK = "The person asks you to pass these words on to the task `{task}`. Answer with one `{kind}` proposal for that task that gives `\"text\"`: what the person means, in clear and short words for the task's agent. Add nothing of your own. Their words: "  # the words follow; the card is the person's to press (never pressed by the board)
MAX_ABOUT = 200  # characters of the task name a relay names
SUMMARY_ASK = "Give a short summary of what waits for me now, most urgent first."
SUMMARY_SHOWN = "Summary of what waits"
REPORT_ASK = "Give a progress report of the tasks that have a brief above."
REPORT_SHOWN = "Progress report"
REPORT_HOW = "How to report:"
REPORT_BRIEFS = 8  # briefs in one report
REPORT_SKILL_CHARS = 1500  # of the skill text `report/SKILL.md`
STATES = {"you": "needs the person", "work": "working", "idle": "idle", "start": "starting", "stuck": "stuck", "error": "error"}  # 1.9.2 (U8): the mate states of `superview.build`, all worded, so the digest says what the Super view shows (stuck and error too)


def file_of(root: Path) -> Path:
    return runtime_dir(root) / "super.json"


DAY = re.compile(r"\d{4}-\d{2}-\d{2}$")
ACTIONS = ("archive", "restore", "delete")


def model_of(models: Any) -> str:
    """1.10: the model of the super agent's chats among what the link offers. A Haiku of the person's providers file (Copilot CLI with an API key: `anthropic/claude-haiku-5-5`) comes first: it is billed to
    their key, so a Copilot account with no quota left still has its Super. Else the Copilot account's Haiku (the agent host way, or Copilot CLI with no key file)."""
    for item in models or []:
        ident = str(item.get("id") or "") if isinstance(item, dict) else ""
        if acpbridge.is_byok(ident) and "haiku" in ident.lower():
            return ident
    return MODEL_ID


def history_dir(root: Path, archived: bool = False) -> Path:
    base = runtime_dir(root) / "super-history"
    return base / "archived" if archived else base


def reply_of(text: str, notes: Any) -> str:
    """The reply alone: the text of a turn without what was said on the way (`superroute.notes_of`), which it begins with."""
    lead = "\n".join(notes) if isinstance(notes, list) and all(isinstance(one, str) for one in notes) else ""
    return text[len(lead):].lstrip("\n") if lead and text.startswith(lead) else text


def messages_of(exchanges: List[Dict[str, Any]], partial: str = "", on_way: Sequence[str] = ()) -> List[Dict[str, Any]]:
    """The person's and the agent's messages of a day, oldest first: `{id, role: you|agent, text, at}`, `kind: summary` on a request for the summary, `end` on an answer that did not complete normally.
    `partial`, `on_way`: the running turn's text so far and what of it was said on the way, for the last exchange that has no answer yet. `notes` on an answer: what the agent said on the way to it; an answer that is
    being written may have notes and no `text` yet. `seen` on the person's words: when the agent had begun on them (its first thought, call or word), as the board noticed it (UTC)."""
    messages: List[Dict[str, Any]] = []
    for item in exchanges:
        if item.get("kind") in (superstops.KIND, superevents.KIND, superlearn.KIND) or item.get("withdrawn"):
            continue  # a stop summary, an event turn and the daily tidy are not part of the conversation: the sentence hangs under the note, the tidy is one line of the centre (`superlearn.home_line`). Words the person took back are not shown either
        parts = item.get("parts") if isinstance(item.get("parts"), list) and all(isinstance(one, str) for one in item["parts"]) and item["parts"] else [item["you"]]
        if item.get("kind") == superfollow.KIND:
            parts = []  # code wrote what it was asked: only the answer is part of the conversation
        for index, text in enumerate(parts):  # words sent together after a wait are shown as the person typed them, one by one
            messages.append({"id": item["turn"] + ":you" + (f":{index + 1}" if index else ""), "role": "you", "text": text, "at": item["you_at"], **({"kind": item["kind"]} if item.get("kind") != "ask" else {}), **({"about": item["about"]} if isinstance(item.get("about"), str) and item["about"] else {}),
                             **({"open": True} if not item.get("end") else {}), **({"seen": item["seen_at"]} if isinstance(item.get("seen_at"), str) else {})})  # `open`: not answered yet (the person can still take the words back); `about`: the task a relay names
        notes = (item.get("notes") if item.get("end") else list(on_way)) or []
        text = reply_of((item.get("agent") if item.get("end") else partial) or "", notes)
        if item.get("end") or text or notes:
            messages.append({"id": item["turn"] + ":agent", "role": "agent", "text": text, "at": item.get("agent_at") or item["you_at"], **({"notes": notes} if notes else {}), **({"follow": item["follow"]} if item.get("kind") == superfollow.KIND and item.get("follow") else {}), **({"open": True} if not item.get("end") else {}), **({"end": item["end"]} if item.get("end") not in ("", "complete", None) else {}), **({"more": item["more"]} if isinstance(item.get("more"), int) and item["more"] > 0 else {}), **took_of(item)})
    return messages


def took_of(item: Dict[str, Any]) -> Dict[str, Any]:
    """What the line under an answer says of its time: `{began, took}` (when the words went out, UTC; the seconds until the answer ended), each only when known."""
    out: Dict[str, Any] = {}
    if isinstance(item.get("you_at"), str) and item["you_at"]:
        out["began"] = item["you_at"]
    try:
        took = float(item["end_ts"]) - float(item["sent_ts"])
        if item.get("end") and 0 <= took < 86400:
            out["took"] = round(took, 1)
    except (KeyError, TypeError, ValueError):
        pass
    return out


PICK_REF = 80  # characters of the `ref` of a candidate button the person pressed
PICK_TASK = 120
DID_MAX = 40  # results kept on one exchange
DID_SAID = 300
DID_KEYS = ("n", "cid", "kind", "task", "action", "verdict", "why", "status", "said", "at", "file", "sent", "undo")  # `undo`: `{can, due, via}`, worked out from the journal when `talk` builds the exchange (never stored; see `superundo`)  # `sent`: the text a pressed send carried (at most superact.MAX_SEND)  # `file`: what a done `save report` wrote (a path of up to 300 characters, cut below)
TICK = 1.5  # seconds between two `tick()` of the thread while something is pending
TICK_WAIT_STEPS = ((60.0, TICK), (180.0, 5.0), (float("inf"), 15.0))  # 1.9.6 (D11): while the only thing pending is a turn that runs on, the pause between rounds: 1.5 s for its first minute, 5 s up to 3 minutes, then 15 s. Anything else pending (words, a held press, a stop, a learn turn) keeps TICK
TICK_QUEUED = 0.1  # ... while words wait in the queue for the running turn to end: they go out within this of its end (GOAL item 9: handed to the host in 0.5 s at most)
TOKENS_KEPT = 20  # turns whose pairing token is remembered


def picked_of(found: Any) -> Optional[Dict[str, str]]:
    """The candidate button the person pressed, `{ref, task}` (strings; `ref` 1 to 80 characters), or None for anything else."""
    if not isinstance(found, dict) or not isinstance(found.get("ref"), str) or not isinstance(found.get("task"), str):
        return None
    ref, task = found["ref"].strip(), found["task"].strip()
    return {"ref": ref, "task": task} if 0 < len(ref) <= PICK_REF and 0 < len(task) <= PICK_TASK else None


def results_of(found: Any) -> List[Dict[str, Any]]:
    """What `run` returned, as it is kept: a bounded list of dicts with the known keys (`said` cut). Anything that is not a list of dicts is an empty list."""
    if not isinstance(found, list) or not all(isinstance(item, dict) for item in found):
        return []
    out: List[Dict[str, Any]] = []
    for item in found[:DID_MAX]:
        one = {key: (item[key] if isinstance(item[key], (str, int, float, bool)) or item[key] is None else str(item[key])) for key in DID_KEYS if key in item and key != "undo"}
        if isinstance(one.get("said"), str):
            one["said"] = one["said"][:DID_SAID]
        if "file" in one and not (isinstance(one["file"], str) and 0 < len(one["file"]) <= DID_SAID):
            del one["file"]
        if "sent" in one and not (isinstance(one["sent"], str) and 0 < len(one["sent"]) <= superact.MAX_SEND):
            del one["sent"]
        out.append(one)
    return out


def agent_uri(root: Path) -> str:
    return ahp.folder_uri(Path(root) / AGENT_FILE)


def limit_of(root: Path) -> float:
    found = (config.policy_or_empty(root, "task").get("super") or {}).get("daily_credits")
    return float(found) if isinstance(found, (int, float)) and not isinstance(found, bool) and found >= 0 else DEFAULT_LIMIT


# --- the digest ---------------------------------------------------------------------------------------------------------

PERSON_KINDS = ("ask", "redo")  # the kinds of exchange whose `you` is what the person typed


def clip(text: Any, limit: int) -> str:
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= limit else flat[:limit - 1].rstrip() + "…"


def how_long(seconds: Any) -> str:
    if not isinstance(seconds, (int, float)) or isinstance(seconds, bool) or seconds < 0:
        return ""
    minutes = int(seconds // 60)
    if minutes < 1:
        return "<1m"
    if minutes < 60:
        return f"{minutes}m"
    hours = minutes // 60
    return f"{hours}h{minutes % 60:02d}m" if hours < 24 else f"{hours // 24}d{hours % 24}h"


CLOSED_CHARS = 300  # of the digest, for the line of the closed tasks


def closed_names(result: Any) -> List[str]:
    """The names of the closed tasks the board still shows (not archived), in board order, each with the day it was closed when the row has it
    (scenarios 3, 2026-11-30: a skill "only this week's deliveries" could not tell this week's from older ones)."""
    rows = result.get("rows") if isinstance(result, dict) else None
    out = []
    for row in rows or []:
        if isinstance(row, dict) and row.get("status") == "closed":
            day = str(row.get("closed_at") or "")[:10]
            out.append(superview.name_of(row) + (f" ({day})" if re.match(r"^\d{4}-\d{2}-\d{2}$", day) else ""))
    return out


def closed_line(names: List[str]) -> str:
    if not names:
        return ""
    line = "Closed (not archived): "
    shown: List[str] = []
    for index, name in enumerate(names):
        more = len(names) - index - 1
        one = clip(name, CLIP_NAME)
        if len(line) + len(", ".join(shown + [one])) + (len(f" (+{more} more)") if more else 0) > CLOSED_CHARS and shown:
            return line + ", ".join(shown) + f" (+{len(names) - index} more)"
        shown.append(one)
    return line + ", ".join(shown)


def marks_of(row: Any) -> str:
    """The extra marks of a task's digest line, from its board row; each is left out when the row has nothing for it: ` | paused`, ` | chat: none|idle|working|error`, ` | autorun`, ` | checks n`, ` | todo d/t`, ` | links a,b`."""
    if not isinstance(row, dict):
        return ""
    out = ""
    if row.get("paused_since"):
        out += " | paused"
    chat = row.get("chat")
    if isinstance(chat, dict):
        state = "none" if not chat.get("bound") else {"busy": "working"}.get(str(chat.get("state") or ""), str(chat.get("state") or "idle"))
        out += f" | chat: {clip(state, 12)}"
    if row.get("autorun"):
        out += " | autorun"
    checks = row.get("checks")
    if isinstance(checks, dict) and isinstance(checks.get("n"), int) and not isinstance(checks.get("n"), bool) and checks["n"] > 0:
        out += f" | checks {checks['n']}"
    todo = row.get("todo")
    if isinstance(todo, dict) and isinstance(todo.get("total"), int) and todo["total"] > 0:
        out += f" | todo {todo.get('done') or 0}/{todo['total']}"
    refs = [clip(item.get("ref"), 40) for item in row.get("links") or [] if isinstance(item, dict) and item.get("ref")] if isinstance(row.get("links"), list) else []
    if refs:
        out += " | links " + ",".join(refs[:3]) + (f",+{len(refs) - 3}" if len(refs) > 3 else "")
    return out


def digest(view: Dict[str, Any], at: str = "", closed: Optional[List[str]] = None, rows: Optional[List[Dict[str, Any]]] = None) -> str:
    """The text the agent is given about the tasks, from `superview.build`: a head, then one line for each open task, the ones that wait for the person first (longest wait first). At most DIGEST_CHARS.
    `rows` (the board's rows): each line gets the marks of `marks_of`."""
    by_name = {superview.name_of(row): row for row in rows or [] if isinstance(row, dict) and row.get("task")}
    status, mates, items = view.get("status") or {}, view.get("mates") or [], view.get("items") or []
    by_task = {item["task"]: item for item in items}
    order = [mate for item in items for mate in mates if mate["task"] == item["task"]]
    order += [mate for mate in mates if mate["task"] not in by_task]
    extra = "".join(f", {status[key]} {word}" for key, word in (("stuck", "stuck"), ("error", "in error")) if status.get(key))  # 1.9.2 (U8): the Super view's header counts them, so the digest does
    head = f"Open tasks: {len(mates)} ({status.get('waiting', 0)} wait for the person, {status.get('working', 0)} working, {status.get('idle', 0)} idle{extra})." + (f" As of {at}." if at else "")
    tail = closed_line(closed or [])
    lines: List[str] = []
    size = len(head) + (len(tail) + 1 if tail else 0)
    for index, mate in enumerate(order):
        item = by_task.get(mate["task"])
        line = f"- {clip(mate['task'], CLIP_NAME)} ({clip(mate.get('kind'), 20)}): {STATES.get(mate['state'], mate['state'])}"
        if item:
            line += f" | waits for: {item['why']}" + (f" - {clip(item['title'], CLIP_TITLE)}" if item.get("title") else "") + (f" | {how_long(item.get('waited_s'))}" if how_long(item.get("waited_s")) else "")
        line += marks_of(by_name.get(mate["task"]))
        rest = len(order) - index - 1
        if size + len(line) + 1 + (len(f"(+{rest} more tasks not shown)") + 1 if rest else 0) > DIGEST_CHARS:
            lines.append(f"(+{len(order) - index} more tasks not shown)")
            break
        lines.append(line)
        size += len(line) + 1
    return "\n".join([head] + lines + ([tail] if tail else [])) if lines else "\n".join([head, "No task is open."] + ([tail] if tail else []))


# --- the chat ------------------------------------------------------------------------------------------------------------

def turn_text(turn: Dict[str, Any]) -> str:
    """What the agent wrote in a turn: its text parts, in order."""
    return "\n".join(str(part.get("content") or "").strip() for part in turn.get("responseParts") or [] if isinstance(part, dict) and part.get("kind") == "markdown" and str(part.get("content") or "").strip())


def turn_use(turn: Dict[str, Any]) -> Dict[str, Any]:
    """1.9.2 (N4): what a turn used, for the hover under its answer: `{model, in, out, cache}`, each only when the host gave it (a missing number is left out, never 0). `cache` is the part of `in` read from the cache."""
    usage = turn.get("usage") if isinstance(turn.get("usage"), dict) else {}
    out: Dict[str, Any] = {}
    for key, name in (("inputTokens", "in"), ("outputTokens", "out"), ("cacheReadTokens", "cache")):
        found = copilot_events.whole_number(usage.get(key))
        if found is not None and found >= 0:
            out[name] = found
    model = usage.get("model")
    if isinstance(model, str) and model.strip():
        out["model"] = model.strip()[:80]
    return out


def turn_nano(turn: Dict[str, Any]) -> Optional[float]:
    usage = turn.get("usage") if isinstance(turn.get("usage"), dict) else {}
    meta = usage.get("_meta") if isinstance(usage.get("_meta"), dict) else {}
    used = meta.get("copilotUsage") if isinstance(meta.get("copilotUsage"), dict) else {}
    return copilot_events.number(used.get("totalNanoAiu"))


class Brain:
    """One per board. `link`: the `VsLink`; `rows`: what `BoardServer.rows()` is (called when a digest is made); `now`: the local time (the tests set it)."""

    def __init__(self, root: Path, link: Any, rows: Callable[[], Dict[str, Any]], now: Optional[Callable[[], datetime]] = None, served: Optional[Callable[[], Any]] = None, run: Optional[Callable[..., Any]] = None, threaded: bool = True, opened: bool = True) -> None:
        self.root = Path(root)
        self.power = superpower.Power(self, opened=opened, threaded=threaded)  # 1.10: Super is closed until the person opens it (the board passes `opened=False`); closed, it binds no chat and sends no turn
        self.link = link
        self.rows = rows
        self.served = served  # what the board server runs from the page (`BoardServer.served`); None: not known (proposals of `review set` are then judged by the row alone)
        self.now = now or datetime.now
        self.lock = threading.RLock()
        self.sending = False
        self.partial = ""  # what the running turn has written so far (memory only)
        self.version = 0  # up when words went out: the talk is due now, not when the agent first moves (`boardtopics.Side.mark`)
        self.on_way: List[str] = []  # and what of it was said on the way to the reply
        self.watched = ""  # the chat the link was told to keep (memory only)
        self.held = ""  # why the queued words could not go out at the last try (memory only)
        self.rec_queued = 0  # how many words wait in the queue, as the last save left it (for the loop's pause only)
        self.retry_at = 0.0  # time.time() before which an error is not tried again (memory only)
        self.release: Optional[Callable[[], Any]] = None  # presses what is held and due (`superrun.Runner.release`); None: nothing is held
        self.holding: Optional[Callable[[], bool]] = None  # something is held (`superrun.Runner.waiting`): the thread looks again until it is pressed or taken back
        self.opened_for_follow = False  # a follow-up that ended opened Super: it is not tried a second time for the same one
        self.follower: Optional[superfollow.Watcher] = None  # looks at the outside follow-ups
        self._loops: Optional[Any] = None
        self.threaded_follow = threaded
        self.away: Optional[Any] = None  # `superday.Away`: `talk` carries the block "while you were away" after a return
        self.run = run  # `run(turn_id, kind, words, agent_text, picked, token) -> [result]` carries out what the words asked; None: nothing is ever carried out
        self.threaded = threaded
        self.pairing = ""  # the pairing token of the browser that typed last (memory only: never in a file, a log or an answer)
        self.reply_lang = ""  # the reply language of the person's last words (`en`, `zh`, or "" for none: the board's `language`); memory only. Turns the board starts itself use it (`lang_line`)
        self.acting = False  # True while `run` works for a turn that ended (memory only); a turn is then counted as running
        self.acted: set = set()  # ids of turns this process carried out already (memory only)
        self.tokens: Dict[str, str] = {}  # turn id -> the pairing token known when this process sent the turn (memory only). A turn this process did not send (found after a restart) has none: nothing is pressed for it
        self.thread: Optional[threading.Thread] = None
        self.wake = threading.Event()
        self.stopped = threading.Event()
        self.kept: Dict[str, str] = {}  # 1.9.20: the turn whose whole text is in each task's file (`superchats.keep`), by task path; memory only
        self.chats_given: Dict[str, str] = {}
        self.spare_making = False  # 1.9.20: the standby chat is being made now (its own thread)
        self.spare_gone = 0.0  # 1.9.20: since when (monotonic) the link has not held the standby on file; 0: it holds it
        self.spare_tries, self.spare_hold = 0, 0.0  # 1.9.20: how often the standby chat could not be made in this run, and until when (monotonic) it is not tried again
        self.advice = superadvice.Waits()  # 1.9.20: requirements and plans waiting for their advice turn (memory only)
        self.stops = superstops.Stops()  # stops waiting for their summary turn (memory only)
        self.events: Any = None  # the board's event inbox (`eventbox.EventBox`); None: there are no event turns (`superevents`)
        self.events_day = ""  # the day on which `superevents` last looked at what the day before left open (memory only)
        self.gen = 0  # counts the writes of `save`: a record read for a round is kept only when none came between (memory only)
        self.round: Optional[Dict[str, Any]] = None  # 1.9.6 (D11): the record one `tick` reads once and shares (`load_round`); gone at the next write and at the end of the round (memory only)
        self.only_wait = False  # the last round found nothing pending except a turn that runs on (memory only)
        self.wait_since = 0.0  # time.monotonic() when the rounds began to find only that (memory only)
        self.learn_at = 0.0  # time.time() before which `superlearn.step` does not look again (memory only)
        self.sent: set = set()  # ids of queued words this process told the host already: never sent again, also when the write that drops them from the file failed (memory only)

    # -- the file --

    def fresh(self) -> Dict[str, Any]:
        return {"day": self.now().date().isoformat(), "session": "", "chat": "", "sdk": "", "exchanges": [], "asks": [], "says": [], "queued": [], "turn_nano": {}, "cost": {"session": "", "pos": 0, "nano": 0}, "prior_nano": 0, "extra": 0.0, "compact": None, "switch": False, "size": None, "warm_nano": 0, "recharges": [], "lines": [], "stable": {"fp": ""}, "review_day": ""}

    def load(self) -> Dict[str, Any]:
        """The record of today. A file of another day, or one that cannot be read, gives a new one (no chat: the next turn makes it)."""
        meter.look("super", force=True)
        try:
            found = json.loads(file_of(self.root).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            found = None
        if not isinstance(found, dict) or found.get("day") != self.now().date().isoformat() or not isinstance(found.get("exchanges"), list):
            self.watched = ""
            if isinstance(found, dict) and isinstance(found.get("exchanges"), list) and DAY.match(str(found.get("day") or "")):  # a day that ended: into the history, then a new record
                fresh = self.fresh()
                if self.keep(found):
                    superfollow.carry(self, found, fresh)
                    self.save(fresh)
                return fresh
            return self.fresh()
        base = self.fresh()
        base.update({key: found[key] for key in base if key in found})
        base["asks"] = [item for item in base["asks"] if superroute.valid(item)] if isinstance(base["asks"], list) else []
        base["says"] = [item for item in base["says"] if superroute.valid_say(item)] if isinstance(base["says"], list) else []
        base["queued"] = [{"id": item["id"], "text": item["text"], "at": str(item.get("at") or ""), **({"picked": picked_of(item.get("picked"))} if picked_of(item.get("picked")) else {}), **({"redo": item["redo"]} if isinstance(item.get("redo"), str) and supermemory.CHANGE_ID.match(item["redo"]) else {}), **({"extra": item["extra"][:MAX_EXTRA]} if isinstance(item.get("extra"), str) and item["extra"] else {}),
                           **({"about": item["about"][:MAX_ABOUT], "relay": "reopen" if item.get("relay") == "reopen" else "send", "words": str(item.get("words") or "")[:MAX_TEXT]} if isinstance(item.get("about"), str) and item["about"] else {})} for item in base["queued"] if isinstance(item, dict) and isinstance(item.get("id"), str) and isinstance(item.get("text"), str) and item["text"].strip()][:MAX_QUEUED] if isinstance(base["queued"], list) else []
        self.sent &= {item["id"] for item in base["queued"]}  # dropped from the file: nothing to remember any more
        base["queued"] = [item for item in base["queued"] if item["id"] not in self.sent]  # sent, and the file could not be written: not waiting, and never sent twice by this board
        base["extra"] = self.extra_of(base)
        base["recharges"] = [item for item in base["recharges"] if isinstance(item, dict)] if isinstance(base["recharges"], list) else []
        base["lines"] = [item for item in base["lines"] if isinstance(item, dict) and isinstance(item.get("id"), str)][-supercontext.LINES_KEPT:] if isinstance(base["lines"], list) else []
        base["stable"] = {"fp": str(base["stable"].get("fp") or ""), **({"owed": True} if base["stable"].get("owed") else {})} if isinstance(base["stable"], dict) else {"fp": ""}
        base["review_day"] = str(base["review_day"]) if isinstance(base["review_day"], str) else ""
        return base

    def lang_line(self) -> str:
        """(H5) The reply-language line for a turn the board starts by itself (advice, stop summaries): the language of the person's last words, else the board's `language`. Their material is English."""
        lang = self.reply_lang if self.reply_lang in LANG_LINES else core_messages.language(self.root)
        return "\n\n" + LANG_LINES[lang] if lang in LANG_LINES else ""

    @staticmethod
    def extra_of(rec: Dict[str, Any]) -> float:
        """The Credits the person added today. They are kept in today's record, as the spend is, and the history cannot touch it. A bad value is 0."""
        found = rec.get("extra")
        return float(found) if isinstance(found, (int, float)) and not isinstance(found, bool) and 0 <= found <= EXTRA_MAX else 0.0

    def recharge(self, amount: Any) -> Dict[str, Any]:
        """Add Credits to today's limit: 25 or 50 a press, 200 a day at most. `{ok: true, extra, base, limit}` or `{ok: false, why: amount | cap}`. Tomorrow's record starts with none."""
        if isinstance(amount, bool) or not isinstance(amount, (int, float)) or amount not in RECHARGES:
            return {"ok": False, "why": "amount"}
        with self.lock:
            rec = self.load()
            extra = self.extra_of(rec)
            if extra + amount > EXTRA_MAX:
                return {"ok": False, "why": "cap", "extra": extra, "left": EXTRA_MAX - extra}
            rec["extra"] = extra + amount
            rec["recharges"] = (rec.get("recharges") or [])[-20:] + [{"at": utc_now(), "amount": int(amount), "by": "board"}]
            self.save(rec)
            base = limit_of(self.root)
            return {"ok": True, "extra": rec["extra"], "base": base, "limit": base + rec["extra"]}

    def keep(self, rec: Dict[str, Any]) -> bool:
        """Put a day that ended into the history (an empty day is not kept). False when it could not be written: `super.json` then stays as it is, and the next load tries again."""
        exchanges = [item for item in rec.get("exchanges") or [] if isinstance(item, dict) and item.get("turn")]
        asks = [superroute.public(item) for item in rec.get("asks") or [] if superroute.valid(item)]
        says = [dict(item) for item in rec.get("says") or [] if superroute.valid_say(item)]
        unsent = [str(item["text"]) for item in rec.get("queued") or [] if isinstance(item, dict) and isinstance(item.get("text"), str)]  # words typed and never sent: the day ended first
        if not exchanges and not asks and not says and not unsent:
            return True
        day = str(rec["day"])
        if (history_dir(self.root, True) / f"{day}.json").exists():
            return True  # kept before and archived since
        record = {"day": day, "spent": round(self.spent(rec), 3),
                  "exchanges": [{**{key: item.get(key) for key in ("turn", "kind", "you", "you_at", "agent", "agent_at", "end")}, **{key: item[key] for key in ("picked", "did", "more", "events", "follow") if key in item}} for item in exchanges], "asks": asks, "says": says, **({"unsent": unsent} if unsent else {})}
        record["accounts"] = superaccounts.totals(rec, superaccounts.notes_in(self.root, day))
        try:
            atomic_write(history_dir(self.root) / f"{day}.json", record)
        except OSError:
            return False
        return True

    def load_round(self) -> Dict[str, Any]:
        """1.9.6 (D11): inside one `tick`, the record the round read once (after `sync`) as a copy the caller may change; else (no round, or a write came since) the file. The parts of a round (stops, learn, the check for more) share one read instead of one each."""
        with self.lock:
            kept = self.round
            return copy.deepcopy(kept) if kept is not None else self.load()

    def save(self, rec: Dict[str, Any]) -> None:
        self.gen += 1
        self.round = None
        self.rec_queued = len(rec.get("queued") or []) if isinstance(rec, dict) else 0
        try:
            atomic_write(file_of(self.root), rec)
        except OSError:
            pass  # the day goes on in memory of the next load; the cost of a turn is read again from the events file

    # -- reading back --

    def sync(self, rec: Dict[str, Any]) -> bool:
        """Take what the chat shows into `rec`: the answers of turns that ended, what they cost, the Copilot session id; then the events file. True when `rec` changed.
        It only notices: it sends nothing and presses nothing (`tick` does, outside the lock)."""
        changed = False
        if rec["chat"] and self.watched != rec["chat"] and self.power.binds() and self.link.status().get("ready"):
            self.link.super_watch(rec["session"], rec["chat"])
            self.watched = rec["chat"]
        view = self.link.super_view() if rec["chat"] else None
        self.partial, self.on_way = "", []
        if view and view.get("state"):
            state = view["state"]
            ended = {str(turn.get("id")): turn for turn in state.get("turns") or [] if isinstance(turn, dict) and turn.get("id")}
            active = state.get("activeTurn") if isinstance(state.get("activeTurn"), dict) else None
            for item in rec["exchanges"]:
                if item.get("end"):
                    continue
                turn = ended.get(item["turn"])
                if turn is not None:
                    item.update(agent=turn_text(turn), agent_at=utc_now(), end=str(turn.get("state") or "complete"), end_ts=time.time())
                    if superroute.begun(turn):
                        item.setdefault("seen_at", item["agent_at"])
                    if superroute.notes_of(turn):
                        item["notes"] = superroute.notes_of(turn)
                    if item.get("about") and item["end"] == "complete":
                        item["agent"] = self.relay_card(item)  # a relay always ends in its card: the person's own words when the answer proposed none
                    nano = turn_nano(turn)
                    if nano is not None:
                        rec["turn_nano"][item["turn"]] = nano
                    use = turn_use(turn)
                    if use:
                        item["use"] = use  # 1.9.2 (N4): the hover under the answer says what the turn used
                    if not item.get("logged"):
                        item["logged"] = True  # the journal line of the turn is written once: the record remembers, also when the line could not be written
                        self.journal_turn(item, nano)
                    if not item.get("homed"):
                        item["homed"] = True  # the block of the answer is carried out once (kinds that may not change the home write nothing)
                        if item["end"] == "complete":
                            done = supermemory.apply(self.root, superaccounts.kind_of(item), item["turn"], item.get("words") or item.get("you"), item.get("agent"), self.now().date().isoformat(), str(item.get("redo") or ""))
                            if done is not None:
                                item["home"] = done
                            if item.get("kind") == superlearn.KIND:  # the tidy: one line for the chat, and the mark for the next one
                                line = superlearn.after_turn(self.root, done, self.now().date().isoformat())
                                if line is not None:
                                    rec["lines"] = (rec["lines"] + [line])[-supercontext.LINES_KEPT:]
                    if self.run is not None and item.get("kind") == "ask" and item["end"] == "complete":
                        item["act"] = True  # noticed: `tick` carries it out (kept in the file, so a stop of the board does not lose it)
                    changed = True
                elif active is not None and str(active.get("id")) == item["turn"]:
                    self.partial, self.on_way = turn_text(active), superroute.notes_of(active, True)
                    if "seen_at" not in item and superroute.begun(active):  # the board puts the turn into its copy of the chat when it sends the words: only what the agent gave (a thought, a call, a word) shows that it has them
                        item["seen_at"] = utc_now()
                        changed = True
                elif active is None and time.time() - float(item.get("sent_ts") or 0) > LOST_AFTER:
                    item.update(agent="", agent_at=utc_now(), end="lost", end_ts=time.time())
                    changed = True
            if not rec["sdk"]:
                found = sorted(ahp.sdk_ids(state))
                if found:
                    rec["sdk"] = found[-1]
                    changed = True
        moved = self.read_events(rec)
        return moved or changed

    def ended(self, rec: Dict[str, Any], save: bool = True) -> bool:
        """What `tick` does after the turn that ended was carried out, and at every later `tick` while words are queued: the queued words go out as one next turn. True when `rec` was changed.
        `save`: write `rec` first (`tick` passes False: its record is fresh). The checks of `turn` (host ready, daily limit) hold; words that cannot go out stay queued, `self.held` says why, and `asleep` and `limit` are looked at again at each `sync` (they are cheap) while an error or a timeout waits RETRY_AFTER.
        Order of writes: `rec` is saved, the host is told, then ONE file write drops the words from `queued` and adds the exchange. A stop of the board between the two leaves the words shown as queued (the next board may send them once more; never lost). A write that fails while the board runs does not send them again: `self.sent` remembers."""
        if not rec.get("queued"):
            self.held = ""
            return False
        if self.running(rec) or (self.held not in ("", "asleep", "limit", "busy", "off") and time.time() < self.retry_at):
            return False
        queued = list(rec["queued"])
        if queued[0].get("redo") or queued[0].get("about"):
            queued = queued[:1]  # a correction is a turn of its own: never joined with other words. So is a relay to a task
        else:
            queued = [item for item in queued[:next((place for place, item in enumerate(queued) if item.get("redo") or item.get("about")), len(queued))]]  # the words before the first correction or relay go together
        texts = [item["text"] for item in queued]
        extras = [str(item.get("extra") or "") for item in queued]  # 1.9.2 (N1): a sentence's reply-language line and file paths go to the agent with it
        request = "Person asks: " + texts[0] + extras[0] if len(texts) == 1 else SEVERAL + "\n" + "\n".join(f"{index}) {text}{extra}" for index, (text, extra) in enumerate(zip(texts, extras), 1))
        if save:
            self.save(rec)  # what `sync` found is kept before `launch` loads the record again
        picks = [item["picked"] for item in queued if item.get("picked")]
        if queued[0].get("redo"):
            got = self.launch(rec, "redo", supermemory.redo_request(self.root, queued[0]["redo"], texts[0]), "/redo " + texts[0], texts[0], None, [queued[0]["id"]], None, queued[0]["redo"])
        elif queued[0].get("about"):
            got = self.launch(rec, "ask", RELAY_ASK.format(task=queued[0]["about"], kind=queued[0].get("relay") or "send") + str(queued[0].get("words") or "") + extras[0], texts[0], str(queued[0].get("words") or ""), None, [queued[0]["id"]],
                              files=superfiles.of_turn(extras[0]), about=str(queued[0]["about"]))
        else:
            got = self.launch(rec, "ask", request, "\n".join(texts), "\n".join(texts), texts if len(texts) > 1 else None, [item["id"] for item in queued], picks[-1] if picks else None,
                              files=[path for extra in extras for path in superfiles.of_turn(extra)][:superfiles.MAX_REFS])
        self.held = "" if got.get("ok") or got.get("why") == "busy" else str(got.get("why"))
        if self.held not in ("", "asleep", "limit"):
            self.retry_at = time.time() + RETRY_AFTER
        fresh = self.load()  # `launch` wrote the record: the caller goes on with that one
        rec.clear()
        rec.update(fresh)
        return True

    def read_events(self, rec: Dict[str, Any]) -> bool:
        """Move the cost forward from the events file of the Copilot session of the chat (new whole lines only). False when nothing is known or nothing moved."""
        if not rec["sdk"]:
            return False
        path = copilot_events.events_path(rec["sdk"])
        if path is None:
            return False
        cost = rec["cost"] if isinstance(rec.get("cost"), dict) else {}
        pos = int(cost.get("pos") or 0) if cost.get("session") == rec["sdk"] else 0
        nano = float(cost.get("nano") or 0) if cost.get("session") == rec["sdk"] else 0.0
        got = autorun_spend.lines_of(path, pos)
        if got is None:
            return False
        rows, end = got
        for row in rows:
            if row.get("type") == "session.usage_record":
                nano += autorun_spend.nano_of(row)
        moved = (end, nano) != (pos, float(cost.get("nano") or 0))
        rec["cost"] = {"session": rec["sdk"], "pos": end, "nano": nano}
        return moved

    @staticmethod
    def spent(rec: Dict[str, Any]) -> float:
        """Credits of the day: the turns that ended, or the events file, whichever is more (a turn that still runs is only in the file)."""
        return max(sum(float(value) for value in rec["turn_nano"].values()), float(rec.get("prior_nano") or 0) + float((rec.get("cost") or {}).get("nano") or 0)) / NANO + float(rec.get("warm_nano") or 0) / NANO  # 1.9.20: `warm_nano`: the warm-up of a standby that is not the chat yet (`superspare.count`)

    def running(self, rec: Dict[str, Any]) -> bool:
        view = self.link.super_view() if rec["chat"] else None
        asked = self.acting or bool(self.owed(rec)) or any(not item.get("end") for item in rec["exchanges"])  # a turn that ended and is not carried out yet still counts: new words wait, so what it asked is done before they go out
        if view and view.get("state") is not None:  # the chat's own turns are the truth; the status of the session may still be the stub the board made it with
            return self.sending or asked or bool(view["state"].get("activeTurn"))
        return self.sending or asked or bool(view and view.get("status") in ("busy", "input"))

    # -- the page side --

    def summaries(self) -> Dict[Any, str]:
        """The stop summaries of today by the wait they hang under, `(task, why, since)` (see `superstops.summaries`); for the note items of the `super` topic."""
        with self.lock:
            return superstops.summaries(self.load())

    def relays(self) -> Dict[Any, Dict[str, Any]]:
        """The relays of the stops of today (`superstops.relayed`): where the task stands, what it asks, what its own agent recommends."""
        with self.lock:
            return superstops.relayed(self.load())

    def note_waits(self, found: List[Dict[str, Any]]) -> None:
        """1.9.20: the `req` and `plan` items of the view; a new one gets an advice turn at the next round (`superadvice`). Returns at once: nothing here waits for a model."""
        superadvice.note(self, found)

    def advices(self) -> Dict[Any, Dict[str, Any]]:
        """The advice of today by the wait it hangs under, `(task, why, since)` (see `superadvice.advices`); for the note items of the `super` topic."""
        with self.lock:
            return superadvice.advices(self.load(), self.advice)

    def talk(self) -> Dict[str, Any]:
        """`{state, spent, limit, base, extra, acting, messages}` (`acting`: the board is carrying out what the last words asked; `limit` = `base`, the policy, + `extra`, what the person added today): `state` is asleep (VS Code is not linked), thinking (a turn runs), tired (today's limit is reached) or idle; `messages`: the person's and the agent's, oldest first,
        as `messages_of` gives them (the running turn's text so far is shown as it grows)."""
        with self.lock:
            rec = self.load()
            if self.sync(rec):
                self.save(rec)
            base, extra, spent = limit_of(self.root), self.extra_of(rec), self.spent(rec)
            limit = base + extra
            messages = self.shown(messages_of(rec["exchanges"], self.partial, self.on_way), True, self.undoable({item["turn"]: item["did"] for item in rec["exchanges"] if isinstance(item.get("did"), list)}),
                                  {item["turn"]: str((item.get("words") if item.get("about") else item.get("you")) or "") for item in rec["exchanges"]},
                                  {item["turn"]: superfiles.refs_of(item.get("files")) for item in rec["exchanges"] if item.get("files")})
            homes = {item["turn"]: item["home"] for item in rec["exchanges"] if isinstance(item.get("home"), dict)}
            fixes = supermemory.corrections(self.root) if homes else {}
            uses = {item["turn"]: item["use"] for item in rec["exchanges"] if isinstance(item.get("use"), dict)}
            for message in messages:
                if message["role"] == "agent":  # who gave it, and what it cost (None while not known)
                    if superroute.blocks_of(message.get("text")):
                        message["blocks"] = superroute.blocks_of(message["text"])  # drawn as the Live tab draws an agent's words
                    message.update(layer="super", credits=superaccounts.credits_of(rec["turn_nano"].get(message["id"][:-len(":agent")])))
                    if message["id"][:-len(":agent")] in uses:
                        message["use"] = uses[message["id"][:-len(":agent")]]  # 1.9.2 (N4): model, tokens in / out, cache: the hover of the credits line
                    if message["id"][:-len(":agent")] in homes:  # what the answer changed in the home: counted by code from what was written, state read from the change now
                        message["home"] = supermemory.public(self.root, homes[message["id"][:-len(":agent")]], fixes)
            messages += [{"id": item["id"], "role": "you", "text": item["text"], "at": item["at"], "queued": True, **({"why": self.held} if self.held else {})} for item in rec["queued"]]  # waiting, after the exchanges
            ready = bool(self.link.status().get("ready"))
            state = "asleep" if not ready else "thinking" if self.running(rec) else "tired" if spent >= limit else "idle"
            self.poke(rec)
            out = {"state": state, "spent": round(spent, 3), "limit": limit, "base": base, "extra": extra, "acting": self.acting, "messages": messages, "asks": [superroute.drawn(superroute.public(item), "answer", "answer_blocks") for item in rec["asks"]], "says": [superroute.drawn(item) for item in rec["says"]], "accounts": superaccounts.totals(rec, 0)}
            newest = self._newest_words(rec)
            out["back"] = bool(newest is not None and not newest.get("end"))  # 1.9.27: the person's newest words can still be taken back. `state` alone does not say it: with staff mode it is also "thinking" for a reading, after their words were answered
            out["power"] = self.power.view()  # 1.10: Super is closed, opens, is open or closes, with the steps of the change
            out["top"] = self.top(rec)  # 1.9.2 (N4): the model and the context of the super agent's own chat, for the top of its view
            out["lines"] = supercontext.shown_lines(self.root, rec["lines"], self.now().date().isoformat())  # step 17: lines made by code (a file edited outside, a name noted, a rule due for a look); the page puts them among the messages by `at`
            out["routines"] = superlearn.shown(self.root, self.now().date().isoformat())  # delivery 3: the routines the agent named (quick buttons); the page uses one with `{op: routine, name, task}` on `/api/super/learned`
            out["loops"] = superfollow.tray(self.root, self.loops.summary()) if self.loops is not None else {"open": 0, "overdue": 0, "items": []}  # step 21: what the person waits for (code only)
            if self.held == GUARDED:  # (hook extension) the words wait because nobody could judge the turn: the reason, and so the button (`guard`)
                found = self.guard()
                if found:
                    out["guard"] = found
            away = self.away.block() if self.away is not None else None
            if away is not None:
                out["away"] = away  # step 21: the block of the last return, until the person has read it
            return out

    def top(self, rec: Dict[str, Any]) -> Dict[str, Any]:
        """1.9.2 (N4, R8): what the top of the super view shows: `{model, name, effort, window, context, turns, switch_tokens}`. `context` is `{used, window, percent}` as `chatctx.meter` gives it for the chat of a task (None until the chat
        has a turn with usage, or when its window is not known: the page then shows an empty ring, never 0). 1.9.20: `switch_tokens` is the line over which a cold chat is left for the standby (`superspare`); `turns` counts this chat's. A helper: whatever fails leaves the fields empty."""
        MODEL_ID = self.model_id()  # 1.10: the model of this board's way (the person's key first), as `plan_of` picks it
        out: Dict[str, Any] = {"model": MODEL_ID, "name": "", "effort": None, "window": None, "context": None,
                               "turns": sum(1 for item in rec.get("exchanges") or [] if isinstance(item, dict) and item.get("chat", rec.get("chat")) == rec.get("chat")),
                               "switch_tokens": int(superspare.lines(self.root, MODEL_ID)["new"])}
        try:
            models = list(getattr(self.link, "models", None) or [])
            out["name"] = next((str(item.get("name") or "") for item in models if isinstance(item, dict) and item.get("id") == MODEL_ID), "")
            view = self.link.super_view() if rec.get("chat") else None
            state = view.get("state") if view else None
            if isinstance(state, dict):
                limits = dict(getattr(self.link, "limits", None) or {})
                usage = chatctx.newest_usage(state)
                model = str((usage or {}).get("model") or MODEL_ID)
                out["model"] = model
                if model != MODEL_ID:
                    out["name"] = next((str(item.get("name") or "") for item in models if isinstance(item, dict) and item.get("id") == model), "")
                out["effort"] = chatctx.effort(state, model)
                out["window"] = chatctx.capacity(model, limits, chatctx.chosen_size(state, model))
                found = chatctx.meter(state, limits)
                if found:
                    line = float(superspare.lines(self.root, model)["compact"])  # 1.9.20: the ring is the share of the line at which the chat is compacted, not of the window (which is only a guard against overflow)
                    out["context"] = {"used": found["used"], "window": int(line), "percent": round(100.0 * float(found["used"]) / line, 1) if line > 0 else found["percent"]}
                    out["window"] = found["window"]
        except Exception:  # noqa: BLE001 - the top is a helper: no fields, an empty ring
            pass
        return out

    def made(self) -> Dict[str, str]:
        """The Super cards whose press worked, from today's journal: `{card: at}` of the `pressed` lines with a `card` and `result: done` (a new task made from a card's form). A journal that cannot be read gives {}."""
        try:
            found = superjournal.read(self.root, superhome.local_day(self.now()))
        except Exception:  # noqa: BLE001 - the journal is a helper
            return {}
        return {str(line["card"]): str(line.get("at") or "") for line in found.get("lines") or [] if line.get("kind") == "pressed" and line.get("result") == "done" and isinstance(line.get("card"), str)}

    def undoable(self, did: Dict[str, List[Dict[str, Any]]]) -> Dict[str, List[Dict[str, Any]]]:
        """The results of the turns with `undo` (and the state the journal says now: held, how it ended, undone), worked out from today's journal each time, so a page that was reloaded shows the right state.
        The journal is read only when a result has a press to look up. A journal that cannot be read leaves the results as they are, each with `undo: none`."""
        if not any(isinstance(one, dict) and one.get("status") for items in did.values() for one in items):
            return {turn: [dict(one, undo=superundo.can_of(None)) for one in items] for turn, items in did.items()}
        try:
            found = superjournal.read(self.root, superhome.local_day(self.now()))
            lines = found["lines"] if found.get("problem") in ("", "missing") else []
        except Exception:  # noqa: BLE001 - the journal is a helper
            lines = []
        return {turn: superundo.annotate(items, lines) for turn, items in did.items()}

    def journal_turn(self, item: Dict[str, Any], nano: Any) -> None:
        """One `turn` line of the journal for a turn that ended: `{turn, layer: super, what: <kind>, cost: <Credits or None>}`. A helper: a line that cannot be written changes nothing."""
        try:
            superjournal.append(self.root, "turn", turn=item["turn"], layer="super", what=superaccounts.kind_of(item), cost=superaccounts.credits_of(nano))
        except Exception:  # noqa: BLE001 - the journal must not stop the chat
            pass

    def note_says(self, found: List[Dict[str, Any]]) -> None:
        """Keep what tasks said when they stopped (1.8.43): one entry per wait (`id` is the wait's item id), in today's record, so the task's thread in the chat and the history show it.
        1.8.47: an entry whose words changed takes the new words (the link can catch up on a turn after the wait began); the day keeps its newest `MAX_SAYS`."""
        fresh = [item for item in found if superroute.valid_say(item)]
        if not fresh:
            return
        with self.lock:
            rec = self.load()
            have = {item["id"]: item for item in rec["says"]}
            changed = offered = False
            for item in fresh:
                kept = have.get(item["id"])
                if kept is None:
                    rec["says"].append(item)
                    have[item["id"]] = item
                    changed = True
                    offered = self.stops.offer(self.root, item, self.now().timestamp()) or offered
                elif kept["text"] != item["text"]:
                    kept["text"] = item["text"]
                    changed = True
            if changed:
                rec["says"] = rec["says"][-superroute.MAX_SAYS:]
                self.save(rec)
            if offered:
                self.poke(rec)

    def shown(self, messages: List[Dict[str, Any]], proposals: bool, did: Optional[Dict[str, List[Dict[str, Any]]]] = None, said: Optional[Dict[str, str]] = None,
              files: Optional[Dict[str, List[str]]] = None) -> List[Dict[str, Any]]:
        """The agent's messages as the person sees them: the proposal block is cut out of `text`; with `proposals`, a message that had a block gets `proposals`, checked against the rows of this moment.
        `did`: the results kept for each turn id; a proposal whose turn has results gets `auto` (the verdict of its result, matched by its position `n`) and, when the result has them, `why` and `did: {status, said, at}`.
        `said`: the person's words of each turn id (kept for the callers; 1.10: they no longer go into a message). The `text` of a `send` that came as `fields` is the message `superprompt` composes from the fields (what the board sends when it acts itself, and what the card sends when the person presses).
        `files` (1.9.11): the paths of the files the person attached, by turn id. A `new` proposal's `files` become `[{path, name, ok, why?}]` (`superfiles.view`): those it named, or the turn's when it named none."""
        found: Optional[Dict[str, Any]] = None
        made: Optional[Dict[str, str]] = None
        out: List[Dict[str, Any]] = []
        for message in messages:
            if message["role"] != "agent":
                out.append(message)
                continue
            text, raw = superact.split(supermemory.split(message["text"])[0])
            message = dict(message, text=text)
            if "follow" in message:  # why the super agent woke: the first line of this answer
                message["woke"] = superfollow.woke(self.root, message.pop("follow"))
            if proposals and raw is not None:
                if found is None:
                    try:
                        found = self.rows()
                    except Exception:  # noqa: BLE001 - no rows: nothing can be judged
                        found = {}
                served = self.served() if callable(self.served) else None
                try:
                    top = int(taskreview.settings(self.root)["max_n"])
                except Exception:  # noqa: BLE001 - no setting: the default cap
                    top = superact.MAX_CHECKS
                raw = superlearn.expand(self.root, raw)[0]  # a routine of the agent's becomes the board's own steps (a card in trial)
                message["proposals"] = superact.check(raw, found.get("rows") if isinstance(found, dict) else None, list(served) if served is not None else None, max_checks=top)
                turn = message["id"][:-len(":agent")] if message["id"].endswith(":agent") else ""
                for place, one in enumerate(message["proposals"]):
                    if one.get("kind") == "new" and turn:
                        one["card"] = superexec.cid_of(turn, place)  # the id the form's Create carries, so the journal says this card made it
                        if not one.get("ok") and one.get("why") == "taken":
                            if made is None:
                                made = self.made()
                            if one["card"] in made:
                                one["done"] = {"what": "created", "at": made[one["card"]]}
                    if one.get("kind") == "new" and one.get("ok"):
                        refs = one.get("files") or (files or {}).get(turn) or []
                        one["files"] = superfiles.view(self.root, refs) if refs else []
                        if one.get("presets"):  # 1.9.18: each preset judged now by the New task form's own checks; `form` is what the card's Create fills in
                            one["presets"] = supernew.judge(self.root, one["presets"], str(one.get("task_kind") or ""))
                            one["form"] = supernew.form(one["presets"])
                    if one.get("kind") == "routine" and one.get("ok") and turn:
                        one["card"] = superexec.cid_of(turn, place)  # the id the card is pressed with (`routine-go`): the same the runner kept when it saw the card
                    if one.get("kind") == "send" and one.get("ok") and isinstance(one.get("fields"), dict):
                        row = superact.row_of(found.get("rows") if isinstance(found, dict) else None, one.get("task"))
                        if row is not None and row.get("waiting_why") not in superexec.OWN_WORDS:
                            made = superprompt.compose(self.root, row, one["fields"])
                            if made.get("text"):
                                one["text"] = made["text"]
                                superlearn.note_rule_used(self.root, made.get("used"), f"{turn}:{place}")  # the counted rules that went into this card (once for each proposal)
                    if one.get("kind") == "follow" and one.get("on"):
                        one["thing"] = superfollow.thing_of(self.root, one["on"], one.get("connection") or "")
                results = (did or {}).get(turn) if turn else None
                if results is not None:
                    by_n = {item.get("n"): item for item in results}
                    for place, one in enumerate(message["proposals"]):
                        got = by_n.get(place)
                        if got is None:
                            continue
                        one["auto"] = got.get("verdict")
                        if got.get("why") and one.get("ok"):  # the board's reason for leaving an ok proposal to the person; a proposal the check refuses keeps the check's reason (it was `taken` after the person's own Create)
                            one["why"] = got["why"]
                        if isinstance(got.get("sent"), str) and got["sent"]:
                            one["text"] = got["sent"]  # what really went to the task; a text composed now could differ (the task's wait changed since)
                        if got.get("status") or got.get("said"):
                            one["did"] = {"status": got.get("status") or "", "said": got.get("said") or "", "at": got.get("at") or "", **({"file": got["file"]} if isinstance(got.get("file"), str) else {}), **({"cid": got["cid"]} if isinstance(got.get("cid"), str) and got["cid"] else {}), **({"undo": got["undo"]} if isinstance(got.get("undo"), dict) else {})}
            out.append(message)
        return out

    # -- the history of earlier days --

    def history(self) -> Dict[str, Any]:
        """`{days: [{day, turns, spent, archived}]}`, newest first, the archived ones too (the page shows them on request). A file that cannot be read is left out."""
        with self.lock:
            self.load()  # a day that just ended goes into the history first
            days = []
            for archived in (False, True):
                folder = history_dir(self.root, archived)
                for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
                    found = self.read_day(path)
                    if found:
                        days.append({"day": found["day"], "turns": len(found["exchanges"]) + len(found["asks"]) + len(found["says"]), "spent": found.get("spent") or 0, "archived": archived})
            days.sort(key=lambda one: one["day"], reverse=True)
            return {"days": days}

    def read_day(self, path: Path) -> Optional[Dict[str, Any]]:
        try:
            found = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return None
        if not isinstance(found, dict) or found.get("day") != path.stem or not isinstance(found.get("exchanges"), list):
            return None
        found["exchanges"] = [item for item in found["exchanges"] if isinstance(item, dict) and item.get("turn") and isinstance(item.get("you"), str)]
        found["asks"] = [item for item in found.get("asks") or [] if superroute.valid(item)] if isinstance(found.get("asks"), list) else []
        found["says"] = [item for item in found.get("says") or [] if superroute.valid_say(item)] if isinstance(found.get("says"), list) else []
        return found

    def where(self, day: str) -> Optional[Path]:
        for archived in (False, True):
            path = history_dir(self.root, archived) / f"{day}.json"
            if path.is_file():
                return path
        return None

    def history_day(self, day: Any) -> Dict[str, Any]:
        """One earlier day: `{ok, day, spent, archived, messages}` (as `messages_of` gives them), or `{ok: false, why: missing}`."""
        day = str(day or "")
        with self.lock:
            self.load()  # a day that just ended goes into the history first
            path = self.where(day) if DAY.match(day) else None
            found = self.read_day(path) if path else None
            if not found:
                return {"ok": False, "why": "missing"}
            return {"ok": True, "day": day, "spent": found.get("spent") or 0, "archived": path.parent.name == "archived", "messages": [superroute.drawn(message) if message.get("role") == "agent" else message for message in self.shown(messages_of(found["exchanges"]), False)], "asks": [superroute.public(item) for item in found["asks"]], "says": [superroute.drawn(item) for item in found["says"] if isinstance(item, dict)], **({"accounts": found["accounts"]} if isinstance(found.get("accounts"), dict) else {})}

    def history_act(self, day: Any, action: Any) -> Dict[str, Any]:
        """Archive an earlier day (hidden from the list), restore it, or delete it for good. `{ok: true}`, or `{ok: false, why: missing | today | action | error}`."""
        day, action = str(day or ""), str(action or "")
        if action not in ACTIONS:
            return {"ok": False, "why": "action"}
        if day == self.now().date().isoformat():
            return {"ok": False, "why": "today"}
        with self.lock:
            self.load()
            path = self.where(day) if DAY.match(day) else None
            if not path:
                return {"ok": False, "why": "missing"}
            try:
                if action == "delete":
                    path.unlink()
                else:
                    target = history_dir(self.root, action == "archive") / f"{day}.json"
                    if target != path:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        os.replace(path, target)
            except OSError:
                return {"ok": False, "why": "error"}
            return {"ok": True}

    def keep_files(self, files: List[Dict[str, Any]]) -> List[Dict[str, str]]:
        """1.9.2 (N1): write the attached files (checked by `chatsend.attachments`) under `.harness/runtime/super-files/<day>/` and answer `[{name, path, type}]` (`path` from the board's folder). Folders older than FILES_KEEP_DAYS go.
        The super agent's turn is words only (the queue holds words), so the agent is told where to read each file. An OSError leaves the files out: the words still go."""
        out: List[Dict[str, str]] = []
        day = self.now().strftime("%Y%m%d")
        base = runtime_dir(self.root) / FILES_DIR
        folder = base / day
        try:
            folder.mkdir(parents=True, exist_ok=True)
            cutoff = (self.now() - timedelta(days=FILES_KEEP_DAYS)).strftime("%Y%m%d")
            for old in base.iterdir():
                if old.is_dir() and old.name.isdigit() and old.name < cutoff:
                    shutil.rmtree(old, ignore_errors=True)
            for item in files:
                name = re.sub(r"[^A-Za-z0-9._ -]", "_", str(item["label"]))[-80:].strip(" .") or "file"
                target = folder / f"{uuid.uuid4().hex[:6]}-{name}"
                target.write_bytes(base64.b64decode(item["data"]))
                out.append({"name": str(item["label"])[:80], "path": os.path.relpath(str(target), str(self.root)).replace(os.sep, "/"), "type": str(item["contentType"])})
        except OSError:
            return out
        return out

    def relay_card(self, item: Dict[str, Any]) -> str:
        """The answer of a relay turn, with a `send` (or, for a closed task, `reopen`) proposal for its task: the agent's own when it gave one, else one made here from the person's words. Never raises."""
        text, task = str(item.get("agent") or ""), str(item.get("about") or "")
        try:
            shown, raw = superact.split(text)
            items = [one for one in raw if isinstance(one, dict)] if isinstance(raw, list) else []
            if any(one.get("kind") in ("send", "reopen") and one.get("task") == task for one in items):
                return text
            row = superact.row_of((self.rows() or {}).get("rows") or [], task)
            kind = "reopen" if isinstance(row, dict) and row.get("status") == "closed" else "send"
            made = [{"kind": kind, "task": task, "text": str(item.get("words") or "")[:superact.MAX_SEND]}] + items[:superact.MAX_ITEMS - 1]
            return (shown + "\n" if shown else "") + superact.OPEN + json.dumps(made, ensure_ascii=False) + superact.CLOSE
        except Exception:  # noqa: BLE001 - a helper: the answer as it came
            return text

    def about_of(self, about: Any) -> Tuple[str, str]:
        """The task a relay names, as the board lists it, and the proposal kind for it (`send`, or `reopen` for a closed one): ("", "") when it is no task of the board."""
        if not isinstance(about, str) or not about.strip() or len(about) > MAX_ABOUT:
            return "", ""
        try:
            row = superact.row_of((self.rows() or {}).get("rows") or [], about.strip())
        except Exception:  # noqa: BLE001 - no rows: no relay
            row = None
        if not isinstance(row, dict) or row.get("status") not in ("open", "closed"):
            return "", ""
        return superview.name_of(row) or about.strip(), "reopen" if row.get("status") == "closed" else "send"

    @staticmethod
    def _newest_words(rec: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """The newest exchange that began with the person's words (not a reading of staff mode, not a lesson, not taken back): the one `halt` can take back while it has no end."""
        return next((item for item in reversed(rec["exchanges"]) if item.get("kind") not in (superstops.KIND, superevents.KIND, superfollow.KIND, superlearn.KIND) and not item.get("withdrawn")), None)

    def halt(self, withdraw: Any = False) -> Dict[str, Any]:
        """The person stops the answer that is being written (the stop key), or takes their newest words back (`withdraw`: the turn is stopped and the exchange is not shown any more; the words come back for the input).
        `{ok: true, text?}` or `{ok: false, why: gone | asleep | timeout | error}`. Only the newest exchange, and only while it has no answer."""
        with self.lock:
            rec = self.load()
            if self.sync(rec):
                self.save(rec)
            last = self._newest_words(rec)
            if last is None or last.get("end"):
                return {"ok": False, "why": "gone"}
            turn, words = last["turn"], str(last.get("you") or "")
        why = ""
        try:
            self.link.super_stop()
        except vslink.Refused as error:
            why = "asleep" if error.why in ("off", "not-ready") else "gone" if error.why == "no-turn" else error.why
        except Exception:  # noqa: BLE001 - the host's words are not for the page
            why = "error"
        if why and not (withdraw and why == "gone"):
            return {"ok": False, "why": why}
        with self.lock:
            rec = self.load()
            for item in rec["exchanges"]:
                if item.get("turn") == turn and withdraw:
                    item["withdrawn"] = True
                    item.pop("act", None)
            if self.sync(rec) or withdraw:
                self.save(rec)
            self.poke(rec)
        self.wake.set()
        return {"ok": True, **({"text": words} if withdraw else {})}

    def ask(self, text: Any, token: Any = None, picked: Any = None, redo: Any = None, lang: Any = None, files: Any = None, about: Any = None) -> Dict[str, Any]:
        """The person's words go to the agent with the digest. `{ok: true}` or `{ok: false, why}`. Words the link refused because nobody could judge the turn (GUARDED) wait in the queue:
        `{ok: true, queued: true, id, why: unguarded, guard}`; `/api/guardon` sends them.
        `token`: the pairing token of the browser that typed; the newest is kept in memory only (`self.pairing`) for `run`. `picked`: `{ref, task}` when the person pressed a candidate button; anything else is dropped.
        It sends and presses nothing more than the turn itself: what the turn asked is carried out by `tick`."""
        words = str(text or "").strip()
        if redo or words.split(None, 1)[:1] == ["/redo"]:
            return self.correct(words, redo, token)
        try:
            attached = chatsend.attachments(files)  # 1.9.2 (N1): the options menu's files; ValueError: file-count | file-big | file-bad
        except ValueError as error:
            return {"ok": False, "why": str(error)}
        if lang not in (None, "") and lang not in LANG_LINES:
            return {"ok": False, "why": "request"}
        if not words and not attached:
            return {"ok": False, "why": "empty"}
        if len(words) > MAX_TEXT:
            return {"ok": False, "why": "long"}
        if isinstance(token, str) and token:
            self.pairing = token
        task, relay = self.about_of(about) if words else ("", "")  # a relay: the words are for one task, and the answer is a card the person presses
        extra, shown = "", ("@" + task + " " + words if task else words)
        if attached:
            kept = self.keep_files(attached)
            names = ", ".join(item["name"] for item in kept) or ", ".join(str(item["label"])[:80] for item in attached)
            shown = (shown + "\n" if shown else "") + core_messages.text("super.ask.files", names=names)
            if kept:
                extra += "\n" + superfiles.ATTACHED_LINE + "; ".join(f"{item['path']} ({item['type']})" for item in kept)
        self.reply_lang = lang if lang in LANG_LINES else ""
        if lang in LANG_LINES:
            extra += "\n" + LANG_LINES[lang]
        extra = extra[:MAX_EXTRA]
        pick = picked_of(picked)
        with self.lock:
            rec = self.load()
            if self.sync(rec):
                self.save(rec)
            if pick and not any(item.get("kind") == "ask" and isinstance(item.get("you"), str) and item["you"].strip() == words for item in rec["exchanges"]):
                pick = None  # a pick counts only with words the person typed in an earlier ask of today: never with words the agent wrote (the `ref` of its pick item; review 2026-11-29, B1)
            waiting = bool(rec["queued"])  # words already wait (they could not go out): these come after them
        guarded = False
        if not waiting:
            done = self.turn("ask", (RELAY_ASK.format(task=task, kind=relay) + words if task else "Person asks: " + (shown or words)) + extra, shown, words, pick, files=superfiles.of_turn(extra), about=task)
            guarded = done.get("why") == GUARDED  # nobody could judge the turn: the words wait (`/api/guardon` sends them once the person turned the extension on)
            if done.get("why") != "busy" and not guarded:
                if done.get("ok"):
                    self.note_pick(pick)  # the press counts when its words were taken
                return done
        with self.lock:
            rec = self.load()
            if len(rec["queued"]) >= MAX_QUEUED or sum(len(item["text"]) for item in rec["queued"]) + len(shown) > MAX_QUEUE_CHARS:
                return {"ok": False, "why": "queue-full"}
            item = {"id": "q-" + uuid.uuid4().hex[:10], "text": shown, "at": utc_now(), **({"picked": pick} if pick else {}), **({"extra": extra} if extra else {}), **({"about": task, "relay": relay, "words": words} if task else {})}
            rec["queued"].append(item)
            self.save(rec)
            if guarded:
                self.held, self.retry_at = GUARDED, time.time() + RETRY_AFTER
            elif self.sync(rec):  # the turn may have ended since: `tick` sends the words
                self.save(rec)
            self.poke(rec)
        self.note_pick(pick)
        if guarded:
            return {"ok": True, "queued": True, "id": item["id"], "why": GUARDED, "guard": self.guard()}
        return {"ok": True, "queued": True, "id": item["id"]}

    def guard(self) -> Dict[str, Any]:
        """(hook extension) What the link's guard says of the super chat (`vslink.guard_view`: state, why, reason), or {}: why its turns are not sent, and so which button the page shows
        (`why` off: Turn on and send; any other: Check again)."""
        try:
            found = self.link.guard_of(vslink.SUPER_KEY)
        except Exception:  # noqa: BLE001 - a link without a guard (tests, an older link) says nothing
            return {}
        return vslink.guard_view(found) if isinstance(found, dict) and found else {}

    def retry_now(self) -> bool:
        """After the person turned the extension on, or checked again (`/api/guardon` for the super chat): the queued words go out at the next look, not RETRY_AFTER later. True when words wait."""
        with self.lock:
            self.retry_at = 0.0
            waiting = bool(self.load()["queued"])
        self.wake.set()
        return waiting

    def correct(self, text: str, change: Any, token: Any = None) -> Dict[str, Any]:
        """A correction of one change the agent made to its home (`/redo <words>`, or the button with `change`: `H<n>`): the words and the change's before and after go to the agent as a turn of kind `redo`, which may change the home and presses nothing.
        Words that are only `/redo` are answered by code (`{ok: true, answered: true, text}`): no turn, no call. No `change` given: the newest change of today. `{ok: false, why: change}` when there is none."""
        words = text[5:].strip() if text.split(None, 1)[:1] == ["/redo"] else text
        if not words:
            return {"ok": True, "answered": True, "text": supermemory.redo_line()}
        if len(words) > MAX_TEXT:
            return {"ok": False, "why": "long"}
        cid = change if isinstance(change, str) and change else supermemory.latest(self.root, self.now().date().isoformat())
        if not cid or supermemory.read_change(self.root, cid) is None:
            return {"ok": False, "why": "change"}
        if isinstance(token, str) and token:
            self.pairing = token
        request, shown = supermemory.redo_request(self.root, cid, words), "/redo " + words
        with self.lock:
            rec = self.load()
            if self.sync(rec):
                self.save(rec)
            waiting = bool(rec["queued"])
        if not waiting:
            done = self.turn("redo", request, shown, words, redo=cid)
            if done.get("why") != "busy":
                return done
        with self.lock:
            rec = self.load()
            if len(rec["queued"]) >= MAX_QUEUED or sum(len(item["text"]) for item in rec["queued"]) + len(words) > MAX_QUEUE_CHARS:
                return {"ok": False, "why": "queue-full"}
            item = {"id": "q-" + uuid.uuid4().hex[:10], "text": words, "at": utc_now(), "redo": cid}
            rec["queued"].append(item)
            self.save(rec)
            if self.sync(rec):
                self.save(rec)
            self.poke(rec)
            return {"ok": True, "queued": True, "id": item["id"]}

    def unqueue(self, ident: Any) -> Dict[str, Any]:
        """Take back queued words before they are sent: `{ok: true}`, or `{ok: false, why: gone}` (sent already, or never there)."""
        with self.lock:
            rec = self.load()
            if self.sync(rec):
                self.save(rec)
            self.poke(rec)
            kept = [item for item in rec["queued"] if item["id"] != ident]
            if len(kept) == len(rec["queued"]):
                return {"ok": False, "why": "gone"}
            rec["queued"] = kept
            self.save(rec)
            return {"ok": True}

    def summary(self) -> Dict[str, Any]:
        """A request for the short summary (when the person presses for it; nothing asks for it by itself)."""
        return self.turn("summary", SUMMARY_ASK + self.lang_line(), SUMMARY_SHOWN)  # E1: a button, not words: the reply language (`lang_line`) goes with it

    report_names: Any = ()  # the tasks the running `report` call was asked for, and how many open ones have no brief (memory only; set under the lock for the one call)
    report_more = 0

    def report(self, names: Any = None) -> Dict[str, Any]:
        """The person pressed "Report": a progress report of the tasks that have a brief (REPORT_BRIEFS at most, longest-waiting first; or the tasks in `names`, the short names the digest shows, in that order).
        `{ok: true}` or `{ok: false, why}`; `empty` when no open task is left to report. Like `summary()` it is a button: while a turn runs it is refused (`busy`), never queued. Nothing is carried out for the turn (`sync` marks only `ask` turns)."""
        wanted = [name for name in names if isinstance(name, str)] if isinstance(names, (list, tuple)) else []
        wanted = list(dict.fromkeys(wanted))
        with self.lock:
            try:
                open_rows = [row for row in (self.rows().get("rows") or []) if isinstance(row, dict) and row.get("status") == "open"]
                if not [row for row in open_rows if not wanted or superview.name_of(row) in wanted]:
                    return {"ok": False, "why": "empty"}
            except Exception:  # noqa: BLE001 - no rows, no report
                return {"ok": False, "why": "error"}
            self.report_names, self.report_more = tuple(wanted), 0
            try:
                done = self.turn("report", REPORT_ASK + self.lang_line(), REPORT_SHOWN + (": " + ", ".join(wanted) if wanted else ""))
                if done.get("ok") and self.report_more:
                    rec = self.load()
                    if rec["exchanges"]:
                        rec["exchanges"][-1]["more"] = self.report_more  # the answer the person sees says it too (`messages_of`)
                        self.save(rec)
                return done
            finally:
                self.report_names, self.report_more = (), 0

    def report_briefs(self, found: Dict[str, Any], view: Dict[str, Any]) -> str:
        """The text a `report` turn carries after the digest: the briefs (the open tasks of `self.report_names`, else all; the waiting ones first in the view's order, then the rest in board order; REPORT_BRIEFS at most),
        one line when open tasks have no brief (`self.report_more` keeps the number), and the skill `report/SKILL.md` cut to REPORT_SKILL_CHARS under REPORT_HOW."""
        rows = [row for row in (found.get("rows") if isinstance(found, dict) else None) or [] if isinstance(row, dict) and row.get("status") == "open"]
        by_name = {superview.name_of(row): row for row in rows}
        if self.report_names:
            pool = [by_name[name] for name in self.report_names if name in by_name]
        else:
            first = [by_name[name] for name in dict.fromkeys(str(item["task"]) for item in view.get("items") or []) if name in by_name]
            pool = first + [row for row in rows if row not in first]
        chosen = pool[:REPORT_BRIEFS]
        self.report_more = len(pool) - len(chosen)
        parts = [f"Brief of {superview.name_of(row)}:\n{superbrief.brief(self.root, row)}" for row in chosen]
        if self.report_more:
            parts.append(f"{self.report_more} more open task{' has' if self.report_more == 1 else 's have'} no brief.")
        skill = superskills.find(self.root, "report", "SKILL.md").get("text") or ""
        if skill.strip():
            parts.append(REPORT_HOW + "\n" + skill.strip()[:REPORT_SKILL_CHARS])
        return "\n\n".join(parts)

    def briefs(self, found: Dict[str, Any], view: Dict[str, Any], words: str, rec: Optional[Dict[str, Any]] = None, about: str = "", again: bool = False, who: Optional[Dict[str, Any]] = None) -> str:
        """The briefs of the tasks that get one (`superbrief.chosen`: the ones the words name, and the top waiting one; for the summary only that one). Empty text when none.
        1.9.20: every task the words name gets a brief (no limit for the named ones), and, with `rec` given and no relay (`about`), what its chat said in its last turn (`superchats`); `self.chats_given` then holds
        what was given, for the exchange. `again`: give the chats' text whole even when this chat had it (the chat is made anew). `who` (`supercand.find` of this turn): who the words name, the picked task
        first. Who is named is decided there, once, for the briefs and for the candidate line (1.10, walk W7-04: the turn carried the brief of the task not picked and none of the picked one)."""
        rows = found.get("rows") if isinstance(found, dict) else None
        items = view.get("items") or []
        open_rows = {superview.name_of(row): row for row in rows or [] if isinstance(row, dict) and row.get("status") == "open"}
        said = [str(name) for name in (who or {}).get("named") or []]
        pick = str(((who or {}).get("picked") or {}).get("task") or "")
        named = [open_rows[name] for name in ([pick] if pick in said else []) + [name for name in said if name != pick] if name in open_rows]
        chosen = superbrief.chosen(words, rows or [], str(items[0]["task"]) if items else "", only_waiting=not words, said=named)
        chosen = named + [row for row in chosen if row not in named]
        out = [f"Brief of {superview.name_of(row)}:\n{superbrief.brief(self.root, row)}" for row in chosen]
        self.chats_given = {}
        if rec is not None and named and not about:
            try:
                fresh = again or not rec.get("chat") or superspare.leave(self, rec)
                text, self.chats_given = superchats.blocks(self.link, [(superview.name_of(row), str(row["task"])) for row in named], {} if fresh else superchats.seen_of(rec))
            except Exception:  # noqa: BLE001 - a helper: the briefs go without it
                text, self.chats_given = "", {}
            if text:
                out.append(text)
            if len(named) > 1:
                out.append(superchats.MANY)
        return "\n\n".join(out)

    def turn(self, kind: str, request: str, shown: str, words: str = "", picked: Optional[Dict[str, str]] = None, redo: str = "", files: Optional[List[str]] = None, about: str = "") -> Dict[str, Any]:
        with self.lock:
            rec = self.load()
            if self.sync(rec):
                self.save(rec)
            superspare.follow(self, rec)  # 1.9.20: as `tick` does: words that come right after a compaction ended, before the next round, carry the stable block too
            return self.launch(rec, kind, request, shown, words, picked=picked, redo=redo, files=files, about=about)

    def launch(self, rec: Dict[str, Any], kind: str, request: str, shown: str, words: str = "", parts: Optional[List[str]] = None, drop: Optional[List[str]] = None, picked: Optional[Dict[str, str]] = None, redo: str = "", files: Optional[List[str]] = None, about: str = "", extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """The checks and the send of one turn on `rec` (already synced and saved; no `sync` here, so `ended` can use it). `parts`: the sentences shown one by one; `drop`: the ids of the queued words this turn carries, removed in the same write that adds the exchange.
        `picked`: the candidate button the person pressed, kept on the exchange. `files` (1.9.11): the paths of the files the person attached to these words, kept on the exchange: a `new` proposal of
        this turn that names none takes them (`shown`). `about`: the task a relay names (its words are kept as `words`): the proposals of such a turn are cards, never pressed by the board (`carry`). `extra`: more fields of the exchange, kept in the same write that records it (`superevents`: which rows the turn asks)."""
        with self.lock:
            if not self.power.is_on():
                return {"ok": False, "why": "off"}  # 1.10: Super is closed: no turn of any kind (the person's words stay queued, advice and summaries wait)
            if not self.link.status().get("ready"):
                return {"ok": False, "why": "asleep"}
            if self.spent(rec) >= limit_of(self.root) + self.extra_of(rec):
                return {"ok": False, "why": "limit"}
            if self.running(rec):
                return {"ok": False, "why": "busy"}
            try:
                found = self.rows()
                view = superview.build(found)
                closed = closed_names(found)
            except Exception:  # noqa: BLE001 - no digest, no turn
                return {"ok": False, "why": "error"}
            self.sending = True
        who_named = supercand.find(words, found.get("rows"), picked)  # who the words name: once, for the briefs and for the candidate line (it never raises)
        try:
            more = "" if kind in (superstops.KIND, superevents.KIND, superfollow.KIND, "redo", superlearn.KIND) else self.report_briefs(found, view) if kind == "report" else self.briefs(found, view, words, rec, about, who=who_named)  # a stop turn carries the briefs of its own tasks (its request holds them)
        except Exception:  # noqa: BLE001 - a brief must never stop a turn
            more = ""
        given = dict(getattr(self, "chats_given", None) or {}) if more and kind not in (superstops.KIND, superevents.KIND, superfollow.KIND, "redo", superlearn.KIND, "report") else {}  # 1.9.20: the chats' text this turn carries, kept on the exchange
        more_again = more
        if given and rec.get("chat"):
            try:
                more_again = self.briefs(found, view, words, rec, about, again=True, who=who_named)  # for a chat the host lost and that is made again: it has seen nothing
            except Exception:  # noqa: BLE001
                more_again = more
        who = ""
        if kind == "ask" and words:
            try:
                who = supercand.line(who_named)  # who the words may mean, or the candidate the person pressed: the agent's rules know these two lines
            except Exception:  # noqa: BLE001 - a helper: no line
                who = ""
        forms = superfollow.forms_line(self.root) if kind == "ask" else ""
        told_forms = next((item.get("forms") for item in reversed(rec["exchanges"]) if item.get("chat") == rec["chat"] and "forms" in item), None) if rec["chat"] else None
        context = self.context(rec, kind, found)  # the stable block, the last exchanges of a new chat, the lines made by code
        fresh_chat = context["fresh"]
        was_owed = bool((rec.get("stable") or {}).get("owed"))  # as stored, also when this turn opens the chat
        if kind == superlearn.KIND:  # the tidy carries its own material (the rules and facts): no stable block, no recent exchanges, no digest of tasks. A chat it opens has been told nothing of the home yet
            context.update(stable="", stable_full="", recent="", fp="" if fresh_chat else str((rec.get("stable") or {}).get("fp") or ""))

        def compose(forced: bool) -> str:
            stable = context["stable_full"] if forced or fresh_chat else context["stable"]
            recent = context["recent"]  # set only for a new chat, or one that is still owed it
            told = "" if kind == superlearn.KIND else digest(view, self.now().strftime('%H:%M'), closed, found.get('rows'))
            if kind in (superevents.KIND, superfollow.KIND):  # nobody is at the screen and its answer may start a task: of the tasks and cards only the head line (counts and the time), no name, title or other text an agent wrote
                told = told.split("\n", 1)[0]
            head = "\n" if kind == superlearn.KIND else f"{told}\n\n"
            return f"{MARKER}\n{head}" + ((more_again if forced else more) + "\n\n" if more else "") + (who + "\n\n" if who else "") + (forms + "\n\n" if forms and (forced or fresh_chat or forms != told_forms) else "") + (stable + "\n\n" if stable else "") + (recent + "\n\n" if recent else "") + request

        done: Dict[str, Any] = {}
        why = ""
        try:
            done = self.send(rec, compose(False), fresh_chat, lambda: compose(True))
        except vslink.Refused as error:
            why = "asleep" if error.why in ("off", "not-ready") else "busy" if error.why == "not-idle" else error.why
        except Exception:  # noqa: BLE001 - the host's words are not for the page
            why = "error"
        with self.lock:
            self.sending = False
            if why == "timeout":  # the chat may have been made after the wait ended: keep it, so the next ask does not make a second one
                made = getattr(self.link, "super_chat", None)
                rec = self.load()
                if isinstance(made, dict) and made.get("chat") and not rec["chat"]:
                    rec.update(session=str(made.get("session") or ""), chat=str(made["chat"]))
                    self.save(rec)
            if why:
                return {"ok": False, "why": why}
            rec = self.load()  # the day may have turned while the host was told: the turn belongs to the chat that got it
            if rec["chat"] and rec["chat"] != done["chat"]:  # a new chat in the same day: what the old one spent stays counted
                rec.update(prior_nano=float(rec.get("prior_nano") or 0) + float((rec.get("cost") or {}).get("nano") or 0), sdk="", cost={"session": "", "pos": 0, "nano": 0}, compact=None, switch=False, size=None)
            if done.get("warm_nano"):  # 1.9.20: the day counted the standby's warm-up when it ended; the events file of this chat has it too
                rec["warm_nano"] = float(rec.get("warm_nano") or 0) - float(done["warm_nano"])  # below zero on a later day: the warm-up was counted the day before
            new_chat = rec["chat"] != done["chat"]
            # `owed`: an event turn opened this chat, so it has not had the whole block or the answers of the talk before it: the first turn of the person carries them
            if kind == superevents.KIND:
                owed = new_chat or context["owed"]
                if new_chat and not fresh_chat:  # the host had lost the chat: what the old one was told does not count, the new one got this turn's block
                    context["fp"] = context.get("mark", "")
            else:
                owed = kind == superlearn.KIND and was_owed  # a tidy turn never sets it and does not use it up
                if owed and new_chat:  # the tidy's new chat got no block
                    context["fp"] = ""
            rec.update(session=done["session"], chat=done["chat"])
            rec["stable"] = {"fp": context["fp"], **({"owed": True} if owed else {})}  # what the chat has been told of its home (it was in this turn when it changed or the chat is new)
            self.version += 1
            rec["exchanges"].append({"turn": done["turn"], "chat": done["chat"], "kind": kind, "you": shown, "you_at": utc_now(), "sent_ts": time.time(), "agent": None, "agent_at": "", "end": "", **({"parts": list(parts)} if parts else {}), **({"picked": dict(picked)} if picked else {}), **({"redo": redo} if redo else {}), **({"files": list(files)} if files else {}), **({"chats": given} if given else {}), **({"about": about, "words": words} if about else {}), **({"forms": forms} if forms else {}), **(extra or {})})
            if drop:
                self.sent.update(drop)
                rec["queued"] = [item for item in rec["queued"] if item["id"] not in drop]
            self.watched = done["chat"]
            if kind == "ask" and self.pairing:
                self.tokens[str(done["turn"])] = self.pairing
                for old in list(self.tokens)[:-TOKENS_KEPT]:
                    self.tokens.pop(old, None)
            self.save(rec)
            self.poke(rec)
        return {"ok": True}

    # -- acting, and the thread that does it --

    @property
    def loops(self) -> Optional[Any]:
        """The follow-up book (`superloops.Loops`): `talk` carries its summary for the tray, and what ends there wakes this chat (`superfollow`)."""
        return self._loops

    @loops.setter
    def loops(self, book: Optional[Any]) -> None:
        self._loops = book
        if isinstance(book, superloops.Loops):
            book.waker = self.nudge
            self.follower = superfollow.Watcher(self.root, book, threaded=self.threaded_follow)
            book.watcher = self.follower.poke
            self.follower.poke()  # what was open before a restart is looked at again

    def pending(self, rec: Dict[str, Any]) -> bool:
        """Is there something `tick` has to look at again: a turn that runs, words that wait, or an ended turn that is not carried out yet."""
        return bool(self.pending_but_running(rec) or any(not item.get("end") for item in rec["exchanges"]))

    def pending_but_running(self, rec: Dict[str, Any]) -> bool:
        """`pending` without the turn that only runs on: what needs a look soon whatever the turn does."""
        return bool(self.acting or rec.get("queued") or self.held_now() or self.advice.waiting() or rec.get("compact") or self.stops.waiting() or superevents.wants(self, rec) or superfollow.wants(self, rec) or superlearn.wants(self) or self.owed(rec))

    @staticmethod
    def pause_for(waited: float) -> float:
        """1.9.6 (D11): the pause between rounds when the only thing pending is a turn that has run on for `waited` seconds. The end of a turn is then seen at most 15 s late, and only after it ran for 3 minutes."""
        for until, pause in TICK_WAIT_STEPS:
            if waited < until:
                return pause
        return TICK

    def held_now(self) -> bool:
        try:
            return bool(callable(self.holding) and self.holding())
        except Exception:  # noqa: BLE001 - a helper
            return False

    def nudge(self) -> None:
        """Wake the thread after something was held from outside the thread (a redo that holds again)."""
        with self.lock:
            self.poke(self.load())

    def owed(self, rec: Dict[str, Any]) -> List[Dict[str, Any]]:
        """The ended `ask` turns that are not carried out yet, oldest first."""
        if self.run is None:
            return []
        return [item for item in rec["exchanges"] if item.get("act") and "did" not in item and item["turn"] not in self.acted and item.get("kind") == "ask" and item.get("end") == "complete" and not item.get("withdrawn")]

    def tick(self) -> bool:
        """One round of the work that must not hold the lock. (a) under the lock: load, `sync`, save; (b) outside it: for each ended `ask` turn that is not carried out, `run(turn_id, "ask", words, agent_text, picked, token)`
        (`token`: the pairing token known when this process sent the turn; None for a turn it did not send, e.g. one found after a restart, so nothing is pressed for it), then under the lock its results are kept on the exchange as `did`; (c) the queued words go out as one next turn.
        The results of a turn are kept before the queued words go out, so the next turn's digest shows what was done. While (b) works `running` is True, so new words queue. Turns of another kind are never passed to `run`.
        True when something is still pending."""
        todo: List[Dict[str, Any]] = []
        with self.lock:
            self.round = None
            rec = self.load()
            if self.sync(rec):
                self.save(rec)
            first, first_at = copy.deepcopy(rec), self.gen  # 1.9.6 (D11): used again below when no write came between (one read of the file a round, not two)
            todo = [dict(item) for item in self.owed(rec)]
            if todo:
                self.acting = True
        try:
            for item in todo:
                self.carry(item)
        finally:
            if todo:
                with self.lock:
                    self.acting = False
        if callable(self.release) and self.held_now():
            try:
                self.release()  # outside the lock: it presses (the held ones that are due), and a press may take long
            except Exception:  # noqa: BLE001 - one bad round must not stop the thread
                pass
        with self.lock:
            before = self.gen
            rec = copy.deepcopy(first) if before == first_at else self.load()
            self.sync(rec)  # again: a record that could not be written still shows its ended turn here
            superspare.follow(self, rec)  # 1.9.20: a compaction that ended is noticed before the queued words go out, so they carry the stable block again
            if self.gen == before:
                self.round = copy.deepcopy(rec)  # 1.9.6 (D11): the stops, the learn turn and the check below take this one, not a file each (a write drops it)
        self.ended(rec, False)  # `launch` takes and releases the lock itself, so the host is told outside it. A turn that ended since (a) counts as running (`owed`): the next round carries it out first
        superchats.keep(self)  # 1.9.20: the whole text of each task's last ended turn, in its file (a write only when a turn ended since)
        superevents.step(self)  # a failed job of the watch list: the answer of an event turn is read, waiting rows are asked (before the advice and the summaries: it is what nobody at the screen waits for)
        superfollow.step(self)  # a follow-up that ended: the person is told, by a turn or by one line
        superadvice.step(self)  # 1.9.20: a requirement or plan that waits gets its advice first, with no batch
        superstops.step(self)  # the summaries of stops that ended are read; a due one is sent (the person's queued words had their chance above)
        superspare.step(self)  # 1.9.20: a compaction that is due or runs, and the standby chat for the next switch
        superlearn.step(self)  # the daily tidy, when it is due (the page is open, the chat idle, nothing queued)
        try:
            rec = self.load_round()
        finally:
            self.round = None
        with self.lock:
            self.only_wait = self.pending(rec) and not self.pending_but_running(rec)
            return self.pending(rec)

    def carry(self, item: Dict[str, Any]) -> None:
        """Run one ended turn and keep what came back. `run` failing is an empty `did`; the turn is not run again by this process either way."""
        try:
            relay = bool(item.get("about"))  # a relay: its kind is not `ask`, so every proposal of it is a card (`superexec.guard`)
            got = self.run(item["turn"], "relay" if relay else "ask", str((item.get("words") if relay else item.get("you")) or ""), str(item.get("agent") or ""), picked_of(item.get("picked")), self.tokens.pop(str(item["turn"]), "") or None)  # type: ignore[misc]
        except Exception:  # noqa: BLE001 - what the board could not do is not an error of the chat
            got = None
        did = results_of(got)
        self.acted.add(item["turn"])
        with self.lock:
            rec = self.load()
            for one in rec["exchanges"]:
                if one.get("turn") == item["turn"]:
                    one["did"] = did
                    one.pop("act", None)
            self.save(rec)

    def poke(self, rec: Dict[str, Any]) -> None:
        """Wake the thread when something is pending, making it first (so a board with no turn has no thread, and a page that only reads wakes nothing). Nothing without `threaded`."""
        if not self.threaded or self.stopped.is_set() or not self.pending(rec):
            return
        with self.lock:
            if self.thread is None:
                self.thread = threading.Thread(target=self.loop, name="super-brain", daemon=True)
                self.thread.start()
        self.wake.set()

    def loop(self) -> None:
        try:
            superjournal.merge_old(self.root)
        except Exception:  # noqa: BLE001 - it never raises; a bad day must not stop the chat
            pass
        while not self.stopped.is_set():
            self.wake.clear()  # before the round, so a wake during it is not lost
            try:
                with meter.looking("super"):  # 1.9.6 (D11): the file looks of a round are Super's
                    busy = self.tick()
            except Exception:  # noqa: BLE001 - the thread must outlive one bad round
                busy = True
                self.round = None
            self.wake.wait((RETRY_AFTER if self.held and not self.acting else TICK_QUEUED if self.queued_now() else self.pause_wait()) if busy else None)  # words that cannot go out (asleep, the limit) are tried less often

    def pause_wait(self) -> float:
        """The pause after a round that left something pending: TICK, or longer while a turn only runs on (1.9.6, D11)."""
        if not self.only_wait:
            self.wait_since = 0.0
            return TICK
        now = time.monotonic()
        if not self.wait_since:
            self.wait_since = now
        return self.pause_for(now - self.wait_since)

    def queued_now(self) -> bool:
        """Words wait in the queue and nothing holds them (asleep, the limit, an error): the loop looks often, so they go out right after the turn ends. Read without the lock: a stale answer only changes the pause once."""
        try:
            return bool(self.rec_queued) and not self.held
        except Exception:  # noqa: BLE001
            return False

    def stop(self, wait: float = 10.0) -> None:
        """End the thread (the board's shutdown, with no wait; the tests). A press it is in the middle of is not cut: its `did` line has no end, and the next board tells it as `unknown`."""
        self.stopped.set()
        self.wake.set()
        if self.follower is not None:
            self.follower.stop()
        thread = self.thread
        if wait > 0 and thread is not None and thread is not threading.current_thread():
            thread.join(wait)

    def context(self, rec: Dict[str, Any], kind: str, found: Any) -> Dict[str, Any]:
        """What the turn carries besides its request (`supercontext`), and the lines code puts into the talk before it (no model is called). `{fresh, stable, stable_full, recent, fp, mark}` (`mark`: the fingerprint of `stable_full` as this turn would tell it): `fresh` is True when this turn opens a new chat
        (none yet, or the long idle one was left); `stable` is the block when it is due (new chat, or its fingerprint is not the one the chat was told), `stable_full` the block as it is, `recent` the last exchanges of the chat before.
        An event turn gets the block without task names (and does not count as telling the whole of it) and, of the exchanges, the person's words only; `owed`: an event turn opened this chat, so the next turn of the person carries `recent` (without event and tidy turns), and the block when the chat was told nothing of it.
        Before the block is made: the names of tasks that are not open go (a journal line), a file of the home that was changed outside the board gives a line and is taken as known, and on the first `ask` turn of a day a rule or a fact due for a review gives one line.
        A helper: whatever fails here leaves the turn as it was, with no block and no line."""
        fresh = not rec["chat"] or superspare.leave(self, rec)
        told = str((rec.get("stable") or {}).get("fp") or "")
        event = kind == superevents.KIND
        out = {"fresh": fresh, "stable": "", "stable_full": "", "recent": "", "fp": told, "owed": not fresh and bool((rec.get("stable") or {}).get("owed"))}
        try:
            today = self.now().date().isoformat()
            open_tasks, closed = supercontext.task_sets(found)
            if isinstance(found, dict) and isinstance(found.get("rows"), list):  # a board with no rows says nothing about the tasks
                supernames.tidy(self.root, open_tasks)
            seen = supercontext.remember_tasks(self.root, open_tasks)
            lines = supercontext.drop_gone(self.root, open_tasks, closed, seen) if isinstance(found, dict) and isinstance(found.get("rows"), list) and found["rows"] else []  # a board with no rows says nothing about which tasks are gone
            lines += supercontext.hand_lines(self.root)
            if kind == "ask" and rec.get("review_day") != today and not any(isinstance(item, dict) and item.get("kind") == "review" for item in rec["lines"]):  # one line a day: a review line put in by another path counts
                one = supercontext.review_line(self.root, today)
                if one is not None:
                    lines.append(one)
                    self.add_lines(lines, review_day=today)
                    lines = []
            if lines:
                self.add_lines(lines)
            text = supercontext.stable_text(self.root, open_tasks, closed, seen)
            full = mark = supercontext.fingerprint(text)
            if event:
                short = supercontext.stable_text(self.root, open_tasks, closed, seen, bare=True)
                if short != text:
                    text, mark = short, "part:" + full if short else ""  # "": told nothing
            had = told in (full, mark)  # the whole block, or (an event turn) this part of it
            stable = "" if event and not text else supercontext.due_text(text, supercontext.fingerprint(text) if had else told, fresh or (out["owed"] and not event and not told))  # told nothing: follow-ups alone have no fingerprint
            out.update(fp=mark if stable or not event else "" if fresh else told, stable=stable, stable_full=text, mark=mark)
            if fresh or (out["owed"] and not event):
                skip = (superevents.KIND,) if fresh else (superevents.KIND, superlearn.KIND)  # an owed chat: a tidy turn is not talk of the person
                before = [item for item in rec["exchanges"] if isinstance(item, dict) and item.get("kind") not in skip] or self.last_day_exchanges()
                before = [item for item in before if not (isinstance(item, dict) and item.get("kind") in skip)]
                if event:  # only what the person typed stays (for other kinds `you` is written by code and may hold a task's name); an answer is an agent's text and may repeat a title
                    before = [dict(item, you=item.get("words") if item.get("about") else item.get("you"), agent=superevents.NOT_REPEATED if item.get("agent") else item.get("agent"))
                              for item in before if isinstance(item, dict) and item.get("kind") in PERSON_KINDS]
                out["recent"] = supercontext.recent_text(before)
        except Exception:  # noqa: BLE001 - a helper: no block, no line
            pass
        return out

    def last_day_exchanges(self) -> List[Dict[str, Any]]:
        """The exchanges of the newest day in the history (a day that has no exchange yet starts its chat with the last words of the day before)."""
        try:
            folder = history_dir(self.root)
            for path in sorted(folder.glob("*.json"), reverse=True)[:1] if folder.is_dir() else []:
                found = self.read_day(path)
                if found:
                    return found["exchanges"]
        except Exception:  # noqa: BLE001 - a helper
            pass
        return []

    def add_lines(self, items: List[Dict[str, Any]], review_day: str = "") -> None:
        """Keep centre lines in today's record (the page reads them with the talk). The newest `supercontext.LINES_KEPT`."""
        with self.lock:
            rec = self.load()
            rec["lines"] = (rec["lines"] + [dict(item) for item in items])[-supercontext.LINES_KEPT:]
            if review_day:
                rec["review_day"] = review_day
            elif any(isinstance(item, dict) and item.get("kind") == "review" for item in items):
                rec["review_day"] = self.now().date().isoformat()
            self.save(rec)

    def note_pick(self, pick: Optional[Dict[str, str]]) -> None:
        """A candidate button the person pressed was accepted with its words: count it (`supernames.pick`); the press that makes a name gives one line, with its undo. A helper."""
        if not pick:
            return
        try:
            open_tasks, _closed = supercontext.task_sets(self.rows())
            made = supernames.pick(self.root, pick["ref"], pick["task"], open_tasks)
            if made is not None:
                self.add_lines([supercontext.name_line(made["ref"], made["task"])])
        except Exception:  # noqa: BLE001 - a helper
            pass

    def send(self, rec: Dict[str, Any], message: str, fresh: bool = False, again: Optional[Callable[[], str]] = None) -> Dict[str, Any]:
        """Tell the link to send one turn, making the chat when today has none. `fresh`: leave the chat of today and make a new one (a long chat that was left idle). A chat the host does not know any more (VS Code lost it) is made again, once,
        with `again()` as its message (the first turn of a new chat carries more than the others)."""
        plan = self.plan_of(rec)
        spare, why, began = None, {}, time.monotonic()
        if fresh:
            why = dict(superspare.place(self, rec), had_chat=bool(rec["chat"])) if rec["chat"] else {}
            spare = superspare.take(self, str(rec.get("chat") or ""))  # 1.9.20: the standby takes the turn when it is ready; else a chat is made as before
            plan.update(session=spare["session"] if spare else "", chat=spare["chat"] if spare else "")
        try:
            done = self.link.super_send(plan, message)
        except vslink.Refused as refused:
            if spare is None or refused.why != "not-idle":  # any other refusal is the link's own (off, not ready, unguarded): a new chat would be refused as well, and the standby is kept
                raise
            superspare.save(self.root, None)  # 1.9.20: the standby does not take the turn (busy, not readable): it is forgotten and a chat is made, so the person's words never wait for a standby
            done = self.link.super_send(dict(plan, session="", chat=""), again() if again is not None else message)
        except ahp.AhpError:
            if not (plan["session"] or plan["chat"]):
                raise
            done = self.link.super_send(dict(plan, session="", chat=""), again() if again is not None else message)
        if fresh:
            done = dict(done, warm_nano=superspare.switched(self, spare, done, time.monotonic() - began, why))
        return done

    def model_id(self) -> str:
        """The model a turn of Super asks for now (`model_of` over what the link offers; the Copilot account's Haiku while the link is not up)."""
        try:
            return model_of(list(getattr(self.link, "models", None) or []))
        except Exception:  # noqa: BLE001 - a helper
            return MODEL_ID

    def model_name(self) -> str:
        wanted = self.model_id()
        return next((str(item.get("name") or "") for item in list(getattr(self.link, "models", None) or []) if isinstance(item, dict) and item.get("id") == wanted), "") or wanted

    def plan_of(self, rec: Dict[str, Any]) -> Dict[str, Any]:
        """What the link is told of a turn of the chat of `rec`: `{session, chat, agent, model, approve}`. 1.9.20: the model asks for its large window (`big_context_tokens` of the rules), so Copilot does not sum the chat up by itself; `superspare` decides."""
        models = self.link.model_list()
        wanted = model_of(models)
        found = next((item for item in models if item.get("id") == wanted), None)
        try:
            size = thinklevel.context_for(found, thinkfacts.rules(self.root).get("big_context_tokens")) if found else 0
        except Exception:  # noqa: BLE001 - no size asked
            size = 0
        return {"session": rec["session"], "chat": rec["chat"], "agent": agent_uri(self.root), "model": ahp.model_choice(found, "", size) if found else {"id": wanted}, "approve": APPROVE}
