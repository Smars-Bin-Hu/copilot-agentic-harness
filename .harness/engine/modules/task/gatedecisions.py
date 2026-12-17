"""Gate decisions of the Agent actions tab: every call the gate did not let through by itself.

A call is here when a rule refused it, when it went on a card for the person, or when a model (the checker) judged it, whatever the model said. A plain read on the gate's own list is not here.
It is made from rows `tasktrace` already has (the hook log, Copilot's record, the person's decisions of the task): nothing new is stored.
The counts are taken before any row is cut, so they are the numbers of the whole task. `stats.blocked` and `stats.checked` are the Refused and Model asked counts of this list.
"""

from __future__ import annotations

from typing import Any, Dict, List

from core import copilot_events

KEPT = 400  # the newest rows sent; `cut` says how many older ones are left out
CARD = ("held", "ask")


CUTS = ("Command:", "Tell the user", "Do not retry", "Do not run", "Do not look", "The draft is in", "Then run", "Run `harness", "Say so", "If it ends")  # where what the gate said to the AGENT starts


def brief(text: Any) -> str:
    """What was refused or held and why: the start of the gate's text, before the command and the orders to the agent. The whole text is in `full`."""
    text = " ".join(str(text or "").split())
    cut = min([text.find(mark) for mark in CUTS if text.find(mark) > 0] or [len(text)])
    return text[:cut].strip() or text[:200]


def _one(text: Any) -> str:
    return " ".join(str(text or "").split())


def _asked(row: Dict[str, Any]) -> bool:
    return row.get("kind") == "gate" and row.get("decision") in CARD


def _judged(row: Dict[str, Any]) -> bool:
    return row.get("kind") in ("gate", "tool") and isinstance(row.get("checker"), dict)


def listed(row: Dict[str, Any]) -> bool:
    return row.get("kind") == "gate" or _judged(row)


def _decision_of(row: Dict[str, Any], people: List[Dict[str, Any]], taken: set) -> Dict[str, Any]:
    """The person's answer to a call that waited: the first one after it that names the same command, else (the draft kept no command) the same system, or none. `{}` when there is none yet."""
    moment = copilot_events.seconds
    since = moment(row.get("at")) or 0.0
    said, system = _one(row.get("whole") or row.get("command")), str(row.get("system") or "")
    for same in (True, False):
        for index, one in enumerate(people):
            if index in taken or (moment(one.get("at")) or 0.0) < since:
                continue
            if (same and said and _one(one.get("command")) == said) or (not same and not one.get("command") and system and one.get("system", system) == system):  # a refusal of the person names no system: a terminal or git card has no draft, so it is read by order
                taken.add(index)
                return one
    return {}


def _end(row: Dict[str, Any], people: List[Dict[str, Any]], taken: set) -> Dict[str, Any]:
    """What became of the call: refused, waits, approved (with how it went on), declined (with the person's words), passed (and ran), failed, running, stopped."""
    if row["kind"] == "tool":
        if row.get("ok") is False:
            return {"state": "failed", "seconds": row.get("seconds"), "error": row.get("error") or ""}
        if row.get("ok") is None:
            return {"state": "stopped" if row.get("stopped") else "running"}
        return {"state": "passed", "seconds": row.get("seconds")}
    if not _asked(row):
        return {"state": "refused"}
    one = _decision_of(row, people, taken)
    if one.get("what") == "approved":
        return {"state": "approved", "at": one.get("at"), "outcome": one.get("outcome") or "", "ran_at": one.get("ran_at") or ""}
    if one.get("what") == "dismissed":
        return {"state": "declined", "at": one.get("at"), "note": one.get("note") or one.get("text") or ""}
    return {"state": "waits"}


def of(nodes: List[Dict[str, Any]]) -> Dict[str, Any]:
    """`{rows (newest first), counts {all, refused, card, model}, cut, checked_ms}` from the prompts' nodes, oldest first, as `tasktrace.nodes_of` made them (before their rows are cut)."""
    people = [dict(row, n=node["n"]) for node in nodes for row in node["rows"] if row.get("kind") == "decision" and row.get("what") in ("approved", "dismissed")]
    taken: set = set()
    found: List[Dict[str, Any]] = []
    for node in nodes:
        for row in node["rows"]:
            if not listed(row):
                continue
            said = row.get("checker") if isinstance(row.get("checker"), dict) else {}
            found.append({
                "at": row["at"], "n": node["n"], "tool": row.get("tool") or "", "by": "model" if said else "rule", "rule": row.get("rule") or "", "kind": said.get("kind") or "", "outcome": said.get("outcome") or "",
                "model": said.get("model") or "", "ms": said.get("ms") or 0, "files": said.get("files") or [], "systems": said.get("systems") or [],
                "reason": brief(said.get("reason") or row.get("reason")), "full": str(row.get("reason") or ""), "command": row.get("whole") or row.get("command") or "", "source": row.get("source") or "",
                "refused": row.get("kind") == "gate" and row.get("decision") == "deny", "card": _asked(row), "end": _end(row, people, taken),
            })
    counts = {"all": len(found), "refused": sum(1 for item in found if item["refused"]), "card": sum(1 for item in found if item["card"]), "model": sum(1 for item in found if item["by"] == "model")}
    model_ms = sum(float(item["ms"] or 0) for item in found if item["by"] == "model")
    found.reverse()
    return {"rows": found[:KEPT], "counts": counts, "cut": max(0, len(found) - KEPT), "checked_ms": model_ms}
