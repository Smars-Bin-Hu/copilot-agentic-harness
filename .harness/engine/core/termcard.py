"""The card of a terminal command that waits for a person (1.9.4, step 4).

A terminal command that a rule of `gate.json` (`terminal.ask`) holds (a delete, a call to the network, an install, `harness logs prune`) is a held call like an outside call and a git change: an entry of `action-approvals.json` with
`system: "terminal"` (a pseudo-system: no connection, nothing to Open). The gate writes the entry (`modules/gate/handler.py`, `check_terminal_ask`); this file says it in words for the task page, the super view and the green cards.

Entry fields (besides the common ones): `verb` (the program the command starts with: `rm`, `curl`, `pip`), `why` (the rule's reason, in a line: "it deletes files"), `folder` (the name of the folder it runs in).
"""

from __future__ import annotations

import os
import re
from typing import Any, Dict, List

from . import messages

SYSTEM = "terminal"
PROGRAM = re.compile(r"^(?:(?:sudo|[A-Za-z_][A-Za-z0-9_]*=\S*)\s+)*(?:\S*[/\\])?([A-Za-z0-9_.-]+)")


def is_terminal(entry: Dict[str, Any]) -> bool:
    return str((entry or {}).get("system") or "") == SYSTEM


def program_of(command: str) -> str:
    """The program a command line starts with, in lower case, with no folder and no `.exe`: the word for the card's "what". "" when none can be read."""
    found = PROGRAM.match(" ".join(str(command or "").split()))
    name = found.group(1).lower() if found else ""
    return name[:-4] if name.endswith(".exe") else name


def folder_of(cwd: str) -> str:
    return os.path.basename(str(cwd or "").rstrip("/\\"))


def _rule_texts() -> List[Any]:
    """The reasons of the rules of `gate.json` (`terminal.ask` and `terminal.deny`), one text per language: what a card's reason is said again from."""
    from . import config, paths  # here, not at the top: the gate's policy is read only when a card is drawn

    rules = config.policy_or_empty(paths.repo_root(), "gate").get("terminal") or {}
    return [rule.get("why") for kind in ("ask", "deny") for rule in (rules.get(kind) or []) if isinstance(rule, dict)]


def why_of(entry: Dict[str, Any]) -> str:
    """The reason of the card in the language of the page (fix/gate-false-holds, W8-14): the hook wrote it in its own language, which may not be the board's now."""
    why = str(entry.get("why") or "")
    if not why.strip():
        return ""
    return " ".join(messages.respoken(why, _rule_texts()).replace("`", "").split())


def title(entry: Dict[str, Any]) -> str:
    """What the command does, in a line: the rule's reason with a capital ("It deletes files"), else that a command waits."""
    why = why_of(entry)
    return why[:1].upper() + why[1:] if why else messages.text("desk.term.title.plain")


def line(entry: Dict[str, Any]) -> str:
    """The row of a list (the super view): what it does, then the folder it runs in."""
    said, folder = title(entry), str(entry.get("folder") or "")
    return said + (" · " + folder if folder and folder not in said else "")


def view(entry: Dict[str, Any]) -> Dict[str, Any]:
    """What the page draws of a terminal command beyond the common fields of a card: plain data, no markup."""
    return {"title": title(entry), "line": line(entry), "verb": str(entry.get("verb") or ""), "folder": str(entry.get("folder") or ""), "why": why_of(entry)}
