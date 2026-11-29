"""Notices (1.9.x): "this task changed", told to the board so it looks again.

A notice carries no content: only the task's folder name and which part changed. It only makes the board faster; the board still checks the files
itself, so a lost notice costs time and nothing else. This is what the board shows, never what decides whether a call is allowed: the gate and the
hooks must not read anything from here.

- In the board process, `listen(fn)` was called: `changed` calls each `fn(task, part)`. A listener must only set a flag or queue (no disk, no long lock).
- In a `harness` command, the entry point called `outbound(True)`: `changed` sends one small HTTP request to the board's port and does not read the answer, only when the
  board's file `board-serve.json` says `core: hub`. The board's own process calls `outbound(False)`: it never sends to itself.
- Anywhere else (a hook that judges on its own) `changed` does nothing at all: no file read, no socket. That time would be added to the hook's.

It imports only `json` and `os` at the top (`socket` is loaded by the function that sends, so a command that changes no task never loads it), and it never raises and never waits longer than CONNECT_S.
"""

from __future__ import annotations

import json
import os
from typing import Callable, List

CONNECT_S = 0.05  # the longest a command waits for the board to accept the connection

_listeners: List[Callable[[str, str], None]] = []
_outbound = False


def listen(fn: Callable[[str, str], None]) -> None:
    """The board registers who wants to hear (`fn(task, part)`)."""
    if fn not in _listeners:
        _listeners.append(fn)


def unlisten(fn: Callable[[str, str], None]) -> None:
    """The board takes a listener away when it stops (and a test cleans up)."""
    try:
        _listeners.remove(fn)
    except ValueError:
        pass


def outbound(on: bool = True) -> None:
    """The entry point of a `harness` command allows `changed` to tell a board in another process."""
    global _outbound
    _outbound = bool(on)


def changed(root, task: str, part: str = "state") -> None:
    """Call this after the files are written. Safe in every process; never raises."""
    try:
        if _listeners:
            for fn in list(_listeners):
                try:
                    fn(task, part)
                except Exception:  # noqa: BLE001 - one bad listener must not stop the others or the caller
                    pass
        elif _outbound:
            _send(root, task, part)
    except Exception:  # noqa: BLE001
        pass


def _port(root) -> int:
    """The port of the board, only when its file says `core: hub` (every board of this version writes it): a file with no `core` is a board of an older version and is told nothing."""
    with open(os.path.join(str(root), ".harness", "runtime", "board-serve.json"), encoding="utf-8") as handle:
        found = json.load(handle)
    if found.get("core") != "hub":
        raise ValueError("not a hub board")
    return int(found["port"])


def _send(root, task: str, part: str) -> None:
    """One hand-written request; the answer is not read. Board not there, file not there, any error: nothing."""
    try:
        import socket  # here, not at the top: only a command that really tells the board pays for it

        port = _port(root)
        body = json.dumps({"task": str(task), "part": str(part)}).encode("utf-8")
        head = ("POST /api/notice HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nX-Harness-Board: 1\r\nContent-Type: application/json\r\n"
                "Content-Length: %d\r\nConnection: close\r\n\r\n" % (port, len(body))).encode("ascii")
        sock = socket.create_connection(("127.0.0.1", port), timeout=CONNECT_S)
        try:
            sock.settimeout(CONNECT_S)
            sock.sendall(head + body)
        finally:
            sock.close()
    except Exception:  # noqa: BLE001
        pass
