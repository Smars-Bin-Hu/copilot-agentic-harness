"""The files of a task in autorun that the gate and the task module both read and write (1.8): TODO.md steps, QUESTIONS.md, the run ledger, the tally of the running worker call,
and the held-call line. Here, in core, so that the gate does not import the task module (a module imports only core). Standard library plus `core.tasks`, `core.state` only.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import tasks
from .state import atomic_write, read_state, state_lock, state_path

STEP = re.compile(r"^\s*[-*]\s+\[( |x|X|\?)\]\s*(.*)$")
MODEL = re.compile(r"\s*\(model:\s*([^\s()]+)\)\s*$")
CHECK = re.compile(r"\s*\[check\]\s*", re.IGNORECASE)  # `[check]` anywhere in a step line: a checkpoint after this step (the last step always has one)
FILES = re.compile(r"\s*\(files:\s*([^()]*)\)\s*$")  # `(files: a.sql, sub/b.md)`: the scope of the step, paths below the task folder; with `(model: x)`, in either order
QUESTION = re.compile(r"^\s*[-*]\s+\[( |x|X)\]\s+Q(\d+)\s+\((step|check)\s+(\d+)\)\s*(.*)$")  # `(check N)`: a question of the checkpoint after step N (the checks there were used up)
PLACEHOLDER = re.compile(r"^<[^<>]*>$")  # the line the template comes with: not a step yet
STEP_SHOWN = 120
QUESTIONS_FILE = "QUESTIONS.md"
LEDGER_FILE = "autorun-run.jsonl"
TALLY_FILE = "autorun-call.json"  # the tally of the one worker call of a run before several could run at once; still read, and written when no call is known
TALLY_CALL_FILE = "autorun-call-{call}.json"  # what one worker call did so far: files edited, calls refused, calls held (the `end` line of the ledger reads it)
HELD_SHOWN = 200


def state_dir(root: Path, task: str) -> Path:
    return tasks.task_dir(root, task) / tasks.STATE_DIR


def scope_files(text: str) -> List[str]:
    """The paths of a `(files: ...)` note: split at commas, `./` and a leading slash cut, `\\` read as `/`, each once."""
    found: List[str] = []
    for part in str(text).split(","):
        path = part.strip().replace("\\", "/")
        while path.startswith("./"):
            path = path[2:]
        path = path.lstrip("/")
        if path and path not in found:
            found.append(path)
    return found


def steps_of(root: Path, task: str) -> List[Dict[str, Any]]:
    """The steps of TODO.md: {done, parked, text, model, files, check, n}. `[?]` is parked (`done` stays False); the trailing notes `(model: x)` and `(files: a, b)` (either order) are cut from the text;
    `files` is the scope of the step, [] when the step names none. `check`: the line holds `[check]` (cut from the text, wherever it stands): a checkpoint comes after this step; True for the last step too.
    A line that is not a checkbox is not a step."""
    try:
        text = (tasks.task_dir(root, task) / tasks.TODO_FILE).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    found: List[Dict[str, Any]] = []
    for line in text.splitlines():
        match = STEP.match(line)
        if not match:
            continue
        body = match.group(2).strip()
        check = bool(CHECK.search(body))
        if check:
            body = CHECK.sub(" ", body).strip()
        model = ""
        files: List[str] = []
        for _note in range(2):  # each note once, in either order
            tail = MODEL.search(body)
            if tail and not model:
                model = tail.group(1)
                body = body[: tail.start()].strip()
                continue
            tail = FILES.search(body)
            if tail and not files:
                files = scope_files(tail.group(1))
                body = body[: tail.start()].strip()
                continue
            break
        if body and not PLACEHOLDER.match(body):
            found.append({"done": match.group(1) in ("x", "X"), "parked": match.group(1) == "?", "text": body, "model": model, "files": files, "check": check, "n": len(found) + 1})
    if found:
        found[-1]["check"] = True  # the last step always has a checkpoint: an old plan with no `[check]` has one at the end
    return found


def open_steps_of(steps: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [step for step in steps if not step["done"] and not step["parked"]]


def questions_of(root: Path, task: str) -> List[Dict[str, Any]]:
    """QUESTIONS.md: {id, n, step, checkpoint, text, took, answer, open, held}. `checkpoint` is the step number of the checkpoint for a `(check N)` line, else None (and `step` is N for both). An unreadable file has none."""
    try:
        text = (tasks.task_dir(root, task) / QUESTIONS_FILE).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    found = []
    for line in text.splitlines():
        match = QUESTION.match(line)
        if not match:
            continue
        body, _sep, answer = match.group(5).partition(" | answer:")
        asked, sep, took = body.rpartition(" | took:")
        if not sep:
            asked, took = body, ""
        asked = asked.strip()
        found.append({
            "id": f"Q{match.group(2)}", "n": int(match.group(2)), "step": int(match.group(4)), "checkpoint": int(match.group(4)) if match.group(3) == "check" else None, "text": asked, "took": took.strip(), "answer": answer.strip(),
            "open": match.group(1) == " ", "held": asked.startswith("[held:"),
        })
    return found


def ledger_append(root: Path, task: str, row: Dict[str, Any]) -> None:
    """Never raises: a missing line must not stop a run."""
    try:
        path = state_dir(root, task) / LEDGER_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
    except Exception:  # noqa: BLE001
        pass


def ledger_read(root: Path, task: str) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    try:
        with (state_dir(root, task) / LEDGER_FILE).open(encoding="utf-8") as handle:
            for line in handle:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    rows.append(row)
    except OSError:
        pass
    return rows


def tally_name(call: Any = None) -> str:
    """The file of the tally of call number `call`; the old single file when no call is given."""
    return TALLY_CALL_FILE.format(call=call) if isinstance(call, int) and not isinstance(call, bool) and call > 0 else TALLY_FILE


def _json_file(path: Path) -> Dict[str, Any]:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def tally_of(root: Path, task: str, call: Any = None) -> Dict[str, Any]:
    """The tally of worker call `call` (its own file; the old single file when that holds this call). `call` left out: the call that is open now, as the ledger says (the last one when several are).
    No call open and none given: the old single file."""
    if call is None:
        started = open_call(root, task)
        call = started.get("call") if started else None
    if isinstance(call, int) and not isinstance(call, bool) and call > 0:
        found = _json_file(state_dir(root, task) / tally_name(call))
        if found:
            return found
        legacy = _json_file(state_dir(root, task) / TALLY_FILE)
        return legacy if legacy.get("call") == call else {}
    return _json_file(state_dir(root, task) / TALLY_FILE)


def tally_add(root: Path, task: str, key: str, value: Any = 1, call: Any = None) -> None:
    """`key` is `files` (a path is added once), `denied` or `held` (a count), for worker call `call`; left out, for the call that is open now (the last one: the same as before several could run at once). Never raises."""
    try:
        if call is None:
            started = open_call(root, task)
            call = started.get("call") if started else None
        path = state_dir(root, task) / tally_name(call)
        with state_lock(path):  # (hook concurrency) the calls of a worker session are judged at once: read, change and write back is one step. Nothing inside takes another lock
            found = _json_file(path) or (tally_of(root, task, call) if call is not None else {})  # a run begun before the tally had a file for each call goes on in its one file
            if key == "files":
                files = found.setdefault("files", [])
                if value not in files:
                    files.append(value)
            else:
                found[key] = int(found.get(key, 0)) + int(value)
            atomic_write(path, found)
    except Exception:  # noqa: BLE001
        pass


def open_calls_of(root: Path, task: str) -> List[Dict[str, Any]]:
    """The `start` lines that have no `end` line yet, oldest first. A `start` is closed by the next `end` of the same call number, so a number used again by a later run is not hidden by the end of the first."""
    pending: Dict[Any, Dict[str, Any]] = {}
    for row in ledger_read(root, task):
        if row.get("event") == "start":
            pending.pop(row.get("call"), None)
            pending[row.get("call")] = row
        elif row.get("event") == "end":
            pending.pop(row.get("call"), None)
    return list(pending.values())


def open_call(root: Path, task: str) -> Optional[Dict[str, Any]]:
    """The last `start` line that has no `end` line yet."""
    started = open_calls_of(root, task)
    return started[-1] if started else None


def call_row(root: Path, task: str, call: Any) -> Optional[Dict[str, Any]]:
    """The last `start` line of worker call number `call`."""
    found = [row for row in ledger_read(root, task) if row.get("event") == "start" and row.get("call") == call]
    return found[-1] if found else None


def worker_call_of(data: Optional[Dict[str, Any]], session: str) -> Optional[int]:
    """The number of the worker call whose subagent session is `session` (the task state says so: `autorun.calls`), or None. Reads only."""
    run = data.get("autorun") if isinstance(data, dict) else None
    calls = run.get("calls") if isinstance(run, dict) else None
    if not session or not isinstance(calls, dict):
        return None
    for call in calls.values():
        if isinstance(call, dict) and call.get("agent") == session and isinstance(call.get("n"), int):
            return int(call["n"])
    return None


def child_type(root: Path, surface: str, state: Dict[str, Any]) -> str:
    """The agent type (lower case) the parent recorded for this subagent session (`subagents.active[].child_session_id`, set when the child's first prompt claimed its `SubagentStart`), or "" when it is not
    known (the entry is gone: the parent's Stop clears them, and a Copilot CLI subagent runs on after it). A session that is no subagent has none. Reads only; never raises."""
    try:
        parent, own = str(state.get("parent_session_id") or ""), str(state.get("session_id") or "")
        if not parent or not own:
            return ""
        found = read_state(state_path(root, surface, parent), surface, parent)
        for entry in found["subagents"]["active"]:
            if entry.get("child_session_id") == own:
                return str(entry.get("agent_type") or "").strip().lower()
    except Exception:  # noqa: BLE001
        pass
    return ""


def has_open_calls(data: Optional[Dict[str, Any]]) -> bool:
    """Does the task hold a worker call (`autorun.calls`)? Reads only."""
    run = data.get("autorun") if isinstance(data, dict) else None
    return isinstance(run, dict) and bool(run.get("calls"))


def one_line(text: str, limit: int = HELD_SHOWN) -> str:
    return " ".join(str(text).split())[:limit]


def park_held_call(root: Path, task: str, tool: str, summary: str, denied: bool = False, call: Any = None) -> None:
    """A call of the worker was held (or refused): a line in QUESTIONS.md for the person, `took: held`. The next number, the running step (else the first open one).
    `took: held`, not `none`: a held call is an open question for the end, never the park of a step
    (the worker may have found another way and finished it). Only the worker's own `took: none` parks. The same call twice in a row is one line. Counts it in the tally of worker call `call`
    (the step of that call; when it is not known, the call that is open now). Never raises."""
    try:
        tally_add(root, task, "denied" if denied else "held", call=call)
        what = f"[held: {one_line(tool, 60)}] {one_line(summary)}"
        path = tasks.task_dir(root, task) / QUESTIONS_FILE
        if not path.parent.is_dir():
            return  # no folder of the task: the write could not be made (the lock must not make the folder)
        with state_lock(path):  # (hook concurrency) the check of the last line and the write are one step, for held calls that are judged at once. The count in the tally was made above, outside: this lock is the innermost
            asked = questions_of(root, task)
            if asked and asked[-1]["text"] == what:
                return
            started = (call_row(root, task, call) if call is not None else None) or open_call(root, task)
            step = started.get("step") if started else None
            if not isinstance(step, int):
                open_ones = open_steps_of(steps_of(root, task))
                step = open_ones[0]["n"] if open_ones else 0
            number = max([item["n"] for item in asked], default=0) + 1
            try:
                existing = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                existing = ""
            head = existing if existing.strip() else "# Open questions\n\n"
            if not head.endswith("\n"):
                head += "\n"
            path.write_bytes(f"{head}- [ ] Q{number} (step {step}) {what} | took: held\n".encode("utf-8"))  # the text as written: Windows must not turn \n into \r\n
    except Exception:  # noqa: BLE001
        pass


def park_step(root: Path, task: str, number: int) -> bool:
    """Mark step `number` of TODO.md parked: `[ ]` becomes `[?]` on its line (the rest of the line is kept as it is). True when it was changed; False when the step is not open, or the file cannot be written. Never raises."""
    try:
        path = tasks.task_dir(root, task) / tasks.TODO_FILE
        with state_lock(path):
            raw = path.read_bytes().decode("utf-8", errors="replace")
            lines = raw.splitlines(keepends=True)
            count = 0
            for index, line in enumerate(lines):
                match = STEP.match(line.rstrip("\r\n"))
                if not match:
                    continue
                body = match.group(2).strip()
                body = CHECK.sub(" ", body).strip()
                for _note in range(2):
                    tail = MODEL.search(body) or FILES.search(body)
                    if not tail:
                        break
                    body = body[: tail.start()].strip()
                if not body or PLACEHOLDER.match(body):
                    continue
                count += 1
                if count != number:
                    continue
                if match.group(1) != " ":
                    return False
                start = line.index("[")
                lines[index] = line[:start] + "[?]" + line[start + 3:]
                path.write_bytes("".join(lines).encode("utf-8"))  # as written: Windows must not turn \n into \r\n
                return True
    except Exception:  # noqa: BLE001
        pass
    return False


def append_question(root: Path, task: str, step: int, text: str, took: str = "none", checkpoint: bool = False) -> Optional[str]:
    """A question for the person at the end of QUESTIONS.md: `- [ ] Q<next> (step N) <text> | took: <took>`, or `(check N)` for a checkpoint. The same text that is already there and still open is not written twice.
    Returns the id (`Q3`), or None when nothing was written. Never raises."""
    try:
        path = tasks.task_dir(root, task) / QUESTIONS_FILE
        if not path.parent.is_dir():
            return None
        what = one_line(text, 400)
        with state_lock(path):
            asked = questions_of(root, task)
            for item in asked:
                if item["open"] and item["text"] == what and item["step"] == step:
                    return item["id"]
            number = max([item["n"] for item in asked], default=0) + 1
            try:
                existing = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                existing = ""
            head = existing if existing.strip() else "# Open questions\n\n"
            if not head.endswith("\n"):
                head += "\n"
            path.write_bytes(f"{head}- [ ] Q{number} ({'check' if checkpoint else 'step'} {step}) {what} | took: {took}\n".encode("utf-8"))
            return f"Q{number}"
    except Exception:  # noqa: BLE001
        return None
