"""Domain skills (M15-8): skills of one business domain live in the knowledge base, not in `.github/skills/`.

  <knowledge base>/domains/<domain>/skills/<skill>/SKILL.md     the same form as a skill in .github/skills/

Copilot finds skills only in fixed folders (`.github/skills/` and the like). So these are not in the `/` menu and not
in the context of every prompt. The harness finds them instead: a task names its domains (`task set-domain`), and
the agent is told which skills those domains have and when each is used; it reads the SKILL.md and follows it.
A knowledge base is `knowledge-base/` or a repository registered with `knowledge_base: true` (target.json).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import skillcheck, targets

DOMAINS_DIR = "domains"
SKILLS_DIR = "skills"
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")  # a folder keeps its case; a name matches it in any case (`sales` is `Sales`)


def bad_names(root: Path) -> List[str]:
    """Folders under `domains/` that `domains` leaves out for their name. Hidden ones are no domains at all."""
    found: List[str] = []
    for _name, base in targets.knowledge_bases(root):
        try:
            items = sorted((base / DOMAINS_DIR).iterdir()) if (base / DOMAINS_DIR).is_dir() else []
        except OSError:
            items = []
        found += [item.name for item in items if item.is_dir() and not NAME.match(item.name) and not item.name.startswith(".")]
    return found


def domains(root: Path) -> Dict[str, Path]:
    """{domain: its folder}, over every knowledge base. The first knowledge base that has a domain wins, and of two
    folders whose names differ only in case, the first (on a file system that tells them apart)."""
    found: Dict[str, Path] = {}
    seen = set()
    for _name, base in targets.knowledge_bases(root):
        for item in domain_folders(base):
            if item.name.lower() not in seen:
                found[item.name] = item
                seen.add(item.name.lower())
    return found


def domain_folders(base: Path) -> List[Path]:
    """The domains of one knowledge base folder: each folder under `domains/` with a valid name, sorted; of two whose names
    differ only in case, the first. The one definition of a domain: every count of domains is the length of this or of `domains`."""
    folder = base / DOMAINS_DIR
    try:
        items = sorted(folder.iterdir()) if folder.is_dir() else []
    except OSError:
        items = []
    found: List[Path] = []
    seen = set()
    for item in items:
        if item.is_dir() and NAME.match(item.name) and item.name.lower() not in seen:
            found.append(item)
            seen.add(item.name.lower())
    return found


def find(known: Dict[str, Path], name: str) -> Optional[str]:
    """The domain's own name (as its folder has it) for a name in any case; None when there is no such domain."""
    if name in known:
        return name
    return next((key for key in known if key.lower() == name.lower()), None)


def shown_path(root: Path, path: Path) -> str:
    """A path the agent can read: from the harness root when it is inside, else as it is on this computer."""
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path)


def skill_pages(folder: Path) -> List[Path]:
    """The SKILL.md of each skill of one domain folder (`skills/<skill>/SKILL.md`): every count of domain skills counts these."""
    base = folder / SKILLS_DIR
    try:
        items = sorted(base.iterdir()) if base.is_dir() else []
    except OSError:
        items = []
    return [item / "SKILL.md" for item in items if (item / "SKILL.md").is_file()]


def skills(root: Path, only: List[str] | None = None) -> List[Dict[str, Any]]:
    """The skills of the domains in `only` (all domains when None): domain, name, description, who starts it, path."""
    out: List[Dict[str, Any]] = []
    wanted = None if only is None else {name.lower() for name in only}
    for domain, folder in domains(root).items():
        if wanted is not None and domain.lower() not in wanted:
            continue
        for page in skill_pages(folder):
            item = page.parent
            try:
                fields, _body = skillcheck.frontmatter(page.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
            user_only = str(fields.get("disable-model-invocation", "")).lower() == "true"
            out.append({
                "domain": domain, "name": fields.get("name") or item.name, "description": fields.get("description", ""),
                "start": "user-only" if user_only else "agent", "path": shown_path(root, page),
            })
    return out


def folders(root: Path) -> List[Path]:
    """Every domain skill folder, for `skill check`."""
    return [(Path(item["path"]) if Path(item["path"]).is_absolute() else root / item["path"]).parent for item in skills(root)]
