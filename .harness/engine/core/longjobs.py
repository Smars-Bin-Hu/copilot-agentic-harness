"""Which jobs run long (2.0): the harness remembers the long runs of the jobs the job watch looked at, and tells the agent, so that it hands such a job to the job watch by itself.

The file `.harness/runtime/long-jobs.json` is written only here (the job watch calls `note` when a watched job ends, `core.watches`); the agent does not write it.

  {"version": 1, "objects": [{"system": <connection>, "env": <environment>, "job": <fixed name>, "updated": <time>,
                              "runs": [{"seconds": 2820, "at": <time>, "date": "2026-12-16", "atleast": false, "id": <watch id>}, ...]}]}

- A run is written only when its whole time reached `watch.warm_minutes` (the caller passes the limit) and it ended well (the time) or was watched until give-up and still ran ("at least").
- One object (connection + environment + job name) keeps its 3 longest runs; a run shorter than all three is not written. A run older than 90 days is dropped when the file is
  read or written (a job that became fast must not show an old time). At most 50 objects: when full, the one without a new record for the longest goes.
- The hints are text for the agent, never a block. A file that is missing, damaged or cannot be written is never a fault of the caller: every function here returns nothing then.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import messages
from .paths import cli_command, runtime_dir
from .state import atomic_write, state_lock

NAME = "long-jobs.json"
KEEP_RUNS = 3
MAX_OBJECTS = 50
KEEP_DAYS = 90
NAME_CAP = 120  # characters of a job name; a longer one is cut
SHOW_CAP = 5  # jobs named in one hint
SHOW_NAME = 60  # characters of a job name shown in a hint
MIN_NAME = 3  # a shorter name is not looked for in a text: it would match anything
REPEAT_AT = 3  # the same query run this many times in a chat: one hint
SEEN_CAP = 40  # queries of a chat that are counted
TOLD_CAP = 100

_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")


def file_of(root: Path) -> Path:
    return runtime_dir(root) / NAME


def clean_name(text: Any) -> str:
    """A job name as it is kept: control characters and line breaks become one space, the ends are cut, at most `NAME_CAP` characters. Empty when nothing is left."""
    return _CONTROL.sub(" ", str(text or "")).strip()[:NAME_CAP].strip()


def _same(left: str, right: str) -> bool:
    return left.casefold() == right.casefold()


def _day(at: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(at))


def _objects(data: Any, now: float) -> List[Dict[str, Any]]:
    """The valid objects of a read file, runs older than `KEEP_DAYS` dropped, an object without a run dropped. Anything that is not the shape is skipped, never raised."""
    found = data.get("objects") if isinstance(data, dict) else None
    out: List[Dict[str, Any]] = []
    limit = now - KEEP_DAYS * 86400
    for item in found if isinstance(found, list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("system"), str) or not isinstance(item.get("job"), str) or not item["job"]:
            continue
        runs = []
        for run in item.get("runs") if isinstance(item.get("runs"), list) else []:
            if isinstance(run, dict) and isinstance(run.get("seconds"), int) and not isinstance(run.get("seconds"), bool) and isinstance(run.get("at"), (int, float)) and run["at"] >= limit:
                runs.append(run)
        if runs:
            runs.sort(key=lambda run: -run["seconds"])
            updated = item.get("updated") if isinstance(item.get("updated"), (int, float)) else 0
            out.append({"system": item["system"], "env": str(item.get("env") or ""), "job": item["job"][:NAME_CAP], "updated": updated, "runs": runs[:KEEP_RUNS]})
    return out


def read(root: Path, now: Optional[float] = None) -> List[Dict[str, Any]]:
    """The objects, newest first. Nothing when the file is missing or damaged. One small read."""
    path = file_of(root)
    try:
        if not path.is_file():
            return []
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    found = _objects(data, time.time() if now is None else now)
    found.sort(key=lambda item: -item["updated"])
    return found


def note(root: Path, system: str, env: str, job: str, seconds: int, atleast: bool, least: int, at: Optional[float] = None, run_id: str = "") -> bool:
    """Keep one run. `least`: the whole time a run needs to be kept (`watch.warm_minutes` in seconds). True when the file was written. Never raises: a record that cannot be kept is no fault of the watch."""
    try:
        job = clean_name(job)
        seconds = int(seconds)
        if not job or not system or seconds < max(1, int(least)):
            return False
        now = time.time() if at is None else float(at)
        run = {"seconds": seconds, "at": now, "date": _day(now), "atleast": bool(atleast), "id": str(run_id or "")}
        path = file_of(root)
        with state_lock(path):
            try:
                data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
            except ValueError:
                data = {}  # a damaged file is not worth keeping: its records cannot be read anyway
            objects = _objects(data, now)
            mine = next((item for item in objects if item["system"] == system and item["env"] == str(env or "") and _same(item["job"], job)), None)
            if mine is None:
                mine = {"system": system, "env": str(env or ""), "job": job, "updated": now, "runs": []}
            else:
                objects.remove(mine)
            runs = [item for item in mine["runs"] if not (run["id"] and item.get("id") == run["id"])]  # the same watch again (watched again after a give-up): its new time replaces the old
            if len(runs) >= KEEP_RUNS and seconds <= min(item["seconds"] for item in runs):
                if mine["runs"]:
                    objects.append(mine)
                return False
            runs.append(run)
            runs.sort(key=lambda item: -item["seconds"])
            mine.update(runs=runs[:KEEP_RUNS], updated=now)
            objects.append(mine)
            if len(objects) > MAX_OBJECTS:
                objects.sort(key=lambda item: item["updated"])
                objects = objects[len(objects) - MAX_OBJECTS:]
            objects.sort(key=lambda item: -item["updated"])
            atomic_write(path, {"version": 1, "objects": objects})
        return True
    except Exception:  # noqa: BLE001 - a file that cannot be read or written is the watch's smallest worry
        return False


# -- what the agent is told ------------------------------------------------------------------------------------------


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, command=cli_command(), **values)


def longest(item: Dict[str, Any]) -> Dict[str, Any]:
    return item["runs"][0]


def _minutes(run: Dict[str, Any]) -> int:
    return max(1, int(round(run["seconds"] / 60.0)))


def _shown(text: str) -> str:
    return text if len(text) <= SHOW_NAME else text[:SHOW_NAME - 1] + "…"


def _one(item: Dict[str, Any], env: bool) -> str:
    run = longest(item)
    return say("longjob.item", job=_shown(item["job"]), env=(" " + item["env"].upper()) if env and item["env"] else "", minutes=_minutes(run), least=say("longjob.least") if run.get("atleast") else "")


def connection_line(root: Path, alias: str) -> str:
    """The long jobs of one connection, to come with its details (the first call that reaches it, or a prompt that names it). Empty when there are none."""
    try:
        mine = [item for item in read(root) if item["system"] == alias]
        if not mine:
            return ""
        mine.sort(key=lambda item: -longest(item)["seconds"])
        more = len(mine) - SHOW_CAP
        return say("longjob.connection", jobs="; ".join(_one(item, True) for item in mine[:SHOW_CAP]) + (say("longjob.more", count=more) if more > 0 else ""))
    except Exception:  # noqa: BLE001 - a hint is never worth a fault
        return ""


def names_in(root: Path, state: Dict[str, Any], text: str, systems: Optional[List[str]] = None) -> str:
    """One line for each job of the file that `text` (a prompt or a command) names and that this chat was not told of yet: the longest run, and to hand it to the job watch. `state`: the chat's
    marks (kept by the caller, in its session state). Empty when nothing is named. Reads the file once, and only when it is there."""
    try:
        if not text or not file_of(root).is_file():
            return ""
        lowered = text.casefold()
        marks = state.setdefault("told", [])
        lines = []
        for item in read(root):
            if systems is not None and item["system"] not in systems:
                continue
            if len(item["job"]) < MIN_NAME or item["job"].casefold() not in lowered:
                continue
            key = "|".join((item["system"], item["env"], item["job"].casefold()))
            if key in marks:
                continue
            marks.append(key)
            run = longest(item)
            lines.append(say("longjob.named", job=_shown(item["job"]), minutes=_minutes(run), least=say("longjob.least") if run.get("atleast") else ""))
        del marks[:-TOLD_CAP]
        return "\n".join(lines[:SHOW_CAP])
    except Exception:  # noqa: BLE001
        return ""


def repeated(state: Dict[str, Any], command: str) -> str:
    """The same query run for the third time in a chat: one hint to use the job watch. `state`: the chat's marks. Counts at most `SEEN_CAP` different queries."""
    try:
        normal = " ".join(str(command or "").split()).casefold()
        if not normal:
            return ""
        key = hashlib.sha1(normal.encode("utf-8", "replace")).hexdigest()[:16]
        seen = state.setdefault("seen", {})
        count = int(seen.get(key, 0)) + 1
        seen.pop(key, None)
        seen[key] = count  # the newest last: the oldest go first when there are too many
        while len(seen) > SEEN_CAP:
            seen.pop(next(iter(seen)))
        return say("longjob.repeat", times=count) if count == REPEAT_AT else ""
    except Exception:  # noqa: BLE001
        return ""
