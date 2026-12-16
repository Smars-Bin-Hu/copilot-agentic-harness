"""The pins of the `/ Skill` menu (2.0): the skills a person wants the menu of the board to list.

`.harness/policies/skillpins.override.json` is `{"pins": ["<name>", ...]}`, in the order pinned. It is a file of this computer (git ignores it, an upgrade leaves it) and only a person writes it:
the agent cannot write under `.harness/policies/`, so a skill from outside cannot pin itself. A pin changes what the menu lists and nothing else: the catalog, the injection and the gate do not read it.
A file that cannot be read, or is not in this form, pins nothing (the menu lists all) and `problem` says why: the doctor reports it.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import List

from . import messages, skillcheck

NAME = "skillpins"  # the policy name: it has no shipped file, only this person's override
FILE = Path(".harness") / "policies" / "skillpins.override.json"
MAX_BYTES = 64 * 1024
MAX_PINS = 500
TELL_S = 0.5  # the longest `tell_board` waits for a board to accept and to answer


def path(root: Path) -> Path:
    return Path(root) / FILE


def _load(root: Path) -> List[str]:
    """The pins; raises ValueError (with the reason) when the file is there and cannot be used."""
    target = path(root)
    try:
        with open(target, "rb") as handle:
            raw = handle.read(MAX_BYTES + 1)
    except FileNotFoundError:
        return []
    except OSError as error:
        raise ValueError(str(error)) from error
    if len(raw) > MAX_BYTES:
        raise ValueError(messages.text("skillpins.too_big", bytes=MAX_BYTES))
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError) as error:
        raise ValueError(str(error)) from error
    names = data.get("pins") if isinstance(data, dict) else None
    if not isinstance(names, list) or len(names) > MAX_PINS or any(not isinstance(name, str) or not skillcheck.NAME.match(name) for name in names):
        raise ValueError(messages.text("skillpins.form"))
    return list(dict.fromkeys(names))


def read(root: Path) -> List[str]:
    """The pinned names in the order pinned; [] when there is no file, or it cannot be used."""
    try:
        return _load(root)
    except ValueError:
        return []


def problem(root: Path) -> str:
    """Why the file pins nothing, or "" when it is fine or not there."""
    try:
        _load(root)
        return ""
    except ValueError as error:
        return " ".join(str(error).split())[:200]


def write(root: Path, names: List[str]) -> None:
    """The file, written to a temporary file in the same folder and then renamed: a half-written file is never seen. Raises ValueError for a name that is no skill name."""
    clean = list(dict.fromkeys(names))
    if len(clean) > MAX_PINS or any(not isinstance(name, str) or not skillcheck.NAME.match(name) for name in clean):
        raise ValueError(messages.text("skillpins.form"))
    target = path(root)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name("." + target.name + ".tmp")
    try:
        temporary.write_text(json.dumps({"pins": clean}, indent=2) + "\n", encoding="utf-8")
        os.replace(str(temporary), str(target))
    finally:
        if temporary.exists():
            temporary.unlink()


def set_pin(root: Path, name: str, on: bool) -> List[str]:
    """Pin (`on`) or unpin a name; the new list. Pinning keeps the order: a name already pinned stays where it is."""
    names = read(root)  # a file that cannot be used is written over: the person pins again
    if on and name not in names:
        names.append(name)
    if not on:
        names = [item for item in names if item != name]
    write(root, names)
    return names


def tell_board(root: Path) -> bool:
    """Tell a running board that the pins changed: `POST /api/notice {"part": "skills"}` (INTERFACE 6b). The board then reads the file once and tells its pages. The port is the one the board wrote in
    `board-serve.json` (only a board that keeps the hub is told, as `core/notify.py`). Returns True when a board answered; False when none is there or it did not answer. Never raises, never waits long."""
    try:
        import socket  # noqa: PLC0415 - only a command that pins pays for it

        from . import notify  # noqa: PLC0415

        port = notify._port(root)
        body = json.dumps({"part": "skills"}).encode("ascii")
        head = ("POST /api/notice HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nX-Harness-Board: 1\r\nContent-Type: application/json\r\nContent-Length: %d\r\nConnection: close\r\n\r\n" % (port, len(body))).encode("ascii")
        with socket.create_connection(("127.0.0.1", port), timeout=TELL_S) as sock:
            sock.settimeout(TELL_S)
            sock.sendall(head + body)
            return sock.recv(16).startswith(b"HTTP/1.")
    except Exception:  # noqa: BLE001 - the board reads the file at its next start anyway
        return False
