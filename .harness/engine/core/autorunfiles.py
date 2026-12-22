"""The files of a task in autorun that the gate and the task module both read and write (1.8): TODO.md steps, QUESTIONS.md, the run ledger, the tally of the running worker call,
and the held-call line. Here, in core, so that the gate does not import the task module (a module imports only core). Standard library plus `core.tasks`, `core.state` only.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import tasks
from .messages import text as say
from .paths import utc_now
from .state import atomic_write, read_state, state_lock, state_path

STEP = re.compile(r"^\s*[-*]\s+\[( |x|X|\?|-)\]\s*(.*)$")
MODEL = re.compile(r"\s*\(model:\s*([^\s()]+)\)\s*$")
CHECK = re.compile(r"\s*\[check\]\s*", re.IGNORECASE)  # `[check]` anywhere in a step line: a checkpoint after this step (the last step always has one)
FILES = re.compile(r"\s*\(files:\s*([^()]*)\)\s*$")  # `(files: a.sql, sub/b.md)`: the scope of the step, paths below the task folder; with `(model: x)`, in either order
QUESTION = re.compile(r"^\s*[-*]\s+\[( |x|X)\]\s+([QH]\d+)\s+\((step|check)\s+(\d+)\)\s*(.*)$")  # `(check N)`: a question of the checkpoint after step N (the checks there were used up). `H<n>`: a held line, no question (autorun fence)
NEEDS = re.compile(r"\s*\(needs:\s*(\d+(?:\s*,\s*\d+)*)\s*\)\s*$")  # `(needs: 3)` / `(needs: 3, 5)`: written by the agent, this step was done while step 3 was parked or not checked; the agent removes it itself once it has checked the step against step 3's result
NEEDS_NOTE = re.compile(r"\s*\(needs:\s*\d+(?:\s*,\s*\d+)*\s*\)")  # the same note anywhere in a line, to cut it out
NOTE_SPLIT = re.compile(r"\s\|\s(?=(?:options|why):)")  # the parts of a question line before `took:` and `answer:`: the text, then `options: ...` and `why: ...` in either order
ANSWER_MAX = 1000
OPTIONS_MAX = 12
NOW_MARK = re.compile(r"\s*(?:<-+|←)\s*(?:now|\u73b0\u5728)\s*$", re.IGNORECASE)  # the mark of the step in progress the TODO template asks for (`<- now`, the zh template's arrow and word for now), at the very end of a line: cut first, or the notes before it are not read
PLACEHOLDER = re.compile(r"^<[^<>]*>$")  # the line the template comes with: not a step yet
STEP_SHOWN = 120
QUESTIONS_FILE = "QUESTIONS.md"
LEDGER_FILE = "autorun-run.jsonl"
TALLY_FILE = "autorun-call.json"  # the tally of the one worker call of a run before several could run at once; still read, and written when no call is known
TALLY_CALL_FILE = "autorun-call-{call}.json"  # what one worker call did so far: files edited, calls refused, calls held (the `end` line of the ledger reads it)
HELD_SHOWN = 200
HELD_FULL = 4000  # the whole command of a held call, kept in the ledger (`held` row): the board shows it and sends it back to the chat as it was
OTHER_WAY = "the worker went another way"  # the answers the harness writes on a held line it closes itself (`close_held`)
TASK_CLOSED = "task closed"
ANSWERED_KEY = "answered_questions"  # task.json: the ids the person answered, written only by `autorun.answer` (and seeded once by `autorun.turn_on`); a `[x]` in QUESTIONS.md alone answers nothing
LIVE_STATES = ("on", "questions")  # the run states of a run that has not ended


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


def split_notes(body: str) -> Tuple[str, str, List[str], List[int]]:
    """`(text, model, files, needs)` of a step line without its checkbox and `[check]`: the trailing notes `(model: x)`, `(files: a, b)` and `(needs: 3, 5)` (each once, in any order) are cut from the text."""
    model = ""
    files: List[str] = []
    needs: List[int] = []
    body = NOW_MARK.sub("", body).strip()
    for _note in range(3):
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
        tail = NEEDS.search(body)
        if tail and not needs:
            needs = [int(item) for item in re.findall(r"\d+", tail.group(1))]
            body = body[: tail.start()].strip()
            continue
        break
    return body, model, files, needs


def steps_of(root: Path, task: str) -> List[Dict[str, Any]]:
    """The steps of TODO.md: {done, parked, dropped, text, model, files, needs, check, n}. `[?]` is parked (`done` stays False); `[-]` is dropped (`- [-] text (dropped: why)`; `done` and `parked` are False); the trailing notes `(model: x)`, `(files: a, b)` and `(needs: 3)` (any order) are cut from the text;
    `files` is the scope of the step, [] when the step names none; `needs` the numbers of the steps it was done without (while they were parked or not checked), [] when none. `check`: the line holds `[check]` (cut from the text,
    wherever it stands): a checkpoint comes after this step; True for the last step too. A line that is not a checkbox is not a step."""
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
        body, model, files, needs = split_notes(body)
        if body and not PLACEHOLDER.match(body):
            found.append({"done": match.group(1) in ("x", "X"), "parked": match.group(1) == "?", "dropped": match.group(1) == "-", "text": body, "model": model, "files": files, "needs": needs, "check": check, "n": len(found) + 1})
    if found:
        found[-1]["check"] = True  # the last step always has a checkpoint: an old plan with no `[check]` has one at the end
    return found


def step_state(step: Dict[str, Any], running: bool = False) -> str:
    """The state of a step (AUTORUN-API section 3), one rule for the plan view and the run card: `not_verified` (done, with `needs`), `done`, `parked`, `dropped`, `running` (a worker call is on it), else `todo`."""
    if step.get("dropped"):
        return "dropped"
    if step["done"] and step.get("needs"):
        return "not_verified"
    if step["done"]:
        return "done"
    if step["parked"]:
        return "parked"
    return "running" if running else "todo"


def step_row(step: Dict[str, Any], call: Any = None) -> Dict[str, Any]:
    """A step as the page reads it: `{n, text, files, state, needs, check, running_call}`, and the old booleans `done` and `parked` (kept one more draft). `call`: the number of the worker call that runs the step, or None."""
    return {
        "n": step["n"], "text": step["text"], "files": list(step.get("files") or []), "state": step_state(step, call is not None), "needs": list(step.get("needs") or []), "check": bool(step.get("check")),
        "running_call": call, "done": step["done"], "parked": step["parked"], "dropped": bool(step.get("dropped")), "reason": dropped_reason(step),
    }


def open_steps_of(steps: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [step for step in steps if not step["done"] and not step["parked"] and not step.get("dropped")]


def whole_holds(steps: List[Dict[str, Any]]) -> Dict[str, List[int]]:
    """What holds the whole check back (one rule, autorun on or off): `parked` the numbers of the `[?]` steps, `needs` the numbers of the done steps that still carry `(needs: ...)`. Both empty: the whole check may open."""
    return {"parked": [step["n"] for step in steps if step["parked"]], "needs": [step["n"] for step in steps if step["done"] and step.get("needs")]}


DROPPED_NOTE = re.compile(r"\(dropped:\s*(.*)\)\s*$")


def dropped_reason(step: Dict[str, Any]) -> str:
    """The reason of a dropped step: what `(dropped: why)` holds at the end of its text; "" for any other step."""
    found = DROPPED_NOTE.search(str(step.get("text") or "")) if step.get("dropped") else None
    return found.group(1).strip() if found else ""


def option_labels(text: str) -> List[str]:
    """The labels of an `options:` part: `Business days / All days` (split at ` / `), each once, empty ones dropped."""
    found: List[str] = []
    for part in re.split(r"\s+/\s+", text.strip()):
        label = part.strip()
        if label and label not in found:
            found.append(label)
    return found[:OPTIONS_MAX]


def answered_ids(data: Any) -> Optional[List[str]]:
    """The ids the person answered, as `autorun.answer` kept them in task.json. None: the task has no such record (it was never answered under this rule)."""
    found = data.get(ANSWERED_KEY) if isinstance(data, dict) else None
    return [str(item) for item in found] if isinstance(found, list) else None


def run_is_live(data: Any) -> bool:
    run = data.get("autorun") if isinstance(data, dict) else None
    return isinstance(run, dict) and run.get("state") in LIVE_STATES


def counts_answered(ticked: bool, has_answer: bool, name: str, data: Any) -> bool:
    """Is a question answered? Only when the person's record in task.json holds its id (and the line is ticked). A line ticked `[x]` without it is open: the agent writes QUESTIONS.md too.
    A task with no record at all (an old one): a ticked line that carries `| answer:` counts, and only while no run is live; a live run with no record has none counted."""
    if not ticked:
        return False
    record = answered_ids(data)
    if record is not None:
        return name in record
    return has_answer and not run_is_live(data)


def questions_of(root: Path, task: str, data: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """QUESTIONS.md: {id, n, step, checkpoint, text, options, why, leaning, took, answer, answered, open, held, ticked} (AUTORUN-API section 5; `ticked`: the mark of the line in the file, whoever wrote it). `data` is the task.json the caller holds (inside the task lock it
    may be newer than the file); left out, task.json is read. A question is answered only when `counts_answered` says so (the record of task.json), not by its `[x]`. A line is
    `- [ ] Q3 (step 5) <text> | options: Business days / All days | why: <text> | took: none | answer: ...`: `options` and `why` are optional and stand in any order before `took` and `answer`; an old line has neither.
    `(check N)` instead of `(step N)` marks the question of a checkpoint: `checkpoint` is N (else None) and `step` is N for both. `options` is [{label}], `leaning` the steps whose `needs` hold this step
    (the steps that were done without this answer). `answered` is `not open`. An unreadable file has none."""
    try:
        text = (tasks.task_dir(root, task) / QUESTIONS_FILE).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    if data is None:
        data = tasks.read(root, task) or {}
    found = []
    for line in text.splitlines():
        if found and (line.startswith(ANSWER_MARK) or line.rstrip() == ANSWER_MARK.rstrip()) and found[-1].get("_more"):
            found[-1]["answer"] += "\n" + line[len(ANSWER_MARK):]
            continue
        match = QUESTION.match(line)
        if not match:
            if found:
                found[-1]["_more"] = False
            continue
        body, sep_answer, answer = match.group(5).partition(" | answer:")
        done = counts_answered(match.group(1) != " ", bool(sep_answer), match.group(2), data)
        asked, sep, took = body.rpartition(" | took:")
        if not sep:
            asked, took = body, ""
        parts = NOTE_SPLIT.split(asked.strip())
        asked, options, why = parts[0].strip(), [], ""
        for part in parts[1:]:
            name, _colon, value = part.partition(":")
            if name.strip() == "options":
                options = option_labels(value)
            else:
                why = value.strip()
        found.append({
            "id": match.group(2), "n": int(match.group(2)[1:]), "step": int(match.group(4)), "checkpoint": int(match.group(4)) if match.group(3) == "check" else None, "text": asked,
            "options": [{"label": label} for label in options], "why": why, "leaning": [], "took": took.strip(), "answer": answer.strip(), "answered": done,
            "open": not done, "held": asked.startswith("[held:") or match.group(2).startswith("H"), "ticked": match.group(1) != " ", "_more": bool(sep_answer),
        })
    for item in found:
        item.pop("_more", None)
        item["answer"] = item["answer"].strip()
    if found:
        needs = [(step["n"], step["needs"]) for step in steps_of(root, task) if step["needs"]]
        for item in found:
            item["leaning"] = [number for number, held in needs if item["step"] in held]
    return found


def loose_ticks(root: Path, task: str, data: Optional[Dict[str, Any]] = None) -> List[str]:
    """1.9.15: the ids of the lines of QUESTIONS.md that are ticked `[x]` in the file and still count as open (`counts_answered`): the agent ticked them by hand, the person's record does not hold them."""
    return [item["id"] for item in questions_of(root, task, data) if item["ticked"] and item["open"]]


