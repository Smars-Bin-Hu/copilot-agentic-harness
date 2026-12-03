#!/usr/bin/env python3
"""harness-watch: a standalone monitor for the harness (hooks + local board). Python 3.9, standard library only, Windows and Mac (Linux too).

    python harness-watch.py [folder] [--every 15] [--once] [--detail CODE]

Every EVERY seconds it reads a few cheap sources, applies fixed diagnosis rules and redraws one screen (at most 40 lines, 100 columns).
Sources: the board's meter (`POST /api/meter`, one request a round, waited for up to 10 s; `/api/status` only until the board is identified), the
hook log (`.harness/runtime/logs/<surface>/<session>.jsonl`, new bytes only), Copilot's `events.jsonl` under `$COPILOT_HOME` or `~/.copilot` (new
bytes only), machine numbers by system calls (no process started), the extension processes (E1: `presence.json`, `chat-reclaim.json`, `agent-host/host.json`, each parsed only
when it changed, and the process table of the machine sample, read once a round), and one timed `python -S -c pass` at most every 5 minutes. The two log folders
are listed only once a minute; between listings only the files known to be active are looked at. It never writes into the harness folder; its
record file (numbers only) is in the system temp folder.

Rates: the meter keeps its own one-minute window (`min1`) and every log row has a time, so a screen needs no earlier screen for them.
`--once` therefore takes only a 2 s machine sample (CPU and busiest processes need two readings), not a second 15 s round.
"""

from __future__ import annotations

import calendar
import json
import os
import re
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.request
from collections import deque
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

# --- the meter row names this script reads (one table: rename here when the board renames a row) --------------------------------------------------
ROWS = {
    "acts_done": "acts.done", "acts_failed": "acts.failed", "acts_fallback": "acts.fallback", "acts_running": "acts.running",
    "hs_queue": "hookserve.queue", "hs_judge": "hookserve.judge", "hs_call": "hookserve.call", "hs_late": "hookserve.late",
    "hs_refused": "hookserve.refused.", "hs_busy": "hookserve.busy",
    "longtask": "page.longtask", "longtask_max": "page.longtask",  # max_ms of page.longtask is the longest one (meter `peak`)
    "lag": "page.lag", "stream_open": "stream.open", "stream_poll": "stream.poll",
    "fc_stat": "fc.stat", "fc_hit": "fc.hit", "fc_miss": "fc.miss", "fc_pass": "fc.pass_hit",
    "build_full": "hub.build.full", "build_part": "hub.build.part", "build_light": "hub.build.light", "missed": "hub.missed",
    "part_same": "part.same.memo", "part_new": "part.computed",
    "bg": ("bg.link_look", "bg.sweep", "bg.ready", "bg.models"),
    "http": "http POST /api/",
}
# Rows of the newer meter. If none of them exists in a snapshot, the board's version is taken not to have the newer codes ("这一版没有"); if some do,
# a missing one means "has not happened yet" and counts as 0. (A counter row only appears at its first count.)
NEW_GEN = ("acts.", "hookserve.", "page.", "stream.open", "stream.poll")
BASE_GEN = ("fc.", "hub.", "http ", "bg.", "part.")  # rows every meter has once it counted something
# Requests that are held open or are this script's own: left out of "B1 接口耗时" and of "F5 后台的页面还在问".
LONG_REQUESTS = ("http POST /api/stream", "http POST /api/state", "http POST /api/live")
OWN_REQUESTS = ("http POST /api/meter", "http POST /api/status", "http POST /api/look", "http POST /api/notice")

# --- thresholds: initial value, calibrate after the 5/10/20-task runs ----------------------------------------------------------------------------
H1_MED_MS = 2000.0  # initial value, calibrate: PreToolUse median above this is slow
H1_MAX_MS = 10000.0  # initial value, calibrate
H2_SHARE = 0.5  # initial value, calibrate: queue share of H1 that makes it "queue"
H3_MS = 1000.0  # initial value, calibrate
H4_MS = 1000.0  # initial value, calibrate
H5_PCT = 5.0  # initial value, calibrate
B1_AVG_MS = 300.0  # initial value, calibrate
B1_MAX_MS = 3000.0  # initial value, calibrate
B2_PER_TASK_MIN = 300.0  # initial value, calibrate: file checks per minute per open task
B3_FULL_COST_S = 5.0  # initial value, calibrate: seconds of full rebuilds a minute before R6 speaks
B3_FULL_PER_MIN = 1.0  # initial value, calibrate
B3_EACH_S = 2.0  # initial value, calibrate
B5_PER_MIN = 1.0  # initial value, calibrate
B6_PER_MIN = 30.0  # initial value, calibrate
B8_MIN_RATIO = 0.8  # initial value, calibrate
F1_PER_MIN = 2.0  # initial value, calibrate
F1_MAX_MS = 200.0  # initial value, calibrate
F2_MS = 1000.0  # initial value, calibrate
F4_PCT = 30.0  # initial value, calibrate
M1_PCT, M1_RULE_PCT = 70.0, 90.0  # initial value, calibrate (normal, rule)
M2_PCT, M2_RULE_PCT = 85.0, 90.0  # initial value, calibrate
M3_S = 1.0  # initial value, calibrate
C1_FIRST_S, C1_RULE_S = 5.0, 10.0  # initial value, calibrate
A1_AVG_MS, A1_MAX_MS = 1000.0, 5000.0  # initial value, calibrate

WINDOW_S = 60.0  # hook log window
COPILOT_WINDOW_S = 120.0  # Copilot rows are rarer than hook rows: a wider window
KEEP_S = 600.0  # rows older than this are dropped from memory
RECENT_S = 3600.0  # only files changed in the last hour are read
FIRST_TAIL = 256 * 1024  # first sight of a file: its last 256 KB at most
READ_CAP = 2 * 1024 * 1024  # bytes read from one file in one round at most
STAGE_MAX_MS = 600000.0  # a hook is stopped by Copilot after 600 s: a longer `pre` or `since` is not a measure of this call
BOARD_WAIT_S = 10.0  # the harness's own launcher waits 10 s for the board and takes a timeout for "busy"
LIST_EVERY_S = 60.0  # the log folders are listed this often; between listings only the known active files are looked at
OLD_RECHECK_S = 600.0  # a file once seen old is looked at again this rarely
CLEAN_EVERY_S = 3600.0
PROBE_EVERY_S = 300.0
OPEN_EVERY_S = 60.0  # how often the task folders are looked at to count the open tasks (a task.json is read again only when it changed)
TASKS_DIR = (".workspace", "sandbox", "tasks")  # where the harness keeps its tasks (core/tasks.py TASKS_DIR); each has .task/task.json with "status"
START_SHARE = 0.8  # a minute that holds this share of all the file checks since the board started is the board's first read of every task (closed ones too)
MACHINE_SAMPLE_S = 2.0
RUNTIME_DIR = (".harness", "runtime")
EXT_OVER_S = 600.0  # a chat the board let go whose extension is still alive after this long: a leak (`harness doctor` and the board's own log use the same 10 minutes)
EXT_STALE_S = 1800.0  # chat-reclaim.json older than this is from a board that stopped looking (doctor's HELD_FRESH)
EXT_LINES = 5  # chats listed on the main screen; the rest are in --detail E1
EXT_HOPS = 12  # how far up the process tree one walk goes
EXT_NAME_COLS = 34
FS_SHORT = {"guard": "完整性", "hookcode": "hook", "rest": "少变", "cache": "缓存", "tasks": "任务", "enter": "Enter", "request": "请求", "other": "其他"}  # the column titles of --detail B9
# The buckets of the board's file-check count (meter rows `fs.<bucket>`, 1.9.2) and how the screen calls them, in this order; a bucket not listed shows under its own name.
FS_BUCKETS = (("guard", "完整性"), ("hookcode", "hook 查代码"), ("rest", "很少变的文件"), ("cache", "文件缓存"), ("tasks", "任务文件"), ("enter", "Enter 页"),
              ("request", "每次请求"), ("other", "其他"))
MAX_LINES = 40
MAX_COLS = 100
MIN_COLS = 20
# Whole process names only (a substring such as "arc" also matches SearchIndexer.exe, "msedge" the webview runtime other programs use).
BROWSER_EXACT = frozenset((
    "chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe", "arc.exe", "iexplore.exe",
    "chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "google chrome", "microsoft edge", "brave browser", "safari", "arc", "firefox-bin",
    "com.apple.webkit.gpu", "com.apple.webkit.webcontent", "com.apple.webkit.networking",
))
BROWSER_HELPER_BASES = ("google chrome helper", "microsoft edge helper", "brave browser helper", "arc helper", "vivaldi helper", "opera helper", "firefox helper")
# Root causes before their symptoms (bottleneck pick); a finding with evidence about the harness comes before "the machine is full" at the same severity.
PRIORITY = ("R3", "R5", "R2", "R1", "R0", "R16", "R8", "R12", "R17", "R13", "R15", "R6", "R7", "R4", "R11", "R10", "R9", "R14")

SEV_RANK = {"!!": 2, "!": 1}


# --- text width ----------------------------------------------------------------------------------------------------------------------------------------
def cw(ch: str) -> int:
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F", "A") else 1  # ambiguous width counts 2: a CJK console draws it wide


def width(text: str) -> int:
    return sum(cw(ch) for ch in text)


def cut(text: str, cols: int) -> str:
    """Cut at `cols` display columns; a cut line ends in three ASCII dots."""
    if width(text) <= cols:
        return text
    out, used = [], 0
    for ch in text:
        w = cw(ch)
        if used + w > cols - 3:
            break
        out.append(ch)
        used += w
    return "".join(out) + "..."


def pad(text: str, cols: int) -> str:
    return text + " " * max(0, cols - width(text))


def wrap(text: str, cols: int) -> List[str]:
    """Hard wrap by display width."""
    lines, cur, used = [], "", 0
    for ch in text:
        w = cw(ch)
        if used + w > cols:
            lines.append(cur)
            cur, used = "", 0
        cur += ch
        used += w
    if cur or not lines:
        lines.append(cur)
    return lines


BREAKS = " ，；、：）｜"


def _tokens(text: str) -> List[str]:
    out, cur = [], ""
    for ch in text:
        cur += ch
        if ch in BREAKS:
            out.append(cur)
            cur = ""
    if cur:
        out.append(cur)
    return out


def wrap_indent(text: str, cols: int, indent: str = "   ") -> List[str]:
    """Wrap at the screen width, preferably after a separator; a continuation line starts with `indent`. Nothing is cut: the cause and the check stay whole."""
    lines: List[str] = []
    cur = ""
    for tok in _tokens(text):
        if width((cur + tok).rstrip()) <= cols:
            cur += tok
            continue
        if cur.strip():
            lines.append(cur.rstrip())
            cur = indent
            tok = tok.lstrip()
        while width((cur + tok).rstrip()) > cols:  # one token wider than a line: hard split
            take = ""
            for ch in tok:
                if width(cur + take + ch) > cols:
                    break
                take += ch
            take = take or tok[0]
            lines.append((cur + take).rstrip())
            cur, tok = indent, tok[len(take):]
        cur += tok
    if cur.strip() or not lines:
        lines.append(cur.rstrip())
    return lines


def wrap_segments(segments: List[str], cols: int, indent: str = "  ", gap: str = "  ") -> List[str]:
    """Whole segments side by side; a segment that does not fit goes to the next line (one wider than a line is wrapped by itself)."""
    lines: List[str] = []
    cur = ""
    for seg in segments:
        if not seg:
            continue
        if not cur:
            cur = seg
        elif width(cur + gap + seg) <= cols:
            cur += gap + seg
        else:
            lines.append(cur)
            cur = indent + seg
    if cur:
        lines.append(cur)
    out: List[str] = []
    for line in lines:
        out += wrap_indent(line, cols, indent) if width(line) > cols else [line]
    return out


def rjust(text: str, cols: int) -> str:
    """Right-align by display width (str.rjust counts characters, and a CJK character is two columns)."""
    return " " * max(0, cols - width(text)) + text


def fs(ms: Optional[float]) -> str:
    if ms is None:
        return "-"
    return f"{ms:.0f} ms" if ms < 1000 else f"{ms / 1000:.1f} s"


def fn(x: Optional[float], digits: int = 0) -> str:
    return "-" if x is None else f"{x:,.{digits}f}"


# --- time ----------------------------------------------------------------------------------------------------------------------------------------------
_TS = re.compile(r"(\d{4})-(\d\d)-(\d\d)[T ](\d\d):(\d\d):(\d\d)(\.\d+)?(Z|[+-]\d\d:?\d\d)?")


def parse_ts(text: Any) -> Optional[float]:
    """ISO time to epoch seconds; no zone means UTC. None when it is not understood."""
    if not isinstance(text, str):
        return None
    found = _TS.match(text)
    if not found:
        return None
    y, mo, d, h, mi, s, frac, zone = found.groups()
    try:
        secs = calendar.timegm((int(y), int(mo), int(d), int(h), int(mi), int(s), 0, 0, 0))
    except (ValueError, OverflowError):
        return None
    if frac:
        secs += float(frac)
    if zone and zone != "Z":
        sign = 1 if zone[0] == "+" else -1
        digits = zone[1:].replace(":", "")
        secs -= sign * (int(digits[:2]) * 3600 + int(digits[2:4] or 0) * 60)
    return float(secs)


def med(values: List[float]) -> Optional[float]:
    return float(statistics.median(values)) if values else None


# --- own cost ------------------------------------------------------------------------------------------------------------------------------------------
class Cost:
    """What this script itself spent in one round."""

    def __init__(self) -> None:
        self.requests = 0
        self.bytes = 0
        self.procs = 0
        self.cpu_mark = time.process_time()
        self.wall_mark = time.perf_counter()
        self.last_cpu = 0.0
        self.last_wall = 0.0  # on a slow PC a round mostly waits on file operations: that is wall time, not CPU time

    def start_round(self) -> None:
        self.requests = self.bytes = self.procs = 0
        self.cpu_mark = time.process_time()
        self.wall_mark = time.perf_counter()

    def end_round(self) -> None:
        self.last_cpu = time.process_time() - self.cpu_mark
        self.last_wall = time.perf_counter() - self.wall_mark


# --- reading only the new bytes of a growing file ---------------------------------------------------------------------------------------------------------
class Tail:
    """Offsets per file. First sight: start at the end minus FIRST_TAIL (the cut first line is dropped). A shorter file starts again from 0."""

    def __init__(self, cost: Cost) -> None:
        self.pos: Dict[str, int] = {}
        self.cost = cost

    def read(self, path: Path, size: int, first_tail: int = FIRST_TAIL, cap: int = READ_CAP) -> List[str]:
        key = str(path)
        off = self.pos.get(key)
        drop_first = False
        if off is None:
            off = max(0, size - first_tail)
            drop_first = off > 0
        elif size < off:
            off, drop_first = 0, False
        if size <= off:
            self.pos[key] = off
            return []
        try:
            with open(path, "rb") as handle:
                handle.seek(off)
                chunk = handle.read(min(size - off, cap))
        except OSError:
            return []
        self.cost.bytes += len(chunk)
        end = chunk.rfind(b"\n")
        if end < 0:
            self.pos[key] = off + len(chunk) if len(chunk) >= cap else off  # one huge line is skipped; a half line waits
            return []
        self.pos[key] = off + end + 1
        text = chunk[:end].decode("utf-8", "replace")
        lines = text.split("\n")
        if drop_first and lines:
            lines = lines[1:]
        return lines

    def forget_except(self, keep: List[str]) -> None:
        live = set(keep)
        for key in [k for k in self.pos if k not in live]:
            del self.pos[key]


# --- the open tasks ----------------------------------------------------------------------------------------------------------------------------------------
class OpenTasks:
    """How many tasks the board watches: open (`status`) and not paused (`paused.since`), as the board's own `open_tasks` picks them; the paused ones are counted apart.
    The board's hub counts every row, closed and paused tasks too (2026-12-01: 49 rows, the screen said "49 open"). The folder is listed every OPEN_EVERY_S; a task.json is
    read again only when its time or size changed. `poll` gives the watched ones; `paused` the open ones put aside. None: no tasks folder."""

    def __init__(self, root: Path, cost: Cost) -> None:
        self.base = root.joinpath(*TASKS_DIR)
        self.cost = cost
        self.seen: Dict[str, Tuple[Tuple[int, int], str, str, str, Dict[str, Any]]] = {}  # path -> (time and size, "watched" / "paused" / "", session id, name, start info)
        self.next = 0.0
        self.value: Optional[int] = None
        self.paused: Optional[int] = None
        self.names: Dict[str, str] = {}  # Copilot session id -> task name (from the same task.json reads: the extension lines name their chat with it)
        self.info: List[Dict[str, Any]] = []  # S1: per task the fields a start needs (name, folder, created, chat session, Copilot sessions), from the same reads

    def poll(self, now: float) -> Optional[int]:
        if now < self.next:
            return self.value
        self.next = now + OPEN_EVERY_S
        if not self.base.is_dir():
            self.value, self.paused, self.seen, self.names, self.info = None, None, {}, {}, []
            return None
        kept: Dict[str, Tuple[Tuple[int, int], str, str, str, Dict[str, Any]]] = {}
        try:
            files = list(self.base.glob("*/.task/task.json"))
        except OSError:
            return self.value
        for path in files:
            key = str(path)
            try:
                info = path.stat()
            except OSError:
                continue
            mark = (info.st_mtime_ns, info.st_size)
            old = self.seen.get(key)
            if old is not None and old[0] == mark:
                kept[key] = old
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                self.cost.bytes += info.st_size
            except (OSError, ValueError):
                continue
            kind = ""
            if isinstance(data, dict) and data.get("status") == "open":
                mark_p = data.get("paused")
                kind = "paused" if isinstance(mark_p, dict) and mark_p.get("since") else "watched"  # tasklife.paused_since
            session = data.get("session_id") if isinstance(data, dict) else None
            name = data.get("name") if isinstance(data, dict) else None
            kept[key] = (mark, kind, session if isinstance(session, str) else "", str(name) if name else path.parent.parent.name, start_info(data, path.parent.parent.name))
        self.seen = kept
        self.info = [item[4] for item in kept.values()]
        self.value = sum(1 for item in kept.values() if item[1] == "watched")
        self.paused = sum(1 for item in kept.values() if item[1] == "paused")
        self.names = {item[2]: item[3] for item in kept.values() if item[2]}
        return self.value


# --- E1: the extension processes -----------------------------------------------------------------------------------------------------------------------
def as_pid(x: Any) -> Optional[int]:
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x if x > 0 else None
    if isinstance(x, str) and x.isdigit():
        return int(x) or None
    return None


class JsonFile:
    """A small JSON object file, parsed again only when its time or size changed (one stat a round, a read only after a change). None: no such file or not an object."""

    def __init__(self, path: Path, cost: Cost) -> None:
        self.path = path
        self.cost = cost
        self.mark: Optional[Tuple[int, int]] = None
        self.value: Optional[Dict[str, Any]] = None
        self.parses = 0

    def get(self) -> Optional[Dict[str, Any]]:
        try:
            info = self.path.stat()
        except OSError:
            self.mark, self.value = None, None
            return None
        mark = (info.st_mtime_ns, info.st_size)
        if mark != self.mark:
            self.mark = mark
            self.parses += 1
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                self.cost.bytes += info.st_size
            except (OSError, ValueError):
                data = None
            self.value = data if isinstance(data, dict) else None
        return self.value


