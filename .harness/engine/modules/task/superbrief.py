"""The brief of one task for the super agent (1.8.40): a few fixed lines read from the task folder and the board row, at most BRIEF_CHARS. A line with nothing to say is not written; a file that cannot be read gives `unreadable`.
`brief(root, row)` never raises. `chosen(...)` picks which tasks get one."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from core import tasks

BRIEF_CHARS = 700
READ_BYTES = 64 * 1024  # most that is read of one file
LOG_CHARS, QUESTION_CHARS, ERROR_CHARS = 240, 160, 120
MAX_BRIEFS = 3
MAX_MANY = 8  # a request that names more than MAX_BRIEFS tasks, or says "all", carries this many
NEXT_CHARS = 120  # the text of the next TODO step
STEP = re.compile(r"\s*[-*+]\s*\[([ xX?])\]\s*(.*)")  # one step of a task's TODO.md: `- [ ]`, `- [x]`, or `- [?]` (an open question)
PREFIX_MIN = 12  # a name given by its first characters must be at least this long
LOG_MARKERS = ("<!-- New entries go here -->", "<!-- 新条目写在这里 -->")  # the en and zh templates (`contracts/templates/task/<lang>/LOG.md`)
TASK_FIELDS = ((("Status", "状态"), "status"), (("Doing now", "现在在做"), "doing now"), (("Next step", "下一步"), "next"), (("Updated", "更新"), "updated"))  # en and zh labels of TASK.md
SHORT_MIN = 4  # a shorter prefix is taken only when it fits one open task
WORD = re.compile(r"[A-Za-z0-9_.\-]+")  # ASCII only: Chinese next to a name must not stick to it


def clip(text: Any, limit: int) -> str:
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= limit else flat[:limit - 1].rstrip() + "…"


def read(path: Path) -> Optional[str]:
    """The first READ_BYTES of a file as text. None: it is not there. `""` is a file with nothing; an error other than a missing file raises OSError."""
    try:
        with open(path, "rb") as handle:
            return handle.read(READ_BYTES).decode("utf-8", errors="replace")
    except FileNotFoundError:
        return None


def task_lines(text: Optional[str]) -> List[str]:
    if text is None:
        return ["status: unreadable"]
    found: Dict[str, str] = {}
    for line in text.splitlines():
        for labels, key in TASK_FIELDS:
            for label in labels:
                for colon in (":", "："):  # the zh template has a full-width colon
                    prefix = f"- **{label}**{colon}"
                    if line.startswith(prefix) and key not in found:
                        value = line[len(prefix):].strip()
                        if value and not value.startswith("<"):  # the template's own hint is not an answer
                            found[key] = clip(value, 200)
    return [f"{key}: {found[key]}" for _label, key in TASK_FIELDS if key in found]


def log_line(text: Optional[str]) -> str:
    """The newest entry of LOG.md: what follows the marker, up to the next entry heading."""
    marker = next((one for one in LOG_MARKERS if text and one in text), "")
    if not marker:
        return ""
    entry: List[str] = []
    for line in text.split(marker, 1)[1].splitlines():
        if line.startswith("## ") and any(item.strip() for item in entry):
            break
        if line.strip():
            entry.append(line.strip().lstrip("#").strip())
    return "last log: " + clip(" ".join(entry), LOG_CHARS) if entry else ""


def question_line(text: Optional[str]) -> str:
    for line in (text or "").splitlines():
        stripped = line.strip()
        if stripped.startswith("- [ ]"):
            return "open question: " + clip(stripped[5:], QUESTION_CHARS)
    return ""


def chat_line(row: Dict[str, Any]) -> str:
    chat = row.get("chat")
    if not isinstance(chat, dict):
        return ""
    if not chat.get("bound"):
        return "chat: none"
    state = str(chat.get("state") or "")
    state = {"busy": "working"}.get(state, state)
    if state == "error":
        error = chat.get("error") if isinstance(chat.get("error"), dict) else {}
        return "chat: error" + (": " + clip(error.get("message"), ERROR_CHARS) if error.get("message") else "")
    return f"chat: {state or 'idle'}"


def todo_lines(text: Optional[str]) -> List[str]:
    """How far the task's TODO.md is, and what comes next: `todo: <done>/<all> steps done` and `todo next: <first step that is not done>` (`todo next (open question): ...` for a `[?]` step). One pass over the text read (64 KB at most).
    No file, or no checkbox line, gives none. A step that is only the template's hint (`<step 1>`) is not a step."""
    done = total = 0
    first = ""
    for line in (text or "").splitlines():
        found = STEP.match(line)
        if not found:
            continue
        step = found.group(2).strip()
        if not step or (step.startswith("<") and step.endswith(">")):
            continue
        total += 1
        if found.group(1) in "xX":
            done += 1
        elif not first:
            first = ("todo next (open question): " if found.group(1) == "?" else "todo next: ") + clip(step, NEXT_CHARS)
    if not total:
        return []
    return [f"todo: {done}/{total} steps done"] + ([first] if first else [])


