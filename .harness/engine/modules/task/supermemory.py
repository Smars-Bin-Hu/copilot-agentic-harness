"""The super agent changes its own home (super agent rework, delivery 2; design sections 8 and 12, DESIGN-memory sections 0, 2 and 3).

The agent has no write tool. It ends an answer of an `ask` or a `redo` turn with one block, and the board checks and writes it:

  <harness-home>{"say": "<up to 80 characters>", "ops": [<op>, ...]}</harness-home>
  op  {"op": "add", "shelf": "rule", "when": "always|report|answer|send:<kind>", "text": "..."}
      {"op": "add", "shelf": "fact", "text": "..."}
      {"op": "add", "shelf": "skill", "name": "<skill-name>", "text": "<SKILL.md as a whole>"}
      {"op": "set", "id": "R3", "when": "report", "text": "..."}            `when` and `text` are both optional on a rule (one of them at least must change)
      {"op": "set", "id": "fact-0007", "text": "..."}
      {"op": "set", "id": "<name>/SKILL.md" | "send-<kind>/template.md", "text": "..."}
      {"op": "drop", "id": "R3" | "fact-0007" | "<name>/SKILL.md"}

Ids: rules `R<n>`, facts `fact-<4 digits>`, skills `<name>/<SKILL.md|template.md>`. A tag may be given as its key or as its label in either language. At most 5 ops in a block.

  split(text)              `(shown, block)`: the text without any block, and the last block: None (no block), `{"say", "ops"}`, or `{"bad": code}`. One pass with `find`; a block over MAX_BLOCK is bad; nothing raises.
  apply(root, ...)         checks each op, stores the old version of each item it touches in `memory/archive/`, writes through `superhome` (lock, atomic), keeps the change as `memory/archive/changes/H<n>.json`, writes one `home` line
                           in the journal and makes `MEMORY.md` again. A bad op is one dropped op (with a code), never an error. Only the turn kinds `ask` and `redo` may change the home; any other kind writes nothing.
  change_op(root, id, op)  `undo` puts each item of the change back to what it was before (an added one is removed), `redo` writes the change again; no model call. Refused (`changed`) when an item was changed since.
  restore, remove          the person's own: an old version of one item, or the item taken away.
  learned(root, data)      `/api/super/learned`: `list`, `undo`, `redo`, `restore`, `delete`.
  public(root, home)       what `talk` shows of the change an answer made: `{change, say, counts: {set, add, drop}, skipped, items, state}`. The counts are worked out from what was written, never from the agent's `say`.
  home_text, redo_request  `home_text`: the house rules and the memory index (a turn now carries `supercontext.stable_text`, which also has the skills and the names); `redo_request`: the change to correct and the person's words.
  due_reviews, keep        the rules and facts whose review date has come; `keep` pushes it 90 days (`supercontext.learned` routes the op).

The free zone only: `INSTRUCTIONS.md`, `memory/fact-*.md`, `skills/<name>/SKILL.md`, `skills/<name>/template.md`. Anything else (`names.json`, `loops.json`, the journal, `steps.json`, `settings.json`, `home.json`, `orders.md`) is dropped (`path`).
Every text has the home folder name replaced (`redact.home`). The comment under a rule and the header of a fact are written by code. Limits: a rule 200 characters (40 rules, 2000 characters together), a fact 200 (40), a skill 1500, a template 3000 (20 new skills);
each item keeps its last 5 versions for 90 days; the last 200 changes are kept.
"""

from __future__ import annotations

import json
import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core import messages, redact

from . import superact, superhome, superjournal, superskills

KINDS = ("ask", "redo", "learn")  # the turn kinds that may change the home (`learn`: the daily tidy, `superlearn`)
OPEN, CLOSE = "<harness-home>", "</harness-home>"
MAX_BLOCK = 20000
MAX_OPS = 5
MAX_SAY = 80
MAX_WORDS = 300
LIMITS = {"rule": 200, "fact": 200, "SKILL.md": 1500, "template.md": 3000}
MAX_RULES, MAX_RULE_CHARS, MAX_FACTS, MAX_SKILLS = 40, 2000, 40, 20
REVIEW_DAYS = 30
KEEP_REVIEW_DAYS = 90  # what "keep" adds to the review date of a rule or a fact
KEEP_VERSIONS, KEEP_DAYS, KEEP_CHANGES = 5, 90, 200
INDEX_CHARS = 80
HOME_TEXT = 6000  # characters of the home as it goes into a turn
SHELVES = ("rule", "fact", "skill")
BASE_TAGS = ("always", "report", "answer")
ARCHIVE = "memory/archive"
CHANGES = "memory/archive/changes"
FORBIDDEN = ("names.json", "loops.json", "steps.json", "settings.json", "home.json", "orders.md", "journal", "memory/archive", "archive/")
RULE_LINE = re.compile(r"^- \[(R\d{1,6})\] (?:〔([^〕\n]{1,60})〕)?(.*)$")
COMMENT = re.compile(r"^\s+<!--.*-->\s*$")
RULE_ID = re.compile(r"^R\d{1,6}$")
FACT_ID = re.compile(r"^fact-\d{4}$")
FACT_FILE = re.compile(r"^fact-(\d{4})\.md$")
CHANGE_ID = re.compile(r"^H\d{1,6}$")
ARCHIVED = re.compile(r"^(?P<safe>.+)\.v(?P<n>\d+)\.(?P<day>\d{8})\.txt$")
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


WHY = {
    "bad": "super.home.why.bad",
    "big": "super.home.why.big",
    "kind": "super.home.why.kind",
    "op": "super.home.why.op",
    "shelf": "super.home.why.shelf",
    "id": "super.home.why.id",
    "path": "super.home.why.path",
    "empty": "super.home.why.empty",
    "long": "super.home.why.long",
    "tag": "super.home.why.tag",
    "name": "super.home.why.name",
    "exists": "super.home.why.exists",
    "full": "super.home.why.full",
    "same": "super.home.why.same",
    "dup": "super.home.why.dup",
    "many": "super.home.why.many",
    "home": "super.home.why.home",
    "changed": "super.home.why.changed",
    "state": "super.home.why.state",
    "version": "super.home.why.version",
    "gone": "super.home.why.gone",
    "empty-change": "super.home.why.empty-change",
    "failed": "super.home.why.failed",
    "words": "super.home.why.words",
    "change": "super.home.why.change",
}
TAG_KEYS = {"always": "super.home.tag.always", "report": "super.home.tag.report", "answer": "super.home.tag.answer", "send": "super.home.tag.send"}  # named in full, so the table check finds them


