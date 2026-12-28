"""What the board says of the team folder: the block in Settings, and the Memory window (`/api/memory`, reads only). Every word and number is made here; the page draws it.

`memory(root, data)`: `{do: list, tab, state, month, kind, q, full}` -> `counts` (the rows in order, the number on each kind, what the words also match elsewhere), and with `full` (the window
opened, or Refresh: the file is read again) the head line and every item; `{do: one, id, at}` -> the item, or with `at` its state on that day. The order, the search, the day and the archive
are the ones of `core/memory.py`, so the window and the commands say the same.
"""

from __future__ import annotations

import os
import re
import socket
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core import memory as team_memory, messages, tasks, teamfolder, user

QUERY_CHARS = 200
STATE_LOOK = {"open": "waits", "in-progress": "working", "blocked": "failed", "done": "done"}
_READ: Dict[str, Tuple[str, Dict[str, Any], str]] = {}  # root -> (team folder, the memory as last read, when): a filter or a day asks this, not the drive


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, **values)


def day_words(value: str, now: datetime) -> str:
    """`2026-12-23...` as `23 Dec`; the year only when it is not this one."""
    day = team_memory.day(value)
    if not day:
        return ""
    year, month, number = (int(part) for part in day.split("-"))
    names = say("memorywin.months").split()
    if not 1 <= month <= len(names):
        return day
    return say("memorywin.day" if year == now.year else "memorywin.day.year", day=number, month=names[month - 1], year=year)


def when_words(value: str, now: datetime) -> str:
    """A stored time as this computer's clock: `14:12` today, `yesterday 18:10`, else the day and the time."""
    at = team_memory.stamp(value)
    if at.year == 1:
        return ""
    at = at.astimezone(now.tzinfo)
    clock = at.strftime("%H:%M")
    if at.date() == now.date():
        return clock
    if at.date() == now.date() - timedelta(days=1):
        return say("memorywin.yesterday", at=clock)
    return f"{day_words(at.date().isoformat(), now)} {clock}"


# --- Settings ---------------------------------------------------------------------------------------------------------------------


def team(root: Path, now: Optional[datetime] = None) -> Dict[str, Any]:
    """The block "Team folder". Local state only: the drive is not looked at."""
    now = now or datetime.now().astimezone()
    folder = teamfolder.remembered(root)
    found = teamfolder.read_state(root)
    mine = bool(folder) and found["filled_for"] == folder
    error = found["error"] if mine else ""
    if not folder:
        state, tip = ["quiet", say("settings.team.state.unset")], ""
    elif error:
        state, tip = ["failed", say("settings.team.state.error")], error
    else:
        state = ["working", say("settings.team.state.on")]
        tip = say("settings.team.as", person=found["person"] or user.who(root)["name"] or "someone", computer=socket.gethostname().split(".")[0] or "?")
    return {"path": folder, "state": state, "tip": tip, "tasks": str(len(found["keys"])) if mine else "0",
            "at": when_words(found["at"], now) if mine else "", "info": say("settings.team.what")}


# --- the Memory window: one item ----------------------------------------------------------------------------------------------------


def _short(person: str) -> str:
    return re.sub(r"-[0-9a-f]{4}$", "", person)  # the code of the person's own folder


def _own_task(root: Path, name: str) -> bool:
    return not name.startswith(".") and "/" not in name and "\\" not in name and bool(tasks.find(root, name))


def chip(root: Path, ident: str, url: str, own: Tuple[str, ...]) -> Dict[str, str]:
    """One source of a sentence, by the form of its id."""
    out = {"kind": "record", "words": ident, "tip": "", "url": url, "task": ""}
    task = re.fullmatch(r"task:([^/]+)/([^#]+)(#.*)?", ident)
    if task:
        person, name = task.group(1), task.group(2)
        mine = person in own
        here = mine and _own_task(root, name)
        out.update(kind="task", words=f"{_short(person)}/{name}", url="", task=name if here else "",
                   tip=say("memorywin.chip.own" if here else "memorywin.chip.own_gone" if mine else "memorywin.chip.task"))
        return out
    pull = re.fullmatch(r"pr[:/](.+?)/(\d+)(/.*)?", ident)
    if pull:
        out.update(kind="pull-request", words=f"pr:{pull.group(1)}/{pull.group(2)}")
    elif ident.startswith("commit:"):
        repo, _, commit = ident[7:].rpartition("/")
        out.update(kind="commit", words=f"{repo}@{commit}" if repo else commit)
    elif ident.startswith("run:"):
        out.update(kind="job-run", words=ident[4:])
    elif ident.startswith(("pipeline:", "release/", "build/")):
        out.update(kind="pipeline-run")
    elif ident.startswith("item:") or re.fullmatch(r"\d+(/\d+)?", ident):
        out.update(kind="work-item", words=ident if ident.startswith("item:") else "item:" + ident.split("/")[0])
    out["tip"] = say("memorywin.chip.commit_nolink") if out["kind"] == "commit" and not url else say(f"memorywin.chip.{out['kind']}")
    return out


