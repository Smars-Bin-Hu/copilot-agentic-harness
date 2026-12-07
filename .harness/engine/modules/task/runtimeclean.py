"""1.9.8 (the person): the board deletes old runtime records by itself. On by default, 30 days; Settings › This computer › Storage turns it off or changes the days.

What goes, when older than the days:
  logs        the hook log of a session (`.harness/runtime/logs/<surface>/<session>.jsonl`), never one of an open task (or of a subagent it started). A closed task gets its own
              copy of its logs first (`core.logs.keep_task_logs`): its Agent actions, report and review read the copy.
  super       a day of the Super chat's history (`super-history/<day>.json`, archived days too); never today.
  capture     the debug captures of the hook (`capture/`).
  chats       lines of `board-chats.jsonl` (each has its `at`).
  board_log   the board's older log (`board.log.1`; `board.log` itself is rotated by size and its lines carry no time).
  host_logs   the agent host's own logs (`agent-host/server/data/logs/<run>`).
  cli_sessions  1.10, the CLI way: a chat's folder in the board's own Copilot home (`copilot-cli/session-state/<id>/`) and Copilot CLI's old logs there. Never a chat of an
              open task (or of a subagent it started), nor one the board holds or is making. Before a folder goes, its model calls are kept (`core.logs.keep_usage`): in
              the task folder for a closed task's chat (its report still says what it cost), else in `copilot-cli/usage-kept/` (the month's sum). Calls that cannot be
              kept: the folder stays this time.
What stays: task state, `state/`, settings and approvals, sign-ins and pairing, `super.json`, `super-home.json`, `pace.json`, the scans and lists the board keeps, this file.

The switch, the days and the last result are this computer's: `.harness/runtime/cleanup.json` (not a policy: the board writes it). The board runs it at start and then once a day.
"""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from core import acpbridge, byokcost, logs, tasks
from core.paths import logs_dir, runtime_dir, utc_now

FILE = "cleanup.json"
DEFAULT_DAYS = 30
MAX_DAYS = 3650
EVERY = 24 * 3600.0  # once a day
FIRST = 60.0  # after the board started: its own first work goes first
KINDS = ("logs", "super", "capture", "chats", "board_log", "host_logs", "cli_sessions")
USAGE_DAYS = 62  # a kept record of calls (`usage-kept/`) stays at least this long: the sum of the month reads it
CHATS = "board-chats.jsonl"
HOST_LOGS = ("agent-host", "server", "data", "logs")


def path_of(root: Path) -> Path:
    return runtime_dir(root) / FILE


