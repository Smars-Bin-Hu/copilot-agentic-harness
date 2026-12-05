"""The stop summary of the super agent (rework step 8; design section 5): one sentence about a task that ended its turn and waits for the person's reply. A switch of the home (`stop_summary`, off by default); it costs Credits.

  trigger  `Stops.offer`: `Brain.note_says` calls it for an entry of `says` that is new. Only a wait `stopped` that began at most `STOP_FRESH` seconds ago counts (an old wait found at the start of a board or of a day is no news), and only when the switch is on at that moment. `accept`, `cancelled`, approvals and questions never do; an entry whose words only changed is not new.
  batch    stops are collected. A turn goes out when the oldest one is `STOP_BATCH` seconds old, with every stop collected until then, `STOP_MAX` tasks at most (the rest go in the next turn). A task is collected once: a newer stop of it replaces the older one.
  when     `step(brain)`, called by `Brain.tick` and never by a page call: no turn runs, nothing waits to be carried out, no words are queued (the person's words go first), the host is ready and the day's limit is not reached.
           At the limit the collected stops are dropped (no call, no retry). While the host is not ready they wait, `STOP_HOLD` seconds at most; older ones are dropped.
  turn     kind `stop`: the mark and the digest as every turn, the brief of each task of the turn and nothing else, what each said when it stopped (`SAID_CHARS`), and a fixed request (`request`). It carries nothing out and is no part of the conversation (`Brain.messages_of`).
  answer   `sentences`: one bounded pass, a line `<task name>: <sentence>` for a task of the turn; a turn about one task may answer in free text. The block of proposals is cut away first and never read. The sentence is kept on the entry of `says` (`summary`, `summary_at`).
           `Brain.summaries()` gives them to the note items of the `super` topic (`boardtopics.Side`).

The collected stops are in memory only: a restart of the board loses the ones not sent yet. Which stops a turn carried is kept on its exchange (`stops`), so the answer is read after a restart too.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from core.paths import utc_now

from . import superact, superbrief, superhome, superview

KIND = "stop"
STOP_BATCH = 30.0  # seconds the oldest collected stop waits before a turn goes out
STOP_MAX = 5  # tasks in one turn
STOP_HOLD = 600.0  # seconds a collected stop waits for the host (or an error); older ones are dropped
STOP_FRESH = 600.0  # seconds since the wait began: an older wait is no news. A board that starts, and every new day, finds the waits that are there as "new" entries: without this they would all get a turn
RETRY = 10.0  # seconds after a turn that failed with an error, before the next try
SAID_CHARS = 600  # of what a task said when it stopped
SENTENCE_CHARS = 240  # of the sentence that is kept
ANSWER_CHARS = 2000  # of the answer that is read
SENTENCE_WORDS = 30  # the request says it; the cut is the characters above
HEAD_CHARS = 200  # the name before the colon of an answer line is looked for in this much of the line
REQUEST = (f"The tasks above ended their turn and wait for the person's reply. For each task write ONE sentence of at most {SENTENCE_WORDS} words: what it did and what it needs from the person. "
           "Answer with one line for each task, as `<task name>: <sentence>`, and nothing else. No proposals, no questions to the person.")


def began(entry: Dict[str, Any]) -> Optional[float]:
    """When the wait of an entry of `says` began (its `at`: the `since` of the wait, UTC), in seconds since the epoch. None when it cannot be read."""
    try:
        found = datetime.fromisoformat(str(entry.get("at") or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return (found if found.tzinfo is not None else found.replace(tzinfo=timezone.utc)).timestamp()


def cut(text: str, limit: int) -> str:
    """The text flattened to one line, at most `limit` characters (cut with `…`)."""
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[:limit - 1].rstrip() + "…"


class Stops:
    """The stops collected and not sent yet. Times are seconds on the caller's clock (the brain's local time). The brain's lock guards it."""

    def __init__(self) -> None:
        self.items: List[Dict[str, Any]] = []  # oldest first: {id, task, text, at}
        self.hold = 0.0  # no turn before this time (an error)

    def waiting(self) -> bool:
        return bool(self.items)

    def offer(self, root: Any, entry: Dict[str, Any], now: float) -> bool:
        """Collect a new entry of `says` when it is a `stopped` wait that began at most `STOP_FRESH` seconds ago and the switch is on now. True when it was collected.
        A wait whose time cannot be read is not collected: what is not known to be news costs nothing."""
        if entry.get("why") != "stopped":
            return False
        start = began(entry)
        if start is None or abs(now - start) > STOP_FRESH or not superhome.setting(root, "stop_summary"):
            return False
        one = {"id": str(entry["id"]), "task": str(entry["task"]), "text": str(entry["text"]), "at": now}
        for index, old in enumerate(self.items):
            if old["task"] == one["task"]:
                self.items[index] = dict(one, at=old["at"])  # the same task stopped again: the newer words, the older time
                return True
        self.items.append(one)
        return True

    def expire(self, now: float) -> None:
        self.items = [item for item in self.items if now - item["at"] <= STOP_HOLD]

    def due(self, now: float) -> List[Dict[str, Any]]:
        """The stops of the next turn: empty until the oldest is `STOP_BATCH` old (and no error holds), then up to `STOP_MAX` of them, oldest first."""
        if not self.items or now < self.hold or now - self.items[0]["at"] < STOP_BATCH:
            return []
        return list(self.items[:STOP_MAX])

    def done(self, taken: List[Dict[str, Any]]) -> None:
        gone = {item["id"] for item in taken}
        self.items = [item for item in self.items if item["id"] not in gone]

    def clear(self) -> None:
        self.items = []


