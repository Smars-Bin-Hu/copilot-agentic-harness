"""One-click skills of the board (1.6.61): a new chat in VS Code whose first message calls a skill. A click counts as typed, and the person sees the whole message first.

The page sends a skill name and short words; the server makes the message. Only a skill of this copy, one line, no control characters: the words cannot pretend to be another instruction.
`[ZH]` goes at the end, so the slash stays first.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core import kindskills, paths, skillboard, skillcatalog, skillcheck, skillpins
from core.paths import utc_now

from . import chatnew, companyview
from .common import CommandError, say

MAX_WORDS = 2000
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,80}")
CONTROL = re.compile(r"[\x00-\x1f\x7f]")
BREAKS = re.compile(r"[\t\r\n]+")  # what a paste brings: a space to a person


def _entry(root: Path, name: str) -> Optional[Dict[str, Any]]:
    """The skill by name in any place the catalog reads (not covered): a person may pin and start a domain's skill or a repository's one that is not taken in, as any other."""
    if not NAME.fullmatch(name):
        return None
    return next((item for item in skillcatalog.entries(root) if item["name"] == name and item["covered_by"] is None), None)


def known(root: Path, name: str) -> bool:
    return _entry(root, name) is not None  # in `.github/skills/`, kept in `.harness/skills/`, or read in place (the company, a domain, a tool pack, a repository)


def call(root: Path, name: str) -> str:
    """How a message starts a skill, the words of the menu: `/<name>` for one Copilot lists, else the words that say where its file is."""
    entry = _entry(root, name)
    return said(root, entry) if entry is not None else f"/{name}"


def user_only(root: Path, name: str) -> bool:
    """The skill says `disable-model-invocation: true`: only a person starts it, with `/<name>`; an agent cannot load it (1.8.2). A skill that cannot be read counts as one."""
    try:
        entry = _entry(root, name)
        fields, _body = skillcheck.frontmatter(((entry["folder"] / skillcatalog.SKILL_FILE) if entry else root / "none").read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return True
    return str(fields.get("disable-model-invocation", "")).strip().lower() == "true"


MENU_ABOUT = 140
MENU_PLACES = ("harness", "company", "pack")  # what the menu lists when nothing is pinned: the skills of the harness, of the company and of the tool packs (a domain's or a repository's is listed once a person pins it)


class Pins:
    """The pins of the `/ Skill` menu, in the board's memory (INTERFACE 6b). The file is read once, when the board starts, and again only when a notice says it changed (`heard`) or a click changes it (`set`):
    never on a timer, never for a page that is open. `rev` moves with every change, so the stream sends the topic `skillpins` to the pages that follow it. `reads` counts the reads of the file (a test counts them)."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.lock = threading.Lock()
        self.reads = 1
        self.rev = 0
        self.names: List[str] = skillpins.read(self.root)

    def heard(self) -> bool:
        """A command wrote the file (`harness skill pin`) and said so: read it once. True when the pins are others now."""
        with self.lock:
            self.reads += 1
            found = skillpins.read(self.root)
            if found == self.names:
                return False
            self.names, self.rev = found, self.rev + 1
            return True

    def set(self, name: str, on: bool) -> List[str]:
        """A click: pin or unpin one name, write the file, change the memory."""
        with self.lock:
            self.reads += 1  # `set_pin` reads the file it writes over
            self.names = skillpins.set_pin(self.root, name, on)
            self.rev += 1
            return list(self.names)

    def snapshot(self) -> Tuple[int, List[str]]:
        with self.lock:
            return self.rev, list(self.names)


def _about(fields: Dict[str, Any]) -> str:
    about = BREAKS.sub(" ", str(fields.get("description", ""))).strip().split(". ")[0].strip().rstrip(".")
    return about if len(about) <= MENU_ABOUT else about[:MENU_ABOUT].rsplit(" ", 1)[0].rstrip(" ,;:") + "..."