def _read(root: Path) -> Dict[str, Any]:
    try:
        found = json.loads(path_of(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _write(root: Path, data: Dict[str, Any]) -> None:
    target = path_of(root)
    target.parent.mkdir(parents=True, exist_ok=True)
    spare = target.with_name(target.name + ".tmp")
    spare.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(str(spare), str(target))


def days_of(value: Any) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = int(str(value).strip())
    except ValueError:
        return None
    return number if 1 <= number <= MAX_DAYS else None


def settings(root: Path) -> Dict[str, Any]:
    """`{on, days, last}`: the switch (on unless the person turned it off), the days (30 unless set), the result of the last run (None before the first)."""
    data = _read(root)
    last = data.get("last") if isinstance(data.get("last"), dict) else None
    return {"on": data.get("on") is not False, "days": days_of(data.get("days")) or DEFAULT_DAYS, "last": last}


def save(root: Path, on: Any, days: Any) -> Dict[str, Any]:
    """Keep the person's switch and days. Raises ValueError on days that are not a whole number from 1 to MAX_DAYS."""
    number = days_of(days)
    if number is None:
        raise ValueError(f"days: a whole number from 1 to {MAX_DAYS}")
    data = _read(root)
    data.update(on=bool(on), days=number)
    _write(root, data)
    return settings(root)


def _size(path: Path) -> int:
    try:
        if path.is_dir():
            return sum(_size(one) for one in path.iterdir())
        return path.stat().st_size
    except OSError:
        return 0


def _newest(path: Path) -> float:
    """The newest modification time in a folder (the folder's own, when it holds nothing)."""
    try:
        if not path.is_dir():
            return path.stat().st_mtime
        times = []
        for base, _dirs, files in os.walk(str(path)):
            for name in files:
                try:
                    times.append(os.stat(os.path.join(base, name)).st_mtime)
                except OSError:
                    continue
        return max(times) if times else path.stat().st_mtime
    except OSError:
        return time.time()


class Tally:
    def __init__(self, apply: bool) -> None:
        self.apply = apply
        self.kinds: Dict[str, Dict[str, int]] = {kind: {"files": 0, "bytes": 0} for kind in KINDS}

    def gone(self, kind: str, path: Path) -> None:
        size = _size(path)
        if self.apply:
            try:
                if path.is_dir():
                    shutil.rmtree(str(path))
                else:
                    path.unlink()
            except OSError:
                return
        self.kinds[kind]["files"] += 1
        self.kinds[kind]["bytes"] += size

    def trimmed(self, kind: str, freed: int) -> None:
        self.kinds[kind]["files"] += 1
        self.kinds[kind]["bytes"] += freed


def _protected_and_closed(root: Path) -> Tuple[Set[str], List[Tuple[Path, Dict[str, Any], Set[str]]]]:
    """The sessions of the open tasks, and (folder, state, sessions) of each closed one."""
    protected: Set[str] = set()
    closed: List[Tuple[Path, Dict[str, Any], Set[str]]] = []
    for folder in tasks.folders(root):
        data = tasks.read(root, folder) or {}
        mine = {session for _surface, session in logs.sessions_of(data)}
        if data.get("status") == "closed":
            closed.append((root / folder, data, mine))
        else:
            protected |= mine
    return protected, closed


def _logs(root: Path, cutoff: float, tally: Tally) -> None:
    old: List[Tuple[Path, str]] = []  # (log, the session its first row names as the caller)
    for _surface, path in logs.session_files(root):
        try:
            info = path.stat()
            if info.st_mtime >= cutoff:
                continue
            parent = str(logs.ends(path, info)[0].get("parent_session_id") or "")
        except OSError:
            continue
        old.append((path, parent))
    if not old:
        return
    protected, closed = _protected_and_closed(root)
    touched = {path.stem for path, _parent in old} | {parent for _path, parent in old if parent}
    if tally.apply:
        for folder, data, mine in closed:
            if mine & touched:
                logs.keep_task_logs(root, folder, data)  # before its logs go: its Agent actions, report and review read the copy
    for path, parent in old:
        if path.stem in protected or parent in protected:
            continue
        tally.gone("logs", path)
        if tally.apply:
            try:
                path.parent.rmdir()  # only when it is empty
            except OSError:
                pass


def _super(root: Path, cutoff_day: str, today: str, tally: Tally) -> None:
    base = runtime_dir(root) / "super-history"
    for folder in (base, base / "archived"):
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.json")):
            day = path.stem
            if len(day) == 10 and day[4] == "-" and day < cutoff_day and day != today:
                tally.gone("super", path)


def _capture(root: Path, cutoff: float, tally: Tally) -> None:
    base = runtime_dir(root) / "capture"
    if not base.is_dir():
        return
    for path in sorted(base.rglob("*")):
        try:
            if path.is_file() and path.stat().st_mtime < cutoff:
                tally.gone("capture", path)
        except OSError:
            continue
    if tally.apply:
        for folder in sorted((one for one in base.rglob("*") if one.is_dir()), key=lambda one: len(one.parts), reverse=True):
            try:
                folder.rmdir()  # only when it is empty
            except OSError:
                pass


def _chats(root: Path, cutoff_at: str, tally: Tally) -> None:
    path = runtime_dir(root) / CHATS
    try:
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    except OSError:
        return
    kept, freed = [], 0
    for line in lines:
        try:
            at = str(json.loads(line).get("at") or "")
        except (ValueError, AttributeError):
            at = ""
        if at and at < cutoff_at:
            freed += len(line.encode("utf-8"))
        else:
            kept.append(line)
    if not freed:
        return
    if tally.apply:
        spare = path.with_name(path.name + ".tmp")
        spare.write_text("".join(kept), encoding="utf-8")
        os.replace(str(spare), str(path))
    tally.trimmed("chats", freed)


def _board_log(root: Path, cutoff: float, tally: Tally) -> None:
    path = runtime_dir(root) / "board.log.1"
    try:
        if path.is_file() and path.stat().st_mtime < cutoff:
            tally.gone("board_log", path)
    except OSError:
        pass


def _host_logs(root: Path, cutoff: float, tally: Tally) -> None:
    base = runtime_dir(root).joinpath(*HOST_LOGS)
    if not base.is_dir():
        return
    for path in sorted(base.iterdir()):
        if _newest(path) < cutoff:
            tally.gone("host_logs", path)


def cli_size(root: Path) -> int:
    """Bytes the board's own Copilot home takes (the chats of the CLI way); 0 where that way was never used."""
    home = acpbridge.home_of(root)
    return _size(home) if home.is_dir() else 0


def _parent_of(root: Path, session: str) -> str:
    """The session that started this one as a subagent, from its hook log's first row; "" when it has none."""
    try:
        for path in sorted(logs_dir(root).glob("*/" + logs.safe_name(session) + ".jsonl")):
            parent = str(logs.ends(path, path.stat())[0].get("parent_session_id") or "")
            if parent:
                return parent
    except (OSError, IndexError, AttributeError):
        pass
    return ""


def _cli_sessions(root: Path, cutoff: float, moment: float, tally: Tally, known: Optional[Callable[[str], bool]]) -> None:
    home = acpbridge.home_of(root)
    if not home.is_dir():
        return  # the CLI way was never used here (the company's computers)
    base = home / "session-state"
    old = [path for path in sorted(base.iterdir()) if path.is_dir() and not path.is_symlink() and _newest(path) < cutoff] if base.is_dir() else []
    if old:
        protected, closed = _protected_and_closed(root)
        owner = {session: folder for folder, _data, mine in closed for session in mine}
        for path in old:
            session = path.name
            if session in protected or _parent_of(root, session) in protected:
                continue
            try:
                if known is not None and known(session):
                    continue  # the board holds this chat or is making it
            except Exception:  # noqa: BLE001 - not sure it is free: it stays
                continue
            if tally.apply:
                events = path / "events.jsonl"
                target = logs.task_usage_path(owner[session], session) if session in owner else home / byokcost.USAGE_KEPT / (logs.safe_name(session) + ".jsonl")
                if events.exists() and not logs.keep_usage(events, target):
                    continue  # what its calls cost could not be kept: not deleted this time
            tally.gone("cli_sessions", path)
            if tally.apply and not path.exists():
                try:
                    (home / acpbridge.TURNS_DIR / (session + ".jsonl")).unlink()  # the board's list of the chat's turns goes with the chat
                except OSError:
                    pass
    for folder, limit in ((home / "logs", cutoff), (home / byokcost.USAGE_KEPT, min(cutoff, moment - USAGE_DAYS * 86400))):
        if not folder.is_dir():
            continue
        for path in sorted(folder.iterdir()):
            try:
                if path.is_file() and path.stat().st_mtime < limit:
                    tally.gone("cli_sessions", path)
            except OSError:
                continue


def run(root: Path, now: Optional[float] = None, apply: bool = True, days: Optional[int] = None, keep: bool = True, known: Optional[Callable[[str], bool]] = None) -> Dict[str, Any]:
    """Delete what is older than the days (the setting's, else `days`). `apply` False: only count. The result `{at, days, freed, files, kinds}`, kept as `last` in the file when `keep`
    and `apply`. Each kind runs on its own: one that fails leaves the others. `known`: is this Copilot session one the board holds or is making now (the CLI way's chats)."""
    moment = time.time() if now is None else now
    number = days or settings(root)["days"]
    cutoff = moment - number * 86400
    local = datetime.fromtimestamp(moment).astimezone()
    cutoff_day = (local - timedelta(days=number)).strftime("%Y-%m-%d")
    cutoff_at = datetime.fromtimestamp(cutoff, timezone.utc).isoformat()
    tally = Tally(apply)
    steps: List[Tuple[str, Callable[[], None]]] = [
        ("logs", lambda: _logs(root, cutoff, tally)),
        ("super", lambda: _super(root, cutoff_day, local.strftime("%Y-%m-%d"), tally)),
        ("capture", lambda: _capture(root, cutoff, tally)),
        ("chats", lambda: _chats(root, cutoff_at, tally)),
        ("board_log", lambda: _board_log(root, cutoff, tally)),
        ("host_logs", lambda: _host_logs(root, cutoff, tally)),
        ("cli_sessions", lambda: _cli_sessions(root, cutoff, moment, tally, known)),
    ]
    failed: List[str] = []
    for kind, step in steps:
        try:
            step()
        except Exception:  # noqa: BLE001 - one kind that fails leaves the others
            failed.append(kind)
    result = {"at": utc_now(), "days": number, "freed": sum(one["bytes"] for one in tally.kinds.values()), "files": sum(one["files"] for one in tally.kinds.values()),
              "kinds": tally.kinds, **({"failed": failed} if failed else {})}
    if keep and apply:
        try:
            data = _read(root)
            data["last"] = result
            _write(root, data)
        except OSError:
            pass
    return result


def due(root: Path, now: Optional[float] = None) -> bool:
    """On, and no run for a day (or none yet)."""
    found = settings(root)
    if not found["on"]:
        return False
    last = str((found["last"] or {}).get("at") or "")
    try:
        then = datetime.fromisoformat(last.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return True
    return (time.time() if now is None else now) - then >= EVERY - 60


class Watch:
    """The board's thread: a run shortly after the start, then one a day (it looks every hour whether a day has passed, so a sleeping computer catches up)."""

    def __init__(self, root: Path, first: float = FIRST, look: float = 3600.0, known: Optional[Callable[[str], bool]] = None) -> None:
        self.root = root
        self.known = known  # 1.10: the board's link says which Copilot sessions it holds (`run`)
        self.first = first
        self.look = look
        self.thread: Optional[threading.Thread] = None
        self.wake = threading.Event()

    def start(self) -> None:
        if self.thread is None:
            self.thread = threading.Thread(target=self.loop, name="runtime-clean", daemon=True)
            self.thread.start()

    def loop(self) -> None:
        wait, start = self.first, True
        while True:
            self.wake.wait(wait)
            self.wake.clear()
            self.once(start)
            wait, start = self.look, False

    def once(self, start: bool = False) -> None:
        """At the board's start: a run when it is on. After that: when a day has passed."""
        try:
            if settings(self.root)["on"] if start else due(self.root):
                run(self.root, known=self.known)
        except Exception:  # noqa: BLE001 - the board goes on
            pass