def _mark(state: str) -> Optional[Dict[str, str]]:
    if not state:
        return None
    return {"cls": STATE_LOOK.get(state, "quiet"), "word": say(f"memorywin.state.{state}") if state in STATE_LOOK else state}


def _sentence(root: Path, entry: Dict[str, Any], own: Tuple[str, ...], now: datetime) -> Dict[str, Any]:
    chips: Dict[Tuple[str, str], Dict[str, str]] = {}
    for ident in entry["src"]:
        found = chip(root, ident, entry["urls"].get(ident, ""), own)
        kept = chips.setdefault((found["kind"], found["words"]), found)
        kept["url"] = kept["url"] or found["url"]
    return {"at": day_words(entry["at"], now) or "?", "mark": _mark(entry["state"]), "text": entry["text"], "chips": list(chips.values())}


def _sure(item: Dict[str, Any], now: datetime) -> Tuple[str, str]:
    """(mark, its hover). `checked` wins over `basis`."""
    if item["checked"] or item["basis"] == "checked":
        for entry in reversed(item["log"]):
            for ident in entry["src"]:
                kind = chip(Path("."), ident, "", ())["kind"] if not ident.startswith("task:") else "task"
                if kind not in ("task", "record"):
                    return "checked", say("memorywin.why.checked", source=say(f"memorywin.source.{kind}"), day=day_words(entry["at"], now) or "?")
        return "checked", say("memorywin.why.checked.bare")
    if item["basis"] == "agreed":
        return "agreed", say("memorywin.basis.agreed")
    if item["basis"] == "single":
        return "single", say("memorywin.basis.single")
    return "", ""


def drawn(root: Path, item: Dict[str, Any], own: Tuple[str, ...], now: datetime) -> Dict[str, Any]:
    basis, why = _sure(item, now)
    links = [f"{_short(link[5:].partition('/')[0])}/{link.partition('/')[2]}" if link.startswith("task:") and "/" in link else link for link in item["links"]]
    mark = _mark(item["state"]) or {"cls": "quiet", "word": ""}
    return {"id": item["id"], "kind": item["kind"], "title": item["title"] or item["id"], "cls": mark["cls"], "word": mark["word"], "updated": day_words(item["updated"], now),
            "month": team_memory.day(item["updated"])[:7], "who": item["who"], "basis": basis, "basis_word": say(f"memorywin.basis.{basis}") if basis else "", "why": why,
            "domain": item["domain"], "domain_tip": say("memorywin.domain_tip"), "where": item["where"], "links": links,
            "log": [_sentence(root, entry, own, now) for entry in reversed(item["log"])],
            "waiting": say("memorywin.waiting", who=item["waiting_on"]) if item["waiting_on"] else "", "next": say("memorywin.next", what=item["next"]) if item["next"] else ""}


def on_day(root: Path, item: Dict[str, Any], at: str, own: Tuple[str, ...], now: datetime) -> Dict[str, Any]:
    """The item at the end of a day (`harness memory show --at`): the last sentence by then, the state then, what was said since."""
    today = now.date().isoformat()
    asked = min(team_memory.day_of(at, now), today)
    past, state, after = team_memory.on_day(item, asked)
    out = {"day": asked, "max": today, "title": say("memorywin.on_day", day=day_words(asked, now)), "tip": say("memorywin.on_day.tip"), "state": None, "line": None,
           "since_title": say("memorywin.since"), "since_n": str(len(after)), "since": [_sentence(root, entry, own, now) for entry in after], "since_none": say("memorywin.since.none"), "none": "", "first": None}
    if not past:
        first = after[0] if after else None
        return dict(out, none=say("memorywin.no_entry", day=day_words(asked, now)),
                    first={"words": say("memorywin.first", day=day_words(first["at"], now)), "day": team_memory.day(first["at"])} if first else None)
    return dict(out, state=_mark(state), line=dict(_sentence(root, past[-1], own, now), mark=None))


# --- the Memory window: the lists --------------------------------------------------------------------------------------------------


def _counts(items: List[Dict[str, Any]], tab: str, state: str, month: str, kind: str, q: str, now: datetime) -> Dict[str, Any]:
    old = tab == "archive"
    words = q.split()
    found = team_memory.search(items, words, now, state="" if old else state)
    if not words:
        found = sorted(found, key=lambda item: team_memory.stamp(item["updated"]), reverse=True)  # nothing asked: by date alone, as a log reads
    here = [item for item in found if team_memory.is_archived(item, now) == old]
    view = [item for item in here if not (old and month) or team_memory.day(item["updated"])[:7] == month]
    kinds = [{"key": key, "name": say(f"memorywin.kind.{key or 'all'}"), "n": str(sum(1 for item in view if not key or item["kind"] == key))} for key in ("", *team_memory.KINDS)]
    more = None
    if words and not old:
        n = sum(1 for item in team_memory.search(items, words, now) if team_memory.is_archived(item, now))
        more = {"words": say("memorywin.more.archive", n=n), "to": "archive"} if n else None
    elif words and month:
        n = sum(1 for item in here if team_memory.day(item["updated"])[:7] != month and (not kind or item["kind"] == kind))
        more = {"words": say("memorywin.more.months", n=n), "to": "months"} if n else None
    return {"ids": [item["id"] for item in view if not kind or item["kind"] == kind], "kinds": kinds, "more": more}


