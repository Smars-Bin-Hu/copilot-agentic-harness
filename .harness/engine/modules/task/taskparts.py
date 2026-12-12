"""1.9.x: the task page in parts. `taskdesk.desk` builds every tab's data at once; the page of the hub core asks for one part at a time (`POST /api/part`).

Each part is built by the same functions `taskdesk.desk` calls (they are called through the `taskdesk` module, not copied), so the parts put together are the desk
(`merged`; test_taskparts compares them key by key). `core` is what the header, the wait bar and the tab strip need and nothing that reads many files: no diff, no file
listing, no review round, no trace, no run. The version of a part is kept here, in memory (`Versions`): the same digest again is the same version.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from core import calls, outbox, tasks
from core.paths import utc_now

from . import accept, autorun, callrecord, chatstream, commitmsg, common, evidence, health, task as task_ops, taskdesk, taskfiles, taskpropose, taskreopen, taskreview, taskstages, tasktrace
from .statehub import TIME_FIELDS

CORE = "core"
PARTS = (CORE, "access", "docs", "changes", "files", "scripts", "runs", "review", "trace", "tree", "test", "intake", "rounds")
KEYS: Dict[str, Tuple[str, ...]] = {  # the desk keys of each part but `core` (which has all the others)
    "access": ("allow", "links", "link_types"), "docs": ("docs",), "changes": ("changes", "commit"), "files": ("files",), "scripts": ("scripts",), "runs": ("evidence", "calls"),
    "review": ("review",), "trace": ("trace",), "tree": ("tree",), "test": ("test",), "intake": ("intake",), "rounds": ("rounds",),
}
NEW_KEYS = ("docs_core", "hints", "parts", "watches")  # keys of `core` that the desk has not (`watches`: 1.9, the long job watch)
CORE_DOCS = (tasks.TASK_FILE, tasks.REQ_FILE, tasks.PLAN_NAME, tasks.TODO_FILE)  # the documents that Overview, Requirement, Plan and TODO draw
WRITES_BACK = ("dev", "kb")  # as in desk.js: the kinds that have a plan, a diff and a commit
KEPT_TASKS = 60  # the tasks whose versions are kept
PART_KEEP_S = 120.0  # 1.9.x: how long a memo answers "same" for the `core` of a task a clock can change (at work, starting, asking: its `active`, its warnings and the "starting" late mark turn with the clock and no mark says so), and for the parts when the memo has no scan interval (`Memo.keep` is None)
PART_KEEP_FAR_S = 600.0  # and for the parts nobody looks at: they are asked once in 30 s (the same case)
STREAM_PARTS = ("scripts", "runs", "tree", "trace")  # the parts that read `.task/stream.jsonl`, which the board's own chat link appends to and nothing marks the task for (`scripts`: only for a task with DEV/_server/ or _manual/, see `signature`)
HINT_FILES = {"req": tasks.REQ_FILE, "todo": tasks.TODO_FILE, "log": tasks.LOG_FILE}
OWN_DOCS = {tasks.TASK_FILE, tasks.REQ_FILE, tasks.TODO_FILE, tasks.LOG_FILE, "DESIGN.md", "RCA.md"}  # a document with a tab of its own, whatever the kind of the task


class Gone(common.CommandError):
    """The task the page asks for is not there (archived, removed, renamed). Any other error of a builder is not this: the page then keeps what it shows and asks again."""


def unknown(name: str) -> "common.CommandError":
    return Gone(taskdesk.say("desk.unknown", name=name))


def known(part: str) -> bool:
    return part in PARTS


def context(root: Path, name: str, row: Optional[Dict[str, Any]] = None) -> Tuple[Dict[str, Any], str, Dict[str, Any]]:
    """(row, task, data) of the task the board lists as `name`. Raises CommandError when there is none.
    `row`: the row the state hub holds for the task, when the caller has it: a part but `core` needs of the row only which folder and whether the task is open, and building
    the row again walks the whole task folder (the dots of the checks): on a task of 700 files that was some 3,600 file checks for every part asked."""
    if not (isinstance(row, dict) and row.get("task") and row.get("name") == name and tasks.task_dir(root, str(row["task"])).is_dir()):
        row = taskdesk.row_of(root, name)
    if row is None:
        raise unknown(name)
    task = row["task"]
    return row, task, tasks.read(root, task) or {}


def core(root: Path, name: str, served: Any = ()) -> Dict[str, Any]:
    """What the header, the wait bar, the tab strip and Overview / Requirement / Plan / TODO need: the desk's keys that no other part has, as `taskdesk.desk` builds them, and the three new ones.
    `parts` is empty here: the board puts the versions in."""
    row, task, data = context(root, name)
    steps = autorun.steps_of(root, task)  # the same steps the engine counts: the template's `<step 1>` is not one (B63)
    done, total = sum(1 for step in steps if step["done"]), len(steps)
    report = common.task_report_file(root, name, common.REPORT_HTML)
    events = taskdesk.history(data)
    systems, is_open = taskdesk.tools_systems(root), row.get("status") == "open"
    return {
        "name": name, "task": task, "title": row.get("title") or "", "as_of": utc_now(),
        "kind": data.get("kind", ""), "tier": data.get("tier", ""), "status": row.get("status", ""), "state": row.get("state", ""), "round": data.get("round", 1), "branch": str((data.get("promote") or {}).get("branch") or data.get("branch") or ""),
        "promote_direct": bool((data.get("promote") or {}).get("direct")), "domains": list(data.get("domains") or []), "autorun": bool(row.get("autorun")), "autorun_run": bool(autorun.state_of(data).get("started_at")), "paused_since": row.get("paused_since") or "",
        "waiting": row.get("waiting") or "", "waiting_why": row.get("waiting_why") or "", "waiting_tip": row.get("waiting_tip") or "", "promoted_wait": row.get("promoted_wait") or "", "waited_s": row.get("waited_s"), "waiting_from": row.get("waiting_from") or "",
        "handoff": {key: str((data.get("handoff") or {}).get(key) or "") for key in ("what", "env", "detail")} if isinstance(data.get("handoff"), dict) else None,
        "created_at": data.get("created_at", ""), "updated_at": data.get("updated_at", ""),
        "reopen": taskreopen.plan_of(root, task) if row.get("status") == "closed" else None,
        "forked_from": task_ops.name_of(str(data.get("forked_from"))) if data.get("forked_from") else "",
        "forked_to": [task_ops.name_of(str(event.get("detail", ""))) for event in data.get("events") or [] if event.get("what") == "fork" and event.get("detail")],
        "todo": {"done": done, "total": total}, "proposals": taskpropose.view(data) if is_open else [],
        "outbox": taskdesk.outbox_view(root, task, systems) if is_open else [], "batch_max": outbox.BATCH_MAX, "approved": taskdesk.approved_view(root, task, systems) if is_open else [], "opened": taskdesk.opened_view(root, task, systems) if is_open else [],
        "ran": taskdesk.ran_view(root, task) if is_open else [], "accept": accept.view(data), "history": events,
        "plan_approval": taskdesk.plan_approval(root, task, data), "req_approval": taskdesk.req_approval(root, task, data), "promote_stamp": taskdesk.promote_stamp(data),
        "todo_left": len(task_ops.todo_left(root, task)), "req_placeholders": task_ops.req_placeholders(root, task) if is_open else 0, "req_sections": task_ops.req_unfilled(root, task) if is_open else [],
        "needs_req": taskdesk.needs_req(data), "req_unconfirmed": taskdesk.needs_req(data) and is_open and task_ops.req_state(root, task) in ("open", "changed"),
        "plan_after_req": row.get("waiting_why") == "req" and bool(tasks.plan_digest(root, task)) and not tasks.plan_approved(root, task, data), "stages": taskstages.of(root, task, data, timing=True), "active": bool(row.get("active")),
        "held": bool(row.get("held")), "unheld_s": row.get("unheld_s"),
        "actions": taskdesk.offered(root, row, task, tuple(served), data), "held_calls": taskdesk.held_calls(root, row, tuple(served)),
        "req_changed": taskdesk.needs_req(data) and is_open and (taskreview.req_changed(root, task) or tasks.plan_req_changed(root, task, data)),
        "warn": health.check(root, row, data) if is_open else [],
        "report": "/" + report.relative_to(root / common.REPORTS_DIR).as_posix() if report.is_file() else "",
        "docs_core": docs_core(root, task), "hints": hints(root, row, task, data), "parts": {},
        "watches": watched(root, task),
    }


def watched(root: Path, task: str) -> Dict[str, Any]:
    """1.9, the long job watch: the task's watched jobs as the page will show them (`core.watches.summary`; no page draws it yet). One stat when the task has none."""
    from core import watches

    if not (tasks.task_dir(root, task) / watches.FILE).is_file():
        return {"watches": [], "watching": 0, "worst": "", "late": False}
    return watches.summary(root, task)


