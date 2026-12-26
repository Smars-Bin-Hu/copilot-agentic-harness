"""The rounds of a task's chat (1.6.55): each prompt of the person, with all the text the agent wrote for it, for the Live tab.

The record is Copilot's own `events.jsonl` (`core/copilot_events.py`). It has every model call's text, also what the chat window folds away, and it can be read with VS Code closed.
Kept: the prompt, the agent's text, the names of the tools, when the round's last step ended and the credits it cost (`copilot_events` CREDITS, the same rule as the
task report: each model call's credits, a subagent's too, go to the round they ran in). Left out: thinking, tool results, hooks and
the other usage numbers (they are in VS Code).
1.9.3: a subagent's (worker, reviewer, mapper) own events carry the envelope field `agentId`. They are not a round of the task and not text of the main round: they make an entry of `subs` of the main
round that called them (the round holding the `task` call that `subagent.started` names, else the round running then): its agent id, the call id, the name, model and effort, the time, the credits of its own model
calls, the number of calls, the words of its prompt and its last text. Its thoughts, calls and results are the stream's (`with_subs`).

When a task closes the rounds are saved in `.task/transcript.jsonl`, because Copilot's file is not ours to rely on. A closed task reads that file. `taskarchive.prune_transcripts` deletes
it `transcript.keep_days` after the archive; the task's audit files stay. Copilot's own files are never touched.
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core import copilot_events, tasks
from core.messages import text as say

from . import chatlive, chatstream, mdtree, promptsource, streamindex

FILE_NAME = "transcript.jsonl"
MAX_ROUNDS = 1000  # the newest
MAX_CHARS = 200000  # characters of one round's text; the rest is in VS Code
HEAD_CHARS = 160  # characters of a prompt in the list
_cache: Dict[str, Tuple[Tuple[int, int], List[Dict[str, Any]]]] = {}
_lock = threading.Lock()


def transcript(root: Path, task: str) -> Path:
    return tasks.state_file(root, task).parent / FILE_NAME


SUB_SAID = 2000  # characters of a subagent's last text kept in its entry (the whole chat of it is the stream's)


def _sub_event(rounds: List[Dict[str, Any]], subs: Dict[str, Dict[str, Any]], call_round: Dict[str, Dict[str, Any]], agent: str, kind: str, data: Dict[str, Any], at: str) -> bool:
    """Take one event of a subagent (envelope `agentId`) into its entry of `subs` of the round that called it. True: taken (the caller goes on to the next line). False: not ours to take, the caller
    reads it as before: only a subagent's message with no main round before it (Copilot's record that starts inside a subagent): it stays a round, no message of a person is dropped."""
    call = str(data.get("toolCallId") or "") if kind.startswith("subagent.") else ""
    one = subs.get(agent)
    if one is not None and one.get("checker"):
        return True
    if one is not None and copilot_events.is_checker(kind, data):  # the harness's own checker: no subagent call of the round (its Credits stay in the round's)
        for item in rounds:
            if any(each is one for each in item.get("subs") or []):
                item["subs"] = [each for each in item["subs"] if each is not one]
        one["checker"] = True
        return True
    if one is None:
        if not rounds:
            return False
        home = call_round.get(call) or rounds[-1]
        one = subs[agent] = {"id": agent, "call": call, "name": "", "model": "", "effort": "", "at": at, "end": at, "prompt": "", "said": "", "calls": 0, "aiu": None, "ms": None}
        home.setdefault("subs", []).append(one)
    elif call and not one["call"]:
        one["call"] = call
    if at:
        one["end"] = at
    if kind == "subagent.started":
        one["name"] = str(data.get("agentDisplayName") or data.get("agentName") or one["name"])[:80]
        one["model"] = str(data.get("model") or one["model"])[:80]
    elif kind == "subagent.configured":
        one["model"] = str(data.get("model") or one["model"])[:80]
        one["effort"] = str(data.get("reasoningEffort") or one["effort"])[:20]
    elif kind == "subagent.completed":
        count = copilot_events.whole_number(data.get("totalToolCalls"))
        one["calls"] = count if count is not None else one["calls"]
        one["ms"] = copilot_events.number(data.get("durationMs"))
        one["model"] = str(data.get("model") or one["model"])[:80]
    elif kind == "user.message":
        one["prompt"] = str(data.get("content") or "")[:MAX_CHARS]
        one["at"] = at or one["at"]  # the time of its own prompt: the stream's turn of it is found by that time
    elif kind == "tool.execution_start":
        one["calls"] += 1
    elif kind == "assistant.message":
        text = str(data.get("content") or "").strip()
        if text:
            one["said"] = text[:SUB_SAID]
    return True


def read_events(path: Path) -> List[Dict[str, Any]]:
    """The rounds of one events file, oldest first. A line it cannot read is skipped: the file is not ours."""
    rounds: List[Dict[str, Any]] = []
    credits = copilot_events.Credits()
    subs: Dict[str, Dict[str, Any]] = {}  # agent id -> the subagent, in the round that called it
    call_round: Dict[str, Dict[str, Any]] = {}  # tool call id of a main `task` call -> the round it ran in
    in_turn = False  # the main agent is in a turn: a compaction then is Copilot's own, not a /compact of the person
    with open(path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            kind = event.get("type") if isinstance(event, dict) else None
            found = event.get("data") if isinstance(event, dict) else None
            if not isinstance(found, dict) or not isinstance(kind, str):
                continue
            added = credits.row(kind, found)  # the credits of a model call (a subagent's too) or a checkpoint's rest: the round running then (copilot_events CREDITS)
            if added is not None:
                if rounds:
                    rounds[-1]["aiu"] = (rounds[-1]["aiu"] or 0.0) + added[0]
                    own = subs.get(str(event.get("agentId") or ""))
                    if own is not None and added[1] == "call":  # and the subagent's own share of it
                        own["aiu"] = (own["aiu"] or 0.0) + added[0]
                continue
            agent = event.get("agentId")
            if agent:  # 1.9.3: a subagent's event: never a round, never the main round's text
                if _sub_event(rounds, subs, call_round, str(agent), kind, found, str(event.get("timestamp") or "")):
                    continue
            if not event.get("agentId") and kind in ("user.message", "assistant.turn_start", "assistant.turn_end"):
                in_turn = kind != "assistant.turn_end"  # from the message to the end of the turn (copilot_events.asked_compact)
            if not event.get("agentId") and kind == "session.compaction_start" and copilot_events.asked_compact(found, in_turn):
                at = str(event.get("timestamp") or "")  # a round of its own (1.6.113): Copilot writes no message for /compact, so Live did not show it
                rounds.append({"at": at, "prompt": copilot_events.COMPACT_TEXT, "texts": [], "tools": [], "cut": False, "end": at, "aiu": None, "compact": {"removed": None}})
                continue
            if rounds and kind == "session.compaction_complete" and rounds[-1].get("compact") and not event.get("agentId"):
                rounds[-1]["end"] = str(event.get("timestamp") or rounds[-1]["end"])
                rounds[-1]["compact"] = {"removed": copilot_events.whole_number(found.get("messagesRemoved"))}
                continue
            if rounds and kind.startswith(("assistant.", "tool.")) and not event.get("agentId") and event.get("timestamp"):
                rounds[-1]["end"] = str(event["timestamp"])
            if kind not in ("user.message", "assistant.message", "tool.execution_start"):
                continue
            if kind == "tool.execution_start" and rounds and not agent and found.get("toolName") == "task" and found.get("toolCallId"):
                call_round[str(found["toolCallId"])] = rounds[-1]
            if kind == "user.message":
                at = str(event.get("timestamp") or "")
                rounds.append({"at": at, "prompt": str(found.get("content") or ""), "texts": [], "tools": [], "cut": False, "end": at, "aiu": None})
            elif rounds and not agent and not found.get("parentToolCallId"):  # a subagent's own work is not this conversation
                last = rounds[-1]
                if kind == "tool.execution_start":
                    last["tools"].append(str(found.get("toolName") or "?")[:80])
                    continue
                text = str(found.get("content") or "").strip()
                room = MAX_CHARS - sum(len(item) for item in last["texts"])
                if text and room > 0:
                    last["texts"].append(text[:room])
                last["cut"] = last["cut"] or len(text) > room
    return rounds


def of_session(session_id: str) -> List[Dict[str, Any]]:
    path = copilot_events.events_path(session_id)
    if path is None:
        return []
    try:
        info = path.stat()
        mark = (info.st_size, info.st_mtime_ns)
        with _lock:
            kept = _cache.get(str(path))
        if kept and kept[0] == mark:
            return kept[1]
        rounds = read_events(path)
    except OSError:
        return []
    with _lock:
        _cache[str(path)] = (mark, rounds)
    return rounds


def _stamp(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (int(round(seconds * 1000)) % 1000)


def _item_of(turn: Dict[str, Any]) -> Dict[str, Any]:
    """One turn of the stream as a round (the shape `of_session` gives)."""
    at = str(turn.get("at") or "")
    end = at
    began, length = copilot_events.seconds(at), turn.get("duration")
    if turn.get("state") and began is not None and isinstance(length, (int, float)) and not isinstance(length, bool) and length >= 0:
        end = _stamp(began + length / 1000.0)
    item: Dict[str, Any] = {"at": at, "prompt": str(turn.get("text") or ""), "texts": [], "tools": [], "cut": False, "end": end, "aiu": None}
    for part in turn.get("parts") or []:
        if not isinstance(part, dict):
            continue
        if part.get("kind") == "toolCall":
            call = part.get("toolCall")
            item["tools"].append(str((call.get("toolName") if isinstance(call, dict) else None) or "?")[:80])
        elif part.get("kind") == "markdown":
            text = str(part.get("content") or "").strip()
            room = MAX_CHARS - sum(len(each) for each in item["texts"])
            if text and room > 0:
                item["texts"].append(text[:room])
            item["cut"] = item["cut"] or len(text) > room
    return item


def of_stream(root: Path, task: str) -> List[Dict[str, Any]]:
    """The rounds of the task from the board's own stream (`chatstream`), in the shape `of_session` gives: one per turn of the main chat (a subagent's turn is not a round). The prompt is the turn's
    text, the texts are its non-empty markdown parts, the tools are the names of its tool calls in order. `end` is the start plus the duration for a turn that ended, else the start (as for a round
    that still runs). `aiu` is None: the stream does not know the credits. Never raises: a stream that cannot be read is no rounds. Not cached: the reader is bounded, and a stream that grows is read again."""
    try:
        turns = chatstream.read(root, task)["turns"]
    except Exception:  # noqa: BLE001 - the file is untrusted, and the list must not fail for it
        return []
    return [_item_of(turn) for turn in turns if isinstance(turn, dict) and not turn.get("sub")][-MAX_ROUNDS:]


def _summary(turn: Dict[str, Any]) -> Dict[str, Any]:
    """What the round list needs of a turn of the stream: the position index (`streamindex`) keeps it, so the list is made without the turn's lines."""
    item = _item_of(turn)
    return {"head": head_of(item["prompt"]), "tools": len(item["tools"]), "replies": len(item["texts"]), "end": item["end"]}


