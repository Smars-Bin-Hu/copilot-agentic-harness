"""The team memory, `<team folder>/_memory/memory.jsonl`: what this file says about its form is said nowhere else.

The first line is the head `{v, by, published_at, count, sha256, sources: {<source>: {through, ok, why}}}`; `sha256` is of every byte after the first line break. Each other line is one item:
`{id, kind, title, state, opened, updated, domain[], who[], basis, checked, next, waiting_on, where, last_good, links[], log: [{at, until, state, text, src: [{id, url}]}]}`.
A stored time carries the offset of the computer that published it, and its day is its first 10 characters.

Another person's computer writes the file, so it is untrusted text: capped in size, a line that is not an item is skipped, a value of a wrong type reads as empty, and no control character reaches the output.
The last copy whose hash was right is kept in `.harness/runtime/team-memory/`, with the team folder it came from (`from.txt`), and is read while the shared one is not usable. Nothing here writes to the team folder.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import threading
import unicodedata
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import messages, teamfolder
from .paths import long_path, runtime_dir

FOLDER, FILE = "_memory", "memory.jsonl"
MAX_BYTES = 20 * 1024 * 1024
KINDS = ("job", "intake", "problem", "note")
STATES = ("open", "in-progress", "blocked", "done")
ARCHIVE_DAYS = 30
ROWS = 20  # items of one search, or of one domain or person
LAST = 5  # sentences of one item
TEXT_CHARS = 2000  # of one value; the design keeps a sentence under 240
LIST_VALUES = 50
NAME_WORDS = 40
ROW_CHARS = 110  # the last sentence in a row of a list
SOURCES_SAID = 10
ANSWER_S = 0.3  # how long a message waits for a shared drive

Item = Dict[str, Any]


class NoMemory(Exception):
    """There is nothing to read; the text is the one line that says why, `why` the word of it (`no_folder`, or as `_checked` has it)."""

    def __init__(self, text: str, why: str) -> None:
        super().__init__(text)
        self.why = why


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, **values)


# --- the file ---------------------------------------------------------------------------------------------------------------------


def shared_path(folder: str) -> Path:
    return Path(folder).expanduser() / FOLDER / FILE


def local_path(root: Path) -> Path:
    return runtime_dir(root) / "team-memory" / FILE


def stamp(value: str) -> datetime:
    """A stored time as UTC, for sorting; what cannot be read sorts first."""
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    except (ValueError, OverflowError, OSError):
        return datetime.min.replace(tzinfo=timezone.utc)


def clean(value: Any) -> str:
    """A value of the file as one line of text; anything but a string is empty."""
    if not isinstance(value, str):
        return ""
    value = value[: TEXT_CHARS + 1]
    if not value.isprintable():
        value = "".join(" " if unicodedata.category(char) in ("Cc", "Cf", "Cs", "Co", "Zl", "Zp") else char for char in value)
    return value if len(value) <= TEXT_CHARS else value[:TEXT_CHARS] + "..."


def _list(value: Any) -> List[Any]:
    return value if isinstance(value, list) else []


def _names(value: Any) -> List[str]:
    return [text for text in (clean(one) for one in _list(value)[:LIST_VALUES]) if text]


def _url(value: Any) -> str:
    """A link of a source, for the board: only a web address."""
    text = clean(value)
    return text if re.fullmatch(r"(?i)https?://\S+", text) else ""


def _sentence(value: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(value, dict):
        return None
    found: Dict[str, Any] = {key: clean(value.get(key)) for key in ("at", "until", "state", "text")}
    found["src"] = _names([one.get("id") if isinstance(one, dict) else one for one in _list(value.get("src"))])
    found["urls"] = {clean(one.get("id")): _url(one.get("url")) for one in _list(value.get("src"))[:LIST_VALUES] if isinstance(one, dict) and _url(one.get("url"))}
    return found


def _item(line: bytes) -> Optional[Item]:
    try:
        value = json.loads(line.decode("utf-8", errors="replace"))
    except (ValueError, RecursionError):
        return None
    if not isinstance(value, dict) or not clean(value.get("id")):
        return None
    item: Item = {key: clean(value.get(key)) for key in ("id", "kind", "title", "state", "opened", "updated", "basis", "next", "waiting_on", "where", "last_good")}
    item.update({key: _names(value.get(key)) for key in ("domain", "who", "links")})
    item["checked"] = value.get("checked") is True
    item["log"] = sorted(filter(None, map(_sentence, _list(value.get("log")))), key=lambda entry: stamp(entry["at"]))  # a sentence stands where its `at` puts it
    return item


def _checked(path: Path) -> Tuple[Optional[Tuple[Dict[str, Any], bytes, bytes]], str]:
    """((head, body, the whole file), "") when the hash is right, else (None, `missing`, `unreadable` or `hash`)."""
    folder = os.path.dirname(str(path))
    try:
        if not os.path.lexists(long_path(path)):
            return None, "missing"
        if teamfolder.is_link(folder) or teamfolder.is_link(str(path)) or not os.path.isfile(long_path(path)):
            return None, "unreadable"
        with open(long_path(path), "rb") as handle:
            raw = handle.read(MAX_BYTES + 1)
    except OSError:
        return None, "unreadable"
    if len(raw) > MAX_BYTES:
        return None, "unreadable"
    first, _, body = raw.partition(b"\n")
    try:
        head = json.loads(first)
    except (ValueError, RecursionError):
        return None, "hash"
    if not isinstance(head, dict) or head.get("sha256") != hashlib.sha256(body).hexdigest():
        return None, "hash"
    if stamp(clean(head.get("published_at"))).year == 1:
        return None, "unreadable"
    return (head, body, raw), ""


def _kept(root: Path, folder: str) -> Optional[Tuple[Dict[str, Any], bytes, bytes]]:
    """The copy on this computer, when it is of this team folder: the copy of another team must not count as newer."""
    path = local_path(root)
    try:
        if path.with_name("from.txt").read_text(encoding="utf-8") != folder:
            return None
    except (OSError, ValueError):
        return None
    return _checked(path)[0]


def _keep(root: Path, folder: str, raw: bytes) -> None:
    path = local_path(root)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        teamfolder.write_bytes(path, raw)
        teamfolder.write_bytes(path.with_name("from.txt"), folder.encode("utf-8"))
    except OSError:
        pass  # the read goes on; the next one tries again


def load(root: Path, now: Optional[datetime] = None) -> Dict[str, Any]:
    """{head, items, skipped, source: `shared` or `local`, why the shared file was not used}. Raises NoMemory."""
    now = now or datetime.now(timezone.utc)
    folder = teamfolder.remembered(root)
    if not folder:
        raise NoMemory(say("memory.no_folder"), "no_folder")
    shared, why = _checked(shared_path(folder))
    kept = _kept(root, folder)
    newest = stamp(kept[0]["published_at"]) if kept else None
    if shared and newest and stamp(shared[0]["published_at"]) < newest <= now + timedelta(days=1):  # a copy published in the future comes from a wrong clock: it must not outlive the right ones
        shared, why = None, "older"
    if shared:
        _keep(root, folder, shared[2])
    chosen = shared or kept
    if not chosen:
        raise NoMemory(say("memory.none", why=say(f"memory.why.{why}")), why)
    lines = [line for line in chosen[1].split(b"\n") if line.strip()]
    items = [item for item in map(_item, lines) if item]
    return {"head": chosen[0], "items": items, "skipped": len(lines) - len(items), "source": "shared" if shared else "local", "why": why}


def available(root: Path) -> bool:
    """Whether there is a file to read, for the text of every message: nothing is opened, and a shared drive that does not answer is not waited for."""
    folder = teamfolder.remembered(root)
    if not folder:
        return False
    if os.path.isfile(long_path(local_path(root))):
        return True
    found: List[bool] = []
    look = threading.Thread(target=lambda: found.append(os.path.isfile(long_path(shared_path(folder)))), name="harness-memory-look", daemon=True)
    look.start()
    look.join(ANSWER_S)
    return bool(found and found[0])


# --- days -------------------------------------------------------------------------------------------------------------------------


def day_of(text: str, now: datetime) -> str:
    """`7d` (that many days before today) or `2026-12-20`, as a day. Raises ValueError with the line to show."""
    try:
        ago = re.fullmatch(r"(\d+)d", text)
        if ago:
            return (now.date() - timedelta(days=int(ago.group(1)))).isoformat()
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            return date.fromisoformat(text).isoformat()
    except (ValueError, OverflowError):
        pass
    raise ValueError(say("memory.bad_day", text=clean(text)))


def day(value: str) -> str:
    return value[:10] if re.match(r"\d{4}-\d{2}-\d{2}", value) else ""


def is_archived(item: Item, now: datetime) -> bool:
    updated = day(item["updated"])
    return item["state"] == "done" and bool(updated) and updated < (now.date() - timedelta(days=ARCHIVE_DAYS)).isoformat()


def on_day(item: Item, asked: str) -> Tuple[List[Dict[str, Any]], str, List[Dict[str, Any]]]:
    """(what was said up to the end of that day, the state said last by then, what was said since). A sentence with no day is in neither."""
    dated = [entry for entry in item["log"] if day(entry["at"])]
    past = [entry for entry in dated if day(entry["at"]) <= asked]
    states = [entry["state"] for entry in past if entry["state"]]
    return past, states[-1] if states else "", [entry for entry in dated if day(entry["at"]) > asked]


# --- names and words --------------------------------------------------------------------------------------------------------------

CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
LATIN = re.compile(r"[A-Za-z0-9]+")
CJK = re.compile("[\u4e00-\u9fff]+")
WORD = re.compile("[A-Za-z0-9]+|[\u4e00-\u9fff]+")
SIGNS = re.compile("[^0-9a-z\u4e00-\u9fff]+")


def fold(text: str) -> str:
    """A name without case, spaces, `_`, `-` and every other sign."""
    return SIGNS.sub("", text.lower())


def tokens(text: str) -> List[str]:
    """Words for the search: a camel-case word as its parts and whole, one form for `timeout` and `Timeouts`; Chinese in pairs of characters."""
    out: List[str] = []
    for run in LATIN.findall(text):
        parts = [part.lower() for part in CAMEL.split(run) if part]
        out.extend(parts)
        if len(parts) > 1:
            out.append(run.lower())
    out = [word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word for word in out]
    for run in CJK.findall(text):
        out.extend([run] if len(run) == 1 else [run[at:at + 2] for at in range(len(run) - 1)])
    return out


def runs(name: str) -> set:
    """Every run of whole words of a name, folded: `ist` is no part of `price-list`."""
    parts = [part.lower() for word in WORD.findall(name) for part in CAMEL.split(word) if part][:NAME_WORDS]
    return {"".join(parts[start:end]) for start in range(len(parts)) for end in range(start + 1, len(parts) + 1)}


def name_of(item: Item) -> str:
    """The id without its kind."""
    return item["id"].partition(":")[2] or item["id"]


def people_of(item: Item) -> List[str]:
    """Who an item is about: `who`, `waiting_on`, and the person of each `task:<person>/<task>` it comes from."""
    keys = [item["id"], *item["links"], *(src for entry in item["log"] for src in entry["src"])]
    return [*item["who"], item["waiting_on"], *(key[5:].split("/")[0] for key in keys if key.startswith("task:"))]


def ordered(items: List[Item], now: datetime) -> List[Item]:
    """Not archived before archived, not finished before finished, newer before older."""
    newest = sorted(items, key=lambda item: stamp(item["updated"]), reverse=True)
    return sorted(newest, key=lambda item: (is_archived(item, now), item["state"] == "done"))


def search(items: List[Item], words: List[str], now: datetime, domain: str = "", kind: str = "", state: str = "", since: str = "", who: str = "", on: str = "") -> List[Item]:
    """The items that pass every filter and, when words are given, fit them: the name as asked first, then by the score of the words (a rare word counts more), then as `ordered`; archived last."""
    for flag, value, known in (("kind", kind, KINDS), ("state", state, STATES)):
        if value and value not in known:
            raise ValueError(say("memory.bad_value", flag=flag, value=clean(value), known=", ".join(known)))
    since, on = (day_of(value, now) if value else "" for value in (since, on))
    want = set(tokens(" ".join(words)))
    bags: List[Dict[str, int]] = []
    seen: Dict[str, int] = {}
    if words:
        for item in items:
            text = " ".join([item["id"], item["title"], item["kind"], item["state"], item["waiting_on"], item["where"], item["next"], *item["who"], *item["domain"], *item["links"],
                             *(part for entry in item["log"] for part in (entry["text"], *entry["src"]))])
            bag: Dict[str, int] = {}
            for token in tokens(text):
                if token in want:
                    bag[token] = bag.get(token, 0) + 1
            bags.append(bag)
            for token in bag:
                seen[token] = seen.get(token, 0) + 1
    asked = fold(" ".join(words))
    rank: Dict[int, Tuple[bool, float]] = {}
    found: List[Item] = []
    for number, item in enumerate(items):
        if (kind and item["kind"] != kind) or (state and item["state"] != state) or (domain and fold(domain) not in map(fold, item["domain"])):
            continue
        if (since and day(item["updated"]) < since) or (on and not any(on in (day(entry["at"]), day(entry["until"])) for entry in item["log"])):
            continue
        if who and fold(who) not in (folded for person in people_of(item) for folded in runs(person)):
            continue
        if words:
            score = sum(math.log(1 + len(items) / seen[token]) * (1 + math.log(count)) for token, count in bags[number].items())
            named = bool(asked) and asked in runs(name_of(item))
            if not score and not named:
                continue
            rank[id(item)] = (not named, -round(score, 6))
        found.append(item)
    return sorted(ordered(found, now), key=lambda item: (is_archived(item, now), *rank.get(id(item), ())))


def find(items: List[Item], name: str) -> Tuple[str, List[Item]]:
    """What a name means, and its items: `item` (its key or name), then `domain`, then `person`, then `words` (a link, or whole words of a name or title). ("", []) when nothing."""
    want = fold(name)
    if not want:
        return "", []
    looks = (
        ("item", lambda item: want in (fold(item["id"]), fold(name_of(item)), fold(name_of(item).rsplit("/", 1)[-1]), fold(item["title"]))),
        ("domain", lambda item: want in map(fold, item["domain"])),
        ("person", lambda item: want in map(fold, people_of(item))),
        ("words", lambda item: any(want in (fold(key), fold(key.partition(":")[2])) for key in item["links"])),
        ("words", lambda item: want in runs(name_of(item)) or want in runs(item["title"])),
    )
    for how, fits in looks:
        found = [item for item in items if fits(item)]
        if found:
            return how, found
    return "", []


def alike(items: List[Item], name: str) -> List[str]:
    """The three item, domain and person names closest to one that found nothing."""
    import difflib  # noqa: PLC0415 - only when a name finds nothing

    names: Dict[str, str] = {}
    for item in items:
        for one in (name_of(item), *item["domain"], *item["who"]):
            names.setdefault(fold(one), one)
    names.pop("", None)
    return [names[key] for key in difflib.get_close_matches(fold(name), list(names), n=3, cutoff=0.0)]


# --- the lines a command prints -------------------------------------------------------------------------------------------------


def head_line(memory: Dict[str, Any], now: datetime) -> str:
    head = memory["head"]
    parts = [say("memory.head", at=stamp(clean(head.get("published_at"))).astimezone(now.tzinfo).isoformat()[:16], by=clean(head.get("by")) or "?", count=len(memory["items"]), today=now.date().isoformat())]
    sources = head.get("sources") if isinstance(head.get("sources"), dict) else {}
    partly = [(clean(name), found) for name, found in sources.items() if isinstance(found, dict) and found.get("ok") is False]
    for name, found in partly[:SOURCES_SAID]:
        through = clean(found.get("through"))[:10]
        parts.append(say("memory.source", source=name, day=through) if through else say("memory.source.none", source=name))
    if len(partly) > SOURCES_SAID:
        parts.append(say("memory.source.more", n=len(partly) - SOURCES_SAID))
    if memory["source"] == "local":
        parts.append(say("memory.local", why=say(f"memory.why.{memory['why']}")))
    if memory["skipped"]:
        parts.append(say("memory.skipped", n=memory["skipped"]))
    return " ".join(parts)


def sentence_line(entry: Dict[str, Any], asked: str = "") -> str:
    """One sentence with the day it starts on. Its last day is said as the newest record, never as a span: a model read a span as how long the state lasted."""
    state = f"[{entry['state']}] " if entry["state"] else ""
    last = day(entry["until"])
    later = bool(asked) and last > asked
    notes = "; ".join(filter(None, [", ".join(entry["src"]), say("memory.newest", day=last) if last and not later else ""]))
    out = f"  {day(entry['at']) or '?'} {state}{entry['text']}" + (f" ({notes})" if notes else "")
    return out + " " + say("memory.note", until=last, day=asked) if later else out


def mark(item: Item, now: datetime) -> str:
    return " [archived]" if is_archived(item, now) else ""


def row_line(item: Item, now: datetime) -> str:
    last = item["log"][-1]["text"] if item["log"] else ""
    last = last if len(last) <= ROW_CHARS else last[:ROW_CHARS] + "..."
    return f"- {item['id']} [{item['state']}]{mark(item, now)} {day(item['updated'])} {item['title']} | {last}"


def search_lines(memory: Dict[str, Any], found: List[Item], now: datetime) -> List[str]:
    count = say("memory.fit_cut", n=len(found), shown=ROWS) if len(found) > ROWS else say("memory.fit", n=len(found))
    lines = [head_line(memory, now), count, *(row_line(item, now) for item in found[:ROWS])]
    if len(found) > ROWS:
        lines.append(say("memory.more.search", n=len(found) - ROWS))
    return lines


def item_lines(item: Item, now: datetime, whole: bool) -> List[str]:
    lines = [f"{item['id']} | {item['title']} | {item['kind']} | {item['state']} | domain: {', '.join(item['domain']) or '-'} | updated {day(item['updated'])}{mark(item, now)}"]
    for key in ("who", "waiting_on", "next", "basis", "where"):
        value = item[key]
        if value:
            lines.append(f"{key}: {', '.join(value) if isinstance(value, list) else value}")
    if day(item["last_good"]):
        lines.append(f"last good run: {day(item['last_good'])}")
    lines.append(f"links: {', '.join(item['links']) or '-'}")
    shown = item["log"] if whole else item["log"][-LAST:]
    lines.extend(sentence_line(entry) for entry in shown)
    if len(item["log"]) > len(shown):
        lines.append(say("memory.older", n=len(item["log"]) - len(shown)))
    return lines


def day_lines(item: Item, asked: str, now: datetime, whole: bool, alone: bool) -> List[str]:
    past, state, after = on_day(item, asked)
    lines = [f"- {item['id']}{mark(item, now)} {item['title']}: " + ((state or say("memory.no_state")) if past else say("memory.no_record"))]
    before, since = (len(past), len(after)) if whole else (4, 8) if alone else (2, 3)
    if len(past) > before:
        lines.append(say("memory.older", n=len(past) - before))
    lines.extend(sentence_line(entry, asked) for entry in past[max(0, len(past) - before):])
    if after:
        lines.append(say("memory.since"))
        lines.extend("  " + sentence_line(entry) for entry in after[max(0, len(after) - since):])
        if len(after) > since:
            lines.append(say("memory.later", n=len(after) - since))
    return lines


def show_lines(memory: Dict[str, Any], name: str, how: str, found: List[Item], now: datetime, asked: str = "", whole: bool = False) -> List[str]:
    lines = [head_line(memory, now)]
    found = ordered(found, now)
    kind = how if how in ("domain", "person") else "several"
    if asked:
        prefix = say(f"memory.{kind}", name=name) + " " if kind != "several" else ""
        lines.append(prefix + say("memory.state_at", day=asked))
        for item in found[:ROWS]:
            lines.extend(day_lines(item, asked, now, whole, len(found) == 1))
    elif len(found) == 1:
        lines.extend(item_lines(found[0], now, whole))
    else:
        lines.append(say(f"memory.list.{kind}", name=name, n=len(found)))
        lines.extend(row_line(item, now) for item in found[:ROWS])
    if len(found) > ROWS:
        lines.append(say(f"memory.more.{kind}", n=len(found) - ROWS, name=name))
    return lines


# --- the two commands -------------------------------------------------------------------------------------------------------------


def answer(lines: List[str], code: int = 0) -> Dict[str, Any]:
    return {"_text": "\n".join(lines), "exit_code": code}


def run_search(root: Path, words: List[str], now: Optional[datetime] = None, **filters: str) -> Dict[str, Any]:
    now = now or datetime.now().astimezone()
    try:
        memory = load(root, now)
    except NoMemory as error:
        return answer([str(error)], 1)
    found = search(memory["items"], words, now, **filters)
    return answer(search_lines(memory, found, now), 0 if found else 1)


def run_show(root: Path, name: str, at: Optional[str] = None, whole: bool = False, now: Optional[datetime] = None) -> Dict[str, Any]:
    now = now or datetime.now().astimezone()
    asked = day_of(at, now) if at is not None else ""
    try:
        memory = load(root, now)
    except NoMemory as error:
        return answer([str(error)], 1)
    how, found = find(memory["items"], name)
    name = clean(name)
    if not found:
        closest = alike(memory["items"], name)
        lines = [head_line(memory, now), say("memory.no_hit", name=name)]
        return answer(lines + ([say("memory.alike", names=", ".join(closest))] if closest else []), 1)
    return answer(show_lines(memory, name, how, found, now, asked, whole))