def docs_core(root: Path, task: str) -> List[Dict[str, Any]]:
    """TASK.md, REQ.md, PLAN.md and TODO.md, those that are there, as `documents` builds each (in the order of the tabs)."""
    folder = tasks.task_dir(root, task)
    return [taskdesk.document_of(folder, name) for name in CORE_DOCS if (folder / name).is_file()]


def hints(root: Path, row: Dict[str, Any], task: str, data: Dict[str, Any]) -> Dict[str, bool]:
    """The tabs the task will probably have, guessed from the kind and from what is there (no file is read): `{tab: true}`. A tab the page really shows is always in it
    (`ownTab` of desk.js decides; a guess here may be too generous, never too stingy). The rules are those of `ownTab`, with "has a document" as "the file is there"."""
    folder = tasks.task_dir(root, task)
    kind, is_open = str(data.get("kind") or ""), row.get("status") == "open"
    found = {"live": True, "overview": True, "history": True}
    for tab, file in HINT_FILES.items():
        if (folder / file).is_file():
            found[tab] = True
    for tab in ("design", "rca"):
        if (folder / f"{tab.upper()}.md").is_file() or (kind == tab and is_open):
            found[tab] = True
    if kind in WRITES_BACK or (kind != "test" and (folder / tasks.PLAN_NAME).is_file()):
        found["plan"] = True
    if kind in WRITES_BACK:
        found["changes"] = True
    if kind == "test":
        found["test"] = True
    if is_open and (folder / tasks.REQ_FILE).is_file():
        found["intake"] = True
    if data.get("session_id") and tasktrace.reading_path(root, str(data.get("surface") or "vscode"), str(data["session_id"])).is_file():
        found["trace"] = True
    if any(filled(tasks.dev_dir(root, task) / name) for name in (tasks.SERVER_NAME, *tasks.OLD_SERVER_NAMES)) or filled(folder / "TEST", skip=taskdesk.TEST_RECORD_DIRS, records=taskdesk.TEST_RECORDS):
        found["scripts"] = True
    if any(folder.glob("RUNS/*/results.md")) or any(folder.glob("TEST/results-*.md")) or calls.path(root, task).is_file():
        found["evidence"] = True
    review = taskreview.state_of(data)
    if review.get("n") or review.get("rounds") or taskreview.after_of(data):
        found["review"] = True
    if any_listed(folder):
        found["files"] = True
    if extra_docs(folder, kind):
        found["docs"] = True
    return found