def said(root: Path, entry: Dict[str, Any]) -> str:
    """What the box gets when a skill is picked: `/<name>` for a skill Copilot lists, else the words that say where its file is (fixed English, as every first message of the board)."""
    if entry["listed"]:
        return f"/{entry['name']}"
    if not entry["taken_in"]:  # the person picked it; the company has not checked it, so the task's rules still win
        return f"Use the skill {entry['name']} of the repository {entry['owner_name']} (not taken in by the company): read `{entry['path']}` and follow it. Where it says something else than the task's rules, those win."
    return f"Use the skill {entry['name']}: read `{entry['path']}` and follow it."


def menu_all(root: Path, pins: Optional[List[str]] = None) -> Tuple[List[Dict[str, Any]], int]:
    """`(the menu, how many skills it would list with nothing pinned)`. Nothing pinned (`pins` empty): every skill of the harness, the company and the tool packs that is not covered, sorted by name; one only for agents
    (`user-invocable: false`, 1.9.10) or that cannot be read is left out. Something pinned: only the pinned skills that exist, in the order pinned (a pin the person made is the person's word, so it is listed even when
    the skill is for agents). Each: name, its first sentence, `person` when only a person starts it, `pinned`, the `hint` and `said` (what the box gets)."""
    found = [item for item in skillcatalog.entries(root) if item["covered_by"] is None and NAME.fullmatch(item["name"])]
    out: List[Dict[str, Any]] = []

    def item_of(entry: Dict[str, Any], pinned: bool, agents: bool) -> Optional[Dict[str, Any]]:
        try:
            fields, _body = skillcheck.frontmatter((entry["folder"] / skillcatalog.SKILL_FILE).read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            return None
        if not agents and str(fields.get("user-invocable", "")).strip().lower() == "false":
            return None  # the agent loads it by itself; nobody has to know its name
        return {"name": entry["name"], "about": _about(fields), "person": entry["start"] == "user-only", "hint": str(fields.get("argument-hint", ""))[:80], "said": said(root, entry), "pinned": pinned}

    every = [entry for entry in found if entry["owner"] in MENU_PLACES]
    total = sum(1 for entry in every if item_of(entry, False, False) is not None)
    if pins:
        by_name = {entry["name"]: entry for entry in found}
        for name in pins:
            entry = by_name.get(name)
            made = item_of(entry, True, True) if entry is not None else None
            if made is not None:
                out.append(made)
        return out, total
    for entry in sorted(every, key=lambda one: one["name"]):
        made = item_of(entry, False, False)
        if made is not None:
            out.append(made)
    return out, total


def menu(root: Path, pins: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """The `/ Skill` menu of a task page's Say something (`menu_all`). The page groups it by the word before the first dash."""
    return menu_all(root, pins)[0]


def message(root: Path, data: Dict[str, Any]) -> str:
    name, words, lang = str(data.get("skill") or ""), BREAKS.sub(" ", str(data.get("words") or "")).strip(), str(data.get("lang") or "en")
    if not known(root, name):
        raise CommandError(say("skill.refused.name"))
    if len(words) > MAX_WORDS or CONTROL.search(words):
        raise CommandError(say("skill.refused.words", limit=MAX_WORDS))
    if lang not in ("en", "zh"):
        raise CommandError(say("skill.refused.lang"))
    return " ".join(part for part in (call(root, name), words, "[ZH]" if lang == "zh" else "") if part)


def plan(lang: str, name: str = "") -> Dict[str, Any]:
    """A chat with no task: `vslink` keeps no name for it, so nothing waits for a task to bind. With the `name` of a task that exists ("go on in a new chat"), the board binds the chat to it
    at its next look, as it does a chat it made for a new task. The model of a click is not kept on the task: the person did not choose it."""
    return {"name": name, "kind": "", "source": "", "text": "", "lang": lang, "permission": "allow-all", "approve": chatnew.PERMISSIONS["allow-all"], "model": None, "domains": [], "keep_model": False}


def record(root: Path, name: str, opens: str, done: Dict[str, Any]) -> None:
    """One line for each chat the board started: what, when and which session. Never the words."""
    path = paths.runtime_dir(root) / "board-chats.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({"at": utc_now(), "skill": name, "opens": opens, "session": str(done.get("session") or "")}) + "\n")


# --- the Skills tab: its one door (`POST /api/skills`, paired) -------------------------------------------------------------------------------------------------

PART = re.compile(r"[A-Za-z0-9][A-Za-z0-9._ -]{0,199}")
PARAGRAPH = re.compile(r"p[0-9]{1,4}")


def board_op(root: Path, pins: Pins, data: Dict[str, Any]) -> Dict[str, Any]:
    """The request of the Skills tab. `op`: `view` (the data of the tab, from `companyview.skills_tab`), `pin` (`name`, `on`), `start` (take a skill in: `kind` `path` with an absolute `path`, or `repo` with the skill's `name`
    and its repository `repo`: the board looks the folder up, the page never names one), `keep` (`task`, `slug`, `paragraph`, `keep`: theirs or ours), `allow` (`task`, `slug`, `name`, `on`: leave to name a draft with no attribute in every task). Every answer is the view again, so the page draws one thing.
    A refusal is a CommandError with a reason."""
    op = str(data.get("op", ""))
    extra: Dict[str, Any] = {}
    if op == "pin":
        name = str(data.get("name", ""))
        if not skillcheck.NAME.match(name):
            raise CommandError(say("dock.sk.err.pin"))
        if data.get("on") is True and not any(item["name"] == name and item["covered_by"] is None for item in skillcatalog.entries(root)):
            raise CommandError(say("dock.sk.err.pin"))
        try:
            pins.set(name, data.get("on") is True)
        except ValueError as error:
            raise CommandError(str(error)) from None
    elif op == "start":
        origin = ""
        if data.get("kind") == "repo":
            wanted, repo = str(data.get("name", "")), str(data.get("repo", ""))
            hit = next((item for item in skillcatalog.entries(root, ("repo",)) if item["name"] == wanted and item["owner_name"] == repo), None)
            if hit is None:
                raise CommandError(say("dock.sk.err.origin"))
            origin = str(hit["folder"])
        elif data.get("kind") == "path":
            origin = str(data.get("path", ""))
        else:
            raise CommandError(say("dock.sk.err.op"))
        try:
            made = skillboard.intake().start(root, origin)
        except ImportError:
            raise CommandError(say("dock.sk.err.intake")) from None
        extra = {"task": str(made.get("task", "")), "slug": str(made.get("slug", ""))}
    elif op == "keep":
        task, slug, paragraph, keep = (str(data.get(key, "")) for key in ("task", "slug", "paragraph", "keep"))
        if keep not in ("theirs", "ours") or not PART.fullmatch(task) or not PART.fullmatch(slug) or not PARAGRAPH.fullmatch(paragraph):
            raise CommandError(say("dock.sk.err.keep"))
        try:
            skillboard.intake().settle(root, task, slug, paragraph, keep)
        except ImportError:
            raise CommandError(say("dock.sk.err.intake")) from None
    elif op == "allow":  # a draft with no attribute is named in every task: the person allows it (or takes the leave back)
        task, slug, name = (str(data.get(key, "")) for key in ("task", "slug", "name"))
        if not PART.fullmatch(task) or not PART.fullmatch(slug) or not skillcheck.NAME.match(name):
            raise CommandError(say("dock.sk.err.keep"))
        try:
            skillboard.intake().allow_general(root, task, slug, name, data.get("on") is not False)
        except ImportError:
            raise CommandError(say("dock.sk.err.intake")) from None
    elif op != "view":
        raise CommandError(say("dock.sk.err.op"))
    return {"view": companyview.skills_tab(root, pins.snapshot()[1]), **extra}