class Extensions:
    """E1: the Copilot extension processes (one per chat, a Node process under `copilot-runtime`), from three small files and the shared process table.
    `presence.json` (the board's hook service): chat session -> {state connected / gone, pid}; `chat-reclaim.json` (the board's chat link, 1.9.2): `over` = the extensions it holds
    for chats it let go for over 10 minutes, with their pid and minutes; `agent-host/host.json`: the host's pid, from which a walk down finds extensions neither file names.
    A file left by a board that is no longer running (its `pid` is not in the table) is ignored, as `harness doctor` does; chat-reclaim.json also when it is older than EXT_STALE_S.
    Nothing is written, no process is started; a pid's memory is one call (Mac: the scan's resident size, Windows: GetProcessMemoryInfo)."""

    def __init__(self, root: Path, cost: Cost) -> None:
        run = root.joinpath(*RUNTIME_DIR)
        self.presence = JsonFile(run / "presence.json", cost)
        self.reclaim = JsonFile(run / "chat-reclaim.json", cost)
        self.host = JsonFile(run / "agent-host" / "host.json", cost)
        self.parents: Dict[int, int] = {}  # pid -> parent pid, kept from round to round (the pids that left the table are dropped each round)

    @staticmethod
    def _board_gone(file: Dict[str, Any], view: Optional[ProcView]) -> bool:
        pid = as_pid(file.get("pid"))
        return view is not None and pid is not None and not view.alive(pid)

    @staticmethod
    def _under(view: ProcView, pid: int, top: int) -> bool:
        """Whether `top` is above `pid` in the tree (a few hops up)."""
        here: Optional[int] = pid
        for _ in range(EXT_HOPS):
            here = view.parent(here) if here is not None else None
            if here is None or here <= 1:
                return False
            if here == top:
                return True
        return False

    def poll(self, now: float, view: Optional[ProcView], names: Dict[str, str]) -> Dict[str, Any]:
        presence, reclaim, host = self.presence.get(), self.reclaim.get(), self.host.get()
        if view is not None:
            for pid in [pid for pid in self.parents if pid not in view.names]:
                del self.parents[pid]
            view._parents = self.parents  # the same table in every round
        out: Dict[str, Any] = {"state": "ok", "rows": [], "n": 0, "mb": 0.0, "wanted": 0, "letgo": 0, "stray": 0, "young": 0, "over": 0, "over_max": 0}
        if presence is None and reclaim is None:
            out["state"] = "old"  # a board before 1.9.2 writes neither file (or none runs here)
            return out
        if presence is not None and self._board_gone(presence, view):
            presence = None
        if reclaim is not None and (self._board_gone(reclaim, view) or not isinstance(reclaim.get("at"), (int, float)) or now - float(reclaim["at"]) > EXT_STALE_S):
            reclaim = None
        if presence is None and reclaim is None:
            out["state"] = "off"  # the files are there, left by a board that is no longer running
            return out
        rows: Dict[int, Dict[str, Any]] = {}
        sessions = presence.get("sessions") if presence else None
        for session, record in (sessions.items() if isinstance(sessions, dict) else []):
            pid = as_pid(record.get("pid")) if isinstance(record, dict) else None
            if pid and record.get("state") == "connected" and (view is None or view.alive(pid)):
                rows[pid] = {"pid": pid, "name": names.get(str(session)) or str(session)[:8], "kind": "wanted", "minutes": None}
        over = reclaim.get("over") if reclaim else None
        listed = 0
        for item in (over if isinstance(over, list) else []):
            pid = as_pid(item.get("pid")) if isinstance(item, dict) else None
            if not pid:
                continue
            listed += 1
            if view is not None and not view.alive(pid):
                continue  # it ended: the line is gone in this round
            minutes = item.get("minutes")
            base = float(minutes) * 60.0 if isinstance(minutes, (int, float)) and not isinstance(minutes, bool) else 0.0
            rows[pid] = {"pid": pid, "name": str(item.get("name") or item.get("task") or item.get("chat") or pid), "kind": "letgo",
                         "minutes": int((base + max(0.0, now - float(reclaim["at"]))) // 60)}  # type: ignore[index]
        unwanted = reclaim.get("unwanted") if reclaim else None
        if isinstance(unwanted, int) and not isinstance(unwanted, bool):
            out["young"] = max(0, unwanted - listed)  # let go for less than 10 minutes: the file counts them, does not name them; presence shows them as connected
        host_pid = as_pid(host.get("pid")) if host else None
        if view is not None and host_pid and view.alive(host_pid):
            nodes: List[int] = []
            runtimes: List[int] = []
            for pid, name in view.names.items():  # one pass over the table
                low = name.lower()
                if low in ("node", "node.exe"):
                    nodes.append(pid)
                elif low.startswith("copilot-runtime"):
                    runtimes.append(pid)
            runtimes = [pid for pid in runtimes if self._under(view, pid, host_pid)]
            if runtimes:
                for pid in nodes:
                    if pid not in rows and view.parent(pid) in runtimes:
                        rows[pid] = {"pid": pid, "name": "", "kind": "stray", "minutes": None}
        total = 0
        for row in rows.values():
            row["mem"] = view.rss(row["pid"]) if view is not None else None
            total += row["mem"] or 0
        order = {"letgo": 0, "stray": 1, "wanted": 2}
        out["rows"] = sorted(rows.values(), key=lambda r: (order[r["kind"]], -(r["minutes"] or 0), r["name"], r["pid"]))
        out["n"], out["mb"] = len(rows), total / 1048576.0
        for kind in ("wanted", "letgo", "stray"):
            out[kind] = sum(1 for r in rows.values() if r["kind"] == kind)
        out["young"] = min(out["young"], out["wanted"])
        out["wanted"] -= out["young"]
        out["over"] = sum(1 for r in rows.values() if r["kind"] == "letgo" and (r["minutes"] or 0) * 60 >= EXT_OVER_S)
        out["over_max"] = max([r["minutes"] or 0 for r in rows.values() if r["kind"] == "letgo"], default=0)
        return out


# --- S1: new tasks that never start ---------------------------------------------------------------------------------------------------------------------
START_HOURS = 3.0  # tasks made in this many hours are looked at (`--since-hours`)
HOSTLOG_DIR = (".harness", "runtime", "agent-host", "server", "data", "logs")  # one folder per host start, <yyyymmddThhmmss>/agenthost.log
HOSTLOG_FOLDERS = 3  # the newest host-log folders read: a host started again after the chat was made keeps that chat in the folder before
HOSTLOG_FIRST = 2 * 1024 * 1024  # first sight of a host log or of board.log: its last 2 MB at most
START_BOARD_EVERY = 60.0  # `/api/board` is asked at most this often, and only while a task waits to start
START_NOTES = 1500  # host-log lines kept for the lines next to a stuck step (warnings, errors, lines that name a chat)
START_LINE_COLS = 240
START_STEPS = (("made", "任务建好", "建好"), ("chat", "host 建了会话", "会话"), ("sent", "首条消息发出", "发出"), ("back", "host 答复已发出", "答复"),
               ("ext", "扩展进程起来", "扩展"), ("hook", "第一次 hook 调用", "hook"), ("model", "第一次模型调用", "模型"))
START_MAIN = 2  # tasks on the main screen; all of them in --detail S1
BOARD_MADE = "This task is made from the board"  # the start of the first message of a chat the board makes for a new task (the host log cuts it at 100 characters, before the name)
_HL_HEAD = re.compile(r"^(\d{4})-(\d\d)-(\d\d) (\d\d):(\d\d):(\d\d)(\.\d+)? \[(\w+)\] (.*)$")
_HL_CREATING = re.compile(r"\[Copilot\] Creating chat (ahp-chat:/[\w-]+)")
_HL_CREATED = re.compile(r"\[Copilot\] Chat created;.*?(ahp-session:/[\w-]+)")
_HL_PREPARE = re.compile(r"\[Copilot:([\w-]+)\] Preparing SDK session: kind=create, configuration=(ahp-session:/[\w-]+), chat=(ahp-chat:/[\w-]+)")
_HL_SEND = re.compile(r'\[Copilot:([\w-]+)\] sendMessage called: "(.*)')
_HL_BACK = re.compile(r"\[Copilot:([\w-]+)\] session\.send\(\) returned")
_HL_NOISE = ("Syncing permission mode", "Managed settings resolved", "Enabled SDK experimental mode", "Resolved system message", "Granting the runtime", "Applied SDK sandboxConfig",
             "MCP server 'github-mcp-server'", "Session opened in permission mode")
_HL_ROUTINE = ("[AgentHostTurnTiming]", "[AgentHostFirstProgress]", "[AgentHostPullRequestOperationContribution]")  # routine lines that name a chat: not shown next to a stuck step
HL_GIT = "git rev-parse --show-toplevel failed"  # a warning at every chat made in a folder that is no git repository: not shown next to a stuck step
START_NEAR_S = 120.0  # warnings and errors this soon after the last step reached are shown next to the stuck step
_TASK_IN_TEXT = re.compile(r"\bthe task ([A-Za-z0-9][\w.-]*[A-Za-z0-9])")  # "Go on with the task <name>." (a chat for a task that exists)
_BOARD_CREATE = re.compile(r"^From the board: create (\S+)\s*$")


def start_info(data: Any, folder: str) -> Dict[str, Any]:
    """What a task.json says about its start: name, folder, created (epoch), the chat session the board bound (`chat.session`), the Copilot sessions (`session_id`, `sessions[]`)."""
    if not isinstance(data, dict):
        return {"name": folder, "folder": folder, "created": None, "ahp": "", "sids": [], "open": False}
    chat = data.get("chat") if isinstance(data.get("chat"), dict) else {}
    sids = [data.get("session_id")] + [item.get("session_id") for item in (data.get("sessions") if isinstance(data.get("sessions"), list) else []) if isinstance(item, dict)]
    return {"name": str(data.get("name") or folder), "folder": folder, "created": parse_ts(data.get("created_at")), "ahp": str(chat.get("session") or ""),
            "sids": [x for x in dict.fromkeys(sids) if isinstance(x, str) and x], "open": data.get("status") == "open"}


def host_time(m: "re.Match[str]") -> float:
    """A host-log stamp is the machine's local time without a zone."""
    frac = float(m.group(7)) if m.group(7) else 0.0
    return time.mktime((int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4)), int(m.group(5)), int(m.group(6)), 0, 0, -1)) + frac


class HostLog:
    """The agent host's own log, new bytes only: the chats it made (`Creating chat` / `Chat created` / `Preparing SDK session: kind=create` / `sendMessage called` /
    `session.send() returned`), and the warnings, errors and lines that name a chat, for the lines next to a stuck step. The folder is listed every LIST_EVERY_S."""

    def __init__(self, root: Path, cost: Cost) -> None:
        self.dir = root.joinpath(*HOSTLOG_DIR)
        self.tail = Tail(cost)
        self.files: List[Path] = []
        self.next_list = 0.0
        self.chats: Dict[str, Dict[str, Any]] = {}  # ahp-session -> {session, chat, sid, made, sent, back, msg}
        self.by_sid: Dict[str, str] = {}
        self.notes: Deque[Tuple[float, str, str]] = deque(maxlen=START_NOTES)  # (time, level, text)
        self.last_creating: Optional[Tuple[float, str]] = None
        self.last: Optional[Dict[str, Any]] = None  # where a continuation line (no stamp) goes: a message or a note
        self.exists = False

    def poll(self, now: float, keep_s: float) -> None:
        if now >= self.next_list:
            self.next_list = now + LIST_EVERY_S
            try:
                folders = sorted(p for p in self.dir.iterdir() if p.is_dir() and re.match(r"^\d{8}T\d{6}$", p.name))
            except OSError:
                folders = []
            self.files = [p / "agenthost.log" for p in folders[-HOSTLOG_FOLDERS:]]
            self.exists = bool(folders)
        live = []
        for path in self.files:
            try:
                info = path.stat()
            except OSError:
                continue
            if info.st_mtime < now - keep_s and path != self.files[-1]:
                continue  # an older host's log that did not change in the window
            live.append(str(path))
            self.last = None
            for line in self.tail.read(path, info.st_size, HOSTLOG_FIRST, HOSTLOG_FIRST):
                self.feed(line)
        self.tail.forget_except(live)
        for key in [k for k, c in self.chats.items() if now - c["made"] > keep_s + 3600.0]:
            self.by_sid.pop(self.chats[key].get("sid") or "", None)
            del self.chats[key]

    def feed(self, line: str) -> None:
        m = _HL_HEAD.match(line)
        if m is None:  # a continuation: the rest of a message or of a warning
            if self.last is not None and line.strip():
                if "msg" in self.last and len(self.last["msg"]) < 300:
                    self.last["msg"] += " " + line.strip()
                elif "note" in self.last and len(self.notes) and len(self.notes[-1][2]) < START_LINE_COLS:
                    at, level, text = self.notes.pop()
                    self.notes.append((at, level, (text + " " + line.strip())[:START_LINE_COLS]))
            return
        at, level, text = host_time(m), m.group(8), m.group(9)
        self.last = None
        c = _HL_CREATING.search(text)
        if c:
            self.last_creating = (at, c.group(1))
            return
        c = _HL_CREATED.search(text)
        if c:
            chat = self.last_creating[1] if self.last_creating and at - self.last_creating[0] < 60 else ""
            made = self.last_creating[0] if chat else at
            self.chats[c.group(1)] = {"session": c.group(1), "chat": chat, "sid": "", "made": made, "sent": None, "back": None, "msg": ""}
            return
        c = _HL_PREPARE.search(text)
        if c:
            rec = self.chats.get(c.group(2))
            if rec is None:  # its `Chat created` line was before the part read
                rec = self.chats[c.group(2)] = {"session": c.group(2), "chat": c.group(3), "sid": "", "made": at, "sent": None, "back": None, "msg": "", "early": True}
            rec["sid"] = c.group(1)
            self.by_sid[c.group(1)] = c.group(2)
            return
        c = _HL_SEND.search(text)
        if c:
            rec = self.chats.get(self.by_sid.get(c.group(1), ""))
            if rec is not None and rec["sent"] is None:
                rec["sent"], rec["msg"] = at, c.group(2)[:300]
                self.last = rec
            return
        c = _HL_BACK.search(text)
        if c:
            rec = self.chats.get(self.by_sid.get(c.group(1), ""))
            if rec is not None and rec["sent"] is not None and rec["back"] is None:
                rec["back"] = at
            return
        if level in ("warning", "error") or (("[Copilot:" in text or "ahp-session:/" in text or "ahp-chat:/" in text) and not any(x in text for x in _HL_NOISE)):
            self.notes.append((at, level, text[:START_LINE_COLS]))
            self.last = {"note": True}


class BoardLog:
    """`.harness/runtime/board.log` (the board started by Start Harness writes its output there; one file a board run), new bytes only: `From the board: create <name>` and the last lines,
    for the lines that name a task. The lines have no time: a create read in a later round is timed by that round; one in the first read has no time."""

    def __init__(self, root: Path, cost: Cost) -> None:
        self.path = root.joinpath(*RUNTIME_DIR) / "board.log"
        self.tail = Tail(cost)
        self.lines: Deque[str] = deque(maxlen=400)
        self.creates: List[Tuple[str, Optional[float]]] = []  # (task, when read; None: in the first read)
        self.read_once = False

    def poll(self, now: float) -> None:
        try:
            size = self.path.stat().st_size
        except OSError:
            self.read_once = True
            return
        if size < self.tail.pos.get(str(self.path), 0):
            self.creates, self.read_once = [], False  # a new board run: a new file
        first = not self.read_once
        for line in self.tail.read(self.path, size, HOSTLOG_FIRST, HOSTLOG_FIRST):
            line = line.rstrip("\r")
            if not line.strip():
                continue
            self.lines.append(line[:START_LINE_COLS])
            m = _BOARD_CREATE.match(line.strip())
            if m:
                self.creates.append((m.group(1), None if first else now))
        del self.creates[:-200]
        self.read_once = True

    def naming(self, name: str, count: int) -> List[str]:
        pattern = re.compile(r"(?<![\w-])" + re.escape(name) + r"(?![\w-])")
        return [line for line in self.lines if pattern.search(line)][-count:]