# --- the block ------------------------------------------------------------------------------------

def split(text: Any) -> Tuple[str, Optional[Dict[str, Any]]]:
    """The text the person sees (every block cut out, also one that is not closed), and the last block: None, `{"say", "ops"}` or `{"bad": "bad" | "big"}`."""
    whole = str(text or "")
    parts: List[str] = []
    blocks: List[str] = []
    pos = 0
    while True:
        at = whole.find(OPEN, pos)
        if at < 0:
            parts.append(whole[pos:])
            break
        parts.append(whole[pos:at])
        end = whole.find(CLOSE, at + len(OPEN))
        if end < 0:
            break  # not closed: the rest is cut out
        blocks.append(whole[at + len(OPEN):end])
        pos = end + len(CLOSE)
    shown = "".join(parts).replace(CLOSE, "").strip()
    if not blocks:
        return shown, None
    if len(blocks[-1]) > MAX_BLOCK:
        return shown, {"bad": "big"}
    try:
        found = json.loads(blocks[-1])
    except Exception:  # noqa: BLE001 - not JSON, or nested too deep: one bad block, never an error
        return shown, {"bad": "bad"}
    if not isinstance(found, dict) or not isinstance(found.get("ops"), list):
        return shown, {"bad": "bad"}
    say = found.get("say")
    return shown, {"say": short_say(" ".join(say.split())) if isinstance(say, str) else "", "ops": found["ops"]}


# --- words, tags, ids -----------------------------------------------------------------------------