NEW_CHAT_BRIEF_CHARS = 1500  # the head start of a new chat that takes a task over (`handover`)
HANDOVER_HEAD = "Where the task stands now (a head start from its files; read TASK.md and the other files as usual, they win):"


def file_lines(folder: Path) -> List[str]:
    """The lines read from TASK.md, LOG.md and QUESTIONS.md of a task folder, 64 KB each at most. A file that cannot be read gives an `unreadable` line, a file that is not there none."""
    lines: List[str] = []
    for name, make in (("TASK.md", task_lines), ("LOG.md", log_line), ("QUESTIONS.md", question_line)):
        try:
            text = read(folder / name)
        except (OSError, ValueError):
            lines.append("status: unreadable" if name == "TASK.md" else "last log: unreadable" if name == "LOG.md" else "open question: unreadable")
            continue
        if name == "TASK.md":
            lines += task_lines(text)
        else:
            line = make(text)
            if line:
                lines.append(line)
    return lines


def handover(root: Path, task: str, limit: int = NEW_CHAT_BRIEF_CHARS) -> str:
    """The head start for a new chat that takes the task over (1.9, from the session router of 1.8.60): a fixed line, then status, doing now, next, the newest LOG entry and the first open question,
    at most `limit` characters (cut with `…`). It never raises and never says the files can be skipped: the task files win. `task` is the repository-relative path of the task folder."""
    try:
        lines = [line for line in file_lines(tasks.task_dir(Path(root), task)) if not line.startswith("updated:")]
        text = "\n".join([HANDOVER_HEAD] + lines)
    except Exception:  # noqa: BLE001 - a brief must never stop a message
        text = HANDOVER_HEAD + "\nstatus: unreadable"
    return text if len(text) <= limit else text[:max(limit, 1) - 1].rstrip() + "…"


def brief(root: Path, row: Dict[str, Any]) -> str:
    """The brief of the task of `row`, at most BRIEF_CHARS (cut with `…`). Reads TASK.md, LOG.md and QUESTIONS.md of the task folder, 64 KB each at most."""
    try:
        folder = tasks.task_dir(Path(root), str(row.get("task") or ""))
        lines = file_lines(folder)
        if row.get("paused_since"):
            lines.append(f"paused: since {row.get('paused_since')}" + (f" by {row['paused_by']}" if row.get("paused_by") else ""))
        found = chat_line(row)
        if found:
            lines.append(found)
        try:
            todo = "\n".join(todo_lines(read(folder / "TODO.md")))
        except (OSError, ValueError):
            todo = ""
        text = "\n".join(lines)
        if not todo:
            return text if len(text) <= BRIEF_CHARS else text[:BRIEF_CHARS - 1].rstrip() + "…"
        room = BRIEF_CHARS - len(todo) - 1  # the two TODO lines stay; the older parts are cut
        return (text if len(text) <= room else text[:max(room - 1, 0)].rstrip() + "…") + "\n" + todo
    except Exception:  # noqa: BLE001 - a brief must never stop a turn
        return "status: unreadable"


def named(words: str, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The open rows the person's words name, in the order they are named (board order within one word): the name as a whole word; its first PREFIX_MIN or more characters (all rows that fit);
    or its first SHORT_MIN or more characters when exactly one row fits. Case does not matter."""
    found: List[Dict[str, Any]] = []
    names = [(row, str(row.get("name") or row.get("task") or "").lower()) for row in rows]
    for token in WORD.findall(str(words or "").lower()):
        exact = [row for row, name in names if name and token == name]
        fits = [row for row, name in names if name and name.startswith(token)] if len(token) >= SHORT_MIN else []
        hit = exact or (fits if len(token) >= PREFIX_MIN or len(fits) == 1 else [])
        found += [row for row in hit if row not in found]
    return found


def chosen(words: str, rows: List[Dict[str, Any]], waiting: str = "", only_waiting: bool = False, everyone: bool = False, order: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """The rows that get a brief, at most MAX_BRIEFS: the ones the words name, then the top waiting task (`waiting`: its name) when it was not named.
    `only_waiting`: only that one (the summary has no words).
    More than MAX_BRIEFS named, or `everyone` (the words say "all"): up to MAX_MANY, the named ones first in the order named; with `everyone` and room left the other open rows, those in `order` (names, longest-waiting first) before the rest in board order."""
    open_rows = [row for row in rows if isinstance(row, dict) and row.get("status") == "open"]
    top = next((row for row in open_rows if waiting and str(row.get("name") or row.get("task")) == waiting), None)
    if only_waiting:
        return [top] if top else []
    picked = named(words, open_rows)
    if everyone or len(picked) > MAX_BRIEFS:
        picked = picked[:MAX_MANY]
        if everyone:
            rank = {str(name): index for index, name in enumerate(order or [])}
            rest = [row for row in open_rows if row not in picked]
            rest.sort(key=lambda row: rank.get(str(row.get("name") or row.get("task")), len(rank)))  # stable: the rest stay in board order
            picked += rest[:MAX_MANY - len(picked)]
        return picked
    if top is not None and top not in picked:
        return picked[:MAX_BRIEFS - 1] + [top]
    return picked[:MAX_BRIEFS]