class Starts:
    """S1: the tasks made in the last `hours` that have not started (no hook call from their chat yet), with how far each got. Costs per round: one stat and the new bytes of
    the host log and of board.log; the hook-log, Copilot and board look only while such a task is there (`/api/board` at most once a minute, never after it answered "unpaired")."""

    def __init__(self, root: Path, cost: Cost, home: Optional[Path] = None, hours: float = START_HOURS) -> None:
        self.root = root
        self.cost = cost
        self.hours = hours
        self.host = HostLog(root, cost)
        self.blog = BoardLog(root, cost)
        self.hook_dir = root.joinpath(*RUNTIME_DIR) / "logs"
        self.cop_base = (home or copilot_home()) / "session-state"
        self.surfaces: List[Path] = []
        self.next_surfaces = 0.0
        self.started: Dict[str, float] = {}  # Copilot session -> first hook call (once seen, never looked at again)
        self.model: Dict[str, Tuple[int, Optional[float]]] = {}  # Copilot session -> (events.jsonl size read, first model call)
        self.making: Optional[List[Dict[str, Any]]] = None  # the board's `making`, None: not known (old board, unpaired, not asked)
        self.board_said = ""  # ok / unpaired / old / busy / ""
        self.board_next = 0.0
        self.board_skip: Optional[Tuple[int, float]] = None  # the board (ident) that answered unpaired or has no /api/board: never asked again
        self.asked_once = False

    def _hook_first(self, sid: str, now: float) -> Optional[float]:
        if sid in self.started:
            return self.started[sid]
        if now >= self.next_surfaces:
            self.next_surfaces = now + LIST_EVERY_S
            try:
                self.surfaces = [p for p in self.hook_dir.iterdir() if p.is_dir()]
            except OSError:
                self.surfaces = []
        for folder in self.surfaces:
            path = folder / f"{sid}.jsonl"
            try:
                with open(path, "rb") as handle:
                    head = handle.read(4096)
            except OSError:
                continue
            self.cost.bytes += len(head)
            line = head.split(b"\n", 1)[0].decode("utf-8", "replace")
            try:
                at = parse_ts(json.loads(line).get("at"))
            except (ValueError, AttributeError):
                at = None
            self.started[sid] = at if at is not None else now
            return self.started[sid]
        return None

    def _model_first(self, sid: str) -> Tuple[str, Optional[float]]:
        """("ok", time) / ("no", None) / ("na", None): Copilot's folder is not here."""
        path = self.cop_base / sid / "events.jsonl"
        try:
            size = path.stat().st_size
        except OSError:
            return ("no", None) if self.cop_base.is_dir() else ("na", None)
        have = self.model.get(sid)
        if have is not None and (have[1] is not None or have[0] == size):
            return ("ok", have[1]) if have[1] is not None else ("no", None)
        found: Optional[float] = None
        try:
            with open(path, "rb") as handle:
                chunk = handle.read(256 * 1024)
        except OSError:
            return "no", None
        self.cost.bytes += len(chunk)
        for raw in chunk.split(b"\n"):
            if b'"type":"assistant.' in raw or b'"type":"session.usage_record"' in raw:
                try:
                    found = parse_ts(json.loads(raw.decode("utf-8", "replace")).get("timestamp"))
                except (ValueError, AttributeError):
                    found = None
                if found is not None:
                    break
        self.model[sid] = (size, found)
        return ("ok", found) if found is not None else ("no", None)

    def _ask_board(self, now: float, board: Optional["Board"]) -> None:
        if board is None or not board.mine or board.ident is None or now < self.board_next or self.board_skip == board.ident:
            return
        self.board_next = now + START_BOARD_EVERY
        try:
            found = board._ask(board.ident[0], "/api/board")
        except urllib.error.HTTPError as error:
            self.board_said, self.making, self.board_skip = ("unpaired" if error.code == 403 else "old"), None, board.ident  # never pair: not asked again until the board starts again
            return
        except (OSError, ValueError):
            self.board_said, self.making = "busy", None
            return
        making = found.get("making") if isinstance(found, dict) else None
        self.making = [m for m in making if isinstance(m, dict) and m.get("name")] if isinstance(making, list) else None
        self.board_said = "ok" if self.making is not None else "old"

    def poll(self, now: float, tasks: Optional["OpenTasks"], presence: Optional[Dict[str, Any]], board: Optional["Board"] = None) -> Dict[str, Any]:
        keep_s = self.hours * 3600.0
        cutoff = now - keep_s
        self.host.poll(now, keep_s)
        self.blog.poll(now)
        infos = tasks.info if tasks is not None else []
        by_name = {i["name"]: i for i in infos}
        by_name.update({i["folder"]: i for i in infos})
        # the chats the host made in the window that have no hook call yet
        chats = [c for c in self.host.chats.values() if c["made"] >= cutoff and not (c["sid"] and self._hook_first(c["sid"], now) is not None)]
        # tasks made in the window (task.json) with no hook call from any of their sessions
        fresh = [i for i in infos if i["open"] and i["created"] is not None and i["created"] >= cutoff and not any(self._hook_first(sid, now) is not None for sid in i["sids"])]
        live_creates = [(n, t) for n, t in self.blog.creates if t is not None and t >= cutoff and n not in by_name]
        making_wait = [m for m in (self.making or []) if not (str(m["name"]) in by_name and self._started_task(by_name[str(m["name"])], now))]
        waiting = bool(chats or fresh or live_creates or making_wait)
        unnamed = not self.asked_once and any(n not in by_name for n, _ in self.blog.creates[-5:])  # the first read found creates with no task yet: ask the board once
        if waiting or unnamed:
            self.asked_once = True
            self._ask_board(now, board)
            making_wait = [m for m in (self.making or []) if not (str(m["name"]) in by_name and self._started_task(by_name[str(m["name"])], now))]
            waiting = waiting or bool(making_wait)
        out: Dict[str, Any] = {"rows": [], "hours": self.hours, "board": self.board_said, "host": self.host.exists, "presence": presence is not None}
        if not waiting:
            return out
        rows: Dict[str, Dict[str, Any]] = {}  # key -> {name, task, chat, making, create}

        def row_for(name: str) -> Dict[str, Any]:
            return rows.setdefault("t:" + name, {"name": name, "task": by_name.get(name), "chat": None, "making": None, "create": None, "guess": False})

        tied: set = set()
        for info in fresh:
            row = row_for(info["name"])
            for c in self.host.chats.values():
                if (info["ahp"] and c["session"] == info["ahp"]) or (c["sid"] and c["sid"] in info["sids"]):
                    row["chat"] = c
                    tied.add(c["session"])
        for c in chats:
            if c["session"] in tied:
                continue
            owner = next((i for i in infos if (i["ahp"] and i["ahp"] == c["session"]) or (c["sid"] and c["sid"] in i["sids"])), None)
            named = _TASK_IN_TEXT.search(c["msg"] or "")
            name = owner["name"] if owner else named.group(1) if named else ""
            if name:
                if owner is not None and self._started_task(owner, now):
                    continue
                row_for(name)["chat"] = c
                tied.add(c["session"])
        for m in making_wait:
            name = str(m["name"])
            row = row_for(name)
            row["making"] = m
            since = parse_ts(m.get("since"))
            if row["chat"] is None and since is not None:
                near = [c for c in chats if c["session"] not in tied and since - 10 <= c["made"] <= since + 300]
                if near:
                    row["chat"] = min(near, key=lambda c: c["made"])
                    tied.add(row["chat"]["session"])
        for name, at in live_creates:
            row_for(name)["create"] = at
        # the board-made chats nobody named: paired with the creates of board.log whose task has no folder yet, from the end (the newest with the newest)
        loose = sorted((c for c in chats if c["session"] not in tied and (c["msg"] or "").startswith(BOARD_MADE) or not c["msg"]), key=lambda c: c["made"])
        names = [n for n, _ in self.blog.creates if n not in by_name and not (self.root.joinpath(*TASKS_DIR) / n).is_dir()]
        names = [n for n in dict.fromkeys(reversed(names))]
        for c, name in zip(reversed(loose), names):
            row = row_for(name)
            if row["chat"] is None:
                row["chat"], row["guess"] = c, True
                tied.add(c["session"])
        for c in chats:
            if c["session"] not in tied:
                msg = (c["msg"] or "").strip()
                label = "Super 聊天" if msg.startswith("/harness-super") else ""
                rows["c:" + c["session"]] = {"name": label, "task": None, "chat": c, "making": None, "create": None, "guess": False, "msg": msg}
        for row in rows.values():
            made = [t for t in ((row["task"] or {}).get("created"), parse_ts((row["making"] or {}).get("since")), row["create"], (row["chat"] or {}).get("made")) if t is not None]
            if made and min(made) < cutoff:
                continue
            out["rows"].append(self._steps(row, now, presence))
        out["rows"].sort(key=lambda r: r["since"] or now)
        return out

    def _started_task(self, info: Dict[str, Any], now: float) -> bool:
        return any(self._hook_first(sid, now) is not None for sid in info["sids"])

    def _steps(self, row: Dict[str, Any], now: float, presence: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        chat, task, making = row["chat"], row["task"], row["making"]
        sid = (chat or {}).get("sid") or next(iter((task or {}).get("sids") or []), "")
        steps: Dict[str, Tuple[str, Optional[float], str]] = {}  # key -> (ok / no / na, time, where it was seen)
        if task is not None and task.get("created") is not None:
            steps["made"] = ("ok", task["created"], "task.json")
        elif making is not None:
            steps["made"] = ("ok", parse_ts(making.get("since")), "看板（正在建）")
        elif row["create"] is not None or row["guess"] or (row["name"] and row["name"] in [n for n, _ in self.blog.creates]):
            steps["made"] = ("ok", row["create"], "board.log")
        else:
            steps["made"] = ("na", None, "")
        host = "no" if self.host.exists else "na"
        steps["chat"] = ("ok", chat["made"], chat["session"]) if chat else (host, None, "")
        steps["sent"] = ("ok", chat["sent"], "") if chat and chat["sent"] is not None else (host, None, "")
        steps["back"] = ("ok", chat["back"], "") if chat and chat["back"] is not None else (host, None, "")
        sessions = presence.get("sessions") if isinstance(presence, dict) else None
        if not isinstance(sessions, dict):
            steps["ext"] = ("na", None, "")
        else:
            rec = sessions.get(sid) if sid else None
            steps["ext"] = ("ok", parse_ts(rec.get("since")), str(rec.get("state") or "")) if isinstance(rec, dict) and rec.get("state") in ("connected", "gone") else ("no", None, "")
        steps["hook"] = ("no", None, "")
        steps["model"] = self._model_first(sid) + ("",) if sid else (("no", None, "") if self.cop_base.is_dir() else ("na", None, ""))
        order = [key for key, _, _ in START_STEPS]
        last_ok = max([i for i, key in enumerate(order) if steps[key][0] == "ok"], default=-1)
        stuck = next((i for i, key in enumerate(order) if i > last_ok and steps[key][0] == "no"), None)
        if stuck is None and steps["hook"][0] == "no":
            stuck = order.index("hook")  # the model answered but no hook ran
        if stuck is None:
            stuck = next((i for i, key in enumerate(order) if i > last_ok), len(order) - 1)
        times = [t for _, t, _ in steps.values() if t is not None]
        last_t = max([steps[order[i]][1] for i in range(len(order)) if steps[order[i]][0] == "ok" and steps[order[i]][1] is not None], default=None)
        name = row["name"] or "（没对上任务）"
        return {"name": name, "guess": row["guess"], "stage": str((making or {}).get("stage") or ""), "error": str((making or {}).get("error") or ""), "sid": sid,
                "session": (chat or {}).get("session") or "", "msg": (chat or {}).get("msg") or "", "steps": steps, "stuck": stuck, "since": min(times) if times else None,
                "last": last_t, "near": self._near(row["name"], chat, sid, last_t, now)}

    def _near(self, name: str, chat: Optional[Dict[str, Any]], sid: str, last_t: Optional[float], now: float) -> List[str]:
        """Up to 3 lines next to the stuck step: host-log lines naming this chat after its last step, else warnings and errors from then on; then board.log lines naming the task."""
        out: List[str] = []
        keys = [k for k in (sid, (chat or {}).get("session"), (chat or {}).get("chat")) if k]
        since = last_t if last_t is not None else now - 600.0
        named = [n for n in self.host.notes if n[0] >= since and any(k in n[2] for k in keys) and not n[2].startswith(_HL_ROUTINE)]
        warned = [n for n in self.host.notes if since <= n[0] <= since + START_NEAR_S and n[1] in ("warning", "error") and n not in named and HL_GIT not in n[2]]
        for at, level, text in (named[:2] + warned)[:3]:
            out.append(f"host {time.strftime('%H:%M:%S', time.localtime(at))} [{level}] {text}")
        if not out and self.host.exists:
            out.append(f"host 日志在 {clock(last_t)} 之后没有提到这个聊天的行，2 分钟内也没有警告或错误" if last_t is not None else "host 日志里没有这个聊天")
        if name and len(out) < 3:
            out += [f"board.log {line.strip()}" for line in self.blog.naming(name, 3 - len(out))]
        return out


def clock(at: Optional[float]) -> str:
    return time.strftime("%H:%M:%S", time.localtime(at)) if at is not None else "?"


def start_head(row: Dict[str, Any], now: float) -> str:
    key, label, _ = START_STEPS[row["stuck"]]
    stage = f"  看板 {row['stage']}" + (f"（{row['error']}）" if row["error"] else "") if row["stage"] else ""
    waited = f"  等了 {int((now - row['since']) // 60)} 分" if row["since"] is not None else ""
    guess = "（按 board.log 的顺序对上）" if row["guess"] else ""
    return f"  {row['name']}{guess}{stage}{waited}  卡在 {row['stuck'] + 1} {label}"


def start_lines(starts: Optional[Dict[str, Any]], cols: int, limit: int = START_MAIN, near: int = 2) -> List[str]:
    """S1 on the main screen: nothing when no task waits; else a head, and per task (at most `limit`) its line, its steps with times and up to `near` lines next to the stuck step."""
    if not starts or not starts["rows"]:
        return []
    rows = starts["rows"]
    now = time.time()
    hours = starts["hours"]
    head = f"新任务起步 S1：{len(rows)} 个没起来（{hours:g} 小时内建的，还没有 hook 调用）" + (f"  只列 {limit} 个，全部 --detail S1" if len(rows) > limit else "")
    out = wrap_indent(head, cols, "  ")
    for row in rows[:limit]:
        out += wrap_indent(start_head(row, now), cols, "    ")
        items = []
        for i, (key, _, short) in enumerate(START_STEPS):
            state, at, _ = row["steps"][key]
            mark = "卡" if i == row["stuck"] else "--" if state == "no" else "?" if state == "na" or at is None else clock(at)
            items.append(f"{i + 1}{short} {mark}")
        out += pack(items, cols, 2, "    ")
        out += [cut("      " + line, cols) for line in row["near"][:near]]
    return out


def start_detail(starts: Optional[Dict[str, Any]], cols: int) -> List[str]:
    """--detail S1: every waiting task, its seven steps one a line with where each was seen, and up to 3 lines next to the stuck step."""
    if starts is None:
        return []
    said = {"unpaired": "看板没配对，没读它的“正在建”（不去配对）", "old": "看板没有 /api/board 的“正在建”", "busy": "看板忙，这一轮没读到“正在建”", "ok": "看板的“正在建”已读"}.get(starts["board"], "")
    out = wrap_indent(f"新任务起步：{len(starts['rows'])} 个没起来（{starts['hours']:g} 小时内建的）"
                      + ("" if starts["host"] else "；没有 agent host 的日志（旧版或 host 没起过）") + (f"；{said}" if said else "")
                      + ("" if starts["presence"] else "；没有 presence.json（旧版看板）：第 5 步看不到"), cols, "  ")
    now = time.time()
    for row in starts["rows"]:
        out.append("")
        out += wrap_indent(start_head(row, now).strip() + (f"  会话 {row['sid'][:8]}" if row["sid"] else ""), cols, "  ")
        if row["msg"]:
            out.append(cut(f"  首条消息：{row['msg']}", cols))
        for i, (key, label, _) in enumerate(START_STEPS):
            state, at, where = row["steps"][key]
            text = clock(at) if state == "ok" else "不详" if state == "na" else "没有"
            mark = "  <- 卡在这一步" if i == row["stuck"] else ""
            out.append(cut(f"  {i + 1} {pad(label, 16)} {pad(text, 8)}  {where}{mark}", cols))
            if i == row["stuck"]:
                out += [cut("       " + line, cols) for line in row["near"][:3]]
    return out


# --- which files are active -------------------------------------------------------------------------------------------------------------------------------
class Active:
    """The files of a folder that changed in the last hour. The folder is listed (and its entries looked at) only every LIST_EVERY_S; between listings only the
    files already known to be active are looked at. An entry seen old is remembered and looked at again only every OLD_RECHECK_S, so a big folder of old
    sessions is not looked at whole every minute."""

    def __init__(self, lister: Callable[[], List[Path]]) -> None:
        self.lister = lister
        self.active: Dict[Path, int] = {}
        self.old: set = set()
        self.next_list = 0.0
        self.next_recheck = 0.0
        self.listings = 0
        self.stats = 0

    def _stat(self, path: Path) -> Optional[os.stat_result]:
        self.stats += 1
        try:
            return path.stat()
        except OSError:
            return None

    def poll(self, now: float) -> bool:
        """Refresh `active`. True when the folder was listed in this call."""
        if now >= self.next_list:
            self.next_list = now + LIST_EVERY_S
            self.listings += 1
            try:
                paths = self.lister()
            except OSError:
                paths = []
            recheck = now >= self.next_recheck
            if recheck:
                self.next_recheck = now + OLD_RECHECK_S
            active: Dict[Path, int] = {}
            old: set = set()
            for path in paths:
                if path in self.old and not recheck:
                    old.add(path)
                    continue
                st = self._stat(path)
                if st is not None and now - st.st_mtime <= RECENT_S:
                    active[path] = st.st_size
                else:
                    old.add(path)
            self.active, self.old = active, old
            return True
        for path in list(self.active):
            st = self._stat(path)
            if st is not None and now - st.st_mtime <= RECENT_S:
                self.active[path] = st.st_size
            else:
                del self.active[path]
                self.old.add(path)
        return False


# --- the hook log --------------------------------------------------------------------------------------------------------------------------------------
class HookLog:
    def __init__(self, root: Path, cost: Cost) -> None:
        self.dir = root / ".harness" / "runtime" / "logs"
        self.tail = Tail(cost)
        self.rows: Deque[Dict[str, Any]] = deque()
        self.files = Active(lambda: list(self.dir.glob("*/*.jsonl")))
        self.sessions_hour = 0
        self.exists = False
        self.last_row_at = 0.0

    def poll(self, now: float) -> None:
        if now >= self.files.next_list:
            self.exists = self.dir.is_dir()
        self.files.poll(now)
        files = sorted(self.files.active.items())
        self.sessions_hour = len(files)
        self.tail.forget_except([str(p) for p, _ in files])
        for path, size in files:
            for line in self.tail.read(path, size):
                row = parse_hook_line(line, path.stem)
                if row:
                    self.rows.append(row)
        while self.rows and now - self.rows[0]["at"] > KEEP_S:
            self.rows.popleft()
        if self.rows:
            self.last_row_at = max(r["at"] for r in self.rows)

    def window(self, now: float, seconds: float = WINDOW_S) -> List[Dict[str, Any]]:
        return [r for r in self.rows if now - r["at"] <= seconds]


def parse_hook_line(line: str, stem: str) -> Optional[Dict[str, Any]]:
    """One hook-log row to the few numbers it holds. A bad line is None, never an error."""
    if '"event"' not in line or len(line) > 200000:
        return None
    try:
        row = json.loads(line)
    except ValueError:
        return None
    if not isinstance(row, dict):
        return None
    at = parse_ts(row.get("at"))
    event = row.get("event")
    ms = row.get("ms")
    if at is None or not isinstance(event, str) or isinstance(ms, bool) or not isinstance(ms, (int, float)):
        return None
    t = row.get("t") if isinstance(row.get("t"), dict) else {}
    keep = {k: float(t[k]) for k in ("queue", "lock_wait", "lock_hold", "pre", "since", "integrity", "cpu") if isinstance(t.get(k), (int, float)) and not isinstance(t.get(k), bool)}
    if any(not 0.0 <= keep[k] <= STAGE_MAX_MS for k in ("pre", "since") if k in keep):  # a payload whose timestamp is not the call's (seen in lab rows: 331 days) gives no wait: the parts that hang on it go, `ms` stays
        keep.pop("pre", None)
        keep.pop("since", None)
    via = row.get("via") if row.get("via") in ("service", "local") else None
    sid = row.get("session_id")
    # `ms` is measured from the start of the judgment and already contains `t.lock_wait` and `t.lock_hold`; `t.queue` is outside it. `t.since` runs from
    # Copilot's timestamp of the call to the answer: what the agent waits. H1 takes `since` when the row has it; `judge_ms` is always the judgment's own `ms`.
    wait = keep.get("since", float(ms))
    return {"at": at, "event": event, "ms": wait, "judge_ms": float(ms), "via": via, "t": keep, "sid": sid if isinstance(sid, str) and len(sid) < 200 else stem}


def copilot_home() -> Path:
    """Copilot's own folder: `COPILOT_HOME` when set (as the harness reads it), else ~/.copilot."""
    custom = os.environ.get("COPILOT_HOME", "").strip()
    return Path(custom).expanduser() if custom else Path.home() / ".copilot"


# --- Copilot's records ---------------------------------------------------------------------------------------------------------------------------------
class Copilot:
    PREFIX = '{"type":"'
    WANT = ("session.usage_record", "hook.start", "hook.end", "tool.execution_start", "tool.execution_complete")

    def __init__(self, cost: Cost, home: Optional[Path] = None) -> None:
        self.base = (home or copilot_home()) / "session-state"
        self.files = Active(lambda: [folder / "events.jsonl" for folder in self.base.iterdir()])
        self.tail = Tail(cost)
        self.events: Deque[Tuple[float, str, float, str]] = deque()  # (at, kind, ms, session)
        self.hook_open: Dict[str, Tuple[float, str]] = {}
        self.tool_open: Dict[str, Tuple[float, bool]] = {}
        self.exists = False

    def poll(self, now: float) -> None:
        if now >= self.files.next_list:
            self.exists = self.base.is_dir()
        self.files.poll(now)
        files = sorted(self.files.active.items())
        self.tail.forget_except([str(p) for p, _ in files])
        for path, size in files:
            for line in self.tail.read(path, size):
                self.feed(line, path.parent.name)
        while self.events and now - self.events[0][0] > KEEP_S:
            self.events.popleft()
        for table in (self.hook_open, self.tool_open):
            if len(table) > 400:
                for key in list(table)[:200]:
                    del table[key]

    def feed(self, line: str, sid: str) -> None:
        if not line.startswith(self.PREFIX):
            return
        end = line.find('"', len(self.PREFIX))
        kind = line[len(self.PREFIX):end] if end > 0 else ""
        if kind not in self.WANT or len(line) > 400000:
            return
        try:
            row = json.loads(line)
        except ValueError:
            return
        at = parse_ts(row.get("timestamp")) if isinstance(row, dict) else None
        data = row.get("data") if isinstance(row, dict) and isinstance(row.get("data"), dict) else {}
        if at is None:
            return
        try:
            if kind == "session.usage_record":
                usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
                took, first = usage.get("duration"), usage.get("timeToFirstTokenMs")
                if isinstance(took, (int, float)) and took >= 0:
                    self.events.append((at, "model", float(took), sid))
                if isinstance(first, (int, float)) and first >= 0:
                    self.events.append((at, "first", float(first), sid))
            elif kind == "hook.start":
                self.hook_open[str(data.get("hookInvocationId"))] = (at, str(data.get("hookType") or "").lower())
            elif kind == "hook.end":
                began = self.hook_open.pop(str(data.get("hookInvocationId")), None)
                if began and at >= began[0] and began[1] in ("pretooluse", "posttooluse"):
                    self.events.append((at, "hook", (at - began[0]) * 1000.0, sid))
            elif kind == "tool.execution_start":
                name = str(data.get("toolName") or "").lower()
                self.tool_open[str(data.get("toolCallId"))] = (at, "ask" in name)  # a tool that waits for the person is no tool time
            elif kind == "tool.execution_complete":
                began = self.tool_open.pop(str(data.get("toolCallId")), None)
                if began and not began[1] and at >= began[0] and at - began[0] < 600:
                    self.events.append((at, "tool", (at - began[0]) * 1000.0, sid))
        except (TypeError, ValueError, AttributeError):
            return

    def values(self, now: float, kind: str, seconds: float = COPILOT_WINDOW_S) -> List[float]:
        return [ms for at, k, ms, _ in self.events if k == kind and now - at <= seconds]

    def by_session(self, now: float, kind: str, seconds: float) -> Dict[str, List[float]]:
        out: Dict[str, List[float]] = {}
        for at, k, ms, sid in self.events:
            if k == kind and now - at <= seconds:
                out.setdefault(sid, []).append(ms)
        return out


# --- the machine (system calls only) ---------------------------------------------------------------------------------------------------------------------
# Copied and trimmed from the harness's own `speed` measure; stdlib ctypes. A piece that fails gives None and the others still come.
class _Win:
    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        self.c, self.w = ctypes, wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        self.k = k
        dword, c_void_p = wintypes.DWORD, ctypes.c_void_p

        class FILETIME(ctypes.Structure):
            _fields_ = [("lo", dword), ("hi", dword)]

        class MEMSTATUS(ctypes.Structure):
            _fields_ = [("dwLength", dword), ("dwMemoryLoad", dword), ("ullTotalPhys", ctypes.c_uint64), ("ullAvailPhys", ctypes.c_uint64),
                        ("ullTotalPageFile", ctypes.c_uint64), ("ullAvailPageFile", ctypes.c_uint64), ("ullTotalVirtual", ctypes.c_uint64),
                        ("ullAvailVirtual", ctypes.c_uint64), ("ullAvailExtendedVirtual", ctypes.c_uint64)]

        class PROCENTRY(ctypes.Structure):
            _fields_ = [("dwSize", dword), ("cntUsage", dword), ("th32ProcessID", dword), ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", dword),
                        ("cntThreads", dword), ("th32ParentProcessID", dword), ("pcPriClassBase", ctypes.c_long), ("dwFlags", dword),
                        ("szExeFile", ctypes.c_wchar * 260)]

        class MEMCOUNTERS(ctypes.Structure):  # PROCESS_MEMORY_COUNTERS (psapi)
            _fields_ = [("cb", dword), ("PageFaultCount", dword), ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]

        self.FILETIME, self.MEMSTATUS, self.PROCENTRY, self.MEMCOUNTERS = FILETIME, MEMSTATUS, PROCENTRY, MEMCOUNTERS
        self.ppids: Dict[int, int] = {}  # pid -> parent pid, every entry of the last snapshot (Toolhelp has it for free)
        self.last_names: Dict[int, str] = {}  # pid -> exe name, every entry of the last snapshot (also those whose times cannot be read)
        self.psapi = None
        pft = ctypes.POINTER(FILETIME)
        k.GetSystemTimes.argtypes, k.GetSystemTimes.restype = [pft, pft, pft], wintypes.BOOL
        k.GlobalMemoryStatusEx.argtypes, k.GlobalMemoryStatusEx.restype = [ctypes.POINTER(MEMSTATUS)], wintypes.BOOL
        k.CreateToolhelp32Snapshot.argtypes, k.CreateToolhelp32Snapshot.restype = [dword, dword], c_void_p
        k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [c_void_p, ctypes.POINTER(PROCENTRY)]
        k.Process32FirstW.restype = k.Process32NextW.restype = wintypes.BOOL
        k.OpenProcess.argtypes, k.OpenProcess.restype = [dword, wintypes.BOOL, dword], c_void_p
        k.GetProcessTimes.argtypes, k.GetProcessTimes.restype = [c_void_p, pft, pft, pft, pft], wintypes.BOOL
        k.CloseHandle.argtypes, k.CloseHandle.restype = [c_void_p], wintypes.BOOL

    @staticmethod
    def _t(ft: Any) -> int:
        return (ft.hi << 32) | ft.lo

    def cpu(self) -> Tuple[float, float]:
        idle, kernel, user = self.FILETIME(), self.FILETIME(), self.FILETIME()
        if not self.k.GetSystemTimes(self.c.byref(idle), self.c.byref(kernel), self.c.byref(user)):
            raise OSError("GetSystemTimes")
        return self._t(idle) / 1e7, (self._t(kernel) + self._t(user)) / 1e7

    def memory(self) -> Tuple[int, int]:
        status = self.MEMSTATUS()
        status.dwLength = self.c.sizeof(self.MEMSTATUS)
        if not self.k.GlobalMemoryStatusEx(self.c.byref(status)):
            raise OSError("GlobalMemoryStatusEx")
        return int(status.ullTotalPhys), int(status.ullAvailPhys)

    def parent(self, pid: int) -> Optional[int]:
        return self.ppids.get(pid)

    def rss(self, pid: int) -> Optional[int]:
        """Working set of one process: one OpenProcess + GetProcessMemoryInfo (psapi) + CloseHandle."""
        if self.psapi is None:
            self.psapi = self.c.WinDLL("psapi", use_last_error=True)
            self.psapi.GetProcessMemoryInfo.argtypes = [self.c.c_void_p, self.c.POINTER(self.MEMCOUNTERS), self.w.DWORD]
            self.psapi.GetProcessMemoryInfo.restype = self.w.BOOL
        handle = self.k.OpenProcess(0x1000, False, pid) or self.k.OpenProcess(0x0410, False, pid)  # QUERY_LIMITED_INFORMATION, else QUERY_INFORMATION | VM_READ
        if not handle:
            return None
        try:
            counters = self.MEMCOUNTERS()
            counters.cb = self.c.sizeof(self.MEMCOUNTERS)
            if self.psapi.GetProcessMemoryInfo(handle, self.c.byref(counters), counters.cb):
                return int(counters.WorkingSetSize)
            return None
        finally:
            self.k.CloseHandle(handle)

    def procs(self) -> Dict[int, Tuple[str, float]]:
        found: Dict[int, Tuple[str, float]] = {}
        ppids: Dict[int, int] = {}
        names: Dict[int, str] = {}
        snap = self.k.CreateToolhelp32Snapshot(0x2, 0)
        if not snap or snap == self.c.c_void_p(-1).value:
            raise OSError("snapshot")
        try:
            entry = self.PROCENTRY()
            entry.dwSize = self.c.sizeof(self.PROCENTRY)
            ok = self.k.Process32FirstW(snap, self.c.byref(entry))
            while ok:
                pid = int(entry.th32ProcessID)
                if pid:
                    ppids[pid] = int(entry.th32ParentProcessID)
                    names[pid] = entry.szExeFile
                    handle = self.k.OpenProcess(0x1000, False, pid)
                    if handle:
                        try:
                            a, b, kernel, user = self.FILETIME(), self.FILETIME(), self.FILETIME(), self.FILETIME()
                            if self.k.GetProcessTimes(handle, self.c.byref(a), self.c.byref(b), self.c.byref(kernel), self.c.byref(user)):
                                found[pid] = (entry.szExeFile, (self._t(kernel) + self._t(user)) / 1e7)
                        finally:
                            self.k.CloseHandle(handle)
                ok = self.k.Process32NextW(snap, self.c.byref(entry))
        finally:
            self.k.CloseHandle(snap)
        self.ppids, self.last_names = ppids, names
        return found


class _Mac:
    def __init__(self) -> None:
        import ctypes
        import ctypes.util

        self.c = ctypes
        self.lib = ctypes.CDLL(ctypes.util.find_library("System") or "/usr/lib/libSystem.dylib", use_errno=True)
        self.lib.mach_host_self.restype = ctypes.c_uint32
        self.host = self.lib.mach_host_self()
        self.lib.proc_pidinfo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int]
        self.lib.proc_name.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
        self.lib.proc_listallpids.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.rsses: Dict[int, int] = {}  # pid -> resident bytes from the scan below (PROC_PIDTASKINFO's pti_resident_size: the call `procs` makes anyway)
        self.last_names: Dict[int, str] = {}
        info = (ctypes.c_uint32 * 2)()
        self.scale = info[0] / info[1] if self.lib.mach_timebase_info(info) == 0 and info[1] else 1.0

    def sysctl(self, name: str) -> int:
        value = self.c.c_uint64(0)
        length = self.c.c_size_t(8)
        if self.lib.sysctlbyname(name.encode(), self.c.byref(value), self.c.byref(length), None, 0) != 0:
            raise OSError(name)
        return int(value.value)

    def cpu(self) -> Tuple[float, float]:
        ticks = (self.c.c_uint32 * 4)()
        count = self.c.c_uint32(4)
        if self.lib.host_statistics(self.host, 3, ticks, self.c.byref(count)) != 0:
            raise OSError("host_statistics")
        return float(ticks[2]), float(sum(ticks))

    def memory(self) -> Tuple[int, int]:
        total, page = self.sysctl("hw.memsize"), self.sysctl("hw.pagesize")
        buf = (self.c.c_uint32 * 38)()
        count = self.c.c_uint32(38)
        if self.lib.host_statistics64(self.host, 4, buf, self.c.byref(count)) != 0:
            raise OSError("host_statistics64")
        return total, min((buf[0] + buf[2] + buf[23]) * page, total)  # free + inactive + speculative pages

    def parent(self, pid: int) -> Optional[int]:
        """The parent of one process: PROC_PIDTBSDINFO (flavor 3, `struct proc_bsdinfo`, 136 bytes; pbi_ppid is its fifth 32-bit field). One call per pid asked, only for the few the walk needs."""
        info = (self.c.c_uint32 * 34)()
        if self.lib.proc_pidinfo(pid, 3, 0, info, self.c.sizeof(info)) != self.c.sizeof(info):
            return None
        return int(info[4])

    def rss(self, pid: int) -> Optional[int]:
        return self.rsses.get(pid)

    def procs(self) -> Dict[int, Tuple[str, float]]:
        pids = (self.c.c_int * 8192)()
        got = self.lib.proc_listallpids(pids, self.c.sizeof(pids))
        found: Dict[int, Tuple[str, float]] = {}
        rsses: Dict[int, int] = {}
        info = (self.c.c_uint64 * 12)()
        name = self.c.create_string_buffer(256)
        for pid in list(pids)[: max(got, 0)]:
            if pid <= 0 or self.lib.proc_pidinfo(pid, 4, 0, info, self.c.sizeof(info)) != self.c.sizeof(info) or self.lib.proc_name(pid, name, 256) <= 0:
                continue
            found[pid] = (name.value.decode("utf-8", "replace"), (info[2] + info[3]) * self.scale / 1e9)
            rsses[pid] = int(info[1])
        self.rsses = rsses
        self.last_names = {pid: item[0] for pid, item in found.items()}
        return found


