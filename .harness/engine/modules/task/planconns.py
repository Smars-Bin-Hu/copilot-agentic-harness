"""The `Connections:` line of PLAN.md: the connections the plan's steps use, written `Connections: <name>, <name>` or `Connections: none` and nothing else on the line. Autorun does not start, and the plan is
not approved, without a readable line; autorun does not start while one of the names is not open to the agent for the task. `write` is what `harness task conns` calls. A system whose item is linked to the task
(it opens by linked items) is not named: linking the item opened it."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List

from core import messages, tasks
from core.paths import cli_command
from .common import CommandError



def say(key: str, /, **values: Any) -> str:
    return messages.text(key, command=cli_command(), **values)


LINE = re.compile(r"^\s*[-*]?\s*\**connections\**\s*:\s*(.*)$", re.IGNORECASE | re.MULTILINE)
NONE = "none"


def _systems(root: Path) -> Dict[str, Any]:
    from core import config

    found = config.policy_or_empty(root, "tools").get("systems")
    return found if isinstance(found, dict) else {}


def known(root: Path) -> List[str]:
    """The names of the connection list of this copy: what `harness task conns` takes, and what `task allow` opens (a saved network drive counts as one)."""
    from core import netdrives

    return sorted({str(name) for name in _systems(root)} | {str(name) for name in netdrives.saved(root)})


def kind_of(root: Path, name: str) -> str:
    """How a known connection opens for a task, by the rule `task allow` follows: `whole` (it can be named on the line), `items` (the task's linked item opens it: not named), `rider` (it runs on another connection, which is named instead), `no` (it is never opened whole, QAT and
    PROD not declared read-only: not named, a call there asks the person each time)."""
    from core import netdrives, systems as outside
    from . import tasklife

    system = _systems(root).get(name)
    if not isinstance(system, dict):
        return "whole" if netdrives.may_open(root, name) == "" else "no"
    if system.get("base"):
        return "rider"  # it runs on another connection and opens with it: the Open to the agent list does not show it, so the line names its connection
    if tasklife.conn_scope(system) == outside.ITEMS:
        return "items"  # its type opens item by item: the link is the one way it is opened for a task, also where `task allow` could open it whole
    return "no" if outside.may_open_any(system) else "whole"


def read(root: Path, task: str) -> Dict[str, Any]:
    """The first `Connections:` line of PLAN.md, read strictly: `{"state": "ok" | "none" | "missing" | "bad", "names": [...], "bad": [...]}`. `missing`: no plan, or no line. `bad`: a part that is not a known
    connection (a name followed by a note, `none` followed by a note, `none` among names), or a connection that does not open whole (`kind_of`); `bad` holds those parts as written. `names`: the readable names, lower case,
    each once, in order. A leading bullet, `**bold**`, backticks around a name, upper case and the full-width comma are read as they are written."""
    try:
        text = tasks.plan_file(root, task).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {"state": "missing", "names": [], "bad": []}
    found = LINE.search(text)
    rest = found.group(1).strip().strip("*").strip() if found else ""
    if not rest:
        return {"state": "missing", "names": [], "bad": []}
    names: List[str] = []
    bad: List[str] = []
    parts = [part.strip() for part in re.split(r"[,，]", rest) if part.strip()]
    have = known(root)
    for part in parts:
        name = " ".join(part.replace("`", "").split()).lower()
        if name == NONE and len(parts) == 1:
            continue
        if name in have and kind_of(root, name) == "whole":
            if name not in names:
                names.append(name)
        else:
            bad.append(part)
    if not parts:
        bad.append(rest)
    if bad:
        return {"state": "bad", "names": names, "bad": bad}
    return {"state": "ok" if names else "none", "names": names, "bad": []}


def closed(root: Path, task: str, data: Dict[str, Any]) -> List[str]:
    """The names of an `ok` line that are not open for the task now (`allow_conn` of the task's record)."""
    from . import tasklife

    found = read(root, task)
    if found["state"] != "ok":
        return []
    held = data.get(tasklife.ALLOW_KEY)
    opened = set(held) if isinstance(held, dict) else set()
    return [name for name in found["names"] if name not in opened]


def line_of(names: List[str]) -> str:
    return "Connections: " + (", ".join(names) if names else NONE)


def write(root: Path, raw_task: str, names: List[str], none: bool) -> Dict[str, Any]:
    """`harness task conns`: write the line into PLAN.md (the first `Connections:` line is replaced; with none, the line goes at the end after a blank line). Refused: no plan yet, names and `--none` both or neither,
    a name not in the connection list, a connection that does not open whole (`kind_of`), autorun live for the task."""
    from . import autorun, task as task_ops, tasklife

    task = task_ops.resolve(root, raw_task)
    data = task_ops.read(root, task)
    task_ops.require_open(data)
    names = [" ".join(str(item).replace("`", "").split()).lower() for item in names if str(item).strip()]
    if bool(names) == bool(none):
        raise CommandError(say("conns.cmd.which", task=task_ops.name_of(task)))
    path = tasks.plan_file(root, task)
    if not path.is_file() or not path.read_text(encoding="utf-8", errors="replace").strip():
        raise CommandError(say("conns.cmd.noplan", plan=f"{task}/{tasks.PLAN_NAME}"))
    have = known(root)
    for name in names:
        if name not in have:
            raise CommandError(say("conns.cmd.unknown", name=name, names=", ".join(item for item in have if kind_of(root, item) == "whole") or "-"))  # only the names the line takes
        kind = kind_of(root, name)
        if kind != "whole":
            raise CommandError(say({"items": "conns.cmd.items", "rider": "conns.cmd.rider"}.get(kind, "conns.cmd.noopen"), name=name, base=str((_systems(root).get(name) or {}).get("base") or "")))
    if autorun.is_live(data):
        raise CommandError(say("conns.cmd.live", task=task))
    names = list(dict.fromkeys(names))
    line = line_of(names)
    approved = bool(tasks.plan_approved(root, task, data))
    text = path.read_text(encoding="utf-8", errors="replace")
    found = LINE.search(text)
    if found:
        text = text[: found.start()] + line + text[found.end():]
    else:
        text = text.rstrip("\n") + "\n\n" + line + "\n"
    path.write_text(text, encoding="utf-8")
    held = data.get(tasklife.ALLOW_KEY) if isinstance(data.get(tasklife.ALLOW_KEY), dict) else {}
    state = {name: name in held for name in names}
    again = say("conns.cmd.again") if approved else ""
    return {"task": task, "line": line, "conns": state, "approved": False, "next": say("conns.cmd.done", line=line, state=_state_text(state), again=again)}


def _state_text(state: Dict[str, bool]) -> str:
    open_, shut = say("conns.cmd.open"), say("conns.cmd.closed")
    return "; ".join(f"{name}: {open_ if on else shut}" for name, on in state.items()) or "-"