def request(blocks: List[Tuple[str, str, str]]) -> str:
    """The text of a `stop` turn after the digest: for each task `(name, brief, said)` its brief and what it said (cut to `SAID_CHARS`), then the fixed request."""
    parts = []
    for name, brief, said in blocks:
        said = said if len(said) <= SAID_CHARS else said[:SAID_CHARS - 1].rstrip() + "…"
        parts.append(f"Task {name}:\n{brief}\nWhat {name} said when it stopped:\n{said}")
    return "\n\n".join(parts + [REQUEST])


def sentences(answer: Any, names: List[str]) -> Dict[str, str]:
    """The sentence of each task of the turn, from the agent's answer: `{name: sentence}` (at most `SENTENCE_CHARS`). One pass, line by line, over the first `ANSWER_CHARS` characters after the block of proposals is cut away;
    a line that does not fit is skipped. A turn about one task whose answer has no line for it gives the whole answer as one line."""
    text, _ = superact.split(answer)
    text = text[:ANSWER_CHARS]
    wanted = {name.casefold(): name for name in names}
    found: Dict[str, str] = {}
    for line in text.splitlines():
        body = line.strip().lstrip("-*>• `").strip()
        colon = body.find(":", 0, HEAD_CHARS)
        if colon <= 0:
            continue
        name = wanted.get(body[:colon].strip("*`\"' ").strip().casefold())
        said = cut(body[colon + 1:].lstrip("* `").strip(), SENTENCE_CHARS)
        if name is not None and said and name not in found:
            found[name] = said
    if not found and len(names) == 1 and text.strip():
        found[names[0]] = cut(text, SENTENCE_CHARS)
    return found


def read(brain: Any, rec: Dict[str, Any]) -> bool:
    """Put the sentences of the `stop` turns that ended into the entries of `says` of `rec`; each exchange is read once (`read`). True when `rec` changed."""
    changed = False
    says = {item["id"]: item for item in rec.get("says") or [] if isinstance(item, dict) and isinstance(item.get("id"), str)}
    for item in rec["exchanges"]:
        if item.get("kind") != KIND or not item.get("end") or item.get("read") or not isinstance(item.get("stops"), list):
            continue
        item["read"] = True
        changed = True
        names = {one["task"]: one["id"] for one in item["stops"] if isinstance(one, dict) and isinstance(one.get("task"), str) and isinstance(one.get("id"), str)}
        if item.get("end") != "complete" or not names:
            continue
        for name, sentence in sentences(item.get("agent"), list(names)).items():
            entry = says.get(names[name])
            if entry is not None:
                entry["summary"], entry["summary_at"] = sentence, utc_now()
    return changed


def summaries(rec: Dict[str, Any]) -> Dict[Tuple[str, str, str], str]:
    """The sentences of today, by the wait they hang under: `(task, why, since)`; `since` is the `at` of the entry."""
    return {(str(item["task"]), str(item["why"]), str(item["at"])): str(item["summary"]) for item in rec.get("says") or [] if isinstance(item, dict) and isinstance(item.get("summary"), str) and item.get("summary") and isinstance(item.get("task"), str) and isinstance(item.get("why"), str) and isinstance(item.get("at"), str)}


def step(brain: Any) -> None:
    """What `Brain.tick` does for stops: read the answers that ended, drop what is old, and send a turn when one is due. Never raises: a stop summary is a helper."""
    try:
        _step(brain)
    except Exception:  # noqa: BLE001 - the chat goes on without it
        return


def _step(brain: Any) -> None:
    from . import superbrain  # the limit lives there; it imports this module
    now = brain.now().timestamp()
    stops: Stops = brain.stops
    with brain.lock:
        rec = brain.load_round()  # 1.9.6 (D11): the record the round already read, when it is inside one
        moved = brain.sync(rec)
        if read(brain, rec) or moved:
            brain.save(rec)
        stops.expire(now)
        if not stops.items:
            return
        if brain.spent(rec) >= superbrain.limit_of(brain.root) + brain.extra_of(rec):
            stops.clear()  # no call is made, and none later
            return
        taken = stops.due(now)
        if not taken or rec["queued"] or brain.running(rec) or not brain.link.status().get("ready"):
            return  # the person's words go first; a host that sleeps is waited for
    found = brain.rows()
    rows = {superview.name_of(row): row for row in found.get("rows") or [] if isinstance(row, dict) and row.get("task") and row.get("status") == "open"}
    blocks = [(item["task"], superbrief.brief(brain.root, rows[item["task"]]), item["text"]) for item in taken if item["task"] in rows]
    with brain.lock:
        stops.done([item for item in taken if item["task"] not in rows])  # a task that is not open any more needs no sentence
        if not blocks:
            return
        sent = [item for item in taken if item["task"] in rows]
    got = brain.launch(rec, KIND, request(blocks), "Stop summary: " + ", ".join(name for name, _, _ in blocks))
    with brain.lock:
        if got.get("ok"):
            stops.done(sent)
            fresh = brain.load()
            if fresh["exchanges"] and fresh["exchanges"][-1].get("kind") == KIND:
                fresh["exchanges"][-1]["stops"] = [{"id": item["id"], "task": item["task"]} for item in sent]
                brain.save(fresh)
        elif got.get("why") == "limit":
            stops.clear()
        elif got.get("why") not in ("busy", "asleep"):
            stops.hold = now + RETRY
