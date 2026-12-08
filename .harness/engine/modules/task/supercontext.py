"""What the super agent's chat is given about its home, and when (super agent rework, delivery 2; DESIGN-memory sections 0, 1, 2 and 4).

  new chat    one chat a local day, as before. In the same day a new chat also starts when the last turn ended more than NEW_CHAT_IDLE seconds ago AND the chat has NEW_CHAT_TURNS turns or more (`new_chat_due`).
              The first turn of a new chat carries the stable block and the last RECENT exchanges (`recent_text`).
  stable      the house rules (without the code's comment lines), the memory index, the names of the skills in the home, the names the person uses (`supernames`), the New task options a `new` proposal may preset (`new_options`, 1.9.18) and the open follow-ups (`superloops`, a few lines at the end). `stable_text` makes it, `fingerprint` hashes it
              WITHOUT the follow-ups: they change at every send and every reply, and a chat that goes on has them in its own talk; a new chat (a new day) gets the block whole.
              It goes in the first turn of a chat, and again only when its fingerprint is not the one kept in `super.json` (`stable`): the agent changed its home, the person edited a file, an undo, a restore, a name came or went.
              Every turn kind may carry it (a report needs the report rules; a stop summary the rules of answering); only an `ask` and a `redo` turn may change the home, and the heading says so (one heading for all kinds, so the fingerprint does not move with the kind).
  gone        a fact whose text names an ARCHIVED task is taken away and the person is told (`drop_gone`, one line with the undo); one that names a closed task is marked "(task closed)" in the index (`marked`, also the fallback). The tasks seen open are kept in `.harness/runtime/super-tasks.json` (the board has no list of archived tasks).
  lines       centre lines made by code, no model: `hand_lines` (a file of the home was changed outside the board: "you edited ..."; the old text is kept so the page can offer "restore to what it last wrote"),
              `name_line` (a name was noted, with its undo), `review_line` (a rule or a fact is due for a look: Keep / Drop).
  learned     `learned(root, data)` is `/api/super/learned`: the ops of `supermemory.learned` and `restore-written {file}`, `keep {item}`, `unname {ref}`, `trust-names`; `list` also carries `routines` (delivery 3: `superlearn.shown`), `names`, `since` and `used` counts (`listing_extras`). The ops `routine` and `routine-go` need the board and are served by `superlearn.use` and `superlearn.go`.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from core import messages, state
from core.paths import runtime_dir

from . import superact, superhome, superjournal, superlearn, superloops, supermemory, supernames, superskills, superview

NEW_CHAT_IDLE = 5 * 60  # seconds without a turn after which a long chat is not continued
NEW_CHAT_TURNS = 20  # turns a chat has before it can be left
RECENT = 3  # exchanges a new chat's first turn carries
RECENT_YOU, RECENT_AGENT = 300, 600  # characters of each side of an exchange
STABLE_CHARS = 6000
LOOPS_MARK = "\nOpen follow-ups"  # the part of the block that lists the open loops; the fingerprint stops here
LOOPS_LINES = 5  # loops listed; the rest is one line of count
LOOP_TASK_CHARS = 60
LINES_KEPT = 30  # centre lines of one day that are kept
HAND_DIR = "memory/archive/hand"  # the text a file had before an outside change (code-owned, not fingerprinted)
SEEN_FILE = "super-tasks.json"  # in `.harness/runtime/`
SEEN_MAX = 500
MARK_ARCHIVED, MARK_CLOSED = "(task archived)", "(task closed)"
EMPTY_NOW = "Your home is empty now: no house rules, no memory, no names."


# --- when a chat is new -------------------------------------------------------------------------------

def new_chat_due(rec: Dict[str, Any], moment: Optional[float] = None) -> bool:
    """The chat of `rec` is left now: the last turn ended more than NEW_CHAT_IDLE seconds ago and the chat has NEW_CHAT_TURNS turns or more. A turn that has not ended is never left behind."""
    exchanges = [item for item in rec.get("exchanges") or [] if isinstance(item, dict)]
    if not rec.get("chat") or not exchanges:
        return False
    last = exchanges[-1]
    ended = last.get("end_ts")
    if not last.get("end") or not isinstance(ended, (int, float)) or isinstance(ended, bool):
        return False
    if (moment if moment is not None else time.time()) - float(ended) <= NEW_CHAT_IDLE:
        return False
    return sum(1 for item in exchanges if item.get("chat", rec["chat"]) == rec["chat"]) >= NEW_CHAT_TURNS


def _plain(text: Any, size: int) -> str:
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= size else flat[:size - 1].rstrip() + "…"


def recent_text(exchanges: List[Dict[str, Any]]) -> str:
    """The last RECENT exchanges that were answered, as words: the person's, and the answer's text (blocks cut out). Empty when there are none."""
    done = [item for item in exchanges if isinstance(item, dict) and item.get("end") == "complete" and item.get("kind") != "stop" and isinstance(item.get("you"), str) and item.get("agent")]
    lines: List[str] = []
    for item in done[-RECENT:]:
        answer = superact.split(supermemory.split(str(item["agent"]))[0])[0]
        lines.append("Person: " + _plain(item["you"], RECENT_YOU))
        lines.append("You: " + _plain(answer, RECENT_AGENT))
    return ("The last " + (f"{len(lines) // 2} exchanges" if len(lines) > 2 else "exchange") + " of the chat before this one:\n" + "\n".join(lines)) if lines else ""


# --- tasks ---------------------------------------------------------------------------------------------

def task_sets(found: Any) -> Tuple[Set[str], Set[str]]:
    """`(open, closed)`: the names of the board's open and closed tasks."""
    rows = found.get("rows") if isinstance(found, dict) else None
    open_, closed = set(), set()
    for row in rows or []:
        if isinstance(row, dict) and row.get("task"):
            (open_ if row.get("status") == "open" else closed if row.get("status") == "closed" else set()).add(superview.name_of(row))
    return open_, closed