class _Linux:
    def __init__(self) -> None:
        self.ppids: Dict[int, int] = {}
        self.rsses: Dict[int, int] = {}
        self.last_names: Dict[int, str] = {}

    def parent(self, pid: int) -> Optional[int]:
        return self.ppids.get(pid)

    def rss(self, pid: int) -> Optional[int]:
        return self.rsses.get(pid)

    def cpu(self) -> Tuple[float, float]:
        with open("/proc/stat", "r", encoding="utf-8") as handle:
            f = [float(x) for x in handle.readline().split()[1:]]
        return f[3] + (f[4] if len(f) > 4 else 0.0), sum(f[:8])

    def memory(self) -> Tuple[int, int]:
        values: Dict[str, int] = {}
        with open("/proc/meminfo", "r", encoding="utf-8") as handle:
            for line in handle:
                key, _, rest = line.partition(":")
                bits = rest.split()
                if bits and bits[0].isdigit():
                    values[key] = int(bits[0]) * 1024
        return values["MemTotal"], values.get("MemAvailable", values.get("MemFree", 0))

    def procs(self) -> Dict[int, Tuple[str, float]]:
        hertz = float(os.sysconf("SC_CLK_TCK") or 100)
        page = float(os.sysconf("SC_PAGE_SIZE") or 4096)
        found: Dict[int, Tuple[str, float]] = {}
        ppids: Dict[int, int] = {}
        rsses: Dict[int, int] = {}
        for entry in os.listdir("/proc"):
            if not entry.isdigit():
                continue
            try:
                with open(f"/proc/{entry}/stat", "r", encoding="utf-8", errors="replace") as handle:
                    head, _, tail = handle.read().rpartition(")")
                rest = tail.split()
                found[int(entry)] = (head.partition("(")[2], (float(rest[11]) + float(rest[12])) / hertz)
                ppids[int(entry)] = int(rest[1])
                rsses[int(entry)] = int(float(rest[21]) * page)
            except (OSError, ValueError, IndexError):
                continue
        self.ppids, self.rsses = ppids, rsses
        self.last_names = {pid: item[0] for pid, item in found.items()}
        return found


def busy_pct(a: Tuple[float, float], b: Tuple[float, float]) -> Optional[float]:
    total = b[1] - a[1]
    if total <= 0:
        return None
    return round(min(max((total - (b[0] - a[0])) / total * 100.0, 0.0), 100.0), 1)


def proc_shares(before: Dict[int, Tuple[str, float]], after: Dict[int, Tuple[str, float]], elapsed: float, cores: int) -> List[Dict[str, Any]]:
    """Per process: its CPU seconds between the readings as a share of the whole machine. A process that started inside the sample counts from zero;
    one that was there before but could not be read then is left out."""
    rows: List[Dict[str, Any]] = []
    if elapsed <= 0 or cores <= 0:
        return rows
    for pid, (name, used) in after.items():
        known = pid in before and before[pid][0] == name
        if not known and used > elapsed * cores:
            continue
        delta = max(used - (before[pid][1] if known else 0.0), 0.0)
        rows.append({"pid": pid, "name": name, "pct": delta / (elapsed * cores) * 100.0})
    return rows


def group_top(rows: List[Dict[str, Any]], board_pid: Optional[int], count: int = 3) -> List[Dict[str, Any]]:
    groups: Dict[str, float] = {}
    for row in rows:
        label = "看板(python)" if board_pid and row["pid"] == board_pid else row["name"]
        lower = label.lower()
        if "helper (plugin)" in lower or "extensionhost" in lower or lower in ("code.exe", "code - insiders.exe"):
            label = "VS Code " + label if "VS Code" not in label else label
        groups[label] = groups.get(label, 0.0) + row["pct"]
    ordered = sorted(groups.items(), key=lambda kv: (-kv[1], kv[0]))[:count]
    return [{"name": n, "pct": round(p, 1)} for n, p in ordered]


def is_browser(name: str) -> bool:
    """A browser process by its whole name (the Mac helpers by their app's name), never by a piece of it."""
    lower = name.strip().lower()
    return lower in BROWSER_EXACT or lower.startswith(BROWSER_HELPER_BASES)


def is_gpu_like(name: str) -> bool:
    return is_browser(name)


class ProcView:
    """One round's process table, read once and shared by M4 (busiest) and E1 (extension processes). `names`: pid -> name of every entry the reader could list.
    `parent` and `rss` ask the reader per pid (Windows: the snapshot's parent field and one GetProcessMemoryInfo; Mac: the resident size from the same scan, the parent by one
    proc_pidinfo call); each answer is kept for the round, so a pid is asked once. A parent is also kept from round to round in `memo` (owned by the caller, which drops the pids that
    left the table): a process keeps its parent, so in the steady state no parent is asked at all."""

    def __init__(self, names: Dict[int, str], parent: Callable[[int], Optional[int]], rss: Callable[[int], Optional[int]], memo: Optional[Dict[int, int]] = None) -> None:
        self.names = names
        self._parent, self._rss = parent, rss
        self._parents: Dict[int, int] = memo if memo is not None else {}
        self._missed: set = set()  # asked and not answered: not asked again in this round
        self._rsses: Dict[int, Optional[int]] = {}
        self.calls = 0  # system calls made for parents and sizes in this round (a number to look at in tests and in EVIDENCE)

    def alive(self, pid: int) -> bool:
        return pid in self.names

    def name(self, pid: int) -> str:
        return self.names.get(pid, "")

    def parent(self, pid: int) -> Optional[int]:
        if pid in self._parents:
            return self._parents[pid]
        if pid in self._missed:
            return None
        self.calls += 1
        found = _try(lambda: self._parent(pid))
        if found is None:
            self._missed.add(pid)
            return None
        self._parents[pid] = found
        return found

    def rss(self, pid: int) -> Optional[int]:
        if pid not in self._rsses:
            self.calls += 1
            self._rsses[pid] = _try(lambda: self._rss(pid))
        return self._rsses[pid]


class Machine:
    def __init__(self) -> None:
        self.reader: Any = None
        self.view: Optional[ProcView] = None  # the process table of the last sample: E1 uses it, it is not read a second time
        try:
            self.reader = _Win() if sys.platform == "win32" else _Mac() if sys.platform == "darwin" else _Linux()
        except Exception:  # noqa: BLE001 - the machine part is a helper
            self.reader = None
        self.cores = os.cpu_count() or 1
        self.prev: Optional[Tuple[float, Any, Any]] = None

    def _take(self) -> Optional[Tuple[float, Any, Any]]:
        if self.reader is None:
            return None
        cpu = _try(self.reader.cpu)
        procs = _try(self.reader.procs)
        return time.monotonic(), cpu, procs

    def view_of(self, procs: Any) -> Optional[ProcView]:
        """The table just read, as E1 asks it questions (no second read)."""
        if self.reader is None or procs is None:
            return None
        names = getattr(self.reader, "last_names", None) or {pid: item[0] for pid, item in procs.items()}
        return ProcView(names, self.reader.parent, self.reader.rss)

    def prime(self) -> None:
        self.prev = self._take()

    def sample(self, board_pid: Optional[int]) -> Dict[str, Any]:
        out: Dict[str, Any] = {"cpu": None, "mem": None, "top": None, "gpu": None}
        if self.reader is None:
            return out
        mem = _try(self.reader.memory)
        if mem and mem[0] > 0:
            out["mem"] = round((mem[0] - mem[1]) / mem[0] * 100.0, 1)
        now = self._take()
        prev, self.prev = self.prev, now
        self.view = None
        self.view = self.view_of(now[2]) if now else None
        if not prev or not now:
            return out
        if prev[1] and now[1]:
            out["cpu"] = busy_pct(prev[1], now[1])
        if prev[2] is not None and now[2] is not None:
            rows = proc_shares(prev[2], now[2], now[0] - prev[0], self.cores)
            out["top"] = group_top(rows, board_pid)
            gpu = [r["pct"] for r in rows if is_gpu_like(r["name"])]
            out["gpu"] = round(max(gpu), 1) if gpu else 0.0  # the busiest single browser or GPU process (a Windows name cannot tell "GPU" apart)
        return out


def _try(call: Callable[[], Any]) -> Any:
    try:
        return call()
    except Exception:  # noqa: BLE001
        return None


