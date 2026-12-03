"""What the person was away for, and one day of the super agent, made from its journal by code (super agent rework, step 21; DESIGN-memory sections 4 to 6). No model, no credits.

  Away(root, now=None)
      .seen(ack="")        the Super page is in front (the page says so once a minute, `/api/super/seen`). Keeps the time. The first sign after more than AWAY_AFTER seconds builds the block "while you were away".
                           `ack` is the `id` of a block the person has read: it goes. `{ok, away}`.
      .block()             the block of the last return, for `superbrain.talk` (None when there is none, or it was read). A page that asks for the talk before its first sign gets the block too (the gap is read from the last sign).
  block                    `{id, from, to, counts: {delivered, errors, waiting, pressed}, rows: [{at, task, kind, text, src}], more}`; `id` is the time of the last sign before the gap. The block of a return stays until `ack` or the next return.
                           `kind` of a row: `delivered`, `error`, `waiting`, `answered`, `reply` (a follow-up closed), `late`, `time`, `dropped`, `pressed` (the board pressed it for the person), `cleared` (a follow-up went with its task). `text` is the task's own words or the act,
                           up to 120 characters. `src` is `<day>:<n>`: the day file and the number of the line in it among the lines that could be read. Every row comes from one line of the journal; nothing is made up.
  day(root, day=None, lang=None, now=None)
      `{ok, day, days, counts: {super, you}, rows, more, diary}` for a day that has a journal file (today when `day` is None), `{ok: false, why: day | read}` otherwise.
      `rows`: `{at, by: super | you, task, act, result, cid?, undo?}` one for each press: what the board pressed (a `did` line chain; `result` is how it ended, `undone` when it was taken back), what the person pressed in the board (`pressed` lines, from the board's `acts` events with `by: page`),
      and the person's own undo and redo of a press (`undo_of`, `redo_of`). `undo` (only for a press that can still be taken back, cancelled while it is held, or repeated: the super agent's, and since 1.9.2 (F10) the person's own decisions, which the board holds and journals as `did` lines with `by: person`): `{can, due, via}` as `superundo.can_of` gives it. `counts` count the rows that ended `done`.
      `diary`: a few sentences from fixed templates (`super.diary.*` of the message tables, English or Chinese by `lang`, else the board's language).

The journal is read, never written, here (the `Away` file `seen.json` of the home keeps the last sign across a restart; it is written at most every SEEN_KEEP seconds).
"""

from __future__ import annotations

import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from core import messages

from . import superhome, superjournal, supernotes, superundo

AWAY_AFTER = 2 * 60 * 60  # seconds: the person was away when the page was not seen for longer than this
SEEN_FILE = "seen.json"
SEEN_KEEP = 5 * 60  # the last sign goes to the file this often (memory holds it exactly)
TEXT_CHARS = 120
MAX_ROWS = 40  # rows of the away block (the newest); `more` counts the others
MAX_DAY_ROWS = 500
MAX_UNDO = 200  # the newest rows that get an `undo`
MAX_DAYS = 7  # journal days an away block reads
DAY_FORM = re.compile(r"^\d{4}-\d{2}-\d{2}$")
NOTE_KIND = {"accept": "delivered", "error": "error", "stuck": "error", "answered": "answered", "loop-reply": "reply", "loop-done": "reply", "loop-late": "late", "loop-time": "time", "loop-dropped": "dropped", "cancelled": ""}
COUNT_OF = {"delivered": "delivered", "error": "errors", "waiting": "waiting", "pressed": "pressed"}
DIARY_NAME = 30  # characters of a task name in a diary sentence (the full sentences are `diary_full`, for the hover)
DIARY_TASKS = 3  # names a diary sentence lists before it says "+n"


def cut(text: Any) -> str:
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= TEXT_CHARS else flat[:TEXT_CHARS - 1].rstrip() + "…"


def cut_lines(text: Any) -> str:
    """The lines of a note's words (at most two), each cut as `cut` does, kept apart by a newline: the page shows the longest and puts the rest in its hover."""
    lines = [cut(one) for one in str(text or "").splitlines() if one.strip()][:2]
    return "\n".join(lines)


def _at(line: Dict[str, Any]) -> Optional[datetime]:
    return supernotes.when(line.get("at")) if line.get("at") else None


# --- away --------------------------------------------------------------------------------------------