def remember_tasks(root: Path, open_tasks: Set[str]) -> Set[str]:
    """Add the open tasks to the tasks seen and return all of them (a task seen and not on the board any more is archived)."""
    path = runtime_dir(Path(root)) / SEEN_FILE
    try:
        found = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        found = None
    seen = [str(one) for one in found.get("seen") or []] if isinstance(found, dict) and isinstance(found.get("seen"), list) else []
    fresh = [name for name in sorted(open_tasks) if name not in seen]
    if fresh:
        seen = (seen + fresh)[-SEEN_MAX:]
        try:
            state.atomic_write(path, {"seen": seen})
        except OSError:
            pass
    return set(seen)


def gone_name(text: str, open_tasks: Set[str], closed: Set[str], seen: Set[str]) -> str:
    """The name of the first task in `text` that is not open (a closed one first; a name counts as a whole word: names have `-`, `_` and `.`), or an empty string."""
    for name in sorted(closed | seen, key=len, reverse=True):
        if name in open_tasks or not name:
            continue
        if re.search(r"(?<![\w.-])" + re.escape(name) + r"(?![\w-])", text):
            return name
    return ""


def marked(text: str, open_tasks: Set[str], closed: Set[str], seen: Set[str]) -> str:
    """`text` followed by "(task archived)" or "(task closed)" when it names a task that is not open."""
    name = gone_name(text, open_tasks, closed, seen)
    return f"{text} {MARK_CLOSED if name in closed else MARK_ARCHIVED}" if name else text


def drop_gone(root: Path, open_tasks: Set[str], closed: Set[str], seen: Set[str]) -> List[Dict[str, Any]]:
    """GOAL 7 (the person, 2026-12-01): a fact that names an ARCHIVED task is taken away and the person is told, one centre line with the undo (the fact stays in the archive). A closed task is still on the board: its fact stays, marked.
    Returns the lines; a fact that cannot be taken away stays and keeps its mark. A helper: whatever fails here leaves the memory as it was."""
    lines: List[Dict[str, Any]] = []
    try:
        work = supermemory.Work(Path(root))
        for fid in work.ids("fact"):
            text = supermemory.text_of(work.get(fid), fid)
            name = gone_name(text, open_tasks, closed, seen)
            if not name or name in closed:
                continue
            done = supermemory.remove(root, fid, via="tidy", why="task archived")
            if done.get("ok"):
                lines.append(superlearn.home_line(root, "tidy", done["change"], text=_say("super.line.gone", task=name, text=_plain(text, 120))))
    except Exception:  # noqa: BLE001 - a helper
        pass
    return lines


# --- the stable block -------------------------------------------------------------------------------------