def question_row(item: Dict[str, Any]) -> Dict[str, Any]:
    """A question as the page reads it (AUTORUN-API section 5): `{id, step, checkpoint, text, options, why, leaning, answered, answer}`; `answer` is None while it is open."""
    return {
        "id": item["id"], "step": item["step"], "checkpoint": item["checkpoint"], "text": item["text"], "options": [dict(option) for option in item["options"]], "why": item["why"],
        "leaning": list(item["leaning"]), "answered": item["answered"], "answer": item["answer"] if item["answered"] else None,
    }


def blocked_of(root: Path, task: str, data: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """(autorun fence) The steps that wait for the person because a call only they could approve was refused: a parked step with an open `[held: ...]` line. `{id, step, tool, command, why, whole}`, by step: the
    commands the last worker call of the step was refused, each once (an earlier call's are over: the step was begun again). `command` is the whole one when the ledger kept it (`whole`: it may be run again as it is); else what the line of QUESTIONS.md holds, which is cut."""
    parked = {step["n"] for step in steps_of(root, task) if step["parked"]}
    kept = held_rows(root, task)
    found: Dict[int, Dict[str, Dict[str, Any]]] = {}
    last: Dict[int, Any] = {}
    for item in questions_of(root, task, data):
        if item["held"] and item["open"] and item["step"] in parked and item["checkpoint"] is None:
            row = dict(held_row(item, kept), why=str(item.get("why") or ""))
            step, call = item["step"], (kept.get(item["id"]) or {}).get("call")
            if call is None or last.get(step) != call:
                found[step] = {}
            last[step] = call
            found[step][row["command"]] = row
    return [row for step in sorted(found) for row in found[step].values()]


def other_way_of(root: Path, task: str, data: Optional[Dict[str, Any]] = None, since: str = "") -> List[Dict[str, Any]]:
    """The held lines of the run that began at `since` which were closed because the worker finished the step another way."""
    kept = held_rows(root, task, since)
    return [held_row(item, kept) for item in questions_of(root, task, data) if item["held"] and not item["open"] and item["answer"] == OTHER_WAY and item["id"] in kept]


def held_row(item: Dict[str, Any], kept: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """A held line of QUESTIONS.md with the command of its `held` row, when the row is the one of this line (the agent writes QUESTIONS.md too)."""
    head = re.match(r"^\[held:\s*([^\]]*)\]\s*(.*)$", str(item["text"]))
    tool, command = (head.group(1), head.group(2)) if head else ("", str(item["text"]))
    row = kept.get(item["id"]) or {}
    full = str(row.get("command") or "")
    same = bool(full) and field_safe(full).strip() == command.strip()  # the line is read with its ends trimmed
    return {"id": item["id"], "step": item["step"], "tool": tool, "command": full if same else command, "whole": same and not row.get("cut")}


def held_rows(root: Path, task: str, since: str = "") -> Dict[str, Dict[str, Any]]:
    """id (`H3`) -> the last `held` row of the ledger, of the rows written at or after `since`."""
    return {str(row.get("id")): row for row in ledger_read(root, task) if row.get("event") == "held" and str(row.get("at") or "") >= since}


def close_held(root: Path, task: str, data: Dict[str, Any], answer: str, step: Optional[int] = None, since: str = "") -> List[str]:
    """The harness ticks open held lines with `answer` and records their ids as answered (`data`: the task.json of the held task lock; the caller's block writes it). All of them, or those of `step` that a
    worker call wrote at or after `since`. Returns the ids. Never raises."""
    try:
        asked = questions_of(root, task, data)
        written = held_rows(root, task, since) if step is not None else {}
        names = [item["id"] for item in asked if item["held"] and item["open"] and item["checkpoint"] is None and (step is None or (item["step"] == step and item["id"] in written))]
        if not names or any(state != "ok" for state in set_answers(root, task, [(name, answer) for name in names], data).values()):
            return []
        known = answered_ids(data)
        if known is None:
            known = [item["id"] for item in asked if item["answered"]]
        data[ANSWERED_KEY] = sorted({*known, *names}, key=lambda name: (len(name), name))
        return names
    except Exception:  # noqa: BLE001
        return []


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


def asks_person(item: Dict[str, Any]) -> bool:
    """(autorun fence) Is this line of QUESTIONS.md open and a question for the person? A `[held: ...]` line is not: it records a call the person was not given; its step, when it could not be done, is
    blocked, and a run that has only blocked steps left ends (`blocked`) instead of waiting for answers."""
    return bool(item.get("open")) and not item.get("held")


def has_open_calls(data: Optional[Dict[str, Any]]) -> bool:
    """Does the task hold a worker call (`autorun.calls`)? Reads only."""
    run = data.get("autorun") if isinstance(data, dict) else None
    return isinstance(run, dict) and bool(run.get("calls"))


def one_line(text: str, limit: int = HELD_SHOWN) -> str:
    return " ".join(str(text).split())[:limit]


ANSWER_MARK = "  > "  # an answer of several lines: the first line is after `| answer:`, each next line follows the question's line as `  > <text>` (an indented `- [ ] Q9` of the person's words can never read as a question)


def answer_lines(text: str, limit: int = ANSWER_MAX) -> List[str]:
    """The person's answer for QUESTIONS.md: its line breaks kept (`\r\n` is one), trailing spaces of a line cut, at most `limit` characters in all (the line breaks count), no empty lines at either end, runs of spaces inside a line made one (indentation kept). At least one line."""
    lines = [(line[: len(line) - len(line.lstrip(" \t"))] + " ".join(line.split())).rstrip() for line in str(text).replace("\r\n", "\n").replace("\r", "\n")[:limit].strip("\n").split("\n")]
    while lines and not lines[-1]:
        lines.pop()
    return lines or [""]


def field_safe(text: str, limit: int = HELD_SHOWN) -> str:
    """One line for a QUESTIONS.md line the harness writes from words it did not make (model output, a held call): the field mark ` | ` is turned into ` / `, so the text cannot open `| answer:`, `| took:` or `| options:` of its own."""
    return one_line(text, limit).replace(" | ", " / ")


def park_held_call(root: Path, task: str, tool: str, summary: str, denied: bool = False, call: Any = None, why: str = "", park: bool = False) -> None:
    """A call of the worker was held (or refused): a line in QUESTIONS.md for the person, `took: held`. The next number, the running step (else the first open one).
    `took: held`, not `none`: a held call is an open question for the end, never the park of a step
    (the worker may have found another way and finished it). Only the worker's own `took: none` parks. The same call twice in a row is one line. Counts it in the tally of worker call `call`
    (the step of that call; when it is not known, the call that is open now). `why`: the gate's reason, kept as the line's `why` (the run card's closing list shows it). `park` (autorun fence: a call that
    only the person could approve, which a subagent is never given): the worker call is marked (`worker_held` in its tally); its step is parked when the call ends with no `DONE:` (`park_if_refused`), not
    now: the worker may still finish the step another way. An outside call the gate held for the person (not `denied`) that is a worker's (`call`) is such a call too. Never raises."""
    try:
        if call is not None and not denied and not park:  # a write to an outside system: `external`, not `worker-held`
            park, why = True, why or say("autorun.held.outside")
            tally_add(root, task, "outside", call=call)
        tally_add(root, task, "denied" if denied else "held", call=call)
        if park:
            tally_add(root, task, "worker_held", call=call)
        what = f"[held: {field_safe(tool, 60)}] {field_safe(summary)}"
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
            reason = f" | why: {field_safe(why)}" if str(why or "").strip() else ""
            path.write_bytes(f"{head}- [ ] H{number} (step {step}) {what}{reason} | took: held\n".encode("utf-8"))  # `H`, not `Q`: an agent that read `Q1` told the person to answer it on the board (a real run, 2026-12-18)  # the text as written: Windows must not turn \n into \r\n
            ledger_append(root, task, {"event": "held", "at": utc_now(), "id": f"H{number}", "call": (started or {}).get("call"), "step": step, "command": str(summary)[:HELD_FULL], "cut": len(str(summary)) > HELD_FULL})
    except Exception:  # noqa: BLE001
        pass


def edit_step(root: Path, task: str, number: int, edit: Callable[[str, "re.Match[str]"], Optional[str]]) -> bool:
    """Change the line of step `number` of TODO.md with `edit(line, match)` (`line` without its end of line, `match` the `STEP` match; it returns the new line, or None to change nothing). The rest of the file is
    kept as it is. True when the line was changed; False when `edit` said no, the step is not there, or the file cannot be written. Under the lock of the file. Never raises."""
    try:
        path = tasks.task_dir(root, task) / tasks.TODO_FILE
        with state_lock(path):
            raw = path.read_bytes().decode("utf-8", errors="replace")
            lines = raw.splitlines(keepends=True)
            count = 0
            for index, line in enumerate(lines):
                bare = line.rstrip("\r\n")
                match = STEP.match(bare)
                if not match:
                    continue
                body = split_notes(CHECK.sub(" ", match.group(2).strip()).strip())[0]
                if not body or PLACEHOLDER.match(body):
                    continue
                count += 1
                if count != number:
                    continue
                changed = edit(bare, match)
                if changed is None or changed == bare:
                    return False
                lines[index] = changed + line[len(bare):]
                path.write_bytes("".join(lines).encode("utf-8"))  # as written: Windows must not turn \n into \r\n
                return True
    except Exception:  # noqa: BLE001
        pass
    return False


def _remark(old: str, new: str) -> Callable[[str, "re.Match[str]"], Optional[str]]:
    def edit(line: str, match: "re.Match[str]") -> Optional[str]:
        if match.group(1) != old:
            return None
        start = line.index("[")
        return line[:start] + f"[{new}]" + line[start + 3:]
    return edit


def park_step(root: Path, task: str, number: int) -> bool:
    """Mark step `number` of TODO.md parked: `[ ]` becomes `[?]` on its line (the rest of the line is kept as it is). True when it was changed; False when the step is not open, or the file cannot be written. Never raises."""
    return edit_step(root, task, number, _remark(" ", "?"))


def reopen_step(root: Path, task: str, number: int) -> bool:
    """Step `number` of TODO.md is open again: `[?]` becomes `[ ]`. True when it was changed (False: it was not parked). Never raises."""
    return edit_step(root, task, number, _remark("?", " "))


def set_answers(root: Path, task: str, picked: List[Tuple[str, str]], data: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    """Write answers into QUESTIONS.md: each `(id, text)` turns its line to `- [x] ...` with ` | answer: <text>` at the end (an empty `| answer:` mark is filled). All or none: when an id is not in the file, or its question is
    answered already (`counts_answered` on `data`, the task.json the caller holds; a line ticked by hand is still open), nothing is written. It does not keep the record: `autorun.answer` does, under the task lock. Returns `{id: "ok" | "unknown" | "answered"}`. Under the lock of the file (call it inside the task lock). Never raises: a file that cannot be read or written leaves every id `unknown`."""
    result = {item[0]: "unknown" for item in picked}
    try:
        path = tasks.task_dir(root, task) / QUESTIONS_FILE
        with state_lock(path):
            lines = path.read_bytes().decode("utf-8", errors="replace").splitlines(keepends=True)
            if data is None:
                data = tasks.read(root, task) or {}
            rows: Dict[str, int] = {}
            is_open: Dict[str, bool] = {}
            for index, line in enumerate(lines):
                match = QUESTION.match(line.rstrip("\r\n"))
                if match:
                    rows[match.group(2)] = index
                    is_open[match.group(2)] = not counts_answered(match.group(1) != " ", " | answer:" in line, match.group(2), data)
            for name, _text in picked:
                if name in rows:
                    result[name] = "ok" if is_open[name] else "answered"
            if not picked or any(state != "ok" for state in result.values()):
                return result
            for name, text in picked:
                line = lines[rows[name]]
                bare = line.rstrip("\r\n")
                head = bare.partition(" | answer:")[0]
                start = head.index("[")
                end = line[len(bare):]
                said = answer_lines(text)
                after = rows[name] + 1
                while after < len(lines) and lines[after].rstrip("\r\n").startswith(ANSWER_MARK.rstrip()):  # old continuation lines of this question go
                    lines[after] = ""
                    after += 1
                lines[rows[name]] = f"{head[:start]}[x]{head[start + 3:]} | answer: {said[0]}".rstrip() + "".join((end or "\n") + ANSWER_MARK + more for more in said[1:]) + end
            path.write_bytes("".join(lines).encode("utf-8"))
    except Exception:  # noqa: BLE001
        return {name: "unknown" for name, _text in picked}
    return result


def append_question(root: Path, task: str, step: int, text: str, took: str = "none", checkpoint: bool = False, options: Optional[List[str]] = None, why: str = "") -> Optional[str]:
    """A question for the person at the end of QUESTIONS.md: `- [ ] Q<next> (step N) <text> | options: A / B | why: <why> | took: <took>`, or `(check N)` for a checkpoint (`options` and `why` only when given).
    The same text that is already there and still open is not written twice. Returns the id (`Q3`), or None when nothing was written. Never raises."""
    try:
        path = tasks.task_dir(root, task) / QUESTIONS_FILE
        if not path.parent.is_dir():
            return None
        what = field_safe(text, 400)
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
            labels = [one_line(item, 80).replace("|", "/").replace(" / ", " ") for item in (options or []) if str(item).strip()]
            extra = (f" | options: {' / '.join(labels)}" if labels else "") + (f" | why: {field_safe(why, 300)}" if why.strip() else "")
            path.write_bytes(f"{head}- [ ] Q{number} ({'check' if checkpoint else 'step'} {step}) {what}{extra} | took: {took}\n".encode("utf-8"))
            return f"Q{number}"
    except Exception:  # noqa: BLE001
        return None
