"""1.9.6 (D15): the model a message asked for against the model that ran it. One function for every chat (it was the Start order's alone, `autorun_start`, warning `model-not-switched`).

  same_model   `same_model(wanted, seen)`: the host names a model by its id; a version tag may follow it (`claude-haiku-5.5-20261101`).
  usage_model  `usage_model(turn)`: `usage.model` of a turn, "" when it has none yet.
  differs      `differs(wanted, seen)`: True only when both are known and the two models are not the same. Copilot Fusion (`auto`) is a router: it is never "wrong", and the page shows "Fusion -> Y" as before.
  asked        `asked(state)`: `{wanted, ran}` of the newest turn of the chat whose message named a model and whose usage says which model ran it, when the two differ; else None. A message that names no
               model (a plain send, `/compact`) asks for nothing; a turn that has no usage yet is not checked yet.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from core import ahp


def usage_model(turn: Optional[Dict[str, Any]]) -> str:
    usage = (turn or {}).get("usage")
    return str(usage.get("model") or "") if isinstance(usage, dict) else ""


def same_model(wanted: str, seen: str) -> bool:
    """The host names a model by its id; a version tag may follow it (`claude-haiku-5.5-20261101`)."""
    one, two = wanted.lower().strip(), seen.lower().strip()
    return bool(one) and bool(two) and (one == two or two.startswith(one) or one.startswith(two))


def differs(wanted: str, seen: str) -> bool:
    return bool(wanted) and bool(seen) and wanted != ahp.FUSION_ID and not same_model(wanted, seen)  # no model asked (the routing picks): nothing to compare


def asked(state: Optional[Dict[str, Any]]) -> Optional[Dict[str, str]]:
    state = state if isinstance(state, dict) else {}
    turns: List[Any] = [turn for turn in state.get("turns") or [] if isinstance(turn, dict)]
    if isinstance(state.get("activeTurn"), dict):
        turns.append(state["activeTurn"])
    for turn in reversed(turns):
        message = turn.get("message") if isinstance(turn.get("message"), dict) else {}
        chosen = message.get("model") if isinstance(message.get("model"), dict) else {}
        wanted, seen = str(chosen.get("id") or ""), usage_model(turn)
        if wanted and seen:
            return {"wanted": wanted, "ran": seen} if differs(wanted, seen) else None
    return None