def loops_text(root: Path) -> str:
    """The open loops as the tail of the stable block: one line each (task, what it waits for, since when), LOOPS_LINES at most; empty when there are none."""
    found = superloops.open_items(root)
    if not found:
        return ""
    lines = []
    for one in found[:LOOPS_LINES]:
        what = {"reply": "its reply", "done": "it to finish"}.get(one["wait"], "the time " + one["due"][:16].replace("T", " "))
        lines.append(f"- {_plain(one['task'], LOOP_TASK_CHARS)}: waits for {what}, since {one['opened'][:16].replace('T', ' ')} UTC")
    if len(found) > LOOPS_LINES:
        lines.append(f"- (+{len(found) - LOOPS_LINES} more)")
    return LOOPS_MARK + " (loops you keep for the person):\n" + "\n".join(lines)


OPTIONS_EACH = 30  # names of one kind in the New task options line


def new_options(root: Path) -> str:
    """1.9.18: what a `new` proposal may preset that the digest does not say: the knowledge base domains, the connections a new task may open for writes, the ticket types.
    `\nNew task options: ...` (empty when there is none). A helper: what cannot be read is left out."""
    from core import toolpacks

    from . import intake, taskdesk

    parts = []
    for label, read in (("knowledge base domains", lambda: intake.kb_domains(root)),
                        ("connections it may open for writes", lambda: [str(one.get("name")) for one in taskdesk.allow_view(root, {}).get("all") or [] if isinstance(one, dict) and one.get("name") and not one.get("why")]),
                        ("ticket types", lambda: [str(one.get("type")) for one in toolpacks.link_types(root) if one.get("type")])):
        try:
            names = [one for one in read() if isinstance(one, str) and one][:OPTIONS_EACH]
        except Exception:  # noqa: BLE001 - a helper
            names = []
        if names:
            parts.append(f"{label}: " + ", ".join(names))
    return "\nNew task options: " + "; ".join(parts) if parts else ""


def stable_text(root: Path, open_tasks: Set[str], closed: Set[str], seen: Set[str]) -> str:
    """The stable block (see the head); empty when the home has nothing. The same text for every turn kind, so its fingerprint does not move with the kind."""
    root = Path(root)
    try:
        rules = superhome.read_text(root, "INSTRUCTIONS.md").value
        memory = superhome.read_text(root, "MEMORY.md").value
        work = supermemory.Work(root)
        facts = {fid: supermemory.text_of(work.get(fid), fid) for fid in work.ids("fact")}
        names = supernames.shown(root)
        skills = [one["name"] for one in superskills.listing(root) if one.get("source") == "home"]
    except Exception:  # noqa: BLE001 - a helper
        return ""
    lines = [one for one in (rules or "").split("\n") if one.strip() and not supermemory.COMMENT.match(one)]
    index = []
    for one in (memory or "").split("\n"):
        found = re.match(r"^- \[(fact-\d{4})\]", one)
        if found:
            full = facts.get(found.group(1)) or one
            tagged = marked(full, open_tasks, closed, seen)
            index.append(one.rstrip() + tagged[len(full):])
    tail = new_options(root) + loops_text(root)  # cut last: the options and the loops have their own room in STABLE_CHARS
    if not lines and not index and not skills and not names:
        return tail.lstrip("\n")
    body = "Your home (change it only with a <harness-home> block, in a turn of the person's words or a correction):"
    if lines:
        body += "\nHouse rules:\n" + "\n".join(lines)
    if index:
        body += "\nMemory:\n" + "\n".join(index)
    if skills:
        body += "\nSkills in your home: " + ", ".join(skills)
    if names:
        body += "\nNames the person uses: " + "; ".join(f"'{ref}' = {task}" for ref, task in names.items())
    room = STABLE_CHARS - len(tail)
    return (body if len(body) <= room else body[:room - 1] + "…") + tail


def fingerprint(text: str) -> str:
    """The hash of the block without its follow-ups (see the head): a loop that opens or closes does not make the chat be told its home again."""
    text = ("\n" + text).split(LOOPS_MARK, 1)[0].strip("\n")  # a block of loops only starts at the mark
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16] if text else ""


def due_text(text: str, last: str, fresh: bool) -> str:
    """What the turn carries of the stable block: the block when the chat is new or it changed; a one-line note when it became empty; else nothing."""
    now = fingerprint(text)
    if fresh:
        return text
    if now == last:
        return ""
    return text or EMPTY_NOW