def filled(folder: Path, skip: Tuple[str, ...] = (), records: Any = None) -> bool:
    """Does the folder hold an entry at its top that is none of `skip` (folders) or `records` (a pattern for file names)? A guess for the Scripts tab: one scan, stopped at the first."""
    try:
        with os.scandir(str(folder)) as entries:
            return any(not taskfiles.hidden(entry.name) and entry.name.lower() not in skip and not (records is not None and records.match(entry.name)) for entry in entries)
    except OSError:
        return False


def any_listed(folder: Path) -> bool:
    """Is there anything the Files tab would list? One scan of the top of the folder, stopped at the first."""
    try:
        with os.scandir(str(folder)) as entries:
            return any(not entry.is_symlink() and not taskfiles.hidden(entry.name) and not taskfiles.kept_out(entry.name) for entry in entries)
    except OSError:
        return False


def extra_docs(folder: Path, kind: str) -> bool:
    """Is there a document that no tab of its own draws (the Documents tab)? Too generous on purpose: PLAN.md of a task that has no Plan tab, COMMIT-MESSAGE.md of one that has no commit."""
    try:
        names = [entry.name for entry in os.scandir(str(folder)) if entry.name.endswith(".md") and entry.is_file()]
    except OSError:
        return False
    for name in names:
        if name in OWN_DOCS or (name == tasks.PLAN_NAME and kind != "test") or (name == "TEST-GUIDE.md" and kind == "test") or (name == "COMMIT-MESSAGE.md" and kind in WRITES_BACK):
            continue
        return True
    return False


