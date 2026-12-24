"""The link from the board to the agent host that runs the chats (1.6, B71). One background thread holds the connection and a cache; a page request only reads the cache.

- The thread starts (or adopts) the board's own agent host (`core.agenthost`, 1.8.x: `code agent host`, no VS Code window), connects, hands it gh's token, and lists the chats of Copilot. The root notifications of the host keep the list true; a new list is asked
  for every few minutes in case one was missed. Nothing is subscribed but the chats bound to an open task (and, for one moment, a chat read to find its Copilot session id).
- Where it cannot connect, it tries again with longer waits. A page gets no error and no wait; the Enter screen says what is missing. A request never starts `code` or touches the host.
- Which chat belongs to which task: `chatlink`. What a task's line shows: `tasksub`.
- The token of the host is in the connection object only.
- `HARNESS_VSCODE_CLI=off`, or `board.vscode = false` in `task.override.json`, switches the whole link off.
- B72: a person's send, steer or stop is a job for the thread (`dispatch`): only that thread talks to the host. Before it acts, the thread looks again: a fresh list of chats, the binding
  worked out again, the state of the chat now. It refuses (`Refused`) rather than guess. The model chosen on the task page goes on every message (`message.model`; it sticks in the chat).
- B73: `create` makes a chat for a task that does not exist yet (`createSession`, `isolation: folder`, mode `interactive`), sends its first message at once (the host does not list a chat
  before its first turn; the model must be on that message, `createSession.model` is not honoured), and reads back who the host says made it. The task is made later by the agent: the
  thread remembers the chat (`created`) and, when the task with that name is open, binds it (`chatlink.adopt`) and keeps the model on the task. `disposeSession` is never called.
  A chat made to go on with a task that exists (1.6.97, "go on in a new chat") is bound the same way, at the next look: the board does not wait for its agent to answer.
- 1.6.105: the chats of the subagents a bound chat started (`ahp.sub_chat`: a chat of the same session made by one of its tool calls) are subscribed too, the newest `SUB_FOLLOW` (16), and
  the Live tab shows a small summary of each on its tool call (`chatlive.attach_subs`); `sub` gives a subagent's whole chat for the side panel (from memory, else from the stream file).
- B75: the session of each bound chat is subscribed too, for its `inputNeeded[]` (the host pushes `session/inputNeededSet` and `Removed`). `ask_of` gives a task's oldest tool confirmation or question
  (`chatask`; any other kind is ignored). A person's allow, deny or answer is a job (`respond`): the thread reads the session again, refuses when the item is gone or is not what the page showed, then
  dispatches the actions that `chatask` made.
"""

from __future__ import annotations

import collections
import copy
import datetime
import hashlib
import json
import os
import queue
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from core import agenthost, ahp, config, copilot_events, ghauth, launchenv, messages, meter, pace, shortcmd, tasks, unattended
from core.paths import utc_now
from core import connections as conn_core

from . import autorun, autorun_relay, autorun_start, chatask, cliway, chatctx, chatlink, chatlive, chatnew, chatsend, chatstream, common, hostmemo, judgeguard, modelcheck, modellist, promptsource, rewind, task as task_ops, tasklife, tasksub

TASKS_EVERY = 3.0  # seconds between two looks at the tasks and their chats
RELIST_EVERY = 180.0  # a whole new list of chats, in case a notification was missed
MODELS_EVERY = 15.0  # the models again: the host says no event when Copilot signs out or in, it only lists none or some; so this read is also how a sign-out or sign-in is noticed
MODELS_IDLE = 120.0  # 1.9.x: ... but while no page asked for the models for MODELS_WANTED_FOR, only this often
MODELS_WANTED_FOR = 60.0
EXPECT_EVERY = 2.0  # a chat the board made that the host does not list yet: asked again this often ...
EXPECT_FOR = 120.0  # ... for this long
SCAN_PER_TURN = 3  # chats read in one turn to find their Copilot session id
SCAN_MAX = 300  # chats read at most, newest first
RESCAN_BUSY = 5.0  # seconds between two reads of a chat that is at work and had no Copilot id when read (1.6.111)
NO_CLI_WAIT = 300.0  # no `code` command: look again only now and then
JOB_WAIT = 25.0  # seconds a page request waits for the thread to send, steer or stop
CREATE_WAIT = 60.0  # a create makes the chat, sends, then waits for the host to list it (1.8.6: 45 before; `createSession` may take ahp.CREATE_TIMEOUT)
REREAD_AFTER_ANSWER = 10.0  # seconds after a person answered in which a session that still says "input" is not read again for a missed item
INITIATOR_WAIT = 10.0  # seconds after the first message in which the host is asked who made the chat
UNDO_WAIT = 12.0  # seconds a Withdraw waits for the turn it stopped to end
ASK_REST = 3  # what the chat waits for past the first, each with a card of its own
SUB_FOLLOW = 16  # chats of subagents followed for each bound chat, the newest: a safety cap, every subagent of a normal turn is followed (1.6.105: 3; B4a: 16)
SLOW_LIMIT = 3  # 1.7.45: calls in a row the host did not answer in time before the connection is given up; one slow answer of a busy computer is not a lost VS Code
SLOW_RETRY = 30.0  # seconds before a list the host did not answer in time is asked again
RELAY_EVERY = 1.0  # 1.8: seconds between two looks at the bound chats of tasks in autorun (relay and pit stop)
MAKING = ("asking", "sent", "judge", "opening", "lost")  # the stages of a chat the board is making for a task, until it is the task's chat (`made_stage`)
STALE_RECHECK = 60.0  # 1.9.6 (D11): seconds a full check of `host_stale` (it reads the files of Local settings) is kept
HEAD_EVERY = 60.0  # seconds a worked-out fixed start is kept
UNPARK_RETRY = 30.0  # 1.9.6: seconds before a parked message whose send was refused is tried again
RELAY_HOLD = 10.0  # 1.8: seconds a relay that was refused (the chat changed, was not idle) waits before it is tried again
BACKGROUND_TIMEOUT = 120.0  # 1.8.7: seconds a read of the background lane waits (a busy computer); a read that runs out is made again on the next look, and its late answer is only noted
PERSON_LANES = 3  # 1.8.7: threads of the person's lane: a job that waits on one task does not hold up the others
GATE_WAIT = 10.0  # 1.8.7: seconds a job waits for another job on the same task before it is refused (the page says the chat is busy)
PERSON_POLL = 0.5  # 1.8.7: seconds the person's lane waits for a job before it looks whether the connection is still there
FRESH_TURN = 30.0  # 1.8.7: seconds a turn the board itself started counts as running, whatever a slow list of sessions still says (a second send to that chat is refused)
STAGE_SLOW = 180.0  # 1.8.7: seconds after which "being created" says VS Code has not answered for a while (it still waits)
OPEN_WAIT = 3.0  # 1.8.x: seconds one try to open waits for the board's own agent host to be ready; it is tried again every HOST_POLL while it starts
HOST_POLL = 1.0
MODELS_QUICK = 2.0  # 1.8.x: seconds between two reads of the models for a while after a GitHub token was handed (they come a few seconds later)
QUICK_FOR = 45.0
GUARD_EVERY = 1.0  # (hook extension) seconds between two looks of `_guard` at the chats of the board; a change of the extension's presence asks for one at once
AUTO_ON_EVERY = 60.0  # 1.9.2 (F2): seconds between two tries of the board to turn the host's extensions on by itself
GUARD_KEEP = 500  # calls and turns the guard remembers it dealt with
FAST_WAIT = 0.2  # (1.9.x) seconds the quick lane waits for a notice before it looks at the chats again (`_quick`)
RECENT_KEEP = 3000  # (1.9.x) actions kept per channel, with their arrival numbers, so a snapshot taken meanwhile is caught up (`_caught_up`)
CHAT_IDS = "chat-ids.json"  # (1.9.x) in the runtime folder: what the reads of old chats found (`_scan`), kept for the next board start
REPLAY_HAVE_SECONDS = 5.0  # 1.10: how long the turns read from a task's stream stand for one replayed history (`_replay_new`)
GUARD_ACTIONS = ("chat/turnStarted", "chat/toolCallReady", "chat/turnCancelled", "chat/turnComplete")  # (1.9.x) an action of these kinds makes the guard look at once, not at its next second
RECENT_FOR = 120.0  # (1.9.x) seconds a channel with no new action keeps its recent actions
EXT_SLOTS = 3  # ext-startup: at most this many new chats start their harness extension at once (policy task.json board.extension_slots; 0: no limit). Copilot gives an extension 30 s to start
EXT_START_MAX = 35.0  # ext-startup: seconds a new chat counts as starting its extension, unless it connects sooner (Copilot gives up on it after 30 s)
CREATING_MAX = 180.0  # 1.9.3: seconds the guard waits for a new session's `session/ready` (the host prepares one in 0.5 s, 45 s on a slow PC); a session still `creating` after that counts as ready, so a missed `ready` cannot turn `nostart` off for good
EXT_QUEUE_MAX = 90.0  # ext-startup: at most this long a new chat waits for a slot; then it goes anyway
CHAT_IDLE_MINUTES = 30  # chat-reclaim: a bound chat not used for this long is let go (policy task.json board.chat_idle_minutes; 0: never). 1.9.2 (P2): only a turn that runs, a send of the board and the host's own record of the last turn count as use: an open task page does not. A chat that is not in use is let go once more than `CHAT_SPARE` idle chats are held (`_spare`: the ones that wait for the person stay first, then the most recently used). The host releases a session nobody is subscribed to at once and its extension process ends (`agenthost.RESIDENCY_VAR`)
CHAT_SPARE = 3  # 1.9.2 (final): besides the chats in use, the board keeps this many idle chats subscribed, the most recently used (a chat that waits for the person first): policy task.json board.chat_spare, 0 to 20. The host's own residency limit stays 0, so what the board subscribes alone decides which extension processes stay up
CHAT_SPARE_MAX = 20
LETGO_KEEP = 100  # 1.9.2 (final): chats the board remembers it let go (`let_go_log`), newest; an extension that ends after its chat was let go is no error
LETGO_QUIET = 20.0  # seconds after a let-go, after a take back, and after the host's start in which the host's `modifiedAt` of the session is its own stamp (it writes the session when it evicts or resumes it, and when it restores it at its start), not a use of the chat: lab 2026-12-04, a let-go chat came back by itself when the next list showed that stamp, and was resumed
HOST_BORN_BEFORE = 15.0  # the host stamps the sessions it restores a little before it writes its record (`host.json` `started`): this many seconds before that time count as its start (1.9.3, D2)
HOST_BORN_AFTER = 10.0  # and this many after it (the lab's restore stamp was 0.7 s before the record; a turn cannot end sooner than this after a start, and a chat made at once must not look unused for it)
RECLAIM_EVERY = 60.0  # 1.9.2 (P2): seconds between two looks at which extension processes the board holds for chats it does not want (`_reclaim_look`)
RECLAIM_OVER = 600.0  # 1.9.2 (P2): an extension that stays up this long for a chat the board does not want is logged and counted by `harness doctor`
RECLAIM_FILE = "chat-reclaim.json"  # 1.9.2 (P2): in the runtime folder: what the last look found (doctor reads it)
RECLAIM_LOG = "chat-reclaim.jsonl"  # 1.9.2 (P2): in the logs folder: one line each time an extension stays up for an unwanted chat past RECLAIM_OVER
TAKE_TRIES = 2  # 1.9.2 (P2b): a subscribe the host cancels because another one for the same chat came in meanwhile is made once more
SUPER_KEY = "(super)"  # the key of the super agent chat in `guards` (it has no task)
HELP_KEY = "(help)"  # 1.9.8: the key of the Help chat in `guards`: one chat, made on the first question, subscribed only while an answer runs
HELP_KEEP = 90.0  # seconds the page may stay silent while an answer runs before the board lets the Help chat go (a closed tab never leaves it subscribed)
KEEP_SHOWN = 120.0  # 1.7.45: seconds the rows keep the chat they showed after the connection went away, while it comes back and the chats are found again, so a task does not flash idle


def _let_go(link: Any, channel: str) -> None:
    """chat-reclaim: unsubscribe a channel as often as it was subscribed (`ahp.Connection.let_go`); a link without it (a test's) unsubscribes once."""
    (getattr(link, "let_go", None) or link.unsubscribe)(channel)


def _wall_of(stamp: Any) -> Optional[float]:
    """chat-reclaim: the epoch seconds of a host time stamp (`2026-12-01T10:00:00.000Z`), None when it is not one."""
    try:
        text = str(stamp or "").strip()
        if not text:
            return None
        return datetime.datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith("Z") else text).timestamp()
    except (TypeError, ValueError):
        return None


def carry_marks(old: Any, new: Dict[str, Any]) -> Dict[str, Any]:
    """1.9.3: a session state that replaces a held one (`ahp.trimmed_session` of a new read) keeps what only the board's own reading knew of the old one: `ready_at` (`session/ready` came, the guard counts ARM_S from there),
    `creating_at` (when the board first saw it creating) and `lifecycle` when the new snapshot says none. A session that was ready does not go back to creating. Returns `new`."""
    if not isinstance(old, dict):
        return new
    ready = old.get("ready_at")
    if isinstance(ready, (int, float)) and ready and not new.get("ready_at"):
        new["ready_at"] = ready
        if new.get("lifecycle") in ("", "creating", None):
            new["lifecycle"], new["creating_at"] = "ready", 0.0
    if not new.get("lifecycle") and isinstance(old.get("lifecycle"), str):
        new["lifecycle"] = old["lifecycle"]
    since = old.get("creating_at")
    if new.get("lifecycle") == "creating" and isinstance(since, (int, float)) and since:
        new["creating_at"] = since
    return new


def enabled_by_policy(root: Path) -> bool:
    return (config.policy_or_empty(root, "task").get("board") or {}).get("vscode", True) is not False


def elapsed_ms(started: Any) -> int:
    """Milliseconds since a turn began (`startedAt`, an ISO time); the host wants a number, and a turn whose start is not readable gets 1000."""
    try:
        begun = datetime.datetime.fromisoformat(str(started).replace("Z", "+00:00"))
        return max(1, int((datetime.datetime.now(datetime.timezone.utc) - begun).total_seconds() * 1000))
    except (ValueError, TypeError):
        return 1000


def turn_at(turns: List[Dict[str, Any]], at: Any) -> Optional[int]:
    """The place of the turn a person started that matches a restore point taken at `at` (seconds): the hook takes it a moment after the message was sent. None: no such turn."""
    if not isinstance(at, (int, float)):
        return None
    near = []
    for index, turn in enumerate(turns):
        message = turn.get("message") if isinstance(turn.get("message"), dict) else {}
        if (message.get("origin") or {}).get("kind") != "user":
            continue
        try:
            started = datetime.datetime.fromisoformat(str(turn.get("startedAt")).replace("Z", "+00:00")).timestamp()
        except (ValueError, TypeError):
            continue
        gap = at - started
        if -rewind.MATCH_BEFORE <= gap <= rewind.MATCH_AFTER:
            near.append((abs(gap), index))
    return min(near)[1] if near else None


def turn_cost(usage: Any) -> Optional[Dict[str, Any]]:
    """(1.10, the CLI way) The estimate on the API key a turn's usage carries: from the bridge (`_meta["harness.cost"]`) or from the stream file (`cost`). None when it has none."""
    if not isinstance(usage, dict):
        return None
    meta = usage.get("_meta") if isinstance(usage.get("_meta"), dict) else {}
    found = meta.get("harness.cost") if isinstance(meta.get("harness.cost"), dict) else usage.get("cost")
    if not isinstance(found, dict) or not found.get("calls"):
        return None
    return {key: found.get(key) for key in ("usd", "calls", "unpriced")}


def with_cost(facts: Any, state: Dict[str, Any]) -> Any:
    """The round's live facts with the estimate on the API key (`cost`) of the same turn (`chatlive.last_turn`: the running one, else the last), when it has one."""
    turn, _running = chatlive.last_turn(state)
    cost = turn_cost(turn.get("usage")) if isinstance(turn, dict) else None
    return {**facts, "cost": cost} if cost and isinstance(facts, dict) else facts


def chat_state(summary: Dict[str, Any], cached: Dict[str, Any]) -> str:
    """The state of a bound chat: the session's status bits, except that a chat whose last turn ended in an error and runs none is `error` (1.8.5).
    The list of sessions can still say idle or busy then (seen on a work computer: the task stayed "working" after an error), while the chat itself has the error."""
    state = ahp.status_name(summary.get("status"))
    if state in ("idle", "busy", "unknown") and cached.get("state") and ahp.last_error(cached["state"]):
        return "error"
    return state


CID_KEEP = 200  # 1.9.x: how many task names keep the cid of the call that made them
_CID = re.compile(r"c-[0-9a-f]{16}\Z")


def clean_cid(value: Any) -> str:
    """1.9.x: the cid of a page's call (`c-` and 16 hex characters), or "" for anything else: a malformed one is dropped, never repaired."""
    return value if isinstance(value, str) and _CID.match(value) else ""


ASSISTED_EVERY = 10.0  # (1.9.43) seconds between two reads of gate.json `assisted`
RESET_EVERY = 3  # (hook extension) seconds: a chat seen on Allow all again is put back again after at most this long
GONE_WHY = {"end": "guard.gone.end", "error": "guard.gone.error", "timeout": "guard.gone.timeout", "bad": "guard.gone.bad", "never": "guard.gone.never"}  # why the judging service says an extension went (`hookserve.present`) -> its words


def _clock_of(stamp: Any) -> str:
    """The local clock time (HH:MM:SS) of an ISO time, with the day (YYYY-MM-DD) when it is not today (1.9.5, U-j), or "-"."""
    try:
        at = datetime.datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).astimezone()
        return at.strftime("%H:%M:%S") if at.date() == datetime.datetime.now().astimezone().date() else at.strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return "-"


def _stamp(value: Any) -> Optional[float]:
    """An ISO time as epoch seconds, or None (not a time)."""
    try:
        return datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def guard_view(guard: Dict[str, Any]) -> Dict[str, Any]:
    """What the page is given of a guard record: the record and `reason`, the sentence for it (the board's words, in the language of the board). `state` is `off` for a send that was not made (`why`: off, policy, missing,
    changed) and the stop (nostart, lost, unjudged) otherwise."""
    state, why = str(guard.get("state") or ""), str(guard.get("why") or "")
    if state == "off":
        key = {"off": "guard.why.off", "policy": "guard.why.policy", "missing": "guard.why.missing", "changed": "guard.why.changed", "noservice": "guard.why.noservice", "unread": "guard.why.unread"}.get(why, "send.refused.unguarded")
        reason = messages.text(key)
    elif state == "unjudged":  # the page's words follow the card's title, which already says the board stopped the turn (the `guard.stopped.*` sentences are for the task's timeline)
        reason = messages.text("guard.reason.unjudged", command=str(guard.get("call") or "-"))
    elif state == "lost":
        reason = messages.text("guard.reason.lost", time=_clock_of(guard.get("gone") or guard.get("at")), why=messages.text(GONE_WHY[why]) if why in GONE_WHY else why or "-")
    elif state == "nostart":
        reason = messages.text("guard.reason.nostart", seconds=int(judgeguard.ARM_S))
    else:
        reason = ""
    return dict(guard, reason=reason)


class Refused(Exception):
    """A send, steer or stop that was not done, and why (`why` is a key of `send.refused.*`): off, not-ready, unbound, unsure, changed, not-idle, not-busy, no-turn, timeout, cli (1.10: not on the CLI way)."""

    STATE_WHY = ("not-busy", "no-turn", "not-idle", "changed")  # 1.9.x: the refusals that say the state had already changed: the page is told "not applied", not "failed" (common.StateRefused)

    def __init__(self, why: str) -> None:
        super().__init__(why)
        self.why = why
        if why in self.STATE_WHY:
            common.mark_state_refusal()  # raised on the thread of the call (dispatch, respond, create, check): the board's act thread sees it. One made on the lane thread is marked again where it is raised again (`_reraise`)


def _reraise(error: BaseException) -> BaseException:
    """A refusal that was made on the lane thread and is raised again on the thread of the call: a refusal that says the state had already changed is marked here, where the board's act thread sees it (common.StateRefused)."""
    if isinstance(error, Refused) and error.why in Refused.STATE_WHY:
        common.mark_state_refusal()
    return error


class Guarded:
    """The connection as one job of the person's lane sees it (1.8.7): a job whose page stopped waiting (`cancelled`) sends nothing more, so the page that said "nothing was sent" was right."""

    def __init__(self, link: Any, job: "Job") -> None:
        self._link, self._job = link, job

    def dispatch(self, channel: str, action: Dict[str, Any]) -> None:
        if self._job.cancelled:
            raise Refused("timeout")
        self._link.dispatch(channel, action)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._link, name)


class Job:
    """One thing for the thread to do to a chat. The page request waits on `done`."""

    def __init__(self, kind: str, task: str, text: str = "", model: Optional[Dict[str, Any]] = None, plan: Optional[Dict[str, Any]] = None, attachments: Optional[List[Dict[str, Any]]] = None) -> None:
        self.kind, self.task, self.text, self.model, self.plan, self.attachments = kind, task, text, model, plan, attachments
        self.done = threading.Event()
        self.cancelled = False
        self.result: Dict[str, Any] = {}
        self.error: Optional[BaseException] = None
        self.born = time.monotonic()
        self.parts: Dict[str, float] = {}  # F5: seconds each step of the thread took (wait for the lane, wait for the task's gate, the look at the chat, the dispatch), for a log line when a message was slow


# "": any state: a setting of the chat holds from its next turn; a Withdraw stops a running turn first (1.6.99); Try again and taking back a queued message are checked by the thread
NEEDS = {"send": "idle", "steer": "busy", "queue": "busy", "stop": "busy", "confirm": "input", "answer": "input", "say": "input", "retake": "input", "config": "", "undo": "", "resume": "", "unqueue": "", "rewind": "idle", "relay": "", "super": "", "help": "", "helpstop": "", "superstop": "", "bgstop": "", "guard-on": ""}  # bgstop (B16): stop a shell that runs in the background; relay (1.8, autorun): the board wakes the agent or sends `/compact`; the chat must be idle or in error, which `_do` checks