# --- centre lines --------------------------------------------------------------------------------------

def _say(key: str, **values: Any) -> str:
    try:
        return messages.text(key, **values)
    except Exception:  # noqa: BLE001
        return key


def _line(kind: str, **fields: Any) -> Dict[str, Any]:
    return {"id": "l-" + uuid.uuid4().hex[:8], "kind": kind, "at": state_now(), **fields}


def state_now() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")


def _safe(rel: str) -> str:
    return rel.replace("/", "__")


def hand_lines(root: Path) -> List[Dict[str, Any]]:
    """Look at what changed in the home outside the board (`superhome.changes`) and take it as known (`accept`). One line for each free-zone file, one for `names.json` and the other files the board acts on,
    one for a home copied in. The text a changed or removed free-zone file had is kept before the accept, for `restore-written`. Nothing is changed when the home cannot be used or the accept fails (the lines then come again)."""
    root = Path(root)
    try:
        found = superhome.changes(root)
        if found.get("blocked") or (not found.get("items") and not found.get("adopted")):
            return []
        lines: List[Dict[str, Any]] = []
        if found.get("adopted"):
            lines.append(_line("edit", file="", what="adopted", acts=True, text=_say("super.line.edit.adopted"), trust={"op": "trust-names"} if superhome.path(root, supernames.FILE) is not None and superhome.path(root, supernames.FILE).is_file() else None))
        for one in found.get("items") or []:
            rel, kind = str(one["path"]), one["kind"]
            if kind == "free":
                if one.get("old") is not None and one["what"] in ("changed", "gone"):
                    superhome.write_text(root, f"{HAND_DIR}/{_safe(rel)}.txt", one["old"])
                lines.append(_line("edit", file=rel, what=one["what"], acts=False, can=one.get("old") is not None and one["what"] in ("changed", "gone"), text=_say("super.line.edit", file=rel)))
            elif kind == "acts" and not found.get("adopted"):
                lines.append(_line("edit", file=rel, what=one["what"], acts=True, text=_say("super.line.edit.acts", file=rel), trust={"op": "trust-names"} if rel == supernames.FILE and one["what"] != "gone" else None))
        if not superhome.accept(root).ok:
            return []
        return lines
    except Exception:  # noqa: BLE001 - a helper
        return []


def name_line(ref: str, task: str) -> Dict[str, Any]:
    return _line("name", ref=ref, task=task, text=_say("super.line.name", ref=ref, task=task), undo={"op": "unname", "ref": ref})


def review_line(root: Path, today: str) -> Optional[Dict[str, Any]]:
    """One line for the oldest rule or fact that is due for a look (see `supermemory.due_reviews`), or None."""
    due = supermemory.due_reviews(root, today)
    if not due:
        return None
    one = due[0]
    return _line("review", item=one["item"], shelf=one["shelf"], said=one["text"], review=one["review"], text=_say("super.line.review", text=_plain(one["text"], 120)),
                 keep={"op": "keep", "item": one["item"]}, drop={"op": "delete", "item": one["item"]})


def shown_lines(root: Path, lines: List[Dict[str, Any]], today: str = "") -> List[Dict[str, Any]]:
    """The lines of the day as the page gets them, with what is true now: `edit` has `can` (restore-written is possible, `restore` is its op) and `trust` only while the names file is not trusted;
    `name` has `live` (the name is still in the file) and `undo` only then; `review` has `open` (the item is still there and still due on `today`, the board's day) and its two ops only then."""
    out: List[Dict[str, Any]] = []
    today = today or superhome.local_day()
    for one in lines:
        if not isinstance(one, dict) or not isinstance(one.get("id"), str):
            continue
        line = dict(one)
        try:
            if line.get("kind") == "edit":
                rel = str(line.get("file") or "")
                old = superhome.read_text(root, f"{HAND_DIR}/{_safe(rel)}.txt").value if rel and superhome.zone(rel) == "free" else None
                now = superhome.read_text(root, rel).value if rel and superhome.zone(rel) == "free" else None
                line["can"] = isinstance(old, str) and old != now
                line["restore"] = {"op": "restore-written", "file": rel} if line["can"] else None
                if line.get("trust"):
                    line["trust"] = None if supernames.trusted(root) else line["trust"]
            elif line.get("kind") == "name":
                live = supernames.read(root)["names"].get(str(line.get("ref"))) or {}
                line["live"] = live.get("task") == line.get("task")
                line["undo"] = line.get("undo") if line["live"] else None
            elif line.get("kind") in ("learn", "routine"):  # delivery 3: a change the board made from habit or tidy, and a routine card or what it did (`superlearn`)
                line = superlearn.shown_line(root, line, today)
            elif line.get("kind") == "review":
                review = supermemory.review_of(root, line.get("item"))
                line["open"] = bool(review) and review <= today
                if not line["open"]:
                    line["keep"] = line["drop"] = None
        except Exception:  # noqa: BLE001 - a helper
            pass
        out.append(line)
    return out


