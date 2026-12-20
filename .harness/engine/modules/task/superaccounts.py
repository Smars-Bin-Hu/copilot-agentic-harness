"""What an answer cost and who gave it (super agent rework, step 20; design section 8): the accounts of a day, in three layers. Pure functions: they read a record and write nothing.

  code    the board answered with no call to the agent: the notes it writes when a task waits, fails or delivers (`supernotes`). Counted, never priced.
  super   one turn of the super agent's chat, whatever its kind (`ask`, `summary`, and the kinds other steps add, such as `report` and `stop`). One turn is one call, however many tasks its message carried.
  asked   a question that went to a task's own chat (an entry of `asks` in a record of an older harness: nothing makes one any more).

  of_turn(item, nano)   `{layer: "super", what: <kind>, credits}` of one exchange of the record. `nano` is `rec["turn_nano"].get(turn)`; None while the cost is not known.
  of_ask(entry)         `{layer: "asked", task, credits}` of one entry of `asks`; `credits` is None when the link did not hold the cost of the task's turn.
  totals(rec, notes)    `{code: {n}, super: {n, credits, other, by: {kind: {n, credits}}}, asked: {n, credits}}` for the day of the record.

`super.n` counts the exchanges that ended (`end` is set, not `lost`: no answer ever came, so no call is known to have been made). A kind this module does not know is counted under its own name.
`super.credits` is the sum of `rec["turn_nano"]`, which is the turns' part of `Brain.spent`. `Brain.spent` is the larger of that sum and what the events file of the Copilot session says (`prior_nano` + `cost.nano`): the file also holds
calls no turn of the record explains (a turn that still runs, a turn of an earlier chat of the day that ended unseen, a retry inside a turn). `super.other` is that difference, never negative, so that `super.credits + super.other == spent`.
A turn with no known cost counts in `n` and as 0 in the sums. `asked.credits` is the sum of the costs that are known, None when the day has asks that ended and none of them has a known cost, 0.0 when no ask ended.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

from core import copilot_events

from . import superjournal

NANO = copilot_events.NANO
UNKNOWN_KIND = "ask"  # an exchange with no `kind` is an `ask`, as `messages_of` reads it


def turn_nano(turn: Any) -> Optional[float]:
    """The cost of one turn of a chat, in nano units, as its `usage` says; None when it does not say (the same reading as `superbrain.turn_nano`)."""
    usage = turn.get("usage") if isinstance(turn, dict) and isinstance(turn.get("usage"), dict) else {}
    meta = usage.get("_meta") if isinstance(usage.get("_meta"), dict) else {}
    used = meta.get("copilotUsage") if isinstance(meta.get("copilotUsage"), dict) else {}
    return copilot_events.number(used.get("totalNanoAiu"))


def credits_of(nano: Any) -> Optional[float]:
    """Nano units as Credits, three decimals; None for anything that is not a number."""
    if isinstance(nano, bool) or not isinstance(nano, (int, float)):
        return None
    return round(float(nano) / NANO, 3)


def kind_of(item: Any) -> str:
    kind = item.get("kind") if isinstance(item, dict) else None
    return kind if isinstance(kind, str) and kind else UNKNOWN_KIND


def of_turn(item: Dict[str, Any], nano: Any) -> Dict[str, Any]:
    """The account of one exchange of the super chat."""
    return {"layer": "super", "what": kind_of(item), "credits": credits_of(nano)}


def of_ask(entry: Dict[str, Any]) -> Dict[str, Any]:
    """The account of one question to a task's chat."""
    found = entry.get("credits") if isinstance(entry, dict) else None
    return {"layer": "asked", "task": str(entry.get("task") or "") if isinstance(entry, dict) else "", "credits": round(float(found), 3) if isinstance(found, (int, float)) and not isinstance(found, bool) else None}


def number(value: Any) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def spent_nano(rec: Dict[str, Any]) -> float:
    """What `Brain.spent` takes before it divides by NANO: the turns, or the events file, whichever is more."""
    turns = rec.get("turn_nano") if isinstance(rec.get("turn_nano"), dict) else {}
    cost = rec.get("cost") if isinstance(rec.get("cost"), dict) else {}
    return max(sum(number(value) for value in turns.values()), number(rec.get("prior_nano")) + number(cost.get("nano")))


def totals(rec: Dict[str, Any], notes_today: int = 0) -> Dict[str, Any]:
    """The accounts of the day of `rec`. `notes_today`: the notes code wrote that day (the chat does not know them: `Brain.talk` passes 0)."""
    turns = rec.get("turn_nano") if isinstance(rec.get("turn_nano"), dict) else {}
    by: Dict[str, Dict[str, float]] = {}
    ended = 0
    for item in rec.get("exchanges") or []:
        if not isinstance(item, dict) or not item.get("turn") or not item.get("end") or item.get("end") == "lost":
            continue
        ended += 1
        slot = by.setdefault(kind_of(item), {"n": 0, "nano": 0.0})
        slot["n"] += 1
        slot["nano"] += number(turns.get(item["turn"]))
    total = sum(number(value) for value in turns.values())
    credits = round(total / NANO, 3)
    spent = round(spent_nano(rec) / NANO, 3)
    asks = [item for item in rec.get("asks") or [] if isinstance(item, dict) and item.get("end") and item.get("end") != "lost"]
    known = [of_ask(item)["credits"] for item in asks]
    known = [value for value in known if value is not None]
    return {"code": {"n": max(0, int(notes_today))},
            "super": {"n": ended, "credits": credits, "other": max(0.0, round(spent - credits, 3)), "by": {kind: {"n": slot["n"], "credits": round(slot["nano"] / NANO, 3)} for kind, slot in by.items()}},
            "asked": {"n": len(asks), "credits": round(sum(known), 3) if known else (None if asks else 0.0)}}


def notes_in(root: Path, day: str) -> int:
    """The notes code wrote on a day, counted in the journal of that day (a day that ended: the board has no memory of its notes any more). 0 when the journal cannot be read. Never raises."""
    try:
        return sum(1 for line in superjournal.read(root, day)["lines"] if line.get("kind") == "note")
    except Exception:  # noqa: BLE001 - a helper
        return 0


def with_notes(accounts: Dict[str, Any], notes_today: int) -> Dict[str, Any]:
    """The same accounts with `code.n` set (a copy: the caller's value is not touched)."""
    return dict(accounts, code=dict(accounts.get("code") if isinstance(accounts.get("code"), dict) else {}, n=max(0, int(notes_today))))
