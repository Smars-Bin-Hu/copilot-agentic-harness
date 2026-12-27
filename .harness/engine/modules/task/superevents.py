"""The event turn of the super agent: a job of the watch list failed, and the agent chooses one line of a fixed menu for each event: start a playbook, only tell the person, or ignore it.

  when     `step(brain)`, called by `Brain.tick`, only when `brain.events` is set (the board's `eventbox.EventBox`): Super is open, idle and ready, nothing is queued (the person's words go first) and rows wait. At most `MAX_EVENTS`
           in one turn, the rest in the next. Asleep or busy: nothing is called and the rows stay waiting. At the day's limit of Credits, and when the turn cannot be sent for another reason, the rows are held, so they never just sit.
  turn     kind `event`: the mark, the head line of the digest (counts) and the fixed request (`request`), which holds only facts the board's code checked: never the job's error text, a step's name or an earlier conclusion.
           No task's or card's name, title or other text goes with it, and the recent talk of a new chat keeps the person's words only (`Brain.launch`, `Brain.context`). The home block goes as in every turn.
           It carries nothing out and is no part of the conversation (`Brain.messages_of`, the recent talk of a new chat).
  answer   `read`: the first `ANSWER_CAP` characters up to a code fence or a `<harness-` tag, one pass, only lines `EVENT <n>: <choice> | <reason>`; what cannot be read is `notify`. Everything else is thrown away: no card, no note.

Which rows a turn asked is kept on its exchange (`events`), so the answer is read after a restart too. A day that ended takes its turns with it: what was asked there and not decided is held (`turn_failed`).
"""

from __future__ import annotations

import re
from typing import Any, Dict, List

from core import messages as core_messages
from core import sources

from . import superstops

KIND = "event"
MAX_EVENTS = 10  # events in one turn
REASON_CHARS = 160  # of the reason that is kept
ANSWER_CAP = 4000  # of the answer that is read
CHOICES = ("start", "notify", "ignore")
NOT_REPEATED = "(not repeated here)"  # stands for each answer in the recent talk of a new chat that an event turn opens (`Brain.context`)
UNSENT = "unsent-"  # with the reason: the turn that rows are marked with when no turn can carry them (`_hold`)
LINE = re.compile(r"EVENT ([1-9][0-9]{0,2}):(.*)")  # plain digits, as the request writes them
QUOTED = re.compile(r"```|~~~|<harness-")  # where an example or a proposal may begin: nothing from there on is read
# The text measured before it was written here: change it only with a new measurement.
REQUEST = """The board's watch found the events below. Code checked every fact; there is nothing else to know, so read no file and use no tool. For each event choose one line of the menu. Code reads your answer and acts on it: any other text is thrown away. This turn has no proposals block and no home block.

{events}

Task slots left today: {slots_left} of {slots_day}.
Playbooks:
{playbooks}

Menu. Answer exactly one line for each event, in the order above, and nothing else:
EVENT <n>: start <playbook> | <reason>
EVENT <n>: notify | <reason>
EVENT <n>: ignore | <reason>
start: a read-only task runs now with that playbook, with nobody watching. notify: only tell the person. ignore: only list it.
How to choose: what the person told you wins. Else start when the job has no open event task and a slot is left: PROD before other environments, never more starts than slots left. notify when it cannot start. ignore only when the person said so.
<playbook> is one of the names above. <reason> is at most 12 words. Use what the person told you in this chat about these jobs."""
BLOCK = """EVENT {n}
source: {source}
connection: {connection} ({environment})
job: {job}
failed at: {failed_at}
failed step number: {step}
failure of this job today: number {today}
failures seen in the last 7 looks: {last7}"""
# An object of a source with `kinds` (`what`): the kind the source declares and its number; never its name (a pipeline is named by anybody who may write there), its note or who wrote it.
OBJECT_BLOCK = """EVENT {n}
source: {source}
connection: {connection} ({environment})
kind: {kind}
number: {ref}
at: {at}
playbooks for it: {playbooks}
occurrences of this object today: {today}
occurrences seen in the last 7 looks: {last7}"""
# The words of REQUEST that speak of jobs, and what stands for them in a turn that has other objects too. A turn of jobs only is the measured text.
NOT_ONLY_JOBS = (("when the job has no open event task", "when it has no open event task"), ("about these jobs", "about these"))


def fact(value: Any) -> str:
    """A name or a time as it may stand in the request: printable characters only, so it cannot start a line, and no longer than a name of the watch list."""
    return "".join(char for char in str(value or "") if char.isprintable())[: sources.NAME_CHARS]