# --- the ops of the page -----------------------------------------------------------------------------------

def restore_written(root: Path, file: Any) -> Dict[str, Any]:
    """Put a free-zone file back to the text it had before the outside change (the copy `hand_lines` kept). `{ok: true, file}` or a refusal."""
    root = Path(root)
    rel = superhome.clean(file)
    if rel is None or superhome.zone(rel) != "free":
        return supermemory.refuse("path")
    try:
        with superhome.lock(root):
            old = superhome.read_text(root, f"{HAND_DIR}/{_safe(rel)}.txt").value
            if not isinstance(old, str):
                return supermemory.refuse("version")
            if superhome.read_text(root, rel).value == old:
                return supermemory.refuse("same")
            if not superhome.write_text(root, rel, old).ok:
                return supermemory.refuse("failed")
            if rel.startswith("memory/fact-"):
                supermemory.index(root)
            superjournal.append(root, "home", via="restore-written", ops=f"restore {rel}")
            return {"ok": True, "file": rel}
    except TimeoutError:
        return supermemory.refuse("home")


def listing_extras(root: Path, done: Dict[str, Any]) -> Dict[str, Any]:
    """What `list` carries besides the shelves: `names` (the names the person uses: `{ref, task, picked, since, live}`; `trusted` says whether the file is the one code wrote), `since` (the day the home was made: "followed you N days")
    and `used` filled in on the items where code counts it (a counted rule, a routine). Never raises."""
    out: Dict[str, Any] = {"names": [], "names_trusted": True, "since": ""}
    try:
        found = supernames.read(root)
        out["names"] = [{"ref": ref, "task": one["task"], "picked": one["picked"], "since": one["since"]} for ref, one in found["names"].items()]
        out["names_trusted"] = bool(found["trusted"])
        out["since"] = str(superhome.status(root).get("born") or "")
        uses = superlearn.uses_of(root)
        for items in (done.get("shelves") or {}).values():
            for one in items:
                if isinstance(one, dict) and str(one.get("id")) in uses and (one.get("shelf") == "skill" or str(one.get("tag") or "").startswith("send:")):
                    one["used"] = uses[str(one["id"])]
    except Exception:  # noqa: BLE001 - a helper
        pass
    return out


def learned(root: Path, data: Any, day: str = "") -> Dict[str, Any]:
    """`/api/super/learned`: the ops of `supermemory.learned` (`list` also gives `routines`), and `restore-written {file}`, `keep {item}`, `unname {ref}`, `trust-names`. The routine ops need the board (`superlearn.use`, `superlearn.go`). Never raises."""
    root = Path(root)
    data = data if isinstance(data, dict) else {}
    op = data.get("op")
    try:
        if op == "restore-written":
            return restore_written(root, data.get("file"))
        if op == "keep":
            return supermemory.keep(root, data.get("item"), day)
        if op == "unname":
            found = supernames.unname(root, data.get("ref"))
            return found if found.get("ok") else supermemory.refuse("gone" if found.get("why") == "gone" else "failed")
        if op == "trust-names":
            found = supernames.trust(root)
            return found if found.get("ok") else supermemory.refuse("failed")
        done = supermemory.learned(root, data, day)
        if done.get("ok"):
            if op == "list":
                done["routines"] = superlearn.shown(root, day)
                done.update(listing_extras(root, done))
            elif op == "delete":
                superlearn.mark_removed(root, data.get("item"))  # the sequence of a routine the person removes is never counted again
            elif op in ("undo", "redo", "restore"):  # anything that brings an item back: a routine whose SKILL.md is back is live again (no removed mark)
                superlearn.sync_flags(root)
        return done
    except Exception:  # noqa: BLE001 - the page shows the refusal
        return supermemory.refuse("failed")