def _label() -> str:
    return "rounds1:%d:%d" % (HEAD_CHARS, MAX_CHARS)  # the summary depends on these two numbers


def _indexed(root: Path, task: str) -> Optional[Tuple[streamindex.Index, List[Dict[str, Any]]]]:
    """The position index of the stream and its entries that are rounds (the main chat's turns, the newest `MAX_ROUNDS`), or None: read the file as before."""
    index = streamindex.load(root, task, _label(), _summary)
    if index is None:
        return None
    return index, [entry for entry in index.entries if not entry["sub"]][-MAX_ROUNDS:]


def live(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The rounds of the task from Copilot's record: its sessions, from the round that opened the task. A session can hold other work before it and after it."""
    ids = list(dict.fromkeys([str(item.get("session_id") or "") for item in data.get("sessions") or [] if isinstance(item, dict)] + [str(data.get("session_id") or "")]))
    found = sorted((item for ident in ids if ident for item in of_session(ident)), key=lambda item: copilot_events.seconds(item["at"]) or 0.0)
    start = copilot_events.seconds(data.get("created_at")) or 0.0
    stamps = [copilot_events.seconds(item["at"]) or 0.0 for item in found]
    first = next((at for at, stamp in reversed(list(enumerate(stamps))) if stamp <= start), 0)
    closes = [copilot_events.seconds(event.get("at")) for event in data.get("events") or [] if isinstance(event, dict) and event.get("what") == "close"]
    end = (closes[-1] or 0.0) if closes and data.get("status") == "closed" else 0.0
    return [item for item, stamp in list(zip(found, stamps))[first:] if not end or stamp <= end][-MAX_ROUNDS:]


def saved(root: Path, task: str) -> Optional[List[Dict[str, Any]]]:
    try:
        with open(transcript(root, task), encoding="utf-8") as handle:
            return [json.loads(line) for line in handle if line.strip()]
    except (OSError, ValueError):
        return None


def _recorded(root: Path, task: str) -> List[Dict[str, Any]]:
    """The rounds the task closed with, else Copilot's record: what comes before the board's own stream."""
    data = tasks.read(root, task) or {}
    kept = saved(root, task) if data.get("status") == "closed" else None
    return kept or live(data)


def rounds_of(root: Path, task: str) -> List[Dict[str, Any]]:
    return _recorded(root, task) or of_stream(root, task)  # Copilot's record first; the board's own stream when it gives no round (no merging)


def took(item: Dict[str, Any]) -> Optional[float]:
    """The seconds from the prompt to the round's last step; None for a transcript saved before 1.6.98."""
    start, end = copilot_events.seconds(item.get("at")), copilot_events.seconds(item.get("end"))
    return round(max(0.0, end - start)) if start is not None and end is not None else None


def head_of(prompt: str) -> str:
    """The prompt on one line, cut at `HEAD_CHARS` with an ellipsis: the rewind dialog and a narrow window show it whole, and a cut must look cut."""
    text = " ".join(prompt.split())
    return text if len(text) <= HEAD_CHARS else text[:HEAD_CHARS - 1].rstrip() + "…"


def listing(root: Path, task: str) -> List[Dict[str, Any]]:
    """For the list: one short line each, oldest first. `n` is the place of the round: the page asks for the whole round by it. `seconds` and `aiu` (credits) are None when not known.
    A round of the board's own stream is listed from its position index (`streamindex`), without reading the stream's lines; when the index cannot be used, from the file as before."""
    return _faces(root, task, _listing(root, task))


def _faces(root: Path, task: str, rows: List[Dict[str, Any]], key: str = "head") -> List[Dict[str, Any]]:
    """Who said each round (`source`: `promptsource.origin_of`, the record of what the board sent first, then the text; a head cut at `HEAD_CHARS` ends with an ellipsis). 1.9.9: a New task first
    message shows the person's words only, a first message its words without the `/skill ` call (`shown`)."""
    sent = promptsource.sends(root, task)
    data = tasks.read(root, task) or {}
    head = None
    for row in rows:
        text = str(row.get(key) or "")
        row["source"] = promptsource.source_of(text, key == "head" and text.endswith("\u2026"), copilot_events.seconds(row.get("at")), sent)
        words = promptsource.shown(row.get(key))
        if words:
            row["shown"] = head_of(words) if key == "head" else words
        if data.get("unattended") and promptsource.from_event(text, key == "head"):  # the round of the event's first message
            row["event"] = say("events.run.by")
            if head is None:
                from . import eventpage  # it needs the inbox, which needs this module's neighbours

                head = eventpage.head(root, data)
            if head:
                row["shown" if key == "head" else "lead"] = head
        if key == "prompt" and row["source"] in (promptsource.AGENT, promptsource.SUPER):
            row["blocks"] = mdtree.blocks_of(row.get("shown") or text, True)  # an agent wrote it (what a person typed stays as typed)
    return rows


def _listing(root: Path, task: str) -> List[Dict[str, Any]]:
    found = _recorded(root, task)
    if not found:
        try:
            held = _indexed(root, task)
            if held is not None:
                return [{"n": number, "at": entry["at"], "head": entry["s"]["head"], "tools": entry["s"]["tools"], "replies": entry["s"]["replies"],
                         "seconds": took({"at": entry["at"], "end": entry["s"]["end"]}), "aiu": None, "compact": False} for number, entry in enumerate(held[1])]
        except Exception:  # noqa: BLE001 - a cache: the file is read as before
            pass
        found = of_stream(root, task)
    return [dict({"n": number, "at": item["at"], "head": head_of(item["prompt"]), "tools": len(item["tools"]), "replies": len(item["texts"]),
                  "seconds": took(item), "aiu": round(item["aiu"], 1) if isinstance(item.get("aiu"), (int, float)) else None, "compact": bool(item.get("compact"))}, **({"subs": len(item["subs"])} if item.get("subs") else {}))  # `subs`: how many subagent calls it holds, only when it holds some
            for number, item in enumerate(found)]


def _sub_out(one: Dict[str, Any]) -> Dict[str, Any]:
    """A subagent call of a round for the page (1.9.3): who, what it was asked (one line), its model and effort when known, its time, credits and calls, and its last text as blocks (the page shows it when the
    stream has none of its steps). `ms`: from Copilot's own `durationMs`, else the span of its events."""
    ms = one.get("ms")
    began, ended = copilot_events.seconds(one.get("at")), copilot_events.seconds(one.get("end"))
    seconds = round(ms / 1000.0) if isinstance(ms, (int, float)) and not isinstance(ms, bool) and ms >= 0 else (round(max(0.0, ended - began)) if began is not None and ended is not None else None)
    prompt = str(one.get("prompt") or "")
    said = str(one.get("said") or "")
    return {"id": str(one.get("id") or ""), "call": str(one.get("call") or ""), "name": str(one.get("name") or ""), "model": str(one.get("model") or ""), "effort": str(one.get("effort") or ""),
            "at": str(one.get("at") or ""), "seconds": seconds, "aiu": round(one["aiu"], 1) if isinstance(one.get("aiu"), (int, float)) else None, "calls": int(one.get("calls") or 0),
            "head": head_of(prompt), "prompt": prompt, "blocks": mdtree.blocks_of(prompt, True), "texts": [mdtree.parse(said)["blocks"]] if said else []}


def sub_steps(root: Path, task: str, subs: List[Dict[str, Any]]) -> None:
    """Put the steps of each subagent call (`_sub_out`) on it: `items` (its thoughts, calls and results as Live items, in order) and `turn` (its turn's id), from the stream's turns whose `sub.call` is the call's
    tool call id. A call may have several copies of its turn (the stream is written by more than one reader): the one that began nearest to the time of its prompt. Nothing is changed when the stream
    cannot be read or has no turn of the call: the page shows what Copilot's record kept. Never raises."""
    if not any(one.get("call") for one in subs):
        return
    try:
        turns = chatstream.read(root, task)["turns"]
        by_call: Dict[str, List[Dict[str, Any]]] = {}
        for turn in turns:
            link = turn.get("sub") if isinstance(turn, dict) else None
            if isinstance(link, dict) and link.get("call"):
                by_call.setdefault(str(link["call"]), []).append(turn)
        for one in subs:
            found = by_call.get(one.get("call") or "")
            if not found:
                continue
            when = copilot_events.seconds(one.get("at"))
            turn = min(found, key=lambda each: abs((copilot_events.seconds(each.get("at")) or 0.0) - (when or 0.0)))
            one["items"] = [item for item in chatlive.items_of(turn, False, {}, root) if item.get("k") != "me"]
            one["turn"] = str(turn.get("id") or "")
    except Exception:  # noqa: BLE001 - an extra the page can do without
        return


def _whole(number: int, item: Dict[str, Any]) -> Dict[str, Any]:
    tools: Dict[str, int] = {}
    for name in item["tools"]:
        tools[name] = tools.get(name, 0) + 1
    return {"n": number, "at": item["at"], "prompt": item["prompt"], "texts": [mdtree.parse(text)["blocks"] for text in item["texts"]], "tools": tools, "cut": bool(item.get("cut")),
            "compact": item.get("compact"),
            "subs": [_sub_out(one) for one in item.get("subs") or [] if isinstance(one, dict)]}  # {removed}: the messages Copilot summed up; None for a message


def one(root: Path, task: str, number: Any) -> Optional[Dict[str, Any]]:
    """One round whole, the text as blocks the page draws as it draws a document. A round of the board's own stream is read from its own bytes (`streamindex`) when the index can be used."""
    if not isinstance(number, int) or isinstance(number, bool) or number < 0:
        return None
    found = _recorded(root, task)
    if not found:
        try:
            held = _indexed(root, task)
            if held is not None:
                if number >= len(held[1]):
                    return None
                turn = streamindex.read_turn(root, task, held[0], held[1][number])
                if turn is not None:
                    return _faces(root, task, [_whole(number, _item_of(turn))], "prompt")[0]
        except Exception:  # noqa: BLE001 - a cache: the file is read as before
            pass
        found = of_stream(root, task)
    if number >= len(found):
        return None
    whole = _faces(root, task, [_whole(number, found[number])], "prompt")[0]
    sub_steps(root, task, whole["subs"])
    return whole


def _turn_of(root: Path, task: str, found: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The turn of the stream that is the round `found`, from its own bytes when the position index can be used, else from the whole file. May raise (the callers catch)."""
    held = None
    try:
        held = streamindex.load(root, task, _label(), _summary)
        if held is not None:
            entry = chatstream.fit_entries(((item["at"], item["lead"], item["sub"], item) for item in held.entries), found.get("at"), found.get("prompt"))
            if entry is None:
                return None
            turn = streamindex.read_turn(root, task, held, entry)
            if turn is not None:
                return turn
    except Exception:  # noqa: BLE001 - a cache: the file is read as before
        pass
    return chatstream.turn_of_round(chatstream.read(root, task)["turns"], found.get("at"), found.get("prompt"))


def stream_round(root: Path, task: str, found: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """`{items, turn}`: the round `found` as Live items and the id of its turn in the stream (the page asks for one call of the round by it), or None (`stream_items`). Never raises."""
    try:
        turn = _turn_of(root, task, found)
        return {"items": chatlive.items_of(turn, False, {}, root), "turn": str(turn.get("id") or "")} if turn is not None else None
    except Exception:  # noqa: BLE001 - an extra the page can do without
        return None


def stream_items(root: Path, task: str, found: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
    """The round `found` (a result of `one`) as the items of the Live tab, all of them, from the turn of the task's stream file (`chatstream`) that is this round (matched by time and prompt:
    `chatstream.turn_of_round`). None when the stream holds no such turn or cannot be read: the page then shows the round as it always did. Never raises."""
    try:
        turn = _turn_of(root, task, found)
        return chatlive.items_of(turn, False, {}, root) if turn is not None else None
    except Exception:  # noqa: BLE001 - an extra the page can do without
        return None


def save(root: Path, task: str) -> int:
    """Written when the task closes. How many rounds: 0 writes nothing."""
    found = live(tasks.read(root, task) or {}) or of_stream(root, task)
    if not found:
        return 0
    path = transcript(root, task)
    part = path.with_suffix(".tmp")
    part.write_text("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in found), encoding="utf-8")
    os.replace(part, path)
    return len(found)
