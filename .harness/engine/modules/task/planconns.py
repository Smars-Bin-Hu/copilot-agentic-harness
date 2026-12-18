"""(smars-beta, autorun fence) The `Connections:` line of PLAN.md: the connections the plan's steps use. Autorun does not start while one of them is not open to the agent for the task, so that a run
does not stop at its first call on a closed connection. No line, or `none`, means none. Reads only."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List

from core import tasks

LINE = re.compile(r"^\s*[-*]?\s*\**connections\**\s*:\s*(.*)$", re.IGNORECASE | re.MULTILINE)
NONE = {"", "none", "-", "n/a"}


def listed(root: Path, task: str) -> List[str]:
    """The names on the first `Connections:` line of PLAN.md, lower case, in their order, each once. [] when there is no plan, no line, or `none`."""
    try:
        text = tasks.plan_file(root, task).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    found = LINE.search(text)
    if not found:
        return []
    names: List[str] = []
    for part in re.split(r"[,，;；]", found.group(1)):
        name = " ".join(re.sub(r"[`*]", "", part).split()).lower()
        if name not in NONE and name not in names:
            names.append(name)
    return names


def closed(root: Path, task: str, data: Dict[str, Any]) -> List[str]:
    """The listed connections that are not open for the task now (`allow_conn` of the task's record)."""
    from . import tasklife

    held = data.get(tasklife.ALLOW_KEY)
    opened = set(held) if isinstance(held, dict) else set()
    return [name for name in listed(root, task) if name not in opened]
