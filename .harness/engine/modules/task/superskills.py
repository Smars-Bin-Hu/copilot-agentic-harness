"""One way to find a skill file of the super agent (1.9, pure, not wired yet): the home's over the shipped.

  find(root, name, file) -> {"text", "source": "home" | "factory" | "", "note"}   for `skills/<name>/<file>`; `file` is `SKILL.md` or `template.md`
  listing(root) -> [{"name", "source", "files"}]                                  the skills there are, home and shipped merged, sorted by name

Order: the home (`.workspace/super/skills/<name>/<file>`, read through `superhome.read_text`: size limit, no links, the home's own gate), then the shipped file in the board's language
(`.harness/contracts/templates/super/<language>/skills/<name>/<file>`), then the shipped English one. Read fresh at every call: the person edits the home file between two turns.
A home file that is not there is the normal case and has no note. A home file that is there but cannot be used (too big, not UTF-8, empty, a link, the home newer or broken, busy) is skipped and `note` says why in a short code (`big`, `bad`, `empty`, `link`, `newer`, `busy`, `migrate`).
`name` and `file` are checked first: `name` is lower case letters, digits and `-` (1 to 64 characters), `file` is one of the two names. Anything else finds nothing: `{"text": "", "source": "", "note": "name"}`. Never raises.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, List

from core import messages

from . import superhome

FILES = ("SKILL.md", "template.md")
NAME = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?")  # no ambiguity: a fixed class, one pass
SHIPPED = ".harness/contracts/templates/super"
SHIPPED_MAX = 16 * 1024  # a shipped file is small; more is not read
NONE = {"text": "", "source": "", "note": ""}


def _valid(name: Any, file: Any = "SKILL.md") -> bool:
    return isinstance(name, str) and isinstance(file, str) and file in FILES and NAME.fullmatch(name) is not None


def _languages(root: Path, wanted: Any = None) -> List[str]:
    try:
        language = wanted if wanted in messages.LANGUAGES else messages.language(root)
    except Exception:  # noqa: BLE001 - the language is a helper
        language = "en"
    return [language, "en"] if language != "en" else ["en"]


def _shipped(root: Path, language: str, name: str, file: str) -> str:
    """The shipped file's text, or None-like `""` when it is not there or cannot be read."""
    try:
        with open(str(Path(root) / SHIPPED / language / "skills" / name / file), "rb") as handle:
            data = handle.read(SHIPPED_MAX + 1)
        return data.decode("utf-8") if len(data) <= SHIPPED_MAX else ""
    except (OSError, ValueError):
        return ""


def find(root: Path, name: Any, file: Any, lang: Any = None) -> Dict[str, str]:
    """`lang`: `en` or `zh` to ask for one language, else the board's own."""
    if not _valid(name, file):
        return {"text": "", "source": "", "note": "name"}
    try:
        note = ""
        found = superhome.read_text(Path(root), f"skills/{name}/{file}")
        if found.problem and found.problem != "missing":
            note = str(found.problem)
        elif found.value is not None and found.value.strip():
            return {"text": found.value, "source": "home", "note": ""}
        elif found.value is not None:
            note = "empty"
        for language in _languages(root, lang):
            text = _shipped(root, language, name, file)
            if text.strip():
                return {"text": text, "source": "factory", "note": note}
        return {"text": "", "source": "", "note": note}
    except Exception:  # noqa: BLE001 - a missing skill must never stop a turn
        return {"text": "", "source": "", "note": "failed"}


def _names(folder: Path) -> Dict[str, List[str]]:
    """The skill folders in `folder` with the files each holds (links are not followed)."""
    out: Dict[str, List[str]] = {}
    try:
        with os.scandir(str(folder)) as entries:
            for entry in entries:
                if not NAME.fullmatch(entry.name) or entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                    continue
                files = [one for one in FILES if os.path.isfile(os.path.join(entry.path, one)) and not os.path.islink(os.path.join(entry.path, one))]
                if files:
                    out[entry.name] = files
    except OSError:
        return {}
    return out


def listing(root: Path) -> List[Dict[str, Any]]:
    try:
        root = Path(root)
        home_skills = superhome.path(root, "skills")
        home = _names(home_skills) if home_skills is not None else {}
        shipped: Dict[str, List[str]] = {}
        for language in reversed(_languages(root)):  # the board's language over English
            for name, files in _names(root / SHIPPED / language / "skills").items():
                shipped[name] = sorted(set(shipped.get(name, [])) | set(files), key=FILES.index)
        out: List[Dict[str, Any]] = []
        for name in sorted(set(home) | set(shipped)):
            files = sorted(set(home.get(name, [])) | set(shipped.get(name, [])), key=FILES.index)
            out.append({"name": name, "source": "home" if name in home else "factory", "files": files})
        return out
    except Exception:  # noqa: BLE001
        return []