class Probe:
    """How long it takes to start a process: `python -S -c pass`, timed, at most once in PROBE_EVERY_S. The only process this script starts."""

    def __init__(self, cost: Cost) -> None:
        self.last_at = -1e9
        self.value: Optional[float] = None
        self.cost = cost

    def maybe(self, now: float) -> None:
        if now - self.last_at < PROBE_EVERY_S:
            return
        self.last_at = now
        began = time.perf_counter()
        try:
            self.cost.procs += 1
            result = subprocess.run([sys.executable, "-S", "-c", "pass"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
            if result.returncode == 0:
                self.value = time.perf_counter() - began
        except (OSError, subprocess.SubprocessError):
            pass


# --- the board ------------------------------------------------------------------------------------------------------------------------------------------
def is_timeout(error: BaseException) -> bool:
    """A wait that ran out (a busy board), not a refused connection (no board)."""
    if isinstance(error, (socket.timeout, TimeoutError)):
        return True
    reason = getattr(error, "reason", None)
    return isinstance(reason, (socket.timeout, TimeoutError))


class Board:
    """Finds the board of this folder and reads its meter once a round. State: absent / other / busy / nometer / off / ok.
    A board that does not answer within BOARD_WAIT_S is busy, not absent: it stays identified (no second /api/status) and no rule speaks of it."""

    def __init__(self, root: Path, cost: Cost) -> None:
        self.root = root
        self.cost = cost
        self.port_file = root / ".harness" / "runtime" / "board-serve.json"
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # a company proxy must not see (or break) a call to this computer
        self.ident: Optional[Tuple[int, float]] = None  # (port, file mtime) of the board last identified
        self.mine = False
        self.status: Dict[str, Any] = {}
        self.pid: Optional[int] = None
        self.epoch: Optional[str] = None
        self.uptime = 0.0
        self.restarted = False
        self.last_tasks: Optional[int] = None

    def _ask(self, port: int, path: str) -> Any:
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=b"{}", method="POST",
                                     headers={"X-Harness-Board": "1", "X-Harness-Probe": "1", "Content-Type": "application/json"})
        self.cost.requests += 1
        with self.opener.open(req, timeout=BOARD_WAIT_S) as answer:
            body = answer.read(4 * 1024 * 1024)
        self.cost.bytes += len(body)
        return json.loads(body.decode("utf-8", "replace"))

    def poll(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {"state": "absent", "rows": [], "hub": None, "status": {}, "version": "", "restarted": False}
        try:
            st = self.port_file.stat()
            info = json.loads(self.port_file.read_text(encoding="utf-8"))
            port = int(info["port"])
            self.pid = int(info["pid"]) if isinstance(info.get("pid"), int) else None
        except (OSError, ValueError, KeyError, TypeError):
            self.ident, self.mine, self.pid = None, False, None
            return out
        if self.ident != (port, st.st_mtime):  # a new port file: ask which folder this board serves (once)
            self.mine = False
            try:
                status = self._ask(port, "/api/status")
                theirs = str(status.get("root") or "") if isinstance(status, dict) else ""
                self.mine = bool(theirs) and Path(theirs).resolve() == self.root.resolve()
                self.status = status if isinstance(status, dict) else {}
                self.ident = (port, st.st_mtime)
            except (OSError, ValueError) as error:
                self.ident = None  # not identified: ask again next round (one /api/status a round at most)
                out["state"] = "busy" if is_timeout(error) else "absent"
                return out
        if not self.mine:
            out["state"] = "other"
            return out
        out["status"] = self.status
        out["version"] = str(self.status.get("started") or "").split(" (")[0]
        try:
            found = self._ask(port, "/api/meter")
        except urllib.error.HTTPError:
            out["state"] = "nometer"  # an older board has no such path
            return out
        except (OSError, ValueError) as error:
            if is_timeout(error):
                out["state"] = "busy"  # it is there and slow: keep it identified, do not ask /api/status again
                return out
            out["state"] = "absent"
            self.ident = None
            return out
        result = found.get("result") if isinstance(found, dict) else None
        if not isinstance(result, dict) or not isinstance(result.get("rows"), list):
            out["state"] = "nometer"
            return out
        if not result.get("on"):
            out["state"] = "off"
            return out
        hub = found.get("hub") if isinstance(found.get("hub"), dict) else None
        epoch = hub.get("epoch") if hub else None
        uptime = float(result.get("uptime_s") or 0.0)
        self.restarted = (self.epoch is not None and epoch != self.epoch) or uptime + 1.0 < self.uptime
        self.epoch, self.uptime = epoch, uptime
        out.update({"state": "ok", "rows": [r for r in result["rows"] if isinstance(r, dict)], "hub": hub, "restarted": self.restarted})
        return out


class MaxTrack:
    """The meter's `max_ms` is since the start. A row's worst of the last minute is its max when that grew inside the minute, else None."""

    def __init__(self) -> None:
        self.hist: Deque[Tuple[float, Dict[str, float]]] = deque()

    def reset(self) -> None:
        self.hist.clear()

    def update(self, now: float, rows: List[Dict[str, Any]]) -> Dict[str, float]:
        cur = {str(r.get("name")): float(r.get("max_ms") or 0.0) for r in rows}
        while len(self.hist) > 1 and now - self.hist[1][0] >= WINDOW_S:
            self.hist.popleft()
        ref = self.hist[0][1] if self.hist and now - self.hist[0][0] >= 20 else None
        self.hist.append((now, cur))
        if ref is None:
            return {}
        return {name: m for name, m in cur.items() if m > ref.get(name, 0.0)}


def min1(row: Any) -> Tuple[float, float]:
    """(n, wall_ms) of a meter row's last minute; a row without `min1` (or with a bad one) counts as 0 for that minute."""
    one = row.get("min1") if isinstance(row, dict) else None
    if not isinstance(one, dict):
        return 0.0, 0.0
    out = []
    for key in ("n", "wall_ms"):
        x = one.get(key)
        out.append(float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else 0.0)
    return out[0], out[1]


class MeterView:
    def __init__(self, rows: List[Dict[str, Any]]) -> None:
        self.r = {str(x.get("name")): x for x in rows}

    def has(self, name: str) -> bool:
        return name in self.r

    def n1(self, name: str) -> Optional[float]:
        row = self.r.get(name)
        return min1(row)[0] if row is not None else None

    def wall1(self, name: str) -> Optional[float]:
        row = self.r.get(name)
        return min1(row)[1] if row is not None else None

    def avg1(self, name: str) -> Optional[float]:
        n, wall = self.n1(name), self.wall1(name)
        return wall / n if n else None

    def prefix(self, start: str) -> List[Dict[str, Any]]:
        return [row for name, row in self.r.items() if name.startswith(start)]

    def any_new(self) -> bool:
        return any(name.startswith(NEW_GEN) for name in self.r)

    def any_base(self) -> bool:
        return any(name.startswith(BASE_GEN) for name in self.r)


# --- metrics ---------------------------------------------------------------------------------------------------------------------------------------------
def dormant_of(hub: Optional[Dict[str, Any]], mv: "MeterView") -> Optional[float]:
    """How many open tasks rest (their chat let go, their files watched rarely). The engine reports it from a later step on: a number `dormant` in the hub block, or the `last` of a
    meter row `hub.dormant`. Until then None."""
    for value in (hub.get("dormant") if hub else None, (mv.r.get("hub.dormant") or {}).get("last")):
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
            return float(value)
    return None


class Snap:
    """Everything one round read."""

    def __init__(self) -> None:
        self.now = time.time()
        self.board: Dict[str, Any] = {"state": "absent", "rows": [], "hub": None, "status": {}, "version": ""}
        self.machine: Dict[str, Any] = {}
        self.probe_s: Optional[float] = None
        self.hook_rows: List[Dict[str, Any]] = []
        self.hook_exists = False
        self.cop = False
        self.cop_vals: Dict[str, List[float]] = {}
        self.c3: Optional[float] = None
        self.sessions_hour = 0
        self.open_tasks: Optional[int] = None  # open and not paused: the tasks the board watches
        self.paused_tasks: Optional[int] = None
        self.worst: Dict[str, float] = {}
        self.ext: Optional[Dict[str, Any]] = None  # E1: the extension processes (None: not looked at, e.g. a made-up snapshot)
        self.starts: Optional[Dict[str, Any]] = None  # S1: the new tasks that have not started (None: not looked at)


def compute(s: Snap) -> Tuple[Dict[str, Optional[float]], Dict[str, str], Dict[str, Any]]:
    """(values, unavailable, extra). `values`: numbers only (the record file takes them). `unavailable`: code -> why there is no number:
    board (no board), ver (this version has no such row), nolog, nocop, nomach. `extra`: texts for the screen (not recorded)."""
    v: Dict[str, Optional[float]] = {}
    un: Dict[str, str] = {}
    ex: Dict[str, Any] = {"slow": []}
    # machine
    m = s.machine
    v["M1"], v["M2"], v["M3"] = m.get("cpu"), m.get("mem"), s.probe_s
    ex["top"] = m.get("top")
    v["F4"] = m.get("gpu")
    for code, key in (("M1", "cpu"), ("M2", "mem"), ("M4", "top"), ("F4", "gpu")):
        if m.get(key) is None:
            un[code] = "nomach"
    # hook log
    rows = s.hook_rows
    pre = [r for r in rows if r["event"] == "PreToolUse"]
    post = [r for r in rows if r["event"] == "PostToolUse"]
    prompt = [r for r in rows if r["event"] == "UserPromptSubmit"]
    v["H1_n"] = float(len(pre))
    v["H1_med"], v["H1_max"] = med([r["ms"] for r in pre]), (max(r["ms"] for r in pre) if pre else None)
    v["H1_over"] = float(sum(1 for r in pre if r["ms"] > H1_MAX_MS))  # rows over the worst-case limit: one alone is an outlier, not a jam
    v["H1_post"], v["H1_prompt"] = med([r["ms"] for r in post]), med([r["ms"] for r in prompt])
    waits = [r["t"].get("queue", 0.0) + r["t"].get("lock_wait", 0.0) for r in pre if "queue" in r["t"] or "lock_wait" in r["t"]]
    holds = [r["t"]["lock_hold"] for r in pre if "lock_hold" in r["t"]]
    pres = [r["t"]["pre"] for r in pre if "pre" in r["t"]]
    vias = [r["via"] for r in pre if r["via"]]
    v["H2"], v["H3"], v["H4"] = med(waits), med(holds), med(pres)
    # Where one call's wait goes (rows that have `since` and `pre`). `ms` is measured from the start of the judgment and already holds lock_wait and lock_hold;
    # `queue` is outside it. So: start = pre; wait = queue + lock_wait; judge = ms - lock_wait (the judgment itself, lock hold included);
    # before the judgment = since - pre - queue - ms (connecting, the service taking it), never below 0. The four add up to `since`.
    segs = [r for r in pre if "since" in r["t"] and "pre" in r["t"]]
    if segs:
        def before(r):
            return max(0.0, r["t"]["since"] - r["t"]["pre"] - r["t"].get("queue", 0.0) - r["judge_ms"])

        def judge(r):
            return max(0.0, r["judge_ms"] - r["t"].get("lock_wait", 0.0))
        v["Hs_start"] = med([r["t"]["pre"] for r in segs])
        v["Hs_before"] = med([before(r) for r in segs])
        v["Hs_wait"] = med([r["t"].get("queue", 0.0) + r["t"].get("lock_wait", 0.0) for r in segs])
        v["Hs_judge"] = med([judge(r) for r in segs])
        v["Hs_hold"] = med([r["t"].get("lock_hold", 0.0) for r in segs])
        v["Hs_integrity"] = med([r["t"].get("integrity", 0.0) for r in segs])
        v["Hs_cpu"] = med([r["t"].get("cpu", 0.0) for r in segs])
    v["H5"] = (sum(1 for x in vias if x == "local") / len(vias) * 100.0) if vias else None
    v["H5_n"] = float(sum(1 for x in vias if x == "local")) if vias else None
    v["H7"] = float(len({r["sid"] for r in rows}))
    if not s.hook_exists:
        for code in ("H1", "H2", "H3", "H4", "H5", "H7"):
            un[code] = "nolog"
    else:
        for code, have in (("H2", waits), ("H3", holds), ("H4", pres), ("H5", vias)):
            if not have and pre:
                un[code] = "ver"  # rows came, but without this field
    # Copilot
    if not s.cop:
        for code in ("C1", "C2", "C3"):
            un[code] = "nocop"
    v["C1"] = med(s.cop_vals.get("model", [])) if s.cop else None
    v["C1_first"] = med(s.cop_vals.get("first", [])) if s.cop else None
    v["C2"] = med(s.cop_vals.get("tool", [])) if s.cop else None
    v["C3"] = s.c3
    # board
    state = s.board["state"]
    tasks: Optional[float] = None
    if state != "ok":
        reason = "board" if state in ("absent", "other") else "busy" if state == "busy" else "ver"
        for code in ("B1", "B2", "B3", "B4", "B5", "B6", "B7", "B8", "F1", "F2", "F3", "F5", "A1", "A2", "A3", "H6"):
            un[code] = reason
    else:
        mv = MeterView(s.board["rows"])
        hub = s.board.get("hub")
        gen = mv.any_new()
        gone_base = "notyet" if mv.any_base() else "ver"  # the board has rows of the base generation, only not this one yet / has none at all
        gone_new = "notyet" if gen else "ver"
        # B1: the one-minute average of every request that is not held open and not ours; the worst is the row's max when it grew in the minute
        n_all = wall_all = 0.0
        slow: List[Tuple[str, float, float]] = []
        for name, row in mv.r.items():
            if not name.startswith("http ") or name in LONG_REQUESTS or name in OWN_REQUESTS:
                continue
            n, wall = min1(row)
            if n <= 0:
                continue
            n_all += n
            wall_all += wall
            slow.append((name.replace("http POST ", "").replace("http GET ", "GET "), wall / n, s.worst.get(name, wall / n)))
        v["B1_avg"] = wall_all / n_all if n_all else None
        v["B1_n"] = n_all
        v["B1_worst"] = max((w for _, _, w in slow), default=None)
        ex["slow"] = sorted(slow, key=lambda x: -max(x[1], x[2]))[:3]
        # B2
        v["B2"] = mv.n1(ROWS["fc_stat"])
        if v["B2"] is None:
            un["B2"] = gone_base
        stat_row = mv.r.get(ROWS["fc_stat"])
        total = stat_row.get("n") if isinstance(stat_row, dict) else None
        v["B2_total"] = float(total) if isinstance(total, (int, float)) and not isinstance(total, bool) else None  # every file check since the board started
        # the board's first read of every task folder (closed tasks too) after it started: most of all its file checks fall into one minute (2026-12-01: 101,740 at 15:50, 200-360 a minute after)
        v["B2_start"] = 1.0 if v["B2"] and v["B2_total"] and v["B2"] >= START_SHARE * v["B2_total"] else 0.0
        hit, miss = mv.n1(ROWS["fc_hit"]), mv.n1(ROWS["fc_miss"])
        v["B2_hit"] = (hit / (hit + miss) * 100.0) if hit is not None and miss is not None and hit + miss > 0 else None
        # B3
        for key, row in (("full", "build_full"), ("part", "build_part"), ("light", "build_light")):
            v[f"B3_{key}"] = mv.n1(ROWS[row]) or 0.0
            v[f"B3_{key}_s"] = (mv.avg1(ROWS[row]) / 1000.0) if mv.avg1(ROWS[row]) is not None else None
        if not hub and not mv.has("hub.build"):
            un["B3"] = gone_base
        # B4, B7
        scan = hub.get("scan") if hub else None
        looks = hub.get("looks") if hub else None
        v["B4_every_min"] = (float(scan["every_s"]) / 60.0) if isinstance(scan, dict) and "every_s" in scan else None
        v["B4_diffs"] = float(scan.get("diffs", 0)) if isinstance(scan, dict) else None
        if not isinstance(scan, dict):
            un["B4"] = "ver"
        v["B7_pages"] = float(looks.get("pages", 0)) if isinstance(looks, dict) else None
        v["B7_front"] = float(looks.get("in_front", 0)) if isinstance(looks, dict) else None
        if not isinstance(looks, dict):
            un["B7"] = "ver"
        rows_all = float(hub["rows"]) if hub and isinstance(hub.get("rows"), int) else None
        v["tasks_all"] = rows_all  # every row of the board, closed tasks too
        tasks = float(s.open_tasks) if s.open_tasks is not None else rows_all  # open and not paused, from the task folders; the rows when there is no tasks folder
        v["tasks_paused"] = float(s.paused_tasks) if s.paused_tasks is not None else None
        v["tasks"] = tasks
        v["tasks_dormant"] = dormant_of(hub, mv)  # None until the engine reports it (a later step): the header leaves the part out
        # B9: who is checking files, the meter's `fs.<bucket>` rows (1.9.2; an older board has none)
        buckets = {name[3:]: min1(row)[0] for name, row in mv.r.items() if name.startswith("fs.")}
        if buckets:
            order = [key for key, _ in FS_BUCKETS if key in buckets] + sorted(k for k in buckets if k not in dict(FS_BUCKETS))
            ex["fs"] = [(key, buckets[key]) for key in order]
            v["B9"] = float(sum(buckets.values()))
            for key, n in buckets.items():
                v[f"B9_{key}"] = n
        # B5, B6
        v["B5"] = (mv.n1(ROWS["missed"]) or 0.0) if (hub or mv.has("hub.touch")) else None
        if v["B5"] is None:
            un["B5"] = gone_base
        bg = [(name, mv.n1(name)) for name in ROWS["bg"] if mv.has(name)]
        v["B6_max"] = max((n for _, n in bg if n is not None), default=None)
        if not bg:
            un["B6"] = gone_base
        same, new = mv.n1(ROWS["part_same"]), mv.n1(ROWS["part_new"])
        v["B8"] = (same / (same + new) * 100.0) if same is not None and new is not None and same + new > 0 else None
        # F, A, H6: the newer rows
        if not gen:
            for code in ("F1", "F2", "F3", "A1", "A2", "A3", "H6"):
                un[code] = gone_new
        else:
            if isinstance(looks, dict) and not looks.get("pages") and not mv.has(ROWS["stream_open"]):
                for code in ("F1", "F2", "F3"):
                    un[code] = "nopage"
            v["F1_n"] = mv.n1(ROWS["longtask"]) or 0.0
            v["F1_max"] = s.worst.get(ROWS["longtask_max"], 0.0)
            v["F2"] = mv.avg1(ROWS["lag"])
            v["F3"] = (mv.n1(ROWS["stream_poll"]) or 0.0)
            v["F3_open"] = mv.n1(ROWS["stream_open"]) or 0.0
            v["A1_avg"] = mv.avg1(ROWS["acts_done"])
            v["A1_max"] = s.worst.get(ROWS["acts_done"])
            v["A1_n"] = mv.n1(ROWS["acts_done"]) or 0.0
            v["A2"] = mv.n1(ROWS["acts_failed"]) or 0.0
            v["A3"] = mv.n1(ROWS["acts_fallback"]) or 0.0
            v["H6_late"] = mv.n1(ROWS["hs_late"]) or 0.0
            v["H6_refused"] = float(sum(min1(r)[0] for r in mv.prefix(ROWS["hs_refused"])))
            v["H6_busy"] = mv.n1(ROWS["hs_busy"]) or 0.0
            v["H6_queue"] = mv.avg1(ROWS["hs_queue"])
        # F5: pages that exist but none in front, and requests still going up
        if isinstance(looks, dict):
            if looks.get("pages") and not looks.get("in_front"):
                v["F5"] = float(sum(min1(row)[0] for name, row in mv.r.items() if name.startswith("http ") and name not in OWN_REQUESTS and name not in LONG_REQUESTS))
            else:
                v["F5"] = 0.0
        else:
            un["F5"] = "ver"
    ex["fs"] = ex.get("fs")  # None: no `fs.` rows (the screen says so by the board's state)
    ext = s.ext
    ex["ext"] = ext
    if ext is not None and ext["state"] == "ok":
        v["E1_n"], v["E1_mb"] = float(ext["n"]), round(ext["mb"], 1)
        v["E1_letgo"], v["E1_stray"], v["E1_over"], v["E1_over_max"] = float(ext["letgo"]), float(ext["stray"]), float(ext["over"]), float(ext["over_max"])
    ex["starts"] = s.starts
    if s.starts is not None:
        v["S1"] = float(len(s.starts["rows"]))
    if tasks is None:
        tasks = float(max(s.sessions_hour, 0))
    v["tasks_used"] = tasks
    v["b2_limit"] = B2_PER_TASK_MIN * max(1.0, tasks)  # the file-check limit scales with the open tasks
    return v, un, ex


# --- rules -----------------------------------------------------------------------------------------------------------------------------------------------
class Rule:
    def __init__(self, rid: str, name: str, codes: str, check: Callable[[Dict[str, Optional[float]], Dict[str, Any]], Optional[Tuple[str, str, str]]],
                 symptom: str, cause: str, fix: str, how: str, cause_fn: Optional[Callable[[Dict[str, Any], Dict[str, Any]], str]] = None) -> None:
        self.id, self.name, self.codes, self.check = rid, name, codes, check
        self.symptom, self.cause, self.fix, self.how = symptom, cause, fix, how
        self.cause_fn = cause_fn  # a cause that depends on which numbers are there (no cause is stated from a missing number)

    def cause_for(self, v: Dict[str, Any], c: Dict[str, Any]) -> str:
        return self.cause_fn(v, c) if self.cause_fn else self.cause


def gap(c: Dict[str, Any]) -> str:
    """What stands in place of a number that is missing: why it is missing."""
    state = c.get("state")
    if state == "busy":
        return "看板忙"
    if state in ("absent", "other"):
        return "看板没开"
    return "这一版没有"


def nf(x: Optional[float], c: Dict[str, Any], fmt: Callable[[Optional[float]], str] = fn) -> str:
    """A number, or the reason there is none; never a bare dash."""
    return fmt(x) if x is not None else gap(c)


def _h1_sev(v: Dict[str, Optional[float]]) -> Optional[str]:
    """None: not slow. "!": slow by the worst call only (one outlier, or two). "!!": the median is over the limit, or at least 3 calls in the minute are over the worst-case limit."""
    med_slow = v.get("H1_med") is not None and v["H1_med"] > H1_MED_MS  # type: ignore[operator]
    max_slow = v.get("H1_max") is not None and v["H1_max"] > H1_MAX_MS  # type: ignore[operator]
    if med_slow or (max_slow and (v.get("H1_over") or 0.0) >= 3):
        return "!!"
    return "!" if max_slow else None


def _b1_slow(v: Dict[str, Optional[float]]) -> bool:
    return (v.get("B1_avg") or 0.0) > B1_AVG_MS or (v.get("B1_worst") or 0.0) > B1_MAX_MS


def _gt(x: Optional[float], limit: float) -> bool:
    return x is not None and x > limit


SEG_NAMES = {"Hs_start": "起进程", "Hs_before": "到判断前", "Hs_wait": "排队", "Hs_judge": "判断"}


def _hook_top(v: Dict[str, Any]) -> Optional[str]:
    """The largest part of a slow hook call's wait (segment key), or None when the rows have no parts (an older version)."""
    found = {key: v.get(key) for key in SEG_NAMES if v.get(key) is not None}
    return max(found, key=lambda key: found[key]) if found else None


def _hook_line(v: Dict[str, Any]) -> str:
    head = f"PreToolUse 中位 {fs(v['H1_med'])}，最坏 {fs(v['H1_max'])}（{v['H1_n']:.0f} 次" + (f"，超 {fs(H1_MAX_MS)} 的 {v['H1_over']:.0f} 次" if v.get("H1_over") else "") + "）"
    if _hook_top(v) is None:
        return head
    judge = f"判断 {fs(v.get('Hs_judge'))}（含持锁 {fs(v.get('Hs_hold'))}，完整性 {fs(v.get('Hs_integrity'))}，CPU {fs(v.get('Hs_cpu'))}）"
    return f"{head}\n起进程 {fs(v.get('Hs_start'))}｜到判断前 {fs(v.get('Hs_before'))}｜排队 {fs(v.get('Hs_wait'))}｜{judge}"


def _hook_slow_by(v: Dict[str, Any], key: str) -> Optional[Tuple[str, str, str]]:
    sev = _h1_sev(v)
    if sev and _hook_top(v) == key:
        return sev, _hook_line(v), f"正常 中位 < {fs(H1_MED_MS)}"
    return None


def r0(v: Dict[str, Any], c: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
    """A slow hook is always told, also when this version's log has no parts to say why."""
    sev = _h1_sev(v)
    if sev and _hook_top(v) is None:
        return sev, _hook_line(v) + "（这一版的 hook 日志没有分段）", f"正常 中位 < {fs(H1_MED_MS)}"
    return None


def r1(v: Dict[str, Any], c: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
    return _hook_slow_by(v, "Hs_wait")


def r2(v: Dict[str, Any], c: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
    return _hook_slow_by(v, "Hs_start")


def r3(v: Dict[str, Any], c: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
    return _hook_slow_by(v, "Hs_judge")


def r16(v: Dict[str, Any], c: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
    return _hook_slow_by(v, "Hs_before")


def r4(v: Dict[str, Any], c: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
    if _gt(v.get("H5"), H5_PCT):
        late = v.get("H6_late")
        return ("!!" if v["H5"] > 30 else "!"), f"自己判 {v['H5']:.0f}%（{v.get('H5_n') or 0:.0f} 次），晚了放行 {nf(late, c)}", f"正常 < {H5_PCT:.0f}%"
    return None


def r4_cause(v: Dict[str, Any], c: Dict[str, Any]) -> str:
    late = v.get("H6_late")
    if late is None:
        return f"屏上看不出是没起还是答晚了（{gap(c)} H6）"
    if late > 0:
        return "判断服务答晚了，hook 自己判（晚了放行 > 0）"
    return "判断服务没起或连不上（没有晚了放行）"


def r5(v: Dict[str, Any], c: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
    if _gt(v.get("B2"), v["b2_limit"]) and not v.get("B2_start"):  # the first read after a start is told on the normal line, not as a fault
        return ("!!" if v["B2"] > 2 * v["b2_limit"] else "!"), f"文件检查 {fn(v['B2'])}/分（{v['tasks_used']:.0f} 个开着没暂停的任务）", f"正常 < {fn(v['b2_limit'])}"
    return None


def r6(v: Dict[str, Any], c: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
    each = v.get("B3_full_s")
    if _gt(v.get("B3_full"), B3_FULL_PER_MIN) and (each is None or each * v["B3_full"] >= B3_FULL_COST_S):  # many cheap rebuilds cost nothing: only rebuilds that add up to time count
        return "!", f"全量重算 {v['B3_full']:.0f} 次/分，每次 {each:.1f} s" if each is not None else f"全量重算 {v['B3_full']:.0f} 次/分", f"正常 < {B3_FULL_PER_MIN:.0f} 次/分"
    return None


def r7(v: Dict[str, Any], c: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
    if _gt(v.get("B5"), B5_PER_MIN):
        return "!", f"漏的通知 {v['B5']:.0f} 次/分，自己判 H5 {nf(v.get('H5'), c, lambda x: f'{x:.0f}%')}", f"正常 < {B5_PER_MIN:.0f} 次/分"
    return None


def r8(v: Dict[str, Any], c: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
    if _b1_slow(v):
        top = "，".join(f"{n} {fs(a)}" for n, a, _ in c.get("slow", [])[:2])
        return "!", f"接口平均 {nf(v.get('B1_avg'), c, fs)}，最慢 {nf(v.get('B1_worst'), c, fs)}" + (f"：{top}" if top else ""), f"正常 < {fs(B1_AVG_MS)}，最坏 < {fs(B1_MAX_MS)}"
    return None


def r9(v: Dict[str, Any], c: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
    if _gt(v.get("F5"), 0):
        return "!", f"没有页面在前台，1 分钟内仍有 {v['F5']:.0f} 个请求", "正常 0"
    return None


def r10(v: Dict[str, Any], c: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
    if (_gt(v.get("F1_n"), F1_PER_MIN) or _gt(v.get("F1_max"), F1_MAX_MS) or _gt(v.get("F4"), F4_PCT)) and not _b1_slow(v):
        return ("!", f"长任务 {nf(v.get('F1_n'), c)} 次，最长 {nf(v.get('F1_max'), c, fs)}，浏览器最忙 F4 {nf(v.get('F4'), c, lambda x: f'{x:.0f}%')}",
                f"正常 <= {F1_PER_MIN:.0f} 次/分，< {fs(F1_MAX_MS)}，F4 < {F4_PCT:.0f}%")
    return None


def r11(v: Dict[str, Any], c: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
    if _gt(v.get("F2"), F2_MS):
        return "!", f"推送晚到 {fs(v['F2'])}，断流/改轮询 F3 {nf(v.get('F3'), c)} 次", f"正常 < {fs(F2_MS)}"
    return None


def r12(v: Dict[str, Any], c: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
    if _gt(v.get("A1_avg"), A1_AVG_MS):
        return "!", f"动作平均 {fs(v['A1_avg'])}（{v.get('A1_n') or 0:.0f} 次），失败 {nf(v.get('A2'), c)}，回落 {nf(v.get('A3'), c)}", f"正常 < {fs(A1_AVG_MS)}"
    return None


def r13(v: Dict[str, Any], c: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
    if _gt(v.get("M1"), M1_RULE_PCT) or _gt(v.get("M2"), M2_RULE_PCT):
        tops = (c.get("top") or [])[:3]
        names = "，".join(f"{t['name'][:14]} {t['pct']:.0f}%" for t in tops)
        total = sum(t["pct"] for t in tops)
        spread = "，其余分散" if v.get("M1") is None or total < 0.8 * v["M1"] else ""  # the busy CPU is not explained by the three
        who = f"最忙：{names}（前三名合计 {total:.0f}%{spread}）" if tops else "最忙：没读到进程表"
        cpu = f"{v['M1']:.0f}%" if v.get("M1") is not None else "没读到"
        mem = f"{v['M2']:.0f}%" if v.get("M2") is not None else "没读到"
        return "!!", f"CPU {cpu}，内存 {mem}；{who}", f"正常 CPU < {M1_PCT:.0f}%，内存 < {M2_PCT:.0f}%"
    return None


def r14(v: Dict[str, Any], c: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
    if _gt(v.get("C1_first"), C1_RULE_S * 1000):
        return "!", f"模型首字 {fs(v['C1_first'])}，一次调用 {nf(v.get('C1'), c, fs)}", f"正常 < {C1_FIRST_S:.0f} s"
    return None


def r17(v: Dict[str, Any], c: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
    """An extension the board let go (nobody wants its chat) still alive after 10 minutes: the host should have released it (about 50 MB each)."""
    if _gt(v.get("E1_over"), 0.0):
        return "!", f"{v['E1_over']:.0f} 个已放掉的扩展活过 {EXT_OVER_S / 60:.0f} 分钟（最久 {v.get('E1_over_max') or 0:.0f} 分）", "正常 0 个"
    return None


def r15(v: Dict[str, Any], c: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
    """Never for a busy board: busy is not absent."""
    state = c.get("state")
    if state == "absent":
        return "!", "看板没开（读不到这个文件夹的看板）", "正常 hub 核心在跑"
    if state == "other":
        return "!", "端口上的看板是别的文件夹的", "正常 hub 核心在跑"
    if state in ("nometer", "off"):
        return "!", "看板在，但没有计量（旧版或没开）", "正常 hub 核心在跑"
    if state == "ok" and not c.get("hub"):
        return "!", "看板在，但不是 hub 核心（classic）", "正常 hub 核心在跑"
    return None


RULES: List[Rule] = [
    Rule("R0", "hook 慢", "H1", r0, "agent 每次调工具都要等", "说不清是哪一段（这一版的日志没有分段）", "升级后再看；hook 并发、hook 扩展", "--detail H1"),
    Rule("R1", "hook 排队", "H1+H2", r1, "agent 每次调工具都要等，最大的一段是排队", "判断窗口或状态锁被占着", "hook 并发（并排判断、乐观状态、忙时只放行读）", "--detail H2；H3 看谁持锁久"),
    Rule("R2", "hook 起得慢", "H1+H4", r2, "agent 每次调工具都要等，最大的一段是起进程", "起进程慢（安全软件、机器忙）", "hook 扩展（hook 放进 extension，16 ms 对 0.6 s）", "看 M3、M1；--detail H4"),
    Rule("R3", "判断慢", "H1+B2", r3, "agent 每次调工具都要等，最大的一段是判断", "CPU 小、时间长：在等文件（文件操作慢或道满了）；完整性占大头：完整性核对慢", "1.9 步骤 44、45、46、47；hook 提速（完整性核对）", "--detail H1 看完整性和 CPU；--detail B2；M1"),
    Rule("R16", "到判断前慢", "H1+H6", r16, "agent 每次调工具都要等，最大的一段在起进程之后、判断之前", "hook 进程连上判断服务、服务接手慢（服务忙、机器忙）", "hook 并发；hook 扩展", "--detail H6 看忙不忙；M1"),
    Rule("R4", "自己判多", "H5", r4, "有的调用慢很多，看板晚知道", "判断服务没起、答晚了", "判断服务（1.8.56 F 项）、hook 并发", "看 H6 晚了放行；看板日志", r4_cause),
    Rule("R5", "文件检查多", "B2", r5, "看板和 hook 一起变慢", "任务多、文件多；看谁在看", "1.9 步骤 44、46、47、48（少看文件）", "--detail B2：http 路径、bg.*、hub.watch 分组"),
    Rule("R6", "全量重算多", "B3", r6, "一个变化等很久才到各处", "有不点名的告知（「全部」），或块算不出", "1.9 步骤 32、33、44", "--detail B3：hub.touch / hub.marks.all 谁多"),
    Rule("R7", "漏的通知", "B5", r7, "画面晚 15 s 左右", "有进程改了任务没告诉看板", "1.9 步骤 44（通知）、48", "和 H5 对；--detail B5"),
    Rule("R8", "接口慢", "B1", r8, "任务页的块转圈、按钮等", "最慢接口：/api/part 的 core 遍历被丢；scripts/rounds 读大文件", "1.9 步骤 46、47、39", "--detail B1 看最慢的块"),
    Rule("R9", "后台在问", "F5", r9, "没人看也在花", "页面在后台仍在轮询", "1.9 步骤 35+40", "--detail F5 哪些路径"),
    Rule("R10", "前端卡", "F1+F4", r10, "点了不动、滚动卡", "页面自己画得慢（大列表重画、动画）", "前端重画（进 BACKLOG）", "--detail F1；看是哪个视图开着"),
    Rule("R11", "推送晚", "F2+F3", r11, "几处不同步", "状态中心发得晚（重算慢）或连接挤", "1.9 交付 1 的推送；步骤 33", "看 B3 每次秒数；F3"),
    Rule("R12", "动作慢", "A1", r12, "点了以后 Working... 很久", "动作自己的活慢（git、文件），或同任务的在排", "1.9 步骤 13", "--detail A1"),
    Rule("R13", "机器满", "M1+M2", r13, "什么都慢", "机器本身；看谁占", "不是 harness 的", "看 M4 前三名"),
    Rule("R14", "模型慢", "C1", r14, "agent 想得慢", "Copilot 服务或网络", "不是 harness 的", "harness speed 的网络部分"),
    Rule("R17", "扩展没回收", "E1", r17, "没人要的扩展进程还占着内存（每个约 50 MB）", "看板已放掉这个聊天，主机还没放掉它的会话，扩展进程没退", "1.9.2 P2 的回收（放掉的聊天主机释放会话）；harness doctor 同样会提醒",
         "--detail E1 看是哪几个、活了多久；harness doctor"),
    Rule("R15", "看板没有/旧核心", "B0", r15, "后端的数都没有", "看板没开、没用新核心", "无", "开看板；board.core 设为 hub"),
]


# The codes a rule speaks about itself (taken out of the "正常" lines); the other codes in `Rule.codes` are only where to look next.
OWN_CODES = {"R0": ("H1",), "R1": ("H1", "H2"), "R2": ("H1", "H4"), "R3": ("H1",), "R16": ("H1",)}


def evaluate(v: Dict[str, Optional[float]], ex: Dict[str, Any]) -> List[Tuple[Rule, str, str, str]]:
    """The rules that fire, most severe first (ties by PRIORITY: root causes before symptoms)."""
    fired: List[Tuple[Rule, str, str, str]] = []
    for rule in RULES:
        try:
            got = rule.check(v, ex)  # type: ignore[arg-type]
        except Exception:  # noqa: BLE001 - one rule that fails never stops the screen
            got = None
        if got:
            fired.append((rule, got[0], got[1], got[2]))
    order = {rid: i for i, rid in enumerate(PRIORITY)}
    fired.sort(key=lambda f: (-SEV_RANK[f[1]], order.get(f[0].id, 99)))
    return fired


def load_word(fired: List[Tuple[Rule, str, str, str]]) -> str:
    if not fired:
        return "低"
    if any(f[0].id == "R13" for f in fired):
        return "满"
    return "高" if any(f[1] == "!!" for f in fired) else "中"


# --- the screen ------------------------------------------------------------------------------------------------------------------------------------------
def fl(ms: float) -> str:
    """A limit in the shortest form: 300 ms, 2 s."""
    return f"{ms:.0f} ms" if ms < 1000 else f"{ms / 1000:g} s"


def normal_items(v: Dict[str, Optional[float]], un: Dict[str, str], ex: Dict[str, Any], flagged: set) -> List[Tuple[str, str]]:
    def put(code: str, text: str, ok: bool = True) -> Optional[Tuple[str, str]]:
        if ok and code not in un and code not in flagged:
            return code, text
        return None

    def bang(code: str, value: Optional[float], limit: float) -> str:
        """The code, with a ! after it when its number is over its limit but no rule has spoken (the hook rules name only the largest part)."""
        return code + ("!" if value is not None and value > limit else "")

    top = ex.get("top") or []
    b2 = f"B2 文件检查 {fn(v.get('B2'))}" + (f"/{fn(v['b2_limit'])}" if v.get("b2_limit") else "") + " 每分" + (f" 命中 {v['B2_hit']:.0f}%" if v.get("B2_hit") is not None else "")
    if v.get("B2_start") and _gt(v.get("B2"), v.get("b2_limit") or 0):
        b2 += "（看板刚启动，读了一遍所有任务，含已关闭的；只这一分钟）"
    cand = [
        put("M1", f"M1 CPU {fn(v.get('M1'))}%/{M1_PCT:.0f}%", v.get("M1") is not None),
        put("M2", f"M2 内存 {fn(v.get('M2'))}%/{M2_PCT:.0f}%", v.get("M2") is not None),
        put("M3", f"{bang('M3', v.get('M3'), M3_S)} 起进程 {v['M3']:.1f} s/{M3_S:g} s" if v.get("M3") is not None else "", v.get("M3") is not None),
        put("M4", "M4 最忙 " + " ".join(f"{t['name'][:12]} {t['pct']:.0f}%" for t in top[:2]), bool(top)),
        put("B1", f"B1 接口 均 {fs(v.get('B1_avg'))}/{fl(B1_AVG_MS)}" if v.get("B1_avg") is not None else "B1 接口 这一分钟没有请求", True),
        put("B2", b2, True),
        put("B3", f"B3 重算 全量 {fn(v.get('B3_full'))}/{B3_FULL_PER_MIN:g} 部分 {fn(v.get('B3_part'))}/分", True),
        put("B4", f"B4 扫描 {fn(v.get('B4_every_min'))} 分钟档 差异 {fn(v.get('B4_diffs'))}", True),
        put("B5", f"B5 漏通知 {fn(v.get('B5'))}/{B5_PER_MIN:g} 每分", True),
        put("B6", f"B6 后台 最多 {fn(v.get('B6_max'))}/{B6_PER_MIN:g} 每分", True),
        put("B7", f"B7 页面 {fn(v.get('B7_pages'))}（前台 {fn(v.get('B7_front'))}）", True),
        put("B8", f"B8 备忘 {v['B8']:.0f}%/{B8_MIN_RATIO * 100:.0f}%" if v.get("B8") is not None else "B8 备忘 这一分钟没有请求", True),
        put("F1", f"F1 卡顿 {fn(v.get('F1_n'))}/{F1_PER_MIN:g}" + (f" 最长 {fs(v.get('F1_max'))}" if v.get("F1_max") else ""), True),
        put("F2", f"F2 推送晚 {fs(v.get('F2'))}/{fl(F2_MS)}" if v.get("F2") is not None else "F2 推送晚 没有推送", True),
        put("F3", f"F3 断流 {fn(v.get('F3'))}", True),
        put("F4", f"F4 浏览器 {fn(v.get('F4'))}%/{F4_PCT:.0f}%", v.get("F4") is not None),
        put("F5", f"F5 后台问 {fn(v.get('F5'))}", True),
        put("H1", f"H1 hook 中位 {fs(v.get('H1_med'))}/{fl(H1_MED_MS)}（{fn(v.get('H1_n'))} 次）" if v.get("H1_med") is not None else "H1 hook 这一分钟没有调用", True),
        put("H2", f"{bang('H2', v.get('H2'), 500)} 排队 {fs(v.get('H2'))}/{fl(500)}", v.get("H2") is not None),
        put("H3", f"{bang('H3', v.get('H3'), H3_MS)} 持锁 {fs(v.get('H3'))}/{fl(H3_MS)}", v.get("H3") is not None),
        put("H4", f"{bang('H4', v.get('H4'), H4_MS)} 启动 {fs(v.get('H4'))}/{fl(H4_MS)}", v.get("H4") is not None),
        put("H5", f"{bang('H5', v.get('H5'), H5_PCT)} 自己判 {fn(v.get('H5'))}%/{H5_PCT:.0f}%", v.get("H5") is not None),
        put("H6", f"H6 判断服务 晚{fn(v.get('H6_late'))} 拒{fn(v.get('H6_refused'))}", True),
        put("H7", f"H7 并发 {fn(v.get('H7'))}", True),
        put("A1", f"A1 动作 {fs(v.get('A1_avg'))}/{fl(A1_AVG_MS)}" if v.get("A1_avg") is not None else "A1 动作 这一分钟没有", True),
        put("A2", f"A2 失败 {fn(v.get('A2'))}", True),
        put("A3", f"A3 回落 {fn(v.get('A3'))}", True),
        put("C1", f"C1 模型首字 {fs(v.get('C1_first'))}/{C1_FIRST_S:g} s" if v.get("C1_first") is not None else "C1 模型 这两分钟没有", True),
        put("C2", f"C2 工具 {fs(v.get('C2'))}" if v.get("C2") is not None else "C2 工具 这两分钟没有", True),
        put("C3", f"C3 hook 启动另算 {fs(v.get('C3'))}/{fl(1000)}" if v.get("C3") is not None else "C3 hook 启动 这两分钟没有", True),
    ]
    return [item for item in cand if item]


REASONS = (("board", "看板没开"), ("busy", "看板忙，这一轮没读到"), ("nopage", "没有页面"), ("ver", "这一版没有"), ("notyet", "还没出现"), ("nolog", "没有 hook 日志"),
           ("nocop", "没有 Copilot 记录"), ("nomach", "读不到机器数"))
BOARD_TEXT = {"absent": "没开", "other": "没开（端口上是别的文件夹的看板）", "nometer": "在（没有计量：旧版）", "off": "在（计量没开）", "busy": "忙"}


def pack(items: List[str], cols: int, max_lines: int, lead: str = "") -> List[str]:
    """Items side by side, a line at most `cols` wide; items that do not fit in `max_lines` are counted in the last line."""
    lines: List[str] = []
    cur = lead
    first = True
    for i, item in enumerate(items):
        piece = ("" if first or cur == lead else "  ") + item
        if width(cur + piece) > cols and cur.strip():
            lines.append(cur)
            if len(lines) >= max_lines:
                lines[-1] = cut(lines[-1], cols - 12) + f" 等共 {len(items)} 项"
                return lines
            cur = " " * width(lead) + item
        else:
            cur += piece
        first = False
    if cur.strip():
        lines.append(cur)
    return [cut(line, cols) for line in lines]


def header_lines(s: Snap, v: Dict[str, Optional[float]], un: Dict[str, str], fired: List[Tuple[Rule, str, str, str]], every: int, cols: int, compact: bool = False) -> List[str]:
    state = s.board["state"]
    hub = s.board.get("hub")
    clock = time.strftime("%H:%M:%S", time.localtime(s.now))
    board = ("在（hub 核心，有计量）" if hub else "在（classic 核心，有计量）") if state == "ok" else BOARD_TEXT.get(state, "?")
    looks = hub.get("looks") if hub else None
    if isinstance(looks, dict):
        pages = f"页面 {looks.get('pages', 0)}（前台 {looks.get('in_front', 0)}）"
    elif state == "busy":
        pages = "页面 看板忙"
    elif state in ("absent", "other"):
        pages = ""
    else:
        pages = "页面 这一版没有"
    working = f"，{v['H7']:.0f} 个在干活" if v.get("H7") is not None and "H7" not in un else ""
    dormant = f"（休眠 {v['tasks_dormant']:.0f}）" if v.get("tasks_dormant") is not None else ""  # only once the engine reports it
    paused = f"、{v['tasks_paused']:.0f} 个暂停" if v.get("tasks_paused") else ""
    of_all = f"（共 {v['tasks_all']:.0f} 个）" if v.get("tasks_all") is not None and v.get("tasks_all") != v.get("tasks") else ""
    tasks = f"任务 {v['tasks']:.0f} 个开着{dormant}{paused}{of_all}{working}" if v.get("tasks") is not None else f"会话 {s.sessions_hour} 个（1 小时内有动静）{working}"
    restart = "  看板重启过" if s.board.get("restarted") else ""
    lines = wrap_segments([f"harness 监测 {clock} 每 {every} s", f"看板 {board}", tasks, pages, restart.strip()], cols)
    if fired:
        main = fired[0][0]
        rest = "、".join(f"{r.name}（{r.codes}）" for r, *_ in fired[1:3])
        second = f"负荷：{load_word(fired)}  头号瓶颈：{main.name}（{main.codes}）" + (f"  次要：{rest}" if rest else "")
    else:
        second = f"负荷：{load_word(fired)}  没有规则触发"
    if compact:  # a very small window: one line each
        return [cut(lines[0], cols), cut(second, cols)]
    return lines + wrap_segments(second.split("  "), cols)


def finding_block(rule: Rule, sev: str, data: str, norm: str, v: Dict[str, Any], ex: Dict[str, Any], cols: int) -> List[str]:
    """One finding, every line wrapped at the screen width (never cut: the cause and the check stay whole)."""
    head, _, parts = data.partition("\n")
    out = wrap_indent(f"{sev:<2} {rule.id} {rule.name}  {head}  {norm}", cols, "   ")
    if parts:
        out += wrap_indent(f"   分段：{parts}", cols, "      ")
    out += wrap_indent(f"   症状：{rule.symptom}  可能根因：{rule.cause_for(v, ex)}", cols, "      ")
    out += wrap_indent(f"   优化项：{rule.fix}  排查：{rule.how}", cols, "      ")
    return out


def ext_row(row: Dict[str, Any], cols: int) -> str:
    name = row["name"] or "（看板不认识）"
    if row["kind"] == "letgo":
        status = f"已放掉 {row['minutes']} 分" + (" !" if (row["minutes"] or 0) * 60 >= EXT_OVER_S else "")
    elif row["kind"] == "stray":
        status = "没人认"
    else:
        status = "连着"
    mem = f"{row['mem'] / 1048576.0:.0f} MB" if isinstance(row.get("mem"), (int, float)) else "? MB"
    nw = max(6, min(EXT_NAME_COLS, cols - 40))
    return cut("  " + pad(cut(name, nw), nw) + "  " + f"pid {row['pid']:<7}" + rjust(mem, 7) + "  " + status, cols)


def ext_lines(ext: Optional[Dict[str, Any]], cols: int, limit: int = EXT_LINES, hint: bool = True) -> List[str]:
    """E1 on the main screen: a head with the count, the memory and the split, then one line a chat (let-go ones first, at most `limit`)."""
    if ext is None:
        return []
    if ext["state"] == "old":
        return ["扩展进程 旧版没有（1.9.2 起）"]
    if ext["state"] == "off":
        return ["扩展进程 看板没开（留下的文件是旧的）"]
    if not ext["n"]:
        return ["扩展进程 0 个"]
    let_go = ext["letgo"] + ext["young"]
    parts = [f"看板要的 {ext['wanted']}"] + ([f"已放掉还活着 {let_go}"] if let_go else []) + ([f"没人认 {ext['stray']}"] if ext["stray"] else [])
    head = f"扩展进程 {ext['n']} 个，共 {ext['mb']:.0f} MB（{'，'.join(parts)}）" + (f"  只列 {limit} 个，其余 --detail E1" if hint and ext["n"] > limit else "")
    return wrap_indent(head, cols, "  ") + [ext_row(row, cols) for row in ext["rows"][:limit]]


def fs_lines(fs: Optional[List[Tuple[str, float]]], state: str, cols: int) -> List[str]:
    """B9 on the main screen: who is checking files, by the meter's `fs.` buckets; a board without them says so."""
    if not fs:
        why = "看板没开" if state in ("absent", "other") else "看板忙" if state == "busy" else "旧版没有（1.9.2 起）"
        return [f"谁在查文件 {why}"]
    names = dict(FS_BUCKETS)
    total = sum(n for _, n in fs)
    items = [f"{names.get(key, key)} {n:,.0f}" for key, n in fs]
    return [cut(f"谁在查文件 每分 {total:,.0f}", cols)] + pack(items, cols, 2, "  ")


def cost_lines(cost: Cost, record_path: Path, cols: int) -> List[str]:
    procs = f"{cost.procs}（本轮量了一次起进程，每 5 分钟一次）" if cost.procs else "0"
    text = f"监测自己：每轮 {cost.requests} 个请求、读 {cost.bytes / 1024:.1f} KB、新进程 {procs}、CPU {cost.last_cpu:.2f} s、耗时 {cost.last_wall:.2f} s  记录：{short_path(record_path)}"
    return wrap_indent(text, cols, "   ")


def render(s: Snap, v: Dict[str, Optional[float]], un: Dict[str, str], ex: Dict[str, Any], fired: List[Tuple[Rule, str, str, str]], every: int,
           cost: Cost, record_path: Path, cols: int, max_lines: int = MAX_LINES) -> List[str]:
    """The screen: at most `max_lines` lines of at most `cols` columns. Findings wrap; only the "正常" lines and the last line are ever cut."""
    cols = max(MIN_COLS, min(cols, MAX_COLS))
    max_lines = max(1, min(max_lines, MAX_LINES))
    sep = "-" * cols
    head = header_lines(s, v, un, fired, every, cols)
    tiny = header_lines(s, v, un, fired, every, cols, True)
    ex = dict(ex)
    ex.setdefault("state", s.board["state"])
    flagged = set()
    for rule, *_ in fired:
        flagged.update(OWN_CODES.get(rule.id) or [c for c in re.split(r"[+]", rule.codes) if c])
    items = [t for _, t in normal_items(v, un, ex, flagged)]
    blocks = [finding_block(rule, sev, data, norm, v, ex, cols) for rule, sev, data, norm in fired]
    foot = cost_lines(cost, record_path, cols)
    extras_full: List[str] = start_lines(ex.get("starts"), cols)
    if "ext" in ex and ex["ext"] is not None:
        extras_full += ext_lines(ex["ext"], cols)
    if "fs" in ex:
        extras_full += fs_lines(ex["fs"], ex["state"], cols)
    extras_heads: List[str] = start_lines(ex.get("starts"), cols)[:1]
    if "ext" in ex and ex["ext"] is not None:
        extras_heads += ext_lines(ex["ext"], cols)[:1]
    if "fs" in ex:
        extras_heads += fs_lines(ex["fs"], ex["state"], cols)[:1]
    miss_all = []
    for code, text in REASONS:
        codes = sorted(k for k, r in un.items() if r == code)
        if codes:
            miss_all.append(f"{text}：" + " ".join(codes))
    bare = False
    extras = extras_full
    for norm_budget, merge, small, bare in ((5, False, False, False), (3, False, False, False), (2, True, False, False), (1, True, True, False), (1, True, True, True)):
        # the extension and file-check blocks, then the "正常" and missing lines give way first, so the worst finding stays whole; the last step also drops the rules between the parts and the missing lines
        extras = extras_full if norm_budget >= 3 else extras_heads if norm_budget == 2 else []
        if small:
            head = tiny
        if bare:
            foot = [cut(" ".join(x.strip() for x in cost_lines(cost, record_path, 1000)), cols)]
        normal = pack(items, cols, norm_budget, "正常：") if items else ["正常：没有"]
        if merge:
            miss = [cut("  ".join(miss_all), cols)] if miss_all else []
        else:
            miss = [line for text in miss_all for line in wrap_indent(text, cols, "  ")]
        if bare:
            miss = []
        seps = 0 if bare else (3 if blocks else 2) + (1 if extras else 0)
        fixed = len(head) + seps + len(foot) + len(normal) + len(miss) + (len(extras) if not bare else 0)
        room = max_lines - fixed
        need = (len(blocks[0]) + (1 if len(blocks) > 1 else 0)) if blocks else 0
        if room >= need:
            break
    shown, used = 0, 0
    if blocks and sum(len(b) for b in blocks) <= room:
        shown = len(blocks)
    else:
        for block in blocks:
            if used + len(block) > room - 1:
                break
            used += len(block)
            shown += 1
    body: List[str] = []
    if blocks and shown == 0:  # no room even for the worst finding: its lines up to the room, the last one cut
        first = blocks[0][:max(room, 1)]
        first[-1] = cut(first[-1] + " ...", cols) if len(first) < len(blocks[0]) else first[-1]
        body = first
    else:
        for block in blocks[:shown]:
            body += block
        if len(blocks) > shown:
            body.append(cut(f"另有 {len(blocks) - shown} 条：" + " ".join(r.id for r, *_ in fired[shown:]), cols))
    if bare:
        lines = head + body + normal + foot
    else:
        lines = head + [sep] + body + ([sep] if blocks else []) + extras + ([sep] if extras else []) + normal + miss + [sep] + foot
    if len(lines) > max_lines:  # a window too small for everything: the foot stays, the rest is cut from the end
        lines = lines[:max_lines - 1] + [cut(foot[-1], cols)]
    return [cut(line, cols) for line in lines]


def short_path(path: Path) -> str:
    return f".../{path.parent.name}/{path.name}"


# --- the record file --------------------------------------------------------------------------------------------------------------------------------------
def record_dir() -> Path:
    own = os.environ.get("HARNESS_WATCH_RECORDS")  # the tests point it elsewhere: a made-up row must never land in the real record
    return Path(own) if own else Path(tempfile.gettempdir()) / "harness-watch"


def record_file(now: float) -> Path:
    return record_dir() / (time.strftime("%Y-%m-%d", time.localtime(now)) + ".jsonl")


def clean_old(now: float) -> None:
    try:
        for path in record_dir().glob("*.jsonl"):
            try:
                if now - path.stat().st_mtime > 86400:
                    path.unlink()
            except OSError:
                pass
    except OSError:
        pass


def write_record(now: float, v: Dict[str, Optional[float]], fired: List[Tuple[Rule, str, str, str]]) -> None:
    nums = {k: round(x, 3) for k, x in v.items() if isinstance(x, (int, float)) and not isinstance(x, bool)}
    row = {"t": round(now, 1), "v": nums, "fired": [f"{r.id}:{sev}" for r, sev, *_ in fired]}
    try:
        record_dir().mkdir(parents=True, exist_ok=True)
        with open(record_file(now), "a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, separators=(",", ":")) + "\n")
    except OSError:
        pass


def read_record(now: float, minutes: int = 20) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for stamp in (now - 86400, now):
        path = record_file(stamp)
        try:
            with open(path, "r", encoding="utf-8") as handle:
                for line in handle:
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(row, dict) and isinstance(row.get("t"), (int, float)) and now - row["t"] <= minutes * 60:
                        rows.append(row)
        except OSError:
            continue
        if record_file(now) == record_file(now - 86400):
            break
    rows.sort(key=lambda r: r["t"])
    return rows


# --- --detail ----------------------------------------------------------------------------------------------------------------------------------------------
# code -> (name, how it is worked out, normal, what to check, meter row prefixes to list)
DEFS: Dict[str, Tuple[str, str, str, str, Tuple[str, ...]]] = {
    "M1": ("CPU", "整机忙的比例，两轮之间（系统调用，不起进程）。", "< 70%；规则 R13 在 > 90%", "看 M4 谁占；不是 harness 的就别优化", ()),
    "M2": ("内存", "已用比例（总内存减可用）。", "< 85%；规则 R13 在 > 90%", "看 M4；内存满时 hook 起进程也变慢", ()),
    "M3": ("起一个进程", "起一次 python -S -c pass 的秒数，5 分钟一次，是本脚本唯一起的进程。", "< 1 s（公司电脑约 1.5 s 算已知慢）", "和 H4、C3 对：起得慢，hook 就慢（R2）", ()),
    "M4": ("最忙的进程", "CPU 前三名的名字和占整机的比例；认出看板的 python（按看板文件里的 pid）、VS Code 的 extension host。", "无", "占满的是谁：浏览器 GPU、extension host、看板 python？", ()),
    "B1": ("接口耗时", "看板计量里 http POST /api/... 每行 1 分钟内的平均；最坏取该行历史最大值在这一分钟内变大的那个。长连接（stream、state、live）和本脚本自己的请求不算。", "平均 < 300 ms，最坏 < 3 s", "最慢的几个接口在下面列出；/api/part 看 core 和 scripts", ("http POST",)),
    "B2": ("文件检查", "计量 fc.stat 1 分钟的次数；命中率 = fc.hit / (hit + miss)。上限随开着的任务数放大（每任务每分钟 300 次）；开着的任务按任务文件夹里 task.json 数：status 是 open 且没暂停的，和看板自己盯的一样；关闭的和暂停的不算。看板启动后第一次会读一遍所有任务（含已关闭）：那一分钟占了启动以来几乎全部的次数，标“启动”，不报。", "< 300 x 开着的任务数 / 分钟", "谁在看文件：http 路径、bg.*、hub.watch；任务多文件多", ("fc.", "bg.", "hub.watch")),
    "B3": ("重算", "hub.build.full / part / light 每分钟次数；每次秒数 = 1 分钟内的总时间 / 次数。", "全量 < 1 次/分；每次 < 2 s", "hub.touch / hub.marks.all 谁多：不点名的告知引起全量重算", ("hub.build", "hub.touch", "hub.marks")),
    "B4": ("兜底扫描", "hub 的 scan：档位（15 分钟 / 30 / 1 小时 / 2 小时）、找到的差异数。", "档位往上走，差异 0", "差异不为 0：有进程改了任务没告诉看板（看 B5）", ("hub.scan",)),
    "B5": ("漏的通知", "hub.missed 每分钟：盯着的文件动了，却没人告诉看板。", "< 1 / 分", "和 H5 对：hook 自己判时不通知看板", ("hub.missed", "hub.touch.hook")),
    "B6": ("后台循环", "bg.link_look、bg.sweep、bg.ready、bg.models 每分钟次数和耗时。", "每个 < 30 / 分", "哪个循环次数多、每次长", ("bg.",)),
    "B7": ("页面", "hub 的 looks：连着的页面数、在前台的数。本脚本不算页面（它带探测头，不碰 stream、state、look）。", "无", "页面多会让兜底扫描和文件监看一直开着", ("hub.look",)),
    "B8": ("任务页备忘", "part.same.memo / (part.same.memo + part.computed) 1 分钟内：问一块，答没变的比例。", "> 80%", "低：块总被重算，看 B3、B2", ("part.",)),
    "B9": ("谁在查文件", "计量里 fs.<类> 每分钟的次数，按「谁在查」分账：guard 完整性、hookcode hook 查代码、rest 很少变的文件、cache 文件缓存、tasks 任务文件、enter Enter 页、request 每次请求、other 其他（1.9.2 起；旧版看板没有这些行，屏上写「旧版没有」）。",
           "无（看哪一类占大头；和 B2 的总数对）", "大头是哪一类：完整性、hook 查代码多是 hook 在判断；Enter 页多是还停在 Enter 页；很少变的文件应该很小", ("fs.",)),
    "S1": ("新任务起步", "最近 3 小时（--since-hours）建的任务，它的聊天还没有第一次 hook 调用。每个任务七步，各带时间：1 任务建好（看板的“正在建”、board.log 的 create、或 task.json）；"
           "2 host 建了会话、3 首条消息发出、4 host 答复已发出（agent host 日志 agenthost.log：Chat created、sendMessage called、session.send() returned）；5 扩展进程起来（presence.json）；"
           "6 第一次 hook 调用（hook 日志）；7 第一次模型调用（Copilot 的 events.jsonl）。只在有这样的任务时显示；卡住那一步旁边是 host 日志和 board.log 里相关的行。"
           "看板的“正在建”要配对才读得到：没配对就不读（不去配对）。",
           "没有没起来的任务", "卡在 2：VS Code 没建聊天；卡在 4：host 收了消息没回（看 host 日志）；卡在 5：扩展没连上看板；卡在 6：hook 没跑；有 7 没 6：hook 没接上", ()),
    "E1": ("扩展进程", "每个聊天一个 Node 扩展进程（copilot-runtime 的子进程）。个数和内存来自进程表（每轮只读一次，和 M4 共用）；每行：任务名（presence.json 的会话 id 对任务的 session_id）、pid、内存、连着 / 已放掉 n 分"
           "（chat-reclaim.json 的 over：看板已放掉这个聊天，扩展还活着）/ 没人认（从 agent host 往下找到、两个文件都没提的）。两个文件都是看板的：看板进程已经没了，就不用它们。已放掉的扩展活过 10 分钟：规则 R17。",
           "已放掉的 0 个", "已放掉还活着：主机该释放会话却没放（P2）；没人认：看板重启后留下的，或不是扩展的 Node 进程（先看 pid）", ()),
    "F1": ("页面卡顿", "页面报的长任务（> 50 ms）1 分钟次数，和最长一次。", "0-2 次/分，最长 < 200 ms", "看是哪个视图开着；B1 不慢而它多，是前端自己画得慢", ("page.",)),
    "F2": ("推送晚到", "页面收到一条变更比看板发出晚多少（page.lag 的 1 分钟平均）。", "< 1 s", "看 B3 每次秒数；F3 断流", ("page.", "stream.")),
    "F3": ("断流", "改用长轮询的次数（stream.poll）；重新连流的次数（stream.open）。", "0", "连接挤或看板重启", ("stream.",)),
    "F4": ("浏览器最忙进程", "机器上名字像浏览器或 GPU 的进程里最忙的一个，占整机的比例（Windows 的进程名分不出 GPU 进程，所以取浏览器进程里最忙的）。", "< 30%", "页面动画和大列表重画", ()),
    "F5": ("后台的页面还在问", "有页面连着、但在前台的数为 0 时，1 分钟内计量里的请求数（不含 stream、state、live 和本脚本的）。", "0", "哪些路径还在涨：见下面的接口列表", ("http POST",)),
    "H1": ("hook 总时间", "hook 日志 PreToolUse 的 t.since（Copilot 记下这次调用到 hook 答复，agent 真正等的；旧版没有时用 ms，只是判断那一段），1 分钟内的中位、最坏、次数；PostToolUse、UserPromptSubmit 的中位另记。分段：起进程 = pre；排队 = queue + lock_wait；判断 = ms - lock_wait（含持锁）；到判断前 = since - pre - queue - ms。", "中位 < 2 s，最坏 < 10 s（单独一次超过只算 !，中位超过或一分钟内 3 次超过才算 !!）", "分段：H2 排队、H3 持锁、H4 启动", ()),
    "H2": ("排队", "t.queue（等判断窗口）+ t.lock_wait（等状态锁）的中位。", "< 0.5 s", "占 H1 一半以上：R1；看 H3 谁持锁", ()),
    "H3": ("持锁", "t.lock_hold 的中位：一次判断拿着状态锁多久。", "< 1 s", "大而且 B2 高：R3，文件操作慢或满", ()),
    "H4": ("启动", "t.pre：Copilot 记下这次调用到 hook 进程开始干活（起进程、加载）。", "< 1 s（公司电脑约 0.6 s 起）", "大：起进程慢，看 M3、M1（R2）", ()),
    "H5": ("自己判", "via 是 local 的比例：判断服务没在、答晚了，hook 进程自己判。", "< 5%", "看 H6 晚了放行；自己判时看板晚知道（B5）", ()),
    "H6": ("判断服务", "计量 hookserve.*：晚了放行 (late)、拒绝 (refused.*)、忙 (busy)、排队 (queue)。", "晚了 0", "晚了放行多：判断服务答不及，看 H3", ("hookserve.",)),
    "H7": ("并发", "1 分钟内 hook 日志里不同 session 的数（屏上第一行的「在干活」）。", "无", "同时在干活的会话数", ()),
    "A1": ("动作做完", "计量 acts.done 的 1 分钟平均：收到到结果。", "平均 < 1 s，最坏 < 5 s", "git、文件慢，或同任务动作在排队", ("acts.",)),
    "A2": ("动作失败", "acts.failed 1 分钟次数。", "无", "看看板日志里失败的动作", ("acts.",)),
    "A3": ("回落旧路", "acts.fallback：没有线程或太多在跑，按旧的方式答。", "0", "太多动作同时在跑", ("acts.",)),
    "C1": ("模型调用", "Copilot 记录里 session.usage_record：每次的秒数中位、首字秒数中位（2 分钟窗口）。", "首字 < 5 s", "高：Copilot 服务或网络（R14），不是 harness 的", ()),
    "C2": ("工具调用", "tool.execution_start 到 complete 的中位（不含等人的工具）。", "无", "无", ()),
    "C3": ("hook 启动另算", "Copilot 记的 hook 时间（pre/post）减 hook 日志里判断自己的 ms（不是 since），同一会话，2 分钟窗口：起进程和加载的花销。", "< 1 s", "大：R2", ()),
}
for _r in RULES:
    DEFS[_r.id] = (_r.name, f"规则：看 {_r.codes}。症状：{_r.symptom}。可能根因：{_r.cause}。", "见屏上「正常」", f"优化项：{_r.fix}。排查：{_r.how}。", ())


Limit = Optional[Any]  # None: no limit; a number or a record key (over it is marked); (number, "<"): under it is marked


def detail_rows(code: str) -> List[Tuple[str, str, Limit]]:
    """(column title, record key, limit) of a code."""
    keys: Dict[str, List[Tuple[str, str, Limit]]] = {
        "M1": [("CPU%", "M1", M1_PCT)], "M2": [("内存%", "M2", M2_PCT)], "M3": [("起进程s", "M3", M3_S)], "M4": [("CPU%", "M1", M1_PCT)],
        "B1": [("平均ms", "B1_avg", B1_AVG_MS), ("最坏ms", "B1_worst", B1_MAX_MS), ("次数", "B1_n", None)],
        "B2": [("次/分", "B2", "b2_limit"), ("命中%", "B2_hit", None), ("上限", "b2_limit", None), ("启动", "B2_start", None)],
        "B3": [("全量", "B3_full", B3_FULL_PER_MIN), ("部分", "B3_part", None), ("轻", "B3_light", None), ("全量s", "B3_full_s", B3_EACH_S)],
        "B4": [("档(分)", "B4_every_min", None), ("差异", "B4_diffs", 0.0)],
        "B5": [("次/分", "B5", B5_PER_MIN)], "B6": [("最多/分", "B6_max", B6_PER_MIN)], "B7": [("页面", "B7_pages", None), ("前台", "B7_front", None)],
        "B8": [("%", "B8", (B8_MIN_RATIO * 100.0, "<"))],
        "B9": [("总", "B9", None)] + [(FS_SHORT.get(key, key), f"B9_{key}", None) for key, _ in FS_BUCKETS],
        "S1": [("没起来", "S1", 0.0)],
        "E1": [("个", "E1_n", None), ("内存MB", "E1_mb", None), ("已放掉", "E1_letgo", None), ("没人认", "E1_stray", None), ("超10分", "E1_over", 0.0)],
        "F1": [("次", "F1_n", F1_PER_MIN), ("最长ms", "F1_max", F1_MAX_MS)], "F2": [("ms", "F2", F2_MS)], "F3": [("轮询", "F3", 0.0), ("连流", "F3_open", None)],
        "F4": [("%", "F4", F4_PCT)], "F5": [("请求", "F5", 0.0)],
        "H1": [("中位ms", "H1_med", H1_MED_MS), ("最坏ms", "H1_max", H1_MAX_MS), ("次数", "H1_n", None), ("起进程", "Hs_start", None), ("到判断前", "Hs_before", None),
               ("排队", "Hs_wait", None), ("判断", "Hs_judge", None), ("完整性", "Hs_integrity", None)],
        "H2": [("ms", "H2", 500.0)], "H3": [("ms", "H3", H3_MS)], "H4": [("ms", "H4", H4_MS)],
        "H5": [("%", "H5", H5_PCT), ("次", "H5_n", None)], "H6": [("晚了", "H6_late", 0.0), ("拒绝", "H6_refused", None), ("忙", "H6_busy", None)], "H7": [("会话", "H7", None)],
        "A1": [("平均ms", "A1_avg", A1_AVG_MS), ("次数", "A1_n", None)], "A2": [("次", "A2", None)], "A3": [("次", "A3", 0.0)],
        "C1": [("模型ms", "C1", None), ("首字ms", "C1_first", C1_FIRST_S * 1000.0)], "C2": [("ms", "C2", None)], "C3": [("ms", "C3", 1000.0)],
    }
    if code in keys:
        return keys[code]
    for rule in RULES:  # a rule: the columns of its codes
        if rule.id == code:
            out: List[Tuple[str, str, Limit]] = []
            for part in rule.codes.split("+"):
                out.extend(keys.get(part, [])[:2])
            return out[:4]
    return []


# What the meter's row names mean, for the --detail list (a prefix; the first column is what is shown).
GLOSS = (("fc.stat", ("fc.stat",), "一次文件检查"), ("fc.hit", ("fc.hit", "fc.pass_hit"), "用了记住的结果没读盘"), ("bg.*", ("bg.",), "后台循环"),
         ("hub.watch", ("hub.watch",), "盯文件"))


def gloss_line(names: List[str]) -> str:
    bits = []
    for label, prefixes, meaning in GLOSS:
        found = sorted({n for n in names if n.startswith(prefixes)})
        if found:
            bits.append(f"{' / '.join(found) if label != 'bg.*' else 'bg.*'} = {meaning}")
    return "行名：" + "；".join(bits) if bits else ""


def column_format(values: List[Optional[float]]) -> Callable[[Optional[float]], str]:
    """One format for a whole column: no 95.0 next to 118."""
    nums = [abs(x) for x in values if x is not None]
    top = max(nums) if nums else 0.0
    whole = all(float(x).is_integer() for x in values if x is not None)
    digits = 0 if top >= 100 or whole else 1
    return lambda x: "-" if x is None else f"{x:,.{digits}f}"


def over_limit(value: Optional[float], limit: Limit, row_v: Dict[str, Any]) -> bool:
    if value is None or limit is None:
        return False
    if isinstance(limit, tuple):
        return value < limit[0]
    lim = row_v.get(limit) if isinstance(limit, str) else limit
    return isinstance(lim, (int, float)) and value > lim


def render_detail(code: str, now: float, rows: List[Dict[str, Any]], live: Optional[List[Dict[str, Any]]], cols: int, max_lines: int = MAX_LINES,
                  extra: Optional[List[str]] = None) -> List[str]:
    cols = max(MIN_COLS, min(cols, MAX_COLS))
    max_lines = max(8, min(max_lines, MAX_LINES))
    code = code.upper()
    sep = "-" * cols
    if code not in DEFS:
        return wrap_indent(f"没有这个代号：{code}。可用：" + " ".join(sorted(DEFS, key=lambda c: (c[0], int(c[1:])))), cols, "  ")
    name, how, normal, check, prefixes = DEFS[code]
    out = [f"{code} {name}  （--detail）  {time.strftime('%H:%M:%S', time.localtime(now))}", sep]
    for label, text in (("定义", how), ("正常", normal)):
        out += wrap_indent(f"{label}：{text}", cols, "  ")
    out.append(sep)
    cols_def = detail_rows(code)
    is_rule = code.startswith("R")
    by_min: Dict[int, Dict[str, Any]] = {}
    for row in rows:
        by_min[int(row["t"] // 60)] = row
    stamps = sorted(by_min)[-20:]
    if len(by_min) < 20:
        out.append(f"只有 {len(by_min)} 分钟的数（最多看 20 分钟）")
    out.append("时间      " + ("".join(rjust(t, 10) for t, _, _ in cols_def)) + ("  规则" if is_rule else ""))
    live_lines: List[str] = list(extra or [])  # lines read for this call only (E1: the whole table of extension processes)
    if live:
        live_lines.append("看板此刻的相关行（1 分钟）：")
        for row in live[:8]:
            n, wall = min1(row)
            peak = row.get("max_ms")
            peak = float(peak) if isinstance(peak, (int, float)) and not isinstance(peak, bool) else 0.0
            live_lines.append(cut(f"  {row.get('name')}  {n:.0f} 次 共 {wall:,.0f} ms，最长 {peak:,.0f} ms", cols))
        note = gloss_line([str(r.get("name")) for r in live[:8]])
        if note:
            live_lines += wrap_indent(note, cols, "  ")
    tail = [sep] + wrap_indent(f"检查：{check}", cols, "  ")
    budget = max_lines - len(out) - len(live_lines) - len(tail)
    step = 1 if len(stamps) <= budget else 2
    shown = stamps[::-1][::step][::-1][-max(budget, 1):]
    if not shown:
        out.append("还没有记录：先让监测跑一会儿（每 15 s 记一行）。")
    formats = {key: column_format([by_min[st].get("v", {}).get(key) for st in shown]) for _, key, _ in cols_def}
    for stamp in shown:
        row = by_min[stamp]
        vals = row.get("v", {})
        cells = ""
        for _, key, limit in cols_def:
            text = formats[key](vals.get(key))
            cells += rjust(text, 9) + ("!" if over_limit(vals.get(key), limit, vals) else " ")
        fired = [f.split(":")[1] for f in row.get("fired", []) if f.startswith(code + ":")]
        out.append(time.strftime("%H:%M     ", time.localtime(stamp * 60)) + cells + (("  " + (fired[0] if fired else "-")) if is_rule else ""))
    out += live_lines + tail
    return [cut(line, cols) for line in out][:max_lines]


# --- the loop --------------------------------------------------------------------------------------------------------------------------------------------
class Watch:
    def __init__(self, root: Path, copilot_home: Optional[Path] = None, since_hours: float = START_HOURS) -> None:
        self.root = root
        self.cost = Cost()
        self.board = Board(root, self.cost)
        self.hooks = HookLog(root, self.cost)
        self.cop = Copilot(self.cost, copilot_home)
        self.machine = Machine()
        self.probe = Probe(self.cost)
        self.open = OpenTasks(root, self.cost)
        self.ext = Extensions(root, self.cost)
        self.starts = Starts(root, self.cost, copilot_home, since_hours)
        self.track = MaxTrack()
        self.last_clean = -1e12

    def maybe_clean(self, now: float) -> None:
        """Record files older than a day go once an hour while the loop runs (not only at start)."""
        if now - self.last_clean >= CLEAN_EVERY_S:
            self.last_clean = now
            clean_old(now)

    def round(self) -> Snap:
        self.cost.start_round()
        s = Snap()
        s.now = time.time()
        self.maybe_clean(s.now)
        s.board = self.board.poll()
        if s.board.get("restarted"):
            self.track.reset()
        if s.board["state"] == "ok":
            s.worst = self.track.update(time.monotonic(), s.board["rows"])
        self.hooks.poll(s.now)
        self.cop.poll(s.now)
        self.probe.maybe(s.now)
        s.probe_s = self.probe.value
        s.machine = self.machine.sample(self.board.pid)
        s.hook_rows = self.hooks.window(s.now)
        s.hook_exists = self.hooks.exists
        s.sessions_hour = self.hooks.sessions_hour
        s.open_tasks = self.open.poll(s.now)
        s.paused_tasks = self.open.paused
        s.ext = self.ext.poll(s.now, self.machine.view, self.open.names)  # the process table of this round's machine sample: not read again
        s.starts = self.starts.poll(s.now, self.open, self.ext.presence.get(), self.board)  # presence.json and task.json: the reads E1 and B2 made (parsed only when changed)
        s.cop = self.cop.exists
        for kind in ("model", "first", "tool"):
            s.cop_vals[kind] = self.cop.values(s.now, kind)
        s.c3 = self.c3(s.now)
        return s

    def c3(self, now: float) -> Optional[float]:
        """Copilot's hook time minus the hook log's own judgment `ms` (what is left: starting the process and loading), for sessions that have both in the window."""
        theirs = self.cop.by_session(now, "hook", COPILOT_WINDOW_S)
        mine: Dict[str, List[float]] = {}
        for r in self.hooks.window(now, COPILOT_WINDOW_S):
            if r["event"] in ("PreToolUse", "PostToolUse"):
                mine.setdefault(r["sid"], []).append(r["judge_ms"])  # the judgment's own `ms`, not `since`
        a = [x for sid in theirs if sid in mine for x in theirs[sid]]
        b = [x for sid in theirs if sid in mine for x in mine[sid]]
        if not a or not b:
            return None
        return max(0.0, float(statistics.median(a)) - float(statistics.median(b)))

    def screen(self, every: int, cols: int, rows_avail: int) -> Tuple[List[str], Snap]:
        s = self.round()
        v, un, ex = compute(s)
        ex["state"], ex["hub"] = s.board["state"], s.board.get("hub")
        fired = evaluate(v, ex)
        self.cost.end_round()
        write_record(s.now, v, fired)
        return render(s, v, un, ex, fired, every, self.cost, record_file(s.now), cols, min(MAX_LINES, rows_avail)), s


def enable_vt() -> bool:
    if sys.platform != "win32":
        return True
    try:
        import ctypes

        kernel = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if not kernel.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        return bool(kernel.SetConsoleMode(handle, mode.value | 0x0004))
    except Exception:  # noqa: BLE001
        return False


def term_size() -> Tuple[int, int]:
    size = shutil.get_terminal_size((MAX_COLS, MAX_LINES + 1))
    return size.columns, size.lines


USAGE = "用法：harness-watch.py [文件夹] [--every 秒数（整数，不小于 5）] [--once] [--detail 代号] [--since-hours 小时数（S1 看多久内建的任务，默认 3）]"


def parse_args(args: List[str]) -> Tuple[Optional[Dict[str, Any]], str]:
    """(options, error). A wrong argument is one clear line, never a traceback."""
    opts: Dict[str, Any] = {"every": 15, "once": False, "detail": None, "folder": None, "help": False, "hours": START_HOURS}
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--every":
            if i + 1 >= len(args):
                return None, "--every 后面要一个整数（秒），不小于 5，例如 --every 15"
            try:
                every = int(args[i + 1])
            except ValueError:
                return None, f"--every 要一个整数（秒），不小于 5，收到「{args[i + 1]}」"
            if every < 5:
                return None, f"--every 不能小于 5 秒（收到 {every}）：每一轮要读文件，太密会拖慢被看的机器"
            opts["every"] = every
            i += 1
        elif a == "--since-hours":
            try:
                hours = float(args[i + 1]) if i + 1 < len(args) else -1.0
            except ValueError:
                hours = -1.0
            if not 0 < hours <= 24 * 365:
                return None, "--since-hours 后面要一个正数（小时），例如 --since-hours 3"
            opts["hours"] = hours
            i += 1
        elif a == "--once":
            opts["once"] = True
        elif a == "--detail":
            if i + 1 >= len(args) or args[i + 1].startswith("-"):
                return None, "--detail 后面要一个代号，例如 --detail H1（代号见屏上的正常行）"
            opts["detail"] = args[i + 1]
            i += 1
        elif a in ("-h", "--help"):
            opts["help"] = True
        elif a.startswith("-") and len(a) > 1:
            return None, f"不认识的选项：{a}"
        else:
            opts["folder"] = a
        i += 1
    return opts, ""


def main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    opts, error = parse_args(args)
    if opts is None:
        print(f"{error}\n{USAGE}", file=sys.stderr)
        return 2
    if opts["help"]:
        print(__doc__)
        return 0
    every, once, detail = opts["every"], opts["once"], opts["detail"]
    root = Path(opts["folder"] or ".").expanduser().resolve()
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass
    cols, lines = term_size()
    now = time.time()
    if detail:
        clean_old(now)
        watch = Watch(root, since_hours=opts["hours"])
        live: Optional[List[Dict[str, Any]]] = None
        code = detail.upper()
        prefixes = DEFS.get(code, ("", "", "", "", ()))[4]
        if not prefixes and code.startswith("R"):
            prefixes = tuple(p for part in next((r.codes for r in RULES if r.id == code), "").split("+") for p in DEFS.get(part, ("",) * 5)[4])
        table: Optional[List[str]] = None
        if code == "E1":  # the whole table, read now (one look at the process table, the three files)
            taken = watch.machine._take()
            watch.open.poll(now)
            ext = watch.ext.poll(now, watch.machine.view_of(taken[2]) if taken else None, watch.open.names)
            table = ext_lines(ext, cols, 20, False)
        if code == "S1":  # every waiting task, read now; printed whole (one print, not a redraw)
            watch.board.poll()
            watch.open.poll(now)
            found = watch.starts.poll(now, watch.open, watch.ext.presence.get(), watch.board)
            lines = start_detail(found, max(MIN_COLS, min(cols, MAX_COLS))) or ["新任务起步：没有没起来的任务"]
            print("\n".join(lines + [""] + render_detail(detail, now, read_record(now), None, cols)))
            return 0
        if prefixes:
            snap = watch.board.poll()
            if snap["state"] == "ok":
                live = sorted([r for r in snap["rows"] if str(r.get("name", "")).startswith(prefixes) and r.get("name") not in OWN_REQUESTS],
                              key=lambda r: -min1(r)[1])
        print("\n".join(render_detail(detail, now, read_record(now), live, cols, extra=table)))
        return 0
    watch = Watch(root, since_hours=opts["hours"])
    vt = sys.stdout.isatty() and enable_vt()
    watch.machine.prime()
    time.sleep(MACHINE_SAMPLE_S)
    try:
        while True:
            began = time.monotonic()
            try:
                cols, lines = term_size()
                avail = max(1, min(MAX_LINES, lines - 1)) if sys.stdout.isatty() else MAX_LINES  # one row less than the window: the in-place redraw never scrolls
                screen, _ = watch.screen(every, cols, avail)
            except Exception as error:  # noqa: BLE001 - a round that fails is one line, never the end
                screen = [cut(f"harness 监测：这一轮出错：{type(error).__name__}: {str(error)[:60]}", max(MIN_COLS, min(cols, MAX_COLS)))]
            text = "\n".join(screen)
            if once:
                print(text)
                return 0
            if vt:
                sys.stdout.write("\x1b[H" + "".join(line + "\x1b[K\n" for line in screen) + "\x1b[J")
            else:
                sys.stdout.write("=" * min(cols, MAX_COLS) + "\n" + text + "\n")
            sys.stdout.flush()
            time.sleep(max(0.5, every - (time.monotonic() - began)))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
