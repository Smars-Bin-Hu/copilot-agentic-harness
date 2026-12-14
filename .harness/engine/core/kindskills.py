"""Skills for one kind of task live in `.harness/skills/`, not in `.github/skills/` (1.9.37).

  .harness/skills/<skill>/SKILL.md     the same form as a skill in .github/skills/, with `task-kind: <kind>[, <kind>]`

Copilot loads the name and the description of every skill in `.github/skills/` into every chat. A skill that only one
kind of task uses (building the knowledge base) costs every other chat that text. So it lives here, where Copilot does
not look, and the harness tells the agent: a task of that kind gets the names on every prompt (`hint`), and
`skill list` / `skill show` find any of them. The agent reads the SKILL.md and follows it, as with a domain skill.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from . import skillcheck, tasks

SKILLS_DIR = ".harness/skills"
KIND_KEY = "task-kind"


def kinds_of(fields: Dict[str, str]) -> List[str]:
    """The task kinds a skill names in `task-kind` (one, or several with commas), lowercase, as written: `bad_kinds` says which are not kinds."""
    return [word.strip().lower() for word in str(fields.get(KIND_KEY, "")).strip("[] ").split(",") if word.strip()]


def bad_kinds(fields: Dict[str, str]) -> List[str]:
    return [kind for kind in kinds_of(fields) if kind not in tasks.KINDS]


def pages(root: Path) -> List[Path]:
    base = root / SKILLS_DIR
    try:
        items = sorted(base.iterdir()) if base.is_dir() else []
    except OSError:
        items = []
    return [item / "SKILL.md" for item in items if (item / "SKILL.md").is_file()]


def folders(root: Path) -> List[Path]:
    """Every skill folder here, for `skill check`."""
    return [page.parent for page in pages(root)]


def skills(root: Path, kind: Optional[str] = None) -> List[Dict[str, Any]]:
    """The skills kept here (only those of `kind` when given): name, description, kinds, who starts it, path."""
    out: List[Dict[str, Any]] = []
    for page in pages(root):
        try:
            fields, _body = skillcheck.frontmatter(page.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
        kinds = kinds_of(fields)
        if kind is not None and kind not in kinds:
            continue
        user_only = str(fields.get("disable-model-invocation", "")).lower() == "true"
        out.append({
            "name": fields.get("name") or page.parent.name, "description": fields.get("description", ""), "kinds": kinds,
            "start": "user-only" if user_only else "agent", "path": page.relative_to(root).as_posix(),
        })
    return out


WHEN_MAX = 320  # characters of a description's "Use when" sentence in the list with reasons


def when(description: str) -> str:
    """The sentence of a description that says when the skill is used (`Use when ...`), without its keywords; its first sentence when it has none. One pass, cut at `WHEN_MAX`."""
    text = " ".join(str(description or "")[:4000].split())
    text = text.split(" Keywords:")[0]
    start = text.find(". Use ")
    text = text[start + 2:] if start >= 0 else text.split(". ")[0]
    text = text.rstrip(". ")
    return text if len(text) <= WHEN_MAX else text[:WHEN_MAX].rsplit(" ", 1)[0] + " ..."


def hint(root: Path, kind: str, reasons: bool = False) -> str:
    """For a task of `kind`: the names of its skills kept here and where to read one. Empty when the kind has none. One line on every prompt of the task;
    with `reasons`, one line per skill with when it is used (`task new`, `task open`, a worker's start): what Copilot's own list would have told the agent."""
    from . import messages  # noqa: PLC0415
    from .paths import cli_command  # noqa: PLC0415

    found = skills(root, kind) if kind in tasks.KINDS else []
    if not found:
        return ""
    if reasons:
        lines = "\n".join(f"- {item['name']}: {when(item['description'])}" for item in found)
        return messages.text("kind.inject.reasons", kind=messages.text(f"task.kind.{kind}"), lines=lines, folder=SKILLS_DIR)
    return messages.text("kind.inject", kind=messages.text(f"task.kind.{kind}"), names=", ".join(item["name"] for item in found), folder=SKILLS_DIR, command=cli_command())


def page_of(root: Path, name: str) -> Optional[Path]:
    """The SKILL.md of a skill by its name, in `.github/skills/` or here (a plain name only: never a path)."""
    if not skillcheck.NAME.match(name or ""):
        return None
    for base in (root / skillcheck.SKILLS_DIR, root / SKILLS_DIR):  # a name in both: the one Copilot loads, as `all_pages`
        page = base / name / "SKILL.md"
        if page.is_file():
            return page
    return None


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
    base = root / skillcheck.SKILLS_DIR
    try:
        loaded = sorted(base.glob("*/SKILL.md")) if base.is_dir() else []
    except OSError:
        loaded = []
    have = {page.parent.name for page in loaded}
    return sorted(loaded + [page for page in pages(root) if page.parent.name not in have], key=lambda page: page.parent.name)


def budget(root: Path) -> Dict[str, Any]:
    """What every chat carries: the count of the skills in `.github/skills/` and the bytes of their names and descriptions; and the same for the skills kept here."""
    def total(found: List[Path]) -> Dict[str, int]:
        size = 0
        for page in found:
            try:
                fields, _body = skillcheck.frontmatter(page.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
            size += len((fields.get("name") or page.parent.name).encode("utf-8")) + len(str(fields.get("description", "")).encode("utf-8"))
        return {"skills": len(found), "bytes": size}

    base = root / skillcheck.SKILLS_DIR
    try:
        loaded = [item / "SKILL.md" for item in sorted(base.iterdir()) if (item / "SKILL.md").is_file()] if base.is_dir() else []
    except OSError:
        loaded = []
    return {"every_chat": total(loaded), "on_demand": total(pages(root))}