def _items_words(n: int) -> str:
    return say("memorywin.items.one" if n == 1 else "memorywin.items", n=n)


def _error(folder: str) -> str:
    """The system's own words on why the shared file cannot be read, else its path."""
    path = team_memory.shared_path(folder)
    try:
        os.stat(str(path.parent.parent))
        with open(str(path), "rb") as handle:
            handle.read(1)
    except OSError as error:
        return f"{type(error).__name__}: {error}"
    return str(path)


def memory(root: Path, data: Dict[str, Any], now: Optional[datetime] = None) -> Dict[str, Any]:
    now = now or datetime.now().astimezone()
    folder = teamfolder.remembered(root)
    if not folder:
        return {"off": say("memory.no_folder")}
    do = str(data.get("do") or "list")
    if do not in ("list", "one"):
        raise ValueError(say("serve.refused.request"))
    full = do == "list" and data.get("full") is not False
    key = str(root)
    kept = _READ.get(key)
    head = {"read": say("memorywin.read", at=now.strftime("%H:%M")), "read_tip": say("memorywin.read.tip")}
    if full or not kept or kept[0] != folder:
        try:
            loaded = team_memory.load(root, now)
        except team_memory.NoMemory as error:
            _READ.pop(key, None)
            if error.why == "hash":
                return {"head": head, "syncing": say("memorywin.syncing")}
            if error.why == "missing" and Path(folder).expanduser().is_dir():
                return {"head": head, "empty": {"words": say("memorywin.empty"), "sub": say("memorywin.empty.sub")}}
            return {"head": head, "error": {"words": say("memorywin.error"), "why": _error(folder)}}
        unique: Dict[str, Dict[str, Any]] = {}
        for item in loaded["items"]:
            unique.setdefault(item["id"], item)
        loaded["items"] = list(unique.values())
        kept = _READ[key] = (folder, loaded, head["read"])
    loaded = kept[1]
    items = loaded["items"]
    mine = teamfolder.read_state(root)
    own = tuple(filter(None, (mine["folder"], mine["person"])))  # a record names the person, with or without the code of their folder
    if do == "one":
        item = next((one for one in items if one["id"] == str(data.get("id") or "")), None)
        if item is None:
            return {"gone": say("memorywin.gone")}
        at = str(data.get("at") or "")
        return {"day": on_day(root, item, at, own, now)} if at else {"item": drawn(root, item, own, now)}
    tab = "archive" if data.get("tab") == "archive" else "items"
    state, kind = str(data.get("state") or ""), str(data.get("kind") or "")
    month = str(data.get("month") or "")
    out: Dict[str, Any] = {"counts": _counts(items, tab, state if state in team_memory.STATES else "", month if re.fullmatch(r"\d{4}-\d{2}", month) else "",
                                             kind if kind in team_memory.KINDS else "", str(data.get("q") or "")[:QUERY_CHARS], now)}
    if not full:
        return out
    ordered = team_memory.ordered(items, now)
    old = [item for item in ordered if team_memory.is_archived(item, now)]
    new = [item for item in ordered if not team_memory.is_archived(item, now)]
    published = str(loaded["head"].get("published_at") or "")
    head.update(published=say("memorywin.published", at=when_words(published, now)), published_tip=say("memorywin.published.tip"),
                by=team_memory.clean(loaded["head"].get("by")) or "?", items_tip=say("memorywin.items.tip"), archive_tip=say("memorywin.archive.tip"))
    stale = []
    if loaded["source"] == "local":
        stale.append(say("memorywin.stale", at=when_words(published, now), why=say(f"memorywin.stale.{loaded['why']}")))
    if loaded["skipped"]:
        stale.append(say("memory.skipped", n=loaded["skipped"]))
    months = sorted({team_memory.day(item["updated"])[:7] for item in old}, reverse=True)
    out.update(head=head, stale=" ".join(stale), bare="" if items else say("memorywin.bare"),
               items=[drawn(root, item, own, now) for item in new], count=_items_words(len(new)),
               states=[{"key": key, "name": say(f"memorywin.state.{key or 'any'}")} for key in ("", *team_memory.STATES)],
               archive={"items": [drawn(root, item, own, now) for item in old], "count": _items_words(len(old)),
                        "months": [{"id": value, "name": value or say("memorywin.months.all")} for value in ("", *months)]})
    return out
