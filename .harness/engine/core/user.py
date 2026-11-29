"""Who uses this copy of the harness: the `user` policy. An agent asks for the name with `harness user`."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Dict, Optional

from . import config, procenv, skillcheck

POLICY_NAME = "user"
GIT_TIMEOUT = 5


GIT_ENV = ("GIT_DIR", "GIT_CONFIG", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS", "XDG_CONFIG_HOME")  # any of these changes which files git reads: ask git


def _config_name(path: Path) -> Optional[str]:
    """`user.name` of one git config file: the last one, "" when it has none, None when this reader cannot be sure (an include, a quote or an escape, a file it cannot read)."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""
    except (OSError, UnicodeDecodeError):
        return None
    section, found = "", ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line[0] in "#;":
            continue
        if line.startswith("["):
            if not line.endswith("]"):
                return None
            section = line[1:-1].strip().lower()
            if section.startswith("include"):  # [include] and [includeIf "..."]: other files git would read
                return None
            continue
        key, equal, value = line.partition("=")
        if section == "core" and key.strip().lower() == "worktreeconfig" or section == "extensions" and key.strip().lower() == "worktreeconfig":
            return None  # a config.worktree may hold the name too
        if section == "user" and key.strip().lower() == "name":
            if not equal or any(char in value for char in '"\\#;') or not value.strip():
                return None  # an empty name is a name to git: ask it
            found = value.strip()
    return found


def _repo_config(root: Path) -> Optional[Path]:
    """The config file of the repository at `root`; None when `.git` is not a plain folder (a worktree, a submodule): git is asked then."""
    folder = root / ".git"
    if folder.is_dir():
        return folder / "config"
    if folder.exists() or any((parent / ".git").exists() for parent in Path(root).resolve().parents):
        return None  # a worktree, or a folder inside another repository: git would read that one's file
    return root / ".git-none"  # no repository: no local file


def read_git_name(root: Path) -> Optional[str]:
    """(doctor-split) `git config user.name` read from the files, with no git process (about a second on a work computer): the repository's file, then the global one.
    None when only git can say: a variable that moves git's files, a worktree, an include, an odd value, or a name in neither file (the system file's place differs by install)."""
    if any(procenv.getenv(name) for name in GIT_ENV):
        return None
    local = _repo_config(root)
    if local is None:
        return None
    try:
        home = procenv.home()
    except (RuntimeError, KeyError, OSError):  # no home to be found: git may still know
        return None
    given = procenv.getenv("HOME")
    if given and os.path.normcase(os.path.abspath(given)) != os.path.normcase(str(home)):
        return None  # Windows with HOME set (Git Bash): git reads HOME's file, Python another
    for path in (local, home / ".gitconfig", home / ".config" / "git" / "config"):
        found = _config_name(path)
        if found is None:
            return None
        if found:
            return found
    return None


def git_name(root: Path) -> str:
    found = read_git_name(root)
    if found:
        return found
    try:
        done = subprocess.run(
            ["git", "config", "user.name"], cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=GIT_TIMEOUT, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def who(root: Path) -> Dict[str, str]:
    """The name and where it comes from (`user.override.json`, `git` or `none`), and the prefix of the company's skills ("" when there is none)."""
    prefix = skillcheck.company_prefix(root)
    name = config.policy_or_empty(root, POLICY_NAME).get("name", "")  # a broken policy is doctor's to report
    if isinstance(name, str) and name.strip():
        return {"name": name.strip(), "source": f"{POLICY_NAME}{config.OVERRIDE_SUFFIX}", "skill_prefix": prefix}
    name = git_name(root)
    return {"name": name, "source": "git" if name else "none", "skill_prefix": prefix}
