"""When a task is published to the team folder (`core/teamfolder.py`; what is written: `taskexport`).

With the board running, its state hub tells `Service` which task changed; with no board, `task close` and `task deliver` publish in their own process (`after`). `task archive` publishes in
whichever process archives (`moving`). Hooks never publish. A task is written only when its moment (`moment_key`) is another one than last time.
The cloud copy of an archived task loses its detail `transcript.keep_days` after the archive (`clean`), the clock of the local chat.
Nothing here raises into a caller: what went wrong is kept in the state (`error`) until that task is through or everything is tried again.
"""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, Optional, Set

from core import config, copilot_events, tasks, teamfolder
from core.paths import long_path
from core.state import state_lock

PACE_S = 2.0  # the background thread works at most once in this long
JOIN_S = 10.0  # a stop waits this long for a write to a slow drive; the thread is a daemon


def moment_key(data: Dict[str, Any], archived_at: str = "") -> str:
    """The moments a task is published at: the end of a turn and every change of its state. Edits in the middle of a turn move nothing here."""
    waiting = data.get("waiting") if isinstance(data.get("waiting"), dict) else {}
    part = {name: data.get(name) if isinstance(data.get(name), dict) else {} for name in ("promote", "plan", "req", "deliver")}
    return json.dumps([data.get("status"), waiting.get("since"), waiting.get("why"), part["promote"].get("state"), data.get("round"),
                       part["plan"].get("approved_sha256"), part["req"].get("confirmed_sha256"), part["deliver"].get("at"), archived_at])


def _failed(root: Path, what: str, error: BaseException) -> None:
    try:
        teamfolder.change_state(root, lambda found: found.update(error=f"{what}: {type(error).__name__}: {error}"[:300]))
    except Exception:  # noqa: BLE001 - nowhere left to say it
        pass


def _turn_to(root: Path, folder: str) -> Dict[str, Any]:
    """The state for this team folder: what was sent to another one is not here."""
    def turn(found: Dict[str, Any]) -> None:
        if found["filled_for"] != folder:
            found.update(filled_for=folder, sent={}, keys={}, error="", at="")

    return teamfolder.change_state(root, turn)


def _one(root: Path, folder: str, task: str, name: str, archived_at: str) -> None:
    """One task, inside the publish lock."""
    try:
        data = tasks.read(root, task)
        if data is None:  # not started, or moved away a moment ago
            return
        name = name or Path(task).name
        ident = f"{name}|{data.get('created_at', '')}"
        key = moment_key(data, archived_at)
        found = _turn_to(root, folder)
        if found["keys"].get(ident) == key:
            return
        from . import taskexport  # only a publish needs it

        done = taskexport.export(root, task, Path(folder), name, archived_at, found["sent"])
        if done is None:
            return

        def keep(now: Dict[str, Any]) -> None:
            now["keys"][ident] = key
            now["sent"][done[0]] = done[1]
            now["at"] = datetime.now().astimezone().isoformat(timespec="seconds")
            if now["error"].startswith(f"{name}: "):  # another task's failure stays until that one is through
                now["error"] = ""

        teamfolder.change_state(root, keep)
    except Exception as error:  # noqa: BLE001 - publishing never stops the work
        _failed(root, name or Path(task).name, error)


def publish(root: Path, task: str, name: str = "", archived_at: str = "") -> None:
    if Path(task).name.startswith(".") or name.startswith("."):
        return
    folder = teamfolder.remembered(root)
    if not folder:
        return
    try:
        with state_lock(teamfolder.publish_lock(root)):
            _one(root, folder, task, name, archived_at)
    except Exception as error:  # noqa: BLE001 - the lock
        _failed(root, name or Path(task).name, error)


def after(root: Path, task: str) -> None:
    """For a command that changed a task: it publishes itself only when no board does."""
    if teamfolder.remembered(root):
        from core import watches

        if not watches.board_alive(root):
            publish(root, task)


@contextmanager
def moving(root: Path, task: str) -> Iterator[Callable[[Path, str, str], None]]:
    """Around the move of a task into the archive, which tells nobody: its last state is published before, and the lock is held so no one else reads a half-moved folder.
    Yields what the archive calls after the move: (new folder, task name, archived_at)."""
    folder = teamfolder.remembered(root)
    if not folder or Path(task).name.startswith("."):
        yield lambda target, name, archived_at: None
        return
    lock: Optional[Any] = state_lock(teamfolder.publish_lock(root))
    try:
        lock.__enter__()
    except Exception as error:  # noqa: BLE001 - the archive goes on
        _failed(root, Path(task).name, error)
        lock = None
    try:
        if lock is not None:
            _one(root, folder, task, "", "")

        def moved(target: Path, name: str, archived_at: str) -> None:
            if lock is not None:
                _one(root, folder, str(target), name, archived_at)

        yield moved
    finally:
        if lock is not None:
            lock.__exit__(None, None, None)


def _keep_days(root: Path) -> float:
    from . import taskarchive

    try:
        return float((config.policy_or_empty(root, "task").get("transcript") or {}).get("keep_days", taskarchive.KEEP_DAYS))
    except (AttributeError, TypeError, ValueError):
        return taskarchive.KEEP_DAYS


