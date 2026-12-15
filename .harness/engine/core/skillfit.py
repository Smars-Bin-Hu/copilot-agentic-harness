"""Which skills fit a task (2.0): the whole catalog the task may use, ranked by the words of its `REQ.md`, `PLAN.md` and `TODO.md` (`harness skill fit`). The agent reads the list and writes the skills it will really use
into the section "Skills for this task" of `TODO.md`. Reads only: it pushes nothing and refuses nothing. Standard library plus `core`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Set

from . import autorunfiles, messages, skillcatalog, skillcheck, skillrank, tasks
from .paths import cli_command

SHOWN = 12  # skills printed
STEPS_SHOWN = 2  # steps printed for one skill
DESCRIPTION_MAX = 140
STEP_TEXT = 60
FILE_READ = 64 * 1024  # bytes read of each of REQ.md and PLAN.md
STEPS_READ = 300  # steps looked at
TEMPLATES = ".harness/contracts/templates/task"


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, command=cli_command(), **values)


def reachable_systems(root: Path, data: Dict[str, Any]) -> List[str]:
    """The tool packs of every connection registered in this harness that the task has not reached yet: at planning time it may use them. `skillcatalog.facts` knows only the systems a task has reached. A connection
    list that cannot be read gives none."""
    try:
        from . import connections  # noqa: PLC0415

        aliases = list(connections.listed(root))
        base = skillcatalog.facts(root, data)["systems"]
        return [name for name in skillcatalog.facts(root, data, aliases)["systems"] if name not in base]
    except Exception:  # noqa: BLE001 - the command still answers without them
        return []


def for_task(root: Path, data: Dict[str, Any], extra: Any = ()) -> List[Dict[str, Any]]:
    """The skills the task may use, one for each name (the first place wins): taken-in skills that fit the task (those Copilot lists itself too), and the skills of the task's own repositories that are not taken in.
    A skill that no other covers, readable, with a legal name. `extra`: tool packs counted as reached (`reachable_systems`)."""
    found = skillcatalog.facts(root, data)
    found["systems"] = list(found["systems"]) + [name for name in extra if name not in found["systems"]]
    out: List[Dict[str, Any]] = []
    seen = set()
    for item in skillcatalog.entries(root, with_unknown=False):
        name = str(item["name"])
        if item["covered_by"] is not None or not skillcatalog.fits(item, found) or not skillcheck.legal_name(name) or name in seen:
            continue
        seen.add(name)
        out.append(item)
    return out


def template_lines(root: Path) -> Set[str]:
    """The lines of the shipped templates of REQ.md and TODO.md (every language): words every task has, which say nothing about it."""
    found: Set[str] = set()
    for name in (tasks.REQ_FILE, tasks.TODO_FILE):
        for page in sorted((root / TEMPLATES).glob(f"*/{name}"))[:8]:
            try:
                found.update(line.strip() for line in page.read_text(encoding="utf-8").splitlines() if line.strip())
            except OSError:
                continue
    return found


def head_of(path: Path, boiler: Set[str]) -> str:
    """The first FILE_READ bytes of a file as text, without the lines of the templates; "" when it cannot be read."""
    try:
        with open(path, "rb") as handle:
            text = handle.read(FILE_READ).decode("utf-8", errors="replace")
    except OSError:
        return ""
    return "\n".join(line for line in text.splitlines() if line.strip() not in boiler)


def one_line(text: Any, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


def report(root: Path, task: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """`{task, skills_in_reach, fit, next}`: the SHOWN skills whose name and description share the most weighty words with the task's texts, each with its score and the STEPS_SHOWN steps of `TODO.md` it matches best
    (`n`, the first STEP_TEXT characters). A skill the company has not taken in has no description here: it is text from outside."""
    folder = tasks.task_dir(root, task)
    steps = autorunfiles.steps_of(root, task)[:STEPS_READ]
    extra = reachable_systems(root, data)
    pool_items = for_task(root, data, extra)
    pool = skillrank.Pool(pool_items)
    boiler = template_lines(root)
    text = "\n".join([head_of(folder / tasks.REQ_FILE, boiler), head_of(folder / tasks.PLAN_NAME, boiler), "\n".join(str(step["text"]) for step in steps)])
    scored = [(item, score) for item, score, _shared in pool.scores(pool.seen_in(text)) if score > 0]
    scored.sort(key=lambda pair: (-pair[1], str(pair[0]["name"])))
    best: Dict[str, List[Any]] = {}
    for step in steps:
        for item, score, _shared in pool.scores(pool.seen_in(str(step["text"]))):
            if score > 0:
                best.setdefault(str(item["name"]), []).append((-score, step["n"], step["text"]))
    rows = []
    for item, score in scored[:SHOWN]:
        near = sorted(best.get(str(item["name"]), []))[:STEPS_SHOWN]
        why = [name for name in extra if name in (item["attrs"].get("systems") or [])]
        rows.append({
            **({"system": why[0]} if why else {}),
            "name": item["name"], "description": one_line(item.get("description"), DESCRIPTION_MAX) if item["taken_in"] else "", "score": round(score, 2), "taken_in": bool(item["taken_in"]),
            "steps": [{"n": number, "text": one_line(words, STEP_TEXT)} for _score, number, words in sorted(near, key=lambda entry: entry[1])],
        })
    return {"task": task, "skills_in_reach": len(pool_items), "fit": rows, "next": say("skill.fit.next")}
