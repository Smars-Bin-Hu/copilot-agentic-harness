"""Skills for one kind of task live in `.harness/skills/`, not in `.github/skills/`.

  .harness/skills/<skill>/SKILL.md     the same form as a skill in .github/skills/, with `task-kind: <kind>[, <kind>]`

Copilot loads the name and the description of every skill in `.github/skills/` into every chat. A skill that only one
kind of task uses (building the knowledge base) costs every other chat that text. So it lives here, where Copilot does
not look, and the harness tells the agent: a task of that kind gets the names on every prompt (`hint`), and
`skill list` / `skill show` find any of them. The agent reads the SKILL.md and follows it, as with a domain skill.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from . import skillcatalog, tasks

SKILLS_DIR = skillcatalog.KEPT_DIR
KIND_KEY = "task-kind"


def kinds_of(fields: Dict[str, str]) -> List[str]:
    """The task kinds a skill names in `task-kind` (one, or several with commas), lowercase, as written: `bad_kinds` says which are not kinds."""
    return skillcatalog.words(fields, KIND_KEY)


def bad_kinds(fields: Dict[str, str]) -> List[str]:
    return [kind for kind in kinds_of(fields) if kind not in tasks.KINDS]


def _kept(root: Path) -> List[Dict[str, Any]]:
    """The catalog's entries of the places that are the harness's own and not listed by Copilot: `.harness/skills/`."""
    return [item for item in skillcatalog.entries(root, ("harness",)) if not item["listed"]]


def pages(root: Path) -> List[Path]:
    return [item["folder"] / skillcatalog.SKILL_FILE for item in _kept(root)]


def folders(root: Path) -> List[Path]:
    """Every skill folder here, for `skill check`."""
    return [item["folder"] for item in _kept(root)]


def skills(root: Path, kind: Optional[str] = None) -> List[Dict[str, Any]]:
    """The skills kept here (only those of `kind` when given): name, description, kinds, who starts it, path. Read through the catalog."""
    return [{"name": item["name"], "description": item["description"], "kinds": item["attrs"]["kinds"], "start": item["start"], "path": item["path"]}
            for item in _kept(root) if kind is None or kind in item["attrs"]["kinds"]]


WHEN_MAX = 1024  # characters of a description in the list with reasons (the most `skill check` lets a description have)


def when(description: str) -> str:
    """A description as Copilot's own list would show it: what the skill does and when it is used, without its keywords. One pass, cut at `WHEN_MAX`."""
    text = " ".join(str(description or "")[:4000].split())
    text = text.split(" Keywords:")[0].rstrip(". ")
    return text if len(text) <= WHEN_MAX else text[:WHEN_MAX].rsplit(" ", 1)[0] + " ..."


def hint(root: Path, kind: str, reasons: bool = False) -> str:
    """For a task of `kind`: the names of its skills kept here and where to read one. Empty when the kind has none. One line on every prompt of the task;
    with `reasons`, one line per skill with its description (`task new`, `task open`, a worker's start): what Copilot's own list would have told the agent."""
    from . import messages  # noqa: PLC0415

    found = skills(root, kind) if kind in tasks.KINDS else []
    if not found:
        return ""
    if reasons:
        lines = "\n".join(f"- {item['name']}: {when(item['description'])}" for item in found)
        return messages.text("kind.inject.reasons", kind=messages.text(f"task.kind.{kind}"), lines=lines, folder=SKILLS_DIR)
    return messages.text("kind.inject", kind=messages.text(f"task.kind.{kind}"), names=", ".join(item["name"] for item in found), folder=SKILLS_DIR)


def page_of(root: Path, name: str) -> Optional[Path]:
    """The SKILL.md of a skill by its name, in `.github/skills/` or here (a plain name only: never a path). The catalog's `page_of` finds a skill in any place; this one is the harness's own two."""
    return skillcatalog.page_of(root, name, ("harness",))


def kept(root: Path, name: str) -> bool:
    """The skill is here and not in `.github/skills/`: Copilot has no `/<name>` for it."""
    page = page_of(root, name)
    return page is not None and page.parent.parent == root / SKILLS_DIR


def call(root: Path, name: str) -> str:
    """How a message starts a skill: `/<name>` for one Copilot knows; for one kept here, words that say where its file is (fixed English, as every first message of the board)."""
    if kept(root, name):
        return f"Use the skill {name}: read `{SKILLS_DIR}/{name}/SKILL.md` and follow it."
    return f"/{name}"


def all_pages(root: Path) -> List[Path]:
    """The SKILL.md of every skill of this copy that is a file in it: `.github/skills/`, then those kept here (a name in both: the one Copilot loads)."""
    found: Dict[str, Path] = {}
    for item in skillcatalog.entries(root, ("harness",)):
        found.setdefault(item["folder"].name, item["folder"] / skillcatalog.SKILL_FILE)
    return [found[name] for name in sorted(found)]


def budget(root: Path) -> Dict[str, Any]:
    """What every chat carries: the count of the skills in `.github/skills/` and the bytes of their names and descriptions; and the same for the skills kept here. Both of the harness's own places;
    `skillcatalog.budget` counts every place."""
    mine = skillcatalog.entries(root, ("harness",))
    return {"every_chat": skillcatalog.weight(item for item in mine if item["listed"]), "on_demand": skillcatalog.weight(item for item in mine if not item["listed"])}
