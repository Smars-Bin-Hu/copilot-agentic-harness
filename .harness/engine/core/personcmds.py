"""The commands a person decides, and the board button each one has (1.9.4, step 5).

No text that reaches the agent tells it to have the person run a command in a terminal. When the gate refuses one of these commands, it says that the person decides it on the board and names the button
(the name comes from the message table, so it is the text on the screen, in the language of the board). A command with no button says only that the person decides it and nothing is asked.

`PERSON_ONLY` holds, for each command of the person-only rule of `gate.json` (`builtin.py` has the copy), a pattern over the words after `harness` and the key of its board button (None: no button).
`test_no_person_runs` checks that every command named in that rule has a row here. Stdlib only."""

from __future__ import annotations

import re
from typing import List, Optional, Tuple

from core import messages

# (name, pattern over the words after `harness`, key of the button's text or None, where the button is). Order matters: the first row that matches wins.
PERSON_ONLY: List[Tuple[str, str, Optional[str], str]] = [
    ("task approve-plan", r"task\s+approve-plan\b", "board.action.approve-plan", "the task page"),
    ("task confirm-req", r"task\s+confirm-req\b", "board.action.confirm-req", "the task page"),
    ("task approve-promote", r"task\s+approve-promote\b", "board.action.approve-promote", "the task page"),
    ("task recover", r"task\s+recover\b", "board.action.recover", "the task page"),
    ("task review extend", r"task\s+review\s+extend\b", "board.action.review-extend", "the task page"),
    ("task review waive", r"task\s+review\s+waive\b", "board.action.review-waive", "the task page"),
    ("task review dismiss", r"task\s+review\s+dismiss\b", "board.action.review-dismiss", "the task page"),
    ("task review set", r"task\s+review\s+set\b", "board.action.review-set", "the task page"),
    ("task test runner", r"task\s+test\s+runner\b", "board.action.test-runner", "the task page"),
    ("task allow", r"task\s+allow\b", "board.action.task-allow", "the task page"),
    ("task pause", r"task\s+pause\b", "board.action.pause", "the task page"),
    ("task resume", r"task\s+resume\b", "board.action.resume", "the task page"),
    ("task offwork", r"task\s+offwork\b", "gate.person.button.offwork", "the task list"),
    ("task onwork", r"task\s+onwork\b", "gate.person.button.onwork", "the task list"),
    ("task autorun on", r"task\s+autorun\s+on\b", "board.action.autorun-on", "the task page"),
    ("task board", r"task\s+board\b", None, ""),
    ("approve-command", r"approve-command\b", None, ""),
    ("approve-action", r"approve-action\b", "board.action.approve-action", "the task page"),
    ("skill pin", r"skill\s+pin\b", None, ""),
    ("skill unpin", r"skill\s+unpin\b", None, ""),
    ("skill settle", r"skill\s+settle\b", None, ""),
    ("admin on", r"admin\s+on\b", None, ""),
    ("doctor --accept-hooks", r"doctor\b[^;&|\n]*--accept-hooks\b", None, ""),
    ("doctor --accept", r"doctor\b[^;&|\n]*--accept\b(?!-)", "board.integrity.button", "the setup part of the board"),
]

_COMPILED = [(name, re.compile(pattern, re.IGNORECASE), key, where) for name, pattern, key, where in PERSON_ONLY]


def find(words: str) -> Optional[Tuple[str, Optional[str], str]]:
    """(name, button key, where) of the person-only command in `words` (the text after `harness`, or a command name), or None."""
    text = str(words or "")
    for name, regex, key, where in _COMPILED:
        if regex.search(text):
            return name, key, where
    return None


def note(words: str) -> str:
    """The sentence for the agent: the person decides on the board (naming the button), or the person decides and nothing is asked. Always something: an unknown command gets the second."""
    found = find(words)
    if found and found[1]:
        return messages.text("gate.person.button", button=messages.text(found[1]), where=_where(found[2]))
    return messages.text("gate.person.nobutton")


PERSON_WHY = ("a person decides this on the board", "\u8fd9\u7c7b\u4e8b\u7531\u7528\u6237\u5728\u770b\u677f\u4e0a\u51b3\u5b9a")  # ASCII escapes: the engine holds no Chinese outside the tables  # the start of the `why` of the person-only rule of gate.json


def refused(why: str, command: str) -> str:
    """The `next` part of a refusal of a terminal command: for a person-only command the board button (or "nothing to ask"); for any other refusal the general way."""
    if str(why or "").startswith(PERSON_WHY):
        return note(command) if find(command) else messages.text("gate.person.nobutton")
    return messages.text("gate.person.other")


def _where(where: str) -> str:
    return messages.text({"the task page": "gate.person.where.task", "the task list": "gate.person.where.list", "the setup part of the board": "gate.person.where.setup"}.get(where, "gate.person.where.task"))