def placeholders() -> Dict[str, Any]:
    """What the page's first HTML holds in place of every part but `core`: the same type, and for a dict the same keys, as the real value, so a drawing that reads it gets no undefined."""
    return {
        "allow": {"open": [], "links": None, "can": [], "any": False, "never": [], "all": []}, "links": [], "link_types": [],
        "docs": [], "changes": {"files": [], "unchanged": 0, "unchanged_files": [], "deletes": [], "diff": {"lines": [], "cut": False}, "promote_plan": {"lines": [], "cut": False}}, "commit": None,
        "files": [], "scripts": None, "evidence": [], "calls": [],
        "review": {"n": 0, "passes": 0, "used": 0, "limit": 0, "pending": None, "waived": False, "changed": None, "rounds": [], "after": None},
        "trace": {"entries": [], "cut": 0, "tree": None}, "test": None, "intake": None, "rounds": [],
    }


def first(found: Dict[str, Any], version: int) -> Dict[str, Any]:
    """`DATA.desk` of the first HTML: the value of `core` (as the board decorated it) with the placeholders of the other parts; `parts` says that only `core` came, with its version."""
    out = dict(found)
    out.update(placeholders())
    out["parts"] = {part: (version if part == CORE else 0) for part in PARTS}
    return out


def part_value(root: Path, name: str, part: str, served: Any = (), row: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The keys of one part but `core` (`core` needs the board's decoration: see `core` and Board.part). Raises CommandError when the task is gone, KeyError for a part not known."""
    if part not in KEYS:
        raise KeyError(part)
    row, task, data = context(root, name, row)
    if part == "access":
        return {"allow": taskdesk.allow_view(root, data, task, taskdesk.tools_systems(root)), "links": taskdesk.links_view(root, data), "link_types": taskdesk.link_types(root)}
    if part == "docs":
        return {"docs": taskdesk.documents(root, task)}
    if part == "changes":
        return {"changes": taskdesk.changed(root, task, data), "commit": commitmsg.view(root, task, data)}
    if part == "files":
        return {"files": taskfiles.listing(root, task)}
    if part == "scripts":
        return {"scripts": taskdesk.scripts_view(root, task, data)}
    if part == "runs":
        saved_runs = evidence.listing(root, task)
        return {"evidence": saved_runs, "calls": [item for item in callrecord.listing(root, task, saved_runs) if item["listed"]]}
    if part == "review":
        return {"review": taskdesk.reviews(root, task, data)}
    if part == "trace":
        return {"trace": tasktrace.of_task(root, data, "")}
    if part == "tree":
        return {"tree": tasktrace.held_tree(root, task, data)}
    if part == "test":
        return {"test": taskdesk.testing(root, task, data)}
    if part == "intake":
        return {"intake": taskdesk.intake_view(root, task, data, row)}
    if not taskdesk.past_rounds_listed(data):  # a task that was never opened again: nothing to build (the checks and the history would be made for nothing)
        return {"rounds": []}
    events = taskdesk.history(data)  # rounds
    return {"rounds": taskdesk.past_rounds(root, task, data, taskdesk.reviews(root, task, data, walk=taskdesk.past_needs_walk(data)), events)}


def merged(values: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """The desk as the page puts it together from the parts that came (`values`: part -> its value): the keys of `core` but the three new ones, the keys of the others, the tree inside `trace`.
    `docs`: the whole list where it came, with the entries of `docs_core` in place of the same names."""
    out = {key: value for key, value in values.get(CORE, {}).items() if key not in NEW_KEYS}
    for part, value in values.items():
        if part not in (CORE, "tree"):
            out.update(value)
    if "tree" in values and isinstance(out.get("trace"), dict):
        out["trace"] = dict(out["trace"], tree=values["tree"]["tree"])
    near = {item["name"]: item for item in values.get(CORE, {}).get("docs_core") or []}
    if "docs" in values:
        out["docs"] = [near.get(item["name"], item) for item in values["docs"]["docs"]]
    elif near:
        out["docs"] = list(near.values())
    return out


def steady(value: Any) -> Any:
    """`value` without the keys that change with the clock only (the same ones the state hub ignores), at any depth."""
    if isinstance(value, dict):
        return {key: steady(item) for key, item in value.items() if key not in TIME_FIELDS}
    if isinstance(value, list):
        return [steady(item) for item in value]
    return value


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(steady(value), sort_keys=True, default=str, separators=(",", ":")).encode("utf-8")).hexdigest()


class Versions:
    """The version of each (task, part): the digest of the last value and the number that grew each time it changed. In memory, for the KEPT_TASKS tasks asked for last; thread-safe
    (the server answers on threads). `base`: where the numbers start. The board gives the time it started, so a number of this run is never one of the run before:
    a page that still holds `v` from before a restart can not be told "same" for a value it never saw."""

    def __init__(self, kept: int = KEPT_TASKS, base: int = 0) -> None:
        self.kept = kept
        self.last = int(base)  # one counter for every task and part: a task dropped from the store and asked for again gets a higher number, never one a page may still hold
        self.lock = threading.Lock()
        self.tasks: "OrderedDict[str, Dict[str, Tuple[str, int]]]" = OrderedDict()

    def note(self, task: str, part: str, value: Any) -> int:
        """The version of `value` as the part of `task`: the same as last time when it is the same, else the next number of the store (higher than every number it gave)."""
        found = digest(value)
        with self.lock:
            held = self.tasks.pop(task, {})
            old = held.get(part)
            if old is not None and old[0] == found:
                number = old[1]
            else:
                self.last += 1
                number = self.last
            held[part] = (found, number)
            self.tasks[task] = held  # the newest at the end
            while len(self.tasks) > self.kept:
                self.tasks.popitem(last=False)
            return number

    def current(self, task: str) -> Dict[str, int]:
        """What is known of each part of the task now (0: never asked)."""
        with self.lock:
            held = self.tasks.get(task, {})
            return {part: held[part][1] if part in held else 0 for part in PARTS}


def answer(versions: Versions, name: str, part: str, value: Dict[str, Any], have: Any) -> Dict[str, Any]:
    """`{"same": true}` when the page's `have` is the version of this value, else `{"v", "value"}`. For `core` the value's `parts` holds the versions known now."""
    number = versions.note(name, part, {key: item for key, item in value.items() if key != "parts"} if part == CORE else value)
    if part == CORE:
        value = dict(value, parts=dict(versions.current(name), core=number))
    if isinstance(have, int) and not isinstance(have, bool) and have == number:
        return {"same": True}
    return {"v": number, "value": value}


def _stat_of(path: Path) -> Optional[Tuple[int, int]]:
    """`(mtime_ns, size)` of a file: one stat. Missing is a value of its own; any other error is None (unknown: no memo)."""
    try:
        info = os.stat(str(path))
    except FileNotFoundError:
        return (0, -1)
    except OSError:
        return None
    return (info.st_mtime_ns, info.st_size)


def signature(root: Path, task: Optional[str], name: str, part: str, link_view: Optional[Callable[[str, str], Any]] = None) -> Optional[Tuple[Any, ...]]:
    """1.9.x: what a part's value can depend on that the hub's marks do not cover, as a small comparable tuple. Memory and at most one stat, never a walk, never a file read.
    `core`: a digest of what `link_view(task, name)` gives (the chat link's memory for the task, the board's "starting" mark). `scripts`, `runs`, `tree`, `trace`: the stat of the task's `stream.jsonl` (`scripts`: only when the task has a `DEV/_server/` or `DEV/_manual/`, found by one stat each).
    The others: empty (the marks and the row's `v` say it). None: it cannot be told (no task folder known, no link view, an unreadable stat): the caller computes and remembers nothing."""
    if part == CORE:
        if not task or link_view is None:
            return None
        return ("core", digest(link_view(task, name)))
    if part in STREAM_PARTS:
        if not task:
            return None
        if part == "scripts":  # the stream moves the outcome of a call that names a script of DEV/_server/ (or _manual/), and nothing else on the tab: with no such folder it is not looked at
            folders = [_stat_of(tasks.dev_dir(root, task) / name) for name in (tasks.SERVER_NAME, *tasks.OLD_SERVER_NAMES)]
            if None in folders:
                return None
            if all(found == (0, -1) for found in folders):
                return ("no_server",)
        found = _stat_of(chatstream.stream_file(root, task))
        return None if found is None else ("stream",) + found
    return ()


class Memo:
    """1.9.x: what was seen when a part of a task was last computed: `{mark, row_v, sig, at, number}`. `hit` says whether a page that holds `number` may be told "same" without building the part again.
    All of these must hold: the page's `have` is the remembered number, the hub's mark of the task and the version of its row are what they were, the signature is the same, the memo is younger than
    its keep time (shorter for `core` and a shown part), and nobody asked to look. The caller takes mark, row version and signature BEFORE it builds, so a change during the build is seen by the next ask.
    For what the board shows only: nothing that decides whether a call is allowed reads this. In memory, for the `kept` tasks asked for last; thread-safe."""

    def __init__(self, kept: int = KEPT_TASKS, clock: Callable[[], float] = time.monotonic, keep: Optional[float] = None) -> None:
        self.kept = kept
        self.keep: Optional[float] = keep  # 1.9.x: the hub's scan interval (the board sets it whenever it changes): the insurance for a file changed by hand, which nothing marks. None: PART_KEEP_S and PART_KEEP_FAR_S as before
        self.clock = clock
        self.lock = threading.Lock()
        self.tasks: "OrderedDict[str, Dict[str, Dict[str, Any]]]" = OrderedDict()

    def keep_for(self, part: str, shown: bool, clock: bool = False) -> float:
        """How long a memo of this part answers "same". With a scan interval (`keep`): that long, except the `core` of a task a clock can change (`clock`), which keeps PART_KEEP_S: its clock-driven fields
        (at work, the late mark of "starting") change with no mark."""
        if self.keep is None:
            return PART_KEEP_S if part == CORE or shown else PART_KEEP_FAR_S
        return min(PART_KEEP_S, self.keep) if clock and part == CORE else self.keep

    def hit(self, task: str, part: str, have: Any, mark: int, row_v: Any, sig: Any, shown: bool = False, look: bool = False, clock: bool = False) -> bool:
        if look or sig is None or not isinstance(have, int) or isinstance(have, bool):
            return False
        with self.lock:
            held = self.tasks.get(task)
            found = held.get(part) if held else None
            if found is None or found["number"] != have or found["mark"] != mark or found["row_v"] != row_v or found["sig"] != sig:
                return False
            if self.clock() - found["at"] >= self.keep_for(part, shown, clock):
                return False
            self.tasks.move_to_end(task)
            return True

    def remember(self, task: str, part: str, number: Any, mark: int, row_v: Any, sig: Any) -> None:
        if sig is None or not isinstance(number, int) or isinstance(number, bool):
            return
        with self.lock:
            held = self.tasks.pop(task, {})
            held[part] = {"mark": mark, "row_v": row_v, "sig": sig, "at": self.clock(), "number": number}
            self.tasks[task] = held
            while len(self.tasks) > self.kept:
                self.tasks.popitem(last=False)
