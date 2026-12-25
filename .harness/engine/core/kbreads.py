"""Which knowledge base files a tool call read (M8-8).

The call log leaves no trace of what a call touched. This is the one exception: a path inside a knowledge base is
kept, so a team can see which files nobody reads and which a failed task never opened. Names only, never content.

A knowledge base is a repository registered with `knowledge_base: true` (target.json) or the folder `knowledge-base/`.
What is seen: the paths of read and search tools, and paths written out in a terminal command (`cat knowledge-base/x.md`;
after `cd <folder>` a name is also looked for in that folder), and the cards `harness kb show` and `harness kb cicd` printed, which the command does not name.
What is not: a file a command reaches without naming it (`grep -r` over a folder names the folder, not each file).
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import config, procenv, targets, tasks
from .events import HookEvent
from .logs import read_lines, session_files

READ_KINDS = ("read", "search", "terminal")
MAX_PATHS = 20
SKIPPED_PARTS = (".git",)
SHOW = re.compile(r"\bkb\s+(?:show|cicd)\s")
SHOWN_CARD = re.compile(r'"(?:card": "([^"#]+)#|from": "([^"]+/steps\.jsonl)")')  # as `harness kb show` and `harness kb cicd` print it
MAX_ANSWER = 400_000  # characters of an answer looked through
_WORDS = re.compile(r"""[^\s"'`;|&<>()=,]+""")


def named(event: HookEvent) -> List[str]:
    found = list(event.paths)
    if event.tool_kind == "terminal" and event.command:
        found += [word for word in _WORDS.findall(event.command) if "/" in word or "\\" in word or "." in word]
        if SHOW.search(event.command):
            found += list(dict.fromkeys((card or steps for card, steps in SHOWN_CARD.findall(event.tool_response[:MAX_ANSWER]))))
    return found


def moved_to(command: str, homes: List[Path]) -> List[Path]:
    """The folders a terminal command goes into with `cd <folder>`, last first: `cd kb/domains/orders && cat domain.yaml`
    reads `kb/domains/orders/domain.yaml`, so a name after it is looked for there too (W6-07: one call, four files)."""
    words = _WORDS.findall(command)
    found: List[Path] = []
    for word, target in zip(words, words[1:]):
        if word not in ("cd", "pushd") or target.startswith("-"):
            continue
        path = procenv.expanded(target)
        for home in [] if path.is_absolute() else found[:1] + homes:
            if (home / path).is_dir():
                path = home / path
                break
        if path.is_absolute() and path.is_dir():
            found.insert(0, path)
    return found


def inside(bases: List[Tuple[str, Path]], path: Path) -> str:
    """`<knowledge base>/<path in it>` (a folder ends with `/`), or "" when the path is in none."""
    for name, folder in bases:
        try:
            relative = path.relative_to(folder)
        except ValueError:
            continue
        if any(part in SKIPPED_PARTS for part in relative.parts):
            return ""
        text = relative.as_posix()
        if text == ".":
            return name + "/"
        return f"{name}/{text}" + ("/" if path.is_dir() else "")
    return ""


def of_event(root: Path, event: HookEvent) -> List[str]:
    """The knowledge base paths a finished tool call named. Empty for anything else. Never raises."""
    try:
        if event.event != "PostToolUse" or event.tool_kind not in READ_KINDS:
            return []
        candidates = named(event)
        if not candidates:
            return []
        if config.load_policy(root, "observe").get("knowledge_base_reads", True) is False:
            return []
        bases = [(name, folder.resolve()) for name, folder in targets.knowledge_bases(root) if folder.is_dir()]
        if not bases:
            return []
        homes = [Path(event.cwd)] if event.cwd and Path(event.cwd).is_dir() else []
        homes.append(root)
        if event.tool_kind == "terminal" and event.command:
            homes = moved_to(event.command, homes) + homes
        found: List[str] = []
        for raw in candidates:
            path = Path(raw)
            for candidate in ([path] if path.is_absolute() else [home / path for home in homes]):
                try:
                    resolved = candidate.resolve()
                    if not resolved.exists():
                        continue
                except OSError:
                    continue
                key = inside(bases, resolved)
                if key and key not in found:
                    found.append(key)
                break
            if len(found) >= MAX_PATHS:
                break
        return found
    except Exception:  # noqa: BLE001 - a line in a log; never in the way of a hook
        return []


# --- reading the log back ---------------------------------------------------------------------


def task_name(task: str) -> str:
    return task.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def pickups(root: Path) -> Dict[str, List[Tuple[str, str]]]:
    """session id -> [(when, task)] from the `sessions` list of every task: the moments a session picked a task up."""
    found: Dict[str, List[Tuple[str, str]]] = {}
    for folder in tasks.folders(root):
        data = tasks.read(root, folder) or {}
        for item in data.get("sessions") or []:
            found.setdefault(str(item.get("session_id", "")), []).append((str(item.get("at", "")), task_name(folder)))
    for items in found.values():
        items.sort()
    return found


def picked_up(items: List[Tuple[str, str]], when: str) -> str:
    """The task a session had picked up by `when`. A session that opens a task in its first prompt has no task on that prompt."""
    name = ""
    for at, task in items:
        if at <= when:
            name = task
    return name


def reads_by_task(root: Path, days: Optional[int] = None) -> Dict[str, Dict[str, Any]]:
    """path -> {reads, tasks, sessions}. The task of a read is the task of the prompt it came after; when that prompt had
    none (the task was opened in it), the task the session picked up before the read."""
    known = pickups(root)
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat() if days is not None else ""
    found: Dict[str, Dict[str, Any]] = {}
    for _surface, path in session_files(root):
        task = ""
        for row in read_lines(path):
            if row.get("event") == "UserPromptSubmit" and not row.get("from_subagent") and not row.get("continuation"):
                task = task_name(row["task"]) if row.get("task") else ""
            if since and row.get("at", "") < since:
                continue
            for name in row.get("kb") or []:
                entry = found.setdefault(str(name), {"reads": 0, "tasks": set(), "sessions": set()})
                entry["reads"] += 1
                entry["sessions"].add(path.stem)
                owner = task or picked_up(known.get(path.stem, []), row.get("at", ""))
                if owner:
                    entry["tasks"].add(owner)
    return found


def last_by_domain(root: Path) -> Dict[str, str]:
    """domain, in lower case -> the time a tool call last read a file of it."""
    found: Dict[str, str] = {}
    for _surface, path in session_files(root):
        for row in read_lines(path):
            for name in row.get("kb") or []:
                parts = str(name).split("/")
                if len(parts) > 2 and parts[1] == "domains" and parts[2]:
                    key = parts[2].lower()
                    found[key] = max(found.get(key, ""), str(row.get("at", "")))
    return found


def of_task(root: Path, task: str) -> List[Dict[str, Any]]:
    """The knowledge base files one task read, most read first."""
    name = task_name(task)
    return [
        {"file": path, "reads": entry["reads"]}
        for path, entry in sorted(reads_by_task(root).items(), key=lambda item: (-item[1]["reads"], item[0]))
        if name in entry["tasks"] and not path.endswith("/")
    ]
