"""`task board --serve`: the board as a page on this computer only, with buttons that act (M15-4, M15-5).

  task board --serve [--port N] [--all]   a person starts it in a terminal; Ctrl+C stops it

Who may do what:
- Only a person at a terminal starts it (`person`), and the gate refuses an agent that tries. An agent that started it
  would be handed the pairing link.
- It listens on 127.0.0.1 only, and answers only to the Host and Origin of that address (no other web site, no DNS
  rebinding). Every POST needs the header `X-Harness-Board`, which a page of another site cannot send without asking.
- Pause and resume need nothing more: they guard nothing.
- The approvals need the paired browser. A code is made in memory only (at start, by Pair this browser through
  `/api/reopen`, or Enter in a terminal board); the server opens the browser at `/#pair=<code>` and the page trades the
  code for a cookie (HttpOnly, SameSite=Strict, 30 days). A code works once, within 10 minutes. The cookie's token is
  kept as a fingerprint only, in the guardrail home (`boardpairs`), so a paired browser stays paired across restarts.
- An approval runs the same function as the terminal command, in two steps: `preview` shows what the terminal would
  show and the code to type; `act` runs it with the code the person typed. A plan that changed between the two has
  another code, and the approval is refused, as in the terminal.
- `.harness/runtime/board-serve.json` holds the port while it runs: the gate refuses an agent's request to it.
- Talking to the chat (1.6, B72): `/api/send`, `/api/steer`, `/api/stop` (paired POST only; B78: `/api/compact`, which sends `/compact` to an idle chat) act through the link's thread, after it looked at the binding and the chat again. The confirmation code typed at an
  approval is not kept: no message to the agent holds it.
  `/api/language` (B85, paired POST only) sets the `language` setting: it writes `user.override.json`, the person's own file, and the board reads it again at once.
  `/api/draft` lists, adds, edits, deletes and switches the notes of `.task/drafts.json`; `/api/setting` sets the task's model and thinking level (`chat.model`); `review set` runs through `/api/act`.
- New task (1.6, B73): `/api/create` (paired POST only; `step` options, preview or act) makes a chat in VS Code for a task the agent opens (`chatnew` checks every field again, `vslink.create` does it). It fails
  with a clear reason when VS Code is not ready; nothing is made then.
- Propose (1.9.10): `/api/propose/start` and `/api/propose/dismiss` (paired POST only; body `{task, id}`) answer the card of a task the agent proposed (`task propose`, `taskpropose.py`): Start goes through `create` (New task's own checks and
  first message; `source` is the proposing task when the agent asked for its conclusions), Dismiss tells the agent at its next prompt.
- Run (1.6.50): `/api/run` (paired POST only) starts, reads and stops a command of the person (`taskrun.py`).
- Rounds (1.6.55): `/api/rounds` (paired POST only) lists the rounds of a task's chat and gives one whole (`chatrounds.py`).
- Confirm and answer (1.6, B75): `/api/confirm` (allow or deny one tool call) and `/api/answer` (answer one question) are paired POSTs only. The page names the item (`id`, the `toolCallId` or request id,
  and the `digest` of what it showed); the link's thread reads the host again and refuses when the item is gone or changed (`chatask`). Each decision goes to the history and `.task/sent.jsonl`, the command
  redacted and cut.
- Gate review (1.6, B76): the report page (`/tasks/<name>/report.html`) is drawn by the server, with buttons for the verdicts; `/api/verdict` and `/api/export` (paired POST only) keep a verdict in the
  task state and write the samples of the blocks judged wrong (`gatereview`). `/report-save/<name>` gives the report as one file with no buttons and no calls. The report file on disk shows the verdicts, read only.
- Files, settings and taking back (1.6.22): `/api/send` and `/api/steer` take `attachments`; `/api/chatconfig` sets the mode and the tool permission of a chat; `/api/undo` takes the last message out of
  the chat (1.6.99: a turn that runs is stopped first). 1.6.99: `/api/queue` (with `attachments`) puts a message after the running turn, `/api/unqueue` takes one back, `/api/resume` runs a turn
  that ended in an error again. All are paired POSTs only.
- The agent host (1.6, 1.8.x): one background thread (`vslink`) starts the board's own agent host (`core.agenthost`, no VS Code window), keeps a connection to its chats and a cache; a request
  only reads the cache. While it is not connected `vscode.ready` is false: a request gets no error and no wait, and the Enter screen (`ready.py`) does not let a person in.
"""

from __future__ import annotations

import datetime
import http.server
import io
import json
import os
import hashlib
import secrets
import shutil
import signal
import socket
import http.client
import subprocess
import sys
import threading
import re
import time
import unicodedata
from pathlib import Path
from base64 import b64decode
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
from urllib.parse import parse_qs, quote, unquote, urlparse
from urllib.request import Request, urlopen

from core import ahp, approvals, company, config, messages, netdrives, outbox, reach, registry, state, targets, tasks, toolpacks, user
from core import agenthost, copilotacct, filecache, ghauth, launchenv, meter, notify, pace, treewatch, watches
from core import connhosts, updateapply, updatecheck, updatestate
from core import connections as conn_core
from core.logs import session_log_path
from core.state import state_path as session_state_path
from core.paths import board_serve_file, board_serve_port, cli_command, utc_now
from core.procrun import pid_alive  # noqa: F401 - moved to core (1.9, the long job watch reads it without the board); kept here for its callers

from core import company, programs as core_programs, reinstall, setup as core_setup, shortcmd, skillboard, wizard as core_wizard

from . import chatrounds
from . import eventbox, eventpage, flowbox, flowpage
from . import boardlook, boardstream, boardtopics, hookserve, judgeguard, taskparts
from . import boardnumbers, kbview
from . import thinkfacts, thinklevel, modelwords
from . import cliway
from . import bundlejob, setupjob
from . import boardwindow
from . import openfolder
from . import taskfileedit
from . import skillsend
from . import helpchat
from . import taskrun
from . import rewind
from . import runtimeclean, tasksize
from . import pickwindow
from . import superact, superbrain, supercontext, superdirect, superfacts, superhome, superpreview, superroute, superview, taskreopen
from . import superday, superfiles, superjournal, superlearn, superloops, superrun
from . import subagents as subagents_state
from . import taskagents
from . import accept, autorun, planconns, boardacts, boardpairs, autorun_board, boardterm, chatask, chatnew, chatsend, common, gatereview, health, intake, mdtree, task as task_ops, taskarchive, taskboard, taskdesk, taskfiles, taskhtml, taskinbox, taskinsight, taskpropose, tasklife, tasksub, taskreview, vslink
from . import ready as readiness
from . import callrecord, perfreview, reachcheck
from .common import CommandError

HEADER = "X-Harness-Board"
KNOWN_POST = frozenset((
    "/api/act", "/api/answer", "/api/archive", "/api/autorun/answers", "/api/autorun/on", "/api/autorun/stop", "/api/batch", "/api/bgstop", "/api/board", "/api/callrecord", "/api/cancel",
    "/api/chatconfig", "/api/close", "/api/compact", "/api/company", "/api/confirm", "/api/connections", "/api/copilot-account", "/api/create",
    "/api/desk", "/api/doctor-again", "/api/draft", "/api/events", "/api/events/act", "/api/events/switch", "/api/flows", "/api/flows/act", "/api/export", "/api/extend", "/api/file", "/api/fileop", "/api/folder", "/api/gh", "/api/guardon", "/api/held", "/api/hook-ack", "/api/host", "/api/inbox",
    "/api/intake", "/api/integrity", "/api/jobwatch", "/api/kb", "/api/language", "/api/live", "/api/machine", "/api/making", "/api/meter", "/api/pair", "/api/propose/dismiss", "/api/propose/start", "/api/queue",
    "/api/reach", "/api/ready", "/api/reboard", "/api/reopen", "/api/report/save", "/api/resume", "/api/retake", "/api/rewind", "/api/rounds", "/api/run", "/api/send", "/api/setting",
    "/api/setup", "/api/shutdown", "/api/skill", "/api/skills", "/api/status", "/api/storage", "/api/steer", "/api/stop", "/api/subagents", "/api/super", "/api/super/ask", "/api/super/clean", "/api/super/history",
    "/api/super/history/act", "/api/think", "/api/super/learned", "/api/super/loops", "/api/super/power", "/api/super/preview", "/api/super/pulse", "/api/super/recharge", "/api/super/seen", "/api/super/send",
    "/api/super/settings", "/api/super/day", "/api/super/stop", "/api/super/talk", "/api/super/undo", "/api/super/unqueue", "/api/tell", "/api/term", "/api/title", "/api/undo", "/api/unqueue", "/api/update", "/api/verdict", "/api/void",
    "/api/stream", "/api/state", "/api/notice", "/api/numbers", "/api/part", "/api/look",
))  # 1.9.x: the POST paths the handler answers; the meter names any other path `http POST other` (test_meter checks this list against the handler)
READ_ONLY = frozenset((  # (`/api/events` is here though its `page()` runs `follow()` first, which may move rows and open a chat: a chat it makes touches the hub itself)
    "/api/board", "/api/callrecord", "/api/cancel", "/api/company", "/api/connections", "/api/copilot-account", "/api/desk", "/api/doctor-again", "/api/extend", "/api/file", "/api/folder", "/api/gh", "/api/held", "/api/kb", "/api/live", "/api/machine", "/api/meter",
    "/api/events", "/api/flows", "/api/look", "/api/notice", "/api/numbers", "/api/pair", "/api/part", "/api/reach", "/api/ready", "/api/reopen", "/api/rounds", "/api/shutdown", "/api/state", "/api/status", "/api/stream", "/api/super", "/api/super/history", "/api/super/preview",
    "/api/super/pulse", "/api/super/talk", "/api/super/seen", "/api/super/day", "/api/term",
))  # 1.9.x: the POST paths that change no task file, approval, queue or chat (they read, or change a setting of the person): the board calls `hub.touch()` after every other POST.
# A path missing here costs a rebuild of every task each time it is called, so a path the pages poll (/api/desk, /api/super, /api/super/talk, /api/super/pulse) must never be missing.
PREVIEWS = ("/api/act", "/api/batch", "/api/close")  # these read when the body says `step`: preview (or steps): the call changes nothing
READ_STEPS = {"/api/skill": ("step", ("help",)), "/api/create": ("step", ("options", "preview")), "/api/send": ("step", ("preview",)), "/api/run": ("op", ("read", "latest"))}
# path -> (key, the values with which the call only reads). The pages ask these again and again while a form is open or a command runs (a run's output every 0.6 s). The end of a run is told by the run itself (`Board.run_ended`)
SHORT_KEEP = 60.0  # seconds the answer "the short command is found" is good for
SHORT_RETRY = 5.0  # and "not found": the person is about to run the line
COOKIE = "harness_board"
PRESSED = threading.local()  # 1.9.9: `by` of the press that runs on this thread (`Board.press`): "super" while the super agent presses
MAX_BODY = 4096
MAX_SEND_BODY = 64 * 1024  # `/api/answer`: the person's own words
MAX_FILES_BODY = (chatsend.MAX_FILES_TOTAL * 4) // 3 + chatsend.MAX_FILES * 1024 + MAX_SEND_BODY  # `/api/send`, `/api/steer` and `/api/create`: the words and their files, as base64
MAX_INBOX_BODY = 40 * 1024 * 1024  # `/api/inbox` carries pictures (base64); the other calls stay small
MAX_EDIT_BODY = 3 * 1024 * 1024  # `/api/fileop`: one text file the person edits (1 MB of UTF-8 at most, escaped in JSON)
MAX_ARCHIVE = 200  # tasks in one request
EARLY_ENTER = 2.0  # seconds after the start in which a line from the terminal is not taken for the person pressing Enter
REOPEN_EVERY = 3.0  # seconds
CODE_SECONDS = 600  # a pairing code lives 10 minutes and works once (1.8.11)
PAIR_REFUSED = {"used": "serve.pair.used", "old": "serve.pair.old", "wrong": "serve.pair.wrong"}  # why a code was refused -> the text
CODES_LIVE = 5  # not more live codes than this; the oldest goes
PROBE = "X-Harness-Probe"  # sent by the launcher and the checks of a second start: a look at /api/status that is no page, so it does not set `page_seen`
GONE = (BrokenPipeError, ConnectionAbortedError, ConnectionResetError)  # the browser closed the connection while the board was still answering (WinError 10053 on Windows)
OPEN_WAIT = 90.0  # seconds the terminal turns its wheel for the browser to open the board (1.7.45; 1.9.30, the person: 90, was 60: the window may take its time); after it, it says how to open the page by hand
BACKGROUND_ENV = "HARNESS_BOARD_BACKGROUND"  # 1.8.11: set in the child of `task board --background`: it reads no stdin and prints no pairing code or link
WINDOWS = os.name == "nt"
STATUS_WAIT = 10.0  # seconds `running_board` waits for the answer of /api/status (a slow computer; 3 until 1.8.10)
STOP_EVERY = 0.5  # seconds between two looks of the main loop at the stop file
STOP_DEADLINE = 15.0  # 1.9.3: seconds a stop (SIGTERM, the stop button, the end of the main loop) may take before the process ends anyway (`StopWatch`); a clean stop takes about 1 s, at the worst the link's 5 s and the host's 5 s together
WHEEL = "|/-\\"
WHEEL_EVERY = 0.15
FREE = ("pause", "resume", "offwork", "onwork")  # no pairing: they guard nothing
SETTINGS = ("review set", "task allow", "task link")  # settings the agent reads at its next step: they change nothing under its hands, so they work while it is at work (1.7.9)
TELL_WATCH_S = 20.0  # (1.8.55) a call held a moment ago, no wait yet, the agent at work: it may be on its way to start its wait; the board looks this long before it steers
TELL_LOOK_S = 1.0  # how often it looks meanwhile
CALL_DECISIONS = ("approve-action", "dismiss action")  # 1.8.31: the person's word on a held call goes through while the agent works: it is bound to the digest of what they saw and changes nothing under the agent's hands
WAKING = ("confirm-req", "approve-plan", "approve-promote")  # the decisions of the person that wake the agent by themselves (1.7.38, C13 RB-2)
ALL_AT_ONCE = ("offwork", "onwork")  # every task at once (`task offwork`, `task onwork`); allowed where `pause` is
BUILTIN = ("send", "answer", "steer", "stop", "create", "confirm", "question")  # the buttons that talk to the chat (1.6) and the "new task" button (B73): always offered by a served board, not a setting; each is a POST of a paired browser
DESK_REFRESH = 3  # seconds between two reads of a task page (10 until 1.7.26: a state that came from a hook, such as "waits for your answer", showed up about 7 seconds late)
REFRESH = 3  # seconds between two boards in the browser when `board.refresh_seconds` of the task policy says nothing
UNDO_SECONDS = 15  # (front-end rework 2026-12) how long a change of the Connections page can be undone: the page shows Undo for 10 s; the board keeps the old values a little longer
# The pages may run their own inline script and talk to this server only: an agent's text drawn on a page cannot load
# or send anything elsewhere, even if it ever got past the drawing (which uses textContent only).
# 'self' framing: the board page shows a task page (`/task/<name>?embed=1`) inside itself. No other site can frame any page of this server (frame-ancestors 'self' is the same origin only).
CSP = ("default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self'; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'self'; frame-src 'self'")


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, **values)


def refresh_seconds(value: Any) -> int:
    """Seconds between two boards in the browser: 1 to 600, else REFRESH."""
    number = config.whole(value, REFRESH)
    return number if 1 <= number <= 600 else REFRESH


def settings(root: Path) -> Dict[str, Any]:
    found = config.policy_or_empty(root, "task").get("board") or {}
    actions = found.get("actions")
    return {"port": config.whole(found.get("port"), 8765), "hook_service": found.get("hook_service") is not False, "refresh": refresh_seconds(found.get("refresh_seconds")), "actions": list(actions) if isinstance(actions, list) else ["pause", "resume", "confirm-req", "approve-plan", "approve-promote", "review extend", "review waive", "review dismiss", "review set", "task allow", "task link", "approve-action", "dismiss action", "autorun on", "recover", "archive", "close", "accept", "reopen"]}


READ_ONLY_KINDS = frozenset(("read", "search", "meta", "web", "skill"))  # 1.9.x: tool kinds that cannot change a file or run a command (hook.py SAFE_TOOLS; adapters/tool_kinds.json): a judged call of one of these keeps the task's kept walk. Anything else, "" and unknown kinds included, may have written
WALK_KEEP_S = 900.0  # 1.9.x, hub core: the walk of a task folder (its result files and their digests) serves the board's drawings this long, unless the hub is told the task changed (a notice, a POST, a watched file of the task: its hook log moves at every call of the agent) or this process wrote into the folder, or a page comes back to the front (the hub's scan drops it). What no signal covers is a file changed by hand: seen after this time at the latest. This is the first step of the hub's scan ladder (`statehub.SCAN_LADDER`); the board sets it to the scan's interval whenever that changes


def new_hub(build: Callable[[], Dict[str, Any]], watch: Callable[[], List[str]], marks: Optional[Callable[[], Any]] = None) -> Any:
    """1.9.x: the state hub. Imported here; the tests put a small one in its place."""
    from . import statehub
    return statehub.Hub(build=build, watch=watch, marks=marks)


def new_checker(hub: Any, every: float) -> Any:
    """1.9.x: the check of the hub against a build from the start (`HARNESS_HUB_COMPARE`); its log line goes to the board's log."""
    from . import statehub
    return statehub.Checker(hub, every, lambda text: print(text, flush=True))


def notices_out(on: bool) -> None:
    """1.9.x: whether this process may send notices to a board (`core/notify.py`)."""
    from core import notify
    notify.outbound(on)


def listen_notices(fn: Callable[..., None]) -> None:
    """1.9.x: the commands tell the board (`core/notify.py`) that a task changed; `fn` only marks it."""
    from core import notify
    notify.listen(fn)


class Fallback(CommandError):
    """A send that was not done: the reason, and the text the person may copy to VS Code by hand."""

    def __init__(self, reason: str, text: str) -> None:
        super().__init__(reason)
        self.text = text


def host_words(error: BaseException) -> str:
    """What the host's error was, in a sentence for the page (1.8.6; before, only the name of the error was shown, and nobody could tell a slow VS Code from a refusal)."""
    kind, detail = ahp.problem_of(error)
    if kind == "slow":
        return say("host.slow", seconds=detail)
    if kind == "copilot":
        return say("host.copilot")
    if kind == "said":
        return say("host.said", words=detail)
    return say("host.other", error=type(error).__name__)


def ahp_scrub(error: BaseException) -> str:
    return say("send.refused.host", why=host_words(error))


class Preview(Exception):
    """Raised by the reader in the first step of an approval: what the terminal would ask, without approving."""

    def __init__(self, asked: str) -> None:
        super().__init__(asked)
        self.asked = asked


def runner(root: Path, action: str, task: str) -> Callable[..., Dict[str, Any]]:
    """The function of the terminal command, ready to be called with reader/interactive/out."""
    table: Dict[str, Callable[..., Dict[str, Any]]] = {
        "approve-plan": lambda **kw: task_ops.approve_plan(root, task, **kw),
        "confirm-req": lambda **kw: task_ops.confirm_req(root, task, **kw),
        "approve-promote": lambda **kw: task_ops.approve_promote(root, task, **kw),
        "review extend": lambda **kw: taskreview.extend(root, task, 2, **kw),
        "review waive": lambda **kw: taskreview.waive(root, task, **kw),
        "review dismiss": lambda **kw: taskreview.dismiss(root, task, **kw),
        "recover": lambda **kw: task_ops.recover(root, task, **kw),
        "approve-action": lambda **kw: outbox.approve_action(root, task=task, **kw),  # a call to an outside system held in the outbox (1.7.7): the person reads the command and types its code; W2-01: only a call of this task
    }  # `review set` is not here: it asks no code (see `Board.act`)
    return table[action]


_STAMP: Tuple[float, str] = (0.0, "")
STAMP_EVERY = 60.0  # 1.9.6 (D11): seconds between two walks of the engine folder (some 380 files); the banner "this board runs older code" may be this late (the person accepted it, Q16)


def code_stamp(root: Path) -> str:
    """When the newest file of the engine (code, pages, messages) was written, as `MM-DD HH:MM`. A release that is changed again without a new number (a block in
    progress) is still told apart from what a running board loaded. Walked at the start of the board and then at most once in STAMP_EVERY seconds."""
    global _STAMP
    now = time.time()
    if 0 <= now - _STAMP[0] < STAMP_EVERY and _STAMP[1]:
        return _STAMP[1]
    newest = 0.0
    looks = 0
    try:
        for current, folders, files in os.walk(str(root / ".harness" / "engine")):
            folders[:] = [name for name in folders if name != "__pycache__"]
            looks += 1
            for name in files:
                if name.endswith((".py", ".js", ".css", ".html", ".json")):
                    looks += 1
                    newest = max(newest, os.stat(os.path.join(current, name)).st_mtime)
    except OSError:
        pass
    meter.look("version", looks, force=True)
    _STAMP = (now, time.strftime("%m-%d %H:%M", time.localtime(newest)) if newest else "")
    return _STAMP[1]


def disk_version(root: Path) -> str:
    try:
        return f"{registry.harness_version(root)} ({code_stamp(root)})" if code_stamp(root) else registry.harness_version(root)
    except Exception:  # noqa: BLE001 - a broken registry must not stop the board (doctor reports it)
        return ""


RESTART_AFTER = 0.3  # seconds for the answer to reach the page
UPDATE_RESTART_AFTER = 4.0  # 1.9.20 (self-update): the same wait for an update. The page polls /api/ready every 3 s and must read the stage `install` and the pairing code of the new board once before the server goes (0.3 s would often miss it)
UPDATE_MIDWAY = ("download", "check", "install", "restart")  # 1.9.20: an upgrade's stages that a process that ended cannot have finished
RESTART_CODE = "HARNESS_BOARD_RESTART"  # the pairing code of the next process: in its environment, never on disk


SLOW_CALL = 2.0  # seconds: a message to the chat or a task page slower than this gets a line in the board's log, with the time of each part (F5, F8)
STUCK_KEEP = 30.0  # 1.9.2 (U8): seconds a build keeps the stuck limit it read
START_LATE = 120.0  # 1.8.5: seconds after the board sent something before "starting" says the agent was not seen to start
START_FORGET = 600.0  # and seconds after that before the board lets go of the mark
NEW_CHAT_MARKS = {"newchat": ("asking", "sent", "judge", "opening"), "reopen": ("asking", "sent", "judge", "opening"), "after": ("asking", "sent", "judge")}  # 1.8.50: a mark whose message goes in a new chat, and the stages of that chat that are never late (1.9.13: `judge` too; a new chat of an open task opens it as a reopen does)
NO_RESUME = ("allow", "question", "compact", "after")  # 1.9.13: what the board sends that is not the person's words: an approval or an answer to a host question lets the agent go on and a paused task stays paused (tasklife.offwork); every other `begin` is the person back at the task
CLOSED_MARKS = ("reopen", "after")  # 1.8.50: marks that hold while the task is still closed: the agent of the new chat opens it (reopen) or checks it closed (after)
GO_ON = "Go on."  # (hook extension) what Try again says to a chat whose turn the board stopped
TITLE_MAX = 80  # characters of a task's display name (1.8.5)
WAIT_FIELDS = tasklife.WAIT_FIELDS
ANSWERED_BY_A_TURN = ("go-req", "go-plan", "go-promote", "go-recover", "go-review", "asking", "stopped", "cancelled", "accept", "autorun")  # marks a running turn has answered; the hooks take them away later (slowly on a busy computer). 1.9.2 (U8): `accept` and `autorun` too, a delivered task's mark of the turn before must not beat a busy chat (`tasklife.ended_with_turn`: a mark the running turn itself left is not answered by it)
CHAT_STILL = tasklife.CHAT_STILL  # VS Code says the chat runs no turn: it waits for the person (`input`: a question or a command to allow, 1.7.20), or its last turn failed


def starting_now(row: Dict[str, Any]) -> bool:
    """Has the board just sent something to this task's agent, and not yet seen it start (and it is not late)? (1.8.5, `Board.settle`)"""
    starting = row.get("starting")
    return isinstance(starting, dict) and not starting.get("late")


def trust_chat(row: Dict[str, Any]) -> bool:
    """A row (or a task page) whose bound chat runs no turn, as VS Code says, is not at work, whatever the hook log suggests (1.6.105: a subagent whose end was never recorded kept a
    task "working" for 30 minutes, and nothing on the board could be pressed while the agent waited for the person). True when it was put right."""
    chat = row.get("chat") or {}
    if row.get("state") != "working" or not chat.get("bound") or chat.get("state") not in CHAT_STILL:
        return False
    row["active"] = False
    row["state"] = tasklife.state_of(row.get("status", ""), row.get("paused_since", ""), row.get("waiting_why", ""), bool(row.get("held")), False)
    return True


def log_slow(key: str, spent: float, took: Dict[str, float], **fields: Any) -> None:
    """One line in the board's log when a call took over SLOW_CALL seconds, with the time of each part (longest first); never raises, never holds the person's words (F5, F8)."""
    try:
        if spent > SLOW_CALL:
            parts = ", ".join(f"{name} {value:.1f}" for name, value in sorted(((key, number) for key, number in took.items() if isinstance(number, (int, float)) and number >= 0.1), key=lambda item: -item[1]))
            print(messages.text(key, seconds=f"{spent:.1f}", parts=parts or "-", **fields), flush=True)
    except Exception:  # noqa: BLE001 - a note about time must not break the call
        pass


def recent_start(stamp: Any) -> bool:
    """True when a turn's start stamp (ISO, `Z` or an offset) is at most START_LATE seconds old (a start in the future counts as now). Missing or unreadable: False."""
    if not isinstance(stamp, str) or not stamp or len(stamp) > 64:
        return False
    try:
        began = datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if began.tzinfo is None:
            began = began.replace(tzinfo=datetime.timezone.utc)
        return (datetime.datetime.now(datetime.timezone.utc) - began).total_seconds() <= START_LATE
    except (TypeError, ValueError):
        return False


def model_pair(model: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """`message.model` as a picker shows it: `{id, thinking, context}` (the thinking level, or the level of Copilot Fusion); empty: none."""
    if not model:
        return {}
    found = model.get("config") or {}
    return {"id": model["id"], "thinking": str(found.get("thinkingLevel") or found.get("tier") or ""), "context": found.get("contextSize", 0)}


def relaunch(code: str, detach: bool = False) -> None:
    """The same command again, so new code and new texts are read. No exec replaces a process on Windows: it runs it and leaves with its answer, as `pinpython` does.
    `detach` (1.9.3, the forced exit of a stop that ran out of time, from a timer thread): on Windows the new process is started and this call returns, the caller ends the process."""
    words = [sys.executable, *sys.argv]
    env = {**os.environ, RESTART_CODE: code}
    background = os.environ.get(BACKGROUND_ENV) == "1"
    if background:  # no keyboard behind a background board: it makes the voucher of the person's start again, as `task board --background` did
        from core import boardperson

        voucher = boardperson.issue()
        if not voucher:  # no home for the voucher: the new process would be refused and the board would be gone with no word (review 1)
            print(say("serve.restart.novoucher"), flush=True)
            return
        env[boardperson.ENV] = voucher
    if os.name == "nt":
        if background:  # detached as the first start was (no window), its output to the same log (review 1): a plain call from a process with no console opens one
            from . import boardbg

            subprocess.Popen(words, env=env, stdin=subprocess.DEVNULL, stdout=sys.stdout, stderr=subprocess.STDOUT, close_fds=True, creationflags=boardbg.HIDE)
            if detach:
                return
            sys.exit(0)
        if detach:
            subprocess.Popen(words, env=env, close_fds=True)
            return
        sys.exit(subprocess.call(words, env=env))
    os.execve(sys.executable, words, env)



def reach_words(line: Dict[str, Any]) -> str:
    """Why the last check of a connection with a sign-in kept here did not pass, in a sentence, for the hover of its row (1.7.38, F1 M9): a refusal says it turned the account down; any other failure says what the program said.
    Nothing when the check passed, or never answered (that is the row's own "not tested yet")."""
    state, why = str(line.get("state") or ""), str(line.get("why") or "")
    if state == reach.DENIED:
        return say("connections.reach.other" if why == "other-identity" else "connections.reach.denied")
    if state == reach.FAILED:
        return say("connections.reach.failed", why=why or "-")
    return ""


def servers_view(root: Path, vscode_open: bool) -> Dict[str, Any]:
    """What the Servers window shows (1.7.10): each server with its kind, environment, fields and whether an identity is saved (the account, never the password),
    what VS Code reached last, the kinds a person may add a server of, and whether VS Code is open now."""
    known = conn_core.types(root)
    env = conn_core.read_env(root)
    seen = reach.read(root)
    rows = []
    listed = conn_core.listed(root)
    faulty = toolpacks.faults(root) if any(server.get("type") and not known.get(str(server.get("type"))) for server in listed.values()) else []  # read once, and only when a connection's type is not known (S1)
    for alias, server in listed.items():
        kind = known.get(str(server.get("type"))) or {}
        auth = (kind.get("auth") or {}).get(server.get("auth") or next(iter(kind.get("auth") or {}), ""), {}) or {}
        saved = conn_core.identity_of(env, alias, kind, server)
        reached = (seen.get(f"{alias}:{server.get('env', '')}") or {}).get("state", "")
        tool = conn_core.tool_program(auth) if auth.get("identity") == "tool" else ""
        rows.append({"alias": alias, "label": server.get("label", ""), "about": str(server.get("about") or ""), "other_hosts": ", ".join(connhosts.written(server)), "type": server.get("type", ""), "type_label": kind.get("label", server.get("type", "")), "toolpack": kind.get("toolpack", ""), "known": bool(kind), "guard": toolpacks.guard_of(root, str(server.get("type")), faulty) if server.get("type") and not kind else None, "via": kind.get("via", "cli"), "login": auth.get("login", ""),
                     "env": server.get("env", ""), "auth": server.get("auth", ""), "auth_label": auth.get("label", ""), "identity": auth.get("identity", ""), "own": bool(server.get("own")),
                     "fields": {field: server.get(field, spec.get("default", "")) for field, spec in (kind.get("fields") or {}).items()},
                     "tool": tool,  # 1.7.38: the program whose own sign-in this connection uses; one sign-in per computer, shared
                     "account": saved.get("account", ""), "saved": bool(saved), "reach": reached,
                     "signed": conn_core.signed_in(saved, tool, reached), "reach_tip": reach_words(seen.get(f"{alias}:{server.get('env', '')}") or {}) if saved else "",  # a program keeps its own sign-in: a check that got through says it is signed in, whether or not the account was kept here. The Enter screen counts the same (retest N4)
                     "who": str((seen.get(f"{alias}:{server.get('env', '')}") or {}).get("who") or ""),
                     "untested": bool(saved) and reached == reach.UNKNOWN and (seen.get(f"{alias}:{server.get('env', '')}") or {}).get("why") in (conn_core.UNTESTED, conn_core.UNTESTED_SLOW),
                     "untested_why": "no-answer" if bool(saved) and reached == reach.UNKNOWN and (seen.get(f"{alias}:{server.get('env', '')}") or {}).get("why") == conn_core.UNTESTED_SLOW else ""})  # 1.7.38: `who` is the name a passed test answered with (a token has no account of its own to show); `untested`: kept, and no test has reached the system since
    kinds_out = {name: {"label": kind.get("label", name), "env": kind.get("env") or "", "fields": kind.get("fields") or {}, "auth": {mode: {"label": (spec or {}).get("label", mode), "identity": (spec or {}).get("identity", ""), "login": (spec or {}).get("login", "")} for mode, spec in (kind.get("auth") or {}).items()}}
                 for name, kind in known.items() if not conn_core.type_problems(kind) and kind.get("via") != "drive"}  # a network drive is not added here: the harness finds it (`net use`, then Windows network drives)
    try:
        broken = conn_core.faults(root)
    except Exception:  # noqa: BLE001 - a note must not break the window
        broken = []
    fault = {"file": broken[0]["file"], "problem": str(broken[0]["problem"])[:240], "text": say("connections.list_fault", file=broken[0]["file"], problem=str(broken[0]["problem"])[:240])} if broken else None  # 1.7.38 (C13 FR 3): the list cannot be read: the window says so, and does not call a saved sign-in left over
    try:
        drives = netdrives.view(root)  # the Windows network drives; `on` false: the pack is off or this is not Windows, and the page draws nothing
    except Exception as error:  # noqa: BLE001 - a fault of the drives block never takes the other connections away
        sys.stderr.write("drives block: %s\n" % (str(error)[:300],))  # for the log; the page gets plain words
        drives = {"on": True, "rows": [], "fault": say("drives.fault")}
    rows = [row for row in rows if row["type"] != netdrives.TYPE]  # a drive has its own block
    return {"connections": rows, "drives": drives, "list_fault": fault, "signins": conn_core.signins(root), "types": kinds_out, "kb": {key: targets.kb_status(root)[key] for key in ("has", "company")}, "state": conn_core.state(root), "vscode_open": bool(vscode_open), "windows": os.name == "nt"}


EMBEDDED = re.compile(r"\bElectron/\d")  # the user agent of VS Code's own browser (an Electron app); Chrome, Edge and Firefox never send it

def shown_name(root: Path, task: Any) -> str:
    """The task's name for the board's own log line, or the words as given: a log line never fails a call that went through (a new task the guard refused has no folder yet when its
    button makes its chat)."""
    try:
        return task_ops.name_of(task_ops.resolve(root, str(task or "")))
    except Exception:  # noqa: BLE001
        return str(task or "")


def guarded_making(item: Dict[str, Any], guard: Dict[str, Any]) -> bool:
    """(hook extension) A new task whose chat the board did not make because the harness could not judge its calls (the row's error is `unguarded` or the guard's code): the row gets the reason
    in the board's words and `guard`, the code that picks its one button (Turn on and send, Check again). False: not such a row, nothing changed."""
    stopped = guard.get("state") == "nostart" and item.get("error") == "nostart"  # ext-startup: its first turn was stopped: the extension did not start (Copilot gave up on it)
    if not (stopped or item.get("error") == "unguarded" or (guard.get("state") == "off" and item.get("error") in judgeguard.REASONS)):
        return False
    item["error"] = vslink.guard_view(guard).get("reason") or say("send.refused.unguarded")
    item["guard"] = "nostart" if stopped else str(guard.get("why") or "") if guard.get("state") == "off" else ""
    return True


class Board:
    """What one server holds: the settings, the pairing codes (memory only) and the paired browsers (fingerprints kept for 30 days, `boardpairs`)."""

    update_stage: Optional[Path] = None  # 1.9.20 (self-update): a class default too, so a board object made without `__init__` (a test's) has none

    def __init__(self, root: Path, everything: bool, port: int, actions: List[str], link: Optional[vslink.VsLink] = None, refresh: int = REFRESH) -> None:
        self.root = root
        self.runner = taskrun.Runner(root, self.run_ended)
        self.terminal = boardterm.Terminal(root)
        self.short_missing = False
        self.setup_job = setupjob.Job()
        self.bundle_job = bundlejob.Auto(root, after=lambda: self.apply_local())  # (1.8.34) the bundle the recipe asks for is made here, not by a press
        self.setup_job.on_done = lambda: self.bundle_job.kick(True)
        self.tested: Dict[str, Any] = {}  # alias -> (the values that passed a test, when): Servers saves only those (1.7.10)
        self.conn_undo: Dict[str, Tuple[float, Dict[str, Optional[str]]]] = {}  # (front-end rework 2026-12) code -> (when, the .env keys a change of the Connections page wrote, as they were): Undo, memory only
        self.drive_notes: Dict[str, Tuple[str, str, Dict[str, Any]]] = {}  # the code of an Undo -> a drive's name now, its name before, and what was kept about it before (a refused password stays refused)
        self.drive_undo: Dict[str, Tuple[str, str]] = {}  # the code of an Undo -> the letter and folder of a network drive the same press added
        self.short_kept: Optional[Dict[str, Any]] = None
        self.short_at = 0.0
        self.kb_view = kbview.View(root)
        self.pins = skillsend.Pins(root)  # 2.0: the pins of the `/ Skill` menu, read once here; a click or a notice changes them (INTERFACE 6b)
        self.refresh = refresh
        self.link = link or vslink.VsLink(root, enabled=False)  # a board made without a link (the tests) has none
        self.link.open_view = self.open_view  # 1.9.x: with the hub, the connection's look takes the open tasks from the hub's rows and reads a task.json only when the hub's mark of that task moved
        self.link.waits_of = self.waiting_folders  # 1.9.2 (final): the chats of tasks that wait for the person are kept first among the idle ones
        self.link.on_written = self.told_written  # 1.9.x: the look wrote a task.json: the hub is told at once
        self.link.open_hint = self.open_folders  # 1.9.x: with the hub, the connection's look reads the files of the open tasks only (None: no hub yet, every task is read)
        self.everything = everything
        self.port = port
        self.actions = actions
        self.restarted = bool(os.environ.get(RESTART_CODE))
        self.batch_salt = secrets.token_hex(16)  # a secret of this process: the code of a batch of held calls is made with it (core.outbox.batch_code); a restarted board gives other codes
        self.next_code = ""
        self.update_stage: Optional[Path] = None  # 1.9.20 (self-update): the folder `updateapply.prepare` made; set when the new files are ready, installed after the server has closed (`install_update`). Memory only
        self.update_lock = threading.Lock()  # one start of an upgrade at a time
        self.started: Dict[str, Dict[str, Any]] = {}  # 1.8.5: task -> what the board sent and how the chat stood then, until the agent is seen to start (`settle`). Memory only
        self.started_lock = threading.Lock()
        self.shown = tasklife.Shown()  # 1.9.2 (U8): what each task's state was last shown as (state, reason, version, start of work, a held end of turn); every row build ends in `show_row`. Memory only
        self._stuck_held: Optional[Tuple[float, int]] = None  # (when, seconds) of the last read of `board.stuck_seconds`
        self.server: Any = None
        self.hub_check: Any = None  # 1.9.x: the checker thread, only with HARNESS_HUB_COMPARE
        self.looks: Any = None  # 1.9.x: which pages look (`boardlook.Looks`), only with the hub: its timers run only while one is connected and in front
        self.hub: Any = None  # 1.9.x: the state hub (`start_hub`, called by `serve`); None only before that and in the tests that build a Board by hand
        self.side: Any = None  # 1.9.x: the Super queue and talk the streams share (`boardtopics.Side`), only with the hub
        self.versions = taskparts.Versions()  # 1.9.x: the version of each part of each task page (`/api/part`)
        self.part_locks: Dict[Tuple[str, str], threading.Lock] = {}  # 1.9.x: one build of a part of a task at a time; a slow part of one task never holds up another task (never pruned: a few small locks per task this board was asked about)
        self.part_guard = threading.Lock()
        self.walking: Set[str] = set()  # 1.9.x: the tasks whose folder is being walked again in the background after a core was built on the last walk (`walk_again`)
        self.surfaces: Dict[Tuple[str, str], str] = {}  # 1.9.x: (task folder, session id) -> the surface of that session, for the path of its hook log (`surface_of`)
        self.approval_seen: Optional[Dict[str, str]] = None  # 1.9.x: task name ("" = entries with no task) -> digest of its entries in the approvals file at the last look (`approvals_moved`)
        self.hook_touching = False  # 1.9.x: True while the hook service runs and tells the hub of each call it judged (`judged`, set in `serve`); `watched` then looks at the hook log and session state file slowly
        self._kb_held: Optional[Tuple[float, List[str]]] = None  # (when, the answer) of the last look at the knowledge base being in place (`_kb_found`)
        self.session_rows: Tuple[Any, Dict[str, str]] = (None, {})  # the hub snapshot `judged` last read and its session id -> row name
        self.hub_told: Dict[str, str] = {}  # 1.9.x: task name -> what its page said when the hub was last told that it is behind (`hub_behind`)
        self.notices = boardstream.Limit()  # the rate limit of /api/notice
        self.press_with: Optional[Tuple[Any, Any]] = None  # (Handler, Echo) of the served board, set by `handler_for`: `press` works a call out with them
        self.acts = boardacts.Acts(self)  # 1.9.x: calls with a `cid` are answered "accepted" and worked out behind (boardacts); with no hub nothing is taken
        self.stop_asked = threading.Event()  # 1.8.11: set by POST /api/shutdown; the main loop of `serve` then ends as after Ctrl+C
        self.serve_path: Optional[Path] = None  # the file that tells where this board listens (`serve` sets it); `hard_exit` takes it away
        self.stop_watch = StopWatch(pace.scaled(STOP_DEADLINE, root), self.hard_exit)  # 1.9.3: a stop that the main thread does not finish (it is stuck in a call, or a thread keeps the process) ends the process after STOP_DEADLINE
        self.page_served = False  # the page (/) was sent since the launch or the last reopen ...
        self.page_seen = self.restarted  # ... and a page asked /api/status after that (`page_seen`), and a paired page did (`page_paired`): the launcher of `--background` waits for them (a restart: the page is there already)
        self.page_paired = self.restarted
        self.woken: Optional[threading.Thread] = None  # the last wake of an agent after a decision, sent in the background (1.7.43)
        self.telling: Optional[threading.Thread] = None  # the last "tell the agent" after an approval, in the background (1.8.55)
        self.opener: Callable[[str], Any] = boardwindow.opener(root)  # 1.9.29: a window of its own (Edge or Chrome in app mode), else a tab of the default browser
        self.tab_opener: Callable[[str], Any] = boardwindow.open_tab  # 1.9.30: what a page's "Pair this browser" opens
        self.window_failed: Callable[[], Optional[int]] = boardwindow.failed  # 1.9.30: the exit code of a browser that ended with an error
        self.reopened = -REOPEN_EVERY
        self.first_pair = threading.Event()  # a browser paired: the wheel in the terminal stops (1.7.45)
        self.lock = threading.Lock()
        self.live_codes: Dict[str, float] = {}  # the live pairing codes -> when each ends (1.8.11: 10 minutes, once, up to CODES_LIVE; oldest first). Memory only
        self.spent: Dict[str, str] = {}  # a code that is gone -> `used` or `old`, to tell the person why (bounded)
        self.pairs = boardpairs.Pairs(root)  # the pairings of the browsers: their fingerprints survive a restart (1.8.11)
        self.new_code(os.environ.pop(RESTART_CODE, ""))  # after Restart board the page brings this code back
        self.language_stamp: List[int] = []
        self.version = disk_version(root)  # the release this process loaded: code changed on disk is not used until the board starts again (B63)
        self.checker = reachcheck.Checker(root)  # the board looks at the outside connections itself, in the background (1.7.19)
        self.help = helpchat.Help(root, self.link)  # 1.9.8: the Help window's chat (`/api/skill` step `help`); it reads and starts nothing until a question is asked
        self.brain = superbrain.Brain(root, self.link, self.rows, served=lambda: self.served, opened=False)  # 1.8.1: the super agent chat (`/api/super/ask`, `/api/super/talk`)
        self.brain.events = self.eventbox = eventbox.EventBox(self)  # the event inbox: Super decides its rows (`superevents`); its thread starts where the board starts serving
        self.flowbox = flowbox.FlowBox(self)  # the flows of the company (`company/flows/`): run from the sweep, each only as the person of this computer allowed it
        self.loops = superloops.Loops(root)  # step 21: what the person waits for (`loops.json`); the topic's work checks it, the runner opens it
        self.away = superday.Away(root)  # step 21: the last time the Super page was seen, and the block "while you were away"
        self.brain.loops, self.brain.away = self.loops, self.away
        self.super_run = superrun.Runner(root, self.press, self.rows, lambda: self.served, loops=self.loops)  # 1.9: when a turn the person typed ends, the board presses what the words asked (`superexec` decides, `press` is the page's own path)
        self.brain.run = self.super_run.run
        self.acts.pressed = self.journal_pressed
        self.hold_lock = threading.Lock()  # 1.9.2 (N5): the thread that presses the person's held decisions when they are due (started by the first hold, ends when nothing is held)
        self.hold_thread: Optional[threading.Thread] = None
        self.hold_wake = threading.Event()
        self.super_run.on_event, self.super_run.state_of, self.super_run.wake = self.hold_event, self.acts.state_of, self.hold_watch
        self.brain.release, self.brain.holding = self.super_run.release, self.super_run.waiting  # the brain's thread presses what was held and is due (a `send` is held 10 s so that the person can take it back)
        try:
            self.super_run.expire()  # a press that was held when the last board stopped is never pressed now
        except Exception:  # noqa: BLE001 - a helper
            pass
        self.ready = readiness.Ready(root, self.link, checker=self.checker)  # the Enter screen (`/api/ready`)
        self.account = copilotacct.Keeper(lambda: copilotacct.fetch(root, launchenv.extra(root)))  # (1.8.38) Settings > Copilot: credits, seat, switches; gh is asked only when a page wants it
        self.ready.bundle = self.bundle_job
        self.ready.started = self.version.split(" ")[0]  # 1.8.23: the release number only (the stamp moves with any edit)
        self.ready.code_of = lambda: self.next_code  # 1.9.20 (self-update): the pairing code of the restart, shown while the stage is `install`
        self.ready.busy_of = lambda: self.working_tasks()  # 1.9.20: the tasks at work, for the update line of /api/ready (Ready keeps the count for a few seconds)
        self.space = tasksize.Watch(root)  # how much room the task folders take, measured once an hour (1.6.109)
        self.clean = runtimeclean.Watch(root, known=lambda session: self.link.knows_session(session))  # 1.10: never a chat of the CLI way the board holds; 1.9.8: old runtime records go, at start and once a day (Settings › This computer › Storage)
        self.user_seen: Optional[Tuple[float, List[int]]] = None  # (when, the stamp) `user_stamp` found last
        self.who: Tuple[Any, str] = (None, "")  # (the stamp of the user files, the name) for `user_name`
        self.sweeping = threading.Event()  # set when the server stops: the thread that closes promoted tasks ends

    def user_name(self) -> str:
        """The name for `Hi, <name>` on the Enter screen: what `harness user` reads (user.override.json, else `git config user.name`).
        Kept until the user files change (1.6.109): every page has it, and git takes seconds to start on a slow computer. Before, a page waited on git once a minute."""
        stamp = self.user_stamp()
        with self.lock:
            if self.who[0] == stamp:
                return self.who[1]
        try:
            name = user.who(self.root)["name"]
        except Exception:  # noqa: BLE001 - no name is only a plainer greeting
            name = ""
        with self.lock:
            self.who = (stamp, name)
        return name

    USER_EVERY = 2.0  # seconds

    def user_stamp(self) -> List[int]:
        """The times of `user.json` and its override: what the person may change while the board runs. Looked at at most once in USER_EVERY seconds (1.9.6, D11: a language switch is seen at most that late)."""
        now = time.monotonic()
        kept = self.user_seen
        if kept is not None and 0 <= now - kept[0] < self.USER_EVERY:
            return list(kept[1])
        stamp = []
        for path in (config.policies_dir(self.root) / "user.json", config.override_path(self.root, "user")):
            meter.look("request", force=True)
            try:
                stamp.append(path.stat().st_mtime_ns)
            except OSError:
                stamp.append(0)
        self.user_seen = (now, list(stamp))
        return stamp

    def serve_info(self, found: Dict[str, Any], refresh: int) -> Dict[str, Any]:
        """What a served page gets besides the rows: the actions, the refresh, and what the Enter screen shows without asking (the name, the release)."""
        return {"actions": self.served, "refresh": refresh, "run_kinds": taskrun.kinds(), "folder_app": openfolder.app(), **found, "user": self.user_name(), "version": self.release(), "fresh": self.is_fresh()}

    def is_fresh(self) -> bool:
        """(1.8.32) A copy that is not set up: the Enter screen, if it is shown at all, shows only the wordmark until it goes to the wizard."""
        try:
            return not core_setup.set_up(self.root)
        except Exception:  # noqa: BLE001 - unknown: not fresh, the Enter screen asks as before
            return False

    def release(self) -> str:
        try:
            return registry.harness_version(self.root)
        except Exception:  # noqa: BLE001 - a broken registry is doctor's to report
            return ""

    def sync_language(self) -> str:
        """The language now set in `user.json`. The process reads it once (`messages.language`), so a board that ran on
        while the person changed it would speak the old one: when the file (or its override) changed, it is read again.
        A stat per request is cheap."""
        stamp = self.user_stamp()
        with self.lock:
            if stamp != self.language_stamp:
                self.language_stamp = stamp
                messages.reset()
        return messages.language()

    @property
    def served(self) -> List[str]:
        """What the page may run: the settings' actions and the ones that talk to the chat."""
        return self.actions + [item for item in BUILTIN if item not in self.actions]

    def page_address(self, base: str, code: str) -> str:
        """(1.8.32) The address the browser is opened at: a copy that is not set up lands on the wizard (the Enter screen would only say "Checking" and jump); a set-up copy on the board. The code is traded by serve.js on either page."""
        return f"{base}{'setup' if self.is_fresh() else ''}#pair={code}"

    def open_page(self, tab: bool = False) -> bool:
        """The browser of this computer, with a new code. Not more than once in REOPEN_EVERY seconds: a request must not be able to flood the screen with tabs.
        `tab` (1.9.30): a page asks to be paired, so the default browser gets a tab, whatever `board_window` says: the window of another browser would not pair the one that asked."""
        with self.lock:
            if time.monotonic() - self.reopened < REOPEN_EVERY:
                return False
            self.reopened = time.monotonic()
            self.page_served = self.page_seen = self.page_paired = False  # a new page is asked for: the flag turns true when it has come
        try:
            return bool((self.tab_opener if tab else self.opener)(self.page_address(f"http://127.0.0.1:{self.port}/", self.new_code())))
        except Exception:  # noqa: BLE001 - the second start opens the plain address then
            return False

    def look_at_page(self, served: bool = False, paired: bool = False, probe: bool = False) -> Dict[str, bool]:
        """The page was served (`served`), or /api/status was asked (`paired`: by a paired browser): the flags of the launcher. `probe`: the launcher itself asks, which counts for nothing. Flags only, never a code."""
        with self.lock:
            if served:
                self.page_served = True
            elif self.page_served and not probe:
                self.page_seen = True
                self.page_paired = self.page_paired or paired
            flags: Dict[str, Any] = {"page_seen": self.page_seen, "page_paired": self.page_paired}
        try:
            code = None if flags["page_seen"] else self.window_failed()  # 1.9.30: a page that came ends the question
        except Exception:  # noqa: BLE001 - a helper
            code = None
        if code:
            flags["window_failed"] = int(code)
        return flags

    def new_code(self, code: str = "") -> str:
        """A pairing code, good for CODE_SECONDS and one use. The older live ones stay (a second `harness task board`, a Restart, a button pressed twice must not spoil the link in the other tab); at most CODES_LIVE, the oldest goes."""
        with self.lock:
            code = code or secrets.token_urlsafe(12)
            self.sweep()
            self.live_codes[code] = time.time() + CODE_SECONDS
            while len(self.live_codes) > CODES_LIVE:
                self.forget(next(iter(self.live_codes)), "old")
            return code

    @property
    def code(self) -> str:
        """The newest live code, or "" (a code was used up and none made since)."""
        with self.lock:
            self.sweep()
            return next(reversed(self.live_codes), "")

    def sweep(self) -> None:
        """Move the codes that ended to `spent`. Call with the lock held."""
        now = time.time()
        for code in [code for code, until in self.live_codes.items() if until <= now]:
            self.forget(code, "old")

    def forget(self, code: str, why: str) -> None:
        self.live_codes.pop(code, None)
        self.spent[code] = why
        while len(self.spent) > 64:
            self.spent.pop(next(iter(self.spent)))

    @property
    def cookie(self) -> str:
        """The name of this board's cookie. Cookies do not tell ports apart: with one name, a second board in the same browser would take this one's pairing away."""
        return f"{COOKIE}_{self.port}"

    def pair(self, code: str) -> Tuple[Optional[str], str]:
        """`(token, "")` for a live code, which is used up; else `(None, reason)`: `used`, `old` or `wrong`. The token's fingerprint is kept for 30 days (`boardpairs`)."""
        raw = code.encode("utf-8", "replace")
        with self.lock:
            self.sweep()
            hit = next((live for live in self.live_codes if secrets.compare_digest(raw, live.encode())), "")
            if not hit:
                seen = next((why for gone, why in self.spent.items() if secrets.compare_digest(raw, gone.encode())), "")
                return None, seen or "wrong"
            self.forget(hit, "used")
            token = secrets.token_urlsafe(24)
        self.pairs.add(token)
        self.first_pair.set()
        return token, ""

    def paired(self, token: str) -> bool:
        return self.pairs.has(token)

    def press(self, token: str, path: str, data: Dict[str, Any], cid: str, wait: float = 150.0, by: str = "super") -> Dict[str, Any]:
        """1.9: the board presses one button for the super agent, as a paired page's call with a `cid` does (same `work`, same `acts` events, `by: "super"`).
        Gives `{status, code, body}`: `status` is `unpaired` (nothing ran), `busy` (the board did not take it), `timeout`, or the outcome the `acts` event carries (`done`, `failed`, `not-applied`) with the HTTP code and body the work gave."""
        handlers = self.press_with
        if not isinstance(token, str) or not token or not self.paired(token) or handlers is None:
            return {"status": "unpaired", "code": 0, "body": {}}
        handler, echo_class = handlers

        def work() -> Tuple[int, Dict[str, Any], List[str], bool]:
            echo = echo_class(token, False)
            PRESSED.by = by  # 1.9.9: `sent` records a message the super agent sent as `by: super` (its face on the task page)
            try:
                handler.route(echo, path, data)
            finally:
                PRESSED.by = ""
            return echo.status, echo.body, list(echo.told), bool(echo.handled and not echo.quiet and not echo.refused and path not in boardacts.QUIET_PATHS)

        if not cid or self.acts.cid_for(path, dict(data, cid=cid)) != cid:  # the page's own rule for a call that is worked out behind: a known path, a step that changes something, a well-formed `cid`. Anything else is not pressed
            return {"status": "busy", "code": 0, "body": {}}
        if not self.acts.start(cid, data, work, raw=path in boardacts.RAW_PATHS, path=path, by="page" if by == "page" else "super"):
            return {"status": "busy", "code": 0, "body": {}}
        end = time.monotonic() + max(0.0, pace.scaled(wait, self.root))
        while True:
            found = self.acts.outcome(cid)
            if found is not None:
                return {"status": found["state"], "code": found["status"], "body": found["body"]}
            if time.monotonic() >= end:
                return {"status": "timeout", "code": 0, "body": {}}
            time.sleep(0.02)

    def journal_pressed(self, cid: str, path: str, data: Dict[str, Any], state: str) -> None:
        """Step 21: a call a page made ended: one `pressed` line of the super agent's journal (`by: you`), so that "today" counts what the person pressed too. What the runner pressed (the super agent's own, and the person's undo or redo of one) has its `did` lines already."""
        if path in boardacts.QUIET_PATHS or self.super_run.owns(cid):
            return
        act, _cls = boardacts.describe(path, data)
        task = data.get("task") if isinstance(data.get("task"), str) else ""
        superjournal.append(self.root, "pressed", by="you", task=task, act=act, result=state, cid=cid)
        if path == "/api/super/send" and state == "done" and data.get("typed") is True:  # only words typed in the direct input: a card's text is the agent's (breaker, delivery 2-3)
            self.learn_sentence(data)

    # ---- 1.9.2 (N5): the person's decisions are held for a few seconds, and the page can take them back
    def hold(self, token: str, path: str, data: Dict[str, Any], cid: str) -> Optional[Dict[str, Any]]:
        """A call of a paired page with a `cid`: when it is a decision the page asked to have held (`boardacts.hold_seconds`) the board keeps it and answers `{accepted, cid, due, left}` (a `held` event goes to every page); a repeat of a post gets the answer the
        first one got. None: the call is not held (not a decision, no `hold`, the policy says 0, the journal cannot be written, too many held): the caller works it out at once, as before."""
        found = self.super_run.repeat(cid)
        if found is not None:
            return found
        seconds = self.acts.hold_for(path, data)
        if seconds <= 0 or self.acts.state_of(cid):
            return None
        action, _cls = boardacts.describe(path, data)
        held = self.super_run.hold_call(token, action, path, data, cid, seconds)
        return held

    def hold_event(self, state: str, job: Dict[str, Any], **more: Any) -> None:
        """The runner tells the pages about a decision of the person (`held`, `cancelled`, `failed`): one `acts` event, built as the `accepted` one is. A `failed` one is a call the board never took (no pairing, too busy)."""
        call = job["calls"][0]
        if state == "failed":
            why = {"unpaired": say("serve.pair.needed"), "busy": say("hold.failed.busy"), "journal": say("hold.failed.journal")}.get(str(more.pop("why", "")), say("hold.failed.busy"))
            self.acts.tell("failed", job["cid"], call["path"], call["body"], "page", why=why)
            return
        self.acts.tell(state, job["cid"], call["path"], call["body"], "page", **more)

    def hold_watch(self) -> None:
        """Make sure the thread that releases the held decisions runs, and let it look again. It presses what is due, then waits for the next due time; it ends when nothing is held (a hold made after that starts it again)."""
        with self.hold_lock:
            if self.hold_thread is None:
                self.hold_thread = threading.Thread(target=self.hold_loop, name="board-hold", daemon=True)
                self.hold_thread.start()
        self.hold_wake.set()

    def hold_loop(self) -> None:
        while True:
            try:
                self.super_run.release()
            except Exception:  # noqa: BLE001 - a helper: the next look presses what is still due
                pass
            with self.hold_lock:
                if self.sweeping.is_set() or self.stop_asked.is_set() or not self.super_run.waiting():
                    self.hold_thread = None  # decided under the lock `hold_watch` takes: a hold made after this starts a new thread
                    return
            left = self.super_run.next_in()
            self.hold_wake.clear()
            self.hold_wake.wait(0.05 if left is None else min(max(left, 0.02), 0.5))

    def hold_cancel(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """`/api/cancel {cid}`: the page's Undo of a held decision (see `superrun.Runner.cancel_held`), with the words a page shows for each answer."""
        found = self.super_run.cancel_held(data.get("cid"))
        if found.get("ok"):
            if found.get("queued"):
                found["text"] = say("hold.cancelled.queue", n=len(found["queued"]))
            return found
        why = found.get("why")
        if why == "too-late":
            found["text"] = say("hold.too_late.reverse" if found.get("reverse") else "hold.too_late.running" if found.get("state") == "running" else "hold.too_late.final")
        elif why == "expired":
            found["text"] = say("hold.expired")
        return found

    def hold_extend(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """`/api/extend {cid, seconds?}`: the pointer rests on the card, so its due time moves (see `superrun.Runner.extend_held`)."""
        return self.super_run.extend_held(data.get("cid"), data.get("seconds"), data.get("exact") is True)

    def hold_held(self) -> Dict[str, Any]:
        """`/api/held`: what the person has held now (`held`), and what the board's last start expired (`expired`, each with the words a page shows): a page that was reloaded, or that sees the board start again, reconciles from it."""
        return {"ok": True, "held": self.super_run.held_list(), "expired": [dict(one, text=say("hold.expired")) for one in self.super_run.expired if one.get("by") == "person"]}

    def learn_sentence(self, data: Dict[str, Any]) -> None:
        """Delivery 3: the person's direct message to a task is counted (`superlearn.note_direct`); the third time of one sentence to tasks of one kind becomes a house rule, with one line in the chat. A helper."""
        try:
            rows = self.rows().get("rows") or []
            name = str(data.get("task") or "")
            row = superact.row_of(rows, name) or superact.row_of(rows, name.rsplit("/", 1)[-1])
            line = superlearn.note_direct(self.root, row.get("kind") if row is not None else None, data.get("text")) if row is not None else None
            if line is not None:
                self.brain.add_lines([line])
        except Exception:  # noqa: BLE001 - a helper
            pass

    def rows(self) -> Dict[str, Any]:
        """The rows of the board as the page draws them, and how many older closed tasks are left out: the last answer the hub holds, from memory. With no hub (a Board built by hand in a test, before `start_hub`) the work is done from the files, as the hub's own build does."""
        if self.hub is not None:
            return self.hub.answer()
        return self._rows_once()

    def start_hub(self) -> None:
        """1.9.x: the rows are worked out in one place, by the hub, when something changed. Told by the commands (`notify`) and by a look at the key files."""
        self.hub = new_hub(self._rows_once, self.watched, self.marks)
        self.hub.explain = self.watch_explain  # the approvals file names its tasks: only those whose entries changed are marked
        self.approvals_moved(str(approvals.path(self.root, approvals.ACTIONS)))  # the first look: a baseline to compare with
        self.hub.on_touch = self.drop_walk  # a task the hub is told of is walked again at the next drawing
        self.hub.part = self._rows_part  # 1.9.x: the tasks that are marked are built again alone when that is safe; the hub builds all otherwise
        self.looks = boardlook.Looks(on_view=getattr(self.hub, "look_again", None))  # 1.9.x: the hub's timers (the file watch, the light build, the scan) run only while a page is connected and in front
        self.hub.looking = self.looks.watching
        self.ready.looking = self.looks.watching  # 1.9.x: the Enter checks are kept fresh only while a page looks
        self.link.looking = self.looks.watching  # ... and the list of models is read again only while a page looks
        self.hub.scan_set = self.scan_names
        if hasattr(self.hub, "dormant"):  # 1.9.2 (P3): a task nobody touched for `board.chat_idle_minutes` rests: the board looks at none of its files but the sweep, and builds none of its rows in the scan
            self.hub.dormant_after = self.dormant_seconds
            self.hub.awake = lambda snap: self._clock_names(snap["rows"]) + self._awake_names(snap["rows"])
        self.hub.deadlines = self._deadlines  # a row that changes by the clock alone is built when its time comes
        if self.everything:  # the first build gives the open tasks first (without `everything` it has nothing less to give)
            self.hub.first_build = self._rows_first
        self.hub.can_slice = self._same_folders  # a build of everything is made in pieces while the folders are the ones the last one saw
        self.hub.clock_set = lambda snap: self._clock_names(snap["rows"])  # the light build builds the rows a clock can change a few at a time
        self.hub.on_scan_every = self.scan_every_is
        filecache.keep(WALK_KEEP_S)
        self.versions = taskparts.Versions(base=int(time.time() * 1000))  # a version of this run is never one of the run before
        self.part_memo = taskparts.Memo(keep=WALK_KEEP_S)  # 1.9.x: what each part was when last built; with the versions, so a number of the run before can never be matched
        listen_notices(self.hub.touch)
        self.side = boardtopics.Side(self)
        self.hub.start()
        every = None
        if os.environ.get("HARNESS_HUB_COMPARE"):  # off unless asked: no thread, no cost
            from . import statehub
            every = statehub.compare_every(os.environ.get("HARNESS_HUB_COMPARE"))
        if every is not None:
            self.hub_check = new_checker(self.hub, every)
            self.hub_check.start()

    @staticmethod
    def row_name(task: str) -> str:
        """The name the hub holds a task's row under: the last part of its folder path (`name_of`; a row's `name` is `task.json`'s `name`, else this). `task` may be the folder path or the
        short name, with either slash. "" for anything that names no folder. A name the hub does not hold counts for every task there (`Hub.touch`), so a differing `name` is safe, only less precise."""
        return task_ops.name_of(task.replace("\\", "/")) if isinstance(task, str) and task.strip("/ ") else ""

    def drop_walk(self, name: str) -> None:
        """The hub's `on_touch`: drop the kept walk of the task it names (everything when it names none). The kept walks are found by the last part of the task's folder; a row is held
        under `task.json`'s `name`, which is the same unless somebody renamed the folder by hand: the row's own folder decides, so such a task is not left with an old walk."""
        folder = ""
        if name:
            snap = self.hub.peek() if self.hub is not None and hasattr(self.hub, "peek") else None
            row = ((snap or {}).get("rows") or {}).get(name) or {}
            folder = self.row_name(str(row.get("task") or name)) or name
        filecache.unhold(folder)

    def marks(self) -> Any:
        """What changes in the board's memory with no file written and no notice: the chats' pulse (an agent starts or stops), the link's status, the tasks being made, and the size
        measure arriving. All are read from memory (no disk, no call to the host); the hub reads this every 0.25 s and builds at once when it differs.
        1.9.x: a dict. The key "" is what belongs to no single task (the link's status, the tasks being made, the size measure, and why the chats are not ready); every other key is the name
        of a task with a bound chat and holds that chat's piece of the pulse."""
        found = self.space.found
        pulse = self.link.pulse()
        not_ready = pulse if pulse.startswith("x:") else ""  # a hash of the pieces is of the tasks; only the reason the link is not ready belongs to no task
        status = self.link.status()
        # the last part is what the answer shows besides the rows and no row shows (the counts of bound and unbound chats, the size measure): the hub builds it as a part build of no row (`statehub.TAIL`)
        general = (not_ready, tuple(sorted((key, value) for key, value in status.items() if key not in ("bound", "unbound"))), tuple((item["name"], item["stage"]) for item in self.link.making()), (status.get("bound"), status.get("unbound"), found["at"] if found else None))
        out: Dict[str, Any] = {"": general}
        out.update(self.link.pulses())
        return out

    def dormant_seconds(self) -> float:
        """1.9.2 (P3): seconds of nothing after which an open task rests: the same number as the chat's (`board.chat_idle_minutes`, 30 by default; 0 never). `HARNESS_DORMANT_SECONDS` replaces it for a lab."""
        try:
            word = os.environ.get("HARNESS_DORMANT_SECONDS")
            if word:
                return max(0.0, float(word))
        except ValueError:
            pass
        idle = getattr(self.link, "idle_after", None)
        if callable(idle):
            try:
                return max(0.0, float(idle()))
            except Exception:  # noqa: BLE001 - a setting that cannot be read: the default
                pass
        return vslink.CHAT_IDLE_MINUTES * 60.0

    @staticmethod
    def _awake_names(rows: Dict[str, Dict[str, Any]]) -> List[str]:
        """1.9.2 (P3): rows that do not rest besides the ones a clock can change (`_clock_names`): autorun is on, a watched job runs, the task is being made."""
        return [name for name, row in rows.items() if row.get("status") == "open" and (row.get("autorun") or row.get("watching") or row.get("starting") or row.get("pending_checks") is not None)]

    def scan_names(self, snap: Dict[str, Any]) -> set:
        """The hub's `scan_set`: the rows a safety-net scan builds again, from the snapshot. Open tasks that are not paused. A paused task is not scanned, but the list must stay in sync: its task.json (only that file)
        is read, and when it is no longer paused (or no longer open) its row is built again, so it joins the watch at once. Closed tasks are not looked at."""
        names = set()
        dormant = self.hub.dormant() if self.hub is not None and hasattr(self.hub, "dormant") else frozenset()  # 1.9.2 (P3): a task that rests is not scanned (the sweep looks at its key files)
        for name, row in snap["rows"].items():
            if row.get("status") != "open":
                continue
            if not row.get("paused_since"):
                if name not in dormant:
                    names.add(name)
                continue
            data = tasks.read(self.root, str(row.get("task") or ""))
            if data is None or data.get("status") != "open" or not tasklife.paused_since(data):
                names.add(name)
        return names

    def scan_every_is(self, seconds: float) -> None:
        """The hub's scan interval changed: the insurance caches of the task page follow it (a kept walk, a part's memo)."""
        filecache.keep(seconds)
        memo = getattr(self, "part_memo", None)
        if memo is not None:
            memo.keep = float(seconds)

    def hub_meter(self) -> Dict[str, Any]:
        """What `/api/meter` adds with the hub: where it stands, and the last result of the check when it runs."""
        now = self.hub.current()
        out: Dict[str, Any] = {"epoch": now["epoch"], "seq": now["seq"], "rows": len(now["rows"])}
        if hasattr(self.hub, "scan_info"):
            out["scan"] = self.hub.scan_info()
        if self.looks is not None:
            out["looks"] = self.looks.info()
        if self.hub_check is not None:
            out["compare"] = self.hub_check.info()
        return out

    def hub_start(self, found: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        """What a page embeds with the hub: `core`, `epoch` and `seq` of its first snapshot (the numbers of the stream that starts after it); None before the hub starts.
        A page that embeds rows passes the answer its rows came from: its `epoch` and `seq` are of that one snapshot, so no event can fall between the rows and the stream."""
        if self.hub is None:
            return None
        now = found if found is not None and "epoch" in found and "seq" in found else self.hub.current()
        return {"core": "hub", "epoch": now["epoch"], "seq": now["seq"], **({"meter": True} if meter.enabled() else {})}  # `meter`: the page then measures itself (long tasks, late lines) and reports

    def stop_hub(self) -> None:
        if self.hub_check is not None:
            self.hub_check.stop()
        if self.hub is not None:
            self.hub.stop()
            from core import notify
            notify.unlisten(self.hub.touch)  # a stopped board no longer hears the commands (a later board in the same process, a test, must not find it listed)
        filecache.keep(0)

    # the files of an open task whose change the hub is told of through the hook log and `task.json` first (fast, every look); the others are slow (a stat costs on a slow disk)
    SLOW_PARTS = (tasks.TODO_FILE, tasks.REQ_FILE, tasks.PLAN_NAME, tasks.TASK_FILE)

    def watched(self) -> Dict[str, Any]:
        """The files whose signature the hub looks at to find a change that nobody told it of. A dict path -> the task's row name, or `(name, "slow")` for a path that is looked at every
        WATCH_SLOW_EVERY seconds instead of every look. Per open task: `task.json`, the hook log of its session (fast: every hook call of the agent writes that log, whatever the tool) and the session's state file (fast),
        and TODO, REQ, PLAN and TASK (slow: the agent's tools move the log too, a person's hand does not). The approvals file is fast and has no task here; `approvals_moved` says which
        tasks a move of it concerns. Once the hub holds a snapshot the open tasks come from its rows (memory); before that from the disk."""
        found: Dict[str, Any] = {str(approvals.path(self.root, approvals.ACTIONS)): "", str(self.root / tasks.TASKS_DIR): ""}  # the tasks folder: its mtime moves when a task folder is made, removed or renamed (by the command line, with no notice); a move of it marks every task
        dormant = self.hub.dormant() if self.hub is not None and hasattr(self.hub, "dormant") else frozenset()
        for folder, name, session in self.open_tasks():
            base = self.root / folder
            # 1.9.2 (P3): the per-task watch runs only for a task that is awake while the hook service is down. With the service up every change of a task is told (`judged`, the notices of the commands, the board's own touches), and a task that rests
            # (dormant) is not looked at either: both keep one look every WATCH_SWEEP_EVERY at their five key files, for a hand edit (the hub counts a moved one for the task: it wakes).
            if self.hook_touching or name in dormant:
                for path in (base / tasks.STATE_DIR / tasks.STATE_NAME, *(base / part for part in self.SLOW_PARTS)):
                    found[str(path)] = (name, "sweep")
                if session:  # its hook log and state file stay in the list, unlooked: the board starts its watch before the hook service is up, and a task rests in the middle of the watch; leaving the fast list is no change of the task
                    surface = self.surface_of(folder, session)
                    found[str(session_log_path(self.root, surface, session))] = (name, "off")
                    found[str(session_state_path(self.root, surface, session))] = (name, "off")
                continue
            # 1.9.x: `task.json` follows the same tier. Every writer tells the board or leaves a trace the slow look finds: a `harness` command through `notify.changed` (`task_ops.locked`, `task open`), a hook the service judged through `judged`,
            # a hook process that judged itself through its hook log (slow too), the board itself through its POST touch and `told_written`; a hand edit is seen at the slow look (WATCH_SLOW_EVERY). With no hook service it stays fast, as the hook log does.
            tier: Any = name
            found[str(base / tasks.STATE_DIR / tasks.STATE_NAME)] = tier
            if session:
                surface = self.surface_of(folder, session)
                found[str(session_log_path(self.root, surface, session))] = tier
                found[str(session_state_path(self.root, surface, session))] = tier  # the session's state file says whether it still holds the task (`held`) and what it waits for; a hook writes it with the log, but a session that opens another task, a restore or a hand does not touch the log (seen on a real board with the hub checker on)
            for part in self.SLOW_PARTS:
                found[str(base / part)] = (name, "slow")
        return found

    def judged(self, session: str, kind: str = "", facts: Optional[Dict[str, Any]] = None) -> None:
        """1.9.x: the hook service's `on_judged`: it judged a call of `session` and its answer is given, so the task that holds the session is marked at once (the hook log and the state file moved). A session no open row holds: nothing,
        the watch stays the net. Memory only: the rows come from the hub's snapshot, the dict is made again only when the snapshot is another one.
        `kind` (optional) is the kind of the tool call: a read-only call still marks the row (the state file and the log moved) but keeps the task's kept walk (no file of the folder can have changed);
        a write, a terminal command, an unknown kind or none drops it, as before.
        `facts` (optional, step 52): what the service says of the call (`event`, `outcome`). The change is routine, and may be built with the others at most every few seconds, only when ALL of these hold: the call is a read-only
        one, it is a PreToolUse that was allowed, and the task is at work and waits for nothing (so it is not the first call after a wait). Anything else is urgent and is built at once, that row alone: a stop, a call held or
        refused, a question to the person, the first call after a wait, a write. No facts: urgent."""
        hub = self.hub
        snap = hub.peek() if hub is not None and hasattr(hub, "peek") else None
        if snap is None:
            return
        held = self.session_rows
        if held[0] is not snap:
            held = self.session_rows = (snap, {str(row.get("session_id")): name for name, row in snap["rows"].items() if row.get("session_id") and row.get("status") == "open"})
        name = held[1].get(session)
        if name is None:
            meter.add("hub.touch.hook.unknown")
            return
        if kind in READ_ONLY_KINDS:
            routine = Board.routine_call(snap["rows"].get(name) or {}, facts, name in (self.approval_seen or {}))
            meter.add("hub.touch.hook.read" if routine else "hub.touch.hook.read.urgent")
            for flags in (({"walk": False, "urgent": False} if routine else {"walk": False}), {"walk": False}):  # a hub that does not know `urgent` is told as before
                try:
                    hub.touch(name, **flags)
                    return
                except TypeError:  # a hub that does not know `walk` or `urgent`
                    continue
        meter.add("hub.touch.hook")
        hub.touch(name)

    @staticmethod
    def routine_call(row: Dict[str, Any], facts: Optional[Dict[str, Any]], held_call: bool = False) -> bool:
        """Is this judged read-only call a routine change of its task? Yes when the service said it was a PreToolUse that was allowed and the row is working: what the screen shows changes little for a call like that
        (its last-call line and its clock). A quiet row is not routine: its first call turns it to working, once per quiet stretch, and that is told at once. Not when the row waits for something (a wait, an ask, a plan or a question to answer, a held call: `held_call`), is paused, is not open or is a state the
        board does not know: the call may mean "back to work" or a row in trouble, and that is told at once. No facts, another event, a refusal or a question: not routine."""
        if not isinstance(facts, dict) or facts.get("event") != "PreToolUse" or facts.get("outcome") != "allowed" or held_call:
            return False
        if row.get("state") != "working" or row.get("status") != "open":
            return False
        return not (row.get("waiting") or row.get("waiting_why") or row.get("ask") or row.get("paused_since") or (row.get("chat") or {}).get("state") == "asking")

    def hub_rows(self) -> Optional[List[Dict[str, Any]]]:
        """1.9.x: the rows of the state hub's last snapshot, from memory (`peek` never builds), for the board's own background loops; None without a hub or before its first build (they then read the disk as before)."""
        snap = self.hub.peek() if self.hub is not None and hasattr(self.hub, "peek") else None
        return list(snap["rows"].values()) if snap is not None else None

    def open_folders(self) -> Optional[List[str]]:
        """1.9.x: the folders of the open tasks, sorted as the folder listing is, from the hub's snapshot; None when `hub_rows` has none. The connection's look at the tasks reads only these files."""
        rows = self.hub_rows()
        return None if rows is None else sorted(str(row["task"]) for row in rows if row.get("status") == "open" and row.get("task"))

    def open_view(self) -> Optional[List[Dict[str, Any]]]:
        """1.9.x: the open tasks as the connection's look needs them, from the hub's last snapshot and its marks (memory only; `peek` never builds): [{task, name, session_id, mark}], in the order of the folder listing;
        None without a hub or before its first build. The mark is read before anything else, so a change that comes after it is seen at the next look."""
        hub = self.hub
        snap = hub.peek() if hub is not None and hasattr(hub, "peek") and hasattr(hub, "mark") else None
        if snap is None:
            return None
        found = []
        for name, row in snap["rows"].items():
            if row.get("status") == "open" and row.get("task"):
                found.append({"task": str(row["task"]), "name": name, "session_id": str(row.get("session_id") or ""), "mark": hub.mark(name)})
        found.sort(key=lambda item: item["task"])
        return found

    def waiting_folders(self) -> Set[str]:
        """1.9.2 (final): the folders of the open tasks whose rows say they wait for the person (the hub's last snapshot, memory only; `peek` never builds). The connection keeps the chats of these before the other idle ones
        (`board.chat_spare`). Empty without a hub."""
        hub = self.hub
        snap = hub.peek() if hub is not None and hasattr(hub, "peek") else None
        if snap is None:
            return set()
        return {str(row["task"]) for row in snap["rows"].values()
                if row.get("status") == "open" and row.get("task") and row.get("state") != "working" and tasklife.waits_for_person(str(row.get("waiting_why") or row.get("after_turn") or ""))}

    def told_written(self, task: str) -> None:
        """The connection's look wrote the binding into a task.json: the hub looks at that task again at once (never raises into the look)."""
        hub = self.hub
        if hub is not None:
            hub.touch(self.row_name(task))

    def open_tasks(self) -> List[Tuple[str, str, str]]:
        """(folder, the name the hub holds the row under, session id or "") of each open task. From the hub's snapshot when it has one (no disk; `peek` never builds), else from the disk
        as the rows are made. Memory has a task only after a build: one that was just made is found by the next build (a touch or the idle build), as a task page asks for it anyway."""
        snap = self.hub.peek() if self.hub is not None and hasattr(self.hub, "peek") else None
        if snap is not None:
            return [(str(row.get("task") or name), name, str(row.get("session_id") or "")) for name, row in snap["rows"].items() if row.get("status") == "open" and not row.get("paused_since")]  # 1.9.x: a paused task is not watched (the scan reads its task.json)
        out: List[Tuple[str, str, str]] = []
        for folder in tasks.folders(self.root):
            if self.task_is_open(folder):
                data = tasks.read(self.root, folder) or {}
                if tasklife.paused_since(data):
                    continue
                out.append((folder, self.row_name(folder), str(data.get("session_id") or "")))
        return out

    def surface_of(self, folder: str, session: str) -> str:
        """The surface of a task's session (it names the folder of the hook log). The rows do not carry it, so task.json is read once per (task, session) and remembered; entries of tasks that left the list go."""
        key = (folder, session)
        with self.lock:
            known = self.surfaces.get(key)
        if known is None:
            known = str((tasks.read(self.root, folder) or {}).get("surface") or "vscode")
            with self.lock:
                if len(self.surfaces) > 2000:  # a bound: it only costs one read of task.json to learn a key again
                    self.surfaces.clear()
                self.surfaces[key] = known
        return known

    def watch_explain(self, path: str) -> Optional[List[str]]:
        """The hub's `explain`: which tasks a moved ownerless path concerns. Only the approvals file can say; any other path (the tasks folder) concerns every task (None)."""
        if str(path) == str(approvals.path(self.root, approvals.ACTIONS)):
            return self.approvals_moved(path)
        return None

    def approvals_moved(self, path: str) -> Optional[List[str]]:
        """The hub's `explain` for the approvals file: the names of the tasks whose entries changed since the last look, or None for all. The file is read here, once, only because it moved
        (read-only, no lock: a hook may be writing it). Each task has a small digest of its entries; one that differs, appeared or went is named. Entries with no task have one digest of
        their own: when that moved, or the file cannot be read, every task is marked (the safe side). The first call has nothing to compare with and gives None."""
        seen = self.approval_seen
        try:
            value = json.loads(Path(path).read_text(encoding="utf-8-sig"))
            entries = [item for item in value.get("entries", []) if isinstance(item, dict)]
        except (OSError, ValueError, AttributeError, TypeError):
            return None  # all, this time. The baseline stays the last good read: tasks may change while the file cannot be read, and the next good read is compared with that old baseline, which still shows them
        snap = self.hub.peek() if self.hub is not None and hasattr(self.hub, "peek") else None
        held = {str(row.get("task") or ""): name for name, row in ((snap or {}).get("rows") or {}).items()}  # the name the hub holds a task's row under
        groups: Dict[str, List[Dict[str, Any]]] = {}
        for item in entries:
            task = str(item.get("task") or "")
            groups.setdefault(held.get(task) or self.row_name(task), []).append(item)
        digests = {name: hashlib.sha1(json.dumps(sorted(items, key=lambda one: str(one.get("code", ""))), sort_keys=True, default=str).encode("utf-8")).hexdigest() for name, items in groups.items()}
        self.approval_seen = digests
        if seen is None or digests.get("", "") != seen.get("", ""):
            return None
        return sorted(name for name in (set(digests) | set(seen)) if name and digests.get(name) != seen.get(name))

    def _rows_once(self) -> Dict[str, Any]:
        """The full work of the rows, from the files, whatever the hub holds."""
        with filecache.one_pass():  # 1.8.25: a file is read once for all the rows, even one that changes every few seconds
            return self._rows()

    @staticmethod
    def _kw(row: Dict[str, Any]) -> Optional[Tuple[int, Optional[int]]]:
        """What the order of the list is made of for one row (`tasklife.row_key`): the place of its state and its wait as it is (None: no wait). None for a row with no known state:
        the full build only sorts when a row moved, so it never asks for this key then; a partial build that would need it builds all instead."""
        state = row.get("state")
        if state not in tasklife.STATES:
            return None
        return (tasklife.STATES.index(state), row.get("waited_s"))

    @staticmethod
    def _stamp(text: Any) -> Optional[float]:
        try:
            return datetime.datetime.fromisoformat(str(text)).timestamp() if text else None
        except (TypeError, ValueError):
            return None

    @classmethod
    def _wait_start(cls, row: Dict[str, Any]) -> Optional[float]:
        """When the clock of this row's wait would have started (`waiting_from`, seconds), or None when the row cannot tell: no wait, or a wait the chat's ask set (`with_ask` changes the wait, not `waiting_from`)."""
        if row.get("ask") or row.get("waited_s") is None:
            return None
        return cls._stamp(row.get("waiting_from"))

    @staticmethod
    def _shifted(kw: Tuple[int, Optional[int]], shift: int) -> Tuple[int, int]:
        """`tasklife.row_key` of a row whose wait has gone on for `shift` more seconds than `kw` says."""
        return (kw[0], -((kw[1] + shift) if kw[1] is not None else 0))

    def _settle_row(self, row: Dict[str, Any]) -> bool:
        """What the chat says about one row (checks asked for a reopened task, the chat's word, the context rule). True when its state changed."""
        if row.get("pending_checks") is not None:  # 1.8.17: the person asked for checks with a message that reopens the task; it is open now
            self.apply_checks(row)
        moved = self.settle(row)
        health.with_context(self.root, row, row.get("chat"))
        return moved

    def _ask_row(self, row: Dict[str, Any]) -> bool:
        """The chat of this row waits for a person to allow a command or answer a question (1.8.5: an ask the host still lists right after the person answered it is not a wait). True when the row says so."""
        return row.get("status") == "open" and not starting_now(row) and taskboard.with_ask(row, self.link.ask_of(row["task"]), tuple(self.served), self.root)

    def _steer_row(self, row: Dict[str, Any]) -> None:
        if row.get("status") == "open" and (row.get("chat") or {}).get("state") == "busy" and "steer" in self.served:  # the agent is at work in the chat: say something to it, or stop it
            row["actions"] = [item for item in row["actions"] if item["action"] not in ("steer", "stop")] + [{"action": "steer", "command": ""}, {"action": "stop", "command": ""}]

    def _think_rows(self, rows: List[Dict[str, Any]]) -> None:
        """(1.9) `think` on every open row: the thinking level and what the mark shows (`thinkfacts.light`). From what the rows and the link already hold: no file, no clock."""
        try:
            held, who, models = thinkfacts.rules(self.root), thinkfacts.mode(self.root), self.link.model_list()
        except Exception:  # noqa: BLE001 - a mark is a help: the rows go without it
            return
        for row in rows:
            if row.get("status") != "open":
                continue
            try:
                row["think"] = thinkfacts.light(self.root, row, models, held, who)
            except Exception:  # noqa: BLE001
                pass

    def _watch_rows(self, rows: List[Dict[str, Any]]) -> None:
        """`watch` on an open row with watched jobs (core/watches.py `page`): the Live line and the mark in the list draw it. `watching`: how many still run (such a task does not rest). One stat for a task with none."""
        for row in rows:
            if row.get("status") != "open":
                continue
            try:
                name = task_ops.name_of(str(row["task"]))
                if not watches.file_of(self.root, name).is_file():
                    continue
                jobs = watches.page(self.root, name, self.watch_say)
            except Exception:  # noqa: BLE001 - a mark is a help: the row goes without it
                continue
            if jobs:
                row["watch"], row["watching"] = jobs, sum(1 for job in jobs if job["state"] == watches.WATCHING)

    def _cid_row(self, row: Dict[str, Any]) -> None:
        cid = self.link.cid_of(str(row.get("name") or ""))  # 1.9.x: the row of a task the page made carries the cid of that call, so the page's pending row goes in the frame the real one comes
        if cid:
            row["cid"] = cid
        done = self.acts.cids_of(str(row.get("name") or ""))  # 1.9.x: the calls of the page that changed this task (`boardacts`): a pending mark of the page goes when a row names its `cid`
        if done:
            row["cids"] = done

    def _stages(self, rows: List[Dict[str, Any]], sort: bool) -> Dict[int, Dict[str, Any]]:
        """The steps `_rows` takes on rows after `board_rows`, in the same order (the chat's overlay and cid, the chat's word, the asks, the buttons of a busy chat). Returns, for each row
        (by `id`), what a partial build needs to find the order again: the key of the list before the first step (`k0`), after the chat's word (`k1`) and after the asks (`k2`), and whether the
        step changed the row's state (`moved`) or the row waits for an ask (`asked`). `sort`: sort the list between the steps as the full build does."""
        self.link.overlay(rows)
        self._think_rows(rows)
        self._watch_rows(rows)
        info: Dict[int, Dict[str, Any]] = {}
        for row in rows:
            self._cid_row(row)
            info[id(row)] = {"k0": self._kw(row)}
        moved = False
        files = {id(row): row.get("state") == "working" for row in rows}  # 1.9.2 (U8): what the files and hooks said, before the chat was asked
        for row in rows:
            did = self._settle_row(row)
            info[id(row)].update(k1=self._kw(row), moved=did)
            moved = did or moved
        if moved and sort:
            tasklife.sort_rows(rows)
        asked = False
        for row in rows:
            did = self._ask_row(row)
            info[id(row)].update(k2=self._kw(row), asked=did)
            asked = did or asked
        if asked and sort:  # the chat waits for a person to allow a command or answer a question: that wait comes first in the order
            tasklife.sort_rows(rows)
        shown = False
        for row in rows:  # 1.9.2 (U8): the one state of the row, from both sources, once
            did = self.show_row(row, files.get(id(row), False))
            info[id(row)].update(k3=self._kw(row), shown=did)
            shown = did or shown
        if shown and sort:
            tasklife.sort_rows(rows)
        for row in rows:
            self._steer_row(row)
        return info

    def _stuck_limit(self) -> int:
        """`board.stuck_seconds`, kept for STUCK_KEEP seconds: a build of rows asks for it for each working row, and it is a policy file."""
        held, now = self._stuck_held, time.monotonic()
        if held is None or now - held[0] >= STUCK_KEEP:
            held = self._stuck_held = (now, tasklife.stuck_limit(self.root))
        return held[1]

    def show_row(self, row: Dict[str, Any], files_say_working: bool) -> bool:
        """1.9.2 (U8): the last step of a row (the hub's and the task page's): `state`, `state_why`, `state_v` and `working_since` from what the files and the chat said (`tasklife.Shown.decide`). True when `state` changed.
        A fault here leaves the row as the steps made it: every reader then works the state out from its fields (`tasklife.view_state`)."""
        try:
            return self.shown.decide(row, files_say_working, self.root, self._stuck_limit())
        except Exception:  # noqa: BLE001 - a state that cannot be decided must not fail a page
            return False

    KB_EVERY = 30.0  # seconds a partial build keeps what it was told of the knowledge base being in place (a build of everything asks again; the answer changes with a setting or a command, which touch every task)

    def _kb_found(self, fresh: bool) -> List[str]:
        """`company.found_in_place` for the answer. 1.9.x (step 52): it is some 14 file looks, and a partial build is for one row: the full build (`fresh`) asks, a partial build takes the last answer while it is younger than KB_EVERY."""
        held = self._kb_held
        now = time.monotonic()
        if fresh or held is None or now - held[0] >= self.KB_EVERY:
            held = self._kb_held = (now, list(company.found_in_place(self.root)))
            meter.add("board.kb.read")
        else:
            meter.add("board.kb.kept")
        return list(held[1])

    def _tail(self, rows: List[Dict[str, Any]], hidden: int, fresh: bool = True) -> Dict[str, Any]:
        """The answer with the rows: what belongs to no task, worked out from the rows as they are (the same for a full and for a partial build; `fresh` False: a partial build, which does not look at the knowledge base again at once)."""
        elsewhere = outbox.held_elsewhere(self.root, self.task_is_open)
        names = {str(row.get("name") or "") for row in rows}
        making = [item for item in self.link.making() if item["stage"] in ("refused", "lost") or (item["name"] not in names and not tasks.find(self.root, item["name"]))]  # a new chat for a task that exists (Go on in a new chat) is no task being made; its refusal or lost connection still shows
        for item in making:  # who VS Code says made the chat, and why it refused (1.8.7: told on the placeholder, the window closed at once)
            initiator = item.pop("initiator", "")
            item["warn"] = say("create.warn.initiator", initiator=initiator) if initiator and initiator != "vscode" else ""
            self.making_error(item)
        return {"held_elsewhere": elsewhere, "rows": rows, "making": making, "hidden": hidden, "as_of": utc_now(), "kb_found": self._kb_found(fresh), "archive_to": taskarchive.remembered(self.root), "vscode": self.link.status(),
                "space": self.space.view(rows)}

    def making_error(self, item: Dict[str, Any]) -> None:
        """Put the board's words on the `error` of a row of `link.making()`: its placeholder and the event's row that asked for the chat say the same."""
        if guarded_making(item, self.link.guard_of(str(item.get("name") or "")) if item.get("stage") == "refused" else {}):
            return
        if item.get("error"):
            item["error"] = say("host.copilot") if item["error"] == "copilot" else say("host.never") if item["error"] == "never" else say("host.other", error="AhpError") if item["error"] in ("other", "slow") else say("host.said", words=item["error"])

    def _entry(self, row: Dict[str, Any], info: Dict[str, Any], began: float) -> Dict[str, Any]:
        """What the hub keeps with a row for a partial build (`_aux`): where it stands in the folder list's order, its keys, and the wait and idle time as they were at `began`; and `due`, when the row next changes by the clock alone."""
        found = {"task": str(row.get("task") or ""), "upd": row.get("updated_at", ""), "k": [info["k0"], info["k1"], info["k2"], info["k3"]], "moved": bool(info["moved"]), "asked": bool(info["asked"]), "shown": bool(info["shown"]),
                 "at": began, "waited": row.get("waited_s"), "unheld": row.get("unheld_s")}
        due = self._clock_due(row)
        if due is not None:
            found["due"] = due
        return found

    def _clock_due(self, row: Dict[str, Any]) -> Optional[float]:
        """When (seconds since the epoch) this row next changes with no file moving, for the two reasons whose time is known: the task stops being at work `active_seconds` after the last hook call (its log's time), and the oldest refusal the
        gate counts leaves the last `GATE_MINUTES`. One second is added, so the build finds the change made. Other clock rows (a held call's beat, a turn) stay for the light build. None: nothing is due. Never raises."""
        try:
            if row.get("status") != "open":
                return None
            data = tasks.read(self.root, str(row.get("task") or "")) or {}
            found: List[float] = []
            now = time.time()
            if row.get("active") or row.get("state") == "working":
                age = tasklife.log_age(self.root, data)
                limit = tasklife.active_limit(self.root)
                if age is not None and age[0] < limit:  # still inside the time: it stops at its end (a row that works for another reason, or is past it, has no time to wait for)
                    found.append(now + (limit - age[0]) + 1.0)
            held = self.shown.pending(row)  # 1.9.2 (U8): an end of turn that one source alone has said is let go after HOLD_SECONDS: the row is built again then
            if held is not None:
                found.append(now + held + 0.1)
            chat = row.get("chat") or {}
            if row.get("state_why") == "turn" and chat.get("state") == "busy":  # the turn is stuck when it has run `stuck_seconds` with no write to the log: built again at that time
                began = tasklife.stamp_seconds(chat.get("started_at"))
                if began is not None and began + self._stuck_limit() > now:
                    found.append(began + self._stuck_limit() + 1.0)
            if ((row.get("agents") or {}).get("gate") or {}).get("n"):
                oldest = taskagents.gate_oldest(self.root, data)
                if oldest is not None:
                    found.append(oldest + taskagents.GATE_MINUTES * 60 + 1.0)
            return min(found) if found else None
        except Exception:  # noqa: BLE001 - the light build is the net
            return None

    @staticmethod
    def _deadlines(aux: Any) -> Dict[str, float]:
        """The hub's `deadlines`: row name -> when it next changes by the clock, from the entries the last build left."""
        rows = aux.get("rows") if isinstance(aux, dict) else None
        return {name: float(entry["due"]) for name, entry in rows.items() if isinstance(entry, dict) and entry.get("due") is not None} if isinstance(rows, dict) else {}

    def _rows_first(self) -> Dict[str, Any]:
        """The first build in two steps (`Hub.first_build`): the open tasks only (what a person looks at first) and what the answer holds besides the rows. The closed ones, and what depends on them (the cost rule of the open ones, the
        line of the closed that are left out), come with the build of everything that follows at once. No `_aux`: a partial build has nothing to rest on until then."""
        result, _problems = taskboard.board_rows(self.root, False, 0, self.served, rewrite=False, hold=False)
        rows = result["tasks"]
        self._stages(rows, True)
        for row in rows:
            row["warn"] = []  # the cost rule compares with the closed tasks, which this build does not have: nothing unconfirmed is drawn, the build of everything brings it
        return self._tail(rows, 0)

    def _rows(self) -> Dict[str, Any]:
        began = time.time()
        result, _problems = taskboard.board_rows(self.root, self.everything, 0, self.served, rewrite=False, hold=False)
        rows = result["tasks"]
        info = self._stages(rows, True)
        out = self._tail(rows, result["closed_hidden"])
        self.shown.forget({str(row.get("task") or "") for row in rows})  # a task that is gone leaves no memory
        names = [str(row.get("name") or "") for row in rows]
        out["_aux"] = {"everything": self.everything, "computed": len(rows), "dup": len(set(names)) != len(names), "rows": {name: self._entry(row, info[id(row)], began) for name, row in zip(names, rows)},
                       "folders": list(tasks.folders(self.root))}  # the folder list: a partial build takes the order of the folders from here instead of listing them again
        return out

    def _same_folders(self, aux: Any) -> bool:
        """The hub's `can_slice`: the task folders now are the ones the last build of everything saw (one listing). A made, removed or renamed folder is a build of everything in one piece."""
        return isinstance(aux, dict) and isinstance(aux.get("folders"), list) and list(tasks.folders(self.root)) == aux["folders"]

    def _clock_names(self, rows: Dict[str, Dict[str, Any]]) -> List[str]:
        """The rows a clock can change with no file and no chat moving: a task at work (it stops being at work when its hook log is quiet for `active_seconds`, and the stuck rule counts minutes), a
        chat that runs a turn, a row the board just told something (it turns late), an ask, and a closed task whose credits Copilot has not written yet. Every other row changes only when a
        file of it or its chat moves, and that marks it. Also a task with a held call in the approvals file: whether the agent still waits for it is a matter of time (its wait's beat is fresh
        for WAIT_FRESH_S, a call just held has START_GRACE_S, an entry expires after the policy's minutes), and the file does not move when that time runs out (seen with the hub checker). Also a task whose gate refused
        a call in the last minutes (`agents.gate.n` above 0): the count is of the last `taskagents.GATE_MINUTES`, so it falls with time while no file moves (seen with the hub checker on a quiet board after a busy one)."""
        found = []
        held_calls = set(self.approval_seen or {}) - {""}
        for name, row in rows.items():
            if row.get("status") == "open":
                gate = ((row.get("agents") or {}).get("gate") or {}) if isinstance(row.get("agents"), dict) else {}
                if row.get("state") == "working" or row.get("active") or row.get("starting") or row.get("ask") or (row.get("chat") or {}).get("state") == "busy" or name in held_calls or (isinstance(gate, dict) and gate.get("n")):
                    found.append(name)
            elif row.get("status") == "closed" and taskboard.usage_pending(row, row.get("brief") or {}):
                found.append(name)
        return found

    def _rows_part(self, names: Any, tick: bool, snap: Dict[str, Any], aux: Any) -> Optional[Dict[str, Any]]:
        """1.9.x: the rows of the tasks in `names` (and, with `tick`, of the rows a clock can change) worked out again; every other row is the one the hub holds, its wait and idle time put forward by
        the time that passed. What the rows have in common (their order, the held calls, the tasks being made, the space) is worked out again from the rows as they are. The same answer as `_rows`, or None
        when it cannot be sure of that: the caller builds all. None, too, for: a task that is gone or renamed; a task that is new, whose status changed, or a closed task that changed, when a closed task is left out
        of the list (the line of the closed ones that are left out moves) or the closed ones no longer fit in it; a promote that was closed just now; anything the hub keeps for it that does not fit the snapshot.
        1.9.x (step 52): a task just made (a name the hub does not hold), one closed and one opened again are built alone, the cost rule of the open rows of their kind is worked out again, and the row is put in its place; the folder list
        comes from the last build of everything (`folders` of the aux) unless a name is new."""
        from . import statehub

        if not isinstance(aux, dict) or aux.get("dup") or aux.get("everything") != self.everything:
            return None
        tail_only = statehub.TAIL in names  # only what the answer holds besides the rows moved: no row is asked for, the rest of the work is the same
        names = frozenset(name for name in names if name != statehub.TAIL)
        old, kept = snap["rows"], aux.get("rows")
        if not isinstance(kept, dict) or set(kept) != set(old) or set(old) != set(snap["order"]):
            return None
        folders = aux.get("folders")
        if not isinstance(folders, list):
            return None
        now = time.time()
        with filecache.one_pass():
            chosen = set(names) | (set(self._clock_names(old)) if tick else set())
            chosen |= {name for name, row in old.items() if self._wait_start(row) is None and row.get("waited_s") is not None}  # a wait the row cannot count on by itself (an ask of the chat: its start is not in `waiting_from`) is worked out again
            fresh_names = chosen - set(old)  # names the hub does not hold: a task just made (step 52), built alone when its folder is found
            if not (chosen or tick or tail_only):
                return None
            where: Dict[str, str] = {name: str(old[name]["task"]) for name in chosen & set(old)}
            if fresh_names:  # the one listing of the folders a made task needs; every row must still have its folder
                folders = list(tasks.folders(self.root))
                have = set(folders)
                if any(str(row.get("task")) not in have for row in old.values()):
                    return None
                held_folders = {str(row.get("task")) for row in old.values()}
                for name in sorted(fresh_names):
                    found = [folder for folder in folders if folder not in held_folders and self.row_name(folder) == name]
                    if len(found) != 1:
                        return None
                    where[name] = found[0]
            index = {folder: place for place, folder in enumerate(folders)}
            listed = list(old.values())
            use_events = taskinsight.events_allowed(self.root)
            fresh: Dict[str, Dict[str, Any]] = {}
            for name in sorted(where):
                with meter.timed("hub.part.row"):
                    row, _problems = taskboard.board_one(self.root, where[name], self.everything, listed, 0, self.served, False, False, use_events)
                if row is None or str(row.get("name") or "") != name or (name in old and row.get("status") != old[name].get("status") and not self._shape_ok(snap)):
                    return None
                if name not in old and not self._shape_ok(snap):
                    return None
                fresh[name] = row
            order = list(fresh)
            with meter.timed("hub.part.stages"):
                info = self._stages([fresh[name] for name in order], False)
            moved_closed: List[Dict[str, Any]] = []  # the rows whose change may move the cost rule of the open ones: the old and the new row of a closed task that changed, or of a task that changed its status
            for name in order:
                before = old.get(name)
                if fresh[name]["status"] == "closed" or (before is not None and before.get("status") == "closed"):
                    if before is not None and fresh[name]["status"] == before.get("status") and statehub._same(before, fresh[name], ("v",)):
                        del fresh[name]  # a closed row that did not change comes out as it stands
                        continue
                    if not self._shape_ok(snap):  # the line of the closed ones that are left out may move
                        return None
                    moved_closed.extend(item for item in (before, fresh[name]) if item is not None)
            rows: Dict[str, Dict[str, Any]] = {}
            entries: Dict[str, Dict[str, Any]] = {}
            delta: Dict[str, int] = {}  # seconds a kept row's wait has grown since its keys were taken
            for name, row in old.items():
                if name in fresh:
                    rows[name] = fresh[name]
                    entries[name] = self._entry(fresh[name], info[id(fresh[name])], now)
                    continue
                entry = kept[name]
                row = {key: value for key, value in row.items() if key != "v"}  # the hub's version number is the hub's: a row comes out as a build gives it
                if entry.get("waited") is not None:  # counted from the wait's own start as a build at `now` counts it (`waiting_from` moves on by the time aside, so now - it is `waited_since`): no rounding of an earlier count adds up
                    row["waited_s"] = int(round(max(0.0, now - self._wait_start(row))))
                    delta[name] = row["waited_s"] - entry["waited"]
                if entry.get("unheld") is not None and "unheld_s" in row:
                    since = self._stamp(row.get("updated_at"))
                    row["unheld_s"] = int(round(max(0.0, now - since))) if since is not None else entry["unheld"] + max(0, int(round(now - entry["at"])))
                rows[name], entries[name] = row, entry
            for name in sorted(fresh):  # a task just made
                if name not in rows:
                    rows[name] = fresh[name]
                    entries[name] = self._entry(fresh[name], info[id(fresh[name])], now)
            if any(key is None for entry in entries.values() for key in entry["k"]):  # a row whose state is not one of the list's: the order cannot be found again here
                return None
            if (moved_closed or fresh_names) and sum(1 for row in rows.values() if row.get("status") == "closed") > taskboard.closed_shown(self.root):
                return None  # a closed row would be left out of the list: the rows that stay depend on the whole table
            if moved_closed:  # the cost rule of an open row compares with the closed tasks of its kind: those of the kinds that moved are worked out again, on the rows as they are now
                kinds = {str(item.get("kind") or "") for item in moved_closed}
                now_listed = list(rows.values())
                for row in now_listed:
                    if row.get("status") == "open" and str(row.get("kind") or "") in kinds:
                        taskboard.board_warn(self.root, row, now_listed)
            with meter.timed("hub.part.sort"):
                listing = list(rows)  # the order `list_tasks` and `_rows` make: the folders' order, the newest first, the key of the list; and, as `_rows` does it, once more by each later key when any row moved or waits for an ask
                listing.sort(key=lambda name: index[str(entries[name]["task"])])
                listing.sort(key=lambda name: entries[name]["upd"], reverse=True)
                for step, flag in ((0, None), (1, "moved"), (2, "asked"), (3, "shown")):
                    if flag is None or any(entries[name][flag] for name in listing):
                        listing.sort(key=lambda name, step=step: self._shifted(entries[name]["k"][step], delta.get(name, 0)))
                ordered = [rows[name] for name in listing]
            with meter.timed("hub.part.tail"):
                out = self._tail(ordered, int(snap["extra"].get("hidden") or 0), False)
        out["_aux"] = {"everything": self.everything, "computed": len(fresh), "dup": False, "rows": entries, "folders": folders}
        return out

    @staticmethod
    def _shape_ok(snap: Dict[str, Any]) -> bool:
        """May a partial build change the set of rows or the status of one (a task made, closed, opened again)? Only while no closed task is left out of the list (`hidden` is 0); `_rows_part` then also
        checks that the closed ones still fit in what the board shows, so no row comes in or goes out for it. Else the whole table is built."""
        return not int(snap["extra"].get("hidden") or 0)

    def off_work_sets(self) -> Tuple[List[str], List[str]]:
        """What the page counts for Off work (1.8.25), after the link to VS Code: (the tasks that wait for the person or are not at work, the tasks the board shows as working). A chat that asks "Allow this
        command?" is a wait, and so is a plan to approve while the agent is mid-turn, whatever the hook log says; a task the board shows as working and that waits for nothing is left."""
        waits, works = [], []
        for row in self.rows()["rows"]:
            if row.get("status") != "open" or row.get("paused_since"):
                continue
            name = str(row.get("task") or "")
            if row.get("state") != "working" or (tasklife.waits_for_person(str(row.get("waiting_why") or row.get("after_turn") or "")) and not starting_now(row)):  # a task the board just told to go on is at work
                waits.append(name)
            else:
                works.append(name)
        return waits, works

    def waiting_names(self) -> List[str]:
        return self.off_work_sets()[0]

    def apply_checks(self, row: Dict[str, Any]) -> None:
        """Set the checks a reopened task was waiting for (`taskreview.apply_pending`, the code path of `review set`), then show them on the row. Never raises: a look at the board must not fail over it."""
        try:
            if taskreview.apply_pending(self.root, str(row["task"])):
                noted(self.root, str(row["task"]), "review set")
                row["checks"] = tasklife.checks_of(tasks.read(self.root, row["task"]) or {}, self.root, str(row["task"]))
            row.pop("pending_checks", None)
        except Exception:  # noqa: BLE001
            pass

    def task_is_open(self, task: str) -> bool:
        """Is this task (as an approval entry names it: its folder) open? A task that cannot be read is not."""
        try:
            return (tasks.read(self.root, task) or {}).get("status") == "open"
        except Exception:  # noqa: BLE001
            return False

    def void_elsewhere(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """The person voids calls that belong to no open task (1.7.38, C13 FR 25): the page lists them (`held_elsewhere` of the rows) and the codes it sends are checked again here, so a call of an open task is never voided by this."""
        if "dismiss action" not in self.actions:
            raise CommandError(say("serve.action.off", action="dismiss action"))
        codes = [str(code) for code in data.get("codes") or []] if isinstance(data.get("codes"), list) else []
        done = outbox.void_elsewhere(self.root, codes, self.task_is_open)
        return {"voided": done, "count": len(done)}

    SWEEP_EVERY = 5.0  # seconds between two looks at what the server does on its own clock

    def sweep_loop(self, wait: Optional[Callable[[float], bool]] = None) -> None:
        """What the server does on its own clock. (1.9.4: it no longer closes a promoted task: that waits for the person's Accept.) `wait` gives the time between two looks (it returns True when the server stops); the tests pass their own."""
        wait = wait or self.sweeping.wait
        while not wait(self.SWEEP_EVERY):
            with meter.timed("bg.sweep"):
                try:
                    self.eventbox.follow()  # the events: start what may start, follow the unattended tasks, end them at their deadline
                except Exception:  # noqa: BLE001 - a helper: the next look tries again
                    pass
                try:
                    self.flowbox.follow()  # after the events: a flow at the end of the watch hours reads what became of them
                except Exception:  # noqa: BLE001 - a helper: the next look tries again
                    pass
                try:
                    self.apply_local()  # H5: Local settings changed while a chat worked: the host is restarted once none works
                except Exception:  # noqa: BLE001 - a helper: the next look tries again
                    continue

    def apply_local(self) -> Dict[str, Any]:
        """H5: the board's agent host gets Local's tool folders, CA bundle and proxy only when it starts. After a change, restart it, but only while no chat works (a restart stops a running
        turn and a question that waits for the person): else say which work, and the sweep restarts it once they are done. `{state: same | restarted | waiting, busy}`."""
        with meter.looking("hoststale"):  # 1.9.6 (D11): the file looks of this check are counted as the host's
            if not self.link.host_stale():
                self.link.waiting_for = []
                return {"state": "same"}
            busy = self.other_chats([])  # what the agent host says runs, from memory: no file of any task is read while a chat works
            if busy:
                self.link.waiting_for = list(busy)
                return {"state": "waiting", "busy": busy}
            names = self.working_tasks()
            busy = names + self.other_chats(names)
        if busy:
            self.link.waiting_for = list(busy)  # 1.10: Settings shows whom a switch of the way waits for
            return {"state": "waiting", "busy": busy}
        self.link.waiting_for = []
        done = self.link.restart_host()
        switched = (done or {}).get("state") == "switched"  # 1.10: the person picked the other way (`cliway`)
        print(say("serve.did", action="switch of the way to the model" if switched else "agent host restart (Local settings)", task="-"), flush=True)
        return {"state": "switched" if switched else "restarted"}

    def start_sweeper(self) -> None:
        threading.Thread(target=self.sweep_loop, daemon=True, name="board-sweep").start()

    # --- watched jobs (1.9, the long job watch: core/watches.py) ------------------------------------------------------

    WATCH_IDLE_S = 60.0  # the longest the watcher sleeps: a job handed over meanwhile is noticed at once (`watch` notice) or by then
    WATCH_ALL_S = 900.0  # between two listings of every task folder for jobs: the net under the notices
    WATCH_JUMP_S = 120.0  # the clock moved this much more than the sleep: the computer slept; every job is looked at at once (LJ-8)

    def watch_heard(self, task: str, part: str) -> None:
        """A notice of a command (`/api/notice`, boardstream.notice): `watch` means a job was handed over: the watcher looks now (LJ-2). Only sets a flag.
        Not a listener of core.notify: a listener in this process would keep the process's own notices from going out (notify sends only when nobody listens), and jobs are handed over by commands only."""
        nudge = getattr(self, "watch_nudge", None)
        if part == "watch" and nudge is not None:
            self.watch_new = getattr(self, "watch_new", frozenset()) | {str(task)}  # a new set each time: the round takes the old one whole
            nudge.set()

    def watch_names(self) -> List[str]:
        """The tasks with a job to look at or an end to tell. Told, not searched: `harness job watch` names its task in a notice (`watch_heard`; it says it again until the board has looked). All task folders are
        listed at the start, after the computer slept, and every WATCH_ALL_S as the net for a notice that never came; not every minute while nothing is watched."""
        now = time.monotonic()
        kept = getattr(self, "watch_known", None)
        if kept is None or now - kept[0] >= self.WATCH_ALL_S:
            kept = (now, set(watches.all_tasks(self.root)))
        fresh, self.watch_new = getattr(self, "watch_new", frozenset()), frozenset()
        names = watches.open_tasks(self.root, sorted(kept[1] | fresh))
        self.watch_known = (kept[0], set(names))
        return names

    def watch_wait(self, seconds: float) -> bool:
        """Sleep until the next look is due, a job is handed over, or the board stops (True)."""
        self.watch_nudge.wait(seconds)
        self.watch_nudge.clear()
        return self.sweeping.is_set()

    def watch_loop(self, wait: Optional[Callable[[float], bool]] = None, clock: Callable[[], float] = time.time) -> None:
        """`bg.watch`: look at the watched jobs whose look is due, one after another, and wake the chats whose jobs ended. A start of the board (and a wake from sleep) looks at every
        watched job at once (LJ-8). One thread for all tasks; the reads run outside every lock."""
        wait = wait or self.watch_wait
        try:
            watches.look_all_now(self.root)
            watches.calling_to_unsure(self.root)  # a board that stopped while it was sending: whether it went is not known; never sent again by the board
        except Exception:  # noqa: BLE001
            pass
        while True:
            with meter.timed("bg.watch"):
                try:
                    delay = self.watch_once()
                except Exception:  # noqa: BLE001 - a look must not end the thread
                    delay = self.WATCH_IDLE_S
            before = clock()
            if wait(delay):
                return
            if clock() - before > delay + self.WATCH_JUMP_S:
                self.watch_known = None  # every task folder is listed again
                try:
                    watches.look_all_now(self.root)
                except Exception:  # noqa: BLE001
                    pass

    def watch_once(self, now: Optional[float] = None) -> float:
        """One round: the looks that are due, then the wakes. Returns how long to sleep."""
        fixed = now
        now = time.time() if now is None else now
        skip = getattr(self, "watch_skip", None)
        if skip is None:
            skip = self.watch_skip = {}  # (task, id) -> until when: a job whose look and whose error mark both failed (a lock) is not tried again every second
        names = self.watch_names()
        for name, watch_id in watches.due(self.root, now, names):
            if skip.get((name, watch_id), 0) > now:
                continue
            found = tasks.read(self.root, f"{tasks.TASKS_DIR}/{name}") or {}
            if found.get("status") != "open":  # closed, archived or gone: no more looks (its record stays in the task folder)
                watches.set_state(self.root, name, watch_id, watches.STOPPED, why="job.task_closed")
            else:
                try:
                    watches.look(self.root, name, watch_id, now=time.time() if fixed is None else fixed)  # each look's own time: the reads before it may have taken minutes
                except Exception:  # noqa: BLE001 - one job's look must not stop the others: it counts as an error and waits its interval, or it would run again at once
                    try:
                        watches.look_failed(self.root, name, watch_id, now)
                    except Exception:  # noqa: BLE001
                        skip[(name, watch_id)] = now + self.WATCH_IDLE_S
                    continue
            notify.changed(self.root, name, "wait")
        for name in names:
            try:
                self.watch_wake(name)
            except Exception:  # noqa: BLE001
                continue
        nxt = watches.next_due(self.root, names)
        if skip:
            skip = {key: until for key, until in skip.items() if until > time.time()}
            self.watch_skip = skip
        return self.WATCH_IDLE_S if nxt is None else max(5.0 if skip else 1.0, min(self.WATCH_IDLE_S, nxt - time.time()))

    def watch_wake(self, name: str) -> str:
        """LJ-13 to LJ-17: wake the task's chat once for its ended jobs. A chat at work is left alone: the Stop hook tells it at the end of its turn (Q6). The jobs are marked
        `calling` before the send; a send with no clear answer is marked `unsure` and never sent again by the board (the page offers it to the person). Returns what happened."""
        ready = watches.ready_to_wake(self.root, name)
        if not ready:
            return ""
        task = f"{tasks.TASKS_DIR}/{name}"
        if (tasks.read(self.root, task) or {}).get("status") != "open":
            return ""
        if not self.link.check(task, "steer"):  # at work: the Stop hook tells it
            return "busy"
        text = watches.wake_text(self.root, name, ready, self.watch_say)  # before any mark: a text that cannot be made leaves the jobs as they were
        ids = [item["id"] for item in ready if watches.told(self.root, name, item["id"], "calling")]
        if len(ids) != len(ready):  # another route (the Stop hook, the person's message, the wait) took some meanwhile: tell only what is still ours
            ready = [item for item in ready if item["id"] in ids]
            if not ready:
                return ""
            text = watches.wake_text(self.root, name, ready, self.watch_say)
        why, _words = self.wake_reason(task, text)
        mark = "message" if not why else ("unsure" if why in ("timeout", "unsure", "error") else "")
        for watch_id in ids:
            self.watch_mark(name, watch_id, mark)
        notify.changed(self.root, name, "wait")
        return mark or why

    @staticmethod
    def watch_say(key: str, /, **values: Any) -> str:
        """The words of a wake message: they name commands (`harness task run record`), so `{command}` is filled as the hooks fill it (it went out unfilled before: F3 of the 2026-12-02 lab)."""
        return messages.text(key, command=cli_command(), **values)

    def watch_mark(self, name: str, watch_id: str, how: str) -> None:
        """Set the `told` of a job the board was calling for: `message` (it went), `unsure`, or "" (refused for a plain reason: tried again at the next round)."""
        def change(items: List[Dict[str, Any]]) -> None:
            for item in items:
                if item.get("id") == watch_id and item.get("told") == "calling":
                    item.update(told=how, told_at=time.time())

        watches.update(self.root, name, change)

    def start_watcher(self) -> None:
        self.watch_nudge = threading.Event()  # set by `/api/notice` (`watch`: a command handed a job over) and by the stop
        threading.Thread(target=self.watch_loop, daemon=True, name="board-watch").start()

    def gh(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """1.8.x, `/api/gh`: start gh's web sign-in (`login`; the page shows its code and address from `/api/ready`), stop it (`cancel`), or name the folder gh is in (`folder`)."""
        step = str(data.get("do") or "")
        if step == "login":
            found = self.link.begin_login()
        elif step == "cancel":
            self.link.cancel_login()
            found = self.link.login_state()
        elif step == "folder":
            launchenv.add_folder(self.root, "gh", str(data.get("path") or ""))  # `which` finds gh.exe on Windows by itself
            found = {"state": "folder"}
        elif step == "logout":  # Settings, Sign out (1.8.34): gh auth logout for github.com, then the host drops the token when no chat works
            try:
                found = self.link.sign_out()
            except ghauth.GhError as error:
                raise ValueError(str(error)) from None
        else:
            raise ValueError("do: login, cancel, folder or logout")
        self.ready.forget_gh()
        if step in ("login", "logout"):
            self.account.forget()  # what was read is about the account before
        print(say("serve.did", action="gh " + step, task="-"), flush=True)
        return {key: value for key, value in found.items() if key != "token"}

    def copilot_account(self, fresh: bool = False) -> Dict[str, Any]:
        """(1.8.38) `/api/copilot-account`: what `copilotacct` last read (`state`: ok, reading, none) and the host's models (`models`: on, off). Never waits for gh."""
        found = self.account.latest(fresh)
        table = getattr(self.link, "model_table", None)
        found["models"] = table() if callable(table) else {"on": [], "off": []}
        return found

    def host(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """O1, `/api/host`: `{do: "restart"}` starts the agent host again (the Enter button of a host that failed). Only while no chat works: a restart stops a running turn. `{state: restarted | waiting, busy}`."""
        if str(data.get("do") or "") != "restart":
            raise ValueError(say("serve.host.do"))
        names = self.working_tasks()
        busy = names + self.other_chats(names)
        if busy:
            return {"state": "waiting", "busy": busy}
        self.link.restart_host()
        print(say("serve.did", action="agent host restart (button)", task="-"), flush=True)
        return {"state": "restarted", "busy": []}

    def ask_stop(self) -> None:
        """1.9.3: the one way to ask this board to stop: SIGTERM, POST /api/shutdown. The main loop of `serve` ends and cleans up; if it does not finish in STOP_DEADLINE seconds the process ends anyway."""
        self.stop_asked.set()
        self.stop_watch.arm()

    def hard_exit(self) -> None:
        """The stop did not finish in time: say so, take the board file away (so a next start does not find a board that is gone), and end the process with no more waiting. The agent host stays (it ends itself when idle). Never raises."""
        try:
            print(say("serve.stop.forced", seconds=int(self.stop_watch.seconds)), flush=True)
        except Exception:  # noqa: BLE001 - the exit below is what matters
            pass
        try:
            if self.serve_path is not None:
                self.serve_path.unlink()
        except Exception:  # noqa: BLE001
            pass
        self.abandon_update()  # 1.9.20: an update that was waiting for the close is not installed here
        if self.next_code:  # a Restart board (or update) asked: the new board starts as it does after a clean stop; no exec is a start that failed, the process ends below either way
            try:
                relaunch(self.next_code, detach=True)
            except BaseException:  # noqa: BLE001 - SystemExit included: the exit below is what matters
                pass
        os._exit(0)

    def host_busy(self) -> List[str]:
        """The tasks and chats that work now (a stop of the agent host would stop them). Never raises: a board that stops must stop."""
        try:
            names = self.working_tasks()
            return names + self.other_chats(names)
        except Exception:  # noqa: BLE001
            return []

    def end_host(self, busy: List[str], out: Any) -> None:
        """The board stops on purpose (its stop button, `--stop`, Ctrl+C): its agent host stops too, so nothing of this copy is left running (a reinstall found its files held).
        A chat that works keeps it: the host ends itself once it is idle (`agenthost.IDLE_TIMEOUT`). Never raises."""
        try:
            if busy:
                print(say("serve.host.left", names=", ".join(busy), minutes=agenthost.IDLE_TIMEOUT // 60), file=out, flush=True)
            elif self.link.stop_host():
                print(say("serve.host.stopped"), file=out, flush=True)
        except Exception as error:  # noqa: BLE001
            print(say("serve.host.left", names=type(error).__name__, minutes=agenthost.IDLE_TIMEOUT // 60), file=out, flush=True)

    def working_tasks(self) -> List[str]:
        """The names of the open tasks whose agent is at work now: the hook log says so and VS Code does not say its chat runs no turn (`idle`), or VS Code says the chat is busy. A restart of the agent host would stop them."""
        found: List[str] = []
        for task in tasks.folders(self.root):
            data = tasks.read(self.root, task)
            if not data or data.get("status") != "open":
                continue
            chat = self.link.chat_of(task)
            busy = chat.get("bound") and chat.get("state") == "busy"
            if busy or (tasklife.at_work(self.root, data) and not (chat.get("bound") and chat.get("state") in CHAT_STILL)):
                found.append(Path(task).name)
        return found

    def other_chats(self, working: List[str]) -> List[str]:
        """The names of the chats the agent host lists as running or waiting for the person that `working_tasks` did not name, a chat of a task or not, in any folder.
        A chat of an open task is named by the task; any other by its title. The host is restarted only while there is none (`apply_local`)."""
        found: List[str] = []
        for chat in self.link.running_chats():
            name = Path(chat["task"]).name if chat["task"] else chat["title"].strip() or say("restart.chat.untitled")
            if name not in working and name not in found:
                found.append(name)
        return found

    def page(self) -> str:
        found = self.rows()
        start = self.hub_start(found)
        return taskhtml.board_page(found["rows"], found["as_of"], 0, serve=self.serve_info({"archive_to": found["archive_to"], "vscode": found["vscode"], "kb_found": found["kb_found"], "space": found["space"]}, self.refresh), hidden=found["hidden"], linked=True, start=start)

    def desk(self, name: str, trace_tree: bool = False) -> Dict[str, Any]:
        with filecache.one_pass():  # 1.9.x: as in `rows`: a file is checked once for the whole page
            found = self._desk(name, trace_tree)
        self.hub_behind(name, found)
        return found

    HUB_SAME = ("state", "waiting", "waiting_why")  # what a task page and the row of its task both say

    def hub_behind(self, name: str, found: Dict[str, Any]) -> None:
        """1.9.x: a task page reads the task's files itself, so it can know a change before the hub has looked (a hook of a process that sends no notice: the hub's
        own look is every few seconds). Slow-copy measurement, 2026-11-26: the header of the task page was up to 2.5 s ahead of the List, the Lobby and the badge.
        When the page just built says something else than the hub's row, the hub is told at once and every other place follows within one build.
        Once for each difference: a pair that never agrees must not make the hub build at every poll of the page. No disk, no lock; a read stays a read."""
        if self.hub is None:
            return
        try:
            row = self.hub.current()["rows"].get(name)
            if row is None:
                return
            mine = [found.get(key) for key in self.HUB_SAME]
            if mine == [row.get(key) for key in self.HUB_SAME]:
                self.hub_told.pop(name, None)
                return
            mark = json.dumps(mine, sort_keys=True, default=str)
            if self.hub_told.get(name) == mark:
                return
            if len(self.hub_told) > 500:
                self.hub_told.clear()
            self.hub_told[name] = mark
            meter.add("hub.behind")
            self.hub.touch(name)
        except Exception:  # noqa: BLE001 - telling the hub is a help, never a reason for a task page to fail
            return

    def _desk(self, name: str, trace_tree: bool = False) -> Dict[str, Any]:
        found = taskdesk.desk(self.root, name, self.served, trace_tree)  # the tree reads whole logs: only for a Trace tab that is open
        return self.decorated(found)

    def decorated(self, found: Dict[str, Any]) -> Dict[str, Any]:
        """What the board adds to the task's keys: its chat, the sub-agent line, the host's state, the wait and the ask, the steer and stop buttons, the settings. Shared by `_desk` and the `core` part."""
        chat = self.link.chat_of(found["task"], found["name"])
        recent = chat.pop("recent", "")
        data = tasks.read(self.root, found["task"]) or {}
        run = eventpage.desk_mark(self.root, data) if data.get("unattended") else None
        if run:
            found["unattended"] = run  # a task an event started, not yet taken over: its chip, and the words of the card that waits
        sub = chat.pop("sub", None) or tasksub.from_hooklog(self.root, data)  # the chat's own line; else the hook log's
        if chat.get("bound"):
            chat.update(self.link.context_card(found["task"]))
        found["chat"], found["sub"], found["recent"], found["vscode"] = chat, sub, recent, self.link.status()
        files = found.get("state") == "working"  # 1.9.2 (U8): what the files and hooks said, before the chat was asked
        self.settle(found)
        health.with_context(self.root, found, chat)
        if found["status"] == "open" and not starting_now(found) and (chat.get("guard") or {}).get("state") != "unjudged":  # (hook extension) a call nobody judged is denied by the board: Copilot's own question about it is not shown
            taskboard.with_ask(found, self.link.ask_of(found["task"]), tuple(self.served), self.root)
        if chat.get("state") == "busy" and found["status"] == "open" and "steer" in self.served:
            found["actions"] = [item for item in found["actions"] if item["action"] not in ("steer", "stop")] + [{"action": "steer", "command": ""}, {"action": "stop", "command": ""}]
        self.show_row(found, files)  # 1.9.2 (U8): the same last step as the list's rows: the head of the page and the list never differ
        found["settings"] = self.settings_of(found["task"])
        found["reply_lang"] = chatsend.reply_of(self.root, found["task"])
        row = self.peek_row(found["name"])  # the head of the task page: time and credits of all rounds, and the brain level when the board has one (memory only, never a build)
        found["brief"] = (row or {}).get("brief") or found.get("brief")
        if isinstance((row or {}).get("think"), dict):
            found["think"] = row["think"]
        return found

    def with_event_head(self, task: str, answer: Dict[str, Any]) -> Dict[str, Any]:
        """`answer` with `lead` on the item of an event's first message (the link builds its items without the task)."""
        sent = [item for item in answer.get("items") or [] if item.get("event")]
        lead = eventpage.head(self.root, tasks.read(self.root, task) or {}) if sent else ""
        for item in sent if lead else ():
            item["lead"] = lead
        return answer

    def live_answer(self, task: str, rev: str, have: int) -> Dict[str, Any]:
        """1.9.2 (U8): `VsLink.live` for the task folder `task`, with its state as the board's rows say it (`row`: `{state, why, v, since}` from the hub's last row, from memory: no build, no file). The `rev` of the answer ends in `|<state_v>`
        (the page sends it back as it got it): when the row's state changed (the suffix the page sends is older) and the chat did not, the chat is answered again (items the page has stay stubs) so the new state reaches the page; otherwise `same`. A rev with no suffix gets the plain answer with the suffix and `row` added. The chat's own
        `state` stays in the answer: the feed needs it. A task the hub does not hold has no `row` and the plain answer."""
        row = self.peek_row(self.row_name(task))
        base, _, seen = rev.rpartition("|") if "|" in rev and rev.rpartition("|")[2].isdigit() else (rev, "", "")
        if row is None or not row.get("state_why"):
            return self.with_event_head(task, self.link.live(task, base, have))
        version = int(row.get("state_v") or 0)
        jobs = row.get("watch")
        mark = str(version) + ("%010d" % int(hashlib.sha256(json.dumps(jobs, sort_keys=True).encode("utf-8")).hexdigest()[:8], 16) if jobs else "")  # the watched jobs of the row count too: a look, an end or a button of the page shows at once
        moved = bool(seen) and seen != mark  # the page holds an older state of this row than the board has
        answer = self.link.live(task, (base + "~" if base else "") if moved else base, have)  # "~": a rev that never matches, so the chat is answered again, but `have` still counts (a rev of this chat), so the items the page holds stay stubs
        if answer.get("same"):
            return {"rev": rev, "same": True}
        out = dict(self.with_event_head(task, answer))
        out["rev"] = f"{answer.get('rev', '')}|{mark}"
        out["row"] = {"state": row["state"], "why": row["state_why"], "v": version, "since": str(row.get("working_since") or ""), **({"promoted": str(row["promoted_wait"])} if row.get("promoted_wait") else {}), **({"watch": jobs} if jobs else {})}
        return out

    def peek_row(self, name: str) -> Optional[Dict[str, Any]]:
        """The row of the task in the hub's last snapshot, from memory (`peek` never builds); None without one."""
        try:
            snap = self.hub.peek() if self.hub is not None and hasattr(self.hub, "peek") else None
            found = snap["rows"].get(name) if snap is not None else None
            return found if isinstance(found, dict) else None
        except Exception:  # noqa: BLE001 - the head then shows no numbers
            return None

    def part_value(self, name: str, part: str) -> Dict[str, Any]:
        """The keys of one part of the task page (1.9.x, taskparts). `core` is decorated like the desk and tells the hub when the page is behind its row."""
        with filecache.one_pass():
            if part != taskparts.CORE:
                return taskparts.part_value(self.root, name, part, self.served, self.hub_row(name))
            with filecache.lenient() as late:  # 1.9.x: the core never waits for a walk of the task folder when it had one before: it uses that one, and a new one is made below
                found = self.decorated(taskparts.core(self.root, name, self.served))
            late = list(late)
        if late:
            self.walk_again(name, late)
        self.hub_behind(name, found)
        return found

    def walk_again(self, name: str, late: List[Any]) -> None:
        """1.9.x: the core was built on the last walk of the task folder (`filecache.lenient`); make the walk again in a thread of its own, keep it, and tell the hub (no drop: the walk is the fresh one) so the page asks for the
        core again and gets the version that rests on it. One thread for each task at a time; a failing walk is only counted."""
        with self.part_guard:
            if name in self.walking:
                return
            self.walking.add(name)

        def work() -> None:
            try:
                for key, make in late:
                    filecache.refresh(key, make)
                meter.add("part.core.walked")
                if self.hub is not None:
                    self.hub.touch(name, walk=False)
            except Exception:  # noqa: BLE001 - a background help: the next core asks again
                meter.add("part.core.walk_failed")
            finally:
                with self.part_guard:
                    self.walking.discard(name)

        threading.Thread(target=work, name="core-walk", daemon=True).start()

    def hub_row(self, name: str) -> Optional[Dict[str, Any]]:
        """The row the hub holds for the task, or None: a part of the task page takes the task's folder and whether it is open from it, with no walk of the folder."""
        if self.hub is None:
            return None
        try:
            found = self.hub.current()["rows"].get(name)
            return dict(found) if isinstance(found, dict) else None
        except Exception:  # noqa: BLE001 - the part then builds the row itself
            return None

    def part_link_view(self, task: str, name: str) -> Dict[str, Any]:
        """1.9.x: what `decorated` shows of the chat link and of the board's own "starting" mark, for the signature of `core`. All memory (the link's own lock, no file, no call to the host)."""
        link = self.link
        with self.started_lock:
            began = self.started.get(task)
            starting = [began["what"], began["since"]] if began else None
        return {"chat": link.chat_of(task, name), "card": link.context_card(task), "status": link.status(), "ask": link.ask_of(task), "turn": link.turn_mark(task), "made": link.made_stage(name),
                "options": link.chat_options(task), "models": link.model_list(), "starting": starting}

    def part(self, name: str, part: str, have: Any = 0, look: bool = False, shown: bool = False) -> Dict[str, Any]:
        """The answer of `/api/part`: `{"same": true}`, or `{"v", "value"}` (a version is kept for each part of each task). Raises KeyError for a part not known, CommandError for a task not there.
        1.9.x: `{"same": true}` also from a memo, with no build and no file read, when nothing the part depends on moved (`taskparts.Memo`). `look`: the person just opened the tab or came back: always built.
        `shown`: the part belongs to the open tab (a shorter keep time)."""
        if not taskparts.known(part):
            raise KeyError(part)
        with self.part_guard:
            lock = self.part_locks.setdefault((name, part), threading.Lock())
        with lock:  # one build of a part of a task at a time: a value built earlier never gets the higher number
            memo = getattr(self, "part_memo", None)
            seen = None
            if memo is not None and self.hub is not None:
                try:  # taken BEFORE the build: a change while it runs makes the next ask build again
                    mark = self.hub.mark(name)
                    row = self.hub_row(name)
                    row_v = row.get("v") if row else None
                    sig = taskparts.signature(self.root, row.get("task") if row else None, name, part, self.part_link_view)
                    seen = (mark, row_v, sig)
                except Exception:  # noqa: BLE001 - no memo this time, the part is built
                    seen = None
            if seen is not None and memo.hit(name, part, have, seen[0], seen[1], seen[2], shown=shown is True, look=look is True, clock=bool(part == taskparts.CORE and row and self._clock_names({name: row}))):
                meter.add("part.same.memo")
                return {"same": True}
            found = taskparts.answer(self.versions, name, part, self.part_value(name, part), have)
            meter.add("part.computed")
            if seen is not None:
                memo.remember(name, part, have if found.get("same") else found["v"], seen[0], seen[1], seen[2])
            return found

    def first_desk(self, name: str) -> Dict[str, Any]:
        """`DATA.desk` of the first HTML: `core` and the placeholders of the other parts."""
        found = self.part(name, taskparts.CORE, 0)
        return taskparts.first(found["value"], found["v"])

    def settings_of(self, task: str) -> Dict[str, Any]:
        """The row `Task settings` of the task page: the checks (0 to the cap), and the model and thinking level of the messages the board sends, from the models the host lists."""
        data = tasks.read(self.root, task) or {}
        model = chatsend.model_of(data) or {}
        return {"n": taskreview.state_of(data)["n"], "after_n": taskreview.after_n(data), "max_n": taskreview.settings(self.root)["max_n"], "model": model.get("id", ""), "thinking": (model.get("config") or {}).get("thinkingLevel") or (model.get("config") or {}).get("tier", ""), "context": (model.get("config") or {}).get("contextSize", 0), "options": self.link.chat_options(task),
                "models": self.link.model_list(), "ready": bool(self.link.status()["ready"]), "sub": self.sub_chip(data)}

    @staticmethod
    def sub_chip(data: Dict[str, Any]) -> Dict[str, Any]:
        """1.9.5: what the Subagents chip of the task head needs beyond the checks: how many workers at once, the Credits limit and what was spent (`subagents.status_of` without reading a file). A helper: nothing known gives 1 worker and no limit."""
        try:
            found = subagents_state.status_of(data, read=False)
            state = subagents_state.state_of(data)
            return {"workers": int(found.get("workers") or 1), "credits": state.get("credits"), "spent": found.get("spent")}
        except Exception:  # noqa: BLE001 - the chip then says nothing of workers or the limit
            return {"workers": 1, "credits": None, "spent": None}

    def keep_override(self, key: str, value: Any) -> None:
        """One key of `user.override.json`, the person's own file, next to what is already there (nothing else in it changes). `value` None removes the key."""
        path = config.override_path(self.root, "user")
        kept: Dict[str, Any] = {}
        if path.exists():
            try:
                kept = json.loads(path.read_text(encoding="utf-8-sig"))
            except ValueError as error:
                raise CommandError(say("serve.language.broken", file=str(path), error=error)) from None
            if not isinstance(kept, dict):
                raise CommandError(say("serve.language.broken", file=str(path), error="not an object"))
        if value is None:
            kept.pop(key, None)
        else:
            kept[key] = value
        state.atomic_write(path, kept)

    def set_language(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """The `language` setting of the harness (`en` or `zh`), written to `user.override.json` next to what the person already keeps there, as `task archive --remember` does. A paired browser only.
        The board reads it again at once (`sync_language`), so the answer already carries the new language and an open page loads its texts again."""
        if "copilot_way" in data:  # 1.10: the way to the model on this computer: `host` (the board's own agent host) or `cli` (Copilot CLI); switched at once when no chat works, else once they are done (the sweep)
            way = str(data.get("copilot_way") or "").strip().lower()
            if way not in cliway.WAYS:
                raise CommandError(say("serve.refused.request"))
            self.keep_override(cliway.WAY_KEY, way)
            cliway.forget()
            switch = self.apply_local()
            self.ready.dirty = True
            return {"copilot_way": cliway.chosen(self.root), "switch": switch}
        if "models" in data:  # (1.9) who picks the model: `harness` (the default; the person has the brain slider) or `me`. Kept in the same file as the language; alone, or with a language
            who = str(data.get("models") or "").strip().lower()
            if who not in thinkfacts.MODES:
                raise CommandError(say("serve.refused.request"))
            self.keep_override(thinkfacts.MODE_KEY, who)
            if "language" not in data:
                return {"language": messages.language(), "models": thinkfacts.mode(self.root)}
        wanted = str(data.get("language", "")).strip().lower()
        if wanted not in messages.LANGUAGES:
            raise CommandError(say("serve.language.bad"))
        forced = os.environ.get(messages.ENVIRONMENT, "").strip().lower()
        if forced and forced != wanted:
            raise CommandError(say("serve.language.env", name=messages.ENVIRONMENT))  # the environment wins over the file: writing the file would change nothing
        self.keep_override("language", wanted)
        self.language_stamp = []  # the file is new: read it at once
        return {"language": self.sync_language(), "models": thinkfacts.mode(self.root)}

    def desk_page(self, name: str, took: Optional[Dict[str, float]] = None) -> str:
        """The page of a task. `took`, when given, gets the seconds of each part (F8: the log line for a page slower than SLOW_CALL)."""
        marks = took if took is not None else {}
        began = time.monotonic()
        data = self.first_desk(name)  # 1.9.x: the page loads in parts (taskparts)
        marks["desk"], began = time.monotonic() - began, time.monotonic()
        info = self.serve_info({}, DESK_REFRESH)
        marks["info"], began = time.monotonic() - began, time.monotonic()
        page = taskhtml.desk_page(data, info, linked=True, start=self.hub_start())
        marks["html"] = time.monotonic() - began
        return page

    def report_info(self, name: str) -> Tuple[str, Dict[str, Any], Optional[Dict[str, Any]]]:
        task = task_ops.resolve(self.root, name)
        info, now = taskboard.insight(self.root, task)
        info = taskboard.with_gate(self.root, task, info)
        info["perf"] = perfreview.summary_view(self.root, task)  # the Agent Performance Review of this task (1.7.41): its free accounts, the review's one line; never raises
        return task, info, now

    def perf_page(self, name: str) -> str:
        """The Agent Performance Review page of a task (1.7.41): the accounts per prompt, the facts, the review's findings, the notes of each prompt, the call timeline."""
        task = task_ops.resolve(self.root, name)
        return taskhtml.perf_page(perfreview.page_data(self.root, task), linked=True)

    def report_page(self, name: str) -> str:
        """The time-and-usage page as the server sends it: the Gate verdicts have buttons, and the page can be saved."""
        _task, info, now = self.report_info(name)
        return taskhtml.task_page(info, 0, now, serve={"actions": self.served}, linked=True)

    def saved_report(self, name: str) -> Tuple[str, str]:
        """The same page as one file to keep or send (file name, page): as of now, verdicts shown, no buttons, no calls."""
        _task, info, now = self.report_info(name)
        stem = re.sub(r"[^\w.-]+", "-", info["name"]).strip("-.") or "task"
        return f"{stem}-report-{time.strftime('%Y-%m-%d')}.html", taskhtml.saved_report(info, now)

    def keep_report(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """1.9: write the report page (`saved_report`) to `.workspace/reports/tasks/<task>/<file name>`. A folder or file that is a link is refused; the file is written in one step."""
        task = self.named(data)
        filename, page = self.saved_report(task)
        folder = self.root / common.TASK_REPORTS_DIR / task_ops.name_of(task.replace("\\", "/"))
        target = folder / filename
        for one in (self.root / ".workspace", self.root / common.REPORTS_DIR, self.root / common.TASK_REPORTS_DIR, folder, target):
            if one.is_symlink() or (one.exists() and one != target and not one.is_dir()) or (one == target and one.exists() and not one.is_file()):
                raise CommandError(say("serve.report.unsafe", path=str(one.relative_to(self.root)).replace("\\", "/")))
        half = target.with_name(target.name + ".tmp")  # `replace_text` writes this first: a link there would send the page somewhere else
        if half.is_symlink():
            raise CommandError(say("serve.report.unsafe", path=str(half.relative_to(self.root)).replace("\\", "/")))
        try:
            common.replace_text(target, page)
        except OSError as error:
            raise CommandError(say("serve.report.failed", error=str(error)))
        print(say("serve.did", action="save report", task=folder.name), flush=True)
        return {"file": str(target.relative_to(self.root)).replace("\\", "/"), "name": filename}

    def named(self, data: Dict[str, Any]) -> str:
        """The task a page named: a name is needed (an empty one would pick the one open task, and a verdict must not go by luck)."""
        if not str(data.get("task", "")).strip():
            raise CommandError(say("gate.refused.task"))
        return task_ops.resolve(self.root, str(data["task"]))

    def verdict(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """The person's verdict on one Gate block (right, wrong, unsure; empty takes it back). Any task, closed ones too: the report of a closed task is read later."""
        task = self.named(data)
        found = gatereview.set_verdict(self.root, task, str(data.get("id", "")), str(data.get("verdict", "")))
        taskboard.refresh_report(self.root, task)
        return {"gate": found}

    def export(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Write a sample for each block judged wrong (`.harness/eval/fixtures/gate/<rule>/`)."""
        task = self.named(data)
        done = gatereview.export(self.root, task)
        taskboard.refresh_report(self.root, task)
        return {"files": done["files"], "gate": done["section"]}

    def snapshot(self, name: str) -> Tuple[str, str]:
        """The task page as one file to keep or send (file name, page): as of now, no buttons, nothing that talks to a server.
        The commands the buttons would copy and the link to the time-and-usage page mean nothing away from this board: they are left out."""
        found = self.desk(name)
        found["actions"], found["report"] = [], ""
        script_runs = [run for item in (found.get("scripts") or {}).get("dev") or [] for run in item.get("runs") or []]
        callrecord.with_outputs(self.root, found["task"], list({id(row): row for row in (found.get("calls") or []) + script_runs}.values()))  # a saved copy asks no server: each call takes its output along, cut short
        taskfiles.embed(self.root, found["task"], found["files"])
        for item in found["files"]:  # a picture of the Files tab comes in as its own bytes
            if item["kind"] == "image":
                node = {"t": "img", "src": item["path"]}
                taskdesk.embed_images(self.root, name, node)
                item["data"] = node.get("data", "")
        for past in found["rounds"]:
            taskfiles.embed(self.root, found["task"], past["files"])
        taskdesk.embed_images(self.root, name, [found["docs"], found["test"], [item.get("doc") for item in found["files"]]])
        for item in found["outbox"]:  # W10-04: the copy goes to others: the code of a held call would approve it
            item["code"] = ""
        home = json.dumps(str(Path.home()), ensure_ascii=False)[1:-1]
        if len(home) > 1:  # W10-04: nor the person's home folder: `~` in its place
            found = json.loads(json.dumps(found, ensure_ascii=False).replace(home, "~"))
        stem = re.sub(r"[^\w.-]+", "-", found["name"]).strip("-.") or "task"
        return f"{stem}-{time.strftime('%Y-%m-%d')}.html", taskhtml.desk_page(found)

    def intake(self, action: str, task: str, data: Dict[str, Any]) -> Dict[str, Any]:
        """What the Intake tab asks for. The names and the text come from a page: each call checks them."""
        import base64

        if action == "upload":
            try:
                raw = base64.b64decode(str(data.get("data", "")), validate=True)
            except ValueError:
                raise CommandError(say("inbox.image_bad", n=1)) from None
            return intake.add_file(self.root, task, str(data.get("name", "")), raw, bool(data.get("include_hidden")))
        if action == "paste":
            return intake.paste(self.root, task, str(data.get("name", "")), str(data.get("text", "")), str(data.get("kind", "csv")))
        if action == "init":
            chosen = data.get("domains")
            return intake.init(self.root, task, [str(item) for item in chosen] if isinstance(chosen, list) else None)
        if action == "read":
            return intake.read_for_edit(self.root, task, str(data.get("path", "")))
        if action == "save":
            return intake.save_text(self.root, task, str(data.get("path", "")), str(data.get("text", "")))
        if action == "reset":
            return intake.reset_file(self.root, task, str(data.get("path", "")))
        if action == "delete":
            return intake.delete_file(self.root, task, str(data.get("path", "")))
        if action == "rename":
            return intake.rename_file(self.root, task, str(data.get("path", "")), str(data.get("name", "")))
        if action == "delete_many":
            chosen = data.get("paths")
            return intake.delete_files(self.root, task, [str(item) for item in chosen] if isinstance(chosen, list) else [])
        raise CommandError(say("serve.refused.request"))

    def archive(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Move closed tasks out of the repository (`task archive`). `step`: `preview` says what would move; `act` moves them.
        The browser must be paired; no code is typed, for it changes no repository and an agent may do it with the person's yes."""
        if "archive" not in self.actions:
            raise CommandError(say("serve.action.off", action="archive"))
        names = data.get("tasks")
        if not isinstance(names, list) or not names or len(names) > MAX_ARCHIVE or not all(isinstance(name, str) and name for name in names):
            raise CommandError(say("serve.refused.request"))
        apply = str(data.get("step", "preview")) == "act"
        result = taskarchive.archive(self.root, names, False, str(data.get("to", "")).strip(), apply, bool(data.get("remember")) and apply)
        if apply:
            print(say("serve.did", action="archive", task=", ".join(result["archived"])), flush=True)
            self.space.again()  # the advice to archive goes as soon as the folders are measured again
        return result

    def idle(self, action: str, task: str) -> bool:
        """The page may be ten seconds old: before any action, look again whether the agent is in the middle of a turn (it may be answering a doubt). VS Code's own word that the bound chat
        runs no turn wins over the hook log (1.6.105). True when the agent is not at work by that word only: a check of its own further on is told so."""
        found = task_ops.resolve(self.root, task)
        data = tasks.read(self.root, found)
        if data is None or not tasklife.at_work(self.root, data):
            return False
        chat = self.link.chat_of(found)
        if chat.get("bound") and chat.get("state") in CHAT_STILL:
            return True
        raise CommandError(say("serve.busy"))

    def close(self, name: str, reason: str = "", void: bool = False, seen: Any = None) -> Dict[str, Any]:
        """Close a task (`task close`): the report is written, the session lets go. The folder stays; `task open` opens it again.
        The browser must be paired; no code is typed, for it undoes nothing that cannot be undone. `reason`: what the person typed in the dialog (like `task close --reason`); else the page's own words.
        Calls of the task that still wait for the person are void when it closes (1.7.38, C13 M2): the page lists them and asks first, as Accept and close does, and `void` says the person said yes; without it the close
        is refused and the answer says how many wait. `seen` (F3): the codes the page listed; a call that came after the list is not void by that yes."""
        if "close" not in self.actions:
            raise CommandError(say("serve.action.off", action="close"))
        self.idle("close", name)
        waiting = accept.held(self.root, name)
        if accept.unseen(waiting, void, seen):
            raise CommandError(say("serve.close.held", count=len(waiting)))
        words = reason.strip()[:500]
        result = task_ops.close(self.root, name, words or say("serve.close.reason"), check_todo=False, todo_note=words or say("serve.close.reason"))
        print(say("serve.did", action="close", task=task_ops.name_of(result["task"])), flush=True)
        return result

    def batch(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Approve held calls of a task together with one code (1.7.38, C13 F3 AP). `step` preview: the code of the list the person ticked (`outbox.batch_preview`); act: approve those calls, each as if alone
        (`outbox.approve_batch`: the code is checked against the list, a call that names files must have been viewed and its files unchanged; nothing is approved unless all hold). The agents that wait are told, as for one call."""
        if "approve-action" not in self.actions:
            raise CommandError(say("serve.action.off", action="approve-action"))
        codes = [str(code) for code in data.get("codes") or []] if isinstance(data.get("codes"), list) else []
        try:
            if str(data.get("step", "act")) == "preview":
                return outbox.batch_preview(self.root, codes, self.batch_salt)
            if str(data.get("step", "act")) == "check":  # 1.9.4 (D7): the code is looked at when Approve is pressed, before the board holds the press; nothing is used up
                outbox.check_batch_code(self.root, codes, str(data.get("code", "")), self.batch_salt)
                return {"ok": True}
            before = {str(item.get("code")): item for item in (self.entry(code) for code in codes) if item}  # as for one call, no wait for the agent to stop (1.8.31: CALL_DECISIONS)
            result = outbox.approve_batch(self.root, codes, str(data.get("code", "")), self.batch_salt, data.get("seen") if isinstance(data.get("seen"), dict) else {}, interactive=True)
        except outbox.BatchRefused as error:
            refusal = CommandError(str(error))
            refusal.changed = list(error.files)
            refusal.wrong = bool(getattr(error, "wrong", False))
            raise refusal from None
        except ValueError as error:
            raise CommandError(str(error)) from None
        calls = result["calls"]
        task = str(calls[0]["task"]) if calls else ""
        if task:
            with task_ops.locked(self.root, task_ops.resolve(self.root, task)) as held:  # the record of the task: each call was approved, with the batch it was in and the files it was approved with
                for call in calls:
                    task_ops.note(held, "approve-call", str(call["code"]), code=call["code"], batch=result["count"], files={key: str(value)[:12] for key, value in (call.get("files") or {}).items()}, system=call.get("system", ""), env=call.get("env", ""))
            noted(self.root, task, "approve-action")
            stood = [(code, self.place_of(before[code])) for code in (call["code"] for call in calls) if code in before]
            result["agent"] = self.after_decision(task, stood, messages.text("desk.outbox.tell.body", calls=self.runs_words([code for code, _place in stood])))
        return result

    def check_typed(self, code: str, task: str = "") -> None:
        """1.9.4 (D7): CommandError (with `wrong`) when `code` is not the code of a call that waits (W2-01: of `task`, when named)."""
        try:
            outbox.check_code(self.root, str(code or ""), str(task or ""))
        except ValueError as error:
            refusal = CommandError(str(error))
            refusal.wrong = True
            raise refusal from None

    def check_before_hold(self, path: str, data: Dict[str, Any]) -> None:
        """1.9.4 (D7): an Approve the board is about to hold (`/api/act` approve-action, `/api/batch`) is checked first: a wrong code is refused now and nothing is held. The page asks first with `step: check`; this is the same
        look for a call that comes without it."""
        if path == "/api/act" and str(data.get("action", "")) == "approve-action":
            self.check_typed(str(data.get("code", "")), str(data.get("task", "")))
        elif path.endswith("/batch"):  # `/api/batch`
            codes = [str(one) for one in data.get("codes") or []] if isinstance(data.get("codes"), list) else []
            try:
                outbox.check_batch_code(self.root, codes, str(data.get("code", "")), self.batch_salt)
            except ValueError as error:
                refusal = CommandError(str(error))
                refusal.changed = list(getattr(error, "files", []) or [])
                refusal.wrong = bool(getattr(error, "wrong", False))
                raise refusal from None

    def act(self, action: str, task: str, step: str, code: str = "", n: Any = None, env_name: str = "", who: str = "", reason: str = "", note: str = "", seen: Any = None, void: bool = False, voids: Any = None, no_wake: bool = False, words: str = "", think: Any = None, only: Any = None, push: Any = None, pr: Any = None) -> Dict[str, Any]:
        """Run one action. `no_wake` (an approval of `WAKING`; 1.8 for the plan, then the requirement and the promote too): the board sends the agent nothing; the "go on" card stays for the person. `words` and `think` (1.9, an approval that wakes the agent): what the person
        adds for the agent, sent with the go-on message, and the thinking level to keep on the task from now. Both are checked before the approval is made, and neither is used with `no_wake`. `step`: `preview` or `act` for an approval; pause and resume act at once. `env_name` and `who` are for `task allow` and `task link` only; `reason` and `note` for `dismiss action`;
        `seen` for `approve-action` only: what the person saw when they pressed View (`outbox.approve_action`)."""
        if step == "act" and not no_wake and (words or think is not None):
            if len(words) > chatsend.MAX_NOTE:
                raise CommandError(self.refusal("text.long"))
            if think is not None and (isinstance(think, bool) or not isinstance(think, int) or think not in thinklevel.LEVELS):
                raise CommandError(say("serve.refused.request"))
        if no_wake:
            words, think = "", None
        if action in ALL_AT_ONCE:
            if "pause" not in self.actions:
                raise CommandError(say("serve.action.off", action=action))
            if action == "offwork":
                waits, works = self.off_work_sets()
                result = tasklife.offwork(self.root, interactive=True, waiting=waits, working=works)
            else:
                result = tasklife.onwork(self.root, interactive=True, only=[str(item) for item in only[:500]] if isinstance(only, list) else None)  # 1.9.5: the Undo of Off work takes back just the tasks that Off work put aside
            for name in result.get("paused") or result.get("resumed") or []:
                noted(self.root, name, action)
            return dict(result, board=tasklife.board_said(action, result))  # 1.8.25: the board's answer has no command in it
        if action not in self.actions:
            raise CommandError(say("serve.action.off", action=action))
        if action == "approve-action" and step == "check":  # 1.9.4 (D7): the typed code is looked at when Approve is pressed, before the board holds the press; nothing is used up and nothing is approved
            self.check_typed(code, task)
            return {"ok": True}
        still = False if action in SETTINGS or action in CALL_DECISIONS else self.idle(action, task)
        if action == "accept" and step == "preview":  # the calls of the task that still wait for the person: the page lists them and asks before it closes the task (1.7.38, C13 FB-4)
            return {"held": accept.held(self.root, task)}
        if action == "accept":  # the person accepts the delivered work (1.7.38): the board closes the task; nothing is sent to the chat. `void`: the person said yes to the calls that still wait: they are void now
            result = accept.accept(self.root, task, void=bool(void), seen=voids)
            noted_after = result.get("task") or task
            print(say("serve.did", action="accept", task=task_ops.name_of(noted_after)), flush=True)
            return result
        if action == "dismiss action":  # the person says no to a held call (1.7.7): the code names it, nothing runs. A reason (1.7.38) goes to the agent: at once by its wait, else by a message when its turn ended
            try:
                result = outbox.dismiss_action(self.root, str(code or ""), interactive=True, reason=str(reason or ""), note=str(note or ""), task=str(task or ""))
            except ValueError as error:
                raise CommandError(str(error)) from None
            noted(self.root, task, action)
            result["told"] = self.after_dismiss(result)
            return result
        if action == "task allow" and str(who or "") == "set":  # 1.8.51: the Apply of the Open to the agent dialog: exactly the connections ticked there are open for the task, no code (the person picks them on the page)
            result = tasklife.set_allow_set(self.root, task, [part for part in str(env_name or "").split(",")], interactive=True)
            noted(self.root, result.get("task") or task, action)
            return result
        if action == "task allow":  # the person closes a connection for this task with one click (1.7.6); the same function as `task allow`. Opening one needs the code of a held call that offers it (1.7.38)
            name = " ".join(str(env_name or "").split()).lower()
            on, offer = str(who or "") == "on", None
            if on and name != tasklife.LINKS:
                offer = outbox.offer_for(self.root, task_ops.resolve(self.root, task), str(code or ""), name)
                if not offer:
                    raise CommandError(say("serve.allow.code", name=name or "-"))
            items = (offer or {}).get("scope") == "items"  # 1.8.51: the card of a write to a linked ticket opens the linked items, not the whole connection (that is ticked in the pop)
            result = tasklife.set_allow(self.root, task, tasklife.LINKS if items else name, on, interactive=True, env=str((offer or {}).get("env") or ""))
            if items:
                result["conn"] = name
            if offer:  # the held calls that offered it have done their part: the agent that waits hears at once, one whose turn ended is woken, else the page asks the person to tell it (1.7.38)
                found = result.get("task") or task_ops.resolve(self.root, task)
                stood = {str(item["code"]): outbox.agent_place(item) for item in outbox.pending_for(self.root, found) if any(isinstance(one, dict) and one.get("system") == name for one in item.get("offers") or [])}
                outbox.mark_opened_everywhere(self.root, found, [name])
                result["agent"] = self.after_decision(found, [(each, place) for each, place in stood.items() if (self.entry(each) or {}).get("state") == "opened"], messages.text("desk.outbox.opened.body", names=outbox.opened_words(name, [offer] if offer else [])))  # code -> wait, telling or left: the page turns the card green at once (1.8.55)
            noted(self.root, result.get("task") or task, action)
            return result
        if action == "task link":  # one click, no code: the person names an item of an outside tool in the task, or takes it away (1.7.20); the same function as `task link add|remove`
            if str(who or "") == "on":
                tasklife.check_link_type(self.root, str(env_name or ""))  # a type no installed tool pack gives is refused here, with the types there are (1.7.22)
            result = tasklife.link(self.root, task, str(env_name or ""), str(who or "") == "on", by_person=True)
            noted(self.root, result.get("task") or task, action)
            return result
        if action == "review set":  # one click, no code: the same function as `task review set`; the cap and the history are its own
            result = taskreview.set_by_person(self.root, task, n if isinstance(n, int) and not isinstance(n, bool) else -1, interactive=True)
            noted(self.root, result.get("task") or task, action)
            return result
        if action in FREE:
            result = tasklife.pause(self.root, task, interactive=True, force=still) if action == "pause" else tasklife.resume(self.root, task, interactive=True)
            noted(self.root, result.get("task") or task, action)
            return result
        if action == "reopen":  # 1.8.21: the person opens a closed task again with no chat (no credits); `preview` says first what it will be (same round, a new round, or why not)
            if step == "preview":
                return taskreopen.plan_of(self.root, task)
            result = taskreopen.reopen(self.root, task, seen)
            noted(self.root, result["task"], action)
            return result
        if action == "autorun on":  # 1.8, step 9: autorun starts from the Subagents window (`/api/subagents`: the models, the compact point, the Start order), not from the code window of an approval
            raise CommandError(say("serve.autorun.form"))
        call = runner(self.root, action, task)
        if action == "approve-action" and isinstance(seen, dict):
            held = call
            call = lambda **kw: held(seen=seen, **kw)  # noqa: E731 - the files of the card, as the person saw them (1.7.38, C12 RB-N5)
        if action == "approve-promote" and step == "act" and (push is not None or pr is not None):  # the two choices of the window (docs/13, section 4); none given is the terminal's way: push, no pull request
            plain = call
            call = lambda **kw: plain(push=None if push is None else bool(push), pr=bool(pr), **kw)  # noqa: E731
        stood = self.entry(code) if action == "approve-action" and step == "act" else None  # where the agent stood before the person's yes (1.7.38)
        out = io.StringIO()
        if step == "preview":
            def stop(asked: str) -> str:
                raise Preview(asked)

            try:
                call(reader=stop, interactive=True, out=out)
            except Preview as asked:
                steps, note = list(getattr(out, "steps", []) or []), str(getattr(out, "note", "") or "")  # a promote: the three steps and the note are drawn above the plan (prototype H)
                apart = {line.strip() for line in steps + [note] if line}
                options = getattr(out, "options", None)  # a promote: what the window may offer (Push, Open a pull request)
                return {"screen": [line for line in out.getvalue().splitlines() if line.strip() and line.strip() not in apart], "ask": asked.asked, **({"steps": steps, "note": note.strip()} if steps else {}), **({"options": options} if isinstance(options, dict) else {})}
            except ValueError as error:
                raise CommandError(str(error)) from None
            raise CommandError(say("serve.preview.none"))
        try:
            result = call(reader=lambda _asked: code, interactive=True, out=out)
        except ValueError as error:  # core.outbox says no with a plain error; the page shows it as a refusal
            refusal = CommandError(str(error))
            refusal.changed = list(getattr(error, "files", []) or [])  # a file of the call changed after View: the page asks to press View again
            refusal.wrong = isinstance(error, outbox.WrongCode)
            raise refusal from None
        if action == "approve-action" and step == "act" and result.get("code"):  # the record of the task: this call was approved, alone, with the files it was approved with (F3 AP)
            try:
                with task_ops.locked(self.root, task_ops.resolve(self.root, str(result.get("task") or task))) as held:
                    task_ops.note(held, "approve-call", str(result["code"]), code=result["code"], batch=0, files={key: str(value)[:12] for key, value in (result.get("files") or {}).items()}, system=result.get("system", ""), env=result.get("env", ""))
            except Exception:  # noqa: BLE001 - the call is approved; a missing line must not undo it in the person's eyes
                pass
        noted(self.root, result.get("task") or task, action)
        armed = step == "act" and action == "approve-plan" and not no_wake and self.autorun_armed(str(result.get("task") or task))  # 1.9.2 (N2): "Autorun after the plan is approved" was chosen in New task
        if armed:
            no_wake = True  # the agent is not woken as for a plain approval: autorun starts it with its own order (or, when autorun cannot start, `autorun_after_plan` wakes it as before)
        if step == "act" and action in WAKING and no_wake:  # 1.8: the plan is approved, the agent is not woken: the person starts autorun next, or does something else first (also for the requirement and the promote). The task notes it; the "go on" mark stays
            try:
                with task_ops.locked(self.root, task_ops.resolve(self.root, str(result.get("task") or task))) as held:
                    task_ops.note(held, action + "-nowake", "no message sent to the agent")
            except Exception:  # noqa: BLE001 - the plan is approved; a missing line must not undo it
                pass
            result["agent"] = "none"
            if armed:
                result["agent"] = self.autorun_after_plan(str(result.get("task") or task), words)
        elif step == "act" and action in WAKING:  # 1.7.38, C13 RB-2: a decision that moves the task on wakes the agent by itself, as an approved call does: no second click on "tell the agent"
            if think is not None:
                self.think_keep(str(result.get("task") or task), think)
            self.wake_soon(str(result.get("task") or task), words)  # 1.7.43: in the background; the decision is answered at once, not after VS Code took the message (up to JOB_WAIT on a
            result["agent"] = "sending"  # work computer). A message that does not go leaves the "go on" card, as before
        if stood and stood.get("task"):
            place = self.place_of(stood)
            how = self.after_decision(str(stood["task"]), [(str(stood["code"]), place)], messages.text("desk.outbox.tell.body", calls=self.runs_words([str(stood["code"])])))
            result["agent"] = how.get(str(stood["code"]), "")  # wait, telling or left: the page says so on the green card at once, before its next poll (1.7.38, C12 TB-02; 1.8.55)
        return result

    # --- the agent, after the person decided on a held call (1.7.38) -----------------------------------------------

    def entry(self, code: str) -> Optional[Dict[str, Any]]:
        """The entry of a held call by its code, in any state it is in (None when none)."""
        try:
            return approvals.find(self.root, str(code or ""), approvals.minutes(config.policy_or_empty(self.root, "gate")), file=approvals.ACTIONS)
        except Exception:  # noqa: BLE001
            return None

    # --- 1.8.5: what the page shows between "sent" and "the agent works", and when the chat failed ---------------------------

    def before(self, task: str) -> Dict[str, Any]:
        """How the chat of `task` stands now, taken before the board sends it something: `begin` keeps it, `settle` compares."""
        try:
            chat = self.link.chat_of(task)
            return {"state": str(chat.get("state") or "unknown") if chat.get("bound") else "unknown", "mark": self.link.turn_mark(task)}
        except Exception:  # noqa: BLE001 - a helper: without it the page only shows less
            return {"state": "unknown", "mark": ("", "", "")}

    def begin(self, task: str, what: str, pre: Dict[str, Any]) -> None:
        """The board sent something that makes the agent of `task` work (an answer, a message, an approval's go-on, Try again, a new chat). Until the agent is seen to start, the rows say "starting"."""
        session = ""
        try:
            if what not in NO_RESUME:
                tasklife.resume_on_prompt(self.root, task)  # 1.9.13: the person's words end a pause at once, as their prompt does (`handler.on_user_prompt`): not seconds later, when that hook runs, or when a new chat's agent opens the task
            session = str((tasks.read(self.root, task) or {}).get("session_id") or "")
        except Exception:  # noqa: BLE001 - the mark is for the page; the message went
            pass
        with self.started_lock:
            self.started[task] = {"what": what, "since": utc_now(), "mono": time.monotonic(), "before": pre.get("state") or "unknown", "mark": tuple(pre.get("mark") or ("", "", "")), "session": session}

    def session_of(self, row: Dict[str, Any]) -> str:
        """1.9.13: the task's session now: the list's rows carry it, the task page's row does not (one read of its file then). "" when it cannot be read."""
        if "session_id" in row:
            return str(row.get("session_id") or "")
        try:
            return str((tasks.read(self.root, str(row.get("task") or "")) or {}).get("session_id") or "")
        except Exception:  # noqa: BLE001
            return ""

    def settle(self, row: Dict[str, Any]) -> bool:
        """A row or a task page as the chat shows it (1.8.5), after `trust_chat`. Starting: the board sent something and the agent has not been seen to start; the row says `working`
        with `starting`, and nothing waits for the person yet. Late: two minutes and no start; the row is as it is, with `starting.late`. Error: the chat's last turn failed; the row is
        `error` with the chat's `error`, whatever the hook log says, and keeps what it waited for. True when the state of the row changed (the list is sorted again)."""
        old = row.get("state")
        trust_chat(row)
        task = str(row.get("task") or "")
        chat = row.get("chat") or {}
        state = str(chat.get("state") or "unknown") if chat.get("bound") else "unknown"
        live = row.get("status") == "open" and not row.get("paused_since")
        with self.started_lock:
            mark = self.started.get(task)
        if mark:
            age = time.monotonic() - mark["mono"]
            now = self.link.turn_mark(task)
            ran = now != mark["mark"] and not now[2]  # a new turn that already ended (a fast one); a new turn that runs while the list of sessions still says the old state stays "starting"
            lagging = bool(now[2]) and state in ("idle", "error", "input")  # the chat holds a running turn; the list of sessions has not said so yet
            stage = self.link.made_stage(str(row.get("name") or "")) if mark["what"] in NEW_CHAT_MARKS else ""  # 1.8.50: how far VS Code is with the new chat (asking, sent, opening), told on the page
            bound_early = mark["what"] == "newchat" and not stage and row.get("status") == "open" and self.session_of(row) == mark.get("session", "")
            if bound_early:
                stage = "opening"  # 1.9.13: the board binds a new chat of an open task as soon as VS Code has made it (`vslink._adopt`); its agent has not opened the task yet (the task's session is still the one before)
            closed = row.get("status") == "closed" and not row.get("paused_since") and mark["what"] in CLOSED_MARKS  # 1.8.50: reopen and checks after the close: the task is closed until the agent opens it
            making = (stage in NEW_CHAT_MARKS.get(mark["what"], ()) and mark["what"] != "after" and (row.get("status") == "open" or closed)
                      and (not bound_early or age <= START_LATE + START_FORGET))  # 1.9.13: a new chat on its way: its steps show until the agent opens the task, whatever the chat's state or a pause says
            started = mark["what"] == "after" and stage in ("opening", "")  # checks after the close: the task stays closed; the first turn of the chat runs (or VS Code is done with it)
            if not making and ((not live and not closed) or started or age > START_LATE + START_FORGET or (state != "unknown" and not lagging and (state != mark["before"] or ran))):
                with self.started_lock:
                    if self.started.get(task) is mark:
                        del self.started[task]
                mark = None
            elif (age <= START_LATE and stage not in ("refused", "lost")) or (stage in NEW_CHAT_MARKS.get(mark["what"], ()) and not bound_early):  # VS Code refused the new chat, or the connection went: no start seen, at once; still making it (1.8.7), or a reopen whose first turn runs: no limit
                row["starting"] = {"what": mark["what"], "since": mark["since"], "late": False, "stage": stage}
                if closed:  # the row stays a closed one; the page says the agent was handed it. No Archive while the agent is about to open it
                    if isinstance(row.get("actions"), list):
                        row["actions"] = [item for item in row["actions"] if not (isinstance(item, dict) and item.get("action") == "archive")]
                    return False
                row["state"], row["active"] = "working", False
                for key in WAIT_FIELDS:
                    if key in row:
                        row[key] = ""
                return row["state"] != old
            else:
                row["starting"] = {"what": mark["what"], "since": mark["since"], "late": True, "stage": stage}
        if live and state == "busy" and row.get("waiting_why") in ANSWERED_BY_A_TURN and not tasklife.ended_with_turn(row, chat):  # the chat runs a turn: the agent works, whatever mark the hooks have not taken away yet (not the Stop mark of this very turn: `Shown.decide` holds that end for a moment)
            row["state"] = "working"
            for key in WAIT_FIELDS:
                if key in row:
                    row[key] = ""
        if live and state == "busy" and row.get("state") == "quiet" and recent_start(chat.get("started_at")):  # the chat runs a turn that began a moment ago; the hook log has not written yet (3-13 s on a slow PC)
            row["state"] = "working"
        if live and state == "error":
            row["state"], row["active"] = "error", False
            row["error"] = chat.get("error") if isinstance(chat.get("error"), dict) else {}
        tasklife.hold_while_working(row)  # 1.8.49: while the agent is in a turn, only what holds it waits for the person
        return row.get("state") != old

    def title(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """The display name of a task (1.8.5): one line, at most TITLE_MAX characters, no control characters; empty takes it away. The folder, the agent and the commands keep the task's name."""
        if not str(data.get("task") or "").strip():
            raise CommandError(say("title.refused.task"))
        task = task_ops.resolve(self.root, str(data.get("task", "")))
        if tasks.read(self.root, task) is None:
            raise CommandError(say("title.refused.task"))
        raw = data.get("title")
        if raw is not None and not isinstance(raw, str):
            raise CommandError(say("title.refused.control"))
        title = (raw or "").strip()
        if len(title) > TITLE_MAX:
            raise CommandError(say("title.refused.long", limit=TITLE_MAX))
        if any(ord(char) < 32 or 127 <= ord(char) < 160 or unicodedata.category(char) in ("Cf", "Zl", "Zp", "Cs", "Co") for char in title):  # format characters (zero width, bidi overrides) too
            raise CommandError(say("title.refused.control"))
        with task_ops.locked(self.root, task) as again:
            if title:
                again["title"] = title
            else:
                again.pop("title", None)
            task_ops.note(again, "title", title or "-")
        return {"title": title}

    def wake_soon(self, task: str, words: str = "") -> None:
        """Send the go-on of `wake_go` in the background, and say "starting" from now (1.8.5): on a work computer VS Code can take its time to take the message, and the page must not show the
        go-on card meanwhile. When the message does not go, the mark goes and the card comes back."""
        pre = self.before(task)
        self.begin(task, "go", pre)
        with self.started_lock:
            mark = self.started.get(task)

        def run() -> None:
            if self.wake_go(task, words) != "message":
                with self.started_lock:
                    if self.started.get(task) is mark:
                        del self.started[task]

        self.woken = threading.Thread(target=run, name="board-wake", daemon=True)
        self.woken.start()

    def wake_go(self, task: str, words: str = "") -> str:
        """The person confirmed the requirement, approved the plan or approved the promote (1.7.38, C13 RB-2): the task now waits with a `go-*` mark, "tell the agent to go on". The board sends that message itself,
        the one the button would send (`kind` go: the fixed text, the notes of the person, the model of the task). `message` when it went; "" when it could not (no chat, VS Code closed, the chat is busy, nothing to send):
        the mark stays and the card still offers the button, so nothing is lost. Never raises."""
        try:
            found = tasks.read(self.root, task) or {}
            if tasklife.waiting(self.root, task, found)["why"] not in chatsend.GO:
                return ""
            self.send({"task": task, "kind": "go", "lang": "", "note": words})  # (1.9) `words`: what the person typed in the approval window, as a note of the message
            return "message"
        except Exception:  # noqa: BLE001 - the decision is made; the button is the way back
            return ""

    def turn_ended(self, task: str) -> bool:
        """Has the agent of this task stopped its turn (the Stop hook left its mark and no new prompt has taken it away)? A `harness wait` it left running in a background terminal then answers nobody until a message wakes the agent (1.7.38, C13 FR 8)."""
        try:
            mark = (tasks.read(self.root, task) or {}).get("waiting")
            return isinstance(mark, dict) and mark.get("why") == "stopped"
        except Exception:  # noqa: BLE001
            return False

    def place_of(self, entry: Dict[str, Any]) -> str:
        """`outbox.agent_place`, with one more fact (1.7.38, C13 FR 8): a wait that still beats but whose agent has stopped its turn is `ended`, not `wait`: the board wakes the agent with the decision, as it does for a wait that ran out. A page
        that said "goes on now" for it was wrong: nobody read the answer of the wait. 1.8.31: an agent that went on without its wait (`away`) and has stopped its turn since is `ended` too: the board wakes it, so the
        person's word reaches it without the card's button. Not one that delivered the work and left the call (`left`): that call was given up."""
        place = outbox.agent_place(entry)
        wait = entry.get("wait") if isinstance(entry.get("wait"), dict) else {}
        if place in ("wait", "away") and wait.get("state") != "left" and entry.get("task") and self.turn_ended(str(entry["task"])):
            return "ended"
        return place

    def after_decision(self, task: str, decided: List[Tuple[str, str]], text: str) -> Dict[str, str]:
        """The person approved calls or opened their connection. `decided`: each code and where the agent stood (`place_of`). 1.8.55: the board tells the agent in every case it can, so the card's
        button is only for when it could not. One that waits in `harness wait --approval` hears it by itself: `wait`, now. A call the agent left when it delivered its work: `left`, only the person's
        button tells it (1.8.31: that call was given up). Every other one is `telling` now, and `tell_soon` tells the agent in the background: the person's click is answered at once, not after VS Code
        took a message (up to JOB_WAIT on a work computer). Returns code -> wait, telling or left."""
        minutes = approvals.minutes(config.policy_or_empty(self.root, "gate"))
        out: Dict[str, str] = {}
        fresh: List[str] = []
        for code, place in decided:
            entry = self.entry(code) or {}
            wait = entry.get("wait") if isinstance(entry.get("wait"), dict) else {}
            how = "wait" if place == "wait" else "left" if wait.get("state") == "left" else "telling"
            approvals.told(self.root, code, how, minutes, file=approvals.ACTIONS)
            out[code] = how
            if how == "telling" and place == "ended" and not wait:
                fresh.append(code)  # held a moment ago and no wait yet: the agent may be on its way to start it
        rest = [code for code, how in out.items() if how == "telling"]
        if rest:
            self.tell_soon(task, rest, text, fresh)
        return out

    def tell_soon(self, task: str, codes: List[str], text: str, fresh: Optional[List[str]] = None) -> None:
        """`tell` in the background (1.8.55). `self.telling` is the thread, for a test to join."""
        self.telling = threading.Thread(target=self.tell, args=(task, list(codes), text, list(fresh or [])), name="board-tell", daemon=True)
        self.telling.start()

    def tell(self, task: str, codes: List[str], text: str, fresh: Optional[List[str]] = None) -> str:
        """Tell the agent of `task` that the person decided on `codes` (1.8.55), and mark each code with how (`approvals.told`): `wait` when its `harness wait` picked it up, `message` when its chat was idle
        and the board sent `text` (it starts a turn), `steer` when the agent was at work and `text` went into its running turn (its approval lasts 10 minutes; a turn on a work computer often lasts longer, so it
        is not left for after the turn), `failed` with the reason in the person's words when neither could go (no chat, VS Code closed, the chat waits for an answer). A code in `fresh` (held a moment ago,
        no wait yet) is looked at for TELL_WATCH_S first while the agent works: an agent on its way to `harness wait` hears it there, and a steer would only say it twice. Never raises. Returns how."""
        minutes = approvals.minutes(config.policy_or_empty(self.root, "gate"))
        codes = [str(code) for code in codes]
        watch = set(str(code) for code in fresh or [])
        until = time.monotonic() + pace.scaled(TELL_WATCH_S)
        try:
            while True:
                heard = [code for code in codes if str((self.entry(code) or {}).get("told") or "") == "wait"]  # `harness wait` found the decision and marked it (wait.py)
                codes = [code for code in codes if code not in heard]
                if not codes:
                    return "wait"
                if not (watch & set(codes)) or time.monotonic() >= until or self.link.check(task, "steer"):
                    break  # nothing to watch, the watch is over, or the agent is not at work: tell it now
                time.sleep(TELL_LOOK_S)
            how, why = self.tell_chat(task, text)
        except Exception as error:  # noqa: BLE001 - the approval stands; the card asks the person
            how, why = "failed", ahp_scrub(error)
        for code in codes:
            if str((self.entry(code) or {}).get("told") or "") != "wait":  # its wait may have picked it up meanwhile
                approvals.told(self.root, code, how, minutes, file=approvals.ACTIONS, why=why)
        return how

    def calls_words(self, codes: List[str]) -> str:
        """The calls a message of the board names, by their commands (1.9.2, U12: the code of a call is the person's to type, so no message to the chat holds it). A call that is not found is `a held call`."""
        words = [outbox.call_words(self.entry(str(code)) or {}) or say("desk.outbox.tell.call") for code in codes]
        return ", ".join(dict.fromkeys(words))

    def runs_words(self, codes: List[str]) -> str:
        """The approved calls a message of the board names, each with the line that runs it (1.9.38): `harness run <handle>`. The handle is the agent's own name for the call, not the code the person types."""
        out = []
        for code in codes:
            entry = self.entry(str(code)) or {}
            words = outbox.call_words(entry) or say("desk.outbox.tell.call")
            out.append(f"{words} (`{cli_command()} run {entry['handle']}`)" if entry.get("handle") else words)
        return ", ".join(dict.fromkeys(out))

    def tell_chat(self, task: str, text: str) -> Tuple[str, str]:
        """Send `text` to the chat of `task` the way it can take it now (1.8.55): `message` (idle: `wake`, which starts a turn) or `steer` (at work: into the running turn). ("failed", why) when neither."""
        if self.link.check(task, "steer"):  # not at work
            why = self.wake_why(task, text)
            return ("failed", why) if why else ("message", "")
        try:
            found = tasks.read(self.root, task) or {}
            made = chatsend.prepare(self.root, task, "answer", "", "", text, "", with_drafts=False)
            model, _think = thinkfacts.pick(self.root, self.link, task, found)
            done = self.link.dispatch("steer", task, made["text"], model, [])
        except vslink.Refused as error:
            if error.why == "not-busy" and self.wake(task, text):  # its turn ended a moment ago
                return "message", ""
            return "failed", self.tell_refusal(error.why)
        except Exception as error:  # noqa: BLE001
            return "failed", ahp_scrub(error)
        self.sent(task, found, "steer", made["text"], done, {"model": model or {}, "files": [], "by": "board"})
        return "steer", ""

    def tell_refusal(self, why: str) -> str:
        """Why the board could not tell the agent, in words for the card of an approved call (1.8.55); the words of a refused send where the card has none of its own."""
        key = f"desk.outbox.tell.why.{why}"
        return say(key) if key in messages.table("en") else self.refusal(why)

    def tell_again(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """The card's button (1.8.55): the board could not tell the agent, or the agent left the call when it delivered. Tell it now, in the background, the same way as after the approval
        (a steer when it works, a message when its chat is idle). `codes`: approved calls of the task, or calls whose connection was opened (`opened`: true)."""
        task, _found = self.target(data)
        if "approve-action" not in self.actions:
            raise CommandError(say("serve.action.off", action="approve-action"))
        codes = [str(code).strip().upper() for code in data.get("codes") or []] if isinstance(data.get("codes"), list) else []
        entries = [self.entry(code) or {} for code in codes]
        state = "opened" if data.get("opened") else "approved"
        codes = [str(entry["code"]) for entry in entries if entry.get("task") == task and entry.get("state") == state]
        if not codes:
            raise CommandError(say("desk.outbox.tell.gone"))
        minutes = approvals.minutes(config.policy_or_empty(self.root, "gate"))
        for code in codes:
            approvals.told(self.root, code, "telling", minutes, file=approvals.ACTIONS)
        key = "desk.outbox.opened.body" if state == "opened" else "desk.outbox.tell.body"
        names = list(dict.fromkeys(outbox.opened_words(str(name), entry.get("opened_offers")) for entry in entries if str(entry.get("code")) in codes for name in entry.get("opened_for") or []))
        text = messages.text(key, names=", ".join(names)) if state == "opened" else messages.text(key, calls=self.runs_words(codes))
        self.tell_soon(task, codes, text)
        return {"codes": codes, "told": "telling"}

    def after_dismiss(self, done: Dict[str, Any]) -> str:
        """The person did not approve a held call. The agent that waits has the reason from its wait. 1.9.2 (U12): one whose turn ended on the call is NOT woken (a paid turn for an "OK"): the refusal and its
        reason are kept (`chatsend.owe`) and the next message the person sends to that chat carries them, once, before their words. Without a reason, or when the agent went on, it is only written in the task.
        Returns what happened: `wait`, `owed` or `logged`. The record of the task says it in every case (F3 AP): the code, the reason and the person's line."""
        try:
            task = str(done.get("task") or "")
            entry = self.entry(str(done.get("code") or "")) or {}
            if task:
                with task_ops.locked(self.root, task) as data:
                    task_ops.note(data, "outbox-dismiss", f"{done.get('code')}: {outbox.reason_text(str(done.get('reason') or ''), str(done.get('note') or ''))}", code=str(done.get("code") or ""), reason=str(done.get("reason") or ""), note=str(done.get("note") or ""))
            place = done.get("agent")
            if place in ("wait", "away") and task and (entry.get("wait") if isinstance(entry.get("wait"), dict) else {}).get("state") != "left" and self.turn_ended(task):  # its wait runs in a background terminal, or it went on without one (1.8.31), and its turn is over: the reason and the person's line reach it only by a message (1.7.38, C13 FR 21)
                place = "ended"
            if place == "wait":
                return "wait"
            if done.get("reason") and place == "ended" and task:
                chatsend.owe(self.root, task, outbox.owed_dismissed(entry))
                return "owed"
        except Exception:  # noqa: BLE001 - the call is dismissed; a missing line must not undo it in the person's eyes
            pass
        return "logged"

    def wake(self, task: str, text: str) -> bool:
        """Send `text` to the chat of the task as an answer (the agent's turn ended; the person has decided), without the person's saved drafts. False when it cannot go (no chat, VS Code closed, the chat is busy):
        nothing is lost, the page then asks the person to tell the agent."""
        return not self.wake_why(task, text)

    def wake_why(self, task: str, text: str) -> str:
        """`wake`, saying why it could not, in the person's words ("" when it went; 1.8.55: the card shows the reason)."""
        return self.wake_reason(task, text)[1]

    def wake_reason(self, task: str, text: str) -> Tuple[str, str]:
        """`wake_why`, with the refusal's code first (`vslink.Refused.why`; `error` for any other failure; ("", "") when it went)."""
        try:
            found = tasks.read(self.root, task) or {}
            made = chatsend.prepare(self.root, task, "answer", "", "", text, "", with_drafts=False)
            pre = self.before(task)
            went = self.placed(task, found, made, [], "send", person=False)  # (1.9) a cold, long chat goes on in a new one; a warm, full one is compacted first
            done, model, think = went["done"], went["model"], went["think"]
            self.begin(task, "newchat" if went["kind"] else "wake", pre)
        except vslink.Refused as error:
            return error.why or "error", self.tell_refusal(error.why)
        except Exception as error:  # noqa: BLE001 - see above
            return "error", ahp_scrub(error) or say("send.refused.timeout")
        try:
            tasklife.set_waiting(self.root, task, None)  # it works again; the card of the wait is gone with the answer
        except Exception:  # noqa: BLE001
            pass
        self.sent(task, found, went["kind"] or "answer", went["text"], done, {"why": "", "lang": made["lang"], "model": model or {}, "drafts": 0, "files": [], "by": "board", **({"think": think} if think else {}), **({"place": went["place"]} if went["place"] else {})})
        return "", ""

    # --- talking to the chat (B72) ---------------------------------------------------------------------------------

    def target(self, data: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
        task = task_ops.resolve(self.root, str(data.get("task", "")))
        found = tasks.read(self.root, task) or {}
        task_ops.require_open(found)
        return task, found

    def refusal(self, why: str) -> str:
        """The words of a refused send; a reason with no words of its own gets the general ones, never the bare key (patrol P1, 1.9.8)."""
        key = f"send.refused.{why}"
        return say(key if key in messages.table("en") else "send.refused.other")

    @staticmethod
    def create_refusal(why: str) -> str:
        """The words of a chat the board did not make (a new task, a one-click skill, Help); a reason with no words of its own gets the general ones (patrol P1, 1.9.8)."""
        key = f"create.refused.{why}"
        return say(key if key in messages.table("en") else "create.refused.other")

    def message(self, task: str, found: Dict[str, Any], data: Dict[str, Any]) -> Dict[str, Any]:
        """The whole message of a send as the page asked for it (`kind` go or answer, `lang`, `note`, `body`). Python makes the text: the page only shows it."""
        kind = str(data.get("kind", "go"))
        why = tasklife.waiting(self.root, task, found)["why"] if kind == "go" else ""  # `command`: the "Ask agent" button of a code block
        if kind == "go" and why not in chatsend.GO:
            raise CommandError(self.refusal("nogo"))
        try:
            made = chatsend.prepare(self.root, task, kind, why, str(data.get("lang", "")), str(data.get("body", "")), str(data.get("note", "")))
        except ValueError as error:
            raise CommandError(self.refusal("text." + str(error))) from None
        made["kind"], made["why"] = kind, why
        return made

    def sent(self, task: str, found: Dict[str, Any], kind: str, text: str, done: Dict[str, Any], extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """After the host was told: one line of history, the whole text in `.task/sent.jsonl`. A message that went must not come back as an error because a note could not be written."""
        out: Dict[str, Any] = {"sent": True, "chat": done.get("title", ""), "text": text, "recorded": True}
        try:
            entry = {"at": utc_now(), "task": task, "kind": kind, "chat": done.get("chat", ""), "title": done.get("title", ""), "turn": done.get("turn", ""), "text": text, **(extra or {})}
            if "by" not in entry and getattr(PRESSED, "by", "") == "super":
                entry["by"] = "super"  # the super agent pressed the button that sent it (`press`); a text of the board's own (an approval's go-on) keeps `by: board`
            chatsend.record(self.root, task, entry)
            with task_ops.locked(self.root, task) as again:
                task_ops.note(again, kind if kind != "go" else "send", (done.get("title") or "-")[:60] + ": " + chatsend.summary(text))
        except Exception:  # noqa: BLE001
            out["recorded"] = False
        return out

    def short_now(self) -> Dict[str, Any]:
        """Is the short command found? The answer comes from a login shell, which is slow on a work computer and the page asks every few seconds: it is kept a while, longer once found."""
        now = time.monotonic()
        held = self.short_kept
        if held is None or now - self.short_at > (SHORT_KEEP if held["found"] else SHORT_RETRY):
            self.short_kept, self.short_at = core_setup.short_state(self.root), now
        return self.short_kept

    def servers(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Settings, Connections (1.7.10). `step`: list, test, save (only what passed a test in the last 15 minutes, the same values), forget, share, plan, open
        (H6: the agent host holds every saved identity by itself; `open` picks its Windows account when several are saved, and restarts it once no chat works). Never a password back to the page."""
        import hashlib

        step = str(data.get("step", ""))
        alias = str(data.get("alias") or "")
        given = {key: str(data.get(key) or "") for key in ("account", "password", "keyfile", "token")}
        own = data.get("own") if isinstance(data.get("own"), dict) else None
        if own is not None:
            own = {key: str(value) for key, value in own.items() if key in conn_core.OWN_FIELDS or key in ((conn_core.types(self.root).get(str(own.get("type"))) or {}).get("fields") or {})}
            if not conn_core.ALIAS.match(alias) or alias in conn_core.company_connections(config.policy_or_empty(self.root, conn_core.POLICY)):
                raise ValueError(say("connections.alias.bad", alias=alias))
            if own.get("env") not in ("dev", "ist", "qat", "prod", "none"):  # prod too (1.8.40): the gate lets only reads run there, whatever the account may do
                raise ValueError(say("connections.own.env.none"))
            if own.get("type") == netdrives.TYPE:  # a network drive is not added by hand: the harness finds it (`net use`, then Settings, Connections, Windows network drives)
                raise ValueError(say("drives.add.no"))
            bad_hosts = conn_core.own_hosts_problem(self.root, alias, own)
            if bad_hosts:
                raise ValueError(bad_hosts)
        stamp = hashlib.sha256(json.dumps([alias, given, own], sort_keys=True).encode("utf-8")).hexdigest()
        if step.startswith("drive-"):
            return self.drive_step(step, data)
        if step == "list":
            return servers_view(self.root, self.link.status().get("ready", False))
        if step == "test":
            saved, trying = bool(data.get("saved")), given
            if own and saved:  # (front-end rework 2026-12) Edit tests with the sign-in kept and what was typed again over it; a way in that changed keeps nothing of the old one
                trying, saved = conn_core.edit_identity(self.root, alias, own, given), False
            found = conn_core.test(self.root, alias, trying, server=dict(own, own=True) if own else None, saved=saved)
            if found["state"] in ("ok", "mcp"):  # an MCP connection has nothing to test here: what is kept is the connection itself
                self.tested[alias] = (stamp, time.time(), found.get("who", ""))
            if data.get("saved") and not own and found["state"] != "mcp":  # a test of what is kept here says how that connection is now (1.7.38)
                self.note_reach(alias, found)
            if data.get("keep") and not own:  # the sign-in form of a listed connection: a test that never reached the system keeps what was typed (1.7.38)
                found["kept"] = conn_core.keep_untested(self.root, alias, found, given)
                if found["kept"] and found.get("timeout"):
                    found["kept_why"] = "no-answer"  # 1.7.38 (C13 D3-1): saved, not tested yet: no answer
            return found
        if step in ("save", "edit"):  # edit (front-end rework 2026-12): a connection of one's own changes, with the same checks as one added (the fields above, a test passed in the last 15 minutes)
            passed = self.tested.get(alias)
            if not passed or passed[0] != stamp or time.time() - passed[1] > 900:
                raise ValueError(say("connections.save.untested"))
            if step == "edit" and own is None:
                raise ValueError(say("serve.refused.request"))
            before = conn_core.snapshot(self.root)
            if step == "edit":
                conn_core.edit(self.root, alias, own or {}, given, who=passed[2] if len(passed) > 2 else "")
            else:
                if own is not None and alias in conn_core.listed(self.root):  # Add never writes over a connection that is there: that is Edit
                    raise ValueError(say("connections.alias.taken", alias=alias))
                conn_core.save(self.root, alias, given, own, who=passed[2] if len(passed) > 2 else "")
            self.tested.pop(alias, None)
            self.note_reach(alias, {"state": "ok", "why": "", "who": passed[2] if len(passed) > 2 else ""}, own)  # it passed the test just before: the old failure is gone
            return {"saved": alias, "undo": self.keep_undo(before)}
        if step == "forget":
            before = conn_core.snapshot(self.root)
            conn_core.forget(self.root, alias)
            return {"forgot": alias, "undo": self.keep_undo(before)}
        if step == "forget-signin":  # Forget my sign-in (front-end rework 2026-12): the account and password only; the connection stays
            before = conn_core.snapshot(self.root)
            conn_core.forget_signin(self.root, alias)
            return {"forgot": alias, "undo": self.keep_undo(before)}
        if step == "delete":  # Delete connection (front-end rework 2026-12): one of the person's own only, never one the company or a tool pack lists; the page asked first
            before = conn_core.snapshot(self.root)
            conn_core.delete(self.root, alias)
            self.tested.pop(alias, None)
            return {"deleted": alias, "undo": self.keep_undo(before)}
        if step == "undo":  # the last change of this page, back as it was, for UNDO_SECONDS; the values never left the board
            kept = self.conn_undo.pop(str(data.get("undo") or ""), None)
            if not kept or time.time() - kept[0] > UNDO_SECONDS:
                raise ValueError(say("connections.undo.late"))
            conn_core.restore(self.root, kept[1])
            noted = self.drive_notes.pop(str(data.get("undo") or ""), None)
            if noted:
                netdrives.notes_back(self.root, *noted)
            added = self.drive_undo.pop(str(data.get("undo") or ""), None)  # a drive this page added: its letter goes too
            cut = netdrives.disconnect(self.root, *added) if added else "ok"
            return {"undone": True, "words": "" if cut == "ok" else say("drives.undo.left", letter=added[0])}
        if step == "forget-tool":  # the sign-in of a program shared by the connections of a type (1.7.37)
            before = conn_core.snapshot(self.root)
            conn_core.forget_tool(self.root, str(data.get("program") or ""))
            return {"forgot": str(data.get("program") or ""), "undo": self.keep_undo(before)}
        if step == "export":  # one's own connections in the form of connections.json (Tools, Connections, Export): no identity
            return conn_core.export(self.root)
        if step == "share":  # into the company pack: the server only, never the identity (knowledge base, Pack for colleagues)
            return conn_core.share(self.root, [str(item) for item in (data.get("aliases") or []) if isinstance(item, str)])
        if step == "plan":  # H6: what the agent host holds now (every saved identity it can; one Windows account), or with `primary` as its Windows account
            now = conn_core.state(self.root)
            wanted = str(data.get("primary") or "")
            if now and wanted in (now.get("accounts") or []):
                planned = conn_core.plan(self.root, now["chosen"], wanted)
                now.update(direct=planned["direct"], wrap=planned["wrap"], primary=planned["primary"])
            return now
        if step == "open":  # H6: the Windows account the agent host holds, when several are saved; the host restarts with it once no chat works (`apply_local`)
            made = conn_core.choose(self.root, str(data.get("primary") or ""))
            host = self.apply_local()
            if host["state"] == "restarted":
                self.checker.start()  # the connections are checked again, in the host's new environment
            out = {**made, "started": host["state"] != "waiting", "agent_host": host}
            if host["state"] == "waiting":
                out["why"] = say("machine.host.waiting", names=", ".join(host.get("busy") or []))
            return out
        raise ValueError(say("serve.refused.request"))

    def drive_step(self, step: str, data: Dict[str, Any]) -> Dict[str, Any]:
        """(Windows server pack) The Windows network drives: `drive-test` (the account and password typed, or the sign-in of another connection, `from`, read here and never sent back),
        `drive-save` (name `<system>-<env>-files`; a sign-in only when it passed a test in the last 15 minutes: the test is about the folder, the account and the password. A saved drive whose sign-in
        stays, and a drive Windows has connected that is saved with none, need no test), `drive-remove`, `drive-connect` (one saved drive on its letter now),
        `drive-disconnect` (a letter of Windows goes, saved or not; `netdrives.disconnect`). `add`: a drive Windows does not have yet: Save also connects it, and Undo takes both back."""
        import hashlib

        if not netdrives.active(self.root):
            raise ValueError(say("serve.refused.request"))
        if step == "drive-connect":
            alias = str(data.get("alias") or "")
            said = netdrives.join(self.root, alias)
            key = "drives.word." + said  # ok, already, taken, denied, other-account, down, noaccess, failed, none
            return {"alias": alias, "result": said, "words": say(key) if key in messages.table("en") else said, "agent_host": self.drive_host()}
        if step == "drive-disconnect":
            said = netdrives.disconnect(self.root, str(data.get("letter") or ""), str(data.get("share") or ""))
            key = "drives.cut." + (said if said in ("busy", "moved", "down") else "failed")
            return {"result": said, "words": "" if said == "ok" else say(key, letter=str(data.get("letter") or "-")[:8])}
        if step == "drive-remove":
            alias = str(data.get("alias") or "")
            if alias not in netdrives.saved(self.root):
                raise ValueError(say("connections.unknown", alias=alias))
            before = conn_core.snapshot(self.root)
            conn_core.forget(self.root, alias)
            return {"removed": alias, "undo": self.keep_undo(before)}
        raw = data.get("drive") if isinstance(data.get("drive"), dict) else {}
        drive = {key: " ".join(str(raw.get(key) or "").split()) for key in ("system", "env", "share", "letter", "folder", "about")}
        drive["system"] = drive["system"].lower()
        if len(drive["system"]) > netdrives.SYSTEM_MAX:
            raise ValueError(say("drives.f.system.max", max=netdrives.SYSTEM_MAX))
        if drive["env"] not in netdrives.ENVS or not re.fullmatch(r"[a-z][a-z0-9-]*", drive["system"]) or not netdrives.norm(drive["share"]):
            raise ValueError(say("drives.f.env.none") if drive["env"] not in netdrives.ENVS else say("drives.test.share") if not netdrives.norm(drive["share"]) else say("drives.f.system.bad"))
        add = data.get("add") is True
        if add:
            drive["letter"] = netdrives.winnet.letter_of(drive["letter"])
            held = netdrives.holder(self.root, drive["share"])
            if held:
                raise ValueError(say("drives.add.twin", holder=held))
            if drive["letter"] not in netdrives.free_letters(self.root):
                raise ValueError(say("drives.add.taken", letter=drive["letter"] or "-"))
        old = "" if add else str(data.get("old") or "")
        was = netdrives.saved(self.root).get(old)
        old = old if was else ""
        source = str(data.get("from") or "")
        typed = {key: str(data.get(key) or "") for key in ("account", "password")}
        there = bool(was) and was["key"] == netdrives.norm(drive["share"])  # an edit of the same folder
        stays = False
        if source:  # "same as <connection>": its account and password, read here
            env = conn_core.read_env(self.root)
            given = {field: env.get(conn_core.env_key(source, field), "") for field in ("account", "password")}
        elif there and not typed["password"] and typed["account"].lower() == netdrives.identity(self.root, old).get("account", "").lower():
            given = netdrives.identity(self.root, old)  # an edit of the same folder with the password kept, or with none as before: a kept password goes to no other folder
            stays = True
            if step == "drive-test" and given.get("password") and netdrives.refused(self.root, old):  # GOAL 2e: a password Windows refused is not sent again (the account may get locked): the person types it again
                return {"state": "denied", "why": say("drives.test.again"), "who": "", "seconds": 0, "again": True, "name": netdrives.name_for(self.root, drive["system"], drive["env"], keep=old)}
        else:
            given = typed
        own = dict(drive, type=netdrives.TYPE, auth="windows")
        key = "drive:" + netdrives.norm(drive["share"])
        stamp = hashlib.sha256(json.dumps([key, given.get("account", ""), given.get("password", "")]).encode("utf-8")).hexdigest()
        if step == "drive-test":
            found = conn_core.test(self.root, key, given, server=dict(own, own=True))
            if found["state"] == "ok":
                self.tested[key] = (stamp, time.time(), found.get("who", ""))
            elif found["state"] == "denied" and not found.get("other") and old and given.get("password") and given is not typed and not source:  # the kept password was refused: it is not sent again by itself (after 1219 it was never tried)
                netdrives.record(self.root, "board", old, "denied", str(found.get("code") or ""))
                found["again"] = True
            found["words"] = netdrives.passed_words(self.root, found, drive["env"])
            found["name"] = netdrives.name_for(self.root, drive["system"], drive["env"], keep=old)
            return found
        if step == "drive-save":
            held = self.tested.get(key)
            passed = bool(held) and held[0] == stamp and time.time() - held[1] <= 900
            bare = not add and not source and not typed["account"] and not typed["password"] and (there or bool(netdrives.on_letter(drive["share"])))  # no sign-in to keep: nothing to test
            if not passed and not stays and not bare:
                raise ValueError(say("connections.save.untested"))
            before, notes = conn_core.snapshot(self.root), netdrives.notes(self.root, old)
            name = netdrives.save(self.root, netdrives.name_for(self.root, drive["system"], drive["env"], keep=old), own, given, old, kept=stays and not passed)
            self.tested.pop(key, None)
            code = self.keep_undo(before)
            if code:
                self.drive_notes[code] = (name, old, notes)
            if not add:
                netdrives.ask_host(self.root, name)  # a drive this computer has already is for the agent in the board's chats too
                return {"saved": name, "undo": code, "agent_host": self.drive_host()}
            said = netdrives.join(self.root, name)
            self.drive_undo[code] = (drive["letter"], drive["share"])
            key = "drives.word." + said
            return {"saved": name, "undo": code, "letter": drive["letter"], "result": said, "words": "" if said in ("ok", "already") else say(key), "agent_host": self.drive_host()}
        raise ValueError(say("serve.refused.request"))

    def drive_host(self) -> Dict[str, Any]:
        """After a drive was asked for the board's chats (`netdrives.ask_host`): their agent host restarts now when no chat works, else once none does (`apply_local`). `{state: same | restarted | waiting, busy}`."""
        try:
            self.link.host_moved()
        except AttributeError:  # a link with no host of its own (tests)
            pass
        return self.apply_local()

    def keep_undo(self, before: Dict[str, str]) -> str:
        """(front-end rework 2026-12) What a change of the Connections page wrote, with the values from before it, kept in memory for UNDO_SECONDS under a code the page gets. "" when nothing changed."""
        back = conn_core.changed_since(before, self.root)
        now = time.time()
        for code in [code for code, (at, _) in self.conn_undo.items() if now - at > UNDO_SECONDS]:
            self.conn_undo.pop(code, None)
            self.drive_undo.pop(code, None)
            self.drive_notes.pop(code, None)
        if not back:
            return ""
        code = secrets.token_hex(8)
        self.conn_undo[code] = (now, back)
        return code

    def note_reach(self, alias: str, found: Dict[str, Any], own: Optional[Dict[str, Any]] = None) -> None:
        """Keep what a test of a connection found out beside the probes' answers (`core.reach.record`). A connection with no environment of the list is not recorded."""
        try:
            server = own or conn_core.listed(self.root).get(alias) or {}
            env = str(server.get("env") or "")
            if env not in conn_core.ENVS:
                return
            state = {"ok": reach.OK, "denied": reach.DENIED}.get(str(found.get("state")), reach.FAILED)
            why = str(found.get("why") or "")
            kind = conn_core.types(self.root).get(str(server.get("type"))) or {}
            if found.get("timeout") and state == reach.FAILED and kind and conn_core.delivery(kind, server)["identity"] != "tool":
                state, why = reach.UNKNOWN, conn_core.UNTESTED_SLOW  # (1.7.38, C13 FR 12) a test that got no answer in time is kept as the background check keeps it: "not tested yet: no answer", never "test failed"
            reach.record(self.root, f"{alias}:{env}", state, why, str(found.get("who") or ""))
        except Exception:  # noqa: BLE001 - a note on a state must never fail the test the person pressed
            pass

    def machine(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Settings, Programs and Network (1.7.11): the tool folders and the CA bundle VS Code is started with (`core.launchenv`). `step`: state, paths, bundle, drop."""
        step = str(data.get("step", ""))
        if step == "paths":
            launchenv.save_paths(self.root, [str(item) for item in (data.get("paths") or []) if isinstance(item, str)])
        elif step == "bundle":
            made = launchenv.make(self.root, str(data.get("host") or ""), str(data.get("proxy") or ""))
            return dict(launchenv.state(self.root), made=made, vscode_open=bool(self.link.status().get("ready", False)), agent_host=self.apply_local())
        elif step == "drop":
            launchenv.drop_bundle(self.root)
        elif step == "way":  # 1.9.22, the wizard's Copilot step: is GitHub reachable from here; a typed proxy that works is kept, and the agent host follows
            from core import netway

            found = netway.way(self.root, data.get("proxy") if isinstance(data.get("proxy"), str) else None, fresh=bool(data.get("fresh")))
            return dict(found, agent_host=self.apply_local() if found["saved"] else None)
        elif step == "mcp":  # the person says whether MCP may be used here (1.7.17); the tool packs' MCP servers follow
            done = launchenv.set_mcp(self.root, bool(data.get("allowed")))
            return dict(launchenv.state(self.root), mcp_done=done, vscode_open=bool(self.link.status().get("ready", False)))
        elif step == "folder-add":  # "I installed it here" (1.7.37): the folder goes to HARNESS_TOOL_PATH when it holds the program; the next check finds it
            launchenv.add_folder(self.root, str(data.get("program") or ""), str(data.get("path") or ""))
            step = "state"
        elif step == "toolpack-add":  # a folder or zip the person names (1.7.19): what `harness toolpack add <path>` does; an installed name is replaced only after a second, confirming call
            from core import toolpacks

            try:
                found = toolpacks.installed_against(self.root, str(data.get("path") or ""))
                if found["source"] == toolpacks.COMPANY:
                    raise ValueError(say("toolpack.company.managed", name=found["name"]))
                if found["installed"] and not data.get("replace"):
                    return {"confirm": found}
                done = toolpacks.add(self.root, str(data.get("path") or ""), replace=bool(data.get("replace")))
                row = next((item for item in toolpacks.check(self.root, done["installed"])["toolpacks"] if item["name"] == done["installed"]), {})
            except toolpacks.ToolpackError as error:
                raise ValueError(str(error)) from None
            return {"added": done, "missing": [name for name, ok in (row.get("programs") or {}).items() if not ok], "agent_host": self.apply_local()}
        elif step == "toolpack-use":  # a factory pack on or off: its name in `use` of the knowledge base's packs.json, and the skills follow at once (1.7.34)
            from core import toolpacks

            try:
                turned = toolpacks.set_use(self.root, str(data.get("name") or ""), bool(data.get("on")))
            except toolpacks.ToolpackError as error:
                raise ValueError(str(error)) from None
            put_files = turned.get("files") or []  # the company files put for the pack (docs/13, section 4): the page names them
            step = "toolpacks"
        elif step in ("toolpack-update", "toolpack-remove"):  # the paired browser is the person's: what `harness toolpack add --replace` / `remove` do at a terminal
            from core import toolpacks

            name = str(data.get("name") or "")
            try:
                if step == "toolpack-remove":  # a folder added here; a factory or company pack answers with where to turn it off
                    toolpacks.remove(self.root, name)
                else:  # nothing is copied now: the pack is read where it lies, so an update is only its skills again
                    done = toolpacks.sync_skills(self.root)
                    if done.get("failed"):  # a company pack has the name of a factory pack (1.7.38)
                        raise toolpacks.ToolpackError(done["error"])
            except toolpacks.ToolpackError as error:
                raise ValueError(str(error)) from None
            step = "toolpacks"
        if step == "toolpacks":  # Settings, Tool packs (1.7.13): what each has and lacks, with the servers of its kinds and whether each is signed in
            from core import toolpacks

            found = toolpacks.check(self.root)
            found.pop("exit_code", None)
            if str(data.get("step", "")) == "toolpack-use":
                found["files_put"] = locals().get("put_files") or []
            if str(data.get("step", "")) != "toolpacks":  # a pack turned on, updated or removed may bring or take a bin folder or a trust variable (H5)
                found["agent_host"] = self.apply_local()
            known = conn_core.types(self.root)
            signed = {one["alias"]: bool(one["signed"]) for one in servers_view(self.root, False)["connections"]}  # H11: the `signed` of the Connections window, so the guide's row and the window never say two things
            for row in found["toolpacks"]:
                row["connections"] = [{"alias": alias, "saved": signed.get(alias, False)}
                                  for alias, server in conn_core.listed(self.root).items() if (known.get(str(server.get("type"))) or {}).get("toolpack") == row["name"]]
            return found
        if step not in ("state", "paths", "drop"):
            raise ValueError(say("serve.refused.request"))
        changed = str(data.get("step", "")) != "state"
        return dict(launchenv.state(self.root), vscode_open=bool(self.link.status().get("ready", False)), **({"agent_host": self.apply_local()} if changed else {}))

    def setup(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Settings and the wizard (`core/setup.py`). `step`: state, probe, job, folders, pick, refuse, repo, short, older and the wizard's own (save, summary, finish...). When the short command appears, the agent host that runs does not have it on PATH yet:
        it is marked stale and restarted once no chat works (H6)."""
        step = str(data.get("step", ""))
        if step == "probe":
            kind = str(data.get("kind") or "repos")
            return setupjob.probe_package(self.root, data.get("path")) if kind == "package" else setupjob.probe_folder(self.root, data.get("path"))
        if step == "job":
            found = self.setup_job.view()
            if found["done"]:
                self.language_stamp = []
                self.sync_language()
            return dict(found, stamp=core_setup.stamp(self.root))
        if step == "folders":
            return setupjob.browse(data.get("path"), str(data.get("kind")) == "file", str(data.get("kind")) == "text")
        if step == "pick":
            return {"path": pickwindow.pick(say("setup.pick.prompt"), file=str(data.get("kind")) == "file").rstrip("/\\") or ""}
        if step == "refuse":
            return core_setup.refused(data.get("repos_root"), data.get("path"), core_setup.single_list(data))
        if step == "repo":
            return core_setup.add_repo(data.get("path"), data.get("repos_root"), core_setup.single_list(data), self.root)
        if step == "short":
            problem = shortcmd.install(self.root)
            self.short_kept = None
            if problem:
                raise CommandError(problem)
            return {"done": True}
        if step == "older":
            return reinstall.run(self.root, str(data.get("path", "")), bool(data.get("apply")), True if data.get("apply") else None)
        if step in ("programs", "folder", "scan", "save", "summary", "finish", "bundle"):  # the first-run wizard (O1)
            return self.wizard(step, data)
        if step != "state":
            raise CommandError(say("serve.refused.request"))
        found = core_setup.status(self.root, self.short_now())
        self.note_short(found["short"])
        return dict(found, bundle=self.bundle_job.view())

    def note_short(self, short: Dict[str, Any]) -> None:
        if not short["found"]:
            self.short_missing = True
        elif self.short_missing:
            self.short_missing = False
            self.link.host_outdate()  # H6: the agent host started before the short command was on PATH; the sweep restarts it once no chat works (`apply_local`)

    def programs(self) -> Dict[str, Any]:
        """The wizard's Programs page: Python, Git, VS Code, GitHub CLI and the short command, found as the agent will find them (`core.programs`)."""
        short = self.short_now()
        self.note_short(short)
        return core_programs.rows(self.root, self.link.installed(), short, say)

    def wizard(self, step: str, data: Dict[str, Any]) -> Dict[str, Any]:
        """The steps of the first-run wizard (contract §2): programs, folder, scan, save (part you, repos, kb or advanced), summary and finish. Each can be asked again."""
        if step == "programs":
            return self.programs()
        if step == "folder":
            core_programs.add_folder(self.root, str(data.get("program") or ""), str(data.get("path") or ""))  # ValueError: no such program in that folder
            self.ready.forget_gh()
            self.ready.drop_optional()
            self.apply_local()  # the agent host gets the folder when it starts; a restart waits until no chat works
            print(say("serve.did", action="setup folder " + str(data.get("program")), task="-"), flush=True)
            return self.programs()
        if step == "scan":
            return core_wizard.scan(self.root)
        if step == "bundle":  # (1.8.34) "Try again" on Review: make the bundle again now, in the background (a failure of this run does not stop it)
            self.bundle_job.kick(True)
            return self.bundle_job.view()
        if step == "summary":
            line = next((entry for entry in self.ready.latest(True, True)["checks"] if entry["id"] == "copilot"), {})
            return core_wizard.summary(self.root, self.programs(), line, self.bundle_job.view())
        if step == "finish":
            line = next((entry for entry in self.ready.latest(True, True)["checks"] if entry["id"] == "copilot"), {})  # the board's last answer: gh is not run again in this request
            core_wizard.refuse_finish(self.root, self.programs(), line)  # ValueError: what is still missing (409)
            core_wizard.finish(self.root)
            self.ready.setup_now_done()  # the kept answer must not send the page back to the wizard
            self.ready.doctor_after_setup()  # (1.8.34) the first doctor of a set-up copy runs in the background and the page does not wait for it (doctor_again made the line "check" for seconds)
            print(say("serve.did", action="setup finish", task="-"), flush=True)
            return {"ok": True}
        part = str(data.get("part") or "")
        if part == "you":
            core_wizard.save_you(self.root, data)
            self.language_stamp = []
            self.sync_language()
            return {"saved": True, "language": messages.language()}
        if part == "repos":
            return {"saved": True, "n": core_wizard.save_repos(self.root, data)}
        if part == "advanced":  # Settings, Advanced: three fields; no sync and no doctor run
            proxy = data.get("proxy") if isinstance(data.get("proxy"), str) else None  # W14-08: Settings, Network sends its proxy field with this Save
            if proxy is not None:
                launchenv.checked_proxy(proxy)  # ValueError before anything is written
            core_wizard.save_advanced(self.root, data)
            moved = proxy is not None and launchenv.keep_proxy(self.root, proxy)
            return {"saved": True, "stamp": core_setup.stamp(self.root), **({"agent_host": self.apply_local()} if moved else {})}
        if part == "kb":
            core_wizard.stamp_ok(self.root, data)
            core_wizard.mark(self.root)
            return dict(self.setup_job.start_kb(self.root, data), saved=True)
        raise ValueError(say("serve.refused.request"))

    def skill(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """A one-click skill (`skillsend.py`): `step` preview or act. The message is made here, each time, from the skill name and the words."""
        step = str(data.get("step", ""))
        if step == "list":
            return {"skills": skillboard.skills(self.root)}
        if step == "help":  # 1.9.8: the Help window: ask, view (the page asks while an answer runs), stop, reset; the one door of its chat (`helpchat.py`)
            op = str(data.get("op", ""))
            if op == "view":
                return self.help.view()
            if op == "ask":
                return self.help.ask(data)
            if op == "stop":
                return self.help.stop()
            if op == "reset":
                return self.help.reset()
            raise CommandError(say("serve.refused.request"))
        if step == "menu":  # the `/ Skill` menu of Say something on a task page: every skill, and which only a person starts
            names = self.pins.snapshot()[1]
            listed, every = skillsend.menu_all(self.root, names)
            return {"skills": listed, "all": every, "pinned": bool(names), "pins": names}
        if step == "options":  # the model picker of a dialog that sends to an agent (1.6.101): the models, the task's own model, and the default of a short one-off chat
            task = task_ops.resolve(self.root, str(data["task"])) if data.get("task") else ""
            own = chatsend.model_of(tasks.read(self.root, task) or {}) if task else None
            return {"models": self.link.model_list(), "task": model_pair(own), "small": {} if task else model_pair(self.click_model({}))}
        text = skillsend.message(self.root, data)
        why = self.link.create_blocked()
        model = self.click_model(data)
        if step == "preview":
            return {"text": text, "blocked": self.create_refusal(why) if why else "", "model": self.model_words(model)}
        if step != "act":
            raise CommandError(say("serve.refused.request"))
        if why:
            raise CommandError(self.create_refusal(why))
        name, task, pre = "", "", {}
        if data.get("task"):  # the chat goes on with this task: bound to it at once, not when its agent has answered
            task, found = self.target(data)
            name = str(found.get("name") or task_ops.name_of(task))
            pre = self.before(task)
        try:
            done = self.link.create(dict(skillsend.plan(str(data.get("lang") or "en"), name), model=model), text)
        except vslink.Refused as error:
            raise CommandError(self.create_refusal(error.why)) from None
        except Exception as error:  # noqa: BLE001 - what kind of error, and the host's own words (not those of another error: they may hold a path)
            raise CommandError(say("create.refused.host", why=host_words(error))) from None
        skillsend.record(self.root, str(data.get("skill")), "chat", done)
        if task:
            self.took_over(task)  # "Go on in a new chat" of a task: the person goes on with it, as with a reply
            self.begin(task, "newchat", pre)
        return {"sent": True}

    def restart(self, after: float = RESTART_AFTER) -> Dict[str, Any]:
        """Restart board: the code the page pairs with when the new process answers. What runs in the Terminal window stops, as it does whenever the board stops.
        1.9.20: `after` is the wait before the server closes (an update waits `UPDATE_RESTART_AFTER`)."""
        self.next_code = secrets.token_urlsafe(12)
        threading.Timer(after, self.server.shutdown).start()
        return {"code": self.next_code}

    def update_write(self, stage: str, version: str, have: str, percent: Optional[int] = None, why: str = "", detail: str = "") -> None:
        """1.9.20 (self-update): the `apply` part of the state file, replaced whole. `detail` (1.9.46): the error and the file of a failed install, shown with the reason."""
        updatestate.write(self.root, "apply", {"stage": stage, "version": version, "from": have, "percent": percent, "why": why, "detail": detail[:300], "at": utc_now()})

    def update_start(self) -> Tuple[int, Dict[str, Any]]:
        """POST /api/update {"op": "start"}: (HTTP status, body). 409 when an upgrade already runs, when nothing is offered, or when tasks work (`busy`: how many); else the download starts in a thread of its own
        and the answer is at once. The page follows it in `/api/ready`."""
        with self.update_lock:
            found = updatestate.read(self.root)
            check, apply = found["check"], found["apply"]
            have = self.version.split(" ")[0]
            if str(apply.get("stage") or "") not in ("", "failed", "done"):
                return 409, {"error": say("update.running")}
            version = str(check.get("version") or "")
            if check.get("state") != "new" or not version or updatecheck.newest([version], have) != version:
                return 409, {"error": say("update.nothing")}
            source = updatecheck.source(self.root)
            if source is None:
                return 409, {"error": say("update.nothing")}
            try:
                busy = self.working_tasks()
            except Exception:  # noqa: BLE001 - a look that fails is not a reason to stop what the person asked for
                busy = []
            if busy:
                return 409, {"error": say("update.why.busy", n=len(busy)), "busy": len(busy)}
            self.update_write("download", version, have)
            threading.Thread(target=self.update_run, args=(version, have, source), name="update-apply", daemon=True).start()
            return 200, {"result": {"stage": "download", "version": version}}

    def update_run(self, version: str, have: str, source: Dict[str, str]) -> None:
        """1.9.20: the thread of an upgrade: `prepare` (download, check, unpack), then the same restart as Restart board, a little later (`UPDATE_RESTART_AFTER`). The files are installed after the server has closed (`install_update`).
        Never raises; a failure is the stage `failed` with its code, and the old version goes on."""
        stage: Optional[Path] = None
        try:
            def progress(step: str, percent: Optional[int]) -> None:
                self.update_write(step, version, have, percent if step == "download" else None)

            stage = updateapply.prepare(self.root, version, source, progress)
            try:
                busy = self.working_tasks()
            except Exception:  # noqa: BLE001
                busy = []
            if busy:  # a task began while the package came down: the restart would stop it
                raise updateapply.UpdateError("busy")
            self.update_stage = stage
            self.update_write("install", version, have)
            self.restart(UPDATE_RESTART_AFTER)
        except updateapply.UpdateError as error:
            self.update_failed(version, have, error.why, stage)
        except Exception:  # noqa: BLE001
            self.update_failed(version, have, "write", stage)

    def update_failed(self, version: str, have: str, why: str, stage: Optional[Path] = None) -> None:
        """1.9.20: the stage `failed` with a code, and the folder of the new files gone. Never raises."""
        self.update_stage = None
        try:
            if stage is not None:
                shutil.rmtree(stage, ignore_errors=True)
            self.update_write("failed", version, have, None, why)
        except Exception:  # noqa: BLE001
            pass

    def update_dismiss(self) -> Dict[str, Any]:
        """POST /api/update {"op": "dismiss"}: a `failed` or `done` stage is cleared; any other stage stays. The stage now."""
        with self.update_lock:
            apply = updatestate.read(self.root)["apply"]
            if str(apply.get("stage") or "") in ("failed", "done"):
                updatestate.write(self.root, "apply", {})
                apply = {}
            return {"stage": str(apply.get("stage") or "")}

    def install_update(self) -> None:
        """1.9.20: called by `serve` after the server has closed and before the new process starts: the new files go over this copy. Success: the stage `done`; `UpdateError`: the stage `failed` (the old version starts again
        either way); in both cases the folder of the new files is removed. Nothing here keeps the board from restarting."""
        stage, self.update_stage = self.update_stage, None
        if stage is None:
            return
        apply = updatestate.read(self.root)["apply"]
        version, have = str(apply.get("version") or ""), str(apply.get("from") or "")
        try:
            updateapply.install(self.root, stage)
            self.update_write("done", version, have)
        except updateapply.UpdateError as error:
            self.update_write("failed", version, have, None, error.why, error.detail)
        except BaseException:  # noqa: BLE001 - the restart must go on
            try:
                self.update_write("failed", version, have, None, "write")
            except BaseException:  # noqa: BLE001
                pass
        finally:
            shutil.rmtree(stage, ignore_errors=True)

    def abandon_update(self) -> None:
        """1.9.20: the forced exit of a stop that ran out of time: no install (the files must not change under a process that did not close). Stage `failed` / `write`, the folder removed. Never raises."""
        stage, self.update_stage = self.update_stage, None
        if stage is None:
            return
        try:
            apply = updatestate.read(self.root)["apply"]
            self.update_write("failed", str(apply.get("version") or ""), str(apply.get("from") or ""), None, "write")
            shutil.rmtree(stage, ignore_errors=True)
        except BaseException:  # noqa: BLE001
            pass

    def click_model(self, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """The model of a chat a click starts. What the person picked in the dialog comes first (`model`, 1.6.101; empty: VS Code's own choice), then the model of its task. A chat that works on
        a task gets no other default: it may have much to read, and a cheap model picked for a short first message would read it all again after a switch (1.6.101). A short one-off chat runs on
        Copilot Fusion unless `board.one_click_fusion` in the policy `task` is false."""
        if data.get("task"):
            task = task_ops.resolve(self.root, str(data["task"]))
            picked = chatnew.model_of(data, self.link.model_list()) if "model" in data else None
            return thinkfacts.new_chat_model(self.root, self.link, task, tasks.read(self.root, task) or {}, picked)[0]  # (1.9.6, D14) the person's pick, the level of the task, its own model, the default of its kind: never none while the host lists one
        if "model" in data:
            picked = chatnew.model_of(data, self.link.model_list())
        else:
            wanted = (config.policy_or_empty(self.root, "task").get("board") or {}).get("one_click_fusion", True)
            picked = chatnew.one_click_model(self.link.model_list()) if wanted is not False else None
        return picked or thinkfacts.new_chat_model(self.root, self.link, "", {})[0]  # 1.9.6 (D14): a short one-off chat has a model too

    def model_words(self, model: Optional[Dict[str, Any]]) -> str:
        """The model of `click_model` as the page shows it. Empty: VS Code chooses."""
        found = next((item for item in self.link.model_list() if model and item["id"] == model["id"]), None)
        if not found:
            return ""
        level = next(iter(((model.get("config") or {}).values())), "")
        return " \u00b7 ".join(part for part in (modelwords.words(found["id"], found.get("name")), str(((found.get("thinking") or {}).get("labels") or {}).get(level, level))) if part)

    def run_ended(self, task: str) -> None:
        """A command of the Run button ended: the hub looks at its task again, once (the command may have changed its files). Told by the run, not by the page that reads the output: that page may be hidden or closed."""
        if self.hub is not None:
            self.hub.touch(self.row_name(task))

    def run(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """The Run button (`taskrun.py`). `op`: start, read, stop or latest (the run of a task under way, for a page opened meanwhile). A paired browser only."""
        op = str(data.get("op", ""))
        if op == "read":
            return self.runner.read(str(data.get("id", "")), data.get("since"))
        if op == "stop":
            return self.runner.stop(str(data.get("id", "")))
        if op == "latest":
            found = taskdesk.row_of(self.root, str(data.get("task", "")))
            return {"run": self.runner.latest(found["task"]) if found else None}
        if op != "start":
            raise CommandError(say("serve.refused.request"))
        task, _ = self.target(data)
        return self.runner.start(task, str(data.get("command", "")))

    def preview(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """What a send would say, and whether it can go now (`blocked`: the reason, or empty). Needs the paired browser."""
        task, found = self.target(data)
        made = self.message(task, found, data)
        why = self.link.check(task, "send")
        if why == "unbound" and not self.chat_in_making(task):
            why = ""  # 1.9.2 (U14): the board makes the chat when the message goes (`placed`): nothing to refuse
        return {"text": made["text"], "kind": made["kind"], "lang": made["lang"], "reply": made["reply"], "notes": len(made["notes"]), "drafts": len(made["draft_ids"]), "blocked": self.refusal(why) if why else "", "model": chatsend.model_of(found) or {}}

    # --- where a message of the board goes (1.9, layer 2 of the long-task cost plan) -------------------------------------------

    def chat_in_making(self, task: str) -> bool:
        """A chat the board makes for this task (a new chat of layer 2, Go on in a new chat) is asked for or sent and is not yet the task's chat. Never raises; False when the link cannot say."""
        try:
            found = tasks.read(self.root, task) or {}
            stage = getattr(self.link, "made_stage", lambda name: "")(str(found.get("name") or task_ops.name_of(task)))
            return stage in vslink.MAKING  # 1.9.13: `judge` too (asking, sent, judge, opening, lost)
        except Exception:  # noqa: BLE001
            return False

    def stays_in_chat(self, found: Dict[str, Any], person: bool = True) -> bool:
        """A task that runs unattended keeps its chat for a message that does not take the run over (Super's, the board's own): a new chat would have no mark of the run, and work there with cards and no time limit."""
        from core import unattended as marks  # noqa: PLC0415 - `create` has a parameter of this name

        return (not person or getattr(PRESSED, "by", "") == "super") and bool(marks.state(self.root, str(found.get("session_id") or "")))

    def placed(self, task: str, found: Dict[str, Any], made: Dict[str, Any], files: List[Dict[str, Any]], job: str, person: bool = True) -> Dict[str, Any]:
        """Send a message of the board to the chat the task should use now (`thinkroute.place`): the chat it has; that chat after `/compact` (the message queued behind it: the host runs it when the
        compaction ends; when it ended first, a plain send); or a new chat made for the task, whose first message is the go-on words, the message and a head start of the task's files.
        Returns `{done, kind, text, model, think, place}`: `kind` `new-chat` and `text` the first message for a new chat. Only a plain send of an idle chat is placed; a question's answer (`say`), and any
        failure of the placing itself, go to the chat the task has, as before 1.9. A host that refuses raises as it always did."""
        place: Optional[Dict[str, Any]] = None
        if job == "send" and self.link.check(task, "send") == "unbound" and not self.chat_in_making(task):  # 1.9.2 (U14): no chat is linked: the message makes one (the same new chat as "go on in a new chat") and goes at once
            place = {"chat": "new", "reason": "no_chat", "history": 0.0, "reread": 0.0, "compact_line": 0.0, "new_line": 0.0}
        try:
            if job == "send" and place is None:
                held = thinkfacts.rules(self.root)
                facts = thinkfacts.collect_live(self.root, self.link, task, found, False, held)
                place = thinkfacts.place_of(self.root, task, found, facts, held, self.chat_in_making(task))
        except Exception:  # noqa: BLE001 - a helper fails open: the chat the task has
            place = {"chat": "keep", "reason": "failed"} if job == "send" else None  # recorded, so the report can count it; "keep" is what was done
        chat = (place or {}).get("chat", "keep")
        if chat == "new" and self.stays_in_chat(found, person):
            chat, place = "keep", dict(place or {}, chat="keep", reason="unattended")  # with no chat linked the send is refused (`unbound`)
        if chat == "new":
            with self.__dict__.setdefault("place_lock", threading.Lock()):  # two messages at once must not both make a chat
                if self.chat_in_making(task):
                    raise vslink.Refused("not-idle")  # the chat made for an earlier message is not there yet: neither a second one nor the old chat gets this one
                name = str(found.get("name") or task_ops.name_of(task))
                first = superdirect.first_message(self.root, task_ops.name_of(task), made["lang"] if made.get("lang") in chatsend.LANGS else "en", made["text"], brief=True)
                model, think, _how = thinkfacts.new_chat_model(self.root, self.link, task, found)  # 1.9.6 (D14): one function for a new chat's model
                done = self.link.create(dict(skillsend.plan(made["lang"] if made.get("lang") in chatsend.LANGS else "en", name), model=model), first, files)
                skillsend.record(self.root, superdirect.SKILL, "chat", done)
            self.place_note(task, place)
            return {"done": done, "kind": "new-chat", "text": first, "model": model, "think": think, "place": place}
        model, think = thinkfacts.pick(self.root, self.link, task, found)
        if chat == "compact":
            gone = self.link.dispatch("send", task, chatsend.COMPACT_TEXT)  # no model: the chat keeps its own
            self.sent(task, found, "compact", chatsend.COMPACT_TEXT, gone, {"by": "board", "place": place})
            self.place_note(task, place)
            try:
                done = self.link.dispatch("queue", task, made["text"], model, files)
            except vslink.Refused as error:
                if error.why != "not-busy":
                    raise
                done = self.link.dispatch("send", task, made["text"], model, files)  # the compaction of a small chat ended before the queue went out: the chat is idle again
        else:
            done = self.link.dispatch(job, task, made["text"], model, files)
        return {"done": done, "kind": "", "text": made["text"], "model": model, "think": think, "place": place}

    def place_note(self, task: str, place: Dict[str, Any]) -> None:
        """One line of the task's history for a compaction or a new chat the board made by itself, with the numbers it decided on. Never raises."""
        try:
            with task_ops.locked(self.root, task) as again:
                task_ops.note(again, "board-" + place["chat"], f"{place['reason']}: history {int(place['history'] or 0)}, reread {int(place['reread'])}, lines {int(place['compact_line'])}/{int(place['new_line'])}")
        except Exception:  # noqa: BLE001
            pass

    def took_over(self, task: str) -> None:
        """Words went to the chat of `task`: a person's words take an unattended run over, Super's do not. Every way a paired page has to say something to a task's chat calls this."""
        if getattr(PRESSED, "by", "") != "super":
            self.eventbox.person_spoke(task)

    def send(self, data: Dict[str, Any]) -> Dict[str, Any]:
        task, found = self.target(data)
        made = self.message(task, found, data)
        files = self.files_of(data)
        job = self.say_or(task, "send")
        pre = self.before(task)
        try:
            went = self.placed(task, found, made, files, job)
            done, model, think = went["done"], went["model"], went["think"]
        except vslink.Refused as error:
            raise Fallback(self.refusal(error.why), made["text"]) from None
        except Exception as error:  # noqa: BLE001 - the host said no: the person copies the text
            raise Fallback(ahp_scrub(error), made["text"]) from None
        chatsend.drop_drafts(self.root, task, made["draft_ids"])
        chatsend.drop_owed(self.root, task, made.get("owed_ids") or [])  # they went with the message (1.9.2, U12)
        self.took_over(task)
        try:
            tasklife.set_waiting(self.root, task, None)  # the person answered: the card goes now, not when the hook of the new turn has run
        except Exception:  # noqa: BLE001 - the message went; that hook takes the mark away too
            pass
        extra = {"why": made["why"], "lang": made["lang"], "model": model or {}, "drafts": len(made["draft_ids"]), "files": chatsend.listed(files), **({"think": think} if think else {}), **({"place": went["place"]} if went["place"] else {})}
        if job == "say":
            extra["skipped"] = done.get("skipped") or []
        if went["kind"] == "new-chat":
            self.begin(task, "newchat", pre)
            return self.sent(task, found, "new-chat", went["text"], done, extra)
        self.begin(task, "say" if job == "say" else made["kind"], pre)
        return self.sent(task, found, "say" if job == "say" else made["kind"], made["text"], done, extra)

    def say_or(self, task: str, kind: str) -> str:
        """1.8.4: `say` instead of `kind` (send, queue) when the chat waits for the answer to a question: the person's words skip it. Else `kind`: the link refuses as before. Doubt: `kind`."""
        try:
            if self.link.check(task, kind) in ("not-idle", "not-busy") and self.link.check(task, "say") == "":
                return "say"
        except Exception:  # noqa: BLE001 - what cannot be judged is not changed
            pass
        return kind

    def files_of(self, data: Dict[str, Any]) -> List[Dict[str, Any]]:
        try:
            return chatsend.attachments(data.get("attachments"))
        except ValueError as error:
            raise CommandError(self.refusal(str(error))) from None

    def steer(self, data: Dict[str, Any], kind: str = "steer") -> Dict[str, Any]:
        """A message while the agent works: `steer` goes into the running turn, `queue` (1.6.99) after it, as the next turn Copilot starts itself."""
        task, found = self.target(data)
        text, problem = chatsend.steer_text(str(data.get("text", "")), str(data.get("lang", "")))
        if problem:
            raise CommandError(self.refusal("text." + problem))
        text = chatsend.with_english(self.root, task, str(data.get("lang", "")), text)
        text, owed_ids = chatsend.carry(self.root, task, text)  # what the board owes this chat (a call the person did not approve, 1.9.2 U12) goes before their words, once
        model, think = thinkfacts.pick(self.root, self.link, task, found)
        files = self.files_of(data)
        job = self.say_or(task, kind) if kind == "queue" else kind
        pre = self.before(task)
        began = time.monotonic()
        try:
            done = self.link.dispatch(job, task, text, model, files)
        except vslink.Refused as error:
            if error.why == "not-busy" and job in ("steer", "queue"):  # the turn ended in the second the person pressed Send: their words go as a message, as `tell_chat` does (1.9.2, F3)
                return self.steered_late(task, found, text, owed_ids, files, str(data.get("lang", "")), pre)
            raise Fallback(self.refusal(error.why), text) from None
        except Exception as error:  # noqa: BLE001
            raise Fallback(ahp_scrub(error), text) from None
        finally:
            took = {"wait": time.monotonic() - began}
        if isinstance(done.get("parts"), dict):
            took = {**took, **{str(name): value for name, value in done["parts"].items()}}  # lane, gate, look, dispatch: where the call spent its time
            took.pop("wait", None)
        log_slow("steer.slow", time.monotonic() - began, took, kind=job)
        self.took_over(task)
        extra = {"model": model or {}, "files": chatsend.listed(files), **({"think": think} if think else {})}
        chatsend.drop_owed(self.root, task, owed_ids)
        if job == "say":
            extra["skipped"] = done.get("skipped") or []
            try:
                tasklife.set_waiting(self.root, task, None)  # the person answered
            except Exception:  # noqa: BLE001
                pass
            self.begin(task, "say", pre)
        return self.sent(task, found, job, text, done, extra)

    def steered_late(self, task: str, found: Dict[str, Any], text: str, owed_ids: List[str], files: List[Dict[str, Any]], lang: str, pre: Any) -> Dict[str, Any]:
        """1.9.2 (F3): "Say something" pressed in the second the agent's turn ended: the link refused the steer as `not-busy`, and the words used to be lost ("Not applied, try again", gone on reload). They go now as a
        plain message of the idle chat (placed as any send is: that chat, compacted first, or a new one), without the person's saved drafts: they did not ask for them in a steer. `as: "message"` tells the page
        what happened. A refusal of that send is a `Fallback` with the words, as for any send."""
        made = {"text": text, "lang": lang if lang in chatsend.LANGS else "en"}
        try:
            went = self.placed(task, found, made, files, "send")
        except vslink.Refused as error:
            raise Fallback(self.refusal(error.why), text) from None
        except Exception as error:  # noqa: BLE001 - the host said no: the person copies the text
            raise Fallback(ahp_scrub(error), text) from None
        done, model, think = went["done"], went["model"], went["think"]
        chatsend.drop_owed(self.root, task, owed_ids)
        self.took_over(task)
        try:
            tasklife.set_waiting(self.root, task, None)  # the person answered: the card goes now
        except Exception:  # noqa: BLE001
            pass
        extra = {"why": "", "lang": made["lang"], "model": model or {}, "files": chatsend.listed(files), "late": True, **({"think": think} if think else {}), **({"place": went["place"]} if went["place"] else {})}
        if went["kind"] == "new-chat":
            self.begin(task, "newchat", pre)
            return {**self.sent(task, found, "new-chat", went["text"], done, extra), "as": "message"}
        self.begin(task, "answer", pre)
        return {**self.sent(task, found, "answer", text, done, extra), "as": "message"}

    def queue(self, data: Dict[str, Any]) -> Dict[str, Any]:
        return self.steer(data, "queue")

    def unqueue(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Take one queued message back before Copilot sends it; its words come back for the reply box."""
        task, _found = self.target(data)
        try:
            done = self.link.dispatch("unqueue", task, plan={"id": str(data.get("id", ""))[:100]})
        except vslink.Refused as error:
            raise CommandError(self.refusal(error.why)) from None
        except Exception as error:  # noqa: BLE001
            raise CommandError(ahp_scrub(error)) from None
        with task_ops.locked(self.root, task) as again:
            task_ops.note(again, "chat-unqueue", chatsend.summary(done["text"]))
        chinese = done["text"].startswith(chatsend.ZH_MARK)
        return {"text": done["text"][len(chatsend.ZH_MARK):].lstrip() if chinese else done["text"], "lang": "zh" if chinese else "en", "files": []}

    def resume(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Try again: the last turn of the chat ended in an error the host can run again (a limit or a broken connection), and it runs again with the same message."""
        task, _found = self.target(data)
        pre = self.before(task)
        try:
            self.link.dispatch("resume", task)
        except vslink.Refused as error:
            raise CommandError(self.refusal(error.why)) from None
        except Exception as error:  # noqa: BLE001
            raise CommandError(ahp_scrub(error)) from None
        self.begin(task, "retry", pre)
        with task_ops.locked(self.root, task) as again:
            task_ops.note(again, "chat-resume", "-")
        return {"resumed": True}

    def guardon(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """(hook extension) "Turn on and send" (`check` false: the board sets the host's extension setting) or "Check again" (`check` true): the guard looks again, and when it says yes the message it refused goes
        the way the person sent it (a send of a task: its text, model and files; a new task: its chat is made again). `task`: a task, the name of a new task whose chat was refused, or `vslink.SUPER_KEY` (the super agent's chat: its waiting words go out, `sent` says whether there were any). Nothing kept: the guard is only cleared."""
        name = str(data.get("task", ""))
        if name == vslink.SUPER_KEY:  # the super agent's chat (play feedback 1, 2026-12-01: its page had no way to turn the extension on): the setting, then the words that wait go out
            try:
                self.link.guard_on(vslink.SUPER_KEY, data.get("check") is not True)
            except vslink.Refused as error:
                raise CommandError(self.refusal(error.why)) from None
            except Exception as error:  # noqa: BLE001
                raise CommandError(ahp_scrub(error)) from None
            return {"guard": "on", "sent": self.brain.retry_now()}
        try:
            resolved = task_ops.resolve(self.root, name)
            exists = tasks.read(self.root, resolved) is not None
        except CommandError:
            resolved, exists = name, False
        if not name.strip() or (not exists and not self.link.guard_of(name)):
            if name.strip() and name in self.link.waiting_names():
                return {"guard": "on", "made": True}  # 1.9.2 (F2): a second press (or another page's) after the first one turned it on and made the chat: nothing is refused, it is being made
            raise CommandError(self.refusal("setting"))  # no task, and no refused new task of that name
        task = resolved if exists else name
        if exists:
            task_ops.require_open(tasks.read(self.root, task) or {})
        try:
            self.link.guard_on(task, data.get("check") is not True)
        except vslink.Refused as error:
            raise CommandError(self.refusal(error.why)) from None
        except Exception as error:  # noqa: BLE001
            raise CommandError(ahp_scrub(error)) from None
        if not exists:
            return {"guard": "on", "made": self.link.remake(name)}
        kept = self.link.take_refused(task)
        found = tasks.read(self.root, task) or {}
        if not kept and data.get("again") is True:  # a turn the board stopped: a short "go on" in the same chat starts the extension again
            text, _problem = chatsend.steer_text(GO_ON, chatsend.reply_of(self.root, task))
            kept = {"text": text, "model": thinkfacts.pick(self.root, self.link, task, found)[0], "attachments": []}
        if not kept:
            return {"guard": "on", "sent": False}
        pre = self.before(task)
        try:
            done = self.link.dispatch("send", task, kept["text"], kept["model"], kept["attachments"])
        except vslink.Refused as error:
            raise CommandError(self.refusal(error.why)) from None  # a refusal keeps the message again (`dispatch`)
        except Exception as error:  # noqa: BLE001
            raise CommandError(ahp_scrub(error)) from None
        self.took_over(task)  # the person's press sent it, whoever's words were kept
        try:
            tasklife.set_waiting(self.root, task, None)
        except Exception:  # noqa: BLE001
            pass
        self.begin(task, "go", pre)
        self.sent(task, found, "send", kept["text"], done, {"why": "", "lang": "", "model": kept["model"] or {}, "drafts": 0, "files": chatsend.listed(kept["attachments"] or [])})
        return {"guard": "on", "sent": True}

    def retake(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """1.9.3: the person asks for the question of a chat the board does not hold (it waits for them, and the board never takes such a chat back by itself after a start): the board holds the chat and its session again,
        so the question is read and the page shows its buttons. Only the paired browser."""
        task, _found = self.target(data)
        try:
            done = self.link.dispatch("retake", task)
        except vslink.Refused as error:
            raise CommandError(self.refusal(error.why)) from None
        except Exception as error:  # noqa: BLE001
            raise CommandError(ahp_scrub(error)) from None
        return {"taken": True, "asked": self.link.ask_of(task) is not None, "chat": done.get("chat", "")}

    def bgstop(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """B16: stop one shell the chat of the task runs in the background (`id`, as the Live tab lists it)."""
        task, _found = self.target(data)
        ident = str(data.get("id", ""))[:200]
        if not ident.startswith("shell:"):
            raise CommandError(say("ask.refused.shown"))
        try:
            done = self.link.dispatch("bgstop", task, ident)
        except vslink.Refused as error:
            raise CommandError(self.refusal(error.why)) from None
        except Exception as error:  # noqa: BLE001
            raise CommandError(ahp_scrub(error)) from None
        try:
            with task_ops.locked(self.root, task) as again:
                task_ops.note(again, "stop", "background " + ident[6:66])
        except Exception:  # noqa: BLE001
            pass
        return {"stopped": done.get("stopped", False)}

    def jobwatch(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """The person on one watched job (`id`, as the page lists it): `do` = `stop` (no more looks; the job goes on and the agent is not woken for it), `again` (look again) or `tell` (the message that
        may not have arrived goes once more). The watcher is told, so the look or the message comes at once."""
        task, _found = self.target(data)
        name, ident, do = task.split("/")[-1], str(data.get("id", ""))[:40], str(data.get("do", ""))
        if do not in ("stop", "again", "tell") or watches.find(self.root, name, ident) is None:
            raise CommandError(say("ask.refused.shown"))
        if do == "tell":
            watches.send_again(self.root, name, ident)
        else:
            watches.set_state(self.root, name, ident, watches.STOPPED if do == "stop" else watches.WATCHING, why="job.stopped" if do == "stop" else "")
        if do != "stop":
            self.watch_heard(name, "watch")
        return {"done": do}

    def stop(self, data: Dict[str, Any]) -> Dict[str, Any]:
        task, found = self.target(data)
        before = autorun.halt(self.root, task)  # K1: the chat's Stop also stops the subagents that run (Copilot CLI stops only the main turn); set first, so no call of theirs slips in before it
        try:
            done = self.link.dispatch("stop", task)
        except vslink.Refused as error:
            if error.why != "timeout":  # no answer in time: the stop may have gone out, so the workers stay stopped
                autorun.restore(self.root, task, before)  # nothing was stopped (no turn runs): the halt is what it was
            raise CommandError(self.refusal(error.why)) from None
        except Exception as error:  # noqa: BLE001
            autorun.restore(self.root, task, before)
            raise CommandError(ahp_scrub(error)) from None
        try:
            with task_ops.locked(self.root, task) as again:
                task_ops.note(again, "stop", (done.get("title") or "-")[:60])
        except Exception:  # noqa: BLE001
            pass
        return {"stopped": True, "chat": done.get("title", "")}

    # --- autorun (1.8, step 9): the Start form, the run card, Stop ------------------------------------------------------

    def autorun_on(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """`step` preview: what the Start form draws (`autorun_board.form`, with `cost_optimization`). Switching on is not done here any more: it is `POST /api/subagents` with `autorun: true` (any other `step`,
        a missing one too, is refused with `autorun.board.moved`). A person's click only (a paired browser)."""
        if str(data.get("step", "act")) != "preview":
            raise CommandError(say("autorun.board.moved"))
        if "autorun on" not in self.actions:
            raise CommandError(say("serve.action.off", action="autorun on"))
        task = task_ops.resolve(self.root, str(data.get("task", "")))
        still = self.idle("autorun on", task)  # the hook log alone cannot say the agent has stopped: VS Code's word wins (1.6.105)
        return self.autorun_form(task, self.link.model_list(), still)

    def autorun_start_run(self, task: str, picks: Dict[str, Any], models: List[Dict[str, Any]], still: bool) -> Dict[str, Any]:
        """Check the picks of `picks` (`main_model`, `worker_model`, `compact_percent`; the old `manager_model` and `worker` are read too) against the host's list, switch autorun on (`autorun.turn_on`: a pick left out is
        `auto` with Harness cost optimization on, refused by name with it off), and give the Start order to the link thread: `/compact` when the chat has history, `/harness-autorun` with the chosen main model
        (no model for `auto`: the chat keeps its own, and the model routing picks the rest). The chat is the task's own, as it is: no new chat."""
        options = autorun_board.options_of(self.root, picks, models)
        why = self.link.check(task, "config")  # the chat must be there to be set up and woken
        if why:
            raise CommandError(self.refusal(why))
        if thinkfacts.mode(self.root) == "harness":  # a pick left out is `auto` (`autorun.picks_of`): the routing picks it now, with the host's list and the chat as they are
            picked = thinkfacts.subagent_picks(self.root, self.link, task, task_ops.read(self.root, task) or {})  # the routing's picks (`subpick`): None when the host's list is not known
            if picked is not None:
                options = dict(options, picked=picked)
        result = autorun.turn_on(self.root, task, interactive=True, force=still, options=options, page=True)
        noted(self.root, task, "autorun on")
        made = autorun.config_of(self.root, task)
        main = made.get("manager_model") if isinstance(made.get("manager_model"), dict) else {}
        if main.get("id") == autorun.AUTO:
            main = (options.get("picked") or {}).get("main_message") or {}  # the flow model when review is on; else none named: the chat keeps its own
        self.link.start_order(task, main)
        return result

    def autorun_armed(self, task: str) -> bool:
        """1.9.2 (N2): did the person choose "Autorun after the plan is approved" for this task (`tasklife.AUTORUN_PLAN_KEY`) and has autorun not started since? Never raises."""
        try:
            return bool((task_ops.read(self.root, task_ops.resolve(self.root, task)) or {}).get(tasklife.AUTORUN_PLAN_KEY))
        except Exception:  # noqa: BLE001 - not known: the plain approval
            return False

    def autorun_after_plan(self, task: str, words: str = "") -> str:
        """1.9.2 (N2): the plan was just approved on a task that had autorun armed in New task: the mark is taken away (one try), then autorun starts with the picks left to the routing (`autorun_start_run`, no
        picks given: `auto`). When it cannot start (cost optimization is off and a pick is missing, no chat, no open step), the history says why and the agent is woken as after any approval, so the task goes on by hand.
        Returns what the page's card says about the agent: `autorun` or `sending`."""
        name = task_ops.resolve(self.root, task)
        try:
            with task_ops.locked(self.root, name) as held:
                held.pop(tasklife.AUTORUN_PLAN_KEY, None)
            self.autorun_start_run(name, {}, self.link.model_list(), self.autorun_can_start(name))
            return "autorun"
        except Exception as error:  # noqa: BLE001 - autorun is an extra: whatever stops it, the approval stands and the agent goes on
            try:
                with task_ops.locked(self.root, name) as held:
                    task_ops.note(held, "autorun-plan", "not started: " + str(error)[:200])
            except Exception:  # noqa: BLE001
                pass
            self.wake_soon(name, words)
            return "sending"

    def autorun_can_start(self, task: str) -> bool:
        """What `autorun_start_run` would refuse, looked at before `POST /api/subagents` stores review, workers or credits: the task is open and has no live run, the chat can be set up, the agent is not in the middle of a turn (VS Code's word
        wins), the plan is approved and a step is open. Raises as the start would; returns whether the agent counts as still (the `force` of the start)."""
        found = task_ops.read(self.root, task)
        task_ops.require_open(found)
        if autorun.is_live(found):
            raise CommandError(autorun.say("autorun.on.live", name=task_ops.name_of(task)))  # a run that goes on is not started again (`turn_on` says the same)
        why = self.link.check(task, "config")
        if why:
            raise CommandError(self.refusal(why))
        still = self.idle("autorun on", task)
        tasklife.require_idle(self.root, found, "task autorun on", still)
        refused = autorun.refusal_of(self.root, task, found, page=True)  # the board's words name no command (1.9.2, F4); `needs` on it says what is missing
        if refused is not None:
            raise refused
        return still

    def autorun_form(self, task: str, models: List[Dict[str, Any]], still: bool) -> Dict[str, Any]:
        found = autorun_board.form(self.root, task, models)
        found["screen"], found["ask"] = [], ""  # the code screen is gone: there is nothing to read before the picks
        found["problems"] = autorun.requirements(self.root, task, task_ops.read(self.root, task) or {}, page=True)  # the board's words, no command (1.9.2, F4)
        found["blocked"] = self.refusal(self.link.check(task, "config")) if self.link.check(task, "config") else ""
        if not found["problems"]:
            try:
                tasklife.require_idle(self.root, task_ops.read(self.root, task), "task autorun on", still)
            except CommandError as error:
                found["problems"] = [str(error)]
        return found

    def autorun_stop(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Stop on the run card: autorun off as the person (reason `person`), then the turn the chat runs is stopped the way the Stop button does it. The relay then finds autorun off and sends nothing."""
        task = task_ops.resolve(self.root, str(data.get("task", "")))
        result = autorun.turn_off(self.root, task, "", interactive=True)
        autorun.halt(self.root, task)  # K1: also when no turn runs: a background worker may
        self.link.cancel_start(task)
        noted(self.root, task, "autorun stop")
        stopped = False
        try:
            self.link.dispatch("stop", task)
            stopped = True
        except vslink.Refused:
            pass  # no turn runs, or no chat to reach: autorun is off, which is what was asked
        except Exception:  # noqa: BLE001 - the run is off; the person may stop the chat in VS Code
            pass
        return {"autorun": result["autorun"], "next": result["next"], "chat_stopped": stopped}

    def autorun_answers(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """`POST /api/autorun/answers {task, answers: [{id, option} | {id, text}]}` (AUTORUN-API section 6; the paired browser, a person only): `autorun.answer` writes the answers into QUESTIONS.md; when none is left open the parked
        steps are open again, the run goes back to `on` and the link thread wakes the agent as it does for any run that is on. The result is the run card."""
        task = task_ops.resolve(self.root, str(data.get("task", "")))
        autorun.answer(self.root, task, data.get("answers"), interactive=True)
        noted(self.root, task, "autorun answers")
        return autorun_board.card(self.root, task)

    def subagents(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """`POST /api/subagents {task, review?, workers?, credits?, autorun?, main_model?, worker_model?, compact_percent?}` (the paired browser, no code, like `review set`): what is given is set, what is left out stays;
        `credits: null` is no limit. `autorun: true` switches autorun on with the three picks (`autorun_start_run`: the picks are checked first, then the switches are set, then the run starts); `autorun: false` is the Stop
        of the run card (reason `person`). The result is `{task, subagents: <status>}`. Raises (the page shows it) when a value is out of range, a pick is missing (cost optimization off), the task is closed or autorun cannot start."""
        task = task_ops.resolve(self.root, str(data.get("task", "")))
        want = data.get("autorun")
        if "autorun" in data and not isinstance(want, bool):
            raise CommandError(say("subagents.set.autorun"))
        if want is True and "autorun on" not in self.actions:
            raise CommandError(say("serve.action.off", action="autorun on"))
        models = self.link.model_list() if want is True else []
        still = False
        refused: Optional[CommandError] = None
        if want is True:
            try:
                autorun.picks_of(self.root, autorun_board.options_of(self.root, data, models))  # the picks are looked at before anything is changed
                still = self.autorun_can_start(task)
            except CommandError as error:
                if not getattr(error, "needs", None):
                    raise  # a pick that is wrong, a run that is live, a chat that cannot be set up, an agent at work: the whole Apply is refused and nothing is stored, as before
                refused, want = error, None  # 1.9.2 (F4): what autorun lacks (a plan, its approval, a step) refuses autorun, not the whole Apply: the other switches the person set are stored, and only autorun stays off, with its reason
        elif want is False and not autorun.is_live(task_ops.read(self.root, task) or {}):
            raise CommandError(say("autorun.off.not_on", name=task_ops.name_of(task)))  # a stop that cannot be done stores no switch either
        result = subagents_state.set_by_person(
            self.root, task, data.get("review"), data.get("workers"), data["credits"] if "credits" in data else subagents_state.KEEP, by="board", interactive=True,
        )
        noted(self.root, task, "subagents set")
        if want is True:
            started = self.autorun_start_run(task, data, models, still)
            result["next"] = say("autorun.board.started")
            result["autorun"] = {"open_steps": started["open_steps"], "picks": started["picks"]}
        elif want is False:
            stopped = self.autorun_stop(data)
            result["next"], result["chat_stopped"] = stopped["next"], stopped["chat_stopped"]
        if refused is not None:
            needs = list(getattr(refused, "needs", None) or [])
            shut = planconns.closed(self.root, task_ops.resolve(self.root, task), task_ops.read(self.root, task) or {}) if "conn" in needs else []
            result["refused"] = {"autorun": str(refused), "needs": needs, "ask": autorun.ask_text(needs, line_missing="conn" in needs and not shut), "conns": bool(shut)}  # what the window shows: the reason in plain words, and the text its button sends to the agent ("" without a button)
        if want is not None or refused is not None:  # the switches were read before the run started or stopped: the status is read again
            now = task_ops.read(self.root, task)
            result["subagents"] = subagents_state.status_of(now, running=autorun.open_workers(now), root=self.root, task=task)
        return result

    def subagents_view(self, task: str) -> Dict[str, Any]:
        """`GET /api/subagents?task=T`: the steps of the plan with their files, the worker calls of the run ledger with their summaries, and the status (SUBAGENTS-API section 4). A read."""
        found = subagents_state.view(self.root, task_ops.resolve(self.root, task))
        try:  # 1.9.2 (F4): what autorun lacks, in the board's words, so that the window can say it when the switch is turned on, and offer the way
            now = task_ops.read(self.root, task_ops.resolve(self.root, task)) or {}
            if not autorun.is_live(now):
                needs = autorun.needs(self.root, task_ops.resolve(self.root, task), now)
                shut = planconns.closed(self.root, task_ops.resolve(self.root, task), now) if "conn" in needs else []  # the plan's connections that are not open: the window offers Open connections
                found["status"]["autorun_needs"] = {"needs": needs, "words": autorun.requirements(self.root, task_ops.resolve(self.root, task), now, page=True), "ask": autorun.ask_text(needs, line_missing="conn" in needs and not shut), "conns": bool(shut)} if needs else None
        except Exception:  # noqa: BLE001 - a helper: the window then learns it from the refusal of Apply
            pass
        return found

    def autorun_card(self, task: str) -> Dict[str, Any]:
        """The run card of the task page: `autorun_board.card`. A read; the paired browser only, as the other two. With no chat a message can reach, no blocked step offers one (`ask`)."""
        card = autorun_board.card(self.root, task_ops.resolve(self.root, task))
        if card["blocked"] and self.link.check(card["task"], "send") not in ("", "not-idle"):
            card["blocked"] = [dict(item, ask="") for item in card["blocked"]]
        card["again"] = self.autorun_again(card["task"]) if card["show"] and card["autorun"] == "off" else None
        return card

    def autorun_again(self, task: str) -> Optional[Dict[str, Any]]:
        """For "Run again" on a stopped run: `{picks, harness}` of the last run, or None when autorun cannot start now (`autorun_can_start`), is not offered here, or the task is paused. A read."""
        try:
            data = task_ops.read(self.root, task)
            if "autorun on" not in self.actions or data.get("paused") or not autorun.state_of(data).get("started_at"):
                return None
            self.autorun_can_start(task)
            return {"picks": autorun.picks_shown(data), "harness": thinkfacts.mode(self.root) == "harness"}
        except Exception:  # noqa: BLE001 - no button: the card says why the run stopped as before
            return None

    @staticmethod
    def compact_refusal(why: str) -> str:
        """Compact has its own words: the send ones tell a person to copy and paste, and there is nothing to paste here."""
        known = ("off", "not-ready", "unbound", "unsure", "changed", "not-idle", "timeout")
        return say(f"compact.refused.{why}" if why in known else "compact.refused.other")

    def compact(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """The compact button: `/compact` as a message, to an idle chat only, as a send is. The only control mark the board sends; nothing but this call sends it."""
        task, found = self.target(data)
        pre = self.before(task)
        try:
            done = self.link.dispatch("send", task, chatsend.COMPACT_TEXT)  # no model: the chat keeps the one it has
        except vslink.Refused as error:
            raise CommandError(self.compact_refusal(error.why)) from None
        except Exception as error:  # noqa: BLE001
            raise CommandError(ahp_scrub(error)) from None
        self.begin(task, "compact", pre)
        return self.sent(task, found, "compact", chatsend.COMPACT_TEXT, done)

    # --- allow, deny, answer (B75) ----------------------------------------------------------------------------------

    def ask_plan(self, data: Dict[str, Any], key: str) -> Dict[str, Any]:
        """What the page says it showed: the item (`id`), the call or request in it (`key`) and the `digest` of the text. All three, or nothing is done: never "whatever is pending"."""
        plan = {"id": str(data.get("id", "")).strip(), "key": str(data.get(key, "")).strip(), "digest": str(data.get("digest", "")).strip()}
        if not all(plan.values()):
            raise CommandError(say("ask.refused.shown"))
        return plan

    def asked(self, task: str, kind: str, detail: str, entry: Dict[str, Any]) -> None:
        """After the host was told: one line of history and one line of `.task/sent.jsonl`. A decision that went must not come back as an error because a note could not be written."""
        try:
            chatsend.record(self.root, task, dict(entry, at=utc_now(), task=task, kind=kind))
            with task_ops.locked(self.root, task) as again:
                task_ops.note(again, kind, detail)
        except Exception:  # noqa: BLE001
            pass

    def respond(self, kind: str, task: str, plan: Dict[str, Any]) -> Dict[str, Any]:
        try:
            return self.link.respond(kind, task, plan)
        except vslink.Refused as error:
            raise CommandError(self.refusal(error.why)) from None
        except chatask.AnswerError as error:
            raise CommandError(say(f"ask.refused.answer.{error.code}", question=error.title)) from None
        except Exception as error:  # noqa: BLE001 - the host said no: the name of the error only
            raise CommandError(ahp_scrub(error)) from None

    def confirm(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Allow or deny the one tool call the page showed (`decision`: allow or deny). Read again before it is done; refused when the call is gone or changed."""
        task, _found = self.target(data)
        decision = str(data.get("decision", ""))
        if decision not in ("allow", "deny"):
            raise CommandError(say("ask.refused.decision"))
        plan = dict(self.ask_plan(data, "tool_call_id"), approved=decision == "allow")
        pre = self.before(task)
        done = self.respond("confirm", task, plan)
        view = done["view"]
        if decision == "allow" or view.get("stage") == "result":  # a result kept from the model lets the agent go on too
            self.begin(task, "allow", pre)
        command = chatask.one_line(view["command"], chatask.MAX_LINE)
        stage = " result" if view.get("stage") == "result" else ""  # B5: the result of a call that ran was sent to the model, or kept from it
        self.asked(task, "confirm", f"{decision}{stage}: {view['tool'] or '-'} {command}".strip(), {"decision": decision, "tool": view["tool"], "tool_call_id": view["tool_call_id"], "command": view["command"], "chat": done["chat"], **({"stage": "result"} if stage else {})})
        return {"decided": decision, "chat": done["title"]}

    def answer(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Answer the one question the page showed (`answers`: {question id: value}). Read again before it is done; refused when the question is gone or changed."""
        task, _found = self.target(data)
        answers = data.get("answers")
        if not isinstance(answers, dict):
            raise CommandError(say("ask.refused.answer.unknown", question=""))
        plan = dict(self.ask_plan(data, "request_id"), answers=answers)
        pre = self.before(task)
        done = self.respond("answer", task, plan)
        self.begin(task, "question", pre)
        view = done["view"]
        self.asked(task, "question", done["line"] if (view["message"] or "-") in done["line"] else (view["message"] or "-")[:60] + ": " + done["line"], {"request_id": view["request_id"], "question": view["message"], "answer": done["line"], "chat": done["chat"]})
        return {"answered": True, "chat": done["title"]}

    def create_options(self) -> Dict[str, Any]:
        """What the new-task dialog offers: the models the host lists now (policy filtered), the kinds, the tasks a fork may start from, and whether VS Code is ready."""
        status = self.link.status()
        sources = []
        for folder in tasks.folders(self.root):
            found = tasks.read(self.root, folder) or {}
            sources.append({"name": task_ops.name_of(folder), "kind": str(found.get("kind") or ""), "status": str(found.get("status") or "")})
        return {"ready": bool(status["ready"]), "why": status["why"], "models": self.link.model_list(), "kinds": list(tasks.KINDS), "sources": sources,
                "limit": chatnew.MAX_TEXT, "link_types": toolpacks.link_types(self.root),
                "connections": self.start_connections(), "review_max": taskreview.settings(self.root)["max_n"], "workers_max": subagents_state.settings(self.root)["max_workers"],  # 1.9.2 (N2): what the settings panel of the form offers
                "defaults": self.kind_defaults(),  # 1.9.6 (D15): the model a new task of each kind starts on when none was picked before
                "domains": intake.kb_domains(self.root)}  # the knowledge base domains a task may be about (none is a choice); empty: no knowledge base has one

    def kind_defaults(self) -> Dict[str, str]:
        """1.9.6 (D15, Q8): `{kind: model id}`, what thinkfacts takes for a chat of that kind when nobody picked (dev Sonnet, qa Haiku); a kind the host lists no model for is left out."""
        out: Dict[str, str] = {}
        for kind in tasks.KINDS:
            found = thinkfacts.kind_default(self.root, self.link, {"kind": kind})
            if found:
                out[kind] = str(found["id"])
        return out

    def start_connections(self) -> List[Dict[str, Any]]:
        """1.9.2 (N2): the connections the settings panel of New task lists, the same rows as the task page's Environments (`taskdesk.allow_view`: name, group, env, why it cannot be opened, access). A helper: a list that cannot be read gives none."""
        try:
            return list(taskdesk.allow_view(self.root, {}).get("all") or [])
        except Exception:  # noqa: BLE001 - the panel then says there is no connection
            return []

    def create(self, data: Dict[str, Any], unattended: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """`step` options: what the dialog offers. `preview`: the first message, whole, and whether it can go now. `act`: make the chat in VS Code and send it. Every field is checked here again.
        `unattended` (`{event, deadline, limit}`): the run has nobody at the screen (`core.unattended`). Only code inside this process passes it; nothing a page sends becomes a mark."""
        if unattended is not None:
            event, deadline, limit = (unattended.get(key) for key in ("event", "deadline", "limit")) if isinstance(unattended, dict) and set(unattended) == {"event", "deadline", "limit"} else (None, None, None)
            if not (isinstance(event, str) and event and isinstance(deadline, (int, float)) and not isinstance(deadline, bool) and isinstance(limit, int) and not isinstance(limit, bool) and limit > 0):
                raise ValueError("unattended: {event: str, deadline: number, limit: int}")
        step = str(data.get("step", "act"))
        if step == "options":
            return dict(self.create_options())
        why = self.link.create_blocked()
        if step == "preview":  # the message grows while the person types: it is made without VS Code, by the same code as the real one; `blocked` is why it cannot go now, `problem` what is not right in the fields
            made = chatnew.preview(self.root, data, [] if why else self.link.model_list(), self.link.waiting_names())
            return {**made, "blocked": self.create_refusal(why) if why else ""}
        if why:
            raise CommandError(self.create_refusal(why))
        plan = chatnew.validate(self.root, data, self.link.model_list(), self.link.waiting_names())
        if isinstance(plan.get("start"), dict):
            plan["start"].pop("unattended", None)  # the mark of an unattended run comes from the argument only, never from the request
        if unattended is not None:
            plan["start"] = {**(plan.get("start") or {}), "unattended": dict(unattended)}  # into the start file for `task new`, and with the plan into `link.create`
        thinkfacts.plan_new(self.root, self.link, plan, data.get("think"))  # (1.9) the harness picks the model of the first message from the level, unless the person picks models
        text = chatnew.first_message(plan)
        files = self.files_of(data)
        self.stash_files(plan, files, data)  # 1.9.11: the files go into the task's REF/attached/ when `task new` makes it; the first message names them there
        tasklife.stash_start(self.root, plan["name"], plan.get("start"))  # 1.9.2 (N2): what the person chose in the form waits for `task new`, which puts it on the task in the call that makes it (empty: an earlier try's file goes)
        try:
            done = self.link.create(plan, text, files, cid=str(data.get("cid") or ""))  # 1.9.x: the page's cid goes into `making` and the row, a malformed one is dropped there
        except vslink.Refused as error:
            tasklife.stash_start(self.root, plan["name"], None)
            superfiles.drop(self.root, plan["name"])
            raise CommandError(self.create_refusal(error.why)) from None
        except Exception as error:  # noqa: BLE001 - the host said no: what kind of error, and the host's own words (not those of another error: they may hold a path)
            tasklife.stash_start(self.root, plan["name"], None)
            superfiles.drop(self.root, plan["name"])
            raise CommandError(say("create.refused.host", why=host_words(error))) from None
        self.journal_card(data, plan["name"])
        if done.get("pending"):  # 1.8.7: handed to VS Code; the board's "being created" shows how it goes, with no time limit
            return {"created": True, "pending": True, "name": plan["name"], "initiator": "", "warn": "", "unchecked": False, "text": text, "then": plan.get("then") or "", "model": plan["model"] or {}}
        initiator = str(done.get("initiator") or "")
        warn = say("create.warn.initiator", initiator=initiator) if initiator and initiator != "vscode" else ""
        return {"created": True, "name": plan["name"], "initiator": initiator, "warn": warn, "unchecked": not initiator, "text": text, "then": plan.get("then") or "", "model": plan["model"] or {}}

    def journal_card(self, data: Dict[str, Any], name: str) -> None:
        """A new task made from a Super card's form (`card`: `superexec.cid_of` of that proposal): one `pressed` line, so that the card shows "Task created" from then on, after a reload too (`SuperBrain.made`). A helper."""
        card = vslink.clean_cid(data.get("card"))
        if not card:
            return
        try:
            superjournal.append(self.root, "pressed", by="you", task=name, act="create", result="done", card=card)
        except Exception:  # noqa: BLE001 - a helper
            pass

    def stash_files(self, plan: Dict[str, Any], files: List[Dict[str, Any]], data: Dict[str, Any]) -> None:
        """1.9.11: the files of a new task, kept for `task new` (`superfiles.stash`): the form's own (`files`, checked by `chatsend.attachments`), then the super agent's files the form names
        (`super_files`), under the names of `plan["attached"]`. A file named that is gone or not of the super agent's folder refuses the create, as a file too big does: the agent would be told of a
        file it does not get."""
        refs = superfiles.refs_of(data.get("super_files"))
        if len(files) + len(refs) > chatsend.MAX_FILES:
            raise CommandError(self.refusal("file-count"))
        try:
            kept = [(item["label"], b64decode(item["data"])) for item in files] + superfiles.read(self.root, refs, chatsend.MAX_FILE)
        except ValueError as error:
            raise CommandError(self.refusal(str(error))) from None
        if sum(len(blob) for _name, blob in kept) > chatsend.MAX_FILES_TOTAL:
            raise CommandError(self.refusal("file-big"))
        names = plan.get("attached") or []
        if len(names) != len(kept):  # the plan was made from the same request: a difference is a bug, never a guess
            raise CommandError(self.refusal("file-bad"))
        try:
            superfiles.stash(self.root, plan["name"], list(zip(names, (blob for _name, blob in kept))))
        except OSError:
            raise CommandError(self.refusal("file-bad")) from None

    def super_file(self, ref: str) -> Tuple[bytes, str]:
        """1.9.11 (`GET /api/super/file?path=`): a picture the person attached in the super agent's chat, for the small image on a card and in New task. Only a picture of that folder; else CommandError."""
        found, _why = superfiles.resolve(self.root, ref)
        kind = superfiles.content_type(found) if found is not None else ""
        if found is None or not kind or found.stat().st_size > chatsend.MAX_FILE:
            raise CommandError("not a picture of the super agent's files")
        return found.read_bytes(), kind

    def propose_start(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """1.9.10: Start on the card of a task the agent proposed (`task propose`): the board's New task flow makes the chat (`create`: the same checks, the same first message, which is the person's own words), with the
        task whose conclusions it takes as the `source` when the agent asked for that (the chat then forks: `harness-task-fork`). One Start at a time; the proposal is marked started when the chat is made, and stays
        open when the board could not make it (the reason is shown on the card)."""
        task, found = self.target(data)
        with taskpropose.START_LOCK:
            entry = taskpropose.find_open(found, str(data.get("id", ""))[:40])
            made = self.create({"step": "act", "name": entry["name"], "kind": entry["kind"], "text": entry["text"], "source": entry.get("from") or "", "domains_open": True})  # nobody picked a domain: the new task's agent asks (2026-12-18)
            taskpropose.mark(self.root, task, entry["id"], taskpropose.STARTED)
        return {"started": True, "name": entry["name"], "pending": bool(made.get("pending")), "warn": made.get("warn") or ""}

    def propose_dismiss(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """1.9.10: Dismiss on the card: the proposal goes; the agent of the task is told at its next prompt, once."""
        task, _found = self.target(data)
        return taskpropose.dismiss(self.root, task, str(data.get("id", ""))[:40])

    def draft(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """The Drafts box of the task page (B77): `op` list, add, edit, delete or use (switch a draft in or out of the next send). The answer holds the drafts: they are the person's notes, so only the paired browser reads them."""
        task, _found = self.target(data)
        op = str(data.get("op", "add"))
        out: Dict[str, Any] = {"saved": True}
        try:
            if op == "add":
                out["at"] = chatsend.add_draft(self.root, task, str(data.get("text", "")))["at"]
            elif op == "edit":
                chatsend.change_draft(self.root, task, str(data.get("id", "")), text=str(data.get("text", "")))
            elif op == "delete":
                chatsend.change_draft(self.root, task, str(data.get("id", "")), delete=True)
            elif op == "use":
                chatsend.change_draft(self.root, task, str(data.get("id", "")), use=bool(data.get("use")))
            elif op != "list":
                raise ValueError("gone")
        except ValueError as error:
            raise CommandError(self.refusal("draft." + str(error))) from None
        items = chatsend.drafts(self.root, task)
        out.update({"items": items, "count": len(items), "max": chatsend.MAX_DRAFTS})
        return out

    def think_keep(self, task: str, level: Any) -> Dict[str, Any]:
        """Keep the thinking level on the task (`think.level`, 0 to 3) until the person changes it; one line of history when it changed. Returns the task as it is now."""
        if isinstance(level, bool) or not isinstance(level, int) or level not in thinklevel.LEVELS:
            raise CommandError(say("serve.refused.request"))
        with task_ops.locked(self.root, task) as again:
            was = thinkfacts.level(again)
            if was != level:
                again["think"] = {"level": level, "at": utc_now()}
                task_ops.note(again, "think-level", f"{thinklevel.NAMES[was]} -> {thinklevel.NAMES[level]}")
            return dict(again)

    def think(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """The brain slider (1.9). `step` read: what the slider shows (`thinkfacts.view`), for a task, or for the New task form (`kind`, no task: a new chat). `step` set: keep `level` on the task, then the same answer."""
        step = str(data.get("step", "read"))
        if step == "cap":  # Settings > Preference, Models: Harness: the highest level a task may be set to. `cap` absent: read; 0-3 sets it; null removes it
            if "cap" in data:
                wanted = data.get("cap")
                if wanted is not None and (not isinstance(wanted, int) or isinstance(wanted, bool) or wanted not in thinklevel.LEVELS):
                    raise CommandError(say("serve.refused.request"))
                self.keep_override(thinkfacts.CAP_KEY, wanted)
            return {"cap": thinkfacts.cap(self.root)}
        if not data.get("task"):
            kind = str(data.get("kind") or "dev")
            if step != "read" or kind not in tasks.KINDS:
                raise CommandError(say("serve.refused.request"))
            return thinkfacts.view(self.root, self.link, "", {"kind": kind, "think": {"level": thinklevel.level_of(data.get("level"))}}, True)
        task, found = self.target(data)
        if step == "set":
            found = self.think_keep(task, data.get("level"))
        elif step != "read":
            raise CommandError(say("serve.refused.request"))
        return thinkfacts.view(self.root, self.link, task, found)

    def setting(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """The model and thinking level of the messages the board sends (`chat.model`). Only a model the host lists, only a level that model has. `id` empty: the chat keeps its own."""
        task, _found = self.target(data)
        wanted, level, size = str(data.get("id", "")).strip(), str(data.get("thinking", "")).strip(), data.get("context") or 0
        model: Optional[Dict[str, Any]] = None
        if wanted:
            listed = {item["id"]: item for item in self.link.model_list()}
            if wanted not in listed:
                raise CommandError(self.refusal("model"))
            levels = (listed[wanted]["thinking"] or {}).get("levels") or []
            if level and level not in levels:
                raise CommandError(self.refusal("thinking"))
            size = ahp.context_size(listed[wanted], size)
            if size is None:
                raise CommandError(self.refusal("context"))
            model = ahp.model_choice(listed[wanted], level, size)
        with task_ops.locked(self.root, task) as again:
            kept = dict(again.get("chat") or {})
            if model:
                kept["model"] = model
            else:
                kept.pop("model", None)
            if kept:
                again["chat"] = kept
            else:
                again.pop("chat", None)
            task_ops.note(again, "chat-model", " ".join(str(part) for part in (wanted, level, size) if part) or "-")
        return {"model": model or {}}

    def undo(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Take the last message of the person out of the chat, with what answered it, and give back its words for the reply box. A turn that runs is stopped first (1.6.99)."""
        task, _found = self.target(data)
        try:
            done = self.link.dispatch("undo", task)
        except vslink.Refused as error:
            raise CommandError(self.refusal(error.why)) from None
        except Exception as error:  # noqa: BLE001 - the host said no
            raise CommandError(ahp_scrub(error)) from None
        with task_ops.locked(self.root, task) as again:
            task_ops.note(again, "chat-undo", chatsend.summary(done["text"]))
        chinese = done["text"].startswith(chatsend.ZH_MARK)
        return {"text": done["text"][len(chatsend.ZH_MARK):].lstrip() if chinese else done["text"], "lang": "zh" if chinese else "en", "files": done["files"]}

    def rewind(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Go back to before a message of the person (1.6.109): `step` preview says what changes; act puts the task's files back as they were at its restore point and cuts the chat
        before it, and gives back its words for the reply box. Only the chat linked to the task, idle, in this round, with no write-back since."""
        task, _found = self.target(data)
        found = task_ops.read(self.root, task)
        try:
            seq = int(data.get("seq"))
        except (TypeError, ValueError):
            raise CommandError(say("serve.refused.request")) from None
        point = next((item for item in rewind.index(self.root, task) if item["seq"] == seq and item.get("kind") == "prompt"), None)
        session = str(found.get("session_id") or "")
        why = rewind.why_not(found, point, session)
        if why:
            raise CommandError(say(f"desk.rewind.why.{why}"))
        at = rewind.seconds(point["at"])
        step = str(data.get("step", "preview"))
        try:
            if step == "preview":
                changes = rewind.preview(self.root, task, seq)
                chat = self.link.dispatch("rewind", task, plan={"at": at, "dry": True})
                return {"seq": seq, "at": point["at"], "turns": chat["turns"], "counts": {key: len(changes[key]) for key in ("back", "removed", "lost")},
                        **{key: changes[key][:rewind.LISTED] for key in ("back", "removed", "lost")}, "plan": changes["plan"], "req": changes["req"]}
            if step != "act":
                raise CommandError(say("serve.refused.request"))
            done = self.link.dispatch("rewind", task, plan={"at": at, "restore": lambda: rewind.restore(self.root, task, seq, session)})
        except vslink.Refused as error:
            raise CommandError(self.refusal(error.why)) from None
        except CommandError:
            raise
        except Exception as error:  # noqa: BLE001 - the host or the disk said no
            raise CommandError(ahp_scrub(error)) from None
        changed = done.get("changed") or {}
        with task_ops.locked(self.root, task) as again:
            task_ops.note(again, "rewind", f"{chatsend.summary(done['text'])} · {done['turns']} turn(s) · {changed.get('back', 0)} back · {changed.get('removed', 0)} aside")  # the message's words, as Withdraw notes them; not a UTC time beside the record's local ones
        chinese = done["text"].startswith(chatsend.ZH_MARK)
        return {"text": done["text"][len(chatsend.ZH_MARK):].lstrip() if chinese else done["text"], "lang": "zh" if chinese else "en", "files": done["files"],
                "back": changed.get("back", 0), "removed": changed.get("removed", 0), "aside": changed.get("aside", ""), "lost": len(changed.get("lost") or [])}

    def chatconfig(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """The mode and the tool permission of the chat of the task: told to the host at once, they hold from the next turn. Only a value the host offers;
        the mode only goes back to Interactive, since a task has its own plan and autorun (Plan or Autopilot can only have been set in VS Code)."""
        task, _found = self.target(data)
        offered = self.link.chat_options(task)
        values = {key: data[key] for key in ("mode", "autoApprove") if key in data}
        if "autoApprove" in values:  # (hook extension) no chat of the board runs on Allow all: the harness extension judges its calls, and only a person in VS Code changes this
            raise CommandError(self.refusal("setting"))
        if not values or data.get("mode", "interactive") != "interactive" or any(value not in [item["id"] for item in (offered.get(key) or {}).get("choices") or []] for key, value in values.items()):
            raise CommandError(self.refusal("setting"))
        try:
            self.link.dispatch("config", task, plan=values)
        except vslink.Refused as error:
            raise CommandError(self.refusal(error.why)) from None
        with task_ops.locked(self.root, task) as again:
            task_ops.note(again, "chat-config", " ".join(f"{key}={value}" for key, value in values.items()))
        return values


def noted(root: Path, task: str, action: str) -> None:
    """The audit trail says the action came from the board page, next to the line the action itself wrote."""
    try:
        with task_ops.locked(root, task_ops.resolve(root, task)) as data:
            task_ops.note(data, "board", action)
    except Exception:  # noqa: BLE001 - the action is done; a missing line must not undo it in the person's eyes
        pass


def handler_for(board: Board) -> type:
    allowed_hosts = {f"127.0.0.1:{board.port}", f"localhost:{board.port}"}
    allowed_origins = {f"http://{host}" for host in allowed_hosts}
    reports = (board.root / common.REPORTS_DIR).resolve()

    class Handler(http.server.BaseHTTPRequestHandler):
        server_version = "harness-board"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - the name is the base class's
            return  # the terminal shows only what the person needs

        def send(self, status: int, body: bytes, kind: str, extra: Optional[Dict[str, str]] = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            if "Cache-Control" not in (extra or {}):
                self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            if kind.startswith("text/html"):
                self.send_header("Content-Security-Policy", CSP)
            for name, value in (extra or {}).items():
                self.send_header(name, value)
            try:
                self.end_headers()
                self.wfile.write(body)
            except GONE:  # 1.7.45: the page went away before the answer (it gave up waiting, or the tab was closed): nobody is left to answer, and no traceback in the terminal
                self.close_connection = True

        def answer(self, status: int, data: Dict[str, Any], extra: Optional[Dict[str, str]] = None) -> None:
            if data.get("unpaired") is True:
                self.refused = True  # 1.9.x: the browser is not paired: the handler changed nothing (see `touching`)
            if status == 200:
                data = {**data, "language": messages.language()}  # an open page reloads its texts when this differs from the one it shows
            self.send(status, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", extra)

        def host_ok(self) -> bool:
            return self.headers.get("Host", "") in allowed_hosts

        def embedded(self) -> bool:
            """A browser inside an editor (VS Code's own, which the agent can drive with its browser tools, 1.7.14): it is never paired, so the agent
            cannot press a person's button there. Told by the user agent an Electron app sends."""
            return bool(EMBEDDED.search(self.headers.get("User-Agent", "")))

        def token(self) -> str:
            if self.embedded():
                return ""
            for part in self.headers.get("Cookie", "").split(";"):
                name, _, value = part.strip().partition("=")
                if name == board.cookie:
                    return value
            return ""

        def do_GET(self) -> None:  # noqa: N802 - the name is the base class's
            board.sync_language()
            if not self.host_ok():
                return self.send(403, b"", "text/plain")
            path = unquote(urlparse(self.path).path)
            if path.startswith("/snapshot/"):
                try:
                    filename, page = board.snapshot(path[len("/snapshot/"):].strip("/"))
                    disposition = f"attachment; filename=\"task.html\"; filename*=UTF-8''{quote(filename)}"  # the plain name is for a browser that reads only ASCII
                    return self.send(200, page.encode("utf-8"), "text/html; charset=utf-8", {"Content-Disposition": disposition})
                except CommandError as error:
                    return self.send(404, str(error).encode("utf-8"), "text/plain; charset=utf-8")
                except Exception as error:  # noqa: BLE001 - show it instead of a dead download
                    return self.send(500, f"{type(error).__name__}: {error}".encode("utf-8"), "text/plain; charset=utf-8")
            if path.startswith("/report-save/"):
                try:
                    filename, page = board.saved_report(path[len("/report-save/"):].strip("/"))
                    disposition = f"attachment; filename=\"report.html\"; filename*=UTF-8''{quote(filename)}"
                    return self.send(200, page.encode("utf-8"), "text/html; charset=utf-8", {"Content-Disposition": disposition})
                except CommandError as error:
                    return self.send(404, str(error).encode("utf-8"), "text/plain; charset=utf-8")
                except Exception as error:  # noqa: BLE001 - show it instead of a dead download
                    return self.send(500, f"{type(error).__name__}: {error}".encode("utf-8"), "text/plain; charset=utf-8")
            if path == "/api/autorun":  # the run card of a task page (1.8 step 9): status and the run ledger paired by call. A read, but the steps of a task are for the paired browser
                if not board.paired(self.token()):
                    return self.send(403, json.dumps({"error": say("serve.pair.needed"), "unpaired": True}).encode("utf-8"), "application/json; charset=utf-8")
                try:
                    found = parse_qs(urlparse(self.path).query).get("task", [""])[0]
                    return self.answer(200, {"ok": True, "card": board.autorun_card(found)})
                except Exception as error:  # noqa: BLE001 - the page keeps what it shows
                    return self.answer(404, {"ok": False, "error": str(error)})
            if path == "/api/super/file":  # 1.9.11: a picture the person attached in the super agent's chat (its card's and New task's small image). The paired browser only: it is the person's file
                if not board.paired(self.token()):
                    return self.send(403, b"", "text/plain")
                try:
                    data, kind = board.super_file(parse_qs(urlparse(self.path).query).get("path", [""])[0])
                    return self.send(200, data, kind, {"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"})
                except CommandError:
                    return self.send(404, b"", "text/plain")
            if path == "/api/subagents":  # the Subagents panel of a task page: the steps with their files, the worker calls with their summaries, the status. A read for the paired browser
                if not board.paired(self.token()):
                    return self.send(403, json.dumps({"error": say("serve.pair.needed"), "unpaired": True}).encode("utf-8"), "application/json; charset=utf-8")
                try:
                    found = parse_qs(urlparse(self.path).query).get("task", [""])[0]
                    return self.answer(200, {"ok": True, **board.subagents_view(found)})
                except Exception as error:  # noqa: BLE001 - the page keeps what it shows
                    return self.answer(404, {"ok": False, "error": str(error)})
            shown = re.fullmatch(r"/tasks/([^/]+)/performance", path)
            if shown:  # the Agent Performance Review page (1.7.41): read only, drawn when asked
                try:
                    return self.send(200, board.perf_page(shown.group(1)).encode("utf-8"), "text/html; charset=utf-8")
                except CommandError as error:
                    return self.send(404, str(error).encode("utf-8"), "text/plain; charset=utf-8")
                except Exception as error:  # noqa: BLE001 - show it instead of a dead page
                    return self.send(500, f"{type(error).__name__}: {error}".encode("utf-8"), "text/plain; charset=utf-8")
            shown = re.fullmatch(r"/tasks/([^/]+)/report\.html", path)
            if shown:  # the report is drawn when asked: the verdicts are the latest and the buttons are there
                try:
                    return self.send(200, board.report_page(shown.group(1)).encode("utf-8"), "text/html; charset=utf-8")
                except CommandError as error:
                    return self.send(404, str(error).encode("utf-8"), "text/plain; charset=utf-8")
                except Exception as error:  # noqa: BLE001 - show it instead of a dead page
                    return self.send(500, f"{type(error).__name__}: {error}".encode("utf-8"), "text/plain; charset=utf-8")
            if path == "/setup":
                board.look_at_page(True)  # (1.8.32) a new copy is opened at the wizard: the launcher's flags turn from this page too
                return self.send(200, taskhtml.setup_page(board.serve_info({}, 0), linked=True).encode("utf-8"), "text/html; charset=utf-8")
            if path in ("/", "/board.html") or path.startswith("/task/"):
                if path in ("/", "/board.html"):
                    board.look_at_page(True)
                try:
                    began, took = time.monotonic(), {}
                    page = board.page() if not path.startswith("/task/") else board.desk_page(path[len("/task/"):].strip("/"), took)
                    built = time.monotonic()
                    sent = self.send(200, page.encode("utf-8"), "text/html; charset=utf-8")
                    if path.startswith("/task/"):
                        took["send"] = time.monotonic() - built
                        log_slow("task.slow", time.monotonic() - began, took, task=path[len("/task/"):].strip("/")[:80])
                    return sent
                except CommandError as error:  # a task the board does not list
                    return self.send(404, str(error).encode("utf-8"), "text/plain; charset=utf-8")
                except Exception as error:  # noqa: BLE001 - show it instead of a dead page
                    return self.send(500, f"{type(error).__name__}: {error}".encode("utf-8"), "text/plain; charset=utf-8")
            if path.startswith("/asset/"):  # the style, the scripts and the texts of a served page (`taskhtml.asset_of`): shipped code and the UI's own words, nothing secret, so no pairing. The same Origin and Sec-Fetch-Site checks as /file/
                origin = self.headers.get("Origin", "")
                if (origin and origin not in allowed_origins) or self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
                    return self.send(403, b"", "text/plain")
                name = path[len("/asset/"):]
                found = taskhtml.asset_of(name)
                if found is None:
                    return self.send(404, b"", "text/plain")
                body, kind = found
                tag = f'"{name.split(".")[0]}"'
                headers = {"ETag": tag, "Cache-Control": "private, max-age=31536000, immutable"}
                if self.headers.get("If-None-Match", "") == tag:
                    return self.send(304, b"", kind, headers)
                return self.send(200, body, kind, headers)
            if path.startswith("/file/"):  # a picture of a task page (evidence a person gave): read only, by the task's name and a path inside its folder
                name, _, relative = path[len("/file/"):].partition("/")
                found = taskdesk.image_file(board.root, name, relative)
                if found is None:
                    return self.send(404, b"", "text/plain")
                return self.send(200, found.read_bytes(), mdtree.IMAGE_TYPES[found.suffix.lower()])
            if path.startswith("/download/"):  # an original of the Files tab, to save: the same files the tab lists
                name, _, relative = path[len("/download/"):].partition("/")
                found = taskdesk.download_file(board.root, name, relative)
                if found is None:
                    return self.send(404, b"", "text/plain")
                disposition = f"attachment; filename=\"download\"; filename*=UTF-8''{quote(found.name)}"
                return self.send(200, found.read_bytes(), "application/octet-stream", {"Content-Disposition": disposition})
            target = (reports / path.lstrip("/")).resolve()
            if not str(target).startswith(str(reports) + os.sep) or target.suffix != ".html" or not target.is_file():
                return self.send(404, b"", "text/plain")
            return self.send(200, target.read_bytes(), "text/html; charset=utf-8")

        def do_POST(self) -> None:  # noqa: N802
            self.handled, self.told, self.refused = False, [], False  # 1.9.x: see `touching`
            board.sync_language()
            origin = self.headers.get("Origin", "")
            if not self.host_ok() or (origin and origin not in allowed_origins) or self.headers.get(HEADER) != "1":
                return self.answer(403, {"error": say("serve.refused.request")})
            limit = MAX_INBOX_BODY if urlparse(self.path).path in ("/api/inbox", "/api/intake") else MAX_FILES_BODY if urlparse(self.path).path in ("/api/send", "/api/steer", "/api/queue", "/api/create", "/api/super/send", "/api/super/ask") else MAX_EDIT_BODY if urlparse(self.path).path == "/api/fileop" else MAX_SEND_BODY if urlparse(self.path).path == "/api/answer" else MAX_BODY
            try:
                size = int(self.headers.get("Content-Length", "0"))
                data = json.loads(self.rfile.read(min(size, limit)).decode("utf-8") or "{}") if 0 <= size <= limit else None
            except (ValueError, UnicodeDecodeError):
                data = None
            if not isinstance(data, dict):
                return self.answer(400, {"error": say("serve.refused.body")})
            path = urlparse(self.path).path
            cid = board.acts.cid_for(path, data)  # 1.9.x: a call the page made with a `cid` (the hub core): answered at once with "accepted", worked out on a thread of its own, its outcome sent as an `acts` event
            if cid and board.paired(self.token()):
                token, embedded = self.token(), self.embedded()

                def work() -> Tuple[int, Dict[str, Any], List[str], bool]:
                    echo = Echo(token, embedded)
                    Handler.route(echo, path, data)
                    return echo.status, echo.body, list(echo.told), bool(echo.handled and not echo.quiet and not echo.refused and path not in boardacts.QUIET_PATHS)

                if board.acts.hold_for(path, data) > 0 and (path == "/api/batch" or str(data.get("action", "")) == "approve-action"):
                    try:
                        board.check_before_hold(path, data)  # 1.9.4 (D7): a wrong code is refused now, before anything is held or drawn as held
                    except CommandError as error:
                        return self.answer(409, {"error": str(error), **({"changed": error.changed} if getattr(error, "changed", None) else {}), **({"wrong": True} if getattr(error, "wrong", False) else {})})
                held = board.hold(token, path, data, cid)  # 1.9.2 (N5): a decision the page asked to hold is kept for its hold time and worked out at its due time, with this `cid`
                if held is not None:
                    return self.answer(200, held)
                if board.acts.start(cid, data, work, raw=path in boardacts.RAW_PATHS, path=path):
                    return self.answer(200, {"accepted": True, "cid": cid})
            return self.route(path, data)

        def route(self, path: str, data: Dict[str, Any]) -> None:
            """What the POST of `path` does, once its body is read and the front checks passed (split from `do_POST` in 1.9.x so that a call with a `cid` can be worked out on another thread by `Echo`)."""
            self.quiet = path in READ_ONLY or (path in PREVIEWS and data.get("step") in ("preview", "steps", "check")) or (path in READ_STEPS and data.get(READ_STEPS[path][0]) in READ_STEPS[path][1]) or (path == "/api/skills" and data.get("op") == "view") or (path == "/api/super/power" and data.get("on") is None)  # 1.9.x: no touch of the hub after this request (see `touching`). The Super switch without `on` is a read the page repeats every 0.4 s while Super opens or closes
            if path in ("/api/stream", "/api/state", "/api/part", "/api/look") and not board.paired(self.token()):  # 1.9.x: like /api/board
                return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
            self.handled = True  # 1.9.x: past the front checks, a handler has it; what it may have changed is what the body names
            self.told = [name for name in (board.row_name(item) for item in ([data.get("task")] if isinstance(data.get("task"), str) else []) + [item for item in (data.get("tasks") if isinstance(data.get("tasks"), list) else []) if isinstance(item, str)]) if name]
            if path == "/api/part":  # 1.9.x: one part of a task page (taskparts)
                try:
                    return self.answer(200, board.part(str(data.get("task", "")), str(data.get("part", "")), data.get("have", 0), look=data.get("look") is True, shown=data.get("shown") is True))
                except KeyError:
                    return self.answer(400, {"error": say("serve.refused.body")})
                except taskparts.Gone as error:  # no such task any more: archived or removed while the page was open; any other error is not "gone" (below)
                    return self.answer(404, {"error": str(error), "gone": True})
                except Exception as error:  # noqa: BLE001 - the page keeps what it shows
                    return self.answer(404, {"error": str(error)})
            if path in ("/api/stream", "/api/state", "/api/notice", "/api/look"):  # 1.9.x: reads of the state hub; /api/notice has no pairing (the `harness` command has none) and can only mark a task to look at again; /api/look: whether the page is in front
                return {"/api/stream": boardstream.stream, "/api/state": boardstream.state, "/api/notice": boardstream.notice, "/api/look": boardstream.look}[path](self, board, data)
            if path == "/api/pair":
                if self.embedded():  # checked first: the code is not used up
                    return self.answer(403, {"error": say("serve.pair.embedded")})
                token, reason = board.pair(str(data.get("code", "")))
                if token is None:
                    return self.answer(403, {"error": say(PAIR_REFUSED.get(reason, "serve.pair.wrong")), "reason": reason if reason in PAIR_REFUSED else "wrong"})
                cookie = f"{board.cookie}={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age={boardpairs.SECONDS}"
                return self.answer(200, {"paired": True}, {"Set-Cookie": cookie})
            if path == "/api/reopen":  # a second `harness task board`: this server opens the browser with a new code. The answer never holds the code, so no pairing is needed
                return self.answer(200, {"opened": board.open_page(tab=isinstance(data, dict) and data.get("tab") is True)})
            if path == "/api/status":
                return self.answer(200, {"paired": board.paired(self.token()), "started": board.version, "now": disk_version(board.root), "vscode": board.link.status(), "root": str(board.root), **board.look_at_page(paired=board.paired(self.token()), probe=bool(self.headers.get(PROBE)))})
            if path == "/api/shutdown":  # the stop button of every page (1.8.11): the paired browser only. The answer goes first, then the main loop ends
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                self.answer(200, {"stopping": True})
                board.ask_stop()
                return None
            if path == "/api/ready":  # the Enter screen: what is in place, one line each. A read, as /api/board is: the last answer of `Ready.keep_fresh`; it waits for nothing
                try:
                    return self.answer(200, board.ready.latest(board.paired(self.token()), data.get("live") is True))  # 1.8.13: worked out on a thread of its own, sent at once
                except Exception as error:  # noqa: BLE001 - the page shows that the check itself failed
                    return self.answer(500, {"error": f"{type(error).__name__}: {error}"[:300]})
            if path == "/api/live":  # the Live tab of an open task: the latest items of its chat, from the memory of the link (no file, no call to the host); `rev` makes an unchanged poll tiny
                task_name = str(data.get("task", ""))[:200]
                asked = data.get("before")
                if isinstance(asked, dict):  # the "earlier steps" control: the parts of a turn that fell out of the link's memory, from the task's stream file
                    where = asked.get("i")
                    if isinstance(asked.get("turn"), str) and len(asked["turn"]) <= 200 and isinstance(where, int) and not isinstance(where, bool) and where >= 0:
                        return self.answer(200, {"older": board.with_event_head(task_name, board.link.older(task_name, asked["turn"], where, 1000000 if data.get("all") is True else 60))})  # `all`: a filter or a search needs the whole round (B19, B20)
                    return self.answer(200, {"older": {"items": [], "before": None}})
                asked_sub = data.get("sub")
                if "sub" in data:  # a subagent's whole chat for the side panel: from memory, else the stream file (B4a)
                    if isinstance(asked_sub, dict) and isinstance(asked_sub.get("call"), str) and 0 < len(asked_sub["call"]) <= 200:
                        had = asked_sub.get("have")
                        return self.answer(200, {"sub": board.link.sub(task_name, asked_sub["call"], had if isinstance(had, int) and not isinstance(had, bool) else -1)})
                    return self.answer(200, {"sub": {}})
                if "turn_items" in data:  # (C1) one whole turn as Live items, for the Agent actions tab: memory, else the stream file; the task need not be bound
                    asked_turn = data.get("turn_items")
                    return self.answer(200, {"turn_items": board.link.turn_items(task_name, asked_turn) if isinstance(asked_turn, str) and 0 < len(asked_turn) <= 200 else {"items": [], "turn": ""}})
                asked_find = data.get("find")
                if "find" in data:  # (B20) a search of the whole round: every part, also those not loaded
                    if isinstance(asked_find, dict) and isinstance(asked_find.get("turn"), str) and 0 < len(asked_find["turn"]) <= 200 and isinstance(asked_find.get("q"), str):
                        return self.answer(200, {"find": board.link.find(task_name, asked_find["turn"], asked_find["q"][:200])})
                    return self.answer(200, {"find": {"hits": [], "more": False, "turn": ""}})
                asked_counts = data.get("counts")
                if "counts" in data:  # (B19) the filter's numbers for the steps the page has not loaded
                    if isinstance(asked_counts, dict) and isinstance(asked_counts.get("turn"), str) and 0 < len(asked_counts["turn"]) <= 200 and isinstance(asked_counts.get("before"), int) and not isinstance(asked_counts.get("before"), bool):
                        return self.answer(200, {"counts": board.link.counts(task_name, asked_counts["turn"], asked_counts["before"])})
                    return self.answer(200, {"counts": {}})
                if "receipt" in data:  # the receipt of a turn that ended (B6): calls, files and their lines, time, context, credits
                    asked_turn = data.get("receipt")
                    return self.answer(200, {"receipt": board.link.receipt(task_name, asked_turn) if isinstance(asked_turn, str) and 0 < len(asked_turn) <= 200 else {}})
                asked_call = data.get("call")
                if "call" in data:  # an opened tool call: its whole command, input, output and diff (from memory, else the stream file)
                    if isinstance(asked_call, dict) and all(isinstance(asked_call.get(key), str) and len(asked_call[key]) <= 200 for key in ("turn", "id")):
                        under = asked_call.get("sub")  # the call is in the chat of the subagent that this tool call of the main chat started
                        return self.answer(200, {"call": board.link.call(task_name, asked_call["turn"], asked_call["id"], under if isinstance(under, str) and len(under) <= 200 else "")})
                    return self.answer(200, {"call": {}})
                have = data.get("have")
                return self.answer(200, {"live": board.live_answer(task_name, str(data.get("rev", ""))[:300], have if isinstance(have, int) and not isinstance(have, bool) else -1)})
            if path == "/api/reach":  # the Check button of the outside systems line: the board checks the connections now (the paired browser only)
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                return self.answer(200, {"result": {"started": board.checker.start()}})
            if path in ("/api/propose/start", "/api/propose/dismiss"):  # 1.9.10: the card of a task the agent proposed: Start (the New task flow) or Dismiss: the paired browser, nothing else
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    result = board.propose_start(data) if path.endswith("/start") else board.propose_dismiss(data)
                    print(say("serve.did", action=path[len("/api/"):], task=shown_name(board.root, data.get("task", ""))), flush=True)
                    return self.answer(200, {"result": result})
                except Exception as error:  # noqa: BLE001 - a refusal is shown on the card
                    return self.answer(409, {"error": str(error)})
            if path == "/api/create":  # a chat in VS Code and a task the agent opens: the paired browser, nothing else
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    result = board.create(data)
                    if str(data.get("step", "act")) == "act":
                        print(say("serve.did", action="create", task=str(result.get("name", ""))), flush=True)
                    return self.answer(200, {"result": result})
                except Exception as error:  # noqa: BLE001 - a refusal is shown in the dialog
                    return self.answer(409, {"error": str(error)})
            if path in ("/api/autorun/on", "/api/autorun/stop"):  # 1.8 step 9: the Start form's preview, or stop from the run card (switching on is `/api/subagents`): the paired browser, nothing else
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    result = board.autorun_on(data) if path.endswith("/on") else board.autorun_stop(data)
                    if path.endswith("/stop"):
                        print(say("serve.did", action=path[len("/api/"):], task=task_ops.name_of(task_ops.resolve(board.root, str(data.get("task", ""))))), flush=True)
                    return self.answer(200, {"ok": True, **result})
                except Exception as error:  # noqa: BLE001 - a refusal is shown on the page, as the terminal shows it
                    return self.answer(409, {"ok": False, "error": str(error)})
            if path == "/api/autorun/answers":  # AUTORUN-API section 6: the answers to the questions a run in autorun waits for: the paired browser, nothing else; the answer is `{result: <run card>}`
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    result = board.autorun_answers(data)
                    print(say("serve.did", action="autorun/answers", task=shown_name(board.root, data.get("task", ""))), flush=True)
                    return self.answer(200, {"result": result})
                except Exception as error:  # noqa: BLE001 - a refusal is shown on the page
                    return self.answer(409, {"error": str(error)})
            if path in ("/api/send", "/api/steer", "/api/queue", "/api/unqueue", "/api/stop", "/api/resume", "/api/compact", "/api/draft", "/api/setting", "/api/think", "/api/chatconfig", "/api/undo", "/api/rewind", "/api/verdict", "/api/export", "/api/confirm", "/api/answer", "/api/title", "/api/bgstop", "/api/jobwatch", "/api/guardon", "/api/retake", "/api/subagents"):  # talk to the chat, its settings, the Gate verdicts, the Subagents switches: the paired browser, nothing else
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    if path == "/api/send":
                        result = board.send(data) if str(data.get("step", "act")) == "act" else board.preview(data)
                    else:
                        result = getattr(board, path[len("/api/"):])(data)
                    if path not in ("/api/send", "/api/rewind") or str(data.get("step", "act")) == "act":
                        print(say("serve.did", action=path[len("/api/"):], task=shown_name(board.root, data.get("task", ""))), flush=True)
                    return self.answer(200, {"result": result})
                except Fallback as error:  # not sent: the reason, and the text to copy
                    return self.answer(409, {"error": str(error), "fallback": error.text})
                except Exception as error:  # noqa: BLE001 - a refusal is shown on the page
                    return self.answer(409, {"error": str(error)})
            if path == "/api/run":  # the Run button of a code block: the person's own run, the gate does not see it. The paired browser only: an agent can reach this address, but it has no cookie
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    result = board.run(data)
                    if str(data.get("op", "")) in ("start", "stop"):
                        print(say("serve.did", action="run " + str(data.get("op")), task=str(data.get("task", "-"))), flush=True)
                    return self.answer(200, {"result": result})
                except Exception as error:  # noqa: BLE001 - a refusal is shown on the page
                    return self.answer(409, {"error": str(error)})
            if path == "/api/rounds":  # the earlier rounds of the chat: what the person typed and what the agent wrote, so the paired browser only
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    row = taskdesk.row_of(board.root, task_ops.name_of(str(data.get("task", ""))))  # Live knows a task by its folder
                    if row is None:
                        raise CommandError(say("desk.unknown", name=str(data.get("task", ""))))
                    if str(data.get("op", "")) == "list":
                        listed = chatrounds.listing(board.root, row["task"])
                        state_now = task_ops.read(board.root, row["task"])  # each round: may the task go back to before it (1.6.109)
                        found = rewind.marks(board.root, row["task"], state_now, {str(item["n"]): rewind.seconds(item["at"]) for item in listed if not item.get("compact")}, str(state_now.get("session_id") or ""))
                        found.update({str(item["n"]): {"seq": None, "why": "compact"} for item in listed if item.get("compact")})  # no restore point is taken for /compact: no hook runs (1.6.113)
                        return self.answer(200, {"result": {"rounds": [dict(item, rewind=found.get(str(item["n"]))) for item in listed]}})
                    found = chatrounds.one(board.root, row["task"], data.get("n"))
                    whole = chatrounds.stream_round(board.root, row["task"], found) if found else None  # the whole round as Live items, when the board's own stream holds its turn; `turn` lets a call of it be opened
                    if found and whole is not None:
                        found = dict(found, items=whole["items"], turn=whole["turn"])
                    return self.answer(200, {"result": found}) if found else self.answer(404, {"error": say("serve.refused.request")})
                except Exception as error:  # noqa: BLE001 - a refusal is shown on the page
                    return self.answer(409, {"error": str(error)})
            if path == "/api/connections":  # Settings, Connections (1.7.10): the paired browser only; it writes the person's identities to .harness/.env
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    result = board.servers(data)
                    if str(data.get("step", "")) in ("save", "edit", "delete", "undo", "forget", "forget-signin", "forget-tool", "open"):
                        print(say("serve.did", action="servers " + str(data.get("step")), task=str(data.get("alias") or "-")), flush=True)  # never a value
                    return self.answer(200, {"result": result})
                except Exception as error:  # noqa: BLE001 - a refusal is shown on the page
                    return self.answer(409, {"error": str(error)})
            if path == "/api/machine":  # Settings, Programs and Network (1.7.11): the paired browser only; it writes .harness/.env and .harness/certs/
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    result = board.machine(data)
                    if str(data.get("step", "")) not in ("state", "toolpacks", "way"):  # a read leaves no line; an update or a removal does
                        print(say("serve.did", action="machine " + str(data.get("step")), task="-"), flush=True)
                    return self.answer(200, {"result": result})
                except Exception as error:  # noqa: BLE001 - a refusal is shown on the page
                    return self.answer(409, {"error": str(error)})
            if path == "/api/setup":  # Settings and the wizard: the paired browser only; it writes the person's own override files
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    result = board.setup(data)
                    return self.answer(200, {"result": result})
                except ValueError as error:  # a field not right: told on the page, nothing written
                    return self.answer(409, {"error": str(error)})
                except Exception as error:  # noqa: BLE001 - a refusal is shown on the page
                    return self.answer(409, {"error": str(error)})
            if path == "/api/storage":  # 1.9.8: Settings › This computer › Storage: `{do: read}` the switch, the days and the last clean; `{do: save, on, days}` keeps them
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    if str(data.get("do") or "read") == "save":
                        found = runtimeclean.save(board.root, data.get("on"), data.get("days"))
                        print(say("serve.did", action="storage " + ("on " + str(found["days"]) if found["on"] else "off"), task="-"), flush=True)
                    else:
                        found = runtimeclean.settings(board.root)
                    room = runtimeclean.cli_size(board.root)  # 1.10: the room the CLI way's chats take, only where that way was used
                    return self.answer(200, {"result": {**found, "cli_bytes": room} if room else found})
                except ValueError:
                    return self.answer(409, {"error": say("settings.storage.days.bad", most=runtimeclean.MAX_DAYS)})
            if path == "/api/skill":  # one click starts a chat with a skill: the paired browser only, and the page has shown the whole message
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    result = board.skill(data)
                    if str(data.get("step", "")) == "act":
                        print(say("serve.did", action="skill " + str(data.get("skill")), task="-"), flush=True)
                    elif str(data.get("step", "")) == "help" and data.get("op") == "ask":
                        print(say("serve.did", action="skill " + helpchat.SKILL, task="-"), flush=True)
                    return self.answer(200, {"result": result})
                except Exception as error:  # noqa: BLE001 - a refusal is shown in the dialog
                    return self.answer(409, {"error": str(error)})
            if path == "/api/skills":  # 2.0: the Skills tab of the knowledge base window: view, pin, take in, keep one sentence (`skillsend.board_op`); the paired browser only. The pins reach other pages by the topic `skillpins`
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    result = skillsend.board_op(board.root, board.pins, data)
                    if data.get("op") in ("pin", "start", "keep"):
                        print(say("serve.did", action="skills " + str(data.get("op")), task="-"), flush=True)
                    return self.answer(200, {"result": result})
                except (CommandError, ValueError) as error:
                    return self.answer(409, {"error": str(error)})
            if path == "/api/kb":  # the knowledge base window: reads only, but what a team knows is not for any page on this computer, so the paired browser only
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    op = str(data.get("op", ""))
                    if op == "forget":  # every kept view is old: a rebuilt map, or Refresh (1.7.38)
                        board.kb_view.forget()
                        return self.answer(200, {"result": {"ok": True}})
                    if op == "has":  # is a knowledge base in place: a few file looks, no view is started (Look up asks before it shows its box)
                        return self.answer(200, {"result": {"has_kb": board.kb_view.has_kb()}})
                    return self.answer(200, {"result": board.kb_view.near(data.get("query")) if op == "near" else board.kb_view.get(op, bool(data.get("fresh")))})
                except (KeyError, ValueError) as error:
                    return self.answer(409, {"error": str(error)})
            if path == "/api/term":  # the Terminal window: a person's own `harness` commands, the paired browser only
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    return self.answer(200, {"result": board.terminal.act(data)})
                except CommandError as error:
                    return self.answer(409, {"error": str(error)})
            if path == "/api/gh":  # 1.8.x: "Copilot signed in (gh)" on the Enter screen: {do: login | cancel | folder | logout, path?}. It starts gh's web sign-in or names gh's folder: the paired browser only
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    return self.answer(200, {"result": board.gh(data)})
                except ValueError as error:  # a folder without gh in it: said on the page
                    return self.answer(409, {"error": str(error)})
            if path == "/api/copilot-account":  # (1.8.38) Settings > Copilot and the account menu: credits, seat, switches, models. The paired browser only: it is about the person
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                return self.answer(200, board.copilot_account(data.get("fresh") is True))
            if path == "/api/host":  # O1: restart the board's own agent host (the Enter button `restart-host`): the paired browser only
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    return self.answer(200, {"result": board.host(data)})
                except ValueError as error:
                    return self.answer(409, {"error": str(error)})
            if path == "/api/doctor-again":  # (1.7.45) Check again on the doctor line: run doctor now, not when its wait is over. The paired browser only: it starts a program
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                return self.answer(200, {"started": board.ready.doctor_again()})
            if path == "/api/integrity":  # (1.7.39) accept the guardrail files as they are now, after the page listed them: the paired browser only. The agent has no cookie, and in a terminal it is refused (`doctor --accept`)
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    import integrity

                    if data.get("step") == "accept":
                        done = integrity.accept(board.root)
                        board.ready.drop_doctor()  # what doctor said was about the files as they were
                        print(say("serve.did", action="integrity-accept", task="-"), flush=True)
                        return self.answer(200, {"result": done})
                    listed = integrity.read(board.root)
                    return self.answer(200, {"result": {"changed": integrity.changes(board.root), "was": str((listed or {}).get("harness") or ""), "now": integrity._registry_version(board.root)}})  # noqa: SLF001
                except Exception as error:  # noqa: BLE001 - a refusal is shown on the page
                    return self.answer(409, {"error": str(error)})
            if path == "/api/hook-ack":  # (1.8.x, F13) the person has seen the hooks Copilot stopped waiting for: write down the events the page showed (their identities). The paired browser only; in a terminal it is `doctor --accept-hooks`, and the gate refuses an agent's call of it
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    import doctor

                    events = data.get("events")
                    if not isinstance(events, list) or not events or len(events) > 200 or not all(isinstance(item, str) and 0 < len(item) <= 300 for item in events):  # never "whatever is there"
                        return self.answer(400, {"error": say("serve.hookack.events")})
                    done = doctor.acknowledge_hooks(board.root, events, via="board")
                    if not done["until"]:
                        return self.answer(409, {"error": say("doctor.hook.accept_none")})
                    board.ready.drop_doctor()  # what doctor said was about the record as it was
                    print(say("serve.did", action="hook-ack", task="-"), flush=True)
                    return self.answer(200, {"result": {"until": done["until"], "n": done["n"]}})
                except Exception as error:  # noqa: BLE001 - a refusal is shown on the page
                    return self.answer(409, {"error": str(error)})
            if path == "/api/reboard":  # Restart board: the paired browser only. 1.8.23: its own path; under /api/restart, the VS Code restart above answered and the board never restarted
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                return self.answer(200, {"result": board.restart()})
            if path == "/api/update":  # 1.9.20 (self-update): start the upgrade to the offered release, or clear a failed/done stage: the paired browser only
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                if data.get("op") == "start":
                    status, body = board.update_start()
                    return self.answer(status, body)
                if data.get("op") == "dismiss":
                    return self.answer(200, {"result": board.update_dismiss()})
                return self.answer(400, {"error": say("serve.refused.body")})
            if path == "/api/company":  # the company content against its copies (every 2 minutes), and the Sync button: the paired browser only
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    if data.get("op") == "packcheck":  # before the folder is asked for (1.7.38)
                        return self.answer(200, {"result": company.pack_check(board.root)})
                    if data.get("op") == "commit":  # what is changed in the knowledge base, committed by the person's click
                        return self.answer(200, {"result": company.commit_changes(board.root)})
                    if data.get("op") == "pack":
                        return self.answer(200, {"result": company.pack(board.root, str(data.get("out", "")))})
                    if data.get("op") == "prefix":  # the word of the company content goes in the person's file, then the sync it was stopping
                        folder = targets.company_folder(board.root)
                        board.keep_override("skill_prefix", company.wanted_prefix(folder) if folder else "")
                    if data.get("op") in ("sync", "prefix"):
                        done = company.sync(board.root, remove=True)
                        if done.get("failed"):  # a company pack has the name of a factory pack: nothing was changed (1.7.38)
                            return self.answer(409, {"error": done["error"], "clashes": done.get("clashes") or []})
                        board.ready.drop_doctor()  # the notes of doctor were about the copies as they were
                        board.ready.drop_optional()  # and so was the yellow note of the Enter screen: it is read again on the next poll (F3 FB1-b)
                    return self.answer(200, {"result": company.diff(board.root)})
                except company.DirtyError as error:
                    return self.answer(409, {"error": str(error), "dirty": error.path, "files": error.lines[:12], "more": max(0, len(error.lines) - 12)})
                except company.BadSkills as error:
                    return self.answer(409, {"error": str(error), "skills": error.skills})
                except (company.CompanyError, OSError) as error:
                    return self.answer(409, {"error": str(error)})
            if path == "/api/language":  # the language of the harness (settings panel): the paired browser only; it writes the person's own `user.override.json`
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    result = board.set_language(data)
                    print(say("serve.did", action="language " + str(result.get("language") or result.get("copilot_way") or ""), task="-"), flush=True)  # 1.10: the same address changes the way, and that answer names no language
                    return self.answer(200, {"result": result})
                except Exception as error:  # noqa: BLE001 - a refusal is shown in the settings panel
                    return self.answer(409, {"error": str(error)})
            if path == "/api/meter":  # 1.9.x: the meter of this process (requests, loops, file checks), read only like /api/ready; no task name or body is in it
                extra: Dict[str, Any] = {}
                if board.hub is not None:  # next to `result`, not inside it
                    try:
                        extra["hub"] = board.hub_meter()
                    except Exception:  # noqa: BLE001 - a note about the hub must not break the meter
                        pass
                return self.answer(200, {"result": meter.snapshot(), **extra})
            if path in ("/api/events", "/api/events/act", "/api/events/switch"):  # the event inbox: the list (a read), a person's Start or Dismiss ({id, op}), the switch ({on}) and its hours ({from, to}), with {source} those of one source. The paired browser only
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    if path == "/api/events/act":
                        return self.answer(200, eventpage.refusal(board.eventbox.act(str(data.get("id") or ""), str(data.get("op") or ""))))
                    source = data.get("source", "")  # "": the shared switch and hours; else those of that source
                    if path == "/api/events/switch" and not isinstance(source, str):
                        return self.answer(200, {"ok": False, "why": "outside"})
                    if path == "/api/events/switch" and "on" not in data and "from" in data:
                        return self.answer(200, eventpage.refusal(board.eventbox.set_hours(data["from"], data.get("to"), source)))
                    if path == "/api/events/switch":
                        return self.answer(200, eventpage.refusal(board.eventbox.switch(data["on"], source)) if isinstance(data.get("on"), bool) else {"ok": False, "why": "outside"})
                    return self.answer(200, {"ok": True, **eventpage.full(board.eventbox)})
                except Exception as error:  # noqa: BLE001 - the page keeps what it shows
                    return self.answer(500, {"error": str(error)})
            if path in ("/api/flows", "/api/flows/act"):  # the flows of the company: the list (a read), and what the person allows, stops or runs ({name, op}, and {op: time, at} for when)
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    if path == "/api/flows/act":
                        return self.answer(200, flowpage.refusal(board.flowbox.set_time(str(data.get("name") or ""), data.get("at")) if data.get("op") == "time" else board.flowbox.act(str(data.get("name") or ""), str(data.get("op") or ""))))
                    return self.answer(200, flowpage.full(board.flowbox))
                except Exception as error:  # noqa: BLE001 - the page keeps what it shows
                    return self.answer(500, {"error": str(error)})
            if path == "/api/super/ask":  # the super agent chat (1.8.1): the person's words, or a request for the summary; {ok: true} or {ok: false, why: asleep | limit | busy | empty | long | timeout | error}. It spends Credits and sends to a chat: the paired browser only
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    return self.answer(200, board.brain.summary() if data.get("kind") == "summary" else board.brain.report(data.get("tasks") if isinstance(data.get("tasks"), list) and len(data["tasks"]) <= 8 and all(isinstance(one, str) for one in data["tasks"]) else None) if data.get("kind") == "report" else board.brain.ask(data.get("text"), self.token(), data.get("picked"), data.get("redo"), data.get("lang"), data.get("files"), data.get("about")))
                except Exception as error:  # noqa: BLE001 - the page shows the refusal
                    return self.answer(500, {"error": str(error)})
            if path == "/api/super/learned":  # 2026-11-30: what the super agent has learned (its house rules, facts and skills): {op: list} reads; {op: undo | redo, change: "H<n>"} takes back or repeats one change it made to its home; {op: restore, item, version} puts an old version back; {op: delete, item} takes one item away; {op: restore-written, file} puts a file of the home back to what the board last wrote after an outside edit; {op: keep, item} pushes the review date of a rule or fact 90 days on; {op: unname, ref} removes a name noted; {op: trust-names} takes the names file as it is; {op: routine, name, task} uses a routine the agent learned (a card in trial, the steps at once when it is on) and {op: routine-go, name, task, card} presses the card. No model is called. {ok: true, ...} or {ok: false, why, reason}. It changes files of the home: the paired browser only, as /api/super/history/act is
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    result = superlearn.use(board, data, self.token()) if data.get("op") == "routine" else superlearn.go(board, data, self.token()) if data.get("op") == "routine-go" else supercontext.learned(board.root, data)  # `routine`, `routine-go`: delivery 3, a routine the agent learned (trial card, or the steps at once)
                    if result.get("ok") and data.get("op") != "list":
                        print(say("serve.did", action=f"super learned {data.get('op')}", task=str(result.get("change") or data.get("item") or "-")), flush=True)
                    return self.answer(200, result)
                except Exception as error:  # noqa: BLE001 - the page shows the refusal
                    return self.answer(500, {"error": str(error)})
            if path == "/api/super/loops":  # step 22: the person stops waiting for one follow-up of the tray ({op: drop, id: "L<n>"}). {ok: true} or {ok: false, why: gone | op}. It changes the follow-up book and the journal only, no task: the paired browser only
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    result = board.loops.drop(data.get("id")) if data.get("op") == "drop" else {"ok": False, "why": "op"}
                    if result.get("ok"):
                        board.brain.nudge()
                        print(say("serve.did", action="super loop drop", task=str(data.get("id"))), flush=True)
                    return self.answer(200, result)
                except Exception as error:  # noqa: BLE001 - the page shows the refusal
                    return self.answer(500, {"error": str(error)})
            if path == "/api/super/clean":  # 1.9.27: the person cleans up the chat: every handled note leaves the Super view ({}). {ok: true, n}. It changes the journal only, no task: the paired browser only
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    side = board.side
                    count = side.notes.clean(side.view or {}) if side is not None and side.notes is not None else 0
                    if count:
                        board.brain.nudge()  # the streams send the shorter list at once
                        print(say("serve.did", action="super clean", task=str(count)), flush=True)
                    return self.answer(200, {"ok": True, "n": count})
                except Exception as error:  # noqa: BLE001 - the page shows the refusal
                    return self.answer(500, {"error": str(error)})
            if path == "/api/super/stop":  # the person stops the answer the super agent is writing, or ({withdraw: true}) takes their newest words back while they have no answer: {ok: true, text?} or {ok: false, why: gone | asleep | timeout | error}. The paired browser only, as /api/super/ask is
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    return self.answer(200, board.brain.halt(data.get("withdraw") is True))
                except Exception as error:  # noqa: BLE001 - the page shows the refusal
                    return self.answer(500, {"error": str(error)})
            if path == "/api/super/unqueue":  # words typed while the super agent answered and not sent yet ({id}): take one back. {ok: true} or {ok: false, why: gone}. The paired browser only, as /api/super/ask is
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    return self.answer(200, board.brain.unqueue(data.get("id")))
                except Exception as error:  # noqa: BLE001 - the page shows the refusal
                    return self.answer(500, {"error": str(error)})
            if path in ("/api/cancel", "/api/extend", "/api/held"):  # 1.9.2 (N5): the person's held decisions: take one back ({cid}), move its due time while the pointer rests on its card ({cid, seconds?}), list what is held and what the last start expired. The paired browser only
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    result = board.hold_cancel(data) if path == "/api/cancel" else board.hold_extend(data) if path == "/api/extend" else board.hold_held()
                    if path == "/api/cancel" and result.get("ok") and not result.get("again"):
                        print(say("serve.did", action="cancel", task=str(data.get("cid"))), flush=True)
                    return self.answer(200, result)
                except Exception as error:  # noqa: BLE001 - the page shows the refusal
                    return self.answer(500, {"error": str(error)})
            if path == "/api/super/undo":  # 1.9: take back or repeat what the super agent pressed ({cid, op: undo | redo}): cancels a held press, presses the reverse of a done one, or presses it again. {ok: true, state: undone | done | held, due?} or {ok: false, why}. The paired browser only, as /api/super/history/act is
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    result = board.super_run.undo(self.token(), data.get("cid"), data.get("op"))
                    board.brain.nudge()
                    if result.get("ok"):
                        print(say("serve.did", action=f"super {data.get('op')}", task=str(data.get("cid"))), flush=True)
                    return self.answer(200, result)
                except Exception as error:  # noqa: BLE001 - the page shows the refusal
                    return self.answer(500, {"error": str(error)})
            if path == "/api/super/recharge":  # 1.8.25: more Credits for the super agent, today only ({amount: 25 | 50}; 200 a day at most). {ok: true, extra, base, limit} or {ok: false, why: amount | cap}. It lifts a spend limit: the paired browser only (an agent has no cookie, and the gate refuses its request to the port)
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    result = board.brain.recharge(data.get("amount"))
                    if not result.get("ok"):
                        result["reason"] = say("super.recharge.why.cap") if result.get("why") == "cap" else say("super.recharge.why.amount")  # the words the page shows for the refusal
                    else:
                        print(say("serve.did", action="super recharge " + str(data.get("amount")) + " at " + utc_now(), task="-"), flush=True)
                    return self.answer(200, result)
                except Exception as error:  # noqa: BLE001 - the page shows the refusal
                    return self.answer(500, {"error": str(error)})
            if path == "/api/super/send":  # 1.8.4: a direct message to one task's chat ({task, text, model?, thinking?, context?, new_chat?, busy?: queue | steer, lang?, files?}); not through the super agent. {ok: true, how: sent | queued | steered | said | new-chat, task, chat} or {ok: false, why}: see `superdirect`. The paired browser only
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    result = superdirect.send(board, data)
                    if result.get("ok"):
                        board.took_over(str(result.get("task", "")))
                        print(say("serve.did", action="super send " + str(result.get("how")), task=str(result.get("task", ""))), flush=True)
                    return self.answer(200, result)
                except Exception as error:  # noqa: BLE001 - the page shows the refusal
                    return self.answer(500, {"error": str(error)})
            if path == "/api/super/preview":  # 1.8.2: a short look at a task's plan or changes ({task, kind: plan | changes}); 1.8.4: `req`, `deliver`, `call` ({task, kind: call, code}: the held call as the task page shows it). {ok: true, lines | files | sections | summary | call, more} or {ok: false, why: unknown | kind | missing | error}. A read, but of task files: the paired browser only
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                return self.answer(200, superpreview.preview(board.root, data))
            if path == "/api/super/settings":  # the switches of the super agent's home ({set?: {name: bool}}): without `set` a read, `{ok: true, settings}`; with it a change, `{ok: true, settings}` or `{ok: false, why}` (outside | the home's refusal). The paired browser only, the read too: it is a file of the person's home, like /api/super/day
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                changes = data.get("set")
                if changes is not None:
                    if not isinstance(changes, dict) or not all(name in superhome.SWITCHES and isinstance(value, bool) for name, value in changes.items()):
                        return self.answer(200, {"ok": False, "why": "outside"})
                    for name, value in changes.items():
                        done = superhome.set_setting(board.root, name, value)
                        if not done.ok:
                            return self.answer(200, {"ok": False, "why": done.why})
                try:
                    return self.answer(200, {"ok": True, "settings": superhome.settings(board.root)})
                except Exception as error:  # noqa: BLE001 - the page keeps what it shows
                    return self.answer(500, {"error": str(error)})
            if path == "/api/super/power":  # 1.10: Super is closed until the person opens it ({on?: bool}): without `on` a read; `on: true` opens it (its two chats are bound, the standby made), `on: false` closes it (both are let go). `{ok: true, power: {state, steps, percent, why, model}}`. It starts and ends sessions of the agent: the paired browser only, the read too
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                wanted = data.get("on")
                if wanted is not None and not isinstance(wanted, bool):
                    return self.answer(200, {"ok": False, "why": "outside"})
                try:
                    power = board.brain.power
                    return self.answer(200, {"ok": True, "power": power.open() if wanted is True else power.close() if wanted is False else power.view()})
                except Exception as error:  # noqa: BLE001 - the page keeps what it shows
                    return self.answer(500, {"error": str(error)})
            if path == "/api/super/talk":  # the conversation of today, the state, the spend and the limit: a read
                try:
                    return self.answer(200, board.brain.talk())
                except Exception as error:  # noqa: BLE001 - the page keeps what it shows
                    return self.answer(500, {"error": str(error)})
            if path == "/api/super/history":  # the earlier days of the super agent chat: the list, or one day ({day}); a read, as /api/super/talk is
                try:
                    return self.answer(200, board.brain.history_day(data.get("day")) if data.get("day") else board.brain.history())
                except Exception as error:  # noqa: BLE001 - the panel says it could not read
                    return self.answer(500, {"error": str(error)})
            if path == "/api/super/history/act":  # archive, restore or delete an earlier day: it changes files, so the paired browser only
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    result = board.brain.history_act(data.get("day"), data.get("action"))
                    if result.get("ok"):
                        print(say("serve.did", action=f"super history {data.get('action')}", task=str(data.get("day"))), flush=True)
                    return self.answer(200, result)
                except Exception as error:  # noqa: BLE001 - the panel shows the refusal
                    return self.answer(500, {"error": str(error)})
            if path == "/api/super/seen":  # step 21: the Super page is in front ({ack?: the id of the block "while you were away" the person read}); the page says so once a minute. {ok: true, away: <block> | null}. It keeps a time and changes no task: the paired browser only
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    return self.answer(200, board.away.seen(data.get("ack")))
                except Exception as error:  # noqa: BLE001 - the page tries again in a minute
                    return self.answer(500, {"error": str(error)})
            if path == "/api/super/day":  # step 21: one day of the super agent, from its journal ({day?: yyyy-mm-dd, lang?: en | zh}): {ok: true, day, days, counts, rows, more, diary} or {ok: false, why: day | read}. It reads what the board did and what the person pressed: the paired browser only
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    return self.answer(200, superday.day(board.root, data.get("day"), data.get("lang") if isinstance(data.get("lang"), str) else None))
                except Exception as error:  # noqa: BLE001 - the page shows it could not read
                    return self.answer(500, {"error": str(error)})
            if path == "/api/numbers":  # 1.9.2 (U6): the board in numbers over a period ({period: today | week | month}): {ok: true, credits, agent_s, waited_s, tasks, delivered, split, top, ...} or {ok: false, why: period}. It reads the records and events files of the tasks touched in the period, closed ones too: asked by the window only. The paired browser only
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    return self.answer(200, boardnumbers.window(board.root, data.get("period"), board.brain))
                except Exception as error:  # noqa: BLE001 - the window says it could not read
                    return self.answer(500, {"error": str(error)})
            if path == "/api/super/pulse":  # 1.8.47: a mark of the bound chats from memory, asked often; the page runs its full /api/super poll when the mark changes
                try:
                    return self.answer(200, {"pulse": board.link.pulse(), "power": board.brain.power.state})  # 1.10: `power`: off | opening | on | closing, for the Super button
                except Exception as error:  # noqa: BLE001 - the page keeps its 5 s poll
                    return self.answer(500, {"error": str(error)})
            if path == "/api/super":  # the super agent view (1.8.1): what waits for the person across the open tasks, from the same rows as /api/board; a read, with the same checks
                try:
                    view = boardtopics.super_view(board)  # 1.9.x: the same work, shared with the stream's `super` topic
                    return self.answer(200, view)
                except Exception as error:  # noqa: BLE001 - the page keeps what it shows
                    return self.answer(500, {"error": str(error)})
            if path == "/api/making":  # 1.8.7: the × of a "being created" placeholder VS Code refused; one that still waits cannot be taken away
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                if str(data.get("op") or "") != "dismiss":
                    return self.answer(409, {"error": say("serve.refused.request")})
                return self.answer(200, {"result": {"dismissed": board.link.dismiss_making(str(data.get("name") or ""))}})
            if path == "/api/board":
                try:
                    return self.answer(200, board.rows())
                except Exception as error:  # noqa: BLE001 - the page keeps what it shows
                    return self.answer(500, {"error": str(error)})
            if path == "/api/close":
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    if data.get("step") == "steps":  # the steps of TODO.md the close dialog lists
                        return self.answer(200, {"result": {"left": [text[:200] for text in task_ops.todo_left(board.root, task_ops.resolve(board.root, str(data.get("task", ""))))[:30]]}})
                    if data.get("step") == "preview":  # the calls of the task that still wait for the person: the page lists them and asks before it closes the task (1.7.38, C13 M2)
                        return self.answer(200, {"result": {"held": accept.held(board.root, str(data.get("task", "")))}})
                    return self.answer(200, {"result": board.close(str(data.get("task", "")), str(data.get("reason", "")), data.get("void") is True, data.get("voids"))})
                except Exception as error:  # noqa: BLE001 - a refusal is shown on the page, as the terminal shows it
                    return self.answer(409, {"error": str(error)})
            if path == "/api/void":  # void the calls that belong to no open task (1.7.38, C13 FR 25): the paired browser only, like every decision on a held call
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    result = board.void_elsewhere(data)
                    print(say("serve.did", action="void-held", task="-"), flush=True)
                    return self.answer(200, {"result": result})
                except Exception as error:  # noqa: BLE001 - a refusal is shown on the page
                    return self.answer(409, {"error": str(error)})
            if path == "/api/report/save":  # 1.9: the super agent's `save report`: writes the report page to the task's reports folder; the paired browser only
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    return self.answer(200, {"result": board.keep_report(data)})
                except Exception as error:  # noqa: BLE001 - a refusal is shown, as the terminal shows it
                    return self.answer(409, {"error": str(error)})
            if path == "/api/archive":
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    return self.answer(200, {"result": board.archive(data)})
                except Exception as error:  # noqa: BLE001 - a refusal is shown on the page, as the terminal shows it
                    return self.answer(409, {"error": str(error)})
            if path == "/api/desk":
                try:
                    return self.answer(200, {"desk": board.desk(str(data.get("task", "")), data.get("trace") is True)})
                except CommandError as error:  # no such task any more: archived or removed while the page was open
                    return self.answer(404, {"error": str(error), "gone": True})
                except Exception as error:  # noqa: BLE001 - the page keeps what it shows
                    return self.answer(404, {"error": str(error)})
            if path == "/api/inbox":  # the person gives the task the results of a run: written to INBOX/, so the browser must be paired
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    row = taskdesk.row_of(board.root, str(data.get("task", "")))
                    if row is None:
                        raise CommandError(say("desk.unknown", name=str(data.get("task", ""))))
                    images = data.get("images")
                    result = taskinbox.save(board.root, row["task"], str(data.get("env", "")), str(data.get("text", "")), str(data.get("ran", "")), images if isinstance(images, list) else [])
                    print(say("serve.did", action="inbox", task=row["name"]), flush=True)
                    return self.answer(200, {"result": result})
                except Exception as error:  # noqa: BLE001 - a refusal is shown on the page
                    return self.answer(409, {"error": str(error)})
            if path == "/api/intake":  # the person puts the documents of a requirement in REQ/ on the page, trims them and undoes: it writes files, so the browser must be paired
                action = str(data.get("action", ""))
                if action != "read" and not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    row = taskdesk.row_of(board.root, str(data.get("task", "")))
                    if row is None:
                        raise CommandError(say("desk.unknown", name=str(data.get("task", ""))))
                    result = board.intake(action, row["task"], data)
                    if action != "read":
                        print(say("serve.did", action="intake " + action, task=row["name"]), flush=True)
                    return self.answer(200, {"result": result})
                except Exception as error:  # noqa: BLE001 - a refusal is shown on the page
                    return self.answer(409, {"error": str(error)})
            if path == "/api/folder":  # the Files tab opens a folder of the task in Finder or File Explorer; it changes nothing; the paired browser only
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    row = taskdesk.row_of(board.root, str(data.get("task", "")))
                    if row is None:
                        raise CommandError(say("openfolder.refused.task"))
                    return self.answer(200, {"result": openfolder.show(board.root, row["task"], str(data.get("path", "")))})
                except Exception as error:  # noqa: BLE001 - a refusal is shown on the page
                    return self.answer(409, {"error": str(error), **({"folder": error.folder} if isinstance(error, openfolder.NotOpened) else {})})
            if path == "/api/fileop":  # the Files tab changes a file of the task (1.6.100): edit, add, rename, delete; the paired browser only
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    row = taskdesk.row_of(board.root, str(data.get("task", "")))
                    if row is None:
                        raise CommandError(say("desk.unknown", name=str(data.get("task", ""))))
                    result = taskfileedit.act(board.root, row["task"], data)
                    if str(data.get("op", "")) != "raw":
                        print(say("serve.did", action="file " + str(data.get("op", "")), task=row["name"]), flush=True)
                    return self.answer(200, {"result": result})
                except Exception as error:  # noqa: BLE001 - a refusal is shown on the page
                    return self.answer(409, {"error": str(error)})
            if path == "/api/callrecord":  # the command and the output of one call to an outside system, when the person opens its row (Runs, Scripts). What a server answered is for the paired browser only, as the rounds of the chat are
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                found = None
                try:
                    row = taskdesk.row_of(board.root, str(data.get("task", "")))
                    found = callrecord.detail(board.root, row["task"], str(data.get("id", ""))[:40]) if row else None
                except Exception:  # noqa: BLE001 - the page keeps what it shows
                    found = None
                return self.answer(200, {"call": found}) if found else self.answer(404, {"error": say("serve.refused.request")})
            if path == "/api/file":  # one file of the Files tab, when the person opens it
                found = None
                try:
                    row = taskdesk.row_of(board.root, str(data.get("task", "")))
                    found = taskfiles.view(board.root, row["task"], str(data.get("path", ""))) if row else None
                except Exception:  # noqa: BLE001 - the page keeps what it shows
                    found = None
                return self.answer(200, {"file": found}) if found else self.answer(404, {"error": say("serve.refused.request")})
            if path == "/api/batch":  # approve held calls together with one code (1.7.38, F3 AP): the paired browser only, like every approval
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    result = board.batch(data)
                except Exception as error:  # noqa: BLE001 - a refusal is shown on the page, as for one call
                    return self.answer(409, {"error": str(error), **({"changed": error.changed} if getattr(error, "changed", None) else {}), **({"wrong": True} if getattr(error, "wrong", False) else {})})
                if str(data.get("step", "act")) != "preview":
                    print(say("serve.did", action="approve-batch", task="-"), flush=True)
                return self.answer(200, {"result": result})
            if path == "/api/tell":  # 1.8.55: the button of an approved call's card, when the board could not tell the agent: the paired browser only, like every approval
                if not board.paired(self.token()):
                    return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
                try:
                    result = board.tell_again(data)
                except Exception as error:  # noqa: BLE001 - shown on the card
                    return self.answer(409, {"error": str(error)})
                return self.answer(200, {"result": result})
            if path != "/api/act":
                return self.answer(404, {"error": say("serve.refused.request")})
            action, task, step = str(data.get("action", "")), str(data.get("task", "")), str(data.get("step", "act"))
            if action not in FREE and not board.paired(self.token()):
                return self.answer(403, {"error": say("serve.pair.needed"), "unpaired": True})
            try:
                result = board.act(action, task, step, str(data.get("code", "")), data.get("n"), str(data.get("env", "")), str(data.get("runner", "")), str(data.get("reason", "")), str(data.get("note", "")), data.get("seen"), bool(data.get("void")), data.get("voids"), bool(data.get("no_wake")), str(data.get("words") or ""), data.get("think"), data.get("only"), data.get("push"), data.get("pr"))
            except Exception as error:  # noqa: BLE001 - a refusal is shown on the page, as the terminal shows it
                return self.answer(409, {"error": str(error), **({"changed": error.changed} if getattr(error, "changed", None) else {}), **({"wrong": True} if getattr(error, "wrong", False) else {})})
            print(say("serve.did", action=action, task=task_ops.name_of(task) if task else "-"), flush=True)
            return self.answer(200, {"result": result})

    class Echo(Handler):
        """1.9.x: a POST that a real handler read and checked, worked out on a thread of its own (`boardacts`). It has no socket: `answer` keeps the status and the body, and the same `route` as for every
        call does the work, so a call with a `cid` does exactly what the same call without one does. Only the pairing the real handler saw is carried over."""

        def __init__(self, token: str, embedded: bool) -> None:  # noqa: D107 - no request to read: the base class's own set-up is not run
            self.shown = (token, embedded)
            self.status, self.body = 0, {}
            self.handled = self.refused = self.quiet = False
            self.told: List[str] = []

        def token(self) -> str:
            return self.shown[0]

        def embedded(self) -> bool:
            return self.shown[1]

        def answer(self, status: int, data: Dict[str, Any], extra: Optional[Dict[str, str]] = None) -> None:
            if data.get("unpaired") is True:
                self.refused = True
            self.status, self.body = status, data

        def send(self, status: int, body: bytes, kind: str, extra: Optional[Dict[str, str]] = None) -> None:
            self.status, self.body = status, {"error": say("serve.refused.request")}

    def touching(inner: Callable[[Any], None]) -> Callable[[Any], None]:
        """1.9.x: after the board handled a POST that can change a task, the hub is told which task to look at again (what it holds is from the files; a read changes nothing).
        A request the front checks refused reached no handler and changed nothing: no touch; the same for one a handler answered with `unpaired` (`answer` notes it). A handler that ran and then answered an error may have changed something first: it touches.
        The tasks are those the body names (`task`, `tasks`); a body that names none touches with no name (every task)."""
        def run(self: Any) -> None:
            try:
                return inner(self)
            finally:
                if board.hub is not None and getattr(self, "handled", False) and not getattr(self, "quiet", False) and not getattr(self, "refused", False):
                    for name in dict.fromkeys(getattr(self, "told", None) or [""]):
                        board.hub.touch(name)
        return run

    def metered(inner: Callable[[Any], None]) -> Callable[[Any], None]:
        """1.9.x: every request is counted under `http <METHOD> <path>` (the path only, cut at what names a task or a file). Off, it costs one test."""
        def run(self: Any) -> None:
            if not meter.enabled():
                return inner(self)
            try:
                name = meter.request_name(self.command, unquote(urlparse(self.path).path), KNOWN_POST)
            except Exception:  # noqa: BLE001 - the meter never breaks a request
                return inner(self)
            with meter.timed(name):
                return inner(self)
        return run

    Handler.do_GET = metered(Handler.do_GET)  # type: ignore[method-assign]
    Handler.do_POST = metered(touching(Handler.do_POST))  # type: ignore[method-assign]
    board.press_with = (Handler, Echo)  # for `Board.press`
    return Handler


def open_again(port: int) -> bool:
    """A second start: the running board opens the browser with a new code. The code stays in that process: this call only hears that it was done."""
    try:
        with urlopen(Request(f"http://127.0.0.1:{port}/api/reopen", data=b"{}", headers={HEADER: "1", "Content-Type": "application/json"}), timeout=pace.scaled(STATUS_WAIT)) as answer:
            return answer.status == 200 and json.load(answer).get("opened") is True
    except (OSError, ValueError):
        return False


def listening(error: BaseException) -> bool:
    """Did something take the connection and then not answer in time? Only that is a busy board. A refused port, a cut connection (a board that is stopping) and an answer
    that is not HTTP (another program on the port) are not (1.8.15 review)."""
    reason = getattr(error, "reason", error)  # URLError wraps the OSError
    return isinstance(reason, (socket.timeout, TimeoutError))


def serve_pid(root: Path) -> int:
    """The process id `board-serve.json` names, or 0."""
    try:
        value = json.loads(board_serve_file(root).read_text(encoding="utf-8")).get("pid")
    except (OSError, ValueError, AttributeError):
        return 0
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def running_board(root: Path) -> int:
    """The port of the board of this same copy that runs and answers, or 0 (1.7.38: one board for a copy, whatever its port). The file `board-serve.json` names the port; the answer names the folder it serves,
    so another copy that took the port after a crash is not taken for this one. A board of an older release says no folder: the file is trusted then."""
    port = board_serve_port(root)
    if not port:
        return 0
    try:
        with urlopen(Request(f"http://127.0.0.1:{port}/api/status", data=b"{}", headers={HEADER: "1", PROBE: "1", "Content-Type": "application/json"}), timeout=pace.scaled(STATUS_WAIT)) as answer:
            found = json.load(answer) if answer.status == 200 else None
    except (OSError, ValueError) as error:
        # 1.8.15: a port that took the connection and did not answer in time, while the process `board-serve.json` names still runs, is the board of this copy, busy
        # (a slow computer): it is opened again, not started twice. Anything else is no board.
        return port if listening(error) and pid_alive(serve_pid(root)) else 0  # the process the file names must still run: a file left by a crash is not a busy board
    if not isinstance(found, dict):
        return 0
    theirs = str(found.get("root") or "")
    try:
        return port if not theirs or Path(theirs).resolve() == root.resolve() else 0
    except OSError:
        return 0


def running_release(port: int) -> str:
    """1.8.23: the release number the board on this port started with (`started` of /api/status, without its stamp), or "" when it does not say."""
    try:
        with urlopen(Request(f"http://127.0.0.1:{port}/api/status", data=b"{}", headers={HEADER: "1", PROBE: "1", "Content-Type": "application/json"}), timeout=pace.scaled(STATUS_WAIT)) as answer:
            found = json.load(answer) if answer.status == 200 else {}
    except (OSError, ValueError):
        return ""
    return str(found.get("started") or "").split(" ")[0] if isinstance(found, dict) else ""


def page_flags(port: int) -> Dict[str, bool]:
    """`page_seen` (a page of the running board asked /api/status since the launch or the last reopen) and `page_paired` (a paired one did). The launcher of `--background` waits for them (1.8.11). Both False on any failure."""
    try:
        with urlopen(Request(f"http://127.0.0.1:{port}/api/status", data=b"{}", headers={HEADER: "1", PROBE: "1", "Content-Type": "application/json"}), timeout=pace.scaled(STATUS_WAIT)) as answer:
            found = json.load(answer) if answer.status == 200 else {}
    except (OSError, ValueError):
        return {"page_seen": False, "page_paired": False}
    flags: Dict[str, Any] = {"page_seen": isinstance(found, dict) and found.get("page_seen") is True, "page_paired": isinstance(found, dict) and found.get("page_paired") is True}
    if isinstance(found, dict) and isinstance(found.get("window_failed"), int) and not isinstance(found.get("window_failed"), bool):
        flags["window_failed"] = found["window_failed"]  # 1.9.30: the browser of the board's window ended with this error code
    return flags


def stop_file(root: Path) -> Optional[Path]:
    """The file `task board --stop` writes and the main loop looks for (1.8.11): in the folder of the guardrail lists, which the agent cannot write to. None when there is no such folder."""
    import integrity

    home = integrity.home_dir()
    return home / ("stop-" + hashlib.sha256(str(Path(root).resolve()).encode("utf-8")).hexdigest()[:16]) if home else None


def stop_wanted(root: Path, *known: Optional[Path]) -> str:
    """Is the stop file there? Its word (`stop`, or `update` when a start found a newer release in the folder), "" when there is none. It is taken away, so it asks once.
    1.9.x: the main loop gives the path it worked out at the start (`known`, one item, None for no folder): its tick is one look at that file, not `stop_file` again (a `resolve()` and a hash twice a second)."""
    path = known[0] if known else stop_file(root)
    try:
        if path is not None and path.is_file():
            word = path.read_text(encoding="utf-8").strip() or "stop"
            path.unlink()
            return word
    except OSError:
        pass
    return ""


def already_running(root: Path, port: int, out: Any, opener: Callable[[str], Any]) -> Dict[str, Any]:
    """A second start of the board of a copy that has one (any port): say where it is, open it, leave it running."""
    address = f"http://127.0.0.1:{port}/"
    print(say("serve.already", port=port, url=address), file=out, flush=True)
    if not open_again(port):
        opener(address)
    return {"served": address, "stopped": False, "already": True, "port": port}


def sync_on_start(root: Path) -> None:
    """The company's content is in place when the board opens (1.7.38, F3 FB1-a; the skills of the tool packs since 1.7.30): the instructions and the skills of the company and the skills of the packs, as Sync now puts them, but it takes
    nothing back (a skill that left the content is the person's to take back). After an upgrade that unzipped a factory version of a file the company changed, the company's version is back when the board starts. It never stops the start:
    a clash or a broken pack is what `doctor` and the Enter screen say."""
    try:
        company.sync_after(root)
    except Exception:  # noqa: BLE001 - a broken pack or file must not keep the board from starting
        pass
    try:  # 1.7.38 (C13 FR 17a): the first start of the board, or the first after an upgrade, accepts the guardrail files as they are; a change that nobody accepted within this version is not accepted here (doctor says which files)
        import integrity

        integrity.accept_on_start(root)
    except Exception:  # noqa: BLE001
        pass


def tidy_update(root: Path) -> None:
    """1.9.20 (self-update): the `apply` part left by the last process. `done` is cleared (the page showed it, or never will); a stage that a process that ended in the middle cannot have finished (`UPDATE_MIDWAY`)
    is `failed` / `write`; `failed` stays until the person dismisses it. Never raises."""
    try:
        apply = updatestate.read(root)["apply"]
        stage = str(apply.get("stage") or "")
        if stage == "done":
            updatestate.write(root, "apply", {})
        elif stage in UPDATE_MIDWAY:
            updatestate.write(root, "apply", {"stage": "failed", "version": apply.get("version") or "", "from": apply.get("from") or "", "percent": None, "why": "write", "at": utc_now()})
    except Exception:  # noqa: BLE001 - never keeps the board from starting
        pass


def start_update(root: Path) -> None:
    """1.9.20: at the board's start, the state of the last upgrade is tidied and the check for a newer release starts in its own thread (it never waits). `HARNESS_UPDATE_CHECK=off` skips the check (the tests set it: no test asks a network)."""
    tidy_update(root)
    if os.environ.get("HARNESS_UPDATE_CHECK", "").strip().lower() == "off":
        return
    try:
        updatecheck.start(root)
    except Exception:  # noqa: BLE001
        pass


class StopWatch:
    """1.9.3: ends the process when a stop takes too long. `arm` starts a daemon timer once; `cancel` (the end of `serve`) stops it. Before this, a main thread stuck in any call left a board that ignored SIGTERM
    and the stop button, and only SIGKILL ended it. `exit` is what runs when the time is up (a test gives its own)."""

    def __init__(self, seconds: float, exit: Callable[[], Any]) -> None:  # noqa: A002 - the word of the call
        self.seconds = seconds
        self.exit = exit
        self.lock = threading.RLock()  # the SIGTERM handler runs `arm` on the main thread, which may be inside `arm` or `cancel` (the `finally` of `serve`): a plain lock would deadlock
        self.timer: Optional[threading.Timer] = None
        self.armed = False

    def arm(self) -> None:
        with self.lock:
            if self.armed:
                return
            self.armed = True
            self.timer = threading.Timer(self.seconds, self.exit)
            self.timer.daemon = True
            self.timer.start()

    def cancel(self) -> None:
        with self.lock:
            if self.timer is not None:
                self.timer.cancel()
            self.timer = None
            self.armed = False


class Server(http.server.ThreadingHTTPServer):
    # 1.8.11: on Windows SO_REUSEADDR lets a second process take a port that one listens on, so two boards could run and answer in turns. Without it a second bind
    # fails, as on other systems. Not SO_EXCLUSIVEADDRUSE: that one keeps the port for minutes after a stop (connections in TIME_WAIT), and a start right after a stop would fail (review 1)
    allow_reuse_address = not WINDOWS

    def handle_error(self, request: Any, client_address: Any) -> None:
        """A browser that closed its connection is not an error to print (1.7.45); anything else is printed as before."""
        if isinstance(sys.exc_info()[1], GONE):
            return
        super().handle_error(request, client_address)


def stop_on_signal(board: Board) -> Callable[[], None]:
    """1.8.30: SIGTERM (a process manager, `kill <pid>`) and, on Windows, CTRL_BREAK / console close (SIGBREAK) take the path of a stop on purpose: the wait loop in `serve` ends and
    the host is stopped unless a chat works. Only the main thread can set a handler; elsewhere nothing changes. Returns the call that puts the old handlers back. Never raises."""
    names = ["SIGTERM"] + (["SIGBREAK"] if os.name == "nt" else [])
    old: Dict[Any, Any] = {}
    try:
        if threading.current_thread() is not threading.main_thread():
            return lambda: None
        for name in names:
            number = getattr(signal, name, None)
            if number is not None:
                old[number] = signal.signal(number, lambda _number, _frame: getattr(board, "ask_stop", board.stop_asked.set)())
    except (ValueError, OSError):
        pass

    def restore() -> None:
        for number, handler in old.items():
            try:
                signal.signal(number, handler)
            except (ValueError, OSError, TypeError):
                pass
    return restore


def measure_pace(root: Path, hooks: Optional[hookserve.HookService]) -> None:
    """Measure how slow this computer is (`pace`), and tell the hook service, whose file holds the time a hook process waits for it, which grows with the factor."""
    pace.measure_and_save(root)
    if hooks is not None and hooks.server is not None:
        try:
            hooks.write()
        except OSError:
            pass


def serve(root: Path, everything: bool = True, port: Optional[int] = None, out: Any = None, interactive: Optional[bool] = None, opener: Optional[Callable[[str], Any]] = None, ready: Optional[Callable[[Any], None]] = None,
          link: Optional[vslink.VsLink] = None) -> Dict[str, Any]:
    """Run until Ctrl+C. `opener`, `ready` and `link` exist for the tests: `ready` gets the server once it listens; `link`, a link made by hand (a fake host, or none)."""
    task_ops.person("task board --serve", interactive, typed=False)
    opener = opener if opener is not None else boardwindow.opener(root)
    out = out or sys.stdout
    running = running_board(root)
    if running:  # one board for a copy: a second start, on any port, tells the port of the one that runs and opens it
        return already_running(root, running, out, opener)
    found = settings(root)
    link = link if link is not None else vslink.VsLink(root, enabled=vslink.enabled_by_policy(root))
    board = Board(root, everything, port or found["port"], found["actions"], link, found["refresh"])
    board.opener = opener
    try:
        server = board.server = Server(("127.0.0.1", board.port), handler_for(board))
    except OSError as error:
        running = running_board(root)  # two starts at one moment: the first was not in the file yet when this one looked
        if running:
            return already_running(root, running, out, opener)
        raise CommandError(say("serve.port.busy", port=board.port, error=error))
    board.start_hub()
    taskarchive.prune_transcripts(root, taskarchive.remembered(root))
    sync_on_start(root)
    start_update(root)
    try:
        netdrives.autoconnect(root)  # the saved DEV and IST drives that are not connected: once, in the background, each with a time limit; nothing waits for it
    except Exception:  # noqa: BLE001 - a helper: the board starts whatever it does
        pass
    link.start()  # the thread only; the board does not wait for VS Code
    board.space.start()
    board.clean.start()
    board.start_sweeper()  # a promoted task closes by itself, with no page open (1.7.38)
    board.start_watcher()  # 1.9: the watched jobs of the tasks (`harness job watch`) are looked at and their chats woken, with no page open
    board.eventbox.start()  # the sources of the watch list are looked at; with the switch off no query is sent
    hooks = hookserve.HookService(root) if found["hook_service"] else None  # 1.8.58: the judging service for hook calls; started below, with the board listening, and stopped with it
    path = board_serve_file(root)
    board.serve_path = path
    path.parent.mkdir(parents=True, exist_ok=True)
    notices_out(False)  # 1.9.x: the board never sends a notice to itself (with the hub its listener is called directly)
    path.write_text(json.dumps({"port": board.port, "pid": os.getpid(), "started": utc_now(), "core": "hub"}), encoding="utf-8")  # `core` says the board has a hub: a command tells it of a change (`notify`); a file with no `core` (a board of an older version) is told nothing
    background = os.environ.get(BACKGROUND_ENV) == "1"
    stop_path = stop_file(root)  # 1.9.x: worked out once; each tick of the loop below looks only at this file
    stop_wanted(root, stop_path)  # a stop file left by an earlier `--stop` must not stop this board at once
    address = f"http://127.0.0.1:{board.port}/"
    serving = threading.Thread(target=server.serve_forever, name="board-serve", daemon=True)
    serving.start()  # 1.7.43: the page is answered as soon as the browser asks; before, the browser opened and waited until the terminal had said its lines
    if ready is None:
        threading.Thread(target=measure_pace, args=(root, hooks), name="pace", daemon=True).start()  # 1.8.15: how slow this computer is, for every time limit after it
        board.bundle_job.kick()  # (1.8.34) the recipe is there and the bundle is not: made in the background, once
        board.ready.start_doctor()  # the Enter screen waits for it: it runs while the browser opens and pairs (1.6.104); 1.7.43: before the browser is asked to open, not after

    def button(action: str) -> str:  # the first line names the buttons as the board shows them (1.7.22), not as the command words
        key = "board.action." + action.replace(" ", "-")
        word = say(key)
        return action if word == key else word

    print(say("serve.started.bg" if background else "serve.started", address=address, actions=", ".join(button(action) for action in board.actions)), file=out, flush=True)  # the terminal speaks first, then the browser opens (1.7.43)
    opened = False
    try:
        opened = board.restarted or bool(opener(board.page_address(address, board.code)))  # after a restart the page is there, and asks for itself
    except Exception:  # noqa: BLE001 - the person can pair by hand
        opened = False
    if ready is not None:
        if not background:
            print(say("serve.opened" if opened else "serve.not_opened"), file=out, flush=True)
        ready(server)
    elif background:  # 1.8.11: no keyboard and no terminal: no wheel, no Enter, no code or link in the log. The launcher watches /api/status
        pass
    elif opened and not board.restarted and terminal(out):  # 1.7.45: a wheel turns until the browser has opened the page and paired, then the Enter key is read
        threading.Thread(target=wait_for_browser, args=(board, address, out), daemon=True).start()
    else:
        print(say("serve.opened" if opened else "serve.not_opened"), file=out, flush=True)
        threading.Thread(target=wait_for_enter, args=(board, address, out), daemon=True).start()
    reason = ""
    restore_signals = stop_on_signal(board)
    link.guarding = True  # (hook extension) a board with no judging service sends nothing to its chats (`noservice`), from here
    if hooks is not None:
        if hooks.start():  # never raises: without it every hook process judges its own calls, as before
            hooks.on_judged = board.judged  # 1.9.x: the hub learns of a judged call at once; the watch of the hook log and state file is slow while this holds
            hooks.board_session = link.knows_session  # (hook extension) the extension allows what the engine passes only in the chats the board made
            setattr(hooks, "on_presence", link.presence_changed)  # the guard of the link looks at once when an extension connects or goes away
            link.asked_of = hooks.was_asked  # a confirmation Copilot shows for a call the gate answered with ask is the person's to answer, as before
            link.presence_of = hooks.present  # from now the link checks before it sends and stops a turn that is not judged
            board.hook_touching = True
    try:
        meter.enable()  # 1.9.x: counts and times for `harness speed` and /api/meter; the only place it is turned on
        meter.watch("acts.running", lambda: int(board.acts.running))  # calls being worked out behind now
        if hooks is not None:
            meter.watch("hookserve.busy", lambda: int(hooks.busy))  # connections the judging service is serving now
        filecache.enable()  # 1.8.25: a file read before is read again only when it changed (a task page read some 360 files every 3 s); off again in the finally below
        treewatch.rest_on(root)  # 1.9.2 (P3): what rarely changes (the guardrail and engine files, the policies, the tool packs, the knowledge bases, the host's settings) is looked at now, every 4 hours and when the harness itself changes it; off again below
        while serving.is_alive():
            reason = stop_wanted(root, stop_path)
            if board.stop_asked.wait(STOP_EVERY) or reason:  # a wait with a limit: Ctrl+C reaches this thread within half a second, on Windows too; the stop button and `--stop` end it here
                break
    except KeyboardInterrupt:
        pass
    finally:
        board.stop_watch.arm()  # 1.9.3: whatever ended the loop, the clean-up below has STOP_DEADLINE seconds
        if hooks is not None:
            board.hook_touching = False
            hooks.on_judged = None
            link.presence_of = None
            link.asked_of = None
            setattr(hooks, "on_presence", None)
            hooks.stop()  # first: a hook process then finds no service and judges itself
        server.shutdown()
        board.sweeping.set()  # the streams end with this
        if getattr(board, "watch_nudge", None) is not None:
            board.watch_nudge.set()  # the watcher sees the stop at once
        board.brain.stop(0)  # the super chat's thread: no wait for a press it is in
        board.stop_hub()
        board.runner.stop_all()
        board.terminal.stop_all()
        keep_host = bool(board.next_code) or reason == "update"  # Restart board, or a start that found a newer release: the next board takes the host over and its chats go on
        busy = [] if keep_host else board.host_busy()
        link.stop()
        if not keep_host:
            board.end_host(busy, out)
        server.server_close()
        filecache.enable(False)
        treewatch.rest_off()
        meter.enable(False)
        restore_signals()
        try:
            path.unlink()
        except OSError:
            pass
        board.stop_watch.cancel()
    try:
        board.install_update()  # 1.9.20 (self-update): the server is closed and the new process is not started: the new files go in here; a failure is the stage `failed` and the old version starts again
    except BaseException:  # noqa: BLE001 - nothing here keeps the board from restarting
        pass
    if board.next_code:
        relaunch(board.next_code)
    return {"served": address, "stopped": True}


def terminal(out: Any) -> bool:
    try:
        return bool(out.isatty())
    except Exception:  # noqa: BLE001 - not a terminal then
        return False


def wait_for_browser(board: Board, address: str, out: Any, limit: Optional[float] = None, every: float = WHEEL_EVERY) -> bool:
    """A wheel in the terminal while the browser opens the board (on a slow computer, many seconds): it stops when the page paired, or after `limit` seconds with how to open
    the page by hand. Then Enter is read for a new code, as before. Whether the page paired."""
    limit = pace.scaled(OPEN_WAIT) if limit is None else limit  # 1.8.15
    began = time.monotonic()
    shown = 0
    turn = 0
    code = None
    while not board.first_pair.wait(every):
        seconds = time.monotonic() - began
        if seconds >= limit:
            break
        try:
            code = board.window_failed()  # 1.9.30: a browser that ended with an error will not come: the wait ends now
        except Exception:  # noqa: BLE001
            code = None
        if code:
            break
        line = f"{WHEEL[turn % len(WHEEL)]} " + say("serve.waiting", seconds=int(seconds))
        turn += 1
        try:
            out.write("\r" + line + " " * max(0, shown - len(line)))
            out.flush()
        except (OSError, ValueError):  # a closed terminal: the wheel is a helper
            break
        shown = len(line)
    paired = board.first_pair.is_set()
    try:
        out.write("\r" + " " * shown + "\r")
        print(say("serve.opened", address=address) if paired else say("serve.window.failed", address=address, code=code) if code else say("serve.not_seen", address=address, seconds=int(limit)), file=out, flush=True)
    except (OSError, ValueError):
        pass
    wait_for_enter(board, address, out, early=0.0 if not paired else EARLY_ENTER)
    return paired


def wait_for_enter(board: Board, address: str, out: Any, early: float = EARLY_ENTER) -> None:
    """Enter in the server's terminal: a new pairing code for a browser that was not paired. The old one stops working.
    An Enter that arrives at once is not the person's: a launcher on Windows can leave a line in the input, and it would
    take the code away from the browser that was just opened with it. It is ignored."""
    begun = time.monotonic()
    while True:
        try:
            line = sys.stdin.readline()
        except Exception:  # noqa: BLE001
            return
        if not line:
            return
        if time.monotonic() - begun < early:
            continue
        print(say("serve.code", address=address, code=board.new_code()), file=out, flush=True)