def _due(archived_at: Any, days: float, now: Optional[float] = None) -> bool:
    at = copilot_events.seconds(archived_at)
    return bool(days > 0 and at and at < (time.time() if now is None else now) - days * 86400)


def _no_link_in(path: str) -> bool:
    if teamfolder.is_link(path):
        return False
    return all(not teamfolder.is_link(os.path.join(here, name)) for here, dirs, files in os.walk(path) for name in dirs + files)


def clean(root: Path, now: Optional[float] = None) -> None:
    """Delete `files/`, `chat.jsonl` and `dev/` of this person's own published tasks archived more than `transcript.keep_days` ago (0: never); the card and the index row stay.
    Only a folder directly under the own folder, whose card says the same name, with no link on the way."""
    folder = teamfolder.remembered(root)
    days = _keep_days(root) if folder else 0
    own_name = teamfolder.read_state(root)["folder"] if days > 0 else ""
    if not own_name or Path(own_name).name != own_name or own_name == "..":
        return
    try:
        from . import taskexport

        own = Path(folder) / own_name
        with state_lock(teamfolder.publish_lock(root)):
            if not own.is_dir() or teamfolder.is_link(long_path(own)):
                return
            for row in taskexport.read_index(own):
                name = row.get("task")
                if not (row.get("detail") is True and _due(row.get("archived_at"), days, now)):
                    continue
                if not isinstance(name, str) or not name or name.startswith(".") or "/" in name or "\\" in name:
                    continue
                target = own / name
                card = taskexport.read_json(target / taskexport.CARD)
                if card.get("task") != name or teamfolder.is_link(long_path(target)):
                    continue
                parts = [long_path(target / part) for part in (taskexport.FILES, taskexport.DEV, taskexport.CHAT)]
                if not all(_no_link_in(part) for part in parts if os.path.lexists(part)):
                    continue
                for part in parts:
                    if os.path.isdir(part):
                        shutil.rmtree(part)
                    elif os.path.lexists(part):
                        os.unlink(part)
                card["detail"] = False
                teamfolder.write_json(target / taskexport.CARD, card)
                taskexport.write_row(own, dict(row, detail=False))
                teamfolder.change_state(root, lambda found: found["sent"].pop(name, None))
    except Exception as error:  # noqa: BLE001 - a clean never stops an archive or the board
        _failed(root, "clean", error)


def sweep(root: Path, archived: bool = False) -> None:
    """Publish every task whose moment moved. `archived`: also those in the archive folder whose detail is still kept. What failed before is tried again here, so its error goes first."""
    if not teamfolder.remembered(root):
        return
    teamfolder.change_state(root, lambda found: found.update(error=""))
    for task in tasks.folders(root):
        publish(root, task)
    if not archived:
        return
    from . import taskarchive

    try:
        shelf = taskarchive.remembered(root)
        if not shelf:
            return
        days = _keep_days(root)
        for entry in taskarchive.read_index(Path(shelf)):
            place, name = taskarchive.place_of(entry), str(entry.get("name") or "")
            if place and name and Path(place).name == place and place != ".." and not _due(entry.get("archived_at"), days):
                publish(root, str(Path(shelf) / place), name, str(entry.get("archived_at") or ""))
    except Exception as error:  # noqa: BLE001
        _failed(root, "archive", error)


class Service:
    """The publishing of a running board: a background thread, only while a team folder is set. `touch` is the hub's `on_touch`: it only marks."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._names: Set[str] = set()
        self._all = False
        self._wake = threading.Event()
        self._stop = threading.Event()

    def touch(self, name: str) -> None:
        if self.thread is None:
            return
        with self._lock:
            self._names.add(name)
        self._wake.set()

    def sync(self) -> None:
        """At the board's start and after the setting changed: start or stop as it says, and look at every task once."""
        if not teamfolder.remembered(self.root):
            self.stop()
            return
        with self._lock:
            self._all = True
        if self.thread is None:
            self._wake, self._stop = threading.Event(), threading.Event()
            self.thread = threading.Thread(target=self._run, args=(self._wake, self._stop), name="team-publish", daemon=True)
            self.thread.start()
        self._wake.set()

    def stop(self) -> None:
        thread, self.thread = self.thread, None
        if thread is not None:
            self._stop.set()
            self._wake.set()
            thread.join(JOIN_S)

    def _run(self, wake: threading.Event, stop: threading.Event) -> None:
        while True:
            wake.wait()
            wake.clear()
            if stop.is_set():
                return
            with self._lock:
                everything, self._all = self._all, False
                names, self._names = self._names, set()
            try:
                self._work(everything, names)
            except Exception as error:  # noqa: BLE001 - the thread must not die
                _failed(self.root, "board", error)
            if stop.wait(PACE_S):
                return

    def _work(self, everything: bool, names: Set[str]) -> None:
        if everything or teamfolder.read_state(self.root)["error"]:  # a drive that was away: what it missed goes with the next change of any task
            sweep(self.root, archived=True)
            clean(self.root)
            return
        found = [tasks.find(self.root, name) if name else "" for name in names]
        if all(found):
            for task in found:
                publish(self.root, task)
        else:  # "something changed", or a row whose name is not its folder's
            sweep(self.root)
