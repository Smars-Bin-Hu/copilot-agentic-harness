"""Undo and redo of what the super agent pressed (1.9, design section 15). Pure functions over the journal lines of one day: no file is read, no thread started, nothing pressed.

  trace(lines, cid)         what became of one press, as the journal tells it: `{cid, act, task, state, cur, due, calls, text, was}` or None when the journal has no `did` line of it.
                            `state`: `held` (waits for its due time), `start` (pressing now), `done`, `failed`, `undone` (taken back: a held one was never pressed; a done one was reversed), `expired` (the board restarted while it was held).
                            A line of the chain: the press itself (`cid`), the redo of it (`redo_of`), the reverse of it (`undo_of`). `cur`: the `cid` that is held now (the redo's, else the press's).
  can_of(info)              `{"can": "cancel" | "undo" | "redo" | "form" | "none", "due": <UTC or "">, "via": <the reverse action or "">}`; computed from the journal each time, never stored.
  reverse(info)             `(name, path, body)` of the call that takes a done press back, or None.
  annotate(results, lines)  the results of a turn with `undo` and the state the journal says now (a held press shows `held`, then how it ended).
  pack(calls, text) / unpack(line)  the calls of a press as a journal line keeps them (JSON text; the text of a send is left out, the line's `text` holds it).

Held: `send`, `steer`, a `reopen` that carries text, and `archive` (HOLD_ACTS). Reversible: pause, resume, close, accept, rename, review set, task link, follow (REVERSE; a `follow` is taken back by removing its loop). `autorun off` is taken back with the page's Start form (`form`).
Everything else (stop, retry, compact, dismiss action, save report) cannot be taken back. An `archive` has no restore: its undo is the cancel while it is held.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, List, Optional, Tuple

HOLD_ACTS = ("send", "steer", "reopen", "archive")  # not pressed at once: the board waits HOLD seconds, so that the person can take them back
REVERSE = ("pause", "resume", "close", "accept", "rename", "review set", "task link", "follow")
LOOP_PATH, LOOP_OFF = "super:loop", "super:loop/off"  # the calls of a `follow`: not board calls, `superrun` runs them against the follow-up book (`superloops`)
REDO_ACTS = HOLD_ACTS + REVERSE  # the acts whose calls the journal keeps, so that a redo can press them again
FORM = ("autorun off",)  # taken back by the page: the Start form, with the typed code
ENDS = ("done", "failed", "not-applied", "undone", "expired")
CALLS_BYTES = 1500  # the calls of a press must fit a journal line (2 KB with the other fields); a longer one is not kept and cannot be redone


def norm(calls: Any) -> List[Dict[str, Any]]:
    """The calls of a press as `unpack` gives them back: `[{path, body, wait?}]`, the damaged ones left out."""
    out: List[Dict[str, Any]] = []
    for call in calls if isinstance(calls, list) else []:
        if not isinstance(call, dict) or not isinstance(call.get("path"), str) or not isinstance(call.get("body"), dict):
            continue
        item: Dict[str, Any] = {"path": call["path"], "body": dict(call["body"])}
        if call.get("wait"):
            item["wait"] = call["wait"]
        out.append(item)
    return out


def digest(value: Any) -> str:
    """16 hex characters of the SHA-256 of a value as canonical JSON: a line that was redacted or cut when it was written does not give the same digest, so a repeat built from it is refused."""
    try:
        data = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    except (TypeError, ValueError, RecursionError):
        return ""
    return hashlib.sha256(data.encode("utf-8")).hexdigest()[:16]


def calls_digest(calls: Any, text: Any = None) -> str:
    """The digest the line of a press carries (`sha`) for its whole calls, text put back in, and the text of the press."""
    return digest({"calls": norm(calls), "text": text if isinstance(text, str) else None})


def pack(calls: Any, text: Any = None) -> str:
    """The calls of one press as JSON text for a journal line: `[{path, body, t?, wait?}]`. A body whose `text` is the press's `text` leaves it out (`t: 1`); the line's own `text` holds it. "" when it is too long to keep whole."""
    out: List[Dict[str, Any]] = []
    for call in calls if isinstance(calls, list) else []:
        if not isinstance(call, dict) or not isinstance(call.get("path"), str) or not isinstance(call.get("body"), dict):
            continue
        body = dict(call["body"])
        item: Dict[str, Any] = {"path": call["path"]}
        if isinstance(text, str) and body.get("text") == text:
            del body["text"]
            item["t"] = 1
        item["body"] = body
        if call.get("wait"):
            item["wait"] = call["wait"]
        out.append(item)
    try:
        packed = json.dumps(out, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        return ""
    return packed if out and len(packed.encode("utf-8")) <= CALLS_BYTES else ""


def unpack(line: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
    """The calls a journal line keeps, as `pack` made them (the text put back), or None when the line has none or they are damaged."""
    raw = line.get("calls")
    if not isinstance(raw, str) or not raw:
        return None
    try:
        found = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if not isinstance(found, list) or not found:
        return None
    out: List[Dict[str, Any]] = []
    for item in found:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str) or not isinstance(item.get("body"), dict):
            return None
        body = dict(item["body"])
        if item.get("t"):
            if not isinstance(line.get("text"), str):
                return None
            body["text"] = line["text"]
        call: Dict[str, Any] = {"path": item["path"], "body": body}
        if item.get("wait"):
            call["wait"] = item["wait"]
        out.append(call)
    return out


def trace(lines: List[Dict[str, Any]], root: Any) -> Optional[Dict[str, Any]]:
    """What became of the press `root`, from the `did` lines of its day, in the order they were written (see the head)."""
    if not isinstance(root, str) or not root:
        return None
    info: Dict[str, Any] = {"cid": root, "act": "", "task": "", "state": "", "cur": root, "due": "", "calls": None, "text": None, "was": None, "has_was": False, "why": "", "end": "", "calls_whole": True, "was_whole": True, "changed": None, "reopen": "", "derived": False}
    pending: set = set()  # an undo or a redo of this press whose `start` line has no end yet: it is being pressed now
    seen = False
    for line in lines:
        if not isinstance(line, dict) or line.get("kind") != "did":
            continue
        cid, state = line.get("cid"), str(line.get("state") or "")
        role = "own" if cid == root else "redo" if line.get("redo_of") == root else "undo" if line.get("undo_of") == root else ""
        if not role:
            continue
        if role == "own":
            seen = True
            info["act"] = info["act"] or str(line.get("act") or "")
            info["task"] = info["task"] or str(line.get("task") or "")
            if isinstance(line.get("text"), str):
                info["text"] = line["text"]
            if line.get("undo_of") or line.get("redo_of"):
                info["derived"] = True  # the reverse or the repeat of another press: not a press to take back
            found = unpack(line)
            if found is not None and info["calls"] is None:
                info["calls"] = found
                if line.get("sha") != calls_digest(found, line.get("text")):
                    info["calls_whole"] = False  # redacted or cut when it was written
            if "was" in line and isinstance(line["was"], (str, int)) and not isinstance(line["was"], bool):
                if isinstance(line["was"], str) and line.get("wsha") != digest(line["was"]):
                    info["was_whole"] = False
                info["was"], info["has_was"] = line["was"], True
            if isinstance(line.get("reopen"), str):
                info["reopen"] = line["reopen"]
            if isinstance(line.get("changed"), bool):
                info["changed"] = line["changed"]
        if role in ("undo", "redo") and state != "held":
            if state == "start":
                pending.add(str(cid))
            else:
                pending.discard(str(cid))
        if role == "undo":
            if state == "done":
                info["state"] = "undone"
            continue
        if state == "held":
            info.update(state="held", due=str(line.get("due") or ""), cur=str(cid))
        elif state == "start":
            info.update(state="start", cur=str(cid))
        elif state == "done":
            info.update(state="done", due="", cur=str(cid) if role == "redo" else info["cur"])
        elif state in ("failed", "not-applied"):
            info.update(state="undone" if role == "redo" else "failed", due="", why=str(line.get("why") or ""), end=state)
        elif state == "undone":
            info.update(state="undone", due="")
        elif state == "expired":
            info.update(state="undone" if role == "redo" else "expired", due="", why=str(line.get("why") or ""))
    if seen and pending and info["state"] in ("done", "undone"):
        info["state"] = "start"  # a reverse or a repeat is being pressed: a second one waits for its end
    return info if seen else None


def reverse(info: Dict[str, Any]) -> Optional[Tuple[str, str, Dict[str, Any]]]:
    """The call that takes a done press back: `(name, path, body)`. None when the act has no reverse, or what it needs (the old title, the old number, the calls) was not kept."""
    act, task = info.get("act"), str(info.get("task") or "")
    if not task:
        return None
    if act in ("pause", "resume"):
        name = "resume" if act == "pause" else "pause"
        return name, "/api/act", {"action": name, "task": task, "step": "act"}
    if act in ("close", "accept"):
        if info.get("reopen") != "same":
            return None  # a reopen of a promoted task starts a new round and moves DEV/ aside: not for a button of the super agent
        return "reopen", "/api/act", {"action": "reopen", "task": task, "step": "act"}
    if act == "rename":
        return ("rename", "/api/title", {"task": task, "title": info["was"]}) if info.get("has_was") and isinstance(info.get("was"), str) and info.get("was_whole", True) else None
    if act == "review set":
        was = info.get("was")
        return ("review set", "/api/act", {"action": "review set", "task": task, "n": was, "step": "act"}) if info.get("has_was") and isinstance(was, int) and not isinstance(was, bool) else None
    if act == "follow":
        return "follow off", LOOP_OFF, {"task": task, "cid": str(info.get("cid") or "")}
    if act == "task link":
        if info.get("changed") is not True or not info.get("calls_whole", True):
            return None  # the press added nothing (already linked), or the item is not kept whole: taking the link off would undo someone else's
        calls = info.get("calls") or []
        body = calls[0]["body"] if calls and isinstance(calls[0].get("body"), dict) else {}
        if not isinstance(body.get("env"), str) or not body["env"]:
            return None
        return "task link off", "/api/act", {"action": "task link", "task": task, "env": body["env"], "runner": "off", "step": "act"}
    return None


def can_of(info: Optional[Dict[str, Any]]) -> Dict[str, str]:
    none = {"can": "none", "due": "", "via": ""}
    if not info:
        return none
    state, act = info["state"], info["act"]
    if state == "held":
        return {"can": "cancel", "due": info["due"], "via": ""}
    if state == "undone":
        return {"can": "redo", "due": "", "via": act} if info.get("calls") and info.get("calls_whole", True) else none
    if state == "done":
        if act in FORM:
            return {"can": "form", "due": "", "via": "autorun on"}
        found = reverse(info)
        if found:
            return {"can": "undo", "due": "", "via": found[0]}
        return dict(none, why="reopen") if act in ("close", "accept") and info.get("reopen") != "same" else none
    return none


def annotate(results: List[Dict[str, Any]], lines: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Copies of the results of a turn, each with `undo`, and, for a press the journal tells more of, `status` (and `said`): a held press is `held` until it is pressed, then how it ended; a taken back one is `undone`."""
    out: List[Dict[str, Any]] = []
    archived = {str(line.get("task") or "") for line in lines if line.get("kind") == "did" and line.get("act") == "archive" and line.get("state") == "done"}
    for item in results:
        one = dict(item)
        info = trace(lines, item.get("cid")) if item.get("status") else None
        one["undo"] = can_of(info)
        if one["undo"]["can"] == "undo" and info and info.get("act") in ("close", "accept") and str(info.get("task") or "") in archived:
            one["undo"] = {"can": "none", "due": "", "via": ""}  # archived since: there is nothing on the board to reopen
        if info is not None and info["state"]:
            state = info["state"]
            one["status"] = {"held": "held", "start": "held", "undone": "undone", "expired": "expired", "failed": info["end"] or "failed"}.get(state, state)
            if state in ("failed", "expired") and info["why"]:
                one["said"] = info["why"][:300]
        out.append(one)
    return out