def rows_between(root: Path, begin: datetime, end: datetime) -> Dict[str, Any]:
    """`{counts, rows, more}` of the journal lines after `begin` up to `end` (the lines of the days between, at most MAX_DAYS of them)."""
    first, last = superhome.local_day(begin), superhome.local_day(end)
    keys = [day for day in superjournal.days(root) if first <= day <= last][-MAX_DAYS:]
    counts = {name: 0 for name in COUNT_OF.values()}
    rows: List[Dict[str, Any]] = []
    for day in keys:
        lines = superjournal.read(root, day)["lines"]
        text_of: Dict[str, str] = {}
        for number, line in enumerate(lines):
            moment = _at(line)
            kind, task = line.get("kind"), str(line.get("task") or "")
            if kind == "did" and isinstance(line.get("cid"), str) and isinstance(line.get("text"), str) and line["cid"] not in text_of:
                text_of[line["cid"]] = line["text"]  # the words a send carried are on its first line, not on the end line
            if moment is None or not begin < moment <= end:
                continue
            row: Dict[str, Any] = {"at": str(line["at"]), "task": task, "kind": "", "text": "", "src": f"{day}:{number}"}
            if kind == "note":
                why = str(line.get("why") or "")
                row["kind"] = NOTE_KIND.get(why, "waiting")
                row["text"] = cut_lines(line.get("said"))  # for `late`: the whole minutes waited
            elif kind == "did" and line.get("state") == "done" and line.get("by") == "super":
                row["kind"], row["text"] = "pressed", cut(f"{line.get('act') or ''} {text_of.get(str(line.get('cid')), '')}".strip())
            elif kind == "loop" and line.get("state") in ("cleared", "dropped"):
                row["kind"], row["text"] = "cleared", cut(line.get("why"))
            if not row["kind"]:
                continue
            if row["kind"] in COUNT_OF:
                counts[COUNT_OF[row["kind"]]] += 1
            rows.append(row)
    rows.sort(key=lambda one: one["at"])
    return {"counts": counts, "rows": rows[-MAX_ROWS:], "more": max(0, len(rows) - MAX_ROWS)}


class Away:
    """The last time the Super page was seen, and the block of the last return."""

    def __init__(self, root: Path, now: Optional[Callable[[], datetime]] = None) -> None:
        self.root = Path(root)
        self.now = now or superhome.now
        self.lock = threading.RLock()
        self.last: Optional[datetime] = None
        self.kept: Optional[datetime] = None  # the time the file holds
        self.sign = ""  # the `from` of the gap that was built last (a block may be none: nothing happened)
        self.found: Optional[Dict[str, Any]] = None
        self._loaded = False

    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        value = superhome.read_json(self.root, SEEN_FILE).value
        moment = supernotes.when(value.get("at")) if isinstance(value, dict) and value.get("at") else None
        self.last = self.kept = moment

    def _build(self, begin: datetime, end: datetime) -> None:
        """The block of the gap `begin` to `end`, once for this `begin`."""
        stamp = supernotes.stamp(begin)
        if self.sign == stamp:
            return
        self.sign = stamp
        found = rows_between(self.root, begin, end)
        if not found["rows"]:
            self.found = None
            return
        self.found = {"id": stamp, "from": stamp, "to": supernotes.stamp(end), "counts": found["counts"], "rows": found["rows"], "more": found["more"]}

    def seen(self, ack: Any = "") -> Dict[str, Any]:
        """The page is in front now. Answers `{ok: true, away}` (the block of this return, or None)."""
        with self.lock:
            self._load()
            now = self.now().astimezone(timezone.utc)
            if isinstance(ack, str) and ack and self.found is not None and self.found["id"] == ack:
                self.found = None
            if self.last is not None and (now - self.last).total_seconds() > AWAY_AFTER:
                self._build(self.last, now)
            self.last = now
            if self.kept is None or (now - self.kept).total_seconds() >= SEEN_KEEP:
                if superhome.write_json(self.root, SEEN_FILE, {"at": supernotes.stamp(now)}).ok:
                    self.kept = now
            return {"ok": True, "away": self.found}

    def recent(self, seconds: float) -> bool:
        """The page was seen in the last `seconds` seconds."""
        with self.lock:
            self._load()
            return self.last is not None and (self.now().astimezone(timezone.utc) - self.last).total_seconds() <= seconds

    def block(self) -> Optional[Dict[str, Any]]:
        """The block of the last return, for the talk. Asked before the page's first sign, it is made from the gap since the last sign."""
        with self.lock:
            self._load()
            if self.found is None and self.last is not None:
                now = self.now().astimezone(timezone.utc)
                if (now - self.last).total_seconds() > AWAY_AFTER:
                    self._build(self.last, now)
            return self.found


# --- a day -------------------------------------------------------------------------------------------

def _mapped(state: str) -> str:
    return "running" if state == "start" else state


