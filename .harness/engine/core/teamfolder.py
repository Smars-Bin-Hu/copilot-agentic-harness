"""The team folder (`team_folder` of the `user` policy): a synced folder where this copy publishes its tasks (`modules/task/taskpublish.py`).

This copy writes only in a folder of its own, `<name>-<code>/`: the name of the person and 4 random hex characters, made once, so two computers or two people of one name never write to the same place.
Local state: `.harness/runtime/teamfolder.json`: `{v, person, code, folder, filled_for, sent, keys, error, at}`. `filled_for` is the team folder `sent` (hash of each published copy) and `keys`
(the moment each task was last published at) and `at` (the time of the last publish) belong to; another folder starts them empty.
"""

from __future__ import annotations

import json
import os
import secrets
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, Tuple

from . import config, state, user
from .paths import long_path, runtime_dir

SETTING = "team_folder"
NAME_CHARS = 40


def remembered(root: Path) -> str:
    value = config.policy_or_empty(root, "user").get(SETTING, "")  # a broken policy is doctor's to report
    return value.strip() if isinstance(value, str) else ""


def refused(root: Path, value: str) -> str:
    """Why this cannot be the team folder: `relative`, `folder` (not an existing folder) or `inside` (this repository); "" when it can, and for an empty value (it clears the setting)."""
    if not value:
        return ""
    folder = Path(value).expanduser()
    if not folder.is_absolute():
        return "relative"
    if not folder.is_dir():
        return "folder"
    real, home = folder.resolve(), root.resolve()
    return "inside" if real == home or home in real.parents else ""


def remember(root: Path, value: str) -> None:
    """Keep the folder in user.override.json, next to what the person already keeps there. Raises ValueError when that file is not valid JSON."""
    path = root / ".harness" / "policies" / f"user{config.OVERRIDE_SUFFIX}"
    data: Dict[str, Any] = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    data[SETTING] = str(Path(value).expanduser()) if value else ""
    state.atomic_write(path, data)


def clean_name(name: str) -> str:
    kept = "".join(char if char.isalnum() or char == "-" else "-" for char in str(name or "")).lstrip("._-")
    return kept[:NAME_CHARS] or "someone"


def state_path(root: Path) -> Path:
    return runtime_dir(root) / "teamfolder.json"


def publish_lock(root: Path) -> Path:
    """What `state_lock` is given so one publish, clean or archive move runs at a time (not the lock of the state file: that one is taken inside it)."""
    return runtime_dir(root) / "teamfolder.publish"


def read_state(root: Path) -> Dict[str, Any]:
    try:
        found = json.loads(state_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        found = {}
    found = found if isinstance(found, dict) else {}
    for key, empty in (("person", ""), ("code", ""), ("folder", ""), ("filled_for", ""), ("error", ""), ("at", "")):
        found[key] = found.get(key) if isinstance(found.get(key), str) else empty
    for key in ("sent", "keys"):
        found[key] = found.get(key) if isinstance(found.get(key), dict) else {}
    found["v"] = 1
    return found


def change_state(root: Path, mutator: Callable[[Dict[str, Any]], None]) -> Dict[str, Any]:
    path = state_path(root)
    with state.state_lock(path):
        data = read_state(root)
        before = json.dumps(data, sort_keys=True)
        mutator(data)
        if json.dumps(data, sort_keys=True) != before:
            state.atomic_write(path, data)
    return data


def identity(root: Path) -> Tuple[str, str, str]:
    """(person, code, own folder name). Made the first time and kept: a changed name must not leave the published copies behind."""
    found = read_state(root)
    if not (found["code"] and found["folder"]):
        person = user.who(root)["name"] or "someone"

        def make(data: Dict[str, Any]) -> None:
            if not (data["code"] and data["folder"]):
                data["person"], data["code"] = person, data["code"] or secrets.token_hex(2)
                data["folder"] = f"{clean_name(person)}-{data['code']}"

        found = change_state(root, make)
    return found["person"], found["code"], found["folder"]


def write_bytes(path: Path, content: bytes) -> bool:
    """Write a file of the team folder whole or not at all, and only when its bytes differ (a synced drive uploads what is written)."""
    target = long_path(path)
    try:
        with open(target, "rb") as handle:
            if handle.read() == content:
                return False
    except OSError:
        pass
    handle = tempfile.NamedTemporaryFile("wb", dir=os.path.dirname(target), delete=False)
    try:
        with handle:
            handle.write(content)
        state.replace_retrying(handle.name, target)
    except OSError:
        try:
            os.unlink(handle.name)
        except OSError:
            pass
        raise
    return True


def write_json(path: Path, value: Any) -> bool:
    return write_bytes(path, (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def is_link(path: str) -> bool:
    """A symlink, or a Windows junction: what leads somewhere else than its own name says."""
    return os.path.islink(path) or os.path.normcase(os.path.realpath(path)) != os.path.normcase(os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path)))