def number(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _book(event: Dict[str, Any]) -> str:
    """The key of the playbooks an event may use: its source, and for an object of a source with `kinds` its kind too."""
    what = str(event.get("what") or "")
    return str(event.get("book") or (f"{event.get('source')}:{what}" if what else event.get("source")))


def request(events: List[Dict[str, Any]], slots_left: int, slots_day: int, playbooks: Dict[str, Dict[str, str]]) -> str:
    """The text of an `event` turn after the digest. `playbooks`: source -> {playbook: what it does}. Of an event only the named facts are read."""
    blocks = []
    for place, one in enumerate(events, 1):
        common = {"n": place, "source": fact(one.get("label")), "connection": fact(one.get("connection")), "environment": fact(one.get("env")).upper(), "today": number(one.get("today")), "last7": number(one.get("last7"))}
        if one.get("what"):
            says = fact(one.get("says"))
            blocks.append(OBJECT_BLOCK.format(kind=fact(one.get("what_label")) + (f", {says}" if says else ""), ref=fact(one.get("ref")), at=fact(one.get("at")),
                                              playbooks=", ".join(fact(name) for name in one.get("playbooks") or []), **common))
        else:
            blocks.append(BLOCK.format(job=fact(one.get("name")), failed_at=fact(one.get("at")), step=number(one.get("step")), **common))
    books: Dict[str, str] = {}
    for one in events:
        for name, note in (playbooks.get(_book(one)) or {}).items():
            books.setdefault(name, superstops.cut(str(note or ""), superstops.SENTENCE_CHARS))
    listed = "\n".join(f"- {name}: {note}" for name, note in books.items())
    template = REQUEST
    if any(one.get("what") for one in events):
        for jobs, objects in NOT_ONLY_JOBS:
            template = template.replace(jobs, objects)
    return template.format(events="\n\n".join(blocks), slots_left=number(slots_left), slots_day=number(slots_day), playbooks=listed or "- none")


def read(answer: Any, events: List[Dict[str, Any]], playbooks: Dict[str, Any]) -> Dict[str, Dict[str, str]]:
    """The choice for each event of the turn, `{event id: {choice, playbook, reason}}`; `events` in the order of the request. `playbooks`: source -> the names it allows.
    Read are the first `ANSWER_CAP` characters, up to the first code fence or `<harness-` tag, wherever in a line it stands (`QUOTED`: no list of how a part opens and closes, so no way around it); of each n only the first line `EVENT <n>:` counts. A line that is missing or does not fit, or a playbook the source does not list, is `notify`."""
    lines: Dict[int, str] = {}
    for line in QUOTED.split(str(answer or "")[:ANSWER_CAP], maxsplit=1)[0].split("\n"):
        found = LINE.match(line)
        if found:
            lines.setdefault(int(found.group(1)), found.group(2))
    out: Dict[str, Dict[str, str]] = {}
    for place, one in enumerate(events, 1):
        head, _, reason = lines.get(place, "").partition("|")
        words = head.split()
        reason = " ".join("".join(char if char.isprintable() else " " for char in reason).split())[:REASON_CHARS]
        choice = words[0] if words and words[0] in CHOICES else ""
        playbook = words[1] if choice == "start" and len(words) == 2 else ""
        fits = playbook in (playbooks.get(_book(one)) or ()) if choice == "start" else len(words) == 1
        if choice and fits and reason:
            out[one["id"]] = {"choice": choice, "playbook": playbook, "reason": reason}
        else:
            out[one["id"]] = {"choice": "notify", "playbook": "", "reason": core_messages.text("events.reason.unreadable")}
    return out


def unread(rec: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [item for item in rec.get("exchanges") or [] if item.get("kind") == KIND and item.get("end") and not item.get("read")]


def wants(brain: Any, rec: Dict[str, Any]) -> bool:
    """Is there something `step` has to do soon (`Brain.pending`)."""
    if brain.events is None:
        return False
    try:
        if unread(rec) or (brain.events_day != brain.now().date().isoformat() and sources.any_on(brain.root)):  # with every switch off a board is not woken for this
            return True
        return bool(brain.power.is_on() and brain.events.waiting())
    except Exception:  # noqa: BLE001 - a helper
        return False


def step(brain: Any) -> None:
    """What `Brain.tick` does for events: hold what a day that ended left open, read the answers that ended, and send a turn when rows wait. Never raises."""
    if brain.events is None:
        return
    try:
        _step(brain)
    except Exception:  # noqa: BLE001 - the chat goes on without it; the rows stay as they are and the next tick looks again
        return


def _step(brain: Any) -> None:
    from . import superbrain  # the limit lives there; it imports this module
    box = brain.events
    today = brain.now().date().isoformat()  # before the record is read: a day that ends in between is looked at by the next round
    with brain.lock:
        # loading moves a day that ended into the history. The record the round already read may be from before midnight, so the day check below needs a load of its own
        rec = brain.load_round() if brain.events_day == today else brain.load()
        if brain.sync(rec):
            brain.save(rec)
        ended = [dict(item) for item in unread(rec)]
    if brain.events_day != today:  # once a day in each board: a turn of the day before is never read any more (a row that was decided is left alone by `turn_failed`)
        for why in ("super_turn", "super_limit"):  # a hold that stopped between its two writes (`_hold`)
            box.turn_failed(UNSENT + why, why)
        for item in brain.last_day_exchanges():
            if item.get("kind") == KIND:
                _mark(box, item)  # only a row that is still new is marked
                box.turn_failed(str(item.get("turn") or ""), "super_turn")
        brain.events_day = today
    for item in ended:
        _take(box, item)
    if ended:
        done = {item["turn"] for item in ended}
        with brain.lock:
            fresh = brain.load()
            for item in fresh["exchanges"]:
                if item.get("turn") in done:
                    item["read"] = True
            brain.save(fresh)
    if not brain.power.is_on():
        return
    waiting = box.waiting()
    if not waiting:
        return
    with brain.lock:
        rec = brain.load()
        if brain.spent(rec) >= superbrain.limit_of(brain.root) + brain.extra_of(rec):
            _hold(brain, waiting, "super_limit")
            return
        if rec["queued"] or brain.running(rec) or not brain.link.status().get("ready"):
            return
    _send(brain, rec, waiting[:MAX_EVENTS])


def _mark(box: Any, item: Dict[str, Any]) -> None:
    """The rows a turn asked, as its exchange keeps them, are marked with it. Said again before a turn is taken or given up: the board may have stopped between the record and the mark, and they are never asked a second time."""
    events = item.get("events")
    if isinstance(events, list):
        box.asked([one["id"] for one in events], item["turn"])


def _take(box: Any, item: Dict[str, Any]) -> None:
    """One ended turn: its choices, or `turn_failed` when it did not complete (or its exchange does not say which rows it asked)."""
    events, books = item.get("events"), item.get("books")
    _mark(box, item)
    if item.get("end") == "complete" and isinstance(events, list) and isinstance(books, dict):
        box.decided(item["turn"], read(item.get("agent"), events, books))
    else:
        box.turn_failed(item["turn"], "super_turn")


def _hold(brain: Any, waiting: List[Dict[str, Any]], why: str) -> None:
    """No turn can carry these rows: they are asked in a turn that does not exist and that has failed, so each shows why and offers Start."""
    day, brain.events_day = brain.events_day, ""  # until both writes are made: a row marked and not held is no longer waiting, so the day check has to find it
    brain.events.asked([one["id"] for one in waiting], UNSENT + why)
    brain.events.turn_failed(UNSENT + why, why)
    brain.events_day = day


def _send(brain: Any, rec: Dict[str, Any], events: List[Dict[str, Any]]) -> None:
    declared = sources.declared(brain.root)
    books = {}
    for one in events:
        spec = declared.get(str(one.get("source"))) or {}
        names = one.get("playbooks") if one.get("what") else spec.get("playbooks")
        books[_book(one)] = {name: (spec.get("playbook_notes") or {}).get(name, "") for name in names or []}
    left, per_day = brain.events.slots()
    kept = {"events": [{"id": one["id"], "source": str(one.get("source")), **({"book": _book(one)} if one.get("what") else {})} for one in events], "books": {key: list(found) for key, found in books.items()}}
    got = brain.launch(rec, KIND, request(events, left, per_day, books) + brain.lang_line(), "Events: " + ", ".join(one["id"] for one in events), extra=kept)
    if not got.get("ok"):
        why = got.get("why")
        if why == "limit":
            _hold(brain, events, "super_limit")
        elif why not in ("busy", "asleep", "off"):
            _hold(brain, events, "super_turn")
        return
    with brain.lock:
        sent = next((item for item in reversed(brain.load()["exchanges"]) if item.get("kind") == KIND), None)
    if sent is not None:  # None: the day turned right after the send; the rows were not marked, so they are asked again
        _mark(brain.events, sent)