def press_rows(lines: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One row for each press in the lines of a day (see the head), in the order they began."""
    rows: List[Dict[str, Any]] = []
    by_cid: Dict[str, Dict[str, Any]] = {}
    for line in lines:
        kind = line.get("kind")
        base = {"at": str(line.get("at") or ""), "task": str(line.get("task") or "")}
        if kind == "pressed":
            row = dict(base, by="you", act=str(line.get("act") or ""), result=str(line.get("result") or "done"))
            if isinstance(line.get("cid"), str):
                row["cid"] = line["cid"]
            rows.append(row)
        elif kind == "did" and isinstance(line.get("cid"), str) and line["cid"]:
            cid, state = line["cid"], str(line.get("state") or "")
            row = by_cid.get(cid)
            if row is None:
                row = dict(base, by="super" if line.get("by") == "super" else "you", act=str(line.get("act") or ""), result="", cid=cid)
                for name in ("undo_of", "redo_of"):
                    if isinstance(line.get(name), str):
                        row[name] = line[name]
                by_cid[cid] = row
                rows.append(row)
            row["result"] = _mapped(state)
            if isinstance(line.get("why"), str) and line["why"] and state not in ("start", "done"):
                row["why"] = cut(line["why"])  # the reason a press ended as it did: the page shows it on hover
            target = by_cid.get(str(line.get("undo_of") or ""))
            if state == "done" and target is not None:
                target["result"] = "undone"
    return rows


def _say(lang: Optional[str], key: str, **values: Any) -> str:
    spoken = lang if lang in messages.LANGUAGES else messages.language()
    template = messages.table(spoken).get(key) or messages.table(messages.DEFAULT_LANGUAGE).get(key) or key
    try:
        return template.format(**values)
    except (KeyError, IndexError, ValueError):
        return template


def _names(lang: Optional[str], tasks: List[str], size: int = 0) -> str:
    seen = list(dict.fromkeys(tasks))
    comma = _say(lang, "list.comma")
    if size:
        seen = [one if len(one) <= size else one[:size - 1].rstrip() + "…" for one in seen]
    return comma.join(seen[:DIARY_TASKS]) + (f" +{len(seen) - DIARY_TASKS}" if len(seen) > DIARY_TASKS else "")


def diary(lines: List[Dict[str, Any]], rows: List[Dict[str, Any]], counts: Dict[str, int], today: bool, lang: Optional[str] = None, size: int = 0) -> List[str]:
    """The sentences of a day, from fixed templates (`super.diary.*`). Code counts; no model writes them."""
    when = _say(lang, "super.diary.when.today" if today else "super.diary.when.day")
    out = [_say(lang, "super.diary.pressed", when=when, n=counts["super"], m=counts["you"]) if counts["super"] + counts["you"] else _say(lang, "super.diary.quiet", when=when)]
    notes = [line for line in lines if line.get("kind") == "note"]
    delivered = [str(line.get("task") or "") for line in notes if line.get("why") == "accept"]
    failed = [str(line.get("task") or "") for line in notes if line.get("why") == "error"]
    taken = sum(1 for row in rows if row["by"] == "super" and row["result"] == "undone")
    closed = sum(1 for line in lines if line.get("kind") == "loop" and line.get("state") == "closed")
    home = sum(1 for line in lines if line.get("kind") == "home")
    turns = sum(1 for line in lines if line.get("kind") == "turn" and line.get("layer") == "super")
    if delivered:
        out.append(_say(lang, "super.diary.delivered", tasks=_names(lang, delivered, size)))
    if failed:
        out.append(_say(lang, "super.diary.errors", tasks=_names(lang, failed, size)))
    if taken:
        out.append(_say(lang, "super.diary.undone", n=taken))
    if closed:
        out.append(_say(lang, "super.diary.loops", n=closed))
    if home:
        out.append(_say(lang, "super.diary.home", n=home))
    if turns:
        out.append(_say(lang, "super.diary.turns", n=turns))
    return out


def day(root: Path, key: Any = None, lang: Optional[str] = None, now: Optional[datetime] = None) -> Dict[str, Any]:
    """One day of the super agent (see the head). `key`: `yyyy-mm-dd`, None for today; only a day that has a journal file (today always)."""
    today = superhome.local_day(now)
    wanted = key if isinstance(key, str) and key else today
    have = superjournal.days(root)
    if not DAY_FORM.match(wanted) or (wanted != today and wanted not in have):
        return {"ok": False, "why": "day"}
    found = superjournal.read(root, wanted)
    if found.get("problem") not in ("", "missing"):
        return {"ok": False, "why": "read"}
    lines = found["lines"]
    rows = press_rows(lines)
    counts = {"super": sum(1 for row in rows if row["by"] == "super" and row["result"] == "done"), "you": sum(1 for row in rows if row["by"] == "you" and row["result"] == "done")}
    for row in rows[-MAX_UNDO:]:
        if row["by"] in ("super", "you") and row.get("cid") and "undo_of" not in row and "redo_of" not in row and row["result"] in ("done", "held", "undone"):  # 1.9.2 (F10): a decision the person pressed is held and journaled like the agent's (`did` lines), so Today offers its cancel or Undo too
            can = superundo.can_of(superundo.trace(lines, row["cid"]))
            if can.get("can") != "none":
                row["undo"] = can
    return {"ok": True, "day": wanted, "days": sorted(set(have) | {today} if wanted == today else set(have)), "counts": counts, "rows": rows[-MAX_DAY_ROWS:], "more": max(0, len(rows) - MAX_DAY_ROWS),
            "diary": diary(lines, rows, counts, wanted == today, lang, DIARY_NAME), "diary_full": diary(lines, rows, counts, wanted == today, lang)}
