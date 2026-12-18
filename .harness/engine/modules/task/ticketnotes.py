"""Ticket notes: which notes a task owes the items it is linked to, and the facts a pack renders them from.

A tool pack declares `provides.ticket_note` (link prefixes, one command, a list of milestone events and note names). The harness names no tracker: a note is owed when the person
opened the task's linked items, an event of the pack's list happened, and `OUT/<prefix>/<id>/<note>.md` of the task is absent or older than that event. `owed` only reads the
`task.json` that is already loaded and asks for the time of those few files; it reads no other file and sends nothing. `facts` is what `harness task facts` prints for the pack's command.
"""

from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from core import messages, tasks, toolpacks

from . import common

LINKS_KEY = "allow_links"
SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")  # an id or a note name that becomes a folder or file name
RUN_DETAIL = re.compile(r"^(\S+) run (\d+) (E\d+)\b")


def _stamp(text: Any) -> Optional[float]:
    try:
        return datetime.fromisoformat(str(text)).timestamp()
    except ValueError:
        return None


def _events(data: Dict[str, Any], what: str) -> List[Dict[str, Any]]:
    return [one for one in data.get("events") or [] if isinstance(one, dict) and one.get("what") == what]


def _newest(found: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    return found[-1] if found else None  # events are appended in time order


def _picked(data: Dict[str, Any], entry: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The events an entry asks a note for: the newest one, the newest of each environment (`{env}`), or the newest of the current round (`{round}`)."""
    found = _events(data, str(entry.get("event") or ""))
    template = str(entry.get("note") or "")
    if "{env}" in template:
        by_env: Dict[str, Dict[str, Any]] = {}
        for one in found:
            env = str((one.get("facts") or {}).get("env") or "")
            if env:
                by_env[env] = one
        found = list(by_env.values())
    else:
        found = [one for one in [_newest(found)] if one]
    if "{round}" in template:
        found = [one for one in found if one.get("round") == data.get("round")]
    return found


def _name(template: str, event: Dict[str, Any]) -> str:
    env = str((event.get("facts") or {}).get("env") or "")
    return template.replace("{round}", str(event.get("round", ""))).replace("{env}", env)


def owed(root: Path, task: str, data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The notes the task owes: `[{ref, prefix, id, note, event, at, command}]`, `command` filled in. Empty when the person opened no linked item or no pack gives notes."""
    allowed = data.get(LINKS_KEY)
    refs = [str(ref) for ref in (allowed.get("refs") if isinstance(allowed, dict) else None) or []]
    if not refs:
        return []
    specs = toolpacks.ticket_notes(root)
    folder = tasks.task_dir(root, task)
    name = task.rstrip("/").rsplit("/", 1)[-1]
    out: List[Dict[str, Any]] = []
    for ref in refs:
        prefix, _, ident = ref.partition(":")
        spec = specs.get(prefix)
        if not spec or not SAFE.match(ident):
            continue
        for entry in spec["notes"]:
            kinds = entry.get("kinds")
            if kinds and data.get("kind") not in kinds:
                continue
            for event in _picked(data, entry):
                note = _name(str(entry.get("note") or ""), event)
                at = _stamp(event.get("at"))
                if not SAFE.match(note) or at is None:
                    continue
                try:
                    written = os.stat(folder / "OUT" / prefix / ident / f"{note}.md").st_mtime
                except OSError:
                    written = None
                if written is None or written < at:
                    command = spec["command"].replace("{id}", ident).replace("{note}", note).replace("{task}", name)
                    out.append({"ref": ref, "prefix": prefix, "id": ident, "note": note, "event": event.get("what"), "at": event.get("at"), "command": command})
    return out


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return ""


def _promote(data: Dict[str, Any], round_number: Any) -> Dict[str, Any]:
    """The promote record of the round: the live one, or the one a later round archived."""
    if data.get("round") == round_number:
        return data.get("promote") or {}
    return next((one.get("promote") or {} for one in data.get("rounds") or [] if isinstance(one, dict) and one.get("round") == round_number), {})


def _promote_part(data: Dict[str, Any], round_number: Any) -> Dict[str, Any]:
    """Branch, commit and, for each repository, its files with their action. The files are those of the promote record (`files`: the ones written, with `<repo>/<path>` keys): the record
    of what was committed, which stays when the DEV folder is moved to the round's archive."""
    record = _promote(data, round_number)
    repos: Dict[str, Dict[str, Any]] = {}
    for name, item in (record.get("repos") or {}).items():
        repos[name] = {key: item[key] for key in ("commit", "base_commit", "remote", "pushed") if key in item}
        repos[name]["files"] = []
    for one in record.get("files") or []:
        key = str(one.get("path", ""))
        repo, _, relative = key.partition("/")
        repos.setdefault(repo, {"files": []})["files"].append({"path": relative or key, "action": one.get("action", "")})
    return {"state": record.get("state", ""), "branch": record.get("branch", ""), "commit": record.get("commit", ""), "at": record.get("at", ""), "pushed": bool(record.get("pushed")), "repos": repos}


def _runs(data: Dict[str, Any], round_number: Any, folder: Path) -> Dict[str, Any]:
    runs = []
    for one in _events(data, "run-record"):
        found = RUN_DETAIL.match(str(one.get("detail") or ""))
        if one.get("round") == round_number and found:
            runs.append({"env": found.group(1), "run": int(found.group(2)), "evidence": found.group(3), "by_agent": str(one.get("detail", "")).endswith("by the agent"), "at": one.get("at")})
    shown = {run["env"] for run in runs}
    return {"runs": runs, "files": [f"RUNS/{env}/results.md" for env in sorted(shown) if (folder / "RUNS" / env / "results.md").is_file()]}


def criteria_of(text: str) -> List[Dict[str, str]]:
    """The rows of the `### Judgement` table of the last run in a results file."""
    last = text.rfind("\n## Run ")
    part = text[last:] if last >= 0 else text
    start = part.find("### Judgement")
    rows: List[Dict[str, str]] = []
    for line in part[start:].splitlines()[1:] if start >= 0 else []:
        if line.startswith("### ") or line.startswith("**Verdict"):
            break
        cells = [cell.strip() for cell in line.strip().strip("|").split(" | ")]
        if line.startswith("|") and len(cells) == 3 and cells[0] not in ("Criterion", "---"):
            rows.append({"criterion": cells[0], "evidence": cells[1], "verdict": cells[2]})
    return rows


def _tests(root: Path, task: str, folder: Path, env: str, detailed: bool) -> Dict[str, Any]:
    from . import taskstages

    _guide, _envs, found = taskstages.test_results(root, task)
    out: Dict[str, Any] = {}
    for name, (verdict, path) in found.items():
        item: Dict[str, Any] = {"verdict": verdict, "file": str(Path(path).relative_to(folder)).replace("\\", "/")}
        if detailed and name.upper() == env.upper():
            item["criteria"] = criteria_of(_read(Path(path)))
        out[name] = item
    return out


def facts(root: Path, task: str, event_what: str, env: Optional[str] = None) -> Dict[str, Any]:
    """What a pack renders a note from: the task and the newest event `event_what` (of environment `env` when given), and the parts of the task that event is about."""
    data = tasks.read(root, task)
    if data is None:
        raise common.CommandError(messages.text("task.facts.no_task", task=task))
    found = [one for one in _events(data, event_what) if not env or str((one.get("facts") or {}).get("env", "")).upper() == env.upper()]
    event = _newest(found)
    if event is None:
        raise common.CommandError(messages.text("task.facts.no_event", task=task, event=event_what))
    folder = tasks.task_dir(root, task)
    number = event.get("round")
    out: Dict[str, Any] = {
        "task": task.rstrip("/").rsplit("/", 1)[-1], "kind": data.get("kind", ""), "round": number, "links": [one.get("ref") for one in data.get("links") or [] if isinstance(one, dict)],
        "domains": list(data.get("domains") or []),
        "event": {"what": event.get("what"), "at": event.get("at"), "round": number, "detail": event.get("detail", ""), "facts": event.get("facts") or {}},
    }
    if event_what in ("approve-plan", "promote", "promote-partial", "promote-dry-run"):
        plan = tasks.plan_file(root, task)
        out["plan"] = {"file": "PLAN.md" if plan.is_file() else ""}
    if event_what in ("promote", "promote-partial"):
        out["promote"] = _promote_part(data, number)
        out["runs"] = _runs(data, number, folder)
        out["tests"] = _tests(root, task, folder, "", False)
    if event_what == "run-record":
        out["runs"] = _runs(data, number, folder)
    if event_what == "test-record":
        out["tests"] = _tests(root, task, folder, str((event.get("facts") or {}).get("env") or env or ""), True)
    if event_what == "deliver":
        deliver = data.get("deliver") if isinstance(data.get("deliver"), dict) else {}
        out["results"] = {"files": [name for name in ("RCA.md", "DESIGN.md") if (folder / name).is_file()], "summary": deliver.get("summary", ""), "skipped": deliver.get("skipped", [])}
        if data.get("promote", {}).get("state") == "done":
            out["promote"] = _promote_part(data, data.get("round"))
    return out


def reminder(root: Path, task: str, data: Dict[str, Any]) -> str:
    """The lines that tell the agent which notes the task owes, each with its whole command: said at Stop and in the message that wakes the agent after an approval.
    The command is in the line itself, so the agent needs no skill in its context to act on it (a long chat loses skills when it is compacted). Empty when nothing is owed."""
    found = owed(root, task, data)
    if not found:
        return ""
    lines = [messages.text("ticket.notes.head")]
    lines += [messages.text("ticket.notes.line", ref=item["ref"], note=item["note"], command=item["command"]) for item in found]
    return "\n".join(lines)
