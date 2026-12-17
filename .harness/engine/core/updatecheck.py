"""The check of the self-update: is there a release newer than this copy? It asks the source (`git ls-remote --tags --refs <repo>`, no clone) and writes the `check` part of the
state file (`updatestate.py`). The interface is in `.harness/contracts/update/README.md`. Standard library only. Never raises.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

from . import config, launchenv, procenv, procrun, registry, updatestate
from .paths import utc_now

RELEASE = re.compile(r"^\d{1,3}\.\d{1,3}\.\d{1,3}$")
CHECK_SECONDS = 120.0  # (the person, 2026-12-17) the wait for `git ls-remote`: 8 s timed out at every board start on a slow work computer, and the upgrade button never showed
MAX_OUTPUT = 4_000_000  # a list of tags is small; anything beyond this is not read


def source(root: Path) -> Optional[Dict[str, str]]:
    """`{"repo", "zip"}` from the policy `task` key `update`, or None: it is off, no `repo` is set, or this copy has a `.git` folder or file (a developer's checkout). Never raises."""
    try:
        if (Path(root) / ".git").exists():
            return None
        found = config.load_policy(Path(root), "task").get("update")
    except Exception:  # noqa: BLE001 - a policy that cannot be read is no source
        return None
    if not isinstance(found, dict) or found.get("enabled") is False:
        return None
    repo = found.get("repo")
    if not isinstance(repo, str) or not repo.strip():
        return None
    package = found.get("zip")
    return {"repo": repo.strip(), "zip": package.strip() if isinstance(package, str) else ""}


def newest(tags: Iterable[str], have: str) -> str:
    """The newest release tag above `have` (by its numbers: 1.9.10 is above 1.9.9), or "". A tag that is no release (`1.9.20-beta`, `v2`) is never offered."""
    floor = registry.version_numbers(have)
    best = ""
    best_numbers = floor
    for tag in tags:
        if not isinstance(tag, str) or not RELEASE.match(tag):
            continue
        numbers = registry.version_numbers(tag)
        if numbers > best_numbers:
            best, best_numbers = tag, numbers
    return best


def _environment(root: Path) -> Dict[str, str]:
    env = dict(procenv.environ())
    for key, value in launchenv.extra(root).items():
        for name in [name for name in env if name.upper() == key.upper() and name != key]:
            del env[name]  # Windows spells PATH `Path`: one spelling stays
        env[key] = value
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _part(state: str, have: str, version: str = "", why: str = "") -> Dict[str, Any]:
    return {"state": state, "have": have, "version": version, "why": why, "at": utc_now()}


def _ask(root: Path, repo: str, have: str, timeout: float) -> Dict[str, Any]:
    env = _environment(root)
    key = next((name for name in env if name.upper() == "PATH"), "PATH")
    git = shutil.which("git", path=env.get(key, ""))
    if not git:
        return _part("failed", have, why="git")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        done = procrun.run([git, "ls-remote", "--tags", "--refs", "--", repo], timeout=timeout, env=env, creationflags=flags, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return _part("failed", have, why="timeout")
    except (OSError, subprocess.SubprocessError):
        return _part("failed", have, why="git")
    if done.returncode != 0:
        return _part("failed", have, why="network")
    text = (done.stdout or b"")[:MAX_OUTPUT].decode("utf-8", "replace")
    tags = [line.split("\trefs/tags/", 1)[1].strip() for line in text.splitlines() if "\trefs/tags/" in line]
    version = newest(tags, have)
    return _part("new", have, version) if version else _part("current", have)


def check(root: Path, timeout: float = CHECK_SECONDS) -> Dict[str, Any]:
    """Ask the source, write the `check` part of the state file and return it. Never raises."""
    root = Path(root)
    have = ""
    try:
        have = registry.harness_version(root)
        found = source(root)
        part = _part("off", have) if found is None else _ask(root, found["repo"], have, timeout)
    except Exception:  # noqa: BLE001 - the last net: a check must never take the board down
        part = _part("failed", have, why="git")
    updatestate.write(root, "check", part)
    return part


def start(root: Path) -> None:
    """`check` in a daemon thread; returns at once."""
    threading.Thread(target=check, args=(Path(root),), name="update-check", daemon=True).start()