def short_say(text: str) -> str:
    """The agent's one-line summary, at most MAX_SAY characters: cut at a word with an ellipsis, never in the middle of a word (newcomer review 2026-11-30: "... means customer-o")."""
    if len(text) <= MAX_SAY:
        return text
    head = text[:MAX_SAY - 1]
    space = head.rfind(" ")
    return (head[:space] if space > MAX_SAY // 2 else head).rstrip(" ,;:") + "\u2026"


def language(root: Path) -> str:
    try:
        return messages.language(root)
    except Exception:  # noqa: BLE001 - a helper
        return "en"


def reason(code: str) -> str:
    try:
        return messages.text(WHY[code])
    except Exception:  # noqa: BLE001
        return code


def redo_line() -> str:
    """The code's own answer to `/redo` with nothing after it."""
    return messages.text("super.home.redo.what")


def label_of(tag: str, lang: str) -> str:
    table = messages.table(lang if lang in messages.LANGUAGES else "en")
    if tag.startswith("send:"):
        return str(table.get(TAG_KEYS["send"], "{kind}")).replace("{kind}", tag[5:])
    return str(table.get(TAG_KEYS.get(tag, ""), tag))


def tag_key(value: Any) -> Optional[str]:
    """The tag a key or a label (in either language) means, or None."""
    if not isinstance(value, str):
        return None
    word = value.strip()
    kinds = superact.TASK_KINDS
    if word in BASE_TAGS or (word.startswith("send:") and word[5:] in kinds):
        return word
    for lang in messages.LANGUAGES:
        for tag in BASE_TAGS + tuple("send:" + one for one in kinds):
            if label_of(tag, lang) == word:
                return tag
    return None


def clean_line(text: Any) -> str:
    return " ".join(str(text or "").split())


def clean_page(text: Any) -> str:
    body = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    return "".join(one for one in body if one in "\n\t" or ord(one) >= 32).strip()


def shelf_of(item: Any) -> str:
    if not isinstance(item, str):
        return ""
    if RULE_ID.match(item):
        return "rule"
    if FACT_ID.match(item):
        return "fact"
    parts = item.split("/")
    if len(parts) == 2 and superskills.NAME.fullmatch(parts[0]) and parts[1] in superskills.FILES:
        return "skill"
    return ""


def rel_of(item: str) -> str:
    shelf = shelf_of(item)
    return f"memory/{item}.md" if shelf == "fact" else f"skills/{item}" if shelf == "skill" else "INSTRUCTIONS.md"


def forbidden(value: Any) -> bool:
    return isinstance(value, str) and any(name in value for name in FORBIDDEN) or (isinstance(value, str) and (".." in value or value.startswith("/")))


# --- the shelves as text --------------------------------------------------------------------------

def rule_entries(text: str) -> Tuple[List[str], List[Dict[str, Any]]]:
    lines = text.split("\n")
    entries: List[Dict[str, Any]] = []
    index = 0
    while index < len(lines):
        found = RULE_LINE.match(lines[index])
        if found is None:
            index += 1
            continue
        span = 2 if index + 1 < len(lines) and COMMENT.match(lines[index + 1]) else 1
        entries.append({"id": found.group(1), "tag": tag_key(found.group(2)) or "always" if found.group(2) else "always", "text": found.group(3).strip(), "at": index, "span": span,
                        "raw": "\n".join(lines[index:index + span]) + "\n", "note": lines[index + 1].strip() if span == 2 else ""})
        index += span
    return lines, entries


def rule_raw(rid: str, tag: str, text: str, note: str, lang: str) -> str:
    return f"- [{rid}] 〔{label_of(tag, lang)}〕{text}\n  <!-- {note} -->\n"


def fact_raw(fid: str, text: str, note: str, review: str) -> str:
    return f"---\nid: {fid}\nfrom: {note}\nreview: {review}\n---\n{text}\n"


def fact_text(raw: str) -> str:
    if raw.startswith("---\n"):
        end = raw.find("\n---\n", 3)
        if end >= 0:
            return raw[end + 5:].strip()
    return raw.strip()


def fact_note(raw: str) -> Tuple[str, str]:
    """`(from, review)` of a fact's header; empty when it has none."""
    if raw.startswith("---\n"):
        end = raw.find("\n---\n", 3)
        head = raw[4:end] if end >= 0 else ""
        values = {line.split(":", 1)[0].strip(): line.split(":", 1)[1].strip() for line in head.split("\n") if ":" in line}
        return values.get("from", ""), values.get("review", "")
    return "", ""


def note_parts(note: str) -> Dict[str, str]:
    """`{from, day, turn, change, review}` of a code comment (`said · 2026-11-29 t41 · H12 · review 2026-12-29`); a part that is not there is empty."""
    flat = note.strip()
    if flat.startswith("<!--"):
        flat = flat[4:]
    if flat.endswith("-->"):
        flat = flat[:-3]
    pieces = [one.strip() for one in flat.split("·")]
    out = {"from": "", "day": "", "turn": "", "change": "", "review": ""}
    if pieces:
        out["from"] = pieces[0]
    if len(pieces) > 1:
        when = pieces[1].split(" ", 1)
        out["day"], out["turn"] = when[0], when[1] if len(when) > 1 else ""
    for one in pieces[2:]:
        if CHANGE_ID.match(one):
            out["change"] = one
        elif one.startswith("review "):
            out["review"] = one[7:].strip()
    return out


def text_of(raw: Optional[str], item: str) -> str:
    if raw is None:
        return ""
    shelf = shelf_of(item)
    if shelf == "rule":
        found = RULE_LINE.match(raw.split("\n", 1)[0])
        return found.group(3).strip() if found else ""
    return fact_text(raw) if shelf == "fact" else raw.strip()


def tag_of(raw: Optional[str]) -> str:
    if raw is None:
        return ""
    found = RULE_LINE.match(raw.split("\n", 1)[0])
    return (tag_key(found.group(2)) or "always") if found and found.group(2) else "always"


# --- the working copy of one change ---------------------------------------------------------------

class Work:
    """The items a change reads and writes, held in memory until `save`. Call inside `superhome.lock`."""

    def __init__(self, root: Path) -> None:
        self.root = root
        read = superhome.read_text(root, "INSTRUCTIONS.md").value
        self.rules = read if isinstance(read, str) else ""
        self.rules_at = read
        self.files: Dict[str, Optional[str]] = {}  # rel -> text or None (absent); only what was read or set
        self.touched: List[str] = []  # the rel paths set or removed, in order

    def entries(self) -> List[Dict[str, Any]]:
        return rule_entries(self.rules)[1]

    def get(self, item: str) -> Optional[str]:
        shelf = shelf_of(item)
        if shelf == "rule":
            return next((one["raw"] for one in self.entries() if one["id"] == item), None)
        rel = rel_of(item)
        if rel not in self.files:
            found = superhome.read_text(self.root, rel)
            self.files[rel] = found.value if isinstance(found.value, str) else None
        return self.files[rel]

    def put(self, item: str, raw: Optional[str]) -> None:
        shelf = shelf_of(item)
        if shelf == "rule":
            lines, entries = rule_entries(self.rules)
            mine = next((one for one in entries if one["id"] == item), None)
            new = raw.rstrip("\n").split("\n") if raw is not None else []
            if mine is not None:
                lines[mine["at"]:mine["at"] + mine["span"]] = new
            elif new:
                while lines and lines[-1] == "":
                    lines.pop()
                lines.extend(new)
            self.rules = "\n".join(lines)
            return
        rel = rel_of(item)
        self.files[rel] = raw
        if rel not in self.touched:
            self.touched.append(rel)

    def ids(self, shelf: str) -> List[str]:
        if shelf == "rule":
            return [one["id"] for one in self.entries()]
        found = set()
        if shelf == "fact":
            folder = superhome.path(self.root, "memory")
            try:
                found = {f"fact-{m.group(1)}" for name in os.listdir(str(folder)) for m in [FACT_FILE.match(name)] if m} if folder is not None else set()
            except OSError:
                found = set()
            for rel, raw in self.files.items():
                name = rel[len("memory/"):] if rel.startswith("memory/") else ""
                match = FACT_FILE.match(name)
                if match:
                    (found.add if raw is not None else found.discard)(f"fact-{match.group(1)}")
        return sorted(found)

    def new_skills(self) -> int:
        folder = superhome.path(self.root, "skills")
        names = set()
        try:
            names = {name for name in os.listdir(str(folder)) if superskills.NAME.fullmatch(name) and os.path.isfile(os.path.join(str(folder), name, "SKILL.md"))} if folder is not None else set()
        except OSError:
            names = set()
        for rel, raw in self.files.items():
            parts = rel.split("/")
            if len(parts) == 3 and parts[0] == "skills" and parts[2] == "SKILL.md":
                (names.add if raw is not None else names.discard)(parts[1])
        shipped = {name for name in names if (self.root / superskills.SHIPPED / "en" / "skills" / name / "SKILL.md").is_file()}
        return len(names - shipped)

    def over(self) -> str:
        entries = self.entries()
        if len(entries) > MAX_RULES or sum(len(one["text"]) for one in entries) > MAX_RULE_CHARS or len(self.ids("fact")) > MAX_FACTS or self.new_skills() > MAX_SKILLS:
            return "full"
        return ""

    def save(self) -> superhome.Outcome:
        """Write what changed: the rules, each fact and skill file; `MEMORY.md` again when a fact changed."""
        if self.rules != (self.rules_at if isinstance(self.rules_at, str) else ""):
            done = superhome.write_text(self.root, "INSTRUCTIONS.md", self.rules.rstrip("\n") + "\n")
            if not done.ok:
                return done
        facts = False
        for rel in self.touched:
            raw = self.files.get(rel)
            done = superhome.write_text(self.root, rel, raw) if raw is not None else superhome.delete(self.root, rel)
            if not done.ok:
                return done
            facts = facts or rel.startswith("memory/fact-")
        if facts:
            index(self.root)
        return superhome.Outcome(True)


def index(root: Path) -> None:
    """`MEMORY.md`: one line a fact, cut to INDEX_CHARS. Not made while there is nothing to list and no file."""
    work = Work(root)
    lines = [f"- [{fid}] {clean_line(text_of(work.get(fid), fid))[:INDEX_CHARS]}" for fid in work.ids("fact")]
    if not lines and superhome.read_text(root, "MEMORY.md").value is None:
        return
    superhome.write_text(root, "MEMORY.md", "# Memory\n" + ("\n" + "\n".join(lines) + "\n" if lines else ""))


# --- the archive and the records of changes -------------------------------------------------------

def safe(item: str) -> str:
    return item.replace("/", "__")


def archived(root: Path, item: str = "") -> List[Tuple[str, int, str, str]]:
    """`(item-name-as-saved, n, day, rel)` of the versions in the archive, oldest first; `item` limits them to one item."""
    folder = superhome.path(root, ARCHIVE)
    try:
        names = os.listdir(str(folder)) if folder is not None else []
    except OSError:
        return []
    found = []
    for name in names:
        match = ARCHIVED.match(name)
        if match and (not item or match.group("safe") == safe(item)):
            found.append((match.group("safe"), int(match.group("n")), match.group("day"), f"{ARCHIVE}/{name}"))
    return sorted(found, key=lambda one: (one[0], one[1]))


def _saved_time(root: Path, rel: str) -> str:
    """`HH:MM` (local) at which the archive file was written, or '' when it cannot be read: the page tells versions of one day apart by it."""
    try:
        found = superhome.path(root, rel)
        return datetime.fromtimestamp(found.stat().st_mtime).strftime("%H:%M") if found is not None else ""
    except (OSError, ValueError, OverflowError):
        return ""


def keep_version(root: Path, item: str, raw: str, day: str) -> int:
    """Store `raw` as the next version of `item`; returns its number."""
    n = max([one[1] for one in archived(root, item)] or [0]) + 1
    superhome.write_text(root, f"{ARCHIVE}/{safe(item)}.v{n}.{day.replace('-', '')}.txt", raw)
    return n


def prune(root: Path, items: List[str], today: str) -> None:
    try:
        limit = (date.fromisoformat(today) - timedelta(days=KEEP_DAYS)).strftime("%Y%m%d")
        for item in dict.fromkeys(items):
            versions = archived(root, item)
            for _name, n, day, rel in versions[:-KEEP_VERSIONS] + [one for one in versions[-KEEP_VERSIONS:] if one[2] < limit]:
                superhome.delete(root, rel)
        folder = superhome.path(root, CHANGES)
        names = sorted((n for n in (os.listdir(str(folder)) if folder is not None and folder.is_dir() else []) if CHANGE_ID.match(n[:-5]) and n.endswith(".json")), key=lambda n: int(n[1:-5]))
        for name in names[:-KEEP_CHANGES]:
            superhome.delete(root, f"{CHANGES}/{name}")
    except (OSError, ValueError):
        pass


def change_numbers(root: Path) -> List[int]:
    folder = superhome.path(root, CHANGES)
    try:
        names = os.listdir(str(folder)) if folder is not None and folder.is_dir() else []
    except OSError:
        return []
    return sorted(int(name[1:-5]) for name in names if name.endswith(".json") and CHANGE_ID.match(name[:-5]))


def read_change(root: Path, cid: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(cid, str) or not CHANGE_ID.match(cid):
        return None
    found = superhome.read_json(root, f"{CHANGES}/{cid}.json").value
    return found if isinstance(found, dict) and found.get("id") == cid and isinstance(found.get("ops"), list) else None


def latest(root: Path, day: str) -> str:
    """The newest change of that day, or ''."""
    for n in reversed(change_numbers(root)):
        found = read_change(root, f"H{n}")
        if found is not None and found.get("day") == day:
            return found["id"]
    return ""


def next_id(work: Work, shelf: str) -> str:
    """A new rule or fact id that was never used (the archive and the change records remember the ones that were taken away)."""
    prefix = "R" if shelf == "rule" else "fact-"
    used = [int(one[len(prefix):]) for one in work.ids(shelf)]
    used += [int(m.group(1)) for _s, _n, _d, rel in archived(work.root) for m in [re.match(r"^" + re.escape(prefix) + r"(\d+)\.v", rel.rsplit("/", 1)[-1])] if m]
    number = max(used or [0]) + 1
    return f"R{number}" if shelf == "rule" else f"fact-{number:04d}"


# --- checking one op ------------------------------------------------------------------------------

def judge(op: Any, work: Work, seen: List[str], who: Dict[str, str], lang: str) -> Tuple[Optional[Dict[str, Any]], str, str]:
    """`(applied, code, item)`: the op as it is applied (`before` and `after` are the raw text of the item), or a code and the item it named. The working copy is changed when the op is applied."""
    if not isinstance(op, dict):
        return None, "bad", ""
    name = op.get("op")
    item = op.get("id") if isinstance(op.get("id"), str) else ""
    if any(key in op for key in ("path", "file", "rel")) or forbidden(item) or forbidden(op.get("name")) or forbidden(op.get("shelf")):
        return None, "path", item
    if name not in ("add", "set", "drop"):
        return None, "op", item
    shelf = op.get("shelf") if isinstance(op.get("shelf"), str) else ""
    if name == "add":
        if shelf not in SHELVES:
            return None, "shelf", item
        item = ""
    else:
        found = shelf_of(item)
        if not found:
            return None, "id", item
        if shelf and shelf != found:
            return None, "shelf", item
        shelf = found
    when = op.get("when", op.get("tag"))
    tag = tag_key(when) if when is not None else None
    if when is not None and tag is None and shelf == "rule":
        return None, "tag", item
    text = None
    if name != "drop" and (name == "add" or "text" in op or shelf != "rule"):
        if not isinstance(op.get("text"), str):
            return None, "empty", item
        text = redact.home(clean_page(op["text"]) if shelf == "skill" else clean_line(op["text"]))
        if shelf != "skill":
            text = clean_line(text)
        if not text:
            return None, "empty", item
    if name == "add" and shelf == "skill":
        title = op.get("name")
        if not isinstance(title, str) or not superskills.NAME.fullmatch(title):
            return None, "name", item
        item = f"{title}/SKILL.md"
    if name == "add" and shelf != "skill":
        item = next_id(work, shelf)
    if item in seen:
        return None, "dup", item
    before = work.get(item) if name != "add" or shelf == "skill" else None
    if name in ("set", "drop") and before is None and not (shelf == "skill" and name == "set" and superskills.find(work.root, item.split("/")[0], item.split("/")[1])["text"].strip()):
        return None, "id", item
    if name == "add" and before is not None:
        return None, "exists", item
    if name == "add" and shelf == "skill" and superskills.find(work.root, item.split("/")[0], "SKILL.md")["text"].strip():
        return None, "exists", item
    limit = LIMITS["rule" if shelf == "rule" else "fact" if shelf == "fact" else item.split("/")[1]]
    if text is not None and len(text) > limit:
        return None, "long", item
    day, turn, review = who["day"], who["turn"], who["review"]
    note = f"{who['from']} · {day} {turn} · {who['change']} · review {review}"
    after: Optional[str] = None
    if name == "drop":
        after = None
    elif shelf == "rule":
        old_tag = tag_of(before) if before is not None else "always"
        old_text = text_of(before, item) if before is not None else ""
        new_tag, new_text = tag or old_tag, text if text is not None else old_text
        if before is not None and new_tag == old_tag and new_text == old_text:
            return None, "same", item
        after = rule_raw(item, new_tag, new_text, note, lang)
    elif shelf == "fact":
        if before is not None and text == text_of(before, item):
            return None, "same", item
        after = fact_raw(item, str(text), f"{who['from']} · {day} {turn} · {who['change']}", review)
    else:
        after = (text or "") + "\n"
        if before is not None and after == before:
            return None, "same", item
    work.put(item, after)
    if work.over() and name != "drop":
        work.put(item, before)
        return None, "full", item
    seen.append(item)
    return {"op": name, "shelf": shelf, "id": item, "tag": (tag_of(after) if shelf == "rule" and after is not None else tag_of(before) if shelf == "rule" else ""), "before": before, "after": after}, "", item


# --- the change as a record -----------------------------------------------------------------------

def counts_of(ops: List[Dict[str, Any]]) -> Dict[str, int]:
    out = {"set": 0, "add": 0, "drop": 0}
    for one in ops:
        if one.get("op") in out:
            out[str(one["op"])] += 1
    return out


def words_of(text: Any) -> str:
    """The person's words for the record: without the `/redo` that began them, home folder replaced, cut to MAX_WORDS."""
    flat = clean_line(text)
    if flat.startswith("/redo"):
        flat = flat[5:].strip()
    return redact.home(flat)[:MAX_WORDS]


def line_of(ops: List[Dict[str, Any]], skipped: List[Dict[str, str]]) -> Tuple[str, str]:
    return ",".join(f"{one['op']}:{one['id']}" for one in ops), ",".join(f"{one.get('op') or '?'}:{one.get('code')}" for one in skipped)


def write_record(root: Path, record: Dict[str, Any]) -> bool:
    return superhome.write_json(root, f"{CHANGES}/{record['id']}.json", record).ok


def apply(root: Path, kind: str, turn: Any, words: Any, text: Any, day: str = "", redo_of: str = "") -> Optional[Dict[str, Any]]:
    """Carry out the block in an agent's answer. None: no block, or a turn kind that may not change the home (nothing is written then).
    Else `{change, say, counts, skipped: [{op, id, code}]}`; `change` is None when no change was made at all (a bad block, a home that cannot be written). Never raises."""
    try:
        return _apply(Path(root), kind, turn, words, text, day or superhome.local_day(), redo_of)
    except Exception:  # noqa: BLE001 - the home is a helper of the chat: a failure here must not stop it
        return None


def _apply(root: Path, kind: str, turn: Any, words: Any, text: Any, day: str, redo_of: str) -> Optional[Dict[str, Any]]:
    _shown, block = split(text)
    if block is None or kind not in KINDS:
        return None
    zero = {"set": 0, "add": 0, "drop": 0}
    if "bad" in block:
        return {"change": None, "say": "", "counts": zero, "skipped": [{"op": "block", "id": "", "code": block["bad"]}]}
    if not block["ops"]:
        return None
    return _commit(root, block["ops"], block["say"], "redo" if kind == "redo" else "tidy" if kind == "learn" else "said", turn, words, day, redo_of)


def commit(root: Path, ops: List[Any], from_: str, turn: Any = "", words: Any = "", say: str = "", day: str = "") -> Optional[Dict[str, Any]]:
    """Write ops that code made itself (`superlearn`: a house rule counted from the person's habit), as one change with its record, its journal line and its undo. Same checks as an agent's block. Never raises."""
    try:
        return _commit(Path(root), list(ops), say, from_, turn, words, day or superhome.local_day(), "")
    except Exception:  # noqa: BLE001 - a helper
        return None


def _commit(root: Path, ops: List[Any], say_in: str, from_: str, turn: Any, words: Any, day: str, redo_of: str) -> Optional[Dict[str, Any]]:
    zero = {"set": 0, "add": 0, "drop": 0}
    lang = language(root)
    try:
        with superhome.lock(root):
            if not superhome.prepare(root).ok:
                return {"change": None, "say": say_in, "counts": zero, "skipped": [{"op": "block", "id": "", "code": "home"}]}
            cid = f"H{max(change_numbers(root) or [0]) + 1}"
            who = {"from": from_, "day": day, "turn": clean_line(turn).replace(" ", "")[:30], "change": cid, "review": (date.fromisoformat(day) + timedelta(days=REVIEW_DAYS)).isoformat()}
            work = Work(root)
            applied: List[Dict[str, Any]] = []
            skipped: List[Dict[str, str]] = []
            seen: List[str] = []
            for place, op in enumerate(ops):
                if place >= MAX_OPS:
                    if place == MAX_OPS:
                        skipped.append({"op": str(op.get("op")) if isinstance(op, dict) else "?", "id": "", "code": "many"})
                    continue
                if from_ == "tidy" and not (isinstance(op, dict) and op.get("op") in ("set", "drop", "name")):
                    skipped.append({"op": str(op.get("op")) if isinstance(op, dict) and isinstance(op.get("op"), str) else "?", "id": "", "code": "op"})  # the daily tidy only merges, drops and names: an add there would be words nobody said (breaker, delivery 2-3)
                    continue
                if from_ == "tidy" and isinstance(op, dict) and op.get("op") == "name":
                    from . import superlearn  # a routine is named in a learn turn only; superlearn imports this module
                    done, code, item = superlearn.judge_name(op, work, seen, who, lang)
                else:
                    done, code, item = judge(op, work, seen, who, lang)
                if done is not None:
                    applied.append(done)
                else:
                    skipped.append({"op": str(op.get("op")) if isinstance(op, dict) and isinstance(op.get("op"), str) else "?", "id": item, "code": code})
            say = short_say(redact.home(say_in))
            for one in applied:  # the old version of each item is kept before anything is written
                if one["before"] is not None:
                    keep_version(root, one["id"], one["before"], day.replace("-", ""))
            saved = work.save() if applied else superhome.Outcome(True)
            if not saved.ok:
                return {"change": None, "say": say, "counts": zero, "skipped": [{"op": "block", "id": "", "code": "failed"}]}
            if any(one.get("routine") for one in applied):
                from . import superlearn
                superlearn.write_steps(root, work, applied, day)
            record = {"id": cid, "at": superhome.now().strftime("%Y-%m-%dT%H:%M:%S%z"), "day": day, "turn": str(turn), "from": from_, "words": words_of(words), "say": say, "state": "applied", "redo_of": redo_of,
                      "ops": applied, "skipped": skipped}
            write_record(root, record)
            done_line, skip_line = line_of(applied, skipped)
            superjournal.append(root, "home", change=cid, turn=str(turn), via=from_, ops=done_line, skipped=skip_line, words=words_of(words), say=say, state="applied", **({"redo_of": redo_of} if redo_of else {}))
            prune(root, [one["id"] for one in applied], day)
            return {"change": cid, "say": say, "counts": counts_of(applied), "skipped": skipped}
    except TimeoutError:
        return {"change": None, "say": "", "counts": zero, "skipped": [{"op": "block", "id": "", "code": "home"}]}


# --- undo, redo, restore, delete ------------------------------------------------------------------

def refuse(code: str) -> Dict[str, Any]:
    return {"ok": False, "why": code, "reason": reason(code)}


def replay(root: Path, ops: List[Dict[str, Any]], forward: bool, day: str) -> str:
    """Write each op's `after` (forward) or `before` (back), when every item is as that op left it (or found it); returns a code, or '' when it was done. Inside `superhome.lock`."""
    work = Work(root)
    for one in ops:  # all are checked before one is written
        expect = one["before"] if forward else one["after"]
        if work.get(one["id"]) != expect:
            return "changed"
    for one in ops:
        current = work.get(one["id"])
        if current is not None:
            keep_version(root, one["id"], current, day.replace("-", ""))
        work.put(one["id"], one["after"] if forward else one["before"])
    if work.over():
        return "full"
    saved = work.save()
    if not saved.ok:
        return "failed"
    prune(root, [one["id"] for one in ops], day)
    return ""


def change_op(root: Path, cid: Any, op: Any, day: str = "") -> Dict[str, Any]:
    """`undo` of an applied change, `redo` of an undone one. `{ok: true, change, state}` or `{ok: false, why, reason}`. No model is called."""
    root = Path(root)
    day = day or superhome.local_day()
    if op not in ("undo", "redo"):
        return refuse("op")
    try:
        with superhome.lock(root):
            if not superhome.prepare(root).ok:
                return refuse("home")
            record = read_change(root, cid)
            if record is None:
                return refuse("gone")
            if not record["ops"]:
                return refuse("empty-change")
            if record.get("state") != ("applied" if op == "undo" else "undone"):
                return refuse("state")
            code = replay(root, record["ops"], op == "redo", day)
            if code:
                return refuse(code)
            record["state"] = "undone" if op == "undo" else "applied"
            write_record(root, record)
            done_line, _ = line_of(record["ops"], [])
            superjournal.append(root, "home", change=record["id"], via="person", ops=done_line, state=record["state"], **{"of": record["id"]})
            return {"ok": True, "change": record["id"], "state": record["state"]}
    except TimeoutError:
        return refuse("home")


def person_change(root: Path, one: Dict[str, Any], via: str, day: str, why: str = "") -> Dict[str, Any]:
    """A change of the person's own (a restore, a delete) is a change too: it has an id and an undo. `why`: a reason the diary line carries when the board made the change itself (`remove` with `via` `counted`)."""
    cid = f"H{max(change_numbers(root) or [0]) + 1}"
    record = {"id": cid, "at": superhome.now().strftime("%Y-%m-%dT%H:%M:%S%z"), "day": day, "turn": "", "from": via, "words": "", "say": "", "state": "applied", "redo_of": "", "ops": [one], "skipped": []}
    write_record(root, record)
    done_line, _ = line_of([one], [])
    superjournal.append(root, "home", change=cid, via=via, ops=done_line, state="applied", **({"why": why} if why else {}))
    return {"ok": True, "change": cid, "state": "applied"}


def restore(root: Path, item: Any, version: Any, day: str = "") -> Dict[str, Any]:
    """Put version `version` of an item back, byte for byte. The item may be there (it is replaced) or taken away (it is made again)."""
    root = Path(root)
    day = day or superhome.local_day()
    if not isinstance(item, str) or not shelf_of(item):
        return refuse("id")
    try:
        with superhome.lock(root):
            if not superhome.prepare(root).ok:
                return refuse("home")
            found = [one for one in archived(root, item) if one[1] == version and isinstance(version, int) and not isinstance(version, bool)]
            old = superhome.read_text(root, found[0][3]).value if found else None
            if old is None:
                return refuse("version")
            work = Work(root)
            current = work.get(item)
            if current == old:
                return refuse("same")
            one = {"op": "set" if current is not None else "add", "shelf": shelf_of(item), "id": item, "tag": tag_of(old), "before": current, "after": old}
            code = replay(root, [one], True, day)
            return refuse(code) if code else person_change(root, one, "restore", day)
    except TimeoutError:
        return refuse("home")


def remove(root: Path, item: Any, day: str = "", via: str = "person", why: str = "") -> Dict[str, Any]:
    """Take one item away (its last version stays in the archive). `via`: who did it; the board's own sweep of a rule nobody used (`superlearn`) passes `counted` and a `why`, and gets the same record, undo and `home` line."""
    root = Path(root)
    day = day or superhome.local_day()
    if not isinstance(item, str) or not shelf_of(item):
        return refuse("id")
    try:
        with superhome.lock(root):
            if not superhome.prepare(root).ok:
                return refuse("home")
            current = Work(root).get(item)
            if current is None:
                return refuse("id")
            one = {"op": "drop", "shelf": shelf_of(item), "id": item, "tag": tag_of(current), "before": current, "after": None}
            code = replay(root, [one], True, day)
            return refuse(code) if code else person_change(root, one, via, day, why)
    except TimeoutError:
        return refuse("home")


# --- what the page reads --------------------------------------------------------------------------

def item_view(one: Dict[str, Any]) -> Dict[str, Any]:
    item = str(one.get("id") or "")
    before, after = one.get("before"), one.get("after")
    tag = tag_of(after) if one.get("shelf") == "rule" and after is not None else tag_of(before) if one.get("shelf") == "rule" else ""
    return {"op": one.get("op"), "id": item, "shelf": one.get("shelf"), "tag": tag, "before_tag": tag_of(before) if one.get("shelf") == "rule" and before is not None else "",
            "before": text_of(before, item) if before is not None else None, "after": text_of(after, item) if after is not None else None}


def corrections(root: Path) -> Dict[str, List[str]]:
    """`{change: [the changes that corrected it]}` from the records (`redo_of`); only a correction that still stands (`applied`) counts. Reads the records once."""
    out: Dict[str, List[str]] = {}
    for n in change_numbers(Path(root)):
        record = read_change(Path(root), f"H{n}")
        if record is not None and record.get("state") == "applied" and isinstance(record.get("redo_of"), str) and CHANGE_ID.match(record["redo_of"]):
            out.setdefault(record["redo_of"], []).append(record["id"])
    return out


def public(root: Path, home: Any, fixes: Optional[Dict[str, List[str]]] = None) -> Dict[str, Any]:
    """The change an answer made, as `talk` shows it. The items and the state are read from the record each time (an undo changes the state); the counts are worked out from the ops that were written.
    `redo_of`: the change this one corrected ('' when none); `fixed_by`: the corrections of this change that stand now (`fixes` is `corrections(root)` when the caller has it already)."""
    home = home if isinstance(home, dict) else {}
    record = read_change(Path(root), home.get("change")) if home.get("change") else None
    skipped = record["skipped"] if record is not None and isinstance(record.get("skipped"), list) else home.get("skipped") or []
    ops = record["ops"] if record is not None else []
    mine = str(home.get("change") or "")
    by = (fixes if fixes is not None else corrections(root)).get(mine, []) if mine else []
    return {"change": home.get("change"), "say": str(home.get("say") or ""), "counts": counts_of(ops) if record is not None else dict(home.get("counts") or {"set": 0, "add": 0, "drop": 0}),
            "skipped": [{"op": str(one.get("op") or ""), "id": str(one.get("id") or ""), "code": str(one.get("code") or ""), "why": reason(str(one.get("code") or ""))} for one in skipped if isinstance(one, dict)],
            "items": [item_view(one) for one in ops], "state": str(record.get("state")) if record is not None else "applied",
            "redo_of": str(record.get("redo_of") or "") if record is not None else "", "fixed_by": list(by)}


def listing(root: Path) -> Dict[str, Any]:
    """Every item of the three shelves with where it came from and what the person said then, the versions it has, and the changes of late."""
    root = Path(root)
    changes: Dict[str, Dict[str, Any]] = {}
    last: Dict[str, str] = {}  # item -> the change that wrote it last
    for n in change_numbers(root):
        record = read_change(root, f"H{n}")
        if record is None:
            continue
        changes[record["id"]] = record
        for one in record["ops"]:
            if isinstance(one, dict) and record.get("state") == "applied" and one.get("after") is not None:
                last[str(one.get("id"))] = record["id"]
    versions: Dict[str, List[Dict[str, Any]]] = {}
    for name, n, day, _rel in archived(root):
        versions.setdefault(name, []).append({"n": n, "date": day[:4] + "-" + day[4:6] + "-" + day[6:], "time": _saved_time(root, _rel), "_rel": _rel})
    work = Work(root)
    out: Dict[str, List[Dict[str, Any]]] = {"rule": [], "fact": [], "skill": []}

    def entry(item: str, raw: str, note: str) -> Dict[str, Any]:
        parts = note_parts(note)
        record = changes.get(parts["change"]) or changes.get(last.get(item, ""))
        return {"id": item, "shelf": shelf_of(item), "text": text_of(raw, item), "tag": tag_of(raw) if shelf_of(item) == "rule" else "", "from": parts["from"], "date": parts["day"], "review": parts["review"], "change": parts["change"] or (record["id"] if record else ""),
                "said": str(record.get("words") or "") if record else "", "used": None, "versions": [{"n": v["n"], "date": v["date"], "time": v["time"], "text": text_of(superhome.read_text(root, v["_rel"]).value, item)[:LIMITS["template.md"]]} for v in versions.get(safe(item), [])]}

    for one in work.entries():
        out["rule"].append(entry(one["id"], one["raw"], one["note"]))
    for fid in work.ids("fact"):
        raw = work.get(fid) or ""
        out["fact"].append(entry(fid, raw, (fact_note(raw)[0] + " · review " + fact_note(raw)[1]) if fact_note(raw)[0] else ""))
    folder = superhome.path(root, "skills")
    try:
        names = sorted(os.listdir(str(folder))) if folder is not None else []
    except OSError:
        names = []
    for name in names:
        for file in superskills.FILES:
            item = f"{name}/{file}"
            raw = work.get(item) if superskills.NAME.fullmatch(name) else None
            if raw is not None:
                out["skill"].append(entry(item, raw, ""))
    recent = [{"id": rec["id"], "state": rec.get("state"), "at": rec.get("at"), "say": rec.get("say"), "from": rec.get("from")} for rec in list(changes.values())[-20:]]
    return {"ok": True, "shelves": out, "changes": recent, "limits": {"rule": MAX_RULES, "rule_chars": MAX_RULE_CHARS, "fact": MAX_FACTS, "skill": MAX_SKILLS}}


def learned(root: Path, data: Any, day: str = "") -> Dict[str, Any]:
    """`/api/super/learned`: `{op: list | undo | redo | restore | delete, ...}`. Never raises; a call that cannot be done is `{ok: false, why, reason}`."""
    data = data if isinstance(data, dict) else {}
    op = data.get("op")
    try:
        if op == "list":
            return listing(root)
        if op in ("undo", "redo"):
            return change_op(root, data.get("change"), op, day)
        if op == "restore":
            return restore(root, data.get("item"), data.get("version"), day)
        if op == "delete":
            return remove(root, data.get("item"), day)
    except Exception:  # noqa: BLE001 - the page shows the refusal
        return refuse("failed")
    return refuse("op")


def due_reviews(root: Path, today: str) -> List[Dict[str, Any]]:
    """The rules and facts whose review date is `today` or earlier, oldest review first: `{item, shelf, text, review}`. A date that is not a date is not due. Reads only."""
    try:
        work = Work(Path(root))
        found: List[Dict[str, Any]] = []
        for one in work.entries():
            review = note_parts(one["note"])["review"]
            if DAY.match(review) and review <= today:
                found.append({"item": one["id"], "shelf": "rule", "text": one["text"], "review": review})
        for fid in work.ids("fact"):
            raw = work.get(fid) or ""
            review = fact_note(raw)[1]
            if DAY.match(review) and review <= today:
                found.append({"item": fid, "shelf": "fact", "text": fact_text(raw), "review": review})
        return sorted(found, key=lambda one: (one["review"], one["item"]))
    except Exception:  # noqa: BLE001 - a helper
        return []


def review_of(root: Path, item: Any) -> str:
    """The review date of a rule or a fact now; '' when it has none or is not there."""
    if not isinstance(item, str) or shelf_of(item) not in ("rule", "fact"):
        return ""
    raw = Work(Path(root)).get(item)
    if raw is None:
        return ""
    return note_parts(rule_entries(raw)[1][0]["note"])["review"] if shelf_of(item) == "rule" and rule_entries(raw)[1] else fact_note(raw)[1]


def keep(root: Path, item: Any, day: str = "") -> Dict[str, Any]:
    """The person wants a rule or a fact to stay: its review date goes to `day` + KEEP_REVIEW_DAYS. Only the date changes (no new version, no change record); one `home` line. `{ok: true, item, review}` or a refusal."""
    root = Path(root)
    day = day or superhome.local_day()
    if not isinstance(item, str) or shelf_of(item) not in ("rule", "fact") or not DAY.match(day):
        return refuse("id")
    new = (date.fromisoformat(day) + timedelta(days=KEEP_REVIEW_DAYS)).isoformat()
    try:
        with superhome.lock(root):
            if not superhome.prepare(root).ok:
                return refuse("home")
            work = Work(root)
            raw = work.get(item)
            if raw is None:
                return refuse("id")
            changed = re.sub(r"(?m)^(\s*<!--.*?)review \d{4}-\d{2}-\d{2}", lambda found: found.group(1) + "review " + new, raw, count=1) if shelf_of(item) == "rule" else re.sub(r"(?m)^review: .*$", "review: " + new, raw, count=1)
            if changed == raw:
                return refuse("same")
            work.put(item, changed)
            saved = work.save()
            if not saved.ok:
                return refuse("failed")
            superjournal.append(root, "home", via="keep", ops=f"keep {item}", review=new)
            return {"ok": True, "item": item, "review": new}
    except TimeoutError:
        return refuse("home")


# --- what a turn carries to the agent -------------------------------------------------------------

def home_text(root: Path) -> str:
    """The house rules (without the code's comment lines) and the memory index, under one heading; empty when the home has neither."""
    try:
        rules = superhome.read_text(Path(root), "INSTRUCTIONS.md").value
        memory = superhome.read_text(Path(root), "MEMORY.md").value
    except Exception:  # noqa: BLE001 - a helper
        return ""
    lines = [one for one in (rules or "").split("\n") if one.strip() and not COMMENT.match(one)]
    facts = [one for one in (memory or "").split("\n") if one.startswith("- [")]
    if not lines and not facts:
        return ""
    body = "Your home (change it only with a <harness-home> block):"
    if lines:
        body += "\nHouse rules:\n" + "\n".join(lines)
    if facts:
        body += "\nMemory:\n" + "\n".join(facts)
    return body if len(body) <= HOME_TEXT else body[:HOME_TEXT - 1] + "…"


def redo_request(root: Path, cid: str, words: str) -> str:
    """The request of a `redo` turn: the person's words, the change they correct (before and after), and those items as they are now."""
    record = read_change(Path(root), cid)
    lines = [f"Person corrects your change {cid}: {words}"]
    if record is None:
        return lines[0]
    work = Work(Path(root))
    lines.append(f"Change {cid}" + (" (undone by the person)" if record.get("state") == "undone" else "") + ":")
    for one in record["ops"]:
        view = item_view(one)
        lines.append(f"- {view['op']} {view['id']}" + (f" ({label_of(view['tag'], 'en')})" if view["tag"] else "") + f": {view['before']!r} -> {view['after']!r}")
    for one in record.get("skipped") or []:
        lines.append(f"- not written ({one.get('op')} {one.get('id') or ''}): {one.get('code')}")
    now = [f"- {one['id']}: {text_of(work.get(one['id']), one['id'])!r}" for one in record["ops"] if work.get(one["id"]) is not None]
    if now:
        lines.append("Those items now:\n" + "\n".join(now))
    lines.append("Write a new <harness-home> block that fixes it. In this turn you change only the home; you press nothing.")
    return "\n".join(lines)