class VsLink:
    def __init__(self, root: Path, enabled: bool = True, opener: Optional[Callable[[], ahp.Connection]] = None, persist: bool = True,
                 turn: float = 1.0, backoff: Optional[ahp.Backoff] = None) -> None:
        self.root = root
        self.enabled = enabled
        self.persist = persist
        self.replay_have: Dict[str, Tuple[float, Set[str]]] = {}  # 1.10: chat -> (when read, the turns its task's stream holds), for a replayed history (`_replay_new`)
        self.stream_lost = 0  # records of the task streams (`chatstream`) a failed write left out; the chat goes on
        self.turn = turn
        self.backoff = backoff or ahp.Backoff()
        self._opener = opener or self._open  # a test gives its own (a fake host); the board opens its own agent host
        self.lock = threading.Lock()
        self.stop_flag = threading.Event()
        self.wake = threading.Event()
        self.jobs: "queue.Queue[Any]" = queue.Queue()  # "auth", or a Job
        self.thread: Optional[threading.Thread] = None
        self.ready = False
        self.down_at = 0.0  # monotonic time the link first failed to reach the host since it was last connected; 0 when connected (`harness speed`)
        self.losses = 0  # how many times a working link went away: VS Code was closed, however soon it came back
        self.why = "off" if not enabled else "starting"
        self.sessions: Dict[str, Dict[str, Any]] = {}  # the chats of this folder, by resource
        self.everywhere: Dict[str, Dict[str, Any]] = {}  # every chat the host lists, of any folder: resource -> {title, status}. VS Code asks before it quits for one that runs or waits (`veto.chat`)
        self.sdk: Dict[str, Set[str]] = {}
        self.scanned: Dict[str, str] = {}  # resource -> modifiedAt when it was read for its Copilot id
        self.read_at: Dict[str, float] = {}  # resource -> when it was read with no error (monotonic)
        self.bound: Dict[str, Dict[str, Any]] = {}  # task -> binding
        self.unbound: Dict[str, str] = {}  # task -> why
        self.chats: Dict[str, Dict[str, Any]] = {}  # chat resource -> {state, tool_at}
        self.sub_seen: Dict[str, str] = {}  # id of an item in a subagent's chat -> when first seen (the start of its wait)
        self.sess: Dict[str, Dict[str, Any]] = {}  # session resource of a bound chat -> {channel, state (trimmed: inputNeeded), seen: {item id: when first seen}}
        self.limits: Dict[str, Dict[str, int]] = {}  # model id -> what decides its context window, every model the host lists (for the context meter)
        self.models: List[Dict[str, Any]] = []  # what a person may pick (`ahp.models_of`); empty until the host said
        self.models_off: List[Dict[str, str]] = []  # (1.8.38) what the organization's policy keeps out (`ahp.models_off`), for Settings > Copilot
        self.list_asked = 0.0  # 1.8.7: when the list in place was asked for
        self.gates: Dict[str, threading.RLock] = {}  # 1.8.7: one per task: what is sent to a task's chat goes one at a time, whichever lane sends it
        self.just_sent: Dict[str, Tuple[str, float, str]] = {}  # 1.8.7: chat -> (the turn the board started, when, its session); gone when VS Code says anything new of it
        self.auto_on_at = -AUTO_ON_EVERY  # 1.9.2 (F2): when the board last turned extensions on by itself (monotonic)
        self.spare_making = False  # 1.9.20: the super agent's standby chat is being made (its own slot, beside `super_making`)
        self.super_making = False  # 1.8.7: the super agent chat is being made (no limit): a second is not made beside it
        self.cids: Dict[str, str] = {}  # 1.9.x: task name -> the cid of the call that made it (kept after the chat is made, so the row can carry it); memory only, the last CID_KEEP
        self.created: List[Dict[str, Any]] = []  # chats this board made whose task does not exist yet (`chatnew.pending`); memory only
        self.expect: Dict[str, Dict[str, Any]] = {}  # session resource of a chat this board made that the host has not listed yet -> {stub, until}; memory only
        self.listed_at = 0.0
        self.stale_memo = hostmemo.Memo(root)
        self.stale_checked: Optional[Tuple[float, bool]] = None  # (when, the answer) of the last full check of `host_stale` (1.9.6, D11)
        self.open_hint: Optional[Callable[[], Optional[List[str]]]] = None  # 1.9.x: the board gives the folders of the open tasks from the state hub's snapshot (None answer: there is none, read every task)
        self.open_view: Optional[Callable[[], Optional[List[Dict[str, Any]]]]] = None  # 1.9.x: the board gives, from the hub's rows, each open task as {task, name, session_id, mark} (`mark`: the hub's count of changes of that task, memory only); None: no hub yet, the files are read as before
        self.on_written: Optional[Callable[[str], None]] = None  # 1.9.x: told the task's folder after the look wrote its task.json (the binding), so the hub does not wait for its slow look at that file. Never raises into the thread
        self._memo: Dict[str, Tuple[Tuple[Any, str, str], Dict[str, Any]]] = {}  # task -> ((mark, session id, name) when its task.json was read, the entry made from it); used only through `open_view`
        self.dirty = True
        self.slow = 0  # calls in a row the host did not answer in time (SLOW_LIMIT)
        self.shown: Dict[str, Dict[str, Any]] = {}  # task -> what its row showed of the chat when the connection went away (KEEP_SHOWN)
        self.lost_at = 0.0
        self.relay_at = 0.0  # monotonic time of the last look at the autorun chats
        self.running: frozenset = frozenset()  # the open tasks whose autorun is on, as the last look knew them (`_look`): a switch is told to the board (every write of task.json sends a notice, the hub moves its mark), so nobody asks each task's file for it
        self.relay_hold: Dict[str, float] = {}  # task -> monotonic time before which its relay is not tried again
        self.starts: Dict[str, Dict[str, Any]] = {}  # 1.8 step 9: task -> the Start order of the board (`autorun_start`), done here on the thread; memory only
        self.start_at = 0.0  # monotonic time of the last look at the Start orders
        self.heads: Dict[str, Tuple[float, int]] = {}  # task -> (when, the fixed start of its main chat) for the pit's percent (`_head`)
        self.unpark_at = 0.0  # monotonic time of the last look for a queue the host left parked after a `/compact` that did not finish (1.9.6)
        self.unparked: Dict[str, Tuple[str, Optional[float]]] = {}  # chat -> (the id of the `/compact` turn whose parked queue the board started, when): once; a send that was refused is tried again after UNPARK_RETRY
        self.super_spare: Optional[Dict[str, str]] = None  # 1.9.20: the standby chat of the super agent ({session, chat}); kept subscribed like `super_chat`, so chat-reclaim never lets it go
        self.super_chat: Optional[Dict[str, str]] = None  # 1.8.1: the super agent chat the board owns ({session, chat}); it is kept subscribed while set; memory only (`superbrain` keeps it in a file)
        self.help_chat: Optional[Dict[str, str]] = None  # 1.9.8: the Help chat ({session, chat}); subscribed only while `help_wanted` (an answer runs and the page still asks); memory only
        self.help_making = False
        self.help_seen = 0.0  # monotonic time of the page's last look at the Help chat
        self.help_done = False  # the last turn of the Help chat ended: nothing is kept subscribed any more
        self.help_last: Optional[Dict[str, Any]] = None  # 1.9.8: the chat state the look that saw the end read: what later looks get once the chat is let go
        self.follow: Dict[str, Dict[str, Any]] = {}  # 1.8.2: task -> the second message of a chat made for a skill only a person starts (`chatnew.follow_up`), sent when the first turn is over; memory only
        self.follow_at = 0.0
        self.own: Any = None  # 1.8.x: the board's own agent host (made at the first open); 1.10: a `cliway.CliHost` on the CLI way
        self.own_way = ""  # 1.10: the way `own` was made for (`cliway.way`)
        self.carried: List[Dict[str, str]] = []  # 1.10: what the last change of way carried to the other home (`cliway.carry`)
        self.waiting_for: List[str] = []  # 1.10: the chats a switch of the way waits for (`boardserve.apply_local`), for Settings
        self.extension_told = False  # 1.9.8: the log line "the host does not hold the extension's answer" is written once per board
        self.trust = ""  # 1.8.x: declared / refused: did the board's own host take the workspace as trusted (VS Code 1.148 runs the hooks only then)
        self.signin: Dict[str, Any] = {"state": "", "login": "", "at": 0.0}  # 1.8.x: the last hand-over of gh's token: handed, no-gh, not-signed-in, cannot-run, slow, refused
        self.models_quick_until = 0.0
        self.looking: Optional[Callable[[], bool]] = None  # 1.9.x (hub core): true while a page is connected and in front; the board sets it. The models serve what a page shows, so they are not read again while none looks
        self.models_read = False  # the host's models were read once (the first read is made whoever looks)
        self.models_wanted_at = -1e9  # 1.9.x: when a reader of the models (`model_list`, `model_table`, `copilot`) was last called; a plain float, set under `self.lock`
        self.guarding = False  # (hook extension) the board serves this link: with no judging service (`presence_of` None) it then sends nothing (`noservice`); tests and a link without a board leave it off
        self.asked_of: Optional[Callable[[str], bool]] = None  # (hook extension) the board gives `hookserve.was_asked`: a call the gate answered with ask waits for the person, it is not unjudged
        self.presence_of: Optional[Callable[[str], Dict[str, Any]]] = None  # (hook extension) the board gives `hookserve.present` when its judging service runs; None: no guard (no preflight, `_guard` does nothing)
        self.used_at: Dict[str, float] = {}  # chat-reclaim: task -> monotonic time its chat was last seen in use (a turn, a wait for the person, a send of the board)
        self.rested: Dict[str, Dict[str, Any]] = {}  # chat-reclaim: chat -> its cache as it was when it was let go: what a row shows of an idle chat (`chat_of` only)
        self.take_locks: Dict[str, threading.Lock] = {}  # 1.9.2 (P2b): chat -> the lock of the one thread that subscribes it now (`_take_chat`): the host keeps one subscription per chat and cancels the older of two at once
        self.unwanted: Dict[str, Dict[str, Any]] = {}  # 1.9.2 (P2): extension pid (or session id) -> {since, task, chat, logged}: an extension connected for a bound chat the board does not hold (`_reclaim_look`)
        self.reclaim_at = -1e9
        self.let_go_log: Dict[str, Dict[str, Any]] = {}  # 1.9.2 (final): chat -> {ids, at, back}: a bound chat the board let go (the Copilot ids its extension is known by, epoch seconds of the let-go, of the take back or 0): the exit of its extension is no error (`_guard`, `harness doctor`)
        self.marks: Dict[str, Dict[str, Any]] = {}  # 1.9.3: `ready_at` / `creating_at` of the held sessions at the loss of the link, for the read after it (`carry_marks`)
        self.host_born_seen = 0.0  # 1.9.3: the `started` of the host record when a load saw it young; a later load of the same record keeps `host_born` (a reconnect 10 to 30 minutes after the start)
        self.host_born = 0.0  # 1.9.3 (D2): epoch seconds the agent host started, when it started just before this link (its record says so; `_load_host_born`): the stamps it puts on the sessions it restores are no use of their chats
        self.reclaim_doc: Dict[str, Any] = {}  # the last thing `_reclaim_look` wrote (unwanted, over, spare), so a let-go can write the file again with its own part
        self.spare_held = 0  # idle chats the board kept subscribed at the last look (`_subscribe`)
        self.waits_of: Optional[Callable[[], Set[str]]] = None  # 1.9.2 (final): the board gives the folders of the tasks that wait for the person (the hub's rows, memory only): such a chat is kept first among the idle ones
        self.reclaim_kept: Optional[Tuple[int, int, int]] = None  # what the file says now: (unwanted, over, spare)
        self.reclaim_kept_at = 0.0
        self.ext_starting: Dict[str, Tuple[float, str]] = {}  # ext-startup: session of a new chat -> (monotonic start, chat): its extension may still be starting (`_ext_slot`)
        self.guards: Dict[str, Dict[str, Any]] = {}  # (hook extension) task (or SUPER_KEY) -> {state: off|nostart|lost|unjudged, why, at, call, chat}: why the board refused or stopped; cleared by the next send that goes out, and read only through `_guard_live` (dropped when a later turn started or another chat is bound); memory only
        self.guard_at = 0.0
        self.guard_poke = False  # the presence changed: look at once
        self.recent: Dict[str, Any] = {}  # (1.9.x) channel -> deque of (arrival number, action): what the quick lane applied lately, for `_caught_up`
        self.recent_at: Dict[str, float] = {}  # channel -> monotonic time of its newest action
        self.slow_kick = threading.Event()  # (1.9.x) set by the quick lane when a notice made the cache dirty: the slow lane looks at once
        self.refused_send: Dict[str, Dict[str, Any]] = {}  # (hook extension) task -> the message of a send the guard refused (kind, text, model, attachments), kept for "Turn on and send" and "Check again"; memory only, never given to the page
        self.refused_files: Dict[str, List[Dict[str, Any]]] = {}  # (hook extension) task name -> the files of a new task whose chat the guard refused (the bytes are in `created` never: only here, until it is made again or taken away)
        self.guard_done: Dict[str, float] = {}  # call or turn ids the guard dealt with (answered, denied, stopped), so a slow host is not told twice
        self.consented: Dict[str, float] = {}  # turn id -> when the guard answered the extension's load question in it (epoch seconds): the extension can only start from then (`judgeguard.look`)
        self.gh_login: Optional[ghauth.Login] = None  # 1.8.x: the sign-in the Enter page started (`gh auth login --web`)
        self.gh_login_handed = False

    # --- the page side: reads only ------------------------------------------------------------------------------------------

    def start(self) -> None:
        if self.enabled and self.thread is None:
            self.thread = threading.Thread(target=self._run, name="vscode-link", daemon=True)
            self.thread.start()

    def stop(self) -> None:
        self.stop_flag.set()
        self.wake.set()
        if self.thread is not None:
            self.thread.join(5)

    def drops(self) -> int:
        with self.lock:
            return self.losses

    def status(self) -> Dict[str, Any]:
        """`{ready, bound, unbound, why}`: for `/api/status` and `/api/board`. `bound` and `unbound` count the open tasks."""
        with self.lock:
            return {"ready": self.ready, "bound": len(self.bound) if self.ready else 0, "unbound": len(self.unbound) if self.ready else 0, "why": "ok" if self.ready else self.why}

    def copilot(self) -> Dict[str, Any]:
        """For the Enter screen, from the cache: how many models the host lists (those the policy allows)."""
        with self.lock:
            self.models_wanted_at = time.monotonic()
            return {"models": len(self.models) if self.ready else 0, "read": bool(self.models_read)}  # `read`: the host's list was read on this connection (an empty cache before that says nothing)

    def chat_of(self, task: str, name: str = "") -> Dict[str, Any]:
        """What a row or a task page shows of the chat: `{bound, why, state, title, model, how}` and, when the chat said something, `sub` and `recent`.
        Shortly after the connection went away (KEEP_SHOWN), a chat that is not found again yet is shown as it was, with `kept: true` (1.7.45)."""
        with self.lock:
            binding = self.bound.get(task) if self.ready else None
            if not binding:
                if task in self.shown and time.monotonic() - self.lost_at < KEEP_SHOWN:
                    return dict(self.shown[task], kept=True)
                gone: Dict[str, Any] = {"bound": False, "why": self.unbound.get(task, "") if self.ready else self.why}
                guard = self._guard_live(task)
                if guard:
                    gone["guard"] = guard_view(guard)
                return gone
            summary = self.sessions.get(binding["session"]) or {}
            cached = self.chats.get(binding["chat"]) or self.rested.get(binding["chat"]) or {}
            out: Dict[str, Any] = {"bound": True, "how": binding.get("how", ""), "title": str(summary.get("title") or binding.get("title") or ""), "state": chat_state(summary, cached)}
            guard = self._guard_live(task)
            if guard:
                out["guard"] = guard_view(guard)  # (hook extension) why the board refused to send or stopped the turn, until the chat moves on (a send of the board, a turn of anyone, another chat bound)
            if cached.get("state"):
                if out["state"] == "error":
                    out["error"] = ahp.last_error(cached["state"])  # 1.8.4: what the last turn failed with, and whether Try again can run it (the super view)
                found = tasksub.facts(cached["state"], self.root)
                out["model"] = found["model"]
                out["model_name"] = next((str(item.get("name") or "") for item in self.models if item.get("id") == found["model"]), "")  # as the pickers call it; not listed: the page falls back on the id
                if found["busy"] and found["started"]:
                    out["started_at"] = found["started"]  # the run time of the latest turn is counted by the page, only while it runs
                out["context"] = chatctx.meter(cached["state"], self.limits)  # None: unknown, shown empty
                out["effort"] = chatctx.effort(cached["state"], found["model"])  # only what a message said; None: not known
                out["fusion"] = chatctx.fusion(cached["state"])
                if chatctx.compact_failed(cached["state"]):
                    out["compact_failed"] = True  # 1.9.6: the newest turn is a `/compact` that did not compact: the context ring says so (a person's Compact is not tried again)
                out["model_ask"] = modelcheck.asked(cached["state"])  # 1.9.6 (D15): the model a message asked for and another one ran it: `{wanted, ran}`, else None (the head shows a warning with both names)
                out["window"] = chatctx.capacity(found["model"], self.limits, chatctx.chosen_size(cached["state"], found["model"]))  # None: not listed
                sub = tasksub.sub_of(found, cached.get("tool_at", "") if found["busy"] else "")
                if sub:
                    out["sub"] = sub
                if found["reply"]:
                    out["recent"] = tasksub.recent_text(found["reply"])
            return out

    def live(self, task: str, last: str = "", have: int = -1) -> Dict[str, Any]:
        """`_live`, and (1.9.8, the person) what each subagent shown spent: `sub.aiu`, in credits, from the events file of the chat's Copilot sessions, read after the lock is let go
        (`copilot_events.sub_credits`, cached while the file does not change). A subagent the file says nothing about gets no number."""
        answer = self._live(task, last, have)
        said = [item for item in answer.get("items") or [] if isinstance(item, dict) and item.get("k") == "me" and not item.get("same") and item.get("source") in (promptsource.PERSON, promptsource.BOARD)]
        if said:  # who said it, with the record of what the board sent (`.task/sent.jsonl`, read after the lock is let go): the super agent's message shows its face (1.9.9), a text of the board no template knows is the board's
            sent = promptsource.sends(self.root, f"{tasks.TASKS_DIR}/{task}" if "/" not in task else task)
            for item in said if sent else ():
                text = str(item.get("text") or "")
                item["source"] = promptsource.source_of(text, text.endswith("\u2026"), item["t0"] / 1000.0 if item.get("t0") else None, sent)
                chatlive.lay_out(item)  # the super agent's is known only here
        subs = [item for item in answer.get("items") or [] if isinstance(item, dict) and isinstance(item.get("sub"), dict)]
        if subs:
            with self.lock:
                binding = self.bound.get(task) if self.ready else None
                ids = sorted(self._sdk_of(binding["session"], binding.get("chat"))) if binding and binding.get("session") else []
            spent = copilot_events.sub_credits(ids) if ids else {}
            for item in subs:
                if item.get("id") in spent:
                    item["sub"]["aiu"] = round(spent[item["id"]], 3)
        return answer

    def _live(self, task: str, last: str = "", have: int = -1) -> Dict[str, Any]:
        """For the Live tab of an open task, from the cache only (no file, no call to the host): `{rev, n, bound, why | state, started, now, items, more, before}`. `last` is the `rev` the page already has:
        when nothing changed the answer is only `{rev, same: true}`. `task` is the folder name of the task. The items are those of the last turn, all of them (`chatlive.build`); `n` is the number of
        the chat's last change, which the page sends back as `have`: an item that has not changed since is then a stub (`{id, k, same: true}`). `before`: where the steps that fell out of memory
        begin (`older` gives them), else None."""
        with self.lock:
            binding = self.bound.get(task) if self.ready else None
            if not binding and last and task in self.shown and time.monotonic() - self.lost_at < KEEP_SHOWN:
                return {"rev": last, "same": True}  # 1.7.45: the connection came and goes: the page keeps what it shows for a while
            if not binding:
                why = self.unbound.get(task, "") if self.ready else self.why
                rev = "x:" + why
                return {"rev": rev, "same": True} if rev == last else {"rev": rev, "bound": False, "why": why}
            cached = self.chats.get(binding["chat"])
            resting = False
            if cached is None:  # 1.9.8 (the person): a chat let go (chat-reclaim) is not read again for a page: its Live shows the copy kept at the let-go, or says it rests; never "being read" for ever
                cached = self.rested.get(binding["chat"])
                idle = self.idle_after()
                resting = cached is not None or not self._in_use(task, binding, time.monotonic(), time.time(), idle)
            state = chat_state(self.sessions.get(binding["session"]) or {}, cached or {})
            subs = self._subs_of(binding)
            steps = ",".join(f"{sub['call']}.{(self.chats.get(sub['chat']) or {}).get('rev', -1)}.{sub.get('status')}" for sub in subs)  # a subagent's step changes the answer too
            rev = f"{binding['chat']}:{cached.get('rev', 0) if cached else -1}:{state}:{steps}" + (":rest" if resting else "")
            if rev == last:
                return {"rev": rev, "same": True}
            if cached is None:  # bound: the chat is being read, or it rests and no copy of it is kept (the board started since it was let go)
                return {"rev": rev, "bound": True, "state": state, "now": int(time.time() * 1000), "items": [], "more": False, "started": "", "before": None, "turn": "", **({"resting": True} if resting else {"loading": True})}
            number = cached.get("rev", 0)
            if not last.startswith(binding["chat"] + ":"):
                have = -1  # the page last saw another chat (the task was bound again) or nothing: no item of this chat is on it
            found = chatlive.build(cached["state"], cached.get("marks") or {}, self.root, cached.setdefault("memo", {}), have, number, {sub["call"] for sub in subs})  # a call with a subagent is whole: `sub` goes on it
            chatlive.attach_subs(found["items"], [(sub, self.chats.get(sub["chat"])) for sub in subs], self.root, cached["state"])
            # `queued`: the messages that go after the running turn; `retry`: the last turn ended in an error that Try again can run again (1.6.99)
            return {"rev": rev, "n": number, "bound": True, "state": state, "now": int(time.time() * 1000), **found, **({"resting": True} if resting else {}), "queued": ahp.queued(cached["state"]), "steering": self._steering(cached["state"], state), "retry": bool(ahp.resumable_turn(cached["state"])),
                    "round": with_cost(chatlive.round_facts(cached["state"]), cached["state"]),  # B9: the live numbers of the title of the round (1.10: and its estimate on the API key)
                    "activity": cached["state"].get("activity") or "", "background": list(cached["state"].get("backgroundWork") or []),  # B15, B16
                    **({"way": "cli"} if self.own_way == "cli" else {})}  # 1.10: the page greys Withdraw and says how a steer goes on the CLI way

    @staticmethod
    def _steering(held: Dict[str, Any], state: str) -> List[Dict[str, str]]:
        """F5: the messages sent into the running turn that the agent has not taken yet, for the Live view ("Sent. Waits for the agent's next step."), words cut as the feed cuts them. Shown only while
        the chat runs a turn, and not once the running turn's own message holds the same words (the agent took it: the feed shows it as the person's). The reducer also drops them when a turn starts or ends."""
        if state != "busy":
            return []
        active = held.get("activeTurn") if isinstance(held.get("activeTurn"), dict) else {}
        said = active.get("message") if isinstance(active.get("message"), dict) else {}
        taken = " ".join(str(said.get("text") or "").split())
        out = []
        for item in ahp.steering(held)[:5]:
            if taken and " ".join(item["text"].split()) == taken:
                continue
            out.append({"id": item["id"], "text": chatlive.cut(item["text"], chatlive.TEXT_CAP)[0]})
        return out

    def older(self, task: str, turn: str, before: int, count: int = 60) -> Dict[str, Any]:
        """The steps of the turn `turn` that came before part `before` (the `before` of `live`), from the task's stream file: `{items, before}`, the newest `count` of them, oldest first. `before`: where
        the next older ones end (`{turn, i}`), None when nothing older is left. The person's own message is among the items only when the first part of the turn is. A task that is not bound, a turn
        the file does not hold, a file that cannot be read: `{items: [], before: None}`. Never raises; the file is read after the lock is let go."""
        nothing: Dict[str, Any] = {"items": [], "before": None}
        try:
            with self.lock:
                binding = self.bound.get(task) if self.ready else None
                chat = str(binding["chat"]) if binding else ""
            if not chat or not isinstance(turn, str) or not isinstance(before, int) or isinstance(before, bool):
                return nothing
            found = next((item for item in chatstream.read(self.root, task, chat)["turns"] if item["id"] == turn and not item.get("sub")), None)
            if found is None:
                return nothing
            parts = found["parts"]
            earlier = [part for part in parts if part["i"] < before]
            chosen = earlier[-max(1, int(count)):]
            if not chosen:
                return nothing
            view: Dict[str, Any] = {"id": found["id"], "parts": chosen}
            if chosen[0] is parts[0]:  # the start of the turn: what the person said goes with it
                view.update(text=found["text"], files=found["files"])
            marks = {}  # the times are in the parts themselves
            more = len(earlier) > len(chosen)
            return {"items": chatlive.items_of(view, False, marks, self.root), "before": {"turn": found["id"], "i": chosen[0]["i"]} if more else None}
        except Exception:  # a page's question must not break the link
            return nothing

    def call(self, task: str, turn: str, ident: str, sub: str = "") -> Dict[str, Any]:
        """What an opened tool call shows (`chatlive.detail`): the call with tool call id `ident` in turn `turn` of the task's chat. The board's memory first (the part is copied out under the lock, the detail
        is built after it), else the task's stream file (read after the lock is let go). `sub`: the id of the tool call of the main chat that started a subagent: the call is then looked for in that
        subagent's chat (memory when it is followed, else the turns of the stream file with that `sub.call`; works for a task that is closed or not bound). Without `sub` a call of a subagent's chat is not looked
        for. Not found, any failure: `{}`. Never raises."""
        try:
            if not isinstance(turn, str) or not isinstance(ident, str) or not ident or not isinstance(sub, str):
                return {}
            held: Optional[Dict[str, Any]] = None
            chat = ""
            with self.lock:
                binding = self.bound.get(task) if self.ready else None
                parent = str(binding["chat"]) if binding else ""
                chat = parent
                if sub:
                    chat = next((str(item["chat"]) for item in self._all_subs(binding) if item.get("call") == sub), "") if binding else ""
                state = (self.chats.get(chat) or {}).get("state") if chat else None
                if isinstance(state, dict):
                    for one in chatlive.all_turns(state):
                        if str(one.get("id") or "") == turn:
                            part = next((part for part in one.get("responseParts") or [] if chatlive.part_id(part) == ident and isinstance(part, dict) and isinstance(part.get("toolCall"), dict)), None)
                            if part is not None:
                                held = dict(part["toolCall"])
                                if isinstance(part.get("_meta"), dict) and not isinstance(held.get("_meta"), dict):
                                    held["_meta"] = part["_meta"]
            if held is not None:
                return chatlive.detail(held, self.root)
            if sub:
                found = next((item for item in self._sub_turns(task, sub, parent) if item["id"] == turn), None)
            else:  # the bound chat's turns; a task that is not bound (closed, C1): a turn of any of its chats
                found = next((item for item in chatstream.read(self.root, task, chat or None)["turns"] if item["id"] == turn and not item.get("sub")), None)
            for part in (found["parts"] if found else []):
                if chatlive.part_id(part) == ident and isinstance(part.get("toolCall"), dict):
                    return chatlive.detail(part["toolCall"], self.root)
            return {}
        except Exception:  # a page's question must not break the link
            return {}

    def receipt(self, task: str, turn: str) -> Dict[str, Any]:
        """The receipt of turn `turn` of the task's chat, once it ended (B6): `chatlive.receipt` (calls, files with their lines and call ids) and `{turn, at, ms, ctx, credits}`. `at`: when it began;
        `ms`: how long it took (the host's duration); `ctx`: `{from, to}`, the percent of the context window after the turn before and after this one (`from` is 0 for the chat's first turn,
        None when not known); `credits`: what the session's total grew by in this turn, None when the host did not say for both. From memory when the turn is there whole; when its parts fell out
        of memory (`dropped`) or it is gone, from the task's stream file (read after the lock is let go: there `credits` is None and `ctx` only when the window is known). A turn that runs, one
        not found, any failure: `{}`. Kept per chat and turn: a turn that ended does not change. Never raises."""
        try:
            if not isinstance(turn, str) or not turn:
                return {}
            with self.lock:
                binding = self.bound.get(task) if self.ready else None
                chat = str(binding["chat"]) if binding else ""
                cached = self.chats.get(chat) if chat else None
                if cached is None:
                    return {}
                kept = cached.setdefault("receipts", {})
                if turn in kept:
                    return dict(kept[turn])
                state = cached["state"]
                active = state.get("activeTurn") if isinstance(state.get("activeTurn"), dict) else None
                if active and str(active.get("id") or "") == turn:
                    return {}
                turns = [one for one in state.get("turns") or [] if isinstance(one, dict)]
                at = next((n for n, one in enumerate(turns) if str(one.get("id") or "") == turn), -1)
                held = turns[at] if at >= 0 else None
                before = turns[at - 1] if at > 0 else None
                first = at == 0 and len(turns) == 1  # the memory keeps the last two turns: one alone is the chat's first
                parts = [dict(part) for part in held.get("responseParts") or [] if isinstance(part, dict)] if held and not held.get("dropped") else None
                limits = dict(self.limits)
                state_copy = {"turns": [dict(one) for one in turns], "activeTurn": active}
            usage = held.get("usage") if held else None
            started, length = (held.get("startedAt"), held.get("duration")) if held else ("", None)
            if parts is None:  # not whole in memory: the file has every part
                found = next((one for one in chatstream.read(self.root, task, chat)["turns"] if one["id"] == turn and not one.get("sub")), None)
                if found is None or not found.get("state"):
                    return {}
                parts = found["parts"]
                usage = usage or found.get("usage")
                started = started or found.get("at")
                length = length if length is not None else found.get("duration")
            out = chatlive.receipt(parts, self.root)
            after = chatctx.percent_of(usage, state_copy, limits)
            prior = chatctx.percent_of(before.get("usage"), state_copy, limits) if before else (0.0 if first else None)
            spent_now = chatctx.session_total(usage)
            spent_then = chatctx.session_total(before.get("usage")) if before else (0.0 if first else None)
            out.update(turn=turn, at=str(started or ""), ms=length if isinstance(length, (int, float)) and not isinstance(length, bool) and length >= 0 else None,
                       ctx={"from": prior, "to": after} if after is not None else None,
                       credits=round(max(0.0, spent_now - spent_then), 2) if spent_now is not None and spent_then is not None else None)
            cost = turn_cost(usage)
            if cost:
                out["cost"] = cost  # 1.10, the CLI way: `{usd, calls, unpriced}`, the turn's estimate on the API key
            with self.lock:
                again = self.chats.get(chat)
                if again is not None:
                    store = again.setdefault("receipts", {})
                    store[turn] = out
                    while len(store) > 8:
                        store.pop(next(iter(store)))
            return dict(out)
        except Exception:  # a page's question must not break the link
            return {}

    def turn_items(self, task: str, turn: str) -> Dict[str, Any]:
        """(C1) The whole of one turn of the task's chats as Live items, for the Agent actions tab: `{items, turn}`. From the board's memory when the turn is there whole, else from the task's
        stream file (any of its chats: the task need not be bound or open). Not found, any failure: `{items: [], turn}`. Never raises; the file is read after the lock is let go."""
        nothing: Dict[str, Any] = {"items": [], "turn": turn if isinstance(turn, str) else ""}
        try:
            if not isinstance(turn, str) or not turn:
                return nothing
            with self.lock:
                binding = self.bound.get(task) if self.ready else None
                state = (self.chats.get(str(binding["chat"])) or {}).get("state") if binding else None
                held = None
                if isinstance(state, dict):
                    held = next((dict(one) for one in chatlive.all_turns(state) if str(one.get("id") or "") == turn and not one.get("dropped") and one is not state.get("activeTurn")), None)
                    marks = dict((self.chats.get(str(binding["chat"])) or {}).get("marks") or {})
            if held is not None:
                return {"items": chatlive.items_of(held, False, marks, self.root), "turn": turn}
            found = next((one for one in chatstream.read(self.root, task)["turns"] if one["id"] == turn and not one.get("sub")), None)
            if found is None:
                return nothing
            return {"items": chatlive.items_of(found, False, {}, self.root), "turn": turn}
        except Exception:  # a page's question must not break the link
            return nothing

    def _whole_turn(self, task: str, turn: str) -> Optional[Dict[str, Any]]:
        """Turn `turn` of the task's chats with every part, for a search (B20): from memory when it holds the turn whole; else the task's stream file (the bound chat, else any of the task's), with
        the parts memory has and the file not yet (the newest of a turn that runs) after them. None when neither has it. The parts are copied under the lock; the file is read after it."""
        with self.lock:
            binding = self.bound.get(task) if self.ready else None
            chat = str(binding["chat"]) if binding else ""
            state = (self.chats.get(chat) or {}).get("state") if chat else None
            held = None
            if isinstance(state, dict):
                one = next((one for one in chatlive.all_turns(state) if str(one.get("id") or "") == turn), None)
                if one is not None:
                    held = dict(one, responseParts=[dict(part) for part in one.get("responseParts") or [] if isinstance(part, dict)])
        if held is not None and not held.get("dropped"):
            return held
        found = next((one for one in chatstream.read(self.root, task, chat or None)["turns"] if one["id"] == turn and not one.get("sub")), None)
        if found is None:
            return held
        known = {chatlive.part_id(part) for part in found["parts"]}
        extra = [part for part in (held or {}).get("responseParts") or [] if chatlive.part_id(part) and chatlive.part_id(part) not in known]
        view = dict(found, parts=list(found["parts"]) + extra)
        if held is not None and isinstance(held.get("message"), dict):
            view["message"] = held["message"]
        return view

    def find(self, task: str, turn: str, query: str) -> Dict[str, Any]:
        """(B20) Where `query` is in turn `turn` of the task's chat, every part of it, also those memory let go of: `chatlive.search` and `{turn}`. Not found, any failure: no hit. Never raises."""
        nothing: Dict[str, Any] = {"hits": [], "more": False, "turn": turn if isinstance(turn, str) else ""}
        try:
            if not isinstance(turn, str) or not turn or not isinstance(query, str):
                return nothing
            whole = self._whole_turn(task, turn)
            if whole is None:
                return nothing
            return dict(chatlive.search(whole, query, self.root), turn=turn)
        except Exception:  # a page's question must not break the link
            return nothing

    def counts(self, task: str, turn: str, before: int) -> Dict[str, Any]:
        """(B19) How many of the steps of turn `turn` before part `before` (those the page has not loaded) are in each filter: `chatlive.facets`, with `{turn, before}`. Those steps are over: they do
        not change, so the page asks once per place. Never raises."""
        try:
            found = self.older(task, turn, before, 1000000) if isinstance(before, int) and not isinstance(before, bool) and before > 0 else {"items": []}
            return dict(chatlive.facets(found["items"]), turn=turn, before=before)
        except Exception:  # a page's question must not break the link
            return dict(chatlive.facets([]), turn=turn, before=before)

    def sub(self, task: str, call: str, have: int = -1) -> Dict[str, Any]:
        """The whole chat of the subagent that tool call `call` of the task's chat started, for the side panel (B4a): `{call, title, st, items, turn, n, usage: {calls, ms?}}`. `items`: all the items of all the
        turns of that chat in order (`chatlive.build_all`), the first of each turn is the prompt the subagent was given (kind `me`). `st`: `run`, `wait`, `done` or `fail` (as on the call's summary); `turn`: the id
        of the last turn (the page opens a call with it: `call(..., sub=call)`); `n`: the number of the chat's last change, which the page sends back as `have`: from memory an item not changed since is
        a stub `{id, k, same: true}` (as in `live`; the memo is kept on the subagent's own cache entry). From memory when the chat is followed and holds all of its parts; else from the task's stream file (turns with
        that `sub.call`, the bound chat as `parent` when known, else any): then the items are whole and `n` is -1. A chat whose memory dropped parts (`dropped`) is read from the file whole, its
        state still from memory. The task need not be bound or open. `usage.calls`: tool calls counted; `ms`: the turns' durations the host or the file knows. Unknown call or any failure: `{}`. Never raises; the file is
        read after the lock is let go."""
        try:
            if not isinstance(task, str) or not isinstance(call, str) or not call:
                return {}
            have = have if isinstance(have, int) and not isinstance(have, bool) else -1
            out: Optional[Dict[str, Any]] = None
            parent, title, known = "", "", ""  # `known`: the state memory gives (run, wait, done, fail); empty: the chat is not in memory
            with self.lock:
                binding = self.bound.get(task) if self.ready else None
                if binding:
                    parent = str(binding["chat"])
                    entry = next((item for item in self._all_subs(binding) if item.get("call") == call), None)
                    title = str((entry or {}).get("title") or "")
                    held = self.chats.get(entry["chat"]) if entry else None
                    if held is not None and isinstance(held.get("state"), dict):
                        main = (self.chats.get(parent) or {}).get("state") or {}
                        mine = next((one for turn in chatlive.all_turns(main) for ident, one in chatlive._calls_of(turn) if ident == call), None)
                        known = chatlive.sub_status(held["state"], chatlive.state_of(mine, bool(main.get("activeTurn"))) if mine else "")
                        number = held.get("rev", 0)
                        built = chatlive.build_all(held["state"], held.get("marks") or {}, self.root, held.setdefault("memo", {}), have, number)
                        if built["items"] and not built["dropped"]:
                            out = {"call": call, "title": title, "st": known, "items": built["items"], "turn": built["turn"], "n": number, "usage": self._sub_usage(chatlive.all_turns(held["state"]))}
            if out is not None:
                return out
            turns = self._sub_turns(task, call, parent)
            if not turns:
                return {}
            st = known or ("fail" if turns[-1]["state"] == "error" else "done")  # no memory: nothing runs (a turn of the file that never ended was cut off with the board)
            items: List[Dict[str, Any]] = []
            for at, one in enumerate(turns):
                items.extend(chatlive.items_of(one, known in ("run", "wait") and at == len(turns) - 1, {}, self.root))
            return {"call": call, "title": title, "st": st, "items": items, "turn": turns[-1]["id"], "n": -1, "usage": self._sub_usage(turns)}
        except Exception:  # a page's question must not break the link
            return {}

    @staticmethod
    def _sub_usage(turns: List[Dict[str, Any]]) -> Dict[str, Any]:
        """`{calls, ms?}` of the turns of a subagent's chat, from memory (`responseParts`) or from the file (`parts`): the tool calls and the durations the host gave."""
        calls = sum(1 for one in turns for part in (one.get("responseParts") if isinstance(one.get("responseParts"), list) else one.get("parts") or []) if isinstance(part, dict) and part.get("kind") == "toolCall")
        took = sum(int(one["duration"]) for one in turns if isinstance(one.get("duration"), (int, float)) and not isinstance(one.get("duration"), bool))
        return {"calls": calls, **({"ms": took} if took > 0 else {})}

    def _sub_turns(self, task: str, call: str, parent: str = "") -> List[Dict[str, Any]]:
        """The turns of the stream file that a subagent worked in, the one chat whose turns say `sub.call == call` (the turns of `parent`'s task chat first when it is known and has one, else any chat), oldest first.
        Reads the file: not under the lock."""
        found = [one for one in chatstream.read(self.root, task)["turns"] if isinstance(one.get("sub"), dict) and one["sub"].get("call") == call]
        chats = [one["chat"] for one in found if parent and one["sub"].get("parent") == parent] or [one["chat"] for one in found]
        return [one for one in found if one["chat"] == chats[0]] if chats else []

    def _all_subs(self, binding: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Every chat of a subagent the session lists for the bound chat (followed or not). The caller holds the lock."""
        held = self.sess.get(binding["session"]) or {}
        return [item for item in (held.get("state") or {}).get("subchats") or [] if item.get("parent") == binding["chat"]]

    def _subs_of(self, binding: Dict[str, Any]) -> List[Dict[str, Any]]:
        """The chats of the subagents the bound chat started, the newest `SUB_FOLLOW`, as the session says. The caller holds the lock."""
        held = self.sess.get(binding["session"]) or {}
        return [item for item in (held.get("state") or {}).get("subchats") or [] if item.get("parent") == binding["chat"]][-SUB_FOLLOW:]

    def _sub_targets(self, binding: Dict[str, Any]) -> List[Dict[str, str]]:
        """The subagent calls that run now in the bound chat, with the chat of each subagent (1.8): from the running `task` calls of the chat's turn (`chatask.sub_calls`), and the chats the session
        lists for a call that still runs. `{chat, agent, call}`. A call that ended is not here: its chat is let go at the next look. The caller holds the lock."""
        main = self.chats.get(binding["chat"])
        if not main:
            return []
        found = chatask.sub_calls(main["state"])
        running = {str(call.get("toolCallId")) for call in self._running_calls(main["state"]) if call.get("status") in chatask.RUNNING}
        for sub in self._subs_of(binding):  # the session says which chat a call made (`origin`); the call must still run in the chat of the task
            if sub["call"] in running and all(item["chat"] != sub["chat"] for item in found):
                found.append({"chat": sub["chat"], "agent": chatask.one_line(sub.get("title") or "", 60), "call": sub["call"]})
        return found

    @staticmethod
    def _running_calls(state: Dict[str, Any]) -> List[Dict[str, Any]]:
        active = state.get("activeTurn") if isinstance(state.get("activeTurn"), dict) else {}
        return [part["toolCall"] for part in active.get("responseParts") or [] if isinstance(part, dict) and isinstance(part.get("toolCall"), dict)]

    def _sub_items(self, binding: Dict[str, Any]) -> List[Dict[str, Any]]:
        """The tool calls that wait for a confirmation in the chats of the running subagents, as items (`chatask.sub_item`). The caller holds the lock."""
        items = []
        for target in self._sub_targets(binding):
            cached = self.chats.get(target["chat"])
            item = chatask.sub_item(target["chat"], target["agent"], cached["state"]) if cached else None
            if item:
                items.append(item)
        return items

    def context_card(self, task: str) -> Dict[str, Any]:
        """For the context card of the task page: `parts` (what the context holds, `chatctx.parts`; None: the chat says nothing) and `cost` (credits of the session; None: not known)."""
        with self.lock:
            binding = self.bound.get(task) if self.ready else None
            state = (self.chats.get(binding["chat"]) or {}).get("state") if binding else None
            if not isinstance(state, dict):
                return {"parts": None, "cost": None}
            found = chatctx.meter(state, self.limits)
            return {"parts": chatctx.parts(state, found["percent"] if found else None), "cost": chatctx.session_cost(state)}

    def chat_options(self, task: str) -> Dict[str, Any]:
        """The settings of the chat of `task` a person may change, from the cache: `{mode: {value, choices}, autoApprove: {value, choices}}`, the choices as the host offers them. A value set on
        the chat goes over the session's. Empty: no chat, or the host has not told us."""
        with self.lock:
            binding = self.bound.get(task) if self.ready else None
            if not binding:
                return {}
            config = ((self.sess.get(binding["session"]) or {}).get("state") or {}).get("config") or {}
            chat = ahp.config_values((self.chats.get(binding["chat"]) or {}).get("state") or {})
            return {key: {"value": chat.get(key) or (config.get("values") or {}).get(key), "choices": (config.get("choices") or {}).get(key) or []} for key in ahp.CHAT_SETTINGS if (config.get("choices") or {}).get(key)}

    def overlay(self, rows: List[Dict[str, Any]]) -> None:
        """Put `chat` on every open row, and `sub` where the chat has something newer than the hook log gave. No I/O."""
        for row in rows:
            if row.get("status") != "open":
                continue
            chat = self.chat_of(row["task"], row.get("name", ""))
            sub = chat.pop("sub", None)
            chat.pop("recent", None)
            row["chat"] = chat
            if sub:
                row["sub"] = sub

    def model_list(self) -> List[Dict[str, Any]]:
        with self.lock:
            self.models_wanted_at = time.monotonic()
            return [dict(item) for item in self.models] if self.ready else []

    def model_table(self) -> Dict[str, Any]:
        """(1.8.38) Settings > Copilot, "N models" opened: `{on: [{name, price, window}], off: [{name, price}]}`. Empty when the link is not up."""
        with self.lock:
            self.models_wanted_at = time.monotonic()
            if not self.ready:
                return {"on": [], "off": []}
            on = [{"name": item.get("name") or item.get("id"), "price": item.get("price") or "", "window": (self.limits.get(item.get("id")) or {}).get("window"),
                   **({"source": item["source"]} if item.get("source") else {})} for item in self.models]  # 1.10: the CLI way says where each model comes from
            return {"on": on, "off": [{"name": item["name"], "price": item["price"]} for item in self.models_off]}

    def running_chats(self) -> List[Dict[str, str]]:
        """The chats VS Code would ask about when it quits (`veto.chat`): the host lists them as running or as waiting for the person, in any folder, not only the chats of tasks. From the cache; empty when the link is not up.
        `{title, state (busy | input), task}`: `task` is the folder of the open task the chat is bound to, else empty."""
        with self.lock:
            if not self.ready:
                return []
            owner = {binding["session"]: task for task, binding in self.bound.items()}
            out = []
            for resource, summary in self.everywhere.items():
                state = ahp.status_name(summary.get("status"))
                if state in ("busy", "input"):
                    out.append({"title": str(summary.get("title") or ""), "state": state, "task": owner.get(resource, "")})
            return out

    def waiting_names(self) -> List[str]:
        """The names of the tasks the board made a chat for and whose task is not there yet."""
        with self.lock:
            return [item["name"] for item in self.created]

    def cid_of(self, name: str) -> str:
        """1.9.x: the cid the page gave the call that made the task `name`, or "" (the row and the `making` entry hold it, so the page's pending row can be told from the real one)."""
        with self.lock:
            return self.cids.get(name, "")

    def making(self) -> List[Dict[str, Any]]:
        """The tasks the board made a chat for that are not there yet, for the board's placeholders, oldest first (1.8.5): `{name, kind, since, stage, stage_since, slow, error}`.
        `stage` (1.8.7): `asking` (VS Code is making the chat), `sent` (made, the first message went), `judge` (sent; the harness extension of the chat has not connected yet), `opening` (VS Code lists it: its first turn runs), `refused` (with `error`),
        `lost` (the connection went before VS Code answered: picked up again when it comes back). `slow`: `asking` for longer than STAGE_SLOW."""
        now = time.monotonic()
        with self.lock:
            out = []
            for item in self.created:
                stage = self._shown_stage(item)
                out.append({"name": str(item.get("name") or ""), "kind": str(item.get("kind") or ""), "since": str(item.get("made_at") or ""), "stage": stage,
                            "stage_since": str(item.get("stage_at") or item.get("made_at") or ""), "slow": stage == "asking" and now - float(item.get("stage_clock") or now) > STAGE_SLOW,
                            "error": str(item.get("error") or ""), "initiator": str(item.get("initiator") or "")})
                if item.get("queued"):
                    out[-1]["queued"] = int(item["queued"])  # ext-startup: waits until fewer new chats are starting their extension
                if item.get("cid"):
                    out[-1]["cid"] = str(item["cid"])
            return out

    def _shown_stage(self, item: Dict[str, Any]) -> str:
        """The stage of a chat being made as the page shows it (under the lock): `sent` becomes `judge` while the harness extension of the chat has not connected yet (hook extension: nothing runs before it can judge),
        then `opening` once the host lists the chat. No guard (`presence_of` not given): `judge` is never shown."""
        stage = str(item.get("stage") or "sent")
        if stage != "sent":
            return stage
        if self.presence_of is not None and item.get("session"):
            try:
                if self._presence_locked(item["session"], item.get("chat")).get("state") not in ("connected", "unknown"):  # unknown: the chat's Copilot session id comes with its first model call
                    return "judge"
            except Exception:  # noqa: BLE001 - a helper: without it the page shows the step before
                pass
        if item.get("session") and item["session"] not in self.expect and item["session"] in self.sessions:
            return "opening"
        return stage

    def made_stage(self, name: str) -> str:
        """1.8.7: how far the chat the board is making for the task `name` is (`asking`, `sent`, `judge`, ...), or "" when none is being made."""
        with self.lock:
            found = [item for item in self.created if item.get("name") == name]
            return self._shown_stage(found[-1]) if found else ""

    def dismiss_making(self, name: str) -> bool:
        """Take away a task being made that VS Code refused, or whose connection went before VS Code answered (1.8.7, the × of its placeholder). One that is being asked cannot be taken away."""
        with self.lock:
            found = [item for item in self.created if item.get("name") == name and item.get("stage") in ("refused", "lost")]
            self.created = [item for item in self.created if item not in found]
            if found:
                self.refused_files.pop(name, None)
            return bool(found)

    def _stage(self, made: Dict[str, Any], stage: str, error: str = "") -> None:
        with self.lock:
            made.update(stage=stage, stage_at=utc_now(), stage_clock=time.monotonic(), error=error)
            self.dirty = True

    def turn_mark(self, task: str) -> Tuple[str, str, str]:
        """1.8.5: where the chat of `task` stands, to tell that a new turn began after the board sent something: (chat, id of the last turn, id of the running turn). Empty parts: not known."""
        with self.lock:
            binding = self.bound.get(task) if self.ready else None
            if not binding:
                return ("", "", "")
            state = (self.chats.get(binding["chat"]) or {}).get("state") or {}
            turns = [turn for turn in state.get("turns") or [] if isinstance(turn, dict)]
            active = state.get("activeTurn") if isinstance(state.get("activeTurn"), dict) else {}
            return (str(binding["chat"]), str(turns[-1].get("id") or "") if turns else "", str(active.get("id") or ""))

    def create_blocked(self) -> str:
        """Why a chat cannot be made now (`off`, `not-ready`), from the cache. Empty: it can."""
        with self.lock:
            return "off" if not self.enabled else "" if self.ready else "not-ready"

    def create(self, plan: Dict[str, Any], text: str, attachments: Optional[List[Dict[str, Any]]] = None, cid: str = "") -> Dict[str, Any]:
        """Make a chat for the task of `plan` and send `text` to it, on a thread of its own, with no time limit (1.8.7): a VS Code that answers late still gets its first message,
        so no empty chat is left. A chat for a task (`plan["name"]`) is handed over and this returns at once: `{session, pending: True}`; the board's "being created" shows how it
        goes (`making`). A chat with no task (a one-click skill) is waited for as before: {session, chat, initiator, turn}, or Refused (`off`, `not-ready`, `timeout`) or the host's
        error; after `timeout` it still goes on."""
        why = self.create_blocked()
        if why:
            raise Refused(why)
        resource = "ahp-session:/" + str(uuid.uuid4())
        made = {"name": plan["name"], "kind": plan["kind"], "source": plan["source"], "lang": plan["lang"], "permission": plan["permission"], "model": plan["model"], "text": text,
                "files": chatsend.listed(attachments or []), "session": resource, "chat": "", "title": "", "made_at": utc_now(), "clock": time.monotonic(),
                "keep_model": plan.get("keep_model", True), "think": plan.get("think") or 0, "then": plan.get("then") or "", "stage": "asking", "stage_at": utc_now(), "stage_clock": time.monotonic(), "error": "",
                "approve": plan["approve"], "initiator": "", "cid": clean_cid(cid)}
        run = (plan.get("start") or {}).get("unattended")
        if run:
            made["unattended"] = dict(run, task=plan["name"])  # kept on `made`: a create that is picked up or made again keeps it
        job = Job("create", "", text, plan["model"], dict(plan, session=resource, made=made), attachments)
        if made["name"]:
            with self.lock:
                if made["cid"]:
                    self.cids.pop(made["name"], None)
                    self.cids[made["name"]] = made["cid"]
                    while len(self.cids) > CID_KEEP:
                        self.cids.pop(next(iter(self.cids)))
                self.created.append(made)  # before anything is asked: a chat that is being made is never lost track of
                self.dirty = True
        self.jobs.put(job)
        self.wake.set()
        if made["name"]:
            return {"session": resource, "pending": True}
        job.done.wait()  # 1.8.7: a chat with no task (a one-click skill) is waited for with no limit too: "failed" while it still goes on would make a second one
        if job.error is not None:
            raise _reraise(job.error)
        return job.result

    def super_watch(self, session: str, chat: str) -> None:
        """1.8.1: keep this chat (the super agent's) subscribed, from the next look. Empty `chat`: let go."""
        with self.lock:
            self.super_chat = {"session": session, "chat": chat} if session and chat else None
            if self.super_spare and self.super_chat and self.super_spare["chat"] == self.super_chat["chat"]:
                self.super_spare = None  # the standby became the chat
            self.dirty = True
        self.wake.set()

    def super_spare_watch(self, session: str, chat: str) -> None:
        """1.9.20: keep the standby chat of the super agent subscribed, from the next look. Empty `chat`: let go."""
        with self.lock:
            self.super_spare = {"session": session, "chat": chat} if session and chat and chat != (self.super_chat or {}).get("chat") else None
            self.dirty = True
        self.wake.set()

    def super_let_go(self) -> List[str]:
        """1.10: the person closed Super: neither of its two chats is wanted any more, so the next look unsubscribes them and the host lets their sessions (and extension processes) go.
        Both are noted as let go (`let_go_log`), so the exit of their extensions is no error. Gives the chats that were held."""
        with self.lock:
            held = [dict(item) for item in (self.super_chat, self.super_spare) if item]
            for item in held:
                try:
                    self.let_go_log.pop(item["chat"], None)
                    self.let_go_log[item["chat"]] = {"ids": sorted(self._ids_of(item["session"], item["chat"])), "at": time.time(), "back": 0.0, "before": 0.0, "chat": item["chat"], "session": item["session"]}
                    while len(self.let_go_log) > LETGO_KEEP:
                        self.let_go_log.pop(next(iter(self.let_go_log)))
                except Exception:  # noqa: BLE001 - the note is a help for doctor; the let-go itself must happen
                    pass
            self.super_chat = self.super_spare = None
            self.dirty = True
        self.wake.set()
        return [item["chat"] for item in held]

    def holds(self, chat: str) -> bool:
        """1.10: is this chat subscribed now (its state is in the cache)?"""
        with self.lock:
            return chat in self.chats

    def super_spare_view(self) -> Optional[Dict[str, Any]]:
        """1.9.20, from the cache: `{state, status}` of the standby chat, as `super_view`; None when the link is not ready or there is none."""
        with self.lock:
            if not self.enabled or not self.ready or not self.super_spare:
                return None
            held = self.chats.get(self.super_spare["chat"])
            return {"state": copy.deepcopy(held["state"]) if held else None, "status": ahp.status_name((self.sessions.get(self.super_spare["session"]) or {}).get("status"))}

    def super_view(self) -> Optional[Dict[str, Any]]:
        """1.8.1, from the cache: `{state, status}` of the super agent chat (`state`: its trimmed snapshot, None until it is read; `status`: idle, busy, input, error, unknown), or None when the link is not ready or no chat is watched."""
        with self.lock:
            if not self.enabled or not self.ready or not self.super_chat:
                return None
            held = self.chats.get(self.super_chat["chat"])
            return {"state": copy.deepcopy(held["state"]) if held else None, "status": ahp.status_name((self.sessions.get(self.super_chat["session"]) or {}).get("status"))}

    def super_send(self, plan: Dict[str, Any], text: str) -> Dict[str, Any]:
        """1.8.1: send one turn to the super agent chat on the thread, making the chat first when `plan` names none. `plan`: {session, chat (both empty: make one), agent (file uri), model, approve, spare?}.
        `spare` (1.9.20): the turn is the standby chat's (its warm-up): the chat it goes to is kept as `super_spare`, and `super_chat` stays what it is.
        The answer: {session, chat, turn}. Raises Refused (`off`, `not-ready`, `not-idle`, `timeout`) or the host's error."""
        why = self.create_blocked()
        if why:
            raise Refused(why)
        job = Job("super", "", text, plan.get("model"), plan)
        self.jobs.put(job)
        self.wake.set()
        job.done.wait()  # 1.8.7: making the chat is never given up (an empty chat would be left); the view shows the agent at work meanwhile
        if job.error is not None:
            raise _reraise(job.error)
        return job.result

    def super_stop(self) -> Dict[str, Any]:
        """Stop the turn of the super agent chat that runs (the person's stop key, or the withdraw of their newest words). Refused `no-turn` when none does."""
        why = self.create_blocked()
        if why:
            raise Refused(why)
        job = Job("superstop", "", "", None, {})
        self.jobs.put(job)
        self.wake.set()
        if not job.done.wait(pace.scaled(JOB_WAIT)):
            job.cancelled = True
            raise Refused("timeout")
        if job.error is not None:
            raise _reraise(job.error)
        return job.result

    def _help_wanted(self) -> bool:
        """1.9.8: the Help chat is kept subscribed only while an answer may be running: it is set, no look has seen its last turn end (`help_done`), and either its turn runs now or the page looked lately. A turn that ended and
        that nobody looks at for HELP_KEEP seconds (a closed tab) is let go too. Nothing else holds it, so an idle board does no Help work. (Under the lock, or from a test.)"""
        if not self.help_chat or self.help_done:
            return False
        held = self.chats.get(self.help_chat["chat"])
        running = bool(held and isinstance(held.get("state"), dict) and held["state"].get("activeTurn"))
        return running or time.monotonic() - self.help_seen < pace.scaled(HELP_KEEP)

    def help_view(self) -> Optional[Dict[str, Any]]:
        """1.9.8, from the cache: `{state, status, watched}` of the Help chat, or None when the link is not ready or no Help chat was made. Each look keeps the chat subscribed for HELP_KEEP seconds more; the look that sees the turn
        ended lets it go (`help_done`), so the page stops asking and the board stops reading. `state` is None while the chat is not held (the page keeps what it has drawn)."""
        with self.lock:
            if not self.enabled or not self.ready or not self.help_chat:
                return None
            held = self.chats.get(self.help_chat["chat"])
            state = copy.deepcopy(held["state"]) if held else None
            if state is None and self.help_done and self.help_last is not None:
                state = copy.deepcopy(self.help_last)  # 1.9.8: the chat was let go after a look saw the end: a later look (a second tab, a slow page) still gets the finished answer, not "lost"
            status = ahp.status_name((self.sessions.get(self.help_chat["session"]) or {}).get("status"))
            if state is not None and not state.get("activeTurn") and state.get("turns"):
                self.help_done = True
                self.help_last = copy.deepcopy(state)
            elif not self.help_done:
                self.help_seen = time.monotonic()
            return {"state": state, "status": status, "watched": not self.help_done}

    def help_forget(self) -> None:
        """1.9.8: Start over: the next question makes a new chat. The old one is let go at the next look (it is no longer wanted)."""
        with self.lock:
            self.help_chat = None
            self.help_done = False
            self.help_last = None
            self.dirty = True
        self.wake.set()

    def help_send(self, plan: Dict[str, Any], text: str) -> Dict[str, Any]:
        """1.9.8: one turn for the Help chat, made on the first question (`plan`: {session, chat (both empty: make one), model, approve}); later questions go to the same chat. Raises Refused (`off`, `not-ready`, `not-idle`,
        `unguarded`, `timeout`) or the host's error. The answer: {session, chat, turn}."""
        why = self.create_blocked()
        if why:
            raise Refused(why)
        job = Job("help", "", text, plan.get("model"), plan)
        self.jobs.put(job)
        self.wake.set()
        job.done.wait()  # making the chat is never given up (an empty chat would be left); the page shows the stage meanwhile
        if job.error is not None:
            raise _reraise(job.error)
        return job.result

    def help_stop(self) -> Dict[str, Any]:
        """1.9.8: stop the turn of the Help chat that runs. Refused `no-turn` when none does."""
        why = self.create_blocked()
        if why:
            raise Refused(why)
        job = Job("helpstop", "", "", None, {})
        self.jobs.put(job)
        self.wake.set()
        if not job.done.wait(pace.scaled(JOB_WAIT)):
            job.cancelled = True
            raise Refused("timeout")
        if job.error is not None:
            raise _reraise(job.error)
        return job.result

    def check(self, task: str, kind: str) -> str:
        """From the cache, so a page can say at once: why `kind` (send, steer, stop) cannot be done to the chat of this task now. Empty: it can. The thread looks again before it acts."""
        with self.lock:
            if not self.enabled:
                return "off"
            if not self.ready:
                return "not-ready"
            binding = self.bound.get(task)
            if not binding:
                return "unsure" if self.unbound.get(task) == "ambiguous" else "unbound"
            state = ahp.status_name((self.sessions.get(binding["session"]) or {}).get("status"))
            if NEEDS[kind] and state != NEEDS[kind] and not (kind in ("confirm", "answer") and self._sub_targets(binding)):  # a subagent's chat can wait while the chat of the task says "in progress"
                return "not-" + NEEDS[kind]
            return ""

    def dispatch(self, kind: str, task: str, text: str = "", model: Optional[Dict[str, Any]] = None, attachments: Optional[List[Dict[str, Any]]] = None, plan: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Send a message, steer, or stop the turn of the chat of `task`; the answer of the thread: {chat, turn}. Raises Refused. Returns when the host has been told, not when the agent has answered."""
        why = self.check(task, kind)
        if why:
            raise Refused(why)
        job = Job(kind, task, text, model, plan, attachments)
        self.jobs.put(job)
        self.wake.set()
        if not job.done.wait(pace.scaled(JOB_WAIT)):
            job.cancelled = True  # a late thread must not send what the person was told failed
            raise Refused("timeout")
        if job.error is not None:
            error = _reraise(job.error)
            if kind == "send" and isinstance(error, Refused) and error.why == "unguarded":
                with self.lock:
                    self.refused_send[task] = {"kind": kind, "text": text, "model": model, "attachments": attachments}
            raise error
        return job.result

    def guard_of(self, key: str) -> Dict[str, Any]:
        """What the guard says of a chat or a task being made (`state`, `why`, ...), or {}."""
        with self.lock:
            return dict(self._guard_live(key) or {})

    def take_refused(self, task: str) -> Optional[Dict[str, Any]]:
        """The message of the send the guard refused for `task` (once), or None."""
        with self.lock:
            return self.refused_send.pop(task, None)

    def pulse(self) -> str:
        """1.8.47: a short mark of where the bound chats are, from memory only (no file, no call to the host): per task, the chat's state and how many turns ended. The super view asks for it
        often and runs its full poll only when it changes, so the wait of a task that just stopped shows soon without reading every task each second. Token by token output does not change it."""
        with self.lock:
            if not self.ready:
                return "x:" + self.why
            parts = []
            for task in sorted(self.bound):
                binding = self.bound[task]
                cached = self.chats.get(binding["chat"]) or {}
                state = cached.get("state") if isinstance(cached.get("state"), dict) else {}
                parts.append(f"{task}:{chat_state(self.sessions.get(binding['session']) or {}, cached)}:{len(state.get('turns') or [])}:{1 if state.get('activeTurn') else 0}{self._guard_mark(task)}")
            return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:16]

    def _guard_mark(self, task: str) -> str:
        """(under the lock) the part of a pulse that says the guard has something to say about the task, so the rows and the page are built again when it changes."""
        guard = self._guard_live(task)
        return ":g" + str(guard["state"]) + str(guard["why"])[:12] if guard else ""

    def pulses(self) -> Dict[str, str]:
        """1.9.x: the pieces `pulse` is made of, one for each bound task (task row name -> the chat's state and turns), from memory only, under the same lock. {} when the link is not ready."""
        with self.lock:
            if not self.ready:
                return {}
            found = {}
            for task in self.bound:
                binding = self.bound[task]
                cached = self.chats.get(binding["chat"]) or {}
                state = cached.get("state") if isinstance(cached.get("state"), dict) else {}
                found[task_ops.name_of(task)] = f"{chat_state(self.sessions.get(binding['session']) or {}, cached)}:{len(state.get('turns') or [])}:{1 if state.get('activeTurn') else 0}{self._guard_mark(task)}"
            return found

    def ask_of(self, task: str) -> Optional[Dict[str, Any]]:
        """What the chat of this task waits for a person to answer, from the cache: the oldest tool confirmation or question (`chatask.shown`, plus `count` of them and `since`). None: nothing, or the
        task has no chat, or the item is of another kind. The page may be seconds old: `respond` reads it again."""
        with self.lock:
            binding = self.bound.get(task) if self.ready else None
            held = self.sess.get(binding["session"]) if binding else None
            if not binding:
                return None
            subs = self._sub_targets(binding)
            items = list((held["state"].get("inputNeeded") if held else None) or []) + self._sub_items(binding)  # 1.8: a confirmation in a running subagent's chat is the task's too
            mine = chatask.all_for(items, [binding["chat"]] + [item["chat"] for item in subs])
            if not mine or self._marked(task, self._ids_of(binding["session"], binding["chat"]), bool(self._sdk_of(binding["session"], binding["chat"]))):  # nobody at the screen: `_refuse_alone` answers it, no card
                return None
            seen = lambda one: (held["seen"].get(one["id"]) if held else None) or self.sub_seen.setdefault(one["id"], utc_now())  # noqa: E731
            view = mine[0]
            # `rest`: the next ones (ASK_REST at most), each with its own buttons on the page: a call to allow must not wait behind a question (UX round 2 of the board chat)
            return dict(view, count=len(mine), since=seen(view), rest=[dict(one, count=1, since=seen(one)) for one in mine[1:1 + ASK_REST]])

    def respond(self, kind: str, task: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Allow or deny a tool call (`confirm`), or answer a question (`answer`), on the thread. `payload`: {id, digest, tool_call_id | request_id, approved | answers}. Raises Refused
        (`ask-gone`, `ask-changed`, `not-input`, `unbound`, ...) or a chatask.AnswerError. Returns when the host has been told."""
        why = self.check(task, kind)
        if why:
            raise Refused(why)
        job = Job(kind, task, "", None, payload)
        self.jobs.put(job)
        self.wake.set()
        if not job.done.wait(pace.scaled(JOB_WAIT)):
            job.cancelled = True  # a late thread must not answer what the person was told failed
            raise Refused("timeout")
        if job.error is not None:
            raise _reraise(job.error)
        return job.result

    # --- the thread ---------------------------------------------------------------------------------------------------------

    def installed(self) -> Dict[str, Any]:
        """1.8.x: is VS Code installed here (its `code` command found; it never has to be open), and which version. Files only, no program started."""
        folders = launchenv.tool_folders(self.root)
        code = ahp.find_code(folders=folders)  # O1: a folder a person gave counts too
        how = "" if not code else "standard" if code in ahp.standard_places() else "folder" if str(Path(code).parent) in folders else "path"
        return {"found": bool(code), "version": ahp.code_version(code) if code else "", "off": ahp.switched_off(), "path": code or "", "how": how}

    def own_host(self) -> Any:
        """1.8.x: the board's own agent host, made once (`core.agenthost`); it gets the tool folders and the CA bundle of Local when it starts.
        1.10: on the CLI way (`cliway.way`), Copilot CLI behind its bridge instead. When the person changed the way, the old one stops and the new one is made."""
        now = cliway.way(self.root)
        old = None
        with self.lock:
            if self.own is not None and self.own_way != now["way"]:
                old, self.own = self.own, None
        if old is not None:
            old.stop()
            self._carry(now["way"])
        with self.lock:
            self.own_way = now["way"]
            if self.own is None and now["way"] == "cli":
                self.own = cliway.host_for(self.root, cliway.copilot(self.root)["path"])
            if self.own is None:
                self.own = agenthost.Host(self.root, extra=lambda: {**launchenv.extra(self.root), agenthost.BOARD_VAR: agenthost.board_mark(self.root)}, identities=lambda: conn_core.host_identities(self.root),
                                          path=shortcmd.fresh_path)  # H5b: and the identities chosen; H6: and the PATH of a new terminal
            return self.own

    def _carry(self, to: str) -> None:
        """1.10: the way changed: the chats of the open tasks go along to the other way's home (`cliway.carry`), so each task goes on in its chat. Never in the way of the switch."""
        try:
            chats = [(str((entry.get("chat") or {}).get("session") or ""), str(entry.get("session_id") or "")) for entry in self._entries()]
            self.carried = cliway.carry(self.root, to, [pair for pair in chats if pair[0] or pair[1]])
        except Exception:  # noqa: BLE001 - a chat that did not come along is unbound, and the person sees it
            self.carried = []

    def host_stale(self) -> bool:
        """H5: the board's own agent host runs with older Local settings (tool folders, CA bundle, proxy) than `launchenv.extra` gives now.
        1.10: or the person picked the other way (`cliway`): the sweep switches once no chat works, as for Local's settings."""
        with self.lock:
            own, made_for = self.own, self.own_way
        if own is not None and self.way_changed(made_for):
            return True
        if own is None or not own.stale(self.stale_memo.get):  # 1.9.x: the mark of Local's settings is worked out again only when a file it comes from moved (`hostmemo`)
            return False
        now = time.monotonic()
        seen = self.stale_checked
        if seen is not None and 0 <= now - seen[0] < STALE_RECHECK:  # 1.9.6 (D11): the check below reads the files of Local's settings: once a minute is enough
            return seen[1]
        answer = own.stale()  # a yes is checked against the files as they are: a host that just started with settings the kept mark does not know yet is not stale
        self.stale_checked = (now, answer)
        return answer

    def host_moved(self) -> None:
        """The person just changed what the host is started with: the next `host_stale` reads the files, whatever was kept a moment ago."""
        with self.lock:
            self.stale_checked = None

    def stop_host(self) -> bool:
        """The board stops on purpose: its agent host stops too (the next start takes a few seconds; only a VS Code update makes it download again). False when there was none."""
        with self.lock:
            own = self.own
        if own is None or own.status().get("state") not in ("starting", "preparing", "ready"):
            return False
        own.stop()
        return True

    def host_outdate(self) -> None:
        """H6: the short command was just put on PATH: the running host does not have it until it starts again (the board restarts it once no chat works)."""
        with self.lock:
            own = self.own
            self.stale_checked = None
        if own is not None:
            own.outdate()

    def way_changed(self, made_for: str) -> bool:
        """1.10: the way picked now is not the one the running host was made for."""
        try:
            return bool(made_for) and cliway.way(self.root)["way"] != made_for
        except Exception:  # noqa: BLE001 - a choice that cannot be read changes nothing
            return False

    def restart_host(self) -> Dict[str, Any]:
        """H5: stop the board's own agent host and start it again with the Local settings of now. The connection drops and the link opens it again (and hands gh's token).
        A chat with a running turn stops: the caller asks only when none runs. 1.10: when the person picked the other way, the old one stops and the link opens the new one (`own_host`)."""
        with self.lock:
            own = self.own
            self.stale_checked = None
            switch = own is not None and self.way_changed(self.own_way)
        if switch:
            own.stop()
            return {"state": "switched"}
        return own.restart() if own is not None else {"state": "stopped"}

    def host_state(self) -> Dict[str, Any]:
        """1.8.x: where the board's own agent host is (`agenthost.Host.status`: state, download, version), for the Enter page. `stopped` before the first open."""
        with self.lock:
            own = self.own
        return own.status() if own is not None else {"state": "off" if not self.enabled or ahp.switched_off() else "stopped"}

    def _open(self) -> ahp.Connection:
        """1.8.x: start (or adopt) the board's own agent host, connect over its TCP port, and hand it gh's token. No VS Code window is needed."""
        if cliway.way(self.root)["way"] != "cli" and ahp.switched_off():  # the host way switched off: no host is made
            raise ahp.NotReady("off")
        host = self.own_host()
        if isinstance(host, cliway.CliHost):  # 1.10: Copilot CLI signs in itself: no token of gh is read or handed
            host.start()
            host.wait_ready(OPEN_WAIT)
            link = host.connect()
            self._declare_trust(link)
            with self.lock:
                self.signin = {"state": "cli", "login": "", "at": time.monotonic()}
            return link
        if ahp.switched_off():
            raise ahp.NotReady("off")
        host.start()
        try:
            endpoint = host.wait_ready(OPEN_WAIT)
        except ahp.NotReady as error:
            raise ahp.NotReady("starting" if error.why == "cli-slow" else error.why, str(error)) from None
        link = ahp.connect(endpoint)
        self._declare_trust(link)
        self._hand_token(link)
        return link

    def _declare_trust(self, link: Any) -> None:
        """(1.8.x) Every time the board connects to its own host: declare the workspace trusted (`ahp.declare_trust`), or the host of VS Code 1.148 runs no hook of the repository and
        the gate judges nothing. What happened is kept (`trust_state`) and a host that does not hold it is written to the board's log; `harness doctor` shows the consequence
        (hooks that answer with nothing)."""
        state = "declared"
        try:
            if not ahp.declare_trust(link, self.root):
                state = "refused"
        except ahp.ConnectionClosed:
            raise
        except ahp.AhpError:
            state = "refused"
        with self.lock:
            was, self.trust = self.trust, state
        agenthost.write_trust(self.root, state)
        if state != "declared" and was != state:
            print(messages.text("host.trust_refused"), flush=True)
        try:  # (1.9.8) the extension's load answer, stored before the first chat: a fresh host otherwise waits for a question nobody sees (`ahp.declare_extension`)
            allowed = ahp.declare_extension(link)
        except ahp.ConnectionClosed:
            raise
        except ahp.AhpError:
            allowed = False
        if not allowed and not self.extension_told:
            self.extension_told = True
            print(messages.text("host.extension_not_allowed"), flush=True)

    def trust_state(self) -> str:
        """(1.8.x) "" before the first connection, `declared`, or `refused` (the host does not hold the workspace as trusted)."""
        with self.lock:
            return self.trust

    def _hand_token(self, link: Any) -> None:
        """Sign the host in with gh's token (`core.ghauth`). The token is read here, handed over the connection and dropped; what happened is kept for the Enter page."""
        extra = launchenv.extra(self.root)
        gh = ghauth.find_gh(ghauth.folders_of(self.root))
        state = "handed"
        if not gh:
            state = "no-gh"
        else:
            try:
                link.authenticate(ghauth.token(gh, extra))
            except ghauth.GhError as error:
                state = error.why
            except ahp.ConnectionClosed:
                raise
            except ahp.AhpError:
                state = "refused"
        with self.lock:
            self.signin = {"state": state, "login": self.signin.get("login", ""), "at": time.monotonic()}
            if state == "handed":
                self.models_quick_until = time.monotonic() + QUICK_FOR

    def signin_state(self) -> Dict[str, Any]:
        """1.8.x: the last hand-over of gh's token (`state`), and seconds since (`ago`)."""
        with self.lock:
            out = dict(self.signin)
        out["ago"] = round(time.monotonic() - out.pop("at"), 1) if out.get("at") else None
        return out

    def begin_login(self) -> Dict[str, Any]:
        """1.8.x: start gh's web sign-in for the Enter page (one at a time). `{state: no-gh}` when there is no gh."""
        with self.lock:
            running = self.gh_login is not None and self.gh_login.status()["state"] in ("starting", "waiting")
            if running:
                return self.gh_login.status()  # type: ignore[union-attr]
        gh = ghauth.find_gh(ghauth.folders_of(self.root))
        if not gh:
            return {"state": "no-gh", "download": ghauth.DOWNLOAD_PAGE}
        login = ghauth.Login(gh, launchenv.extra(self.root)).start()
        with self.lock:
            self.gh_login, self.gh_login_handed = login, False
        self.wake.set()
        return login.status()

    def sign_out(self) -> Dict[str, Any]:
        """The person signed out (1.8.34): gh signs out of github.com (`ghauth.logout`), and the agent host, which holds the token in its memory, is marked outdated: the board starts it again once no chat
        works (`host_outdate`), and the new host finds gh not signed in. A turn that runs now is not stopped. `{done, login}`; `ghauth.GhError` when gh is missing or refuses."""
        gh = ghauth.find_gh(ghauth.folders_of(self.root))
        if not gh:
            raise ghauth.GhError("no-gh", "gh is not installed")
        found = ghauth.logout(gh, launchenv.extra(self.root))
        with self.lock:
            self.signin = {"state": "signed-out", "login": "", "at": time.monotonic()}
        self.host_outdate()
        return found

    def login_state(self) -> Dict[str, Any]:
        with self.lock:
            login = self.gh_login
        return login.status() if login is not None else {"state": "none"}

    def cancel_login(self) -> None:
        with self.lock:
            login = self.gh_login
        if login is not None:
            login.cancel()

    def sign_in_again(self) -> None:
        """Hand gh's token to the host again (after gh signed in): done on the thread."""
        self.jobs.put("auth")
        self.wake.set()

    def _login_done(self, link: Any) -> None:
        """A sign-in the Enter page started has ended well: the host gets the new token now, not at the next start."""
        with self.lock:
            login = self.gh_login
            due = login is not None and not self.gh_login_handed and login.status()["state"] == "done"
            if due:
                self.gh_login_handed = True
        if due:
            self._hand_token(link)

    def _set(self, ready: bool, why: str) -> None:
        with self.lock:
            self.losses += 1 if self.ready and not ready else 0
            self.ready, self.why = ready, why
            if not ready and not self.down_at:
                self.down_at = time.monotonic()
            waited = time.monotonic() - self.down_at if ready and self.down_at else 0.0
            if ready:
                self.down_at = 0.0  # a later loss counts its wait from then, not from before this connection
        if waited > 0:
            try:
                from core import speednet
                speednet.record_vscode_start(self.root, waited)  # `harness speed`: seconds from the first failed try to connected (the agent host starting)
            except Exception:  # noqa: BLE001 - a helper must not disturb the link
                pass

    def _wait(self, seconds: float) -> None:
        """Wait `seconds` (the grown wait), or less when something wakes the thread (a job, a stop)."""
        if not self.stop_flag.is_set():
            self.wake.wait(seconds)
        self.wake.clear()

    def _run(self) -> None:
        while not self.stop_flag.is_set():
            self._jobs()  # no connection: a send that is waiting is refused
            try:
                link = self._opener()
            except ahp.NotReady as error:
                self._set(False, error.why)
                self._wait(NO_CLI_WAIT if error.why in ("no-cli", "off") else HOST_POLL if error.why == "starting" else self.backoff.next())
                continue
            except (ahp.AhpError, OSError, ValueError):
                self._set(False, "error")
                self._wait(self.backoff.next())
                continue
            self.backoff.reset()
            if hasattr(link, "start_reader"):
                link.start_reader()  # 1.8.7: one thread reads; the lanes call at once, and nobody waits in place for another's answer
                link.default_timeout = pace.scaled(BACKGROUND_TIMEOUT)
            try:
                self._serve(link)
            except (ahp.AhpError, OSError, ValueError):
                pass
            finally:
                link.close()
                kept = self.keep_shown()
                with self.lock:
                    if kept:  # a connection that went away before it was ready keeps what an earlier one left
                        self.shown, self.lost_at = kept, time.monotonic()
                    self.slow = 0
                    self.losses += 1 if self.ready else 0
                    self.ready, self.why = False, "lost"
                    self.chats.clear()
                    self.marks = {res: dict(held["state"]) for res, held in self.sess.items() if isinstance(held.get("state"), dict) and (held["state"].get("ready_at") or held["state"].get("creating_at"))}
                    self.sess.clear()
                    self.sessions.clear()
                    self.bound.clear()
                    self.unbound.clear()
                    self.sdk.clear()
                    self.models = []
                    self.models_off = []
                    self.models_read = False  # 1.9.7 (C4): the empty list is "not read yet", not "the host lists none": the first read after the next connection is made whoever looks, and the Enter line waits for it
                    self.scanned.clear()
                    self.read_at.clear()
                    self.listed_at = 0.0
                    self.expect.clear()
            self._wait(self.backoff.next())

    def _jobs(self, link: Optional[ahp.Connection] = None) -> None:
        while True:
            try:
                job = self.jobs.get_nowait()
            except queue.Empty:
                return
            if job == "auth":
                if link is not None:
                    self._hand_token(link)
                continue  # no connection: the next open hands the token anyway
            if isinstance(job, Job):
                if link is None or job.cancelled:
                    made = (job.plan or {}).get("made") if job.kind == "create" else None
                    if isinstance(made, dict) and link is None:
                        self._stage(made, "lost")  # 1.8.7: the connection went before the chat was asked for: made when it comes back
                    job.error = Refused("not-ready")
                    job.done.set()
                else:
                    self._do(link, job)

    def _models_every(self, now: float) -> float:
        """Seconds between two reads of the models: quick after a token was handed, MODELS_EVERY while a reader asked lately, else MODELS_IDLE."""
        if now < self.models_quick_until:
            return MODELS_QUICK
        return MODELS_EVERY if now - self.models_wanted_at < MODELS_WANTED_FOR else MODELS_IDLE

    def _models(self, link: ahp.Connection) -> bool:
        """The models of the host, read from its root state once and then with every new list. One read, then we let go of the channel."""
        if self.models_read and self.looking is not None and not self.looking():
            return False  # 1.9.x: no page looks: not read now, and not counted as read, so the first turn after a page looks reads it
        meter.add("bg.models")
        try:
            root_state = link.subscribe("ahp-root:/")
            found, limits, off = ahp.models_of(root_state), ahp.limits_of(root_state), ahp.models_off(root_state)
            link.unsubscribe("ahp-root:/")
        except ahp.ConnectionClosed:
            raise
        except ahp.AhpError:
            return True
        with self.lock:
            self.models, self.limits, self.models_off = found, limits, off
            self.models_read = True
        modellist.save(self.root, found)  # 1.9.6 (step 6): a hook with no link to the host reads the list from this file to work out the pick of a worker call
        return True

    def _list(self, link: ahp.Connection) -> None:
        asked = time.monotonic()
        items = link.sessions()
        mine = {item["resource"]: item for item in items if ahp.is_ours(item) and ahp.session_in(item, str(self.root)) and item.get("resource")}
        with self.lock:
            if asked < self.list_asked:
                return  # 1.8.7: the two lanes may list at once; a list asked for earlier than the one in place is older, and is not put back over it
            self.list_asked = asked
            self.everywhere = {str(item["resource"]): {key: item.get(key) for key in ("title", "status")} for item in items if item.get("resource")}
            tails = {resource.rsplit("/", 1)[-1] for resource in mine}
            for resource, wait in list(self.expect.items()):
                if resource.rsplit("/", 1)[-1] in tails or time.monotonic() > wait["until"]:
                    del self.expect[resource]  # the host lists it now (or it never will): the real entry stands
                else:
                    mine.setdefault(resource, dict(wait["stub"]))  # not listed yet: the chat is tracked from what we know, not lost until the next full list
            self.sessions = mine
            self.listed_at = time.monotonic()
            self.dirty = True

    def _serve(self, link: ahp.Connection) -> None:
        self._load_scanned()
        self._load_let_go()
        self._load_host_born()
        self._list(link)
        self._models(link)
        self._set(True, "ok")
        lanes = getattr(link, "reading", lambda: False)()
        ended = threading.Event()
        person = threading.Thread(target=self._person, args=(link, ended), name="board-person", daemon=True) if lanes else None
        quick = threading.Thread(target=self._quick, args=(link, ended), name="board-quick", daemon=True) if lanes else None
        if quick is not None:
            quick.start()
        if person is not None:
            person.start()
            self._resume_made(link)
        try:
            self._background(link, lanes, ended)
        finally:
            ended.set()
            for thread in (quick, person):
                if thread is not None:
                    thread.join(5)

    def _quick(self, link: ahp.Connection, ended: threading.Event) -> None:
        """1.9.x, the quick lane: the host's notices go into the cache, and the guard looks at the chats (answers the extension's load question, refuses a call nobody judged, stops a turn that
        is not judged). Nothing here waits for an answer of the host: a dispatch is sent and not waited for. On the work PC the one background thread did this between its reads of the host,
        and a read of an old chat made the host resume that session (11-15 s each, about 20 after a board start): the load question waited 6 minutes, a call nobody judged 20-30 s.
        A failure here ends the connection (`ended`), as a failure of the background thread did: the link opens a new one."""
        forgot = time.monotonic()
        try:
            while not ended.is_set() and not self.stop_flag.is_set():
                note = link.next_notice(FAST_WAIT)
                came = note is not None
                while note is not None:
                    self._notice(note)
                    note = link.next_notice(0.0)
                if came:
                    self._refuse_alone(link)
                self._guard(link)
                if time.monotonic() - forgot > RECENT_FOR / 4:
                    forgot = time.monotonic()
                    self._forget_recent()
        except Exception:  # noqa: BLE001 - the connection closed, or a fault: the link is made again
            pass
        finally:
            ended.set()
            self.slow_kick.set()

    @staticmethod
    def lane_of(task: str) -> int:
        """1.8.7: the lane a task's jobs go to: always the same one, so two messages to one chat go in the order they were sent."""
        return sum(task.encode("utf-8")) % PERSON_LANES

    def _person(self, link: ahp.Connection, ended: threading.Event) -> None:
        """1.8.7, the person's lane: what a page asked for (send, steer, stop, answer, allow...) is done here, never behind the background reads. The jobs of one task go to
        one of PERSON_LANES threads, in order; a job that waits on one task does not hold up the others. A chat to make goes to a thread of its own: VS Code may take minutes, with no limit."""
        queues: List["queue.Queue[Any]"] = [queue.Queue() for _ in range(PERSON_LANES)]
        lanes = [threading.Thread(target=self._lane, args=(link, ended, waiting), name=f"board-person-{n}", daemon=True) for n, waiting in enumerate(queues)]
        for lane in lanes:
            lane.start()
        try:
            while not ended.is_set() and not self.stop_flag.is_set() and not getattr(link, "closed", False):
                try:
                    job = self.jobs.get(timeout=PERSON_POLL)
                except queue.Empty:
                    continue
                if isinstance(job, Job) and job.kind in ("create", "super", "help"):
                    threading.Thread(target=self._do_alone, args=(link, job), name="board-create", daemon=True).start()
                elif isinstance(job, Job):
                    queues[self.lane_of(job.task)].put(job)
                elif job == "auth":
                    self._hand_token(link)
        finally:
            ended.set()
            for lane in lanes:
                lane.join(5)
            for waiting in queues:  # what no lane took: refused, as a job is when the connection goes
                while True:
                    try:
                        job = waiting.get_nowait()
                    except queue.Empty:
                        break
                    job.error = Refused("not-ready")
                    job.done.set()

    def _lane(self, link: ahp.Connection, ended: threading.Event, waiting: "queue.Queue[Any]") -> None:
        while not ended.is_set() and not self.stop_flag.is_set() and not getattr(link, "closed", False):
            try:
                job = waiting.get(timeout=PERSON_POLL)
            except queue.Empty:
                continue
            if job.cancelled:
                job.error = Refused("not-ready")
                job.done.set()
                continue
            try:
                self._do(Guarded(link, job), job)  # type: ignore[arg-type]
            except ahp.ConnectionClosed:
                return  # the job says so; the link opens a new connection
            except Exception as error:  # noqa: BLE001 - one job that fails (a refused answer) never stops the lane: the page gets the error, the next job goes on
                if job.error is None:
                    job.error = error
                job.done.set()

    def _do_alone(self, link: ahp.Connection, job: Job) -> None:
        """A job on a thread of its own (a chat to make): a connection that closes ends it quietly; the job and the board's "being created" say so."""
        try:
            self._do(link, job)
        except ahp.ConnectionClosed:
            pass
        except Exception as error:  # noqa: BLE001 - see `_person`
            made = (job.plan or {}).get("made")
            if isinstance(made, dict) and made.get("stage") == "asking":
                self._stage(made, "refused", "other")  # never left "being made" with nobody making it
            if job.error is None:
                job.error = error
            job.done.set()

    def _resume_made(self, link: ahp.Connection) -> None:
        """1.8.7: a chat that was being made when the connection went is picked up again: VS Code may have made it meanwhile, so the board looks and sends the first message if it has none."""
        with self.lock:
            lost = [made for made in self.created if made.get("stage") == "lost"]
            for made in lost:
                made.update(stage="asking", stage_at=utc_now(), stage_clock=time.monotonic())  # taken: a second look does not start it twice
        for made in lost:
            plan = self._made_plan(made, bool(made.get("asked")))  # never asked: made now, as new
            job = Job("create", "", made["text"], made["model"], plan)
            threading.Thread(target=self._do_alone, args=(link, job), name="board-create", daemon=True).start()

    def _background(self, link: ahp.Connection, lanes: bool, ended: Optional[threading.Event] = None) -> None:
        """The slow lane: what waits for the host (the list, the models, reading and subscribing chats, autorun, the relays). With a reader (`lanes`) the notices and the guard are the
        quick lane's (`_quick`); without one (some tests) this thread does all, as before 1.9.x."""
        last = 0.0
        read_models = time.monotonic()
        while not self.stop_flag.is_set():
            if lanes:
                if (ended is not None and ended.is_set()) or getattr(link, "closed", False):
                    raise ahp.ConnectionClosed("the quick lane ended")
                self.slow_kick.wait(self.turn)
                self.slow_kick.clear()
            else:
                note = link.next_notice(self.turn)
                while note is not None:
                    self._notice(note)
                    note = link.next_notice(0.0)
            if not lanes:
                self._jobs(link)  # a connection with no reader (some tests): one thread does it all, as before
            now = time.monotonic()
            if now - self.listed_at >= (EXPECT_EVERY if self.expect else RELIST_EVERY):
                self._calm(lambda: self._list(link))
                if self._models(link) is not False:
                    read_models = now
            elif now - read_models >= self._models_every(now):
                if self._models(link) is not False:
                    read_models = now
            self._login_done(link)
            if self.dirty or now - last >= TASKS_EVERY:
                last = now
                self.dirty = False
                with meter.timed("bg.link_look"):
                    self._look(link)
                self._refuse_alone(link)
                self._autorun(link)
            self._starts(link)  # its own pace (RELAY_EVERY): a Start order does not wait for the next look at the tasks
            self._unpark(link)
            self._follow(link)
            if not lanes:
                self._guard(link)

    def start_order(self, task: str, model: Dict[str, Any], leave: str = "") -> None:
        """1.8, step 9: the board switched autorun on. The thread does the Start order (`/compact` when the chat has history, `/harness-autorun` with `model`) on the bound chat as it is, and nothing else
        sends to that chat until the order has reached its last stage (the relay waits). The chat is not set to Allow all (hook extension): its sends are checked by `_do` like any other.
        `leave` (1.9.6): the chat the task is moved from: the order does nothing until the task is bound to another chat (the new one), and is dropped when that chat could not be made."""
        with self.lock:
            self.starts[task] = dict(autorun_start.new_order(model, datetime.datetime.now(datetime.timezone.utc)), **({"leave": leave} if leave else {}))
        self.backoff.reset()
        self.wake.set()

    def cancel_start(self, task: str) -> None:
        with self.lock:
            self.starts.pop(task, None)

    def starting(self, task: str) -> bool:
        """Is the Start order of this task before its last stage (the relay and the pit stop keep away)?"""
        with self.lock:
            return (self.starts.get(task) or {}).get("stage") in autorun_start.BEFORE_VERIFY

    # --- (hook extension) the guard: the chats of the board do not run on Allow all, so the extension that judges their calls must be there ----------

    @staticmethod
    def _tail(resource: str) -> str:
        """The Copilot session id of an AHP session address: `ahp-session:/<uuid>` -> `<uuid>` (what the hook service sees as `session_id`)."""
        return str(resource).rsplit("/", 1)[-1]

    def knows_session(self, session_id: str) -> bool:
        """The hook service's `board_session`: is this Copilot session one the board made or follows (a bound task's chat, a chat being made, the super agent's)? A chat a person opened in VS Code is not.
        The hook names a chat by its Copilot session id, which is not the chat's address (`ahp-session:/<id>`): it is matched against the ids the board read from each chat's turns. The service
        asks this only for a call that does not carry the mark of the board's host (`agenthost.BOARD_VAR`)."""
        if not isinstance(session_id, str) or not session_id:
            return False
        with self.lock:
            pairs = [(binding.get("session"), binding.get("chat")) for binding in self.bound.values()] + [(item.get("session"), item.get("chat")) for item in self.created]
            pairs += [(resource, None) for resource in self.expect]
            for held in (self.super_chat, self.super_spare):
                if held:
                    pairs.append((held.get("session"), held.get("chat")))
            if self.help_chat:
                pairs.append((self.help_chat.get("session"), self.help_chat.get("chat")))
            return any(isinstance(resource, str) and session_id in self._ids_of(resource, chat) for resource, chat in pairs)

    def _sdk_of(self, session: str, chat: Any) -> Set[str]:
        """(under the lock) The Copilot session ids read from the chat's turns (`ahp.sdk_ids`: its first model call gives one), from the chat held here and from the scan of the host's chats."""
        ids = set(self.sdk.get(session) or ())
        held = self.chats.get(chat) if isinstance(chat, str) and chat else None
        if held and isinstance(held.get("state"), dict):
            ids |= ahp.sdk_ids(held["state"])
        return ids

    def sdk_ids(self, task: str) -> List[str]:
        """(1.9) The Copilot session ids of the chat `task` is bound to, as the host's turns gave them (the first model call of a chat gives its id). Empty: no chat, or no call yet.
        The task's own `sessions` learn a chat only when a hook of the harness runs in it, so a chat the board opened (go on in a new chat) is not there until then."""
        with self.lock:
            binding = self.bound.get(task) if self.ready else None
            return sorted(self._sdk_of(binding["session"], binding.get("chat"))) if binding and binding.get("session") else []

    def _ids_of(self, session: str, chat: Any) -> Set[str]:
        """(under the lock) The ids a hook may name this chat by: its Copilot session ids, and the tail of its address (the same id on a host that does not tell them apart)."""
        return {self._tail(session)} | self._sdk_of(session, chat)

    def _presence(self, session: str, chat: Any) -> Dict[str, Any]:
        """The extension's presence for one chat (`hookserve.present` of each id it may have; connected wins, then gone). `{"state": "unknown"}` while the board knows no Copilot session id of
        the chat yet (before its first model call nothing can run, and the id comes with that call) and no id answers. Not under the lock (`_presence_locked` is)."""
        with self.lock:
            ids, known = self._ids_of(session, chat), bool(self._sdk_of(session, chat))
        return self._pick_presence(ids, known)

    def _presence_locked(self, session: str, chat: Any) -> Dict[str, Any]:
        return self._pick_presence(self._ids_of(session, chat), bool(self._sdk_of(session, chat)))

    def _pick_presence(self, ids: Set[str], known: bool) -> Dict[str, Any]:
        best: Dict[str, Any] = {"state": "never"}
        rank = {"connected": 2, "gone": 1}
        for ident in sorted(ids):
            found = self.presence_of(ident) if self.presence_of is not None else {"state": "never"}
            if isinstance(found, dict) and rank.get(str(found.get("state")), 0) > rank.get(str(best.get("state")), 0):
                best = found
        if best.get("state") == "never" and not known:
            return {"state": "unknown"}
        return best

    def presence_changed(self, session_id: Any = None, record: Any = None) -> None:
        """The hook service's `on_presence`: an extension connected or went away, so `_guard` looks at once (at its next turn of the loop, at most `turn` seconds). Never raises."""
        self.guard_poke = True
        self.wake.set()

    def _chat_id_of(self, key: str) -> str:
        """(under the lock) the chat the task (or SUPER_KEY, or a task being made) is bound to now, or ''."""
        if key == SUPER_KEY:
            return str((self.super_chat or {}).get("chat") or "")
        if key == HELP_KEY:
            return str((self.help_chat or {}).get("chat") or "")
        binding = self.bound.get(key)
        if binding:
            return str(binding.get("chat") or "")
        return next((str(made.get("chat") or "") for made in self.created if made.get("name") == key and made.get("chat")), "")

    def _guard_live(self, key: str) -> Optional[Dict[str, Any]]:
        """1.9.3: (under the lock) the guard record of the key if it is still true, else None (and it is dropped). What the board said of a refusal or a stop holds until the chat moves on: whoever sent it
        (the person in VS Code, the agent going on, a send path that does not clear), a turn that started after the record's `at`, or another chat bound to the task, ends it. The one place every reader goes
        through (the row and the page by `chat_of`, `_guard_mark` for the pulse, `guard_of` for the Super cards and the new-task rows). Nothing newer: the record stays, the person must see why the turn stopped."""
        guard = self.guards.get(key)
        if not guard:
            return None
        chat = self._chat_id_of(key)
        moved = bool(chat) and "chat" in guard and guard["chat"] != chat  # another chat than the one the mark was made for (a new chat, or one bound some other way)
        state = (self.chats.get(chat) or {}).get("state") if chat and not moved else None
        if isinstance(state, dict):
            at = _stamp(guard.get("at"))
            turns = [turn for turn in [(state.get("turns") or [None])[-1], state.get("activeTurn")] if isinstance(turn, dict)]
            moved = at is not None and any((_stamp(turn.get("startedAt")) or 0.0) > at for turn in turns)
        if moved:
            del self.guards[key]
            self.refused_send.pop(key, None)  # the message that was refused for it must not go later by a stale Turn on and send or Check again
            self.dirty = True
            return None
        return guard

    def _guard_record(self, key: str, state: str, why: str, call: str = "", **more: Any) -> None:
        with self.lock:
            self.guards[key] = {"state": state, "why": why, "at": utc_now(), "call": call, "chat": self._chat_id_of(key), **more}
            self.dirty = True

    def _guard_clear(self, key: str) -> None:
        """A send went out: what the board said about the last refusal or stop of this chat is no longer true (a turn the board did not send ends it in `_guard_live`)."""
        with self.lock:
            if self.guards.pop(key, None) is not None:
                self.dirty = True

    def _unguarded(self, link: Any, key: str) -> Optional[str]:
        """The reason the board must not send to its chats now (`judgeguard.preflight`), or None. No guard (`presence_of` not given, as in most tests): None. The host's root state is read each time (one subscribe).
        A root state that cannot be read is `off`: unknown never passes. The reason is kept for `key` (the task, or SUPER_KEY)."""
        if self.presence_of is None:
            if not self.guarding:
                return None
            self._guard_record(key, "off", "noservice")  # the board serves, and its judging service does not run: nothing could allow a call, and nothing would see a call nobody judged
            return "noservice"
        state = self._root_state(link)
        if state is None:  # the host's settings could not be read: not the same as "switched off" (work PC 2026-11-30: a send was refused as off while the extension was loaded)
            why = judgeguard.extension_problem(self.root) or ("" if self._judged_here(key) else "unread")
            if why:
                self._guard_record(key, "off", why)
            return why or None
        why = judgeguard.preflight(state, self.root)
        if why == "off" and self._extensions_on(link):  # 1.9.2 (F2): a fresh host has extensions off; the board turns them on before the first send, as the button of the row would have
            why = None
        if why:
            self._guard_record(key, "off", why)
        return why

    def _extensions_on(self, link: Any) -> bool:
        """1.9.2 (F2): ask the host to load extensions (`canvasesEnabled`) and look again, the way `_guard_turn_on` does for the person's press. True: the host now says they are on and the files are as accepted. Tried
        once in AUTO_ON_EVERY seconds: a host that keeps it off (a policy it did not say) is not asked at every send, and then the row says it with its one button."""
        with self.lock:
            now = time.monotonic()
            if now - self.auto_on_at < AUTO_ON_EVERY:
                return False
            self.auto_on_at = now
        try:
            link.dispatch(ahp.ROOT_CHANNEL, {"type": "root/configChanged", "config": {"canvasesEnabled": True}})
            for _ in range(4):  # the host takes the setting a moment after it is told
                time.sleep(pace.scaled(0.5))
                state = self._root_state(link, 1)
                if state is not None and judgeguard.preflight(state, self.root) is None:
                    return True
        except ahp.ConnectionClosed:
            raise
        except Exception:  # noqa: BLE001 - the board's own try failed: the refusal and its button stand as before
            pass
        return False

    def _root_state(self, link: Any, tries: int = 2) -> Optional[Dict[str, Any]]:
        """The host's root state, or None when it could not be read (`tries` reads, half a second apart). A closed connection is not a failed read: it is raised."""
        for attempt in range(tries):
            try:
                state = link.subscribe(ahp.ROOT_CHANNEL)
                link.unsubscribe(ahp.ROOT_CHANNEL)
                if isinstance(state, dict):
                    return state
            except ahp.ConnectionClosed:
                raise
            except ahp.AhpError:
                pass
            if attempt + 1 < tries:
                time.sleep(pace.scaled(0.5))
        return None

    def _judged_here(self, key: str) -> bool:
        """The harness extension of the chat of `key` (a bound task, or the super agent) is connected now: its calls are judged whatever the host's settings say."""
        with self.lock:
            binding = dict(self.super_chat) if key == SUPER_KEY and self.super_chat else dict(self.help_chat) if key == HELP_KEY and self.help_chat else dict(self.bound.get(key) or {})
        if not binding.get("session"):
            return False
        try:
            return self._presence(str(binding["session"]), binding.get("chat")).get("state") == "connected"
        except Exception:  # noqa: BLE001 - not known: not judged
            return False

    def guard_on(self, task: str, turn_on: bool = True) -> Dict[str, Any]:
        """The button "Turn on and send" (`turn_on`) or "Check again" (not): ask the host to load extensions (`canvasesEnabled`; not for "Check again"), then check again. Done on the thread. Raises Refused (`unguarded` when it is
        still not safe to send: the host kept the setting off, or a file of the extension is missing; `off`, `not-ready`, `timeout`). The caller then sends what was kept (`take_refused`, `remake`)."""
        why = self.create_blocked()
        if why:
            raise Refused(why)
        if self.presence_of is None and self.guarding:
            self._guard_record(task, "off", "noservice")
            raise Refused("unguarded")
        job = Job("guard-on", task, plan={"set": bool(turn_on)})
        self.jobs.put(job)
        self.wake.set()
        if not job.done.wait(pace.scaled(JOB_WAIT)):
            job.cancelled = True
            raise Refused("timeout")
        if job.error is not None:
            raise _reraise(job.error)
        return job.result

    def _guard_turn_on(self, link: Any, job: Job) -> None:
        turn_on = bool((job.plan or {}).get("set", True))
        if turn_on:
            link.dispatch(ahp.ROOT_CHANNEL, {"type": "root/configChanged", "config": {"canvasesEnabled": True}})
        why: Optional[str] = "off"
        for _ in range(4 if turn_on else 1):  # the host takes the setting a moment after it is told
            if job.cancelled:
                raise Refused("timeout")
            state = self._root_state(link)
            if state is None:
                why = judgeguard.extension_problem(self.root) or ("" if self._judged_here(job.task) else "unread")
                break
            why = judgeguard.preflight(state, self.root)
            if why != "off":
                break
            time.sleep(pace.scaled(0.5))
        if why == "off" and turn_on:
            why = "policy"  # told, and it stays off: something keeps it so
        if why:
            self._guard_record(job.task, "off", why)
            raise Refused("unguarded")
        self._guard_clear(job.task)
        job.result = {"guard": "on"}

    def remake(self, name: str) -> bool:
        """A new task whose chat the guard refused (`refused`, error `unguarded` or the guard's code: off, policy, missing, changed) is made again from what the board kept of it, once the guard says yes.
        False: no such row."""
        with self.lock:
            found = [made for made in self.created if made.get("name") == name and made.get("stage") == "refused" and made.get("error") in ("unguarded", "nostart") + judgeguard.REASONS]
            if not found:
                return False
            made = found[-1]
            if made.get("error") == "nostart":  # ext-startup: its chat's session runs on without the extension (Copilot gave up on it): a new session, so Copilot starts the extension again
                made.update(session="ahp-session:/" + str(uuid.uuid4()), chat="", asked=False)
            made.update(stage="asking", stage_at=utc_now(), stage_clock=time.monotonic(), error="")
        job = Job("create", "", made["text"], made["model"], self._made_plan(made, False), self.refused_files.pop(str(name), None))
        self.jobs.put(job)
        self.wake.set()
        return True

    @staticmethod
    def _made_plan(made: Dict[str, Any], again: bool) -> Dict[str, Any]:
        return {"name": made["name"], "kind": made["kind"], "source": made["source"], "lang": made["lang"], "permission": made["permission"], "model": made["model"],
                "approve": made.get("approve") or judgeguard.DEFAULT, "session": made["session"], "made": made, "again": again}

    def _marked(self, task: str, ids: Set[str], known: bool) -> str:
        """The marked session of a chat with these session ids, bound to `task` ("" : none yet), that runs unattended (`core.unattended`, on or ended); "" : an ordinary chat. `known`: the chat's Copilot session id has been read (`_sdk_of`);
        only until then does the session the task names stand for it: the task may name the marked session of an earlier chat."""
        if task and not known:
            ids = ids | {str((tasks.read(self.root, task) or {}).get("session_id") or "")}
        return next((sid for sid in sorted(ids) if sid and unattended.state(self.root, sid)), "")

    def _refuse_alone(self, link: ahp.Connection) -> None:
        """What a chat of an unattended session waits for is answered at once, the way the person's no goes: a held call or result is denied, a question skipped. A sign-in has no no: its turn is
        stopped. Nothing is sent for any other chat. A connection that closed goes up; any other failure leaves the item for the next look."""
        with self.lock:
            pairs = {(item["session"], item["chat"], "") for item in self.created if item.get("session") and item.get("chat")}
            pairs |= {(binding["session"], binding["chat"], task) for task, binding in self.bound.items() if binding.get("session") and binding.get("chat")}
            found = []
            for session, chat, task in pairs:
                held = self.sess.get(session)
                items = [item for item in ((held["state"].get("inputNeeded") if held else None) or []) if isinstance(item, dict) and item.get("id")]
                items += self._sub_items({"session": session, "chat": chat})
                if items:
                    found.append((session, task, items, self._ids_of(session, chat), bool(self._sdk_of(session, chat))))
        for session, task, items, ids, known in found:
            try:
                marked = self._marked(task, ids, known)
                if not marked:
                    continue
                for item in items:
                    self._refuse_item(link, session, item, marked)
            except ahp.ConnectionClosed:
                raise
            except Exception:  # noqa: BLE001 - an item that is not whole, a host that says no: the deadline of the run still ends it
                pass

    def _refuse_item(self, link: ahp.Connection, session: str, item: Dict[str, Any], marked: str) -> None:
        chat, call = item.get("chat"), item.get("toolCall")
        if not chat:
            return
        if item.get("kind") == chatask.CONFIRM and isinstance(call, dict) and call.get("status") in (chatask.PENDING, chatask.RESULT):
            actions = [chatask.confirm_action(item, False, messages.text("unattended.refused", why=messages.text("unattended.why.approval")))]
        elif item.get("kind") == chatask.CHAT_INPUT:
            actions = chatask.skip_actions(item)
        elif item.get("kind") == chatask.AUTH:
            actions = [{"type": "chat/turnCancelled", "turnId": item["turnId"], "duration": 0}]
        else:
            return
        for action in actions:
            link.dispatch(chat, action)
        if item.get("kind") == chatask.CONFIRM and self._guard_once("alone:" + str(call.get("toolCallId"))):  # counted and listed as `acpbridge._permission` does; a question or a sign-in is not
            try:
                unattended.refused(self.root, marked, {"tool": str(call.get("toolName") or ""), "what": str(chatask.command_of(call) or call.get("confirmationTitle") or ""), "why": messages.text("unattended.why.approval")})
            except Exception:  # noqa: BLE001 - refused all the same
                pass
        with self.lock:  # gone at once, so it is answered once; the host pushes the same
            held = self.sess.get(session)
            if str(item["id"]).startswith(chatask.SUB):
                for running in self._running_calls((self.chats.get(chat) or {}).get("state") or {}):
                    if running.get("toolCallId") == (call or {}).get("toolCallId"):
                        running["status"] = "cancelled"
            elif held is not None:
                ahp.reduce_session(held["state"], {"type": "session/inputNeededRemoved", "id": item["id"]})
                self._stamp(held)
                held["answered_at"] = time.monotonic()
            self.dirty = True

    def _guard_once(self, key: str) -> bool:
        """True the first time `key` (a call or a turn) is dealt with; the memory is cut to GUARD_KEEP."""
        with self.lock:
            if key in self.guard_done:
                return False
            self.guard_done[key] = time.monotonic()
            while len(self.guard_done) > GUARD_KEEP:
                self.guard_done.pop(next(iter(self.guard_done)))
            return True

    def _guard(self, link: ahp.Connection) -> None:
        """(hook extension) Look at the chats the board follows (bound tasks, chats being made, their subagents' chats, the super agent's) at most every GUARD_EVERY seconds, or at once when the extension's presence
        changed: answer the extension's load question (allow always when offered), deny a call nobody judged, stop a turn that is not judged (`judgeguard.look` decides), put a chat that is on Allow all back to the default.
        Does nothing until the board gives `presence_of`. A failure here never stops the link."""
        if self.presence_of is None:
            return
        now = time.monotonic()
        if not self.guard_poke and now - self.guard_at < GUARD_EVERY:
            return
        self.guard_at, self.guard_poke = now, False
        plans: List[Tuple[str, str, str, Dict[str, Any], List[Tuple[str, Dict[str, Any]]], Any]] = []
        with self.lock:
            items = [(task, binding) for task, binding in self.bound.items() if binding.get("chat")]
            items += [(str(item.get("name") or item["session"]), {"session": item["session"], "chat": item["chat"]}) for item in self.created if item.get("chat") and item.get("session")]
            if self.super_chat:
                items.append((SUPER_KEY, dict(self.super_chat)))
            if self._help_wanted():
                items.append((HELP_KEY, dict(self.help_chat)))  # 1.9.8: judged like the super agent's chat, while it runs
            for key, binding in items:
                held = self.chats.get(binding["chat"])
                if not held or not isinstance(held.get("state"), dict):
                    continue
                state = copy.deepcopy(held["state"])
                subs = [(target["chat"], copy.deepcopy(self.chats[target["chat"]]["state"])) for target in self._sub_targets(binding) if (self.chats.get(target["chat"]) or {}).get("state")]
                approve = ahp.config_values(state).get("autoApprove") or ahp.config_values((self.sess.get(binding["session"]) or {}).get("state") or {}).get("autoApprove")
                plans.append((key, binding["session"], binding["chat"], state, subs, approve))
        wall = time.time()
        for key, session, chat, state, subs, approve in plans:
            try:
                presence = self._presence(session, chat)
                began = judgeguard.started_at(state)
                answered = self.consented.get(str((state.get("activeTurn") or {}).get("id") or ""))
                if answered is not None and (began is None or answered > began):
                    began = answered
                with self.lock:
                    back = (self.let_go_log.get(chat) or {}).get("back") or 0.0
                if back and (began is None or back > began):
                    began = back  # 1.9.2 (final): a chat the board let go and took back (the person answers a question that waited an hour): its extension ended with the let-go, which is no loss; the turn counts from the take back, when the host starts the extension again and Copilot gives it its 30 s (`judgeguard.look`: `lost` only for an exit after `began`)
                with self.lock:
                    prepared = (self.sess.get(session) or {}).get("state") or {}
                ready = prepared.get("ready_at") if isinstance(prepared.get("ready_at"), (int, float)) else 0.0
                creating = prepared.get("lifecycle") == "creating"
                since = prepared.get("creating_at") if isinstance(prepared.get("creating_at"), (int, float)) else 0.0
                if creating and since and wall - since > pace.scaled(CREATING_MAX):
                    creating, ready = False, since + pace.scaled(CREATING_MAX)  # never ready, as far as the board saw: ready from the limit on
                if ready and (began is None or ready > began):
                    began = ready  # 1.9.3: the host's session is prepared (`session/ready`): a new chat on a slow PC is prepared 35 to 45 s after its turn began, and no extension can start before; ARM_S counts from there
                todo = [(chat, act) for act in judgeguard.look(state, presence, wall, turn_started=began, approve=approve, asked=self.asked_of, preparing=creating, assisted=self._assisted())]
                for sub_chat, sub_state in subs:
                    todo = [(sub_chat, act) for act in judgeguard.look(sub_state, presence, wall, main=False, asked=self.asked_of)] + todo
                if not any(act["do"] == "cancel" for _chat, act in todo):
                    denied = next((act for _chat, act in todo if act["do"] == "deny" and _chat != chat), None)
                    active = state.get("activeTurn") if isinstance(state.get("activeTurn"), dict) else None
                    if denied and active and active.get("id"):  # a call waited in a subagent's chat: the turn of the task is the one to stop
                        todo.append((chat, {"do": "cancel", "why": "unjudged", "turn": str(active["id"]), "started": active.get("startedAt"), "command": denied["command"]}))
                for target, act in sorted(todo, key=lambda one: ("consent", "deny", "cancel", "reset").index(one[1]["do"])):
                    self._guard_act(link, key, target, act)
            except ahp.ConnectionClosed:
                raise
            except Exception:  # noqa: BLE001 - a helper: looked at again at the next turn of the loop
                pass

    def _assisted(self) -> bool:
        """(1.9.43) gate.json `assisted`, read at most every ASSISTED_EVERY seconds. A policy that cannot be read is off."""
        now = time.monotonic()
        held = getattr(self, "_assisted_cache", None)
        if held is not None and now - held[0] < ASSISTED_EVERY:
            return held[1]
        try:
            from core import config

            value = config.assisted(config.policy_or_empty(self.root, "gate"))
        except Exception:  # noqa: BLE001 - unknown is off
            value = False
        self._assisted_cache = (now, value)
        return value

    def _guard_act(self, link: ahp.Connection, key: str, chat: str, act: Dict[str, Any]) -> None:
        kind = act["do"]
        if kind in ("consent", "deny"):
            if self._guard_once(act["call"]):
                link.dispatch(chat, act["action"])
                if kind == "consent":
                    with self.lock:
                        self.consented[str(act["action"].get("turnId") or "")] = time.time()
                        while len(self.consented) > GUARD_KEEP:
                            self.consented.pop(next(iter(self.consented)))
            return
        if kind == "reset":
            if self._guard_once("reset|" + chat + "|" + str(act["value"]) + "|" + str(int(time.time() // RESET_EVERY))):  # at most once in RESET_EVERY seconds, whatever the host does with it: a second switch to Allow all is put back as soon
                action = {"type": "chat/configChanged", "config": {"autoApprove": act["value"]}}
                link.dispatch(chat, action)
                with self.lock:
                    held = self.chats.get(chat)
                    if held:
                        ahp.reduce_chat(held["state"], action)
                    self.dirty = True
                if judgeguard.ASSISTED not in (act["value"], act.get("was")):  # (1.9.43) a switch between the default and assisted follows the extension: not news for the person
                    self._guard_note(key, "chat-config", messages.text("guard.reset.approve"))
            return
        if kind == "cancel" and self._guard_once("turn|" + act["turn"]):
            link.dispatch(chat, {"type": "chat/turnCancelled", "turnId": act["turn"], "duration": elapsed_ms(act.get("started"))})
            why = str(act["why"])
            detail = str(act.get("reason") or "") or "never"
            if why == "unjudged":
                self._guard_record(key, why, "", call=str(act.get("command") or ""))
                line = messages.text("guard.stopped.unjudged", command=str(act.get("command") or "-"))
            elif why == "lost":
                self._guard_record(key, why, detail, gone=datetime.datetime.fromtimestamp(float(act.get("gone") or 0), datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
                line = messages.text("guard.stopped.lost", why=detail)
            else:
                self._guard_record(key, why, detail)
                line = messages.text("guard.stopped.nostart", seconds=int(judgeguard.ARM_S))
                with self.lock:
                    making = None if key in self.bound else next((made for made in self.created if made.get("name") == key and made.get("stage") != "refused"), None)
                if making is not None:  # ext-startup: the first turn of a new task: its row says why and offers Try again (a new chat, so a new session that starts the extension)
                    self._stage(making, "refused", "nostart")
            self._guard_note(key, "send", line, guard=why, turn=str(act["turn"]))  # 1.9.6 (review round 1): the stop is on the task too, so the autorun relay knows it after a board restart (`autorun_relay.gate_noted`)

    def _guard_note(self, key: str, action: str, line: str, **facts: Any) -> None:
        """One line on the task's record (the super agent chat has no task). A record that cannot be written is not the guard's trouble."""
        if key in (SUPER_KEY, HELP_KEY):
            return
        try:
            with task_ops.locked(self.root, key) as data:
                task_ops.note(data, action, line, **facts)
        except Exception:  # noqa: BLE001
            pass

    def _follow(self, link: ahp.Connection) -> None:
        """1.8.2: send `/<skill> <words>` to a chat the board made for a skill only a person starts, once its first turn (open the task) is over: the chat is bound to the task and idle.
        Sent once; a chat that never comes back idle within `chatnew.KEEP_PENDING` is let go, with a line on the task. A failure here never stops the link."""
        now = time.monotonic()
        with self.lock:
            items = list(self.follow.items())
        if not items or now - self.follow_at < RELAY_EVERY:
            return
        self.follow_at = now
        for task, item in items:
            try:
                if now - item["clock"] > chatnew.KEEP_PENDING:
                    with self.lock:
                        self.follow.pop(task, None)
                    with task_ops.locked(self.root, task) as data:
                        task_ops.note(data, "send", messages.text("create.follow.lost", text=chatsend.summary(item["text"])))
                    continue
                with self.lock:
                    binding = self.bound.get(task)
                    status = ahp.status_name((self.sessions.get(binding["session"]) or {}).get("status")) if binding else ""
                if not binding or binding.get("chat") != item["chat"] or status != "idle":
                    continue
                job = Job("send", task, item["text"], item["model"])
                self._do(link, job)  # on this thread: it looks at the binding and the chat again, and refuses rather than guess
                if job.error is not None:
                    continue
                with self.lock:
                    self.follow.pop(task, None)
                done = job.result or {}
                chatsend.record(self.root, task, {"at": utc_now(), "task": task, "kind": "send", "chat": done.get("chat", ""), "title": done.get("title", ""), "turn": done.get("turn", ""),
                                                  "text": item["text"], "model": item["model"] or {}})
                with task_ops.locked(self.root, task) as data:
                    task_ops.note(data, "send", (done.get("title") or "-")[:60] + ": " + chatsend.summary(item["text"]))
            except ahp.ConnectionClosed:
                raise
            except Exception:  # noqa: BLE001 - a helper: tried again at the next look
                pass

    def _starts(self, link: ahp.Connection) -> None:
        """Do the next step of each Start order. A failure here never stops the link; an order that fails ends the run (`autorun_start.fail`)."""
        now = time.monotonic()
        with self.lock:
            orders = list(self.starts.items())
        if not orders or now - self.start_at < RELAY_EVERY:
            return
        self.start_at = now
        for task, order in orders:
            try:
                with self.lock:
                    binding = self.bound.get(task)
                    held = self.chats.get(binding["chat"]) if binding else None
                    state = copy.deepcopy(held["state"]) if held else None
                    status = ahp.status_name((self.sessions.get(binding["session"]) or {}).get("status")) if binding else ""
                if order.get("leave") and binding and binding.get("chat") == order["leave"]:  # moved to a new chat (1.9.6): nothing is sent to the old one; and the order goes if the new chat could not be made
                    if self.made_stage(str((tasks.read(self.root, task) or {}).get("name") or task_ops.name_of(task))) not in MAKING:
                        with self.lock:
                            if self.starts.get(task) is order:
                                del self.starts[task]
                    continue
                if state is None:
                    continue

                def do(kind: str, text: str, model: Optional[Dict[str, Any]], plan: Optional[Dict[str, Any]], task: str = task) -> Optional[BaseException]:
                    job = Job(kind, task, text, model, plan)
                    self._do(link, job)  # on this thread: it looks at the binding and the chat again, and refuses rather than guess
                    return job.error

                def place(task: str = task) -> Dict[str, Any]:
                    return self._place_wake(task)

                def move(why: str, task: str = task) -> Optional[str]:
                    return self._move_chat(link, task, why)

                autorun_start.step(self.root, task, order, state, status, do, place=place, move=move)
            except ahp.ConnectionClosed:
                raise
            except Exception:  # noqa: BLE001 - a helper: the order is tried again at the next look
                pass
            with self.lock:
                if order.get("stage") == "over" and self.starts.get(task) is order:
                    del self.starts[task]

    def _unpark(self, link: ahp.Connection) -> None:
        """1.9.6 (step 0): a `/compact` that ends `cancelled` or in `error` leaves the host's queue parked: the messages behind it wait for some other turn. The board starts the first of them itself, once for each such turn
        (the host then runs the rest as it always does). Only after a `/compact`: a person who pressed Stop on any other turn is left as the host leaves them. A text cut short on its way here (`QUEUED_CHARS`) is not sent. A helper: it never raises."""
        now = time.monotonic()
        if now - self.unpark_at < RELAY_EVERY:
            return
        self.unpark_at = now
        with self.lock:
            bound = [(task, dict(binding)) for task, binding in self.bound.items() if binding.get("chat")]
        for task, binding in bound:
            try:
                chat = binding["chat"]
                with self.lock:
                    held = self.chats.get(chat)
                    state = copy.deepcopy(held["state"]) if held else None
                    status = ahp.status_name((self.sessions.get(binding["session"]) or {}).get("status"))
                if state is None or status not in ("idle", "error") or state.get("activeTurn"):
                    continue
                turns = [turn for turn in state.get("turns") or [] if isinstance(turn, dict)]
                waiting = ahp.queued(state)
                if not turns or not waiting or not chatctx.is_compact(turns[-1]) or turns[-1].get("state") not in ("cancelled", "error"):
                    continue
                tried = self.unparked.get(chat)
                if tried and tried[0] == str(turns[-1].get("id") or "") and (tried[1] is None or now - tried[1] < UNPARK_RETRY):
                    continue
                self.unparked[chat] = (str(turns[-1].get("id") or ""), None)
                first = waiting[0]
                if len(first["text"]) >= ahp.QUEUED_CHARS:
                    continue
                taken = Job("unqueue", task, plan={"id": first["id"]})
                self._do(link, taken)
                if taken.error is not None:
                    continue
                sent = Job("relay", task, first["text"])
                self._do(link, sent)
                if sent.error is not None:  # not sent (unguarded, the chat changed): it goes back to the queue as it was, and nothing is lost
                    link.dispatch(chat, {"type": "chat/pendingMessageSet", "kind": "queued", "id": first["id"], "message": {"text": first["text"], "origin": {"kind": "user"}}})
                    with self.lock:
                        ahp.reduce_chat(held["state"], {"type": "chat/pendingMessageSet", "kind": "queued", "id": first["id"], "message": {"text": first["text"]}})
                    self.unparked[chat] = (str(turns[-1].get("id") or ""), now)  # tried again after UNPARK_RETRY
            except ahp.ConnectionClosed:
                raise
            except Exception:  # noqa: BLE001 - a helper: tried again at the next look
                continue

    def _autorun(self, link: ahp.Connection) -> None:
        """1.8, steps 7 and 8 of autorun: for each bound task whose autorun is on, look at its chat and, when the run needs it, wake the agent (relay) or end a turn to compact (pit stop). `autorun_relay.step` decides;
        only this thread sends. Only bound chats of tasks in autorun are looked at, about once a second; a failure here never stops the link.
        Which tasks are in autorun comes from `running` (told, not asked): the file of a task that is not is never read here."""
        now = time.monotonic()
        if now - self.relay_at < RELAY_EVERY:
            return
        self.relay_at = now
        with self.lock:
            bound = [(task, binding["chat"], binding["session"]) for task, binding in self.bound.items() if binding.get("chat") and task in self.running]
        for task, chat, resource in bound:
            if self.relay_hold.get(task, 0.0) > now or self.starting(task):
                continue
            try:
                data = tasks.read(self.root, task)
                if not data or not autorun.is_on(data):
                    self.relay_hold.pop(task, None)
                    continue
                with self.lock:
                    held = self.chats.get(chat)
                    state = copy.deepcopy(held["state"]) if held else None
                    status = ahp.status_name((self.sessions.get(resource) or {}).get("status"))
                    windows = dict(self.limits)
                if state is None:
                    continue
                sent: List[Optional[BaseException]] = []

                def send(text: str, model: Optional[Dict[str, Any]], task: str = task, data: Dict[str, Any] = data) -> Optional[BaseException]:
                    think = None
                    if text != autorun_relay.COMPACT_TEXT:  # 1.9: the relay follows the brain level like any message of the board; a /compact names no model
                        model, think = self._relay_model(task, data, model)
                    job = Job("relay", task, text, model)
                    self._do(link, job)  # on this thread: it looks at the binding and the chat again, and refuses rather than guess
                    sent.append(job.error)
                    if job.error is None and think is not None:
                        self._relay_sent(task, text, model, think)
                    return job.error

                def move(why: str, task: str = task, data: Dict[str, Any] = data) -> Optional[str]:
                    return self._move_chat(link, task, why)

                def place(task: str = task) -> Dict[str, Any]:
                    return self._place_wake(task)

                autorun_relay.step(self.root, task, state, status, windows, send, guard=self.guard_of(task), move=move, head=self._head(task, data), place=place)
                if sent and sent[0] is not None:
                    self.relay_hold[task] = time.monotonic() + RELAY_HOLD
            except ahp.ConnectionClosed:
                raise
            except Exception:  # noqa: BLE001 - a helper: the run waits for the next look
                self.relay_hold[task] = time.monotonic() + RELAY_HOLD

    def _head(self, task: str, data: Dict[str, Any]) -> int:
        """The fixed start of the task's main chat (`thinkfacts.head_of`: its own first call, else the default); 0 when it cannot be worked out (the pit's percent is then of the whole window, as before). A helper."""
        kept = self.heads.get(task)
        if kept and time.monotonic() - kept[0] < HEAD_EVERY:
            return kept[1]  # looked at once a second for every run: a file is not read for it that often
        try:
            from . import thinkfacts

            found = thinkfacts.head_of(self.root, dict(data, task=task), thinkfacts.rules(self.root))
        except Exception:  # noqa: BLE001
            found = 0
        self.heads[task] = (time.monotonic(), found)
        return found

    def _place_wake(self, task: str) -> Dict[str, Any]:
        """1.9.6 (Q1, Q7): where autorun's own wake of this task should go now (`thinkroute.place` with `wake`): `chat` keep, compact or new. Done on the thread from the board's cache and the task's files. Raises on a failure:
        the callers treat it as not known."""
        from . import thinkfacts

        data = tasks.read(self.root, task) or {}
        held = thinkfacts.rules(self.root)
        facts = thinkfacts.collect_live(self.root, self, task, data, False, held)
        name = str(data.get("name") or task_ops.name_of(task))
        return thinkfacts.place_of(self.root, task, data, facts, held, self.made_stage(name) in MAKING, wake=True)

    def _move_chat(self, link: ahp.Connection, task: str, why: str) -> Optional[str]:
        """1.9.6 (Q4, Q7): the task goes on in a NEW chat of the board, with the hand-over, and its run goes on there: the same path as "Go on in a new chat" (`skillsend.plan` with the task's name: the board binds the
        chat to the task at once; first message: the `harness-my-task` skill, the go-on words, a head start of the task's files). When the new chat is bound and idle the Start order sends `/harness-autorun` to it, as for any
        start. Not a call on a chat with no gate: the new chat is made only when the board may send at all now (`_unguarded`), and its own guard looks at it like any chat. Done on the thread. Returns None when the chat
        is being made, else why not (a chat is being made already, the host or the guard does not allow it, the host refused): the caller waits and tries again. A helper: it never raises (except a closed connection)."""
        try:
            from . import skillsend, superdirect, thinkfacts  # they read this link and the task: loaded when a chat is moved

            data = tasks.read(self.root, task) or {}
            name = str(data.get("name") or task_ops.name_of(task))
            if self.made_stage(name) in MAKING:
                return "making"
            blocked = self.create_blocked()
            if blocked:
                return blocked
            if self._unguarded(link, task):
                return "unguarded"
            model = thinkfacts.new_chat_model(self.root, self, task, data)[0]  # 1.9.6 (D14, review round 1): the one function for a new chat's model; `pick` gives None in mode `me` for a task with no model of its own
            lang = messages.language(self.root)
            lang = lang if lang in chatsend.LANGS else "en"
            first = superdirect.first_message(self.root, task_ops.name_of(task), lang, "", brief=True)
            made = autorun.config_of(self.root, task)
            main = made.get("manager_model") if isinstance(made.get("manager_model"), dict) else {}
            if main.get("id") == autorun.AUTO:
                main = (made.get("picked") or {}).get("main_message") or {} if isinstance(made.get("picked"), dict) else {}
            with self.lock:
                old = (self.bound.get(task) or {}).get("chat", "")
            self.create(dict(skillsend.plan(lang, name), model=model), first, None)
            self.start_order(task, main, leave=old)
            return None
        except ahp.ConnectionClosed:
            raise
        except Refused as error:
            return error.why
        except Exception as error:  # noqa: BLE001 - a helper: the run waits and tries again
            return str(error)[:120] or "error"

    def _relay_model(self, task: str, data: Dict[str, Any], model: Optional[Dict[str, Any]]) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
        """(1.9) The model of a relay: what the task's brain level gives (`thinkfacts.pick`), and the decision to record. No decision (mode `me`, the host lists no model of the task's
        tier, any failure): the chat's own model goes, as before."""
        try:
            from . import thinkfacts  # it reads this link: loaded when a relay goes

            chosen, think = thinkfacts.pick(self.root, self, task, data)
        except Exception:  # noqa: BLE001 - a helper: the relay goes on the chat's model
            return model, None
        if think is None or think.get("reason") == "no_models" or chosen is None:
            return model, think
        return chosen, think

    def _relay_sent(self, task: str, text: str, model: Optional[Dict[str, Any]], think: Dict[str, Any]) -> None:
        """(1.9) One line of `.task/sent.jsonl` for a relay that went, with its decision, so the report can say what each autorun prompt asked for. Never raises."""
        try:
            with self.lock:
                binding = dict(self.bound.get(task) or {})
            chatsend.record(self.root, task, {"at": utc_now(), "task": task, "kind": "relay", "chat": binding.get("chat", ""), "title": "", "turn": "", "text": text,
                                              "model": model or {}, "by": "autorun", "think": think})
        except Exception:  # noqa: BLE001
            pass

    def _calm(self, step: Callable[[], None]) -> None:
        """One step of the loop whose call the host may not answer in time (1.7.45): that is a slow host, not a lost one, until SLOW_LIMIT of them come in a row.
        A closed connection is lost at once."""
        try:
            step()
            self.slow = 0
        except ahp.ConnectionClosed:
            raise
        except ahp.AhpError:
            self.slow += 1
            if self.slow >= SLOW_LIMIT:
                raise
            self.listed_at = time.monotonic() - RELIST_EVERY + SLOW_RETRY  # asked again soon, not at once

    def keep_shown(self) -> Dict[str, Dict[str, Any]]:
        """What the rows show of their chats now, for the open tasks that have one: kept for a while after the connection goes away. Never raises."""
        try:
            with self.lock:
                tasks_now = list(self.bound) if self.ready else []
            return {task: chat for task in tasks_now for chat in [self.chat_of(task)] if chat.get("bound")}
        except Exception:  # noqa: BLE001 - a helper: the rows then say the link is lost, as before
            return {}

    def _notice(self, note: Dict[str, Any]) -> None:
        method, params = str(note.get("method") or ""), note.get("params") or {}
        stream: Optional[Tuple[str, List[Dict[str, Any]]]] = None  # (task, records due): written after the lock, never under it
        whole: Optional[Tuple[str, str, str]] = None  # (task, chat, turn): a turn of a loaded chat's history that just came whole
        with self.lock:
            if method == "root/sessionAdded":
                item = params.get("summary") or {}
                if item.get("resource"):
                    self.everywhere[str(item["resource"])] = {key: item.get(key) for key in ("title", "status")}
                if ahp.is_ours(item) and ahp.session_in(item, str(self.root)) and item.get("resource"):
                    self.sessions[item["resource"]] = item
                    self.dirty = True
            elif method == "root/sessionSummaryChanged":
                for chat, started in list(self.just_sent.items()):
                    if started[2] == str(params.get("session") or ""):
                        del self.just_sent[chat]  # VS Code has said how the chat stands since the board sent its turn: its word counts
                seen = self.everywhere.get(str(params.get("session") or ""))
                if seen is not None and isinstance(params.get("changes"), dict):
                    seen.update({key: value for key, value in params["changes"].items() if key in ("title", "status")})
                known = self.sessions.get(str(params.get("session") or ""))
                if known is not None and isinstance(params.get("changes"), dict):
                    known.update(params["changes"])
                    self.dirty = True
            elif method == "root/sessionRemoved":
                self.everywhere.pop(str(params.get("session") or ""), None)
                self.sessions.pop(str(params.get("session") or ""), None)
                self.dirty = True
            elif method == "action":
                channel = str(params.get("channel") or "")
                cached = self.chats.get(channel)
                action = params.get("action")
                arrived = note.get(ahp.ARRIVED)
                if isinstance(arrived, int) and isinstance(action, dict) and channel:
                    kept = self.recent.get(channel)
                    if kept is None:
                        kept = self.recent[channel] = collections.deque(maxlen=RECENT_KEEP)
                    kept.append((arrived, action))
                    self.recent_at[channel] = time.monotonic()
                if isinstance(action, dict) and action.get("type") in GUARD_ACTIONS:
                    self.guard_poke = True
                if isinstance(action, dict) and action.get("type") in ("chat/turnComplete", "chat/turnCancelled", "chat/error"):
                    self.just_sent.pop(channel, None)
                if cached is not None and isinstance(action, dict):
                    again = bool((action.get("_meta") or {}).get(cliway.REPLAYED)) if isinstance(action.get("_meta"), dict) else False
                    if again and action.get("type") == "chat/turnStarted":
                        self._forget_turn(cached, str(action.get("turnId") or ""))
                    ahp.reduce_chat(cached["state"], action)
                    if not again:  # a step of a loaded chat's history did not happen now: its time is in the task's stream (`_replay_whole`)
                        chatlive.stamp(cached, action, int(time.time() * 1000))  # before the stream takes the action: it stores the part times
                    if self.persist and chatstream.wants(action):  # 1.8.x: what the board sees of the chat is kept in the task's stream; collected here, written below once the lock is let go
                        try:
                            owner = self._stream_task(channel)
                            if owner is not None:
                                stream = (owner[0], chatstream.take(cached, channel, action, owner[1]), channel if again else "")
                                if again and action.get("type") == "chat/turnComplete":
                                    whole = (owner[0], channel, str(action.get("turnId") or ""))
                        except Exception:  # the stream is a record beside the chat: a fault in it must never stop the chat
                            self.stream_lost += 1
                    cached["rev"] = cached.get("rev", 0) + 1  # the Live tab asks only for what changed since this number
                    if action.get("type") in ("chat/toolCallStart", "chat/toolCallReady"):
                        cached["tool_at"] = utc_now()
                held = next((item for item in self.sess.values() if item["channel"] and item["channel"] == channel), None)
                if held is not None and isinstance(action, dict):
                    ahp.reduce_session(held["state"], action)
                    self._stamp(held)
                    self.dirty = True
        if self.dirty:
            self.slow_kick.set()
        if stream is not None and stream[1]:
            records = self._replay_new(stream[0], stream[2], stream[1]) if stream[2] else stream[1]
            self.stream_lost += chatstream.append(self.root, stream[0], records)
        if whole is not None:
            self._replay_whole(*whole)

    @staticmethod
    def _forget_turn(cached: Dict[str, Any], turn: str) -> None:
        """2.0.11 (CLI way, under the lock): turn `turn` of a loaded chat's history is about to come whole. The empty one of the same id that stood for it goes, with the receipt made of it."""
        state = cached["state"]
        state["turns"] = [one for one in state.get("turns") or [] if not (isinstance(one, dict) and str(one.get("id") or "") == turn)]
        (cached.get("receipts") or {}).pop(turn, None)
        cached["marks"] = {}

    def _replay_whole(self, task: str, chat: str, turn: str) -> None:
        """2.0.11 (CLI way): the history Copilot CLI sends back has no times and no questions; the task's stream has both. A turn the stream holds to its end gets its parts from there. A call
        the stream holds reduced keeps the words of the history, with the stream's times. The file is read without the lock; any fault leaves the turn as it came."""
        try:
            found = next((one for one in chatstream.read(self.root, task, chat)["turns"] if one["id"] == turn and one.get("state")), None)
            if found is None or not found["parts"]:
                return
            with self.lock:
                cached = self.chats.get(chat)
                held = next((one for one in (cached or {}).get("state", {}).get("turns") or [] if isinstance(one, dict) and str(one.get("id") or "") == turn), None)
                if cached is None or held is None or held.get("dropped"):
                    return
                came = {chatlive.part_id(part): part for part in held.get("responseParts") or [] if isinstance(part, dict) and part.get("kind") == "toolCall"}
                parts = []
                for part in found["parts"]:
                    full = came.get(chatlive.part_id(part)) if part.get("cut") is True or part.get("open") is True else None
                    parts.append(dict(full, **{key: part[key] for key in ("i", "t0", "t1") if key in part}) if full else part)
                held["responseParts"] = parts
                (cached.get("receipts") or {}).pop(turn, None)
                cached["rev"] = cached.get("rev", 0) + 1
                self.dirty = True
        except Exception:  # noqa: BLE001 - beside the chat: the turn stays as Copilot CLI sent it
            return

    def _replay_new(self, task: str, chat: str, records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """1.10 (CLI way): a chat loaded again sends its history as actions (marked `ahp.REPLAYED`) so the board's memory has it. Of those, only the turns the task's stream does not hold
        yet are written: a turn is in the file once. The turns on disk are read once per burst (the notice thread only; kept a few seconds, with what this burst wrote). A fault writes
        nothing: the file may then miss a replayed turn, never hold it twice."""
        try:
            kept = self.replay_have.get(chat)
            if kept is None or time.monotonic() - kept[0] > REPLAY_HAVE_SECONDS:
                kept = (time.monotonic(), set(chatstream.known(self.root, task).get(chat, set())))
                self.replay_have = {chat: kept}
            out = [record for record in records if record.get("turn") not in kept[1]]
            kept[1].update(str(record.get("turn")) for record in out if record.get("k") == "end")
            return out
        except Exception:  # noqa: BLE001 - beside the chat, as every write of the stream
            return []

    def _caught_up(self, link: Any, channel: str, state: Dict[str, Any], session: bool = False) -> None:
        """(1.9.x, under the lock) A snapshot of `channel` was just kept: apply the actions of the channel that came after its answer (`ahp.Connection.snapped`). The quick lane reads the
        notices while the slow lane waits for a snapshot, so those actions were either dropped (no state held yet) or applied to the state the snapshot replaces. One that came before the
        answer is in the snapshot already and is not applied twice. A connection that does not number its messages (some tests): nothing, as before."""
        mark = (getattr(link, "snapped", None) or {}).get(channel)
        if not mark:
            return
        for arrived, action in list(self.recent.get(channel) or ()):
            if arrived > mark:
                if session:
                    ahp.reduce_session(state, action)
                else:
                    ahp.reduce_chat(state, action)

    def _forget_recent(self) -> None:
        """Drop the recent actions of channels that had none for RECENT_FOR seconds."""
        now = time.monotonic()
        with self.lock:
            for channel, at in list(self.recent_at.items()):
                if now - at > RECENT_FOR:
                    self.recent_at.pop(channel, None)
                    self.recent.pop(channel, None)

    def _stream_task(self, chat: str) -> Optional[Tuple[str, Optional[Dict[str, str]]]]:
        """The task a chat belongs to and, for the chat of a subagent, where it was started (`{parent, call}`): the task whose binding names the chat, or whose session lists it among its
        `subchats`. None for a chat of no task (the super agent's, one made for a task not yet bound). It walks the few bound tasks; the caller asks only for an action that can give a record.
        The caller holds the lock."""
        for task, binding in self.bound.items():
            if binding.get("chat") == chat:
                return task, None
        for task, binding in self.bound.items():
            for item in ((self.sess.get(binding.get("session")) or {}).get("state") or {}).get("subchats") or []:
                if item.get("chat") == chat:
                    return task, {"parent": item.get("parent"), "call": item.get("call")}
        return None

    @staticmethod
    def _stamp(held: Dict[str, Any]) -> None:
        """Note when each waiting item was first seen (that is the start of the wait); forget the ones that went. The caller holds the lock."""
        ids = [str(item.get("id")) for item in held["state"].get("inputNeeded") or []]
        for ident in ids:
            held["seen"].setdefault(ident, utc_now())
        held["seen"] = {ident: when for ident, when in held["seen"].items() if ident in ids}

    def _recheck(self, link: ahp.Connection, task: str, kind: str) -> Dict[str, Any]:
        """The binding of `task` worked out again from a fresh list of chats (and the ids read from the chats we hold), the same as the page was shown, and the state of the chat now."""
        self._list(link)
        entries = self._entries()
        with self.lock:
            sessions = dict(self.sessions)
            sdk = {resource: set(ids) for resource, ids in self.sdk.items()}
            for resource, item in sessions.items():
                held = self.chats.get(str(item.get("defaultChat") or ""))
                if held is not None:
                    sdk.setdefault(resource, set()).update(ahp.sdk_ids(held["state"]))
            shown = self.bound.get(task)
        binding, why = chatlink.decide(entries, sessions, sdk).get(task, (None, "no-session"))
        if not binding:
            raise Refused("unsure" if why == "ambiguous" else "unbound")
        if not chatlink.same(shown, binding):
            raise Refused("changed")  # the page showed another chat (or none): it is looked at again before anything is sent
        if chatlink.unsettled(next((entry for entry in entries if entry["task"] == task), {}), binding, sdk):
            with self.lock:
                self.dirty = True  # the next look reads the chats and settles it
            raise Refused("changed")  # another chat may have picked the task up a moment ago: nothing goes to the old one
        state = ahp.status_name(sessions[binding["session"]].get("status"))
        if NEEDS[kind] and state != NEEDS[kind]:
            with self.lock:
                subagent = kind in ("confirm", "answer") and bool(self._sub_targets(binding))
            if not subagent:
                raise Refused("not-" + NEEDS[kind])
        return binding

    def _initiator(self, link: ahp.Connection, resource: str, state: Dict[str, Any]) -> str:
        """Who the host says made the chat (`vscode` is right). The host lists a chat only after its first turn began: asked for a few seconds. Empty: not known."""
        found = ahp.initiator_of(state.get("_meta"))
        tail = resource.rsplit("/", 1)[-1]
        end = time.monotonic() + pace.scaled(INITIATOR_WAIT)
        while not found:
            for item in link.sessions():
                if str(item.get("resource") or "").rsplit("/", 1)[-1] == tail:
                    found = ahp.initiator_of(item.get("_meta"))
                    break
            if found or time.monotonic() >= end:
                break
            if getattr(link, "reading", lambda: False)():
                time.sleep(0.5)  # 1.8.7: the background lane reads the notices; this thread only asks again
                continue
            note = link.next_notice(0.5)  # the host's notices keep coming while we wait
            while note is not None:
                self._notice(note)
                note = link.next_notice(0.0)
        return found

    def _create(self, link: ahp.Connection, job: Job) -> None:
        """Make the chat, send the first message, and keep what is needed to bind the task when the agent has made it. Every step waits for VS Code with no limit (1.8.7): a late
        answer still goes on, so no empty chat is left. `made` (the board's "being created") says how far it is. `again`: picked up after the connection went (`_resume_made`)."""
        plan = job.plan or {}
        made = plan.get("made") if isinstance(plan.get("made"), dict) else None
        resource = str(plan.get("session") or "ahp-session:/" + str(uuid.uuid4()))
        wait = None if getattr(link, "reading", lambda: False)() else ahp.create_timeout()  # without a reader nobody would read a late answer
        unguarded = self._unguarded(link, str(plan.get("name") or resource))  # (hook extension) before the chat is made: a chat nobody judges is not started
        if unguarded:
            if made is not None:
                with self.lock:
                    if job.attachments:
                        self.refused_files[str(made.get("name") or "")] = list(job.attachments)
                self._stage(made, "refused", unguarded)
            raise Refused("unguarded")
        try:
            if plan.get("again"):
                try:
                    state = link.subscribe(resource, timeout=wait)  # is it there? An unknown channel is the host's error: it never made it
                except ahp.ConnectionClosed:
                    raise
                except ahp.AhpError:
                    if made is not None:
                        self._stage(made, "refused", "never")
                    raise Refused("never") from None  # not the host's words: VS Code does not have the chat
                chat = str(state.get("defaultChat") or "")
                if chat:
                    known = ahp.trimmed(link.subscribe(chat, timeout=wait))
                    if [turn for turn in known.get("turns") or [] if isinstance(turn, dict)] or known.get("activeTurn"):  # it has its first message: nothing more to send
                        with self.lock:
                            if made is not None:
                                made["chat"] = chat
                            self.chats[chat] = {"state": known, "tool_at": ""}
                            self._caught_up(link, chat, known)
                        if made is not None:
                            self._stage(made, "sent")
                        job.result = {"session": resource, "chat": chat, "initiator": "", "turn": ""}
                        return
            else:
                self._ext_slot(made, resource)  # ext-startup: not too many new chats start their extension at once
                if job.cancelled:
                    raise Refused("timeout")
                if made is not None:
                    with self.lock:
                        made["asked"] = True  # from now on VS Code may make it, even if the connection goes
                run = (made or {}).get("unattended")
                alone = {"harnessUnattended": run} if run and self.own_way == "cli" else {}  # the CLI way: the bridge marks the session before its first message (on the host way `task new` does)
                link.call("createSession", {"channel": resource, "provider": ahp.LOCAL_PROVIDER, "workingDirectories": [ahp.folder_uri(self.root)],
                                            "config": {"isolation": "folder", "mode": "interactive", "autoApprove": plan["approve"]}, **alone}, timeout=wait)  # `model` here would not be honoured: it goes on the message
                state = link.subscribe(resource, timeout=wait)
                chat = str(state.get("defaultChat") or "")
            if not chat:
                raise ahp.AhpError("createSession: no chat in the new session")
            held = {"state": ahp.trimmed(link.subscribe(chat, timeout=wait)), "tool_at": ""}
        except ahp.ConnectionClosed:
            if made is not None:
                self._stage(made, "lost")
            raise
        except (ahp.AhpError, OSError, ValueError) as error:
            if made is not None:
                kind, detail = ahp.problem_of(error)
                self._stage(made, "refused", detail if kind == "said" else kind)
            raise
        message: Dict[str, Any] = {"text": job.text, "origin": {"kind": "user"}}
        if job.model:
            message["model"] = job.model
        if job.attachments:
            message["attachments"] = job.attachments
        action = {"type": "chat/turnStarted", "turnId": str(uuid.uuid4()), "startedAt": ahp.utc_stamp(), "message": message}
        stub = {"resource": resource, "provider": ahp.LOCAL_PROVIDER, "title": "", "status": ahp.IN_PROGRESS, "defaultChat": chat, "chats": [{"resource": chat}],
                "workingDirectories": [ahp.folder_uri(self.root)], "modifiedAt": ahp.utc_stamp()}
        with self.lock:
            if made is None and str(plan.get("name") or ""):  # made without `create` (a caller of the old shape): kept now
                made = {"name": plan["name"], "kind": plan["kind"], "source": plan["source"], "lang": plan["lang"], "permission": plan["permission"], "model": job.model, "text": job.text,
                        "files": chatsend.listed(job.attachments or []), "session": resource, "chat": chat, "title": "", "made_at": utc_now(), "clock": time.monotonic(),
                        "keep_model": plan.get("keep_model", True), "think": plan.get("think") or 0, "then": plan.get("then") or "", "stage": "asking", "stage_at": utc_now(), "stage_clock": time.monotonic(), "error": ""}
                self.created.append(made)
            if made is not None:
                made["chat"] = chat
            self.expect[resource] = {"stub": stub, "until": time.monotonic() + pace.scaled(EXPECT_FOR)}  # the host lists it only once the first turn runs: until then the cache holds the stub
            self.chats[chat] = held
            self.sess[resource] = {"channel": resource, "state": ahp.trimmed_session(state), "seen": {}}
            self._caught_up(link, chat, held["state"])
            self._caught_up(link, resource, self.sess[resource]["state"], session=True)
        try:
            link.dispatch(chat, action)
        except (ahp.ConnectionClosed, OSError, ValueError):
            if made is not None:
                self._stage(made, "lost")  # the chat is there and empty: its first message goes when the connection comes back
            raise ahp.ConnectionClosed("the connection closed before the first message went")
        with self.lock:
            ahp.reduce_chat(held["state"], {**action, "message": {key: value for key, value in message.items() if key != "attachments"}})  # the bytes are not kept here
            self.sessions.setdefault(resource, dict(stub))  # tracked at once; `_list` asks again every EXPECT_EVERY seconds until the host lists it
            self.dirty = True
        if made is not None:
            self._stage(made, "sent")
        self._guard_clear(str(plan.get("name") or resource))
        initiator = self._initiator(link, resource, state)
        if made is not None:
            with self.lock:
                made["initiator"] = initiator
        job.result = {"session": resource, "chat": chat, "initiator": initiator, "turn": str(action["turnId"])}

    def _super(self, link: ahp.Connection, job: Job, help_chat: bool = False) -> None:
        """1.9.8: `help_chat`: the same for the Help chat (no custom agent, its own key and its own slot): made on the first question, the same chat for the next ones; a chat that was let go is taken back first.
        1.8.1: one turn for the super agent chat. The chat is made with the custom agent (`agent.uri` in `createSession` and in the message), Allow all, no worktree; the model goes on the message.
        A chat that exists must have no running turn (`not-idle`). The chat is kept subscribed (`super_chat`), so the board reads the reply from the cache."""
        plan = job.plan or {}
        if job.cancelled:
            raise Refused("timeout")
        key = HELP_KEY if help_chat else SUPER_KEY
        if self._unguarded(link, key):  # (hook extension) the super agent's chat is judged like any other
            raise Refused("unguarded")
        agent = None if help_chat else {"uri": str(plan["agent"])}
        resource, chat = str(plan.get("session") or ""), str(plan.get("chat") or "")
        stub: Optional[Dict[str, Any]] = None
        wait = None if getattr(link, "reading", lambda: False)() else ahp.create_timeout()  # 1.8.7: making the chat waits for VS Code with no limit
        if not resource or not chat:
            with self.lock:
                flag = "help_making" if help_chat else "spare_making" if plan.get("spare") else "super_making"  # 1.9.20: the standby has its own slot, so a slow host that makes it never holds the person's new chat up
                if getattr(self, flag):
                    raise Refused("not-idle")  # one super agent chat is being made already: a second would be made beside it
                setattr(self, flag, True)
            try:
                resource = "ahp-session:/" + str(uuid.uuid4())
                link.call("createSession", {"channel": resource, "provider": ahp.LOCAL_PROVIDER, "workingDirectories": [ahp.folder_uri(self.root)], **({"agent": agent} if agent else {}),
                                            "config": {"isolation": "folder", "mode": "interactive", "autoApprove": str(plan.get("approve") or judgeguard.DEFAULT)}}, timeout=wait)
                state = link.subscribe(resource, timeout=wait)
                chat = str(state.get("defaultChat") or "")
                if not chat:
                    raise ahp.AhpError("createSession: no chat in the new session")
                held = {"state": ahp.trimmed(link.subscribe(chat, timeout=wait)), "tool_at": ""}
            finally:
                with self.lock:
                    setattr(self, flag, False)
            stub = {"resource": resource, "provider": ahp.LOCAL_PROVIDER, "title": "", "status": ahp.IN_PROGRESS, "defaultChat": chat, "chats": [{"resource": chat}],
                    "workingDirectories": [ahp.folder_uri(self.root)], "modifiedAt": ahp.utc_stamp()}
            with self.lock:
                self.expect[resource] = {"stub": stub, "until": time.monotonic() + pace.scaled(EXPECT_FOR)}  # the host lists it only once the first turn runs
                self.chats[chat] = held
                self.sess[resource] = {"channel": resource, "state": ahp.trimmed_session(state), "seen": {}}
                self._caught_up(link, chat, held["state"])
                self._caught_up(link, resource, self.sess[resource]["state"], session=True)
        else:
            with self.lock:
                held = self.chats.get(chat)
                known = self.sessions.get(resource)
            if held is None and help_chat:
                held, _full = self._take_chat(link, chat)  # the Help chat is let go when its answer ended: taken back for the next question, with its session
                with self.lock:
                    sessions = set(self.sess)
                self._subscribe_sessions(link, sessions | {resource})
            elif held is None:
                held = {"state": ahp.trimmed(link.subscribe(chat)), "tool_at": ""}
                with self.lock:
                    self.chats[chat] = held
                    self._caught_up(link, chat, held["state"])
            with self.lock:
                busy = bool(held["state"].get("activeTurn")) or (not help_chat and ahp.status_name((known or {}).get("status")) in ("busy", "input"))  # the Help chat is judged by its own turn: the host's list may say busy a while after it ended
            if busy:
                raise Refused("not-idle")
        message: Dict[str, Any] = {"text": job.text, "origin": {"kind": "user"}, **({"agent": agent} if agent else {})}
        if job.model:
            message["model"] = job.model
        action = {"type": "chat/turnStarted", "turnId": str(uuid.uuid4()), "startedAt": ahp.utc_stamp(), "message": message}
        with self.lock:
            if help_chat:
                self.help_chat = {"session": resource, "chat": chat}
                self.help_done, self.help_seen, self.help_last = False, time.monotonic(), None
            elif plan.get("spare"):
                self.super_spare = {"session": resource, "chat": chat}
            else:
                self.super_chat = {"session": resource, "chat": chat}
                if self.super_spare and self.super_spare["chat"] == chat:
                    self.super_spare = None  # the standby became the chat
        if job.cancelled:  # the page was told it timed out while the chat was being made: keep the chat, send nothing (no spend nobody waits for)
            raise Refused("timeout")
        link.dispatch(chat, action)
        with self.lock:
            ahp.reduce_chat(held["state"], action)
            if stub is not None:
                self.sessions.setdefault(resource, dict(stub))
            known = self.sessions.get(resource)
            if known is not None:
                known["status"] = ahp.IN_PROGRESS | (int(known.get("status") or 0) & (ahp.IS_READ | ahp.ARCHIVED))
            chatlive.stamp(held, action, int(time.time() * 1000))
            held["rev"] = held.get("rev", 0) + 1
            self.dirty = True
        self._guard_clear(key)
        job.result = {"session": resource, "chat": chat, "turn": str(action["turnId"])}

    def _help_stop(self, link: ahp.Connection, job: Job, super_chat: bool = False) -> None:
        """1.9.8: cancel the turn of the Help chat that runs (the chat is held while it runs, so the active turn is read from the cache). `super_chat`: the same for the super agent chat."""
        with self.lock:
            binding = dict((self.super_chat if super_chat else self.help_chat) or {})
            held = self.chats.get(binding.get("chat", ""))
            active = held["state"].get("activeTurn") if held and isinstance(held["state"].get("activeTurn"), dict) else None
        if not active or not active.get("id"):
            raise Refused("no-turn")
        link.dispatch(binding["chat"], {"type": "chat/turnCancelled", "turnId": active["id"], "duration": elapsed_ms(active.get("startedAt"))})
        job.result = {"stopped": True}

    def _gate(self, task: str) -> threading.RLock:
        with self.lock:
            return self.gates.setdefault(task, threading.RLock())

    def _do(self, link: ahp.Connection, job: Job) -> None:
        gate: Optional[threading.RLock] = None
        try:
            if job.kind == "create":
                return self._create(link, job)
            if job.kind == "super":
                return self._super(link, job)
            if job.kind == "help":
                return self._super(link, job, help_chat=True)
            if job.kind == "helpstop":
                return self._help_stop(link, job)
            if job.kind == "superstop":
                return self._help_stop(link, job, super_chat=True)
            if job.kind == "guard-on":
                return self._guard_turn_on(link, job)
            if job.cancelled:
                raise Refused("timeout")
            if job.kind in ("send", "relay", "say") and self._unguarded(link, job.task):  # (hook extension) a chat nobody judges gets nothing, whoever sends: the person, the relay, the Start order
                raise Refused("unguarded")
            job.parts["lane"] = time.monotonic() - job.born
            gate = self._gate(job.task)
            began = time.monotonic()
            if not gate.acquire(timeout=pace.scaled(GATE_WAIT)):  # 1.8.7: the person's lane and the background (relay, follow, Start) may send to one chat at once: one at a time
                gate = None
                raise Refused("not-idle")
            job.parts["gate"] = time.monotonic() - began
            began = time.monotonic()
            binding = self._recheck(link, job.task, job.kind)
            job.parts["look"] = time.monotonic() - began
            if job.kind == "relay":  # a chat that ended in an error takes the next message (measured: status 34, then 33)
                with self.lock:
                    if ahp.status_name((self.sessions.get(binding["session"]) or {}).get("status")) not in ("idle", "error"):
                        raise Refused("not-idle")
            if job.kind == "retake":  # 1.9.3: the person's own act on a chat that waits for them and that the board does not hold (after a start of the board it never takes one by itself): hold it again, so its question shows
                self._retake(link, job.task, binding)
                job.result = {"chat": binding["chat"], "session": binding["session"]}
                return
            if job.kind in ("confirm", "answer", "say"):
                self._retake(link, job.task, binding)  # 1.9.2 (P2): the chat of a question may have been let go
            if job.kind in ("confirm", "answer"):
                return self._respond(link, job, binding)
            if job.kind == "say":
                return self._say(link, job, binding)
            chat, resource = binding["chat"], binding["session"]
            with self.lock:
                held = self.chats.get(chat)
                self.used_at[job.task] = time.monotonic()  # chat-reclaim: before the subscribe below, so the slow lane does not let it go again meanwhile
            if held is None:
                held, _full = self._take_chat(link, chat)  # 1.9.2 (P2b): waits for the slow lane when it takes the same chat, retries a subscribe the host cancelled
            if job.kind == "bgstop":  # B16: a shell the chat runs in the background, stopped by the host's own request (only a shell can be)
                known = {str(item.get("id")) for item in held["state"].get("backgroundWork") or [] if isinstance(item, dict)}
                if job.text not in known:
                    raise Refused("ask-gone")
                answer = link.call("vscode/stopBackgroundWork", {"chat": chat, "id": job.text}, timeout=pace.scaled(30))
                job.result = {"chat": chat, "stopped": bool((answer or {}).get("stopped")) if isinstance(answer, dict) else False}
                return
            if job.kind == "config":
                action = {"type": "chat/configChanged", "config": dict(job.plan or {})}
                link.dispatch(chat, action)
                with self.lock:
                    ahp.reduce_chat(held["state"], action)
                    self.dirty = True
                job.result = {"chat": chat}
                return
            if job.kind == "undo":
                return self._undo(link, job, chat, held)
            if job.kind == "rewind":
                return self._rewind(link, job, chat, held)
            if job.kind in ("resume", "unqueue"):
                return self._again(link, job, chat, held)
            if job.kind == "stop":
                active = held["state"].get("activeTurn") if isinstance(held["state"].get("activeTurn"), dict) else None
                if not active or not active.get("id"):
                    raise Refused("no-turn")
                action: Dict[str, Any] = {"type": "chat/turnCancelled", "turnId": active["id"], "duration": elapsed_ms(active.get("startedAt"))}  # without `duration` the host does nothing
            else:
                message: Dict[str, Any] = {"text": job.text, "origin": {"kind": "user"}}
                if job.model:
                    message["model"] = job.model  # on every message: the host keeps the last one, whoever sent it
                if job.attachments:
                    message["attachments"] = job.attachments  # the host keeps a copy of each and lists its own address in the chat
                if job.kind in ("send", "relay"):
                    with self.lock:
                        started = self.just_sent.get(chat)
                        running = held["state"].get("activeTurn") if isinstance(held["state"].get("activeTurn"), dict) else {}
                    if started and time.monotonic() - started[1] < FRESH_TURN and running.get("id") == started[0]:
                        raise Refused("not-idle")  # the board started a turn here a moment ago; a slow list still says idle
                    action = {"type": "chat/turnStarted", "turnId": str(uuid.uuid4()), "startedAt": ahp.utc_stamp(), "message": message}
                else:  # steer goes into the turn that runs; queue (1.6.99) waits for its end, and Copilot sends it then as the next turn
                    with self.lock:
                        compacting = chatctx.compact_turn(held["state"]) is not None
                    if job.kind == "steer" and compacting:
                        job.kind = "queue"  # 1.9.6 (Q5): the one barrier: nothing goes into a compaction; a steer is a queued message, run by the host as the next turn when the `/compact` turn ends (step 0)
                        job.parts["barrier"] = 1.0
                    action = {"type": "chat/pendingMessageSet", "kind": "queued" if job.kind == "queue" else "steering", "id": str(uuid.uuid4()), "message": message}
            began = time.monotonic()
            link.dispatch(chat, action)
            job.parts["dispatch"] = time.monotonic() - began
            with self.lock:
                known = self.sessions.get(resource)
                if job.kind in ("send", "relay"):
                    self.just_sent[chat] = (str(action["turnId"]), time.monotonic(), resource)
                    if known is not None:
                        known["status"] = ahp.IN_PROGRESS | (int(known.get("status") or 0) & (ahp.IS_READ | ahp.ARCHIVED))  # not idle at once: a second send finds it busy
                    ahp.reduce_chat(held["state"], {**action, "message": {key: value for key, value in message.items() if key != "attachments"}})  # the bytes are not kept here
                    chatlive.stamp(held, action, int(time.time() * 1000))
                    held["rev"] = held.get("rev", 0) + 1
                elif job.kind in ("queue", "steer"):  # on the page at once (a steer as "sent, waits for the agent's next step", F5); the host pushes the same
                    ahp.reduce_chat(held["state"], {**action, "message": {"text": job.text}})
                    held["rev"] = held.get("rev", 0) + 1
                title = str((known or {}).get("title") or binding.get("title") or "")
                self.dirty = True
            if job.kind in ("send", "relay"):
                self._guard_clear(job.task)
                with self.lock:
                    self.refused_send.pop(job.task, None)  # a message went: an older refused one is not sent later
            job.result = {"chat": chat, "title": title, "turn": str(action.get("turnId") or ""), "parts": dict(job.parts)}
        except ahp.ConnectionClosed as error:
            job.error = error
            raise
        except (Refused, ahp.AhpError, OSError) as error:
            job.error = error
        finally:
            if gate is not None:
                gate.release()
            job.done.set()

    def _settle(self, link: ahp.Connection, held: Dict[str, Any]) -> None:
        """Wait until the chat has no running turn (a stop takes a moment), reading the host's notices meanwhile; at most `UNDO_WAIT` seconds."""
        end = time.monotonic() + pace.scaled(UNDO_WAIT)
        while time.monotonic() < end:
            with self.lock:
                if not held["state"].get("activeTurn"):
                    return
            if getattr(link, "reading", lambda: False)():
                time.sleep(0.3)  # 1.8.7: the background lane reads the notices and keeps `held` up to date
                continue
            note = link.next_notice(0.3)
            while note is not None:
                self._notice(note)
                note = link.next_notice(0.0)

    def _undo(self, link: ahp.Connection, job: Job, chat: str, held: Dict[str, Any]) -> None:
        """Take the last turn out of the chat: the message of the person and all that answered it. The host cuts Copilot's own history too (the model forgets it: checked on a real chat), but files
        the agent changed stay changed. A turn that runs is stopped first (1.6.99: a message sent by mistake is taken back in one step). The chat is read again first, for the whole text and the
        last turn as it is now."""
        if self.own_way == "cli":  # 1.10: Copilot CLI cannot cut a chat back (the bridge would drop the cut): nothing is stopped or changed
            raise Refused("cli")
        active = held["state"].get("activeTurn") if isinstance(held["state"].get("activeTurn"), dict) else None
        if active and active.get("id"):
            link.dispatch(chat, {"type": "chat/turnCancelled", "turnId": active["id"], "duration": elapsed_ms(active.get("startedAt"))})
            self._settle(link, held)
        link.unsubscribe(chat)
        full = link.subscribe(chat)
        turns = [turn for turn in full.get("turns") or [] if isinstance(turn, dict)]
        if not turns or full.get("activeTurn"):
            with self.lock:
                held["state"] = ahp.trimmed(full)
            raise Refused("not-stopped" if full.get("activeTurn") else "no-turn")
        message = turns[-1].get("message") if isinstance(turns[-1].get("message"), dict) else {}
        action: Dict[str, Any] = {"type": "chat/truncated"}
        if len(turns) > 1:
            action["turnId"] = turns[-2].get("id")
        link.dispatch(chat, action)
        ahp.reduce_chat(full, action)
        with self.lock:
            held["state"] = ahp.trimmed(full)
            held["rev"] = held.get("rev", 0) + 1
            self.dirty = True
        job.result = {"text": str(message.get("text") or ""), "files": [str(item["label"]) for item in message.get("attachments") or [] if isinstance(item, dict) and item.get("label")]}

    def _rewind(self, link: ahp.Connection, job: Job, chat: str, held: Dict[str, Any]) -> None:
        """Go back to before a message of the person (1.6.109). `plan.at`: when its restore point was taken; its turn is the one the person started nearest before it. `plan.dry`: only
        say how many turns would go. Else `plan.restore()` puts the files back (given by the board), and then the chat is cut before that turn; the turn not found, nothing is done.
        Read again in full first: the board keeps only the last turns."""
        if self.own_way == "cli":  # 1.10: as Withdraw: Copilot CLI cannot cut the chat, so neither the files nor the chat go back
            raise Refused("cli")
        plan = job.plan or {}
        link.unsubscribe(chat)
        full = link.subscribe(chat)
        with self.lock:
            held["state"] = ahp.trimmed(full)
        if full.get("activeTurn"):
            raise Refused("not-idle")
        turns = [turn for turn in full.get("turns") or [] if isinstance(turn, dict)]
        index = turn_at(turns, plan.get("at"))
        if index is None:
            raise Refused("rewind-turn")
        message = turns[index].get("message") if isinstance(turns[index].get("message"), dict) else {}
        job.result = {"turns": len(turns) - index, "text": str(message.get("text") or ""), "files": [str(item["label"]) for item in message.get("attachments") or [] if isinstance(item, dict) and item.get("label")]}
        if plan.get("dry"):
            return
        job.result["changed"] = plan["restore"]() if callable(plan.get("restore")) else {}
        action: Dict[str, Any] = {"type": "chat/truncated"}
        if index > 0:
            action["turnId"] = turns[index - 1].get("id")
        link.dispatch(chat, action)
        ahp.reduce_chat(full, action)
        with self.lock:
            held["state"] = ahp.trimmed(full)
            held["rev"] = held.get("rev", 0) + 1
            self.dirty = True

    def _again(self, link: ahp.Connection, job: Job, chat: str, held: Dict[str, Any]) -> None:
        """Try again (`resume`): the last turn ended in an error the host can retry, and it runs again. Take back (`unqueue`): one queued message leaves the queue, and its words come back.
        Both act only on what the chat holds now; anything else is refused."""
        with self.lock:
            if job.kind == "resume":
                turn = ahp.resumable_turn(held["state"])
                if not turn:
                    raise Refused("no-retry")
                action: Dict[str, Any] = {"type": "chat/turnResume", "turnId": turn}
                job.result = {"chat": chat, "turn": turn}
            else:
                ident = str((job.plan or {}).get("id") or "")
                found = next((item for item in ahp.queued(held["state"]) if item["id"] == ident), None)
                if found is None:
                    raise Refused("queue-gone")
                action = {"type": "chat/pendingMessageRemoved", "kind": "queued", "id": ident}
                job.result = {"chat": chat, "text": found["text"]}
        link.dispatch(chat, action)
        with self.lock:
            ahp.reduce_chat(held["state"], action)
            held["rev"] = held.get("rev", 0) + 1
            self.dirty = True

    def _respond(self, link: ahp.Connection, job: Job, binding: Dict[str, Any]) -> None:
        """Allow, deny or answer one waiting item of the chat of a task. The session is read again from the host first, and the item must be there, in this chat, and be what the page
        showed (the same `digest`): else nothing is sent. The person confirms one `toolCallId` (or one request), never whatever is pending."""
        plan = job.plan or {}
        if str(plan.get("id") or "").startswith(chatask.SUB):
            return self._respond_sub(link, job, binding)
        with self.lock:
            held = self.sess.get(binding["session"])
            channel = held["channel"] if held else ""
            subs = {target["chat"] for target in self._sub_targets(binding)}
        if held is None or not channel:
            raise Refused("ask-gone")  # the session of the chat could not be read: nothing is answered blind
        try:
            link.unsubscribe(channel)
        except ahp.ConnectionClosed:
            raise
        except ahp.AhpError:
            pass
        fresh = ahp.trimmed_session(link.subscribe(channel))
        with self.lock:
            carry_marks(held.get("state"), fresh)
            held["state"] = fresh
            self._caught_up(link, channel, fresh, session=True)
            self._stamp(held)
        item = chatask.find(fresh["inputNeeded"], str(plan.get("id") or ""))
        if item is None or item.get("chat") not in ({binding["chat"]} | subs):
            raise Refused("ask-gone")
        view = chatask.shown(item)
        wanted = "confirm" if job.kind == "confirm" else "question"
        if view is None or view["kind"] != wanted or view["digest"] != plan.get("digest") or view.get("tool_call_id", view.get("request_id")) != plan.get("key"):
            raise Refused("ask-changed")
        if job.kind == "confirm":
            actions, line = [chatask.confirm_action(item, bool(plan.get("approved")))], ""
        else:
            actions, line = chatask.answer_actions(item, plan.get("answers"))  # AnswerError: nothing has been sent yet
        if job.cancelled:
            raise Refused("timeout")
        for action in actions:
            link.dispatch(item["chat"], action)
        with self.lock:
            ahp.reduce_session(held["state"], {"type": "session/inputNeededRemoved", "id": item["id"]})  # the host pushes the same; the page need not show it again
            self._stamp(held)
            held["answered_at"] = time.monotonic()  # the host may still say "input" for a moment: `_reread_waiting` leaves the session alone for REREAD_AFTER_ANSWER
            known = self.sessions.get(binding["session"])
            self.dirty = True
            title = str((known or {}).get("title") or binding.get("title") or "")
        job.result = {"chat": binding["chat"], "title": title, "view": view, "line": line}

    def _say(self, link: ahp.Connection, job: Job, binding: Dict[str, Any]) -> None:
        """1.8.4: the person writes while the agent waits for the answer to its question. The session is read again; the questions of this chat are all skipped, then the words go in as a steering
        message (a steer alone does not unblock a waiting question: measured in 1.8.3). A confirmation of the chat waiting makes it `confirm-waits`; no question makes it `ask-gone`: nothing is sent."""
        with self.lock:
            held = self.sess.get(binding["session"])
            channel = held["channel"] if held else ""
        if held is None or not channel:
            raise Refused("ask-gone")
        try:
            link.unsubscribe(channel)
        except ahp.ConnectionClosed:
            raise
        except ahp.AhpError:
            pass
        fresh = ahp.trimmed_session(link.subscribe(channel))
        with self.lock:
            carry_marks(held.get("state"), fresh)
            held["state"] = fresh
            self._caught_up(link, channel, fresh, session=True)
            self._stamp(held)
        mine = [item for item in fresh.get("inputNeeded") or [] if isinstance(item, dict) and item.get("chat") == binding["chat"]]
        if any(item.get("kind") == chatask.CONFIRM for item in mine):
            raise Refused("confirm-waits")
        asks = [item for item in mine if item.get("kind") == chatask.CHAT_INPUT and isinstance(item.get("request"), dict) and item["request"].get("id")]
        if not asks:
            raise Refused("ask-gone")
        actions = [action for item in asks for action in chatask.skip_actions(item)]
        message: Dict[str, Any] = {"text": job.text, "origin": {"kind": "user"}}
        if job.model:
            message["model"] = job.model
        if job.attachments:
            message["attachments"] = job.attachments
        steer = {"type": "chat/pendingMessageSet", "kind": "steering", "id": str(uuid.uuid4()), "message": message}
        if job.cancelled:
            raise Refused("timeout")
        for action in actions:
            link.dispatch(binding["chat"], action)  # a failure here goes up before the words: they are not sent
        link.dispatch(binding["chat"], steer)
        with self.lock:
            for item in asks:
                ahp.reduce_session(held["state"], {"type": "session/inputNeededRemoved", "id": item["id"]})
            self._stamp(held)
            held["answered_at"] = time.monotonic()
            known = self.sessions.get(binding["session"])
            self.dirty = True
            title = str((known or {}).get("title") or binding.get("title") or "")
        titles = [chatask.one_line(question.get("title") or question.get("message") or question.get("id"), 80) for item in asks for question in item["request"].get("questions") or [] if isinstance(question, dict)]
        job.result = {"chat": binding["chat"], "title": title, "skipped": titles[:10], "text": job.text}

    def _entries(self, hinted: bool = False) -> List[Dict[str, Any]]:
        """The open tasks, from their files. `hinted` (the look every few seconds only): the folders come from `open_hint`; a question about one task (`_recheck`) lists the folders, so a task made a moment ago is there."""
        out = []
        hint = None
        if hinted and self.open_view is not None:
            try:
                view = self.open_view()
            except Exception:  # noqa: BLE001 - a helper: the files are read as before
                view = None
            if view is not None:
                return self._entries_viewed(view)
        if hinted and self.open_hint is not None:
            try:
                hint = self.open_hint()
            except Exception:  # noqa: BLE001 - a helper: the folders are listed as before
                hint = None
        for task in (tasks.folders(self.root) if hint is None else hint):  # 1.9.x: the closed tasks are not read every few seconds; the file of each open one still is (a row has no `chat` of the task.json)
            data = tasks.read(self.root, task)
            if data and data.get("status") == "open":
                out.append({"task": task, "name": data.get("name") or task_ops.name_of(task), "session_id": str(data.get("session_id") or ""), "held": tasklife.held(self.root, data), "chat": data.get("chat"), "autorun": autorun.is_on(data)})
        return out

    def _entries_viewed(self, view: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """1.9.x, with the hub: the open tasks of `_entries`, from the hub's rows. A task's file is read only when the hub says it may have changed since the last look (its `mark` moved), or its session id or name is not what
        the last read saw; the entry of the last read serves otherwise. `held` is asked of the session's state file only for tasks that share a session id (that is all `chatlink.decide` uses it for). The mark is taken before the
        file is read, so a change during the read is read again at the next look. A hand edit moves the mark at the hub's slow look of the file."""
        sharing: Dict[str, int] = {}
        for item in view:
            if item.get("session_id"):
                sharing[item["session_id"]] = sharing.get(item["session_id"], 0) + 1
        out: List[Dict[str, Any]] = []
        memo: Dict[str, Tuple[Tuple[Any, str, str], Dict[str, Any]]] = {}
        for item in view:
            task, session = str(item["task"]), str(item.get("session_id") or "")
            key = (item.get("mark"), session, str(item.get("name") or ""))
            data = None
            kept = self._memo.get(task)
            if kept is not None and key[0] is not None and kept[0] == key:
                entry = dict(kept[1])
                memo[task] = kept
            else:
                data = tasks.read(self.root, task)
                if not data or data.get("status") != "open":
                    continue
                entry = {"task": task, "name": data.get("name") or task_ops.name_of(task), "session_id": str(data.get("session_id") or ""), "held": False, "chat": data.get("chat"), "autorun": autorun.is_on(data)}
                if key[0] is not None and entry["session_id"] == session:
                    memo[task] = (key, dict(entry))
            if entry["session_id"] and sharing.get(entry["session_id"], 0) > 1:
                entry["held"] = tasklife.held(self.root, data or tasks.read(self.root, task) or {})
            out.append(entry)
        self._memo = memo
        return out

    def _written(self, task: str) -> None:
        callback = self.on_written
        if callback is not None:
            try:
                callback(task)
            except Exception:  # noqa: BLE001 - a note to the board; the look goes on
                pass

    def forget_entry(self, task: str) -> None:
        """The look wrote this task's task.json (or the board did, for the binding): the entry of the last read is not believed any more."""
        self._memo.pop(str(task), None)

    def _look(self, link: ahp.Connection) -> None:
        """Read the tasks, read the chats that are still unknown, bind, and subscribe to the bound chats (and let go of the others)."""
        entries = self._entries(hinted=True)
        self.running = frozenset(entry["task"] for entry in entries if entry.get("autorun"))
        self._adopt(link, entries)
        with self.lock:
            sessions = dict(self.sessions)
            wanted = chatlink.wants_scan(entries, sessions, self.sdk, chatlink.decide(entries, sessions, self.sdk))  # from the tasks as they are now, not the binding of the last look
        if wanted:
            self._scan(link, sessions)
        with self.lock:
            found = chatlink.decide(entries, sessions, self.sdk)
            self.bound = {task: binding for task, (binding, _why) in found.items() if binding}
            self.unbound = {task: why for task, (binding, why) in found.items() if not binding}
        if self.persist:
            for entry in entries:
                binding, _why = found[entry["task"]]
                if binding is not None or (entry.get("chat") or {}).get("how") != "board":
                    if chatlink.same(entry.get("chat"), binding):
                        continue  # what `keep` would find on a fresh read of the file (1.9.x: no read to learn that)
                    if chatlink.keep(self.root, entry["task"], binding):
                        self.forget_entry(entry["task"])
                        self._written(entry["task"])
        self._subscribe(link)

    def _adopt(self, link: ahp.Connection, entries: List[Dict[str, Any]]) -> None:
        """A chat the board made is bound to its task as soon as the agent has made the task (an open task of that name): `chat.how = "board"`, and the model of the dialog on the task, so that
        the next messages carry it. The first message goes to `.task/sent.jsonl` and the history. A chat whose task never came is let go after `chatnew.KEEP_PENDING`; the SDK binding (the
        session id of the task, found in the chat) still works for it."""
        with self.lock:
            waiting = list(self.created)
        if not waiting:
            return
        by_name = {str(entry.get("name") or ""): entry for entry in entries}
        for made in waiting:
            if not made.get("chat"):  # 1.8.7: VS Code has not made it yet (or the connection went): it is waited for, with no limit
                continue
            entry = by_name.get(made["name"])
            if entry is None:
                if time.monotonic() - made["clock"] > chatnew.KEEP_PENDING:
                    self._forget(made)
                continue
            sdk = self.sdk.get(made["session"]) or set()
            if entry.get("session_id") and sdk and entry["session_id"] not in sdk:
                self._forget(made)  # a task of that name, made in another chat: not ours
                continue
            if not self.persist:
                continue
            found = chatlink.adopt(self.root, entry["task"], made)
            if found is None:
                continue
            try:  # 1.9.2 (N2): the choices of the New task form are normally put on the task by `task new` itself; a file still there means the task was made another way (`task open`): they are put on it now
                name = str(entry.get("name") or "")
                ids = [str(entry["session_id"])] if entry.get("session_id") else sorted(sdk)
                run = tasklife.kept_run(self.root, name)
                marked = run is None or bool(ids) and all([tasklife.mark_run(self.root, name, sid, run) for sid in ids])  # noqa: C419 - every id is marked
                chosen = tasklife.take_start(self.root, name) if marked else None  # an unattended run keeps its file for `task new` until its session has the mark
                if chosen:
                    chosen.pop("unattended", None)
                    if run:
                        tasklife.note_run(self.root, entry["task"], run)
                if chosen:
                    tasklife.apply_start(self.root, entry["task"], chosen)
            except Exception:  # noqa: BLE001 - the binding is made; the choices are then left to the person on the task page
                pass
            entry["chat"] = found
            self.forget_entry(entry["task"])
            self._forget(made)
            self._name_chat(link, made["chat"], str(entry.get("name") or ""))
            try:
                chatsend.record(self.root, entry["task"], {"at": utc_now(), "task": entry["task"], "kind": "create", "chat": made["chat"], "text": made["text"], "lang": made["lang"],
                                                           "source": made["source"], "model": made["model"] or {}, "permission": made["permission"], "files": made.get("files") or []})
                with task_ops.locked(self.root, entry["task"]) as data:
                    task_ops.note(data, "create", chatsend.summary(made["text"]))
            except Exception:  # noqa: BLE001 - the binding is made; a missing line of history must not undo it
                pass
            if made.get("then"):
                with self.lock:
                    self.follow[entry["task"]] = {"text": made["then"], "model": made["model"], "chat": made["chat"], "clock": time.monotonic()}

    @staticmethod
    def _name_chat(link: ahp.Connection, chat: str, name: str) -> None:
        """A chat the board made for a task takes the task's name as its title, so the person finds it in VS Code (1.6.99). The host keeps a title a client set and makes none over it.
        A chat a person made in VS Code keeps the title it has."""
        if not name:
            return
        try:
            link.dispatch(chat, {"type": "session/titleChanged", "title": name[:120]})
        except ahp.ConnectionClosed:
            raise
        except ahp.AhpError:
            pass  # a title is a help, not the binding

    def _forget(self, made: Dict[str, Any]) -> None:
        with self.lock:
            self.created = [item for item in self.created if item is not made]

    def _ids_file(self) -> Path:
        from core.paths import runtime_dir
        return runtime_dir(self.root) / CHAT_IDS

    def _load_scanned(self) -> None:
        """(1.9.x) What earlier reads of old chats found: the Copilot session ids of each chat, as of its `modifiedAt`. A chat that has not changed since is not read again after a board
        start: on the work PC each read made the host resume the session (11-15 s), and a start read about 15 of them while the guard waited. A file that cannot be read: read them again."""
        if not self.persist:
            return
        try:
            import json
            data = json.loads(self._ids_file().read_text(encoding="utf-8"))
            chats = data.get("chats") if isinstance(data, dict) else None
        except (OSError, ValueError):
            return
        with self.lock:
            for resource, item in (chats or {}).items():
                if isinstance(item, dict) and isinstance(item.get("at"), str) and isinstance(item.get("ids"), list) and resource not in self.scanned:
                    self.scanned[resource] = item["at"]
                    self.sdk[resource] = {str(one) for one in item["ids"] if isinstance(one, str) and one}

    def _save_scanned(self, sessions: Dict[str, Dict[str, Any]]) -> None:
        if not self.persist:
            return
        with self.lock:
            chats = {resource: {"at": at, "ids": sorted(self.sdk.get(resource) or ())} for resource, at in self.scanned.items() if resource in sessions}
        try:
            from core.state import atomic_write
            atomic_write(self._ids_file(), {"chats": chats}, compact=True)
        except OSError:
            pass  # a help for the next start, not the link's trouble

    def _scan(self, link: ahp.Connection, sessions: Dict[str, Dict[str, Any]]) -> None:
        """Read chats for their Copilot ids, when a task needs one (`chatlink.wants_scan`). A chat with no id is read again when it changed, or every `RESCAN_BUSY` while it is at work:
        a chat read before its first model call has no id yet, and the host may change its `modifiedAt` only when the turn ends (1.6.111). 1.9.2 (final): a chat whose id is known is never read here (see below); AHP has no
        read-only call, so every read is a subscribe, and the subscribe of a chat the board let go makes the host resume its session."""
        now = time.monotonic()
        wanted = sorted(sessions.values(), key=lambda item: str(item.get("modifiedAt") or ""), reverse=True)[:SCAN_MAX]
        todo = []
        for item in wanted:
            resource = item["resource"]
            if item.get("defaultChat") in self.chats or not item.get("defaultChat"):
                continue  # a chat held here is left alone: the unsubscribe below would end its updates, and nothing would subscribe it again
            if resource not in self.scanned:
                if self.sdk.get(resource):
                    self.scanned[resource] = str(item.get("modifiedAt") or "")  # 1.9.2 (final): its Copilot id is known (a chat the board let go, or one an earlier start read): reading it would only make the host resume its whole session and start an extension, and the unsubscribe would end it again
                    continue
                todo.append(item)
            elif not self.sdk.get(resource) and (self.scanned[resource] != item.get("modifiedAt")
                                                 or (ahp.status_name(item.get("status")) in ("busy", "input") and resource in self.read_at and now - self.read_at[resource] >= RESCAN_BUSY)):
                todo.append(item)
        for item in todo[:SCAN_PER_TURN]:
            resource, chat = item["resource"], item["defaultChat"]
            try:
                with self._take_lock(chat):  # 1.9.2 (P2b): not while a send or a look takes the same chat (the unsubscribe would end its subscription)
                    with self.lock:
                        if chat in self.chats:
                            continue
                    ids = ahp.sdk_ids(link.subscribe(chat))
                    link.unsubscribe(chat)
                self.read_at[resource] = time.monotonic()
            except ahp.ConnectionClosed:
                raise
            except ahp.AhpError:
                ids = set()  # this chat cannot be opened now: it is not read again until it changes
                self.read_at.pop(resource, None)
            with self.lock:
                self.sdk[resource] = ids
                self.scanned[resource] = str(item.get("modifiedAt") or "")
                before = self._stamp_of(chat, item) or 0.0  # 1.9.3 (D2): the last use as `_in_use` sees it, not the raw stamp (a stamp of the host's own, taken as the last use, made the chat count as used just now: the loop)
                self.let_go_log.pop(chat, None)  # the read resumed the session and its unsubscribe released it again: the exit of that extension is the board's doing, like a let-go (`_note_let_go`)
                self.let_go_log[chat] = {"ids": sorted({self._tail(resource)} | ids), "at": time.time(), "back": 0.0, "before": before, "chat": chat, "session": resource}
                while len(self.let_go_log) > LETGO_KEEP:
                    self.let_go_log.pop(next(iter(self.let_go_log)))
            self.dirty = True
        if todo:
            self._save_scanned(sessions)
            if self.persist:
                self._reclaim_save()

    def _respond_sub(self, link: ahp.Connection, job: Job, binding: Dict[str, Any]) -> None:
        """Allow or deny a tool call that waits in the chat of a running subagent (1.8). The chat is read again from the host; the call must still be pending there, the call of the subagent must still run
        in the chat of the task, and it must be what the page showed. The decision goes to the subagent's chat, not to the chat of the task."""
        plan = job.plan or {}
        parts = str(plan.get("id") or "").split("|")
        chat = parts[1] if len(parts) == 3 else ""
        with self.lock:
            target = next((item for item in self._sub_targets(binding) if item["chat"] == chat), None)
        if target is None or job.kind != "confirm":
            raise Refused("ask-gone")
        try:
            link.unsubscribe(chat)
        except ahp.ConnectionClosed:
            raise
        except ahp.AhpError:
            pass
        fresh = ahp.trimmed(link.subscribe(chat))
        with self.lock:
            cached = self.chats.get(chat)
            if cached is None:
                cached = self.chats[chat] = {"state": fresh, "tool_at": ""}
            cached["state"] = fresh
            self._caught_up(link, chat, fresh)
            cached["rev"] = cached.get("rev", 0) + 1
        item = chatask.sub_item(chat, target["agent"], fresh)
        if item is None or item["id"] != plan.get("id"):
            raise Refused("ask-gone")
        view = chatask.shown(item)
        if view is None or view["kind"] != "confirm" or view["digest"] != plan.get("digest") or view["tool_call_id"] != plan.get("key"):
            raise Refused("ask-changed")
        if job.cancelled:
            raise Refused("timeout")
        link.dispatch(chat, chatask.confirm_action(item, bool(plan.get("approved"))))
        with self.lock:
            for call in self._running_calls(cached["state"]):
                if call.get("toolCallId") == view["tool_call_id"]:
                    call["status"] = ("completed" if plan.get("approved") else "cancelled") if view.get("stage") == "result" else "running" if plan.get("approved") else "failed"  # the card goes at once; the host pushes the same
            self.sub_seen.pop(item["id"], None)
            self.dirty = True
            known = self.sessions.get(binding["session"])
            title = str((known or {}).get("title") or binding.get("title") or "")
        job.result = {"chat": chat, "title": title, "view": view, "line": ""}

    def ext_slots(self) -> int:
        try:
            value = (config.policy_or_empty(self.root, "task").get("board") or {}).get("extension_slots", EXT_SLOTS)
            return max(0, int(value))
        except Exception:  # noqa: BLE001 - a setting that cannot be read is the default
            return EXT_SLOTS

    def _ext_slot(self, made: Optional[Dict[str, Any]], resource: str) -> None:
        """ext-startup: before a new chat is made, wait while EXT_SLOTS (`ext_slots`) others are still starting their extension: on a slow PC many extension processes at once
        start slower, and one that is not up 30 s after its launch is dropped by Copilot (the chat then runs without the harness). The row says it waits (`queued`: how many before it).
        Runs on the chat's own thread (`_do_alone`). No guard, or no limit: nothing. After EXT_QUEUE_MAX it goes anyway."""
        slots = self.ext_slots() if self.presence_of is not None else 0
        if not slots:
            return
        began = time.monotonic()
        while True:
            with self.lock:
                now = time.monotonic()
                for session, (since, chat) in list(self.ext_starting.items()):
                    if now - since > pace.scaled(EXT_START_MAX):
                        self.ext_starting.pop(session, None)
                        continue
                    made_chat = next((str(item.get("chat") or "") for item in self.created if item.get("session") == session), chat)
                    if self._presence_locked(session, made_chat).get("state") == "connected":
                        self.ext_starting.pop(session, None)
                before = len(self.ext_starting)
                if before < slots or now - began > pace.scaled(EXT_QUEUE_MAX) or self.stop_flag.is_set():
                    self.ext_starting[resource] = (now, "")
                    if made is not None and made.get("queued"):
                        made.pop("queued", None)
                        self.dirty = True
                    return
                if made is not None and made.get("queued") != before:
                    made["queued"] = before
                    self.dirty = True
            time.sleep(pace.scaled(0.5))

    def idle_after(self) -> float:
        """chat-reclaim: seconds after which a bound chat nobody uses is let go; 0: never."""
        try:
            value = (config.policy_or_empty(self.root, "task").get("board") or {}).get("chat_idle_minutes", CHAT_IDLE_MINUTES)
            return max(0.0, float(value)) * 60.0
        except Exception:  # noqa: BLE001 - a setting that cannot be read is the default
            return CHAT_IDLE_MINUTES * 60.0

    def spare_count(self) -> int:
        """1.9.2 (final): how many idle chats the board keeps subscribed besides the chats in use (policy task.json board.chat_spare, `CHAT_SPARE` by default, 0 to 20). A value that is not a whole number in range is the default."""
        try:
            value = (config.policy_or_empty(self.root, "task").get("board") or {}).get("chat_spare", CHAT_SPARE)
            if isinstance(value, bool) or (isinstance(value, float) and value != int(value)):
                return CHAT_SPARE
            number = int(value)
            return number if 0 <= number <= CHAT_SPARE_MAX else CHAT_SPARE
        except Exception:  # noqa: BLE001 - a setting that cannot be read is the default
            return CHAT_SPARE

    def _last_use(self, task: str, binding: Dict[str, Any], now: float, wall: float) -> float:
        """(under the lock) 1.9.2 (final): epoch seconds the bound chat of `task` was last in use: the board's last sight of it at work or a send, or the host's record of its last turn (`modifiedAt`); 0 when neither is known."""
        seen = 0.0
        if task in self.used_at:
            seen = wall - (now - self.used_at[task])
        changed = self._stamp_of(str(binding.get("chat") or ""), self.sessions.get(binding.get("session", "")) or {})
        return max(seen, changed or 0.0)

    def _spare(self, live: Dict[str, Dict[str, Any]], waiting: Set[str], now: float, wall: float, keep: Set[str]) -> Dict[str, Dict[str, Any]]:
        """(under the lock) 1.9.2 (final): of the bound chats that are idle (not in `live`) and held here now, those the board keeps subscribed: `spare_count()` of them, the ones that wait for the person first (the host's list says
        `input`: a question or a held call is open; then the tasks the board's rows say wait for the person: `waiting`, folders), the most recently used first within each. The rest is let go, the least recently used first. A chat that is not held is not taken for this: it is taken back when it is used, not
        for a place in the list (that would start its extension for nothing). `keep`: chats the board holds for another reason (a chat just made, the super chat): not counted."""
        room = self.spare_count()
        if not room:
            return {}
        idle = [(task, binding) for task, binding in self.bound.items()
                if binding.get("chat") and task not in live and binding["chat"] in self.chats and binding["chat"] not in keep]

        def order(item: Tuple[str, Dict[str, Any]]) -> Tuple[int, float]:
            task, binding = item
            asks = ahp.status_name((self.sessions.get(binding.get("session", "")) or {}).get("status")) == "input"  # a question or a held call is open: the turn is not over
            return (0 if asks else 1 if task in waiting else 2, -self._last_use(task, binding, now, wall))

        idle.sort(key=order)
        return {task: binding for task, binding in idle[:room]}

    def _in_use(self, task: str, binding: Dict[str, Any], now: float, wall: float, idle: float) -> bool:
        """(under the lock) chat-reclaim: whether the bound chat of `task` is in use: its session runs a turn (the host says so in the list, with no subscription), the board just sent to it,
        or its last turn (the session's `modifiedAt`, which the host sets when a turn ends) or the board's last sight of it in use is younger than `idle`. After a board start nothing but the
        host's own record counts, so only the chats used lately come back. 1.9.2 (P2): an open task page is not use (the page reads the rested copy and the files), and a chat that waits for
        the person is not use either: when it is not one of the `CHAT_SPARE` kept (`_spare`) it is let go, and taken back when the person answers (`_retake`); the board keeps its session's subscription while the
        list says it waits (`_subscribe`), so the question is still shown. 1.9.3 (D10): it keeps the one it holds, and never subscribes the session of a let-go chat by itself."""
        if not idle:
            return True
        summary = self.sessions.get(binding.get("session", "")) or {}
        if ahp.status_name(summary.get("status")) == "busy" or binding.get("chat") in self.just_sent:
            self.used_at[task] = now
            return True
        if now - self.used_at.get(task, -1e18) < idle:
            return True
        changed = self._stamp_of(str(binding.get("chat") or ""), summary)
        return changed is None or wall - changed < idle  # a session the host gives no time for is kept: its age is not known

    def _stamp_of(self, chat: str, summary: Dict[str, Any]) -> Optional[float]:
        """(under the lock) the last use of a chat by the host's record: the session's `modifiedAt`, except a stamp the host put on it by itself, which is no use: right after our let-go or read (it stamps the session when it evicts it), right after our take back (it
        stamps it when it resumes it), and at its own start (it stamps every session it restores): then the stamp the chat had before counts (`before` of its let-go, or 0 at the host's start). 1.9.3 (D2): the take back and the host's start are new, and
        `before` is kept as what this gives, never the raw stamp: a raw stamp that was a take back's own made the next let-go write a young `before`, the chat counted as used just now, was taken back, and so on (lab 2026-12-04: 47 resumes in 5 minutes
        after a restart of the board and the host). None: the host gives no time."""
        changed = _wall_of(summary.get("modifiedAt"))
        if changed is None:
            return None
        gone = self.let_go_log.get(chat)
        if gone is not None:
            for key in ("at", "back"):
                start = gone.get(key) or 0.0
                if start and start - 1.0 <= changed <= start + LETGO_QUIET:
                    return gone.get("before") or 0.0
        if self.host_born and self.host_born - HOST_BORN_BEFORE <= changed <= self.host_born + HOST_BORN_AFTER:
            return 0.0
        return changed

    def _waiting_tasks(self) -> Set[str]:
        """1.9.2 (final): the folders of the tasks the board's rows say wait for the person (the board gives `waits_of`); empty without it. Asked outside the lock: it reads the hub."""
        found = self.waits_of
        if found is None:
            return set()
        try:
            return {str(task) for task in found()}
        except Exception:  # noqa: BLE001 - a help for the order of the spare chats
            return set()

    def _subscribe(self, link: ahp.Connection) -> None:
        waits = self._waiting_tasks()
        with self.lock:
            now, wall, idle = time.monotonic(), time.time(), self.idle_after()
            live = {task: binding for task, binding in self.bound.items() if binding.get("chat") and self._in_use(task, binding, now, wall, idle)}
            wanted = {binding["chat"]: binding["session"] for binding in live.values()}
            wanted.update({item["chat"]: item["session"] for item in self.created if item.get("chat")})  # a chat the board just made stays subscribed until its task is bound
            if self.super_chat:
                wanted[self.super_chat["chat"]] = self.super_chat["session"]  # 1.8.1: the super agent chat, so its replies are read from the cache
            if self.super_spare:
                wanted[self.super_spare["chat"]] = self.super_spare["session"]  # 1.9.20: its standby: never let go by chat-reclaim
            if self._help_wanted():
                wanted[self.help_chat["chat"]] = self.help_chat["session"]  # 1.9.8: the Help chat, only while an answer runs and the page asks
            kept_for_other = set(wanted)
            spare = self._spare(live, waits, now, wall, kept_for_other) if idle else {}  # 1.9.2 (final): the idle chats held now that stay: the newest few, the ones that wait for the person first
            wanted.update({binding["chat"]: binding["session"] for binding in spare.values()})
            self.spare_held = len(spare)
            live = {**live, **spare}  # the subagents of a kept chat are followed as before
            wanted.update({sub["chat"]: binding["session"] for binding in live.values() for sub in self._subs_of(binding)})  # what its subagents do (1.6.105)
            wanted.update({target["chat"]: binding["session"] for binding in live.values() for target in self._sub_targets(binding)})  # 1.8: the chat of a subagent whose call runs: for its confirmations
            resting = {binding["chat"] for binding in self.bound.values() if binding.get("chat")} - set(wanted)  # bound but idle: let go, the rows still show what it was
            waiting = {binding["session"] for binding in self.bound.values() if binding.get("chat") in resting and binding["session"] in self.sess and ahp.status_name((self.sessions.get(binding["session"]) or {}).get("status")) == "input"}  # 1.9.2 (P2): a let-go chat whose session waits for the person keeps the session channel it holds (its question is shown); the host cannot release a session with an open turn anyway. 1.9.3 (D10): only one the board holds already: a subscribe of a session the host released (its list may say `input` a while after the turn ended) makes the host resume it and start its extension, and the unsubscribe after it ends it again; the person's answer takes it back (`_retake`)
            have = set(self.chats)
            resumed = {binding["chat"]: binding["session"] for binding in live.values()} if idle else {}  # bound chats taken back; a chat the board just made, the super chat and subagents go at once
            resumed = {chat: session for chat, session in resumed.items() if chat not in have and chat not in {item.get("chat") for item in self.created}}
        for chat in have - set(wanted):
            try:
                _let_go(link, chat)
            except ahp.ConnectionClosed:
                raise
            except ahp.AhpError:
                pass
            with self.lock:
                kept = self.chats.pop(chat, None)
                if chat in resting and kept is not None:
                    self.rested[chat] = kept
                    self._note_let_go(chat, kept)
                self.sub_seen = {key: when for key, when in self.sub_seen.items() if key.split("|")[1:2] != [chat]}
        if self.persist and have - set(wanted):
            self._reclaim_save()
        room = self._resume_room(set(resumed.values()))
        for chat in set(wanted) - have:
            if chat in resumed and resumed[chat] not in room:
                continue  # its session waits for a slot: a later look takes it
            try:
                _held, full = self._take_chat(link, chat)
            except ahp.ConnectionClosed:
                raise
            except ahp.AhpError:
                continue
            if full is None:
                continue  # another thread (a send) took it a moment ago
            with self.lock:
                owner = self._stream_task(chat) if self.persist else None
            if owner is not None:  # 1.8.x: the finished turns of this chat that the task's stream does not hold yet (the file work is done outside the lock)
                try:
                    self.stream_lost += chatstream.append(self.root, owner[0], chatstream.backfill(full, chat, chatstream.known(self.root, owner[0]).get(chat, set()), owner[1]))
                except Exception:  # as in `_notice`: never in the way of the chat
                    self.stream_lost += 1
        with self.lock:
            held = set(self.chats)
            self.rested = {chat: kept for chat, kept in self.rested.items() if chat in resting}  # a chat no task is bound to any more is not shown: forgotten
        sessions = {session for chat, session in wanted.items() if chat in held} | waiting
        self._subscribe_sessions(link, sessions)
        self._reread_waiting(link, sessions)
        self._reclaim_look()

    def _note_let_go(self, chat: str, kept: Dict[str, Any]) -> None:
        """(under the lock) 1.9.2 (final): the board let this bound chat go. Its Copilot ids are kept in `sdk` (the cache that held them is gone: without them a read of old chats (`_scan`) would subscribe the chat again, only to find its id,
        and the host would resume its whole session for that) and in `let_go_log`: the host releases the session soon, its extension process ends, and that exit is no error."""
        binding = next((item for item in self.bound.values() if item.get("chat") == chat), None)
        if binding is None:
            return
        found = ahp.sdk_ids(kept["state"]) if isinstance(kept.get("state"), dict) else set()
        if found:
            self.sdk.setdefault(binding["session"], set()).update(found)
        before = self._stamp_of(chat, self.sessions.get(binding["session"]) or {}) or 0.0  # 1.9.3 (D2): the last use as `_in_use` sees it (see `_scan`)
        self.let_go_log.pop(chat, None)
        self.let_go_log[chat] = {"ids": sorted(self._ids_of(binding["session"], chat)), "at": time.time(), "back": 0.0, "before": before, "chat": chat, "session": binding["session"]}
        while len(self.let_go_log) > LETGO_KEEP:
            self.let_go_log.pop(next(iter(self.let_go_log)))

    def _reclaim_save(self) -> None:
        """1.9.2 (final): `RECLAIM_FILE`, as the last look of `_reclaim_look` found it, with what the board let go (`let_go`: the Copilot ids of the chat, when it was let go, when it was taken back or 0), for `harness doctor`: the exit of an
        extension after its chat was let go is no warning there either. Never raises."""
        try:
            from core.paths import runtime_dir
            from core.state import atomic_write
            with self.lock:
                doc = {"unwanted": 0, "over": [], **self.reclaim_doc, "pid": os.getpid(), "at": time.time(),
                       "let_go": [dict(item) for item in self.let_go_log.values()], "spare": self.spare_held}
            atomic_write(runtime_dir(self.root) / RECLAIM_FILE, doc, compact=True)
        except Exception:  # noqa: BLE001 - a help for `harness doctor`; never in the way of the link
            pass

    def _load_let_go(self) -> None:
        """1.9.3 (D2): what the last run of the board let go (`let_go` of `RECLAIM_FILE`: chat, ids, when, when taken back, the last use before) is known again after a start: without it a restart forgot the `before` of every let-go chat, and the stamps the host puts on a
        session (its start, a resume, an evict) counted as use. Only what this run does not know yet, and only rows of the right shape. Never raises."""
        if not self.persist:
            return
        try:
            from core.paths import runtime_dir
            rows = json.loads((runtime_dir(self.root) / RECLAIM_FILE).read_text(encoding="utf-8")).get("let_go")
        except (OSError, ValueError, AttributeError):
            return
        number = lambda value: isinstance(value, (int, float)) and not isinstance(value, bool)  # noqa: E731
        with self.lock:
            for row in rows if isinstance(rows, list) else []:
                if isinstance(row, dict) and isinstance(row.get("chat"), str) and row["chat"] and isinstance(row.get("ids"), list) and all(number(row.get(key)) for key in ("at", "back", "before")) and row["chat"] not in self.let_go_log:
                    ids = [str(one) for one in row["ids"] if isinstance(one, str)]
                    self.let_go_log[row["chat"]] = {"ids": ids, "at": float(row["at"]), "back": float(row["back"]), "before": float(row["before"]), "chat": row["chat"]}
                    session = row.get("session")
                    if isinstance(session, str) and session:
                        self.let_go_log[row["chat"]]["session"] = session
                        copilot = {one for one in ids if one != self._tail(session)}
                        if copilot:
                            self.sdk.setdefault(session, set()).update(copilot)  # its Copilot ids are known again: `_scan` does not read the chat for them (a read resumes the session and starts its extension)
            while len(self.let_go_log) > LETGO_KEEP:
                self.let_go_log.pop(next(iter(self.let_go_log)))

    def _load_host_born(self) -> None:
        """1.9.3 (D2): when the agent host the board started began (its record, `started`), when that was not long before this link: it stamps the sessions it restores at its start, and `_stamp_of` does not take those stamps for a use. A host that started long ago (the board
        only restarted) leaves it 0. Never raises."""
        try:
            record = json.loads(agenthost.record_file(self.root).read_text(encoding="utf-8"))
            born = _wall_of(record.get("started")) if isinstance(record, dict) else None
        except Exception:  # noqa: BLE001 - a help for the stamps; without it the stamps are taken as they were
            born = None
        if born is not None and 0 <= time.time() - born <= 600.0:
            self.host_born = self.host_born_seen = born
        elif born is not None and born == self.host_born_seen:
            self.host_born = born  # the same host start as seen young at the first load: a reconnect later keeps it (its restore stamps stay no use)
        else:
            self.host_born = 0.0

    def _take_lock(self, chat: str) -> threading.Lock:
        with self.lock:
            return self.take_locks.setdefault(chat, threading.Lock())

    def _take_chat(self, link: ahp.Connection, chat: str) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
        """1.9.2 (P2b): the cache of a chat the link holds, subscribing it first when it does not (a chat that was let go, or a send that comes first). One thread at a time per chat: the host keeps ONE
        subscription per chat and cancels an older subscribe of the same chat when a newer one arrives ("Subscription cancelled"), which failed the first send to a chat the slow lane was taking
        at the same moment (measured 2026-12-02). A subscribe the host cancels anyway (a thread that does not use this) is made once more. Returns `(cache, snapshot)`; the snapshot is None
        when the chat was held already. Raises what the host says when the second try fails too."""
        with self._take_lock(chat):
            with self.lock:
                held = self.chats.get(chat)
            if held is not None:
                return held, None
            for attempt in range(TAKE_TRIES):
                try:
                    full = link.subscribe(chat)
                    break
                except ahp.ConnectionClosed:
                    raise
                except ahp.AhpError as error:
                    if attempt + 1 >= TAKE_TRIES or "cancelled" not in str(error).lower():
                        raise
                    time.sleep(pace.scaled(0.3))
            state = ahp.trimmed(full)
            held = {"state": state, "tool_at": ""}
            with self.lock:
                self.chats[chat] = held
                self.rested.pop(chat, None)
                gone = self.let_go_log.get(chat)
                if gone is not None and not gone["back"]:
                    gone["back"] = time.time()  # the chat is taken back: an extension that ends from now on is the chat's own
                self._caught_up(link, chat, state)
            return held, full

    def _retake(self, link: ahp.Connection, task: str, binding: Dict[str, Any]) -> None:
        """1.9.2 (P2): the person answers a question or a confirmation of a chat that was let go (or writes to a chat that waits): the chat and its session are taken back first, and it counts as in use from
        now (`used_at`), so the next look does not let it go before the answer went out. A chat held already is left alone."""
        with self.lock:
            self.used_at[task] = time.monotonic()
            have = binding["chat"] in self.chats and binding["session"] in self.sess
        if have:
            return
        self._take_chat(link, binding["chat"])
        with self.lock:
            sessions = set(self.sess)
        self._subscribe_sessions(link, sessions | {binding["session"]})

    def _reclaim_look(self) -> None:
        """1.9.2 (P2): which extension processes does the board hold for a bound chat it does not want? The host releases a session nobody is subscribed to, and its extension process ends; one that stays
        up is a leak (the P2 finding: two idle extensions alive 38 minutes). The extension's presence says which bound chats have one connected (`presence_of`; no judging service, no look). A session whose turn
        is open (the host's list says busy or waiting for the person) is left out: the host cannot release it. A chat the board holds (the spare idle chats, `_spare`) is not looked at: it is wanted. One that stays for RECLAIM_OVER is logged once (`RECLAIM_LOG`); the file `RECLAIM_FILE` says
        what is found now, for `harness doctor`. At most every RECLAIM_EVERY seconds. Never raises."""
        if self.presence_of is None:
            return
        now = time.monotonic()
        if now - self.reclaim_at < RECLAIM_EVERY:
            return
        self.reclaim_at = now
        try:
            found: Dict[str, Dict[str, Any]] = {}
            with self.lock:
                for task, binding in self.bound.items():
                    chat, session = binding.get("chat"), binding.get("session")
                    if not chat or not session or chat in self.chats or ahp.status_name((self.sessions.get(session) or {}).get("status")) in ("busy", "input"):
                        continue
                    for ident in sorted(self._ids_of(session, chat)):
                        present = self.presence_of(ident)
                        if isinstance(present, dict) and present.get("state") == "connected":
                            found[str(present.get("pid") or ident)] = {"task": task, "name": task_ops.name_of(task), "chat": chat}
                for key in list(self.unwanted):
                    if key not in found:
                        self.unwanted.pop(key)
                for key, item in found.items():
                    self.unwanted.setdefault(key, {"since": now, "logged": False, **item})
                over = [(key, item) for key, item in self.unwanted.items() if now - item["since"] >= RECLAIM_OVER]
                fresh = [(key, item) for key, item in over if not item["logged"]]
                for _key, item in fresh:
                    item["logged"] = True
                rows = [{"task": item["task"], "name": item["name"], "chat": item["chat"], "pid": key, "minutes": int((now - item["since"]) / 60)} for key, item in over]
                total = len(self.unwanted)
            if fresh:
                from core.paths import logs_dir
                path = logs_dir(self.root) / RECLAIM_LOG
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("a", encoding="utf-8") as handle:
                    for key, item in fresh:
                        handle.write(json.dumps({"at": utc_now(), "event": "extension-held", "pid": key, "task": item["task"], "name": item["name"], "chat": item["chat"], "after_minutes": int(RECLAIM_OVER / 60)}, sort_keys=True) + "\n")
            kept = (total, len(rows), self.spare_held)
            if kept != self.reclaim_kept or now - self.reclaim_kept_at >= 5 * RECLAIM_EVERY:
                self.reclaim_kept, self.reclaim_kept_at = kept, now
                with self.lock:
                    self.reclaim_doc = {"unwanted": total, "over": rows}
                self._reclaim_save()
        except Exception:  # noqa: BLE001 - a look that helps the person; never in the way of the link
            pass

    def _resume_room(self, sessions: Set[str]) -> Set[str]:
        """chat-reclaim: of the sessions about to be subscribed again (a board start, an idle chat that is used again), those that may go now. Subscribing an evicted session makes the
        host resume it, and its extension starts: they share the slots of new chats (`ext_slots`), so a board start does not start dozens at once. A chat whose session already runs
        a turn goes at once (VS Code resumed it, the extension is up or starting); the others wait for the next look (TASKS_EVERY). No guard, or no limit: all of them."""
        slots = self.ext_slots() if self.presence_of is not None else 0
        if not slots or not sessions:
            return set(sessions)
        with self.lock:
            now = time.monotonic()
            for session, (since, chat) in list(self.ext_starting.items()):
                if now - since > pace.scaled(EXT_START_MAX) or self._presence_locked(session, chat).get("state") == "connected":
                    self.ext_starting.pop(session, None)
            room: Set[str] = set()
            for session in sorted(sessions, key=lambda one: str((self.sessions.get(one) or {}).get("modifiedAt") or ""), reverse=True):
                if ahp.status_name((self.sessions.get(session) or {}).get("status")) in ("busy", "input"):
                    room.add(session)
                elif len(self.ext_starting) < slots:
                    self.ext_starting[session] = (now, "")
                    room.add(session)
        return room

    def _reread_waiting(self, link: ahp.Connection, wanted: Set[str]) -> None:
        """A session whose status says it waits for a person, while we hold no item for it, is read again at once: an action may have come before the session was subscribed. This runs with every look
        (a status change marks the link dirty), so a missed item is found in a turn, not at the next full list."""
        with self.lock:
            stale = [(resource, held["channel"]) for resource, held in self.sess.items()
                     if resource in wanted and held["channel"] and not held["state"].get("inputNeeded")
                     and time.monotonic() - held.get("answered_at", -REREAD_AFTER_ANSWER) >= REREAD_AFTER_ANSWER and ahp.status_name((self.sessions.get(resource) or {}).get("status")) == "input"]
        for resource, channel in stale:
            try:
                state = ahp.trimmed_session(link.subscribe(channel))
            except ahp.ConnectionClosed:
                raise
            except ahp.AhpError:
                continue
            with self.lock:
                held = self.sess.get(resource)
                if held is not None and state.get("inputNeeded"):
                    carry_marks(held.get("state"), state)
                    held["state"] = state
                    self._caught_up(link, channel, state, session=True)
                    self._stamp(held)

    def _subscribe_sessions(self, link: ahp.Connection, wanted: Set[str]) -> None:
        """The sessions of the bound chats are subscribed, for `inputNeeded[]`; the others are let go. A session that cannot be read is noted once (no channel) and not tried again until the link is made anew:
        its chat then shows nothing new, and a person answers in VS Code."""
        with self.lock:
            have = dict(self.sess)
        for resource in set(have) - wanted:
            if have[resource]["channel"]:
                try:
                    _let_go(link, have[resource]["channel"])
                except ahp.ConnectionClosed:
                    raise
                except ahp.AhpError:
                    pass
            with self.lock:
                self.sess.pop(resource, None)
        for resource in wanted - set(have):
            tail = resource.rsplit("/", 1)[-1]
            held: Dict[str, Any] = {"channel": "", "state": {"inputNeeded": []}, "seen": {}}
            for channel in dict.fromkeys([resource, "ahp-session:/" + tail]):  # the host lists a session under one address and takes the other: both are tried
                try:
                    held["state"] = ahp.trimmed_session(link.subscribe(channel))
                    held["channel"] = channel
                    break
                except ahp.ConnectionClosed:
                    raise
                except ahp.AhpError:
                    continue
            with self.lock:
                carry_marks(self.marks.pop(resource, None), held["state"])  # a read after a lost link: what the board knew before it
                self.sess[resource] = held
                if held["channel"]:
                    self._caught_up(link, held["channel"], held["state"], session=True)
                self._stamp(held)
