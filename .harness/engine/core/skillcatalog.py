"""The skill catalog (2.0): one reader for every place the harness keeps skills, and what each skill says about when it is used.

A skill says "use me when the task touches X" with four frontmatter keys: `task-kind`, `task-domain`, `task-system`, `task-repo` (one value or several, with commas).
A place can give its skills a key by itself: a skill under `domains/<d>/skills/` has `task-domain: d`, a tool pack's skill has `task-system: <pack>`, a repository's skill has
`task-repo: <repo>`. A skill with no key at all, place included, is general: every task fits it. Keys are "and"; the values of one key are "or".

The places (`roots`): `.github/skills/` (Copilot lists these in every chat), `.harness/skills/`, `company/skills/` and `domains/<d>/skills/` of each knowledge base,
`skills/` of each active tool pack, `.github/skills/` of each registered target repository. A skill in a repository is not taken in (`taken_in: False`): the company has not
accepted it. One rule reads all of them; adding a place is one more row from `roots`.

Only the first 8 KB of a SKILL.md is read (the frontmatter). A file that cannot be opened is left out; one that is empty, has no frontmatter or is not UTF-8 is an entry with `readable: False`
(a task is never told of it: `skill check` calls it an error). A skill whose folder or SKILL.md is a link that leaves its place is not read at all (`escaping` lists them, for `skill check`).
Nothing here raises for a broken policy: that place is left out.

What a SKILL.md says (its first 8 KB, read) is kept in `.harness/runtime/skillcache.json` by the file's path, size, modification time and inode: a prompt of a task costs a `stat` per skill, not
a read. A file changed in the last FRESH_NS is read every time (a coarse clock could give a second write the same stamp). A changed, added or removed file shows at the next ask.
"""

from __future__ import annotations

import codecs
import hashlib
import json
import os
import stat as filemode
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Sequence, Set, Tuple

from . import domainskills, once, skillcheck, tasks

GITHUB_DIR = ".github/skills"  # Copilot lists every skill here, in every chat
KEPT_DIR = ".harness/skills"  # the harness's skills for one kind of task: Copilot does not look here
HEAD_BYTES = 8192
KEYS = ("kinds", "domains", "systems", "repos")  # the order of an entry's `attrs`
FIELD = {"kinds": "task-kind", "domains": "task-domain", "systems": "task-system", "repos": "task-repo"}
OWNERS = ("harness", "company", "domain", "pack", "repo")  # also the order of the places: the first of two same names is the one `page_of` gives
ORIGIN_KEY, ORIGIN_HASH_KEY = "intake-origin", "intake-sha256"  # the two lines a skill made by taking in a file carries (step 7 writes them)
ORIGIN_MAX_FILES, ORIGIN_MAX_BYTES = 50, 400 * 1024  # as the scan of `skill intake`: a bigger origin is not hashed
SKILL_FILE = "SKILL.md"
COMPANY_DIR = "company"
CACHE_FILE = "skillcache.json"  # in `.harness/runtime/`
CACHE_VERSION = 2  # change it when what is kept of a file changes
FRESH_NS = 2_000_000_000  # a file changed less than this ago is read every time and not kept (as `filecache`)
MAX_FOLDERS = 1000  # folders read in one place: the rest are counted and said (`not_read`), never read
VALUE_MAX = 1024  # characters kept of a frontmatter value (a description is cut here)
CACHE_MAX_ENTRIES, CACHE_MAX_BYTES = 5000, 2 * 1024 * 1024  # a cache over either is not written (and an over-sized file is not read)
KEPT = ("name", "description", "disable-model-invocation", "intake-origin", "intake-sha256") + tuple(FIELD.values())  # the frontmatter keys this module uses


class Root(NamedTuple):
    folder: Path  # the `skills/` folder
    owner: str  # one of OWNERS
    owner_name: str  # the domain, the pack, the repository, the knowledge base (company); "" for the harness
    listed: bool  # Copilot lists its skills itself
    taken_in: bool  # the company has taken them in
    own_key: str  # the key of `attrs` the place gives its skills ("" for none)
    own_value: str
    bound: str = ""  # a folder the real path of this place must stay in ("" for none): a repository's `.github/skills` that is a link out of the repository is not read


def words(fields: Dict[str, str], key: str) -> List[str]:
    """The values a skill names under `key` (one, or several with commas, `[]` allowed), lowercase, without repeats, in the order written."""
    out: List[str] = []
    for word in str(fields.get(key, "")).strip("[] ").split(","):
        word = word.strip().strip("[]").strip().strip("'\"").strip().lower()
        if word and word not in out:
            out.append(word)
    return out


def attr_keys(fields: Dict[str, str]) -> List[str]:
    """The `task-*` keys (of the four) a skill writes with a value: for the checks that say where a skill may be kept."""
    return [FIELD[key] for key in KEYS if words(fields, FIELD[key])]


# --- the places ------------------------------------------------------------------------------------------------------------------------------------------------

def roots(root: Path, owners: Optional[Iterable[str]] = None) -> List[Root]:
    """Every place that keeps skills, from the registers only: the harness's two folders, then for each knowledge base its company and each domain (the first knowledge base that has
    a domain wins, as `domainskills.domains`), each active tool pack, each registered repository that is not a knowledge base. One more place = one more row here.
    `owners`: only the places of these owners (the others are not even looked for)."""
    allowed = None if owners is None else set(owners)

    def want(owner: str) -> bool:
        return allowed is None or owner in allowed

    out = [Root(root / GITHUB_DIR, "harness", "", True, True, "", ""), Root(root / KEPT_DIR, "harness", "", False, True, "", "")]
    if want("company"):
        try:
            from . import targets  # noqa: PLC0415 - late: it reads the policy

            bases = targets.knowledge_bases(root)
        except Exception:  # noqa: BLE001 - a place that cannot be read is left out
            bases = []
        for name, base in bases:
            out.append(Root(base / COMPANY_DIR / "skills", "company", name, False, True, "", ""))
    if want("domain"):
        try:
            for domain, folder in domainskills.domains(root).items():
                out.append(Root(folder / domainskills.SKILLS_DIR, "domain", domain, False, True, "domains", domain))
        except Exception:  # noqa: BLE001
            pass
    if want("pack"):
        try:
            from . import toolpacks  # noqa: PLC0415

            for pack, item in sorted(toolpacks.active(root).items()):
                folder = item.get("folder")
                if isinstance(folder, Path):
                    out.append(Root(folder / "skills", "pack", pack, False, True, "systems", pack))
        except Exception:  # noqa: BLE001
            pass
    if want("repo"):
        for name, base in repo_folders(root):
            out.append(Root(base / GITHUB_DIR, "repo", name, False, False, "repos", name, str(base)))
    return [place for place in out if want(place.owner)]


def repo_folders(root: Path) -> List[Any]:
    """`[(name, folder)]` of the registered target repositories that are not knowledge bases (never the harness's own folder)."""
    try:
        from . import targets  # noqa: PLC0415

        found = targets.load(root)
        bases = {name for name, _folder in targets.knowledge_bases(root)}
        here = root.resolve()
        return [(name, repo.path) for name, repo in sorted(found.repos.items()) if name not in bases and not repo.knowledge_base and repo.path.resolve() != here]
    except Exception:  # noqa: BLE001 - a policy that cannot be read: no repository is a place
        return []


def _inside(real: str, base: str) -> bool:
    try:
        return os.path.commonpath([base, real]) == base
    except ValueError:
        return False


def _scan(folder: Path, bound: str = "") -> Tuple[List[Tuple[Path, Any, bool]], List[Path], int]:
    """`(pages, escaped, more)` of one `skills/` folder: `pages` is `[(SKILL.md, its stat, is a link)]` by folder name; `escaped` the SKILL.md files whose folder or whose own real path is outside the folder: a link
    to something elsewhere is not read as a skill of this place. `bound`: the folder this one must really be in; when `folder` really is out of it (it or a folder on the way is a link), nothing is read and `escaped` is `[folder/SKILL.md]`.
    Only the first MAX_FOLDERS names are looked at; `more` is how many were left."""
    if bound and not _inside(os.path.realpath(str(folder)), os.path.realpath(bound)):  # a link anywhere on the way out counts; the bound itself may be reached through a link
        return [], [Path(folder) / SKILL_FILE], 0
    try:
        with os.scandir(folder) as found:
            items = [(one.name, Path(one.path), one.is_symlink()) for one in found]
    except OSError:
        return [], [], 0
    items.sort(key=lambda row: os.path.normcase(row[0]))  # by name, as the paths sort; normcase: as a path sorts on Windows
    more = max(len(items) - MAX_FOLDERS, 0)
    del items[MAX_FOLDERS:]
    pages: List[Tuple[Path, Any, bool]] = []
    escaped: List[Path] = []
    base = ""
    for _name, item, linked in items:
        page = item / SKILL_FILE
        try:
            info = os.lstat(page)
        except OSError:
            continue
        link = linked or filemode.S_ISLNK(info.st_mode)
        if link:
            try:
                info = os.stat(page)
            except OSError:
                continue
            base = base or os.path.realpath(str(folder))
            if not (_inside(os.path.realpath(str(item)), base) and _inside(os.path.realpath(str(page)), base)):
                escaped.append(page)
                continue
        if filemode.S_ISREG(info.st_mode):
            pages.append((page, info, link))
    return pages, escaped, more


def not_read(root: Path, owners: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
    """The places that have more than MAX_FOLDERS folders: `[{place, owner, owner_name, count, said}]` (`count` = folders not read). `skill check` and `skill list` say it; a skill past the limit is never read."""
    from . import messages  # noqa: PLC0415

    out: List[Dict[str, Any]] = []
    with once.judgment():
        shower = _Shown(root)
        for place in roots(root, owners):
            more = _scan(place.folder, place.bound)[2]
            if more:
                where = shower.place(place.folder)[0]
                out.append({"place": where, "owner": place.owner, "owner_name": place.owner_name, "count": more, "said": messages.text("skill.unread.many", place=where, count=more, limit=MAX_FOLDERS)})
    return out


def escaping(root: Path, owners: Optional[Iterable[str]] = None) -> List[Path]:
    """The SKILL.md files of every place that are not read for a link that leaves their place: `skill check` names each as an error."""
    with once.judgment():
        return [page for place in roots(root, owners) for page in _scan(place.folder, place.bound)[1]]


# --- what is legal ---------------------------------------------------------------------------------------------------------------------------------------------

class Legal:
    """The values each key may have in this copy, for `unknown` and `skill check`: `legal[key]` is a set of lowercase words, or None when the register cannot be read (then nothing is judged unknown).
    Worked out the first time a key is asked for."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._found: Dict[str, Optional[Set[str]]] = {}

    def __getitem__(self, key: str) -> Optional[Set[str]]:
        if key not in self._found:
            try:
                self._found[key] = self._work(key)
            except Exception:  # noqa: BLE001
                self._found[key] = None
        return self._found[key]

    def _work(self, key: str) -> Optional[Set[str]]:
        if key == "kinds":
            return set(tasks.KINDS)
        if key == "domains":
            return {name.lower() for name in domainskills.domains(self.root)}
        if key == "systems":
            from . import toolpacks  # noqa: PLC0415

            return {name.lower() for name in toolpacks.listed(self.root)}
        if key == "repos":
            from . import targets  # noqa: PLC0415

            targets.load(self.root)  # raises when the policy cannot be read: then nothing is judged
            return {name.lower() for name, _folder in repo_folders(self.root)}
        return None

    def unknown(self, attrs: Dict[str, List[str]]) -> Dict[str, List[str]]:
        out: Dict[str, List[str]] = {}
        for key in KEYS:
            if attrs.get(key):
                legal = self[key]
                bad = [word for word in attrs[key] if legal is not None and word not in legal]
                if bad:
                    out[key] = bad
        return out


# --- the entries -----------------------------------------------------------------------------------------------------------------------------------------------

def origin_hash(path: Path) -> Optional[str]:
    """The hash of what a skill was made from: a file, or a folder of files, as `skill intake` records it. SHA-256 over lines `<path from the origin, `/`>\\0<file's SHA-256>\\n`, sorted by path
    (a single file: its name). Folders and files that start with `.` are not read. None when it cannot be read, or has more than ORIGIN_MAX_FILES files or ORIGIN_MAX_BYTES bytes.
    Every file is `stat`ed first and only a regular file is opened; at most the limit (plus one byte) is read from it, so a huge or special file costs nothing."""
    try:
        if path.is_file():
            files = [(path.name, path)]
        elif path.is_dir():
            files = []
            for here, folders, names in os.walk(path):
                folders[:] = sorted(name for name in folders if not name.startswith("."))
                files += [(Path(os.path.join(here, name)).relative_to(path).as_posix(), Path(here) / name) for name in sorted(names) if not name.startswith(".")]
                if len(files) > ORIGIN_MAX_FILES:
                    return None
        else:
            return None
        sized = []
        total = 0
        for relative, file in sorted(files):
            info = os.stat(file)
            if not filemode.S_ISREG(info.st_mode):
                return None  # a pipe, a device, a socket: never opened
            total += info.st_size
            if total > ORIGIN_MAX_BYTES:
                return None
            sized.append((relative, file, info.st_size))
        lines = []
        for relative, file, size in sized:
            with open(file, "rb") as handle:
                data = handle.read(size + 1)  # a file that grew since the `stat` is not read whole
            if len(data) > size:
                return None
            lines.append(f"{relative}\0{hashlib.sha256(data).hexdigest()}\n")
        return hashlib.sha256("".join(lines).encode("utf-8")).hexdigest()
    except OSError:
        return None


def _source(origin: str, recorded: str) -> Optional[Dict[str, Any]]:
    origin, recorded = str(origin).strip(), str(recorded).strip().lower()
    if not origin or not recorded:
        return None
    now = origin_hash(Path(origin)) if os.path.isabs(origin) else None
    return {"origin": origin, "sha256": recorded, "changed": None if now is None else now != recorded}


class _Shown:
    """`domainskills.shown_path` for many paths: the harness folder is resolved once, and so is each place; a skill that is not a link is `<place>/<folder>/SKILL.md` with no `resolve` of its own."""

    def __init__(self, root: Path) -> None:
        self.here = root.resolve()

    def path(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.here).as_posix()
        except ValueError:
            return str(path)

    def place(self, folder: Path) -> Tuple[str, bool]:
        """`(the place as the agent reads it, whether it is inside the harness folder)`; outside it, a page is its path as it is."""
        try:
            return folder.resolve().relative_to(self.here).as_posix(), True
        except ValueError:
            return str(folder), False


class _Cache:
    """What the frontmatter of each SKILL.md says, kept in the runtime folder by `(path, size, modification time, inode)`. Never raises: a cache that cannot be read or written is no cache."""

    def __init__(self, root: Path) -> None:
        self.path = root / ".harness" / "runtime" / CACHE_FILE
        self.files: Dict[str, Any] = {}
        self.dirty = False
        self.now = time.time_ns()
        try:
            if os.path.getsize(self.path) > CACHE_MAX_BYTES:
                return  # too big to trust: read nothing, and `save` writes a bounded one
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("version") == CACHE_VERSION and isinstance(data.get("files"), dict):
                self.files = data["files"]
        except (OSError, ValueError):
            pass

    def parsed(self, page: Path, info: Any) -> Optional[Dict[str, Any]]:
        key = str(page)
        stamp = [info.st_size, info.st_mtime_ns, info.st_ino]
        held = self.files.get(key)
        if isinstance(held, list) and len(held) == 2 and held[0] == stamp and isinstance(held[1], dict):
            return held[1]
        found = _parse(page)
        if found is not None and self.now - info.st_mtime_ns > FRESH_NS:
            self.files[key] = [stamp, found]
            self.dirty = True
        return found

    def save(self, seen: Optional[Set[str]]) -> None:
        """`seen`: the files of this ask when it asked for every place; what is not among them is gone, and goes from the cache."""
        if seen is not None:
            gone = [key for key in self.files if key not in seen]
            for key in gone:
                del self.files[key]
            self.dirty = self.dirty or bool(gone)
        if not self.dirty:
            return
        if len(self.files) > CACHE_MAX_ENTRIES:
            return  # over the bound: not written
        try:
            from .state import atomic_write  # noqa: PLC0415 - only when something changed

            if len(json.dumps(self.files, separators=(",", ":"))) > CACHE_MAX_BYTES:
                return
            atomic_write(self.path, {"version": CACHE_VERSION, "files": self.files}, compact=True)
        except Exception:  # noqa: BLE001 - no cache is the worst
            pass


def _parse(page: Path) -> Optional[Dict[str, Any]]:
    """What a SKILL.md says, from its first HEAD_BYTES: the keys of `KEPT`, and `readable` (UTF-8, with a frontmatter that has a key). None when the file cannot be opened."""
    try:
        with open(page, "rb") as handle:
            raw = handle.read(HEAD_BYTES)
    except OSError:
        return None
    ok = True
    try:
        text = codecs.getincrementaldecoder("utf-8")().decode(raw, final=len(raw) < HEAD_BYTES)  # a character cut by the 8 KB limit is no fault
    except UnicodeDecodeError:
        text, ok = raw.decode("utf-8", errors="replace"), False
    fields, _body = skillcheck.frontmatter(text)
    return {"readable": ok and bool(fields), "fields": {key: str(fields[key])[:VALUE_MAX] for key in KEPT if key in fields}}


def _entry(shown_path: str, place: Root, place_shown: str, page: Path, parsed: Dict[str, Any], legal: Optional[Legal]) -> Dict[str, Any]:
    fields = parsed["fields"]
    declared = {key: words(fields, FIELD[key]) for key in KEYS}
    attrs = {key: list(value) for key, value in declared.items()}
    if place.own_key and place.own_value.lower() not in attrs[place.own_key]:
        attrs[place.own_key].insert(0, place.own_value.lower())
    unknown = legal.unknown({key: [word for word in value if not (key == place.own_key and word == place.own_value.lower())] for key, value in declared.items()}) if legal is not None else {}
    return {
        "name": fields.get("name") or page.parent.name, "path": shown_path, "folder": page.parent,
        "owner": place.owner, "owner_name": place.owner_name, "listed": place.listed, "taken_in": place.taken_in,
        "attrs": attrs, "general": not any(attrs.values()), "readable": bool(parsed.get("readable")),
        "description": fields.get("description", ""), "start": "user-only" if str(fields.get("disable-model-invocation", "")).lower() == "true" else "agent",
        "source": _source(fields.get(ORIGIN_KEY, ""), fields.get(ORIGIN_HASH_KEY, "")), "covered_by": None, "unknown": unknown,
        "place": place_shown,
    }


def entries(root: Path, owners: Optional[Iterable[str]] = None, with_unknown: bool = True) -> List[Dict[str, Any]]:
    """Every skill of every place, in the order of `roots`, by folder name inside a place. `owners`: only the places of these owners (cheaper; what covers what is then judged among those). See the fields in INTERFACE §2 of the goal; also `place`: the folder of its place, as the agent can read it,
    and `readable` (False: empty, no frontmatter or not UTF-8). `with_unknown` False: `unknown` is left empty (a task does not need it; it looks at the registers).
    `covered_by`: the path of the taken-in skill with the same name that covers a skill not taken in."""
    with once.judgment():  # the policies and the knowledge bases are read once for this ask
        legal = Legal(root) if with_unknown else None
        shower = _Shown(root)
        cache = _Cache(root)
        seen: Set[str] = set()
        found: List[Dict[str, Any]] = []
        for place in roots(root, owners):
            pages = _scan(place.folder, place.bound)[0]
            place_shown, inside = shower.place(place.folder) if pages else ("", True)
            for page, info, link in pages:
                seen.add(str(page))
                parsed = cache.parsed(page, info)
                if parsed is None:
                    continue
                shown = shower.path(page) if link else f"{place_shown}/{page.parent.name}/{SKILL_FILE}" if inside else str(page)
                found.append(_entry(shown, place, place_shown, page, parsed, legal))
        cache.save(seen if owners is None else None)
    taken: Dict[str, str] = {}
    for item in found:
        if item["taken_in"]:
            taken.setdefault(item["name"], item["path"])
    for item in found:
        if not item["taken_in"]:
            item["covered_by"] = taken.get(item["name"])
    return found


def twice(found: Sequence[Dict[str, Any]]) -> Dict[str, List[str]]:
    """`{name: [path, ...]}` of the names that two or more taken-in skills have: `skill check` makes it an error, and a person renames one."""
    by_name: Dict[str, List[str]] = {}
    for item in found:
        if item["taken_in"]:
            by_name.setdefault(item["name"], []).append(item["path"])
    return {name: paths for name, paths in by_name.items() if len(paths) > 1}


def shown(item: Dict[str, Any]) -> Dict[str, Any]:
    """An entry for JSON: the folder is left out (`path` is the SKILL.md)."""
    return {key: value for key, value in item.items() if key != "folder"}


def shown_outside(item: Dict[str, Any], legal: Legal) -> Optional[Dict[str, Any]]:
    """An entry of a skill that is not taken in, for JSON, with no free text of the outside: the name only when it is a legal skill name (else the folder's name when that is legal, else None: the caller counts it),
    and the attribute values only when the register knows them (cannot judge: dropped). `unknown` is dropped, `description` and `source` are blanked."""
    name = next((one for one in (item["name"], item["folder"].name) if skillcheck.legal_name(one)), None)
    if name is None:
        return None
    attrs = {key: [word for word in item["attrs"].get(key, []) if legal[key] is not None and word in legal[key]] for key in KEYS}
    return {**shown(item), "name": name, "attrs": attrs, "general": not any(attrs.values()), "unknown": {}, "description": "", "source": None}


def page_of(root: Path, name: str, owners: Optional[Iterable[str]] = None) -> Optional[Path]:
    """The SKILL.md of a skill by its name (a plain name: never a path), in any place; of two with one name, the one that is not covered, the first place first. `owners`: only places of these owners."""
    if not skillcheck.NAME.match(name or ""):
        return None
    allowed = None if owners is None else set(owners)
    found = [item for item in entries(root, owners) if (item["name"] == name or item["folder"].name == name) and (allowed is None or item["owner"] in allowed)]
    pick = next((item for item in found if item["covered_by"] is None), None)
    return pick["folder"] / SKILL_FILE if pick else None


def weight(items: Iterable[Dict[str, Any]]) -> Dict[str, int]:
    count = size = 0
    for item in items:
        count += 1
        size += len(str(item["name"]).encode("utf-8")) + len(str(item["description"]).encode("utf-8"))
    return {"skills": count, "bytes": size}


def budget(root: Path) -> Dict[str, Any]:
    """What a skill costs the agent, in three groups of taken-in skills: `every_chat` (Copilot lists them, in every chat), `every_task` (no attribute: named in every task), `on_demand` (the rest:
    named only in a task they fit). Each `{skills, bytes}`, the bytes being those of the names and descriptions. A skill another place covers is not counted."""
    found = [item for item in entries(root, with_unknown=False) if item["taken_in"] and item["covered_by"] is None and item["readable"]]
    return {"every_chat": weight(item for item in found if item["listed"]),
            "every_task": weight(item for item in found if item["general"] and not item["listed"]),
            "on_demand": weight(item for item in found if not item["general"] and not item["listed"])}


# --- what a task touches ---------------------------------------------------------------------------------------------------------------------------------------

def _pack_of(name: str, systems: Dict[str, Any], aliases: Dict[str, Any], kinds: Dict[str, Any]) -> str:
    """The tool pack of a system name (a connection's alias, or a system of the tools policy)."""
    pack = str((systems.get(name) or {}).get("toolpack") or "") if isinstance(systems.get(name), dict) else ""
    if pack:
        return pack
    server = aliases.get(name)
    return str((kinds.get(str(server.get("type"))) or {}).get("toolpack") or "") if isinstance(server, dict) else ""


def facts(root: Path, data: Dict[str, Any], told: Iterable[str] = ()) -> Dict[str, List[str]]:
    """What a task touches, from its `.task/task.json` (`data`) and the connection aliases the chat has met (`told`): `{kinds, domains, repos, systems}`, lowercase. A fact that cannot be worked
    out is left empty: this only helps, it never stops anything. `systems` are tool packs: of the connections told, of those the person opened for the task, of the calls the gate let through,
    and of the links the task holds."""
    out: Dict[str, List[str]] = {"kinds": [], "domains": [], "repos": [], "systems": []}
    data = data if isinstance(data, dict) else {}

    def add(key: str, value: Any) -> None:
        word = str(value or "").strip().lower()
        if word and word not in out[key]:
            out[key].append(word)

    add("kinds", data.get("kind"))
    for value in data.get("domains") if isinstance(data.get("domains"), list) else []:
        add("domains", value)
    with once.judgment():  # the policies and the knowledge bases are read once for these facts
        try:
            from . import targets  # noqa: PLC0415

            bases = {name for name, _folder in targets.knowledge_bases(root)}
            for name in data.get("targets") if isinstance(data.get("targets"), dict) else []:
                if name not in bases:
                    add("repos", name)
        except Exception:  # noqa: BLE001
            pass
        try:
            out["systems"] = _systems(root, data, told)
        except Exception:  # noqa: BLE001
            pass
    return out


def _systems(root: Path, data: Dict[str, Any], told: Iterable[str]) -> List[str]:
    """The tool packs a task touches. Nothing is looked up when it has met no connection, opened none, made no call and holds no link (the common prompt). A name that is a connection's alias gets its
    pack from the connection's type; only a name that is not one asks the tools policy, which is the dear part (every pack's rules, every connection)."""
    from . import calls  # noqa: PLC0415

    names: List[str] = [str(alias) for alias in told]
    names += sorted(data["allow_conn"]) if isinstance(data.get("allow_conn"), dict) else []
    folder = str(data.get("task") or "")
    if folder.startswith(tasks.TASKS_DIR + "/"):  # `task.json` names its own folder
        names += [str(item.get("system") or "") for item in calls.read(root, folder)]
    names = [name for name in names if name]
    links = [link for link in data.get("links") if isinstance(link, dict)] if isinstance(data.get("links"), list) else []
    if not names and not links:
        return []
    from . import config, connections, toolpacks  # noqa: PLC0415

    aliases = connections.listed(root)
    kinds = connections.types(root) if any(name in aliases for name in names) else {}
    known = {name.lower() for name in toolpacks.listed(root)}
    systems: Optional[Dict[str, Any]] = None
    packs: List[str] = []
    for name in names:
        pack = _pack_of(name, {}, aliases, kinds).lower() if name in aliases else ""
        if pack not in known:  # not a connection's alias, or its type names no pack here: the tools policy says (`_pack_of`)
            if systems is None:
                try:
                    systems = config.policy_or_empty(root, "tools").get("systems") or {}
                except Exception:  # noqa: BLE001
                    systems = {}
                systems = systems if isinstance(systems, dict) else {}
            pack = _pack_of(name, systems, aliases, kinds).lower()
        if pack in known and pack not in packs:
            packs.append(pack)
    if links:
        by_type = {str(item.get("type")): str(item.get("toolpack") or "") for item in toolpacks.link_types(root)}
        for link in links:
            pack = by_type.get(str(link.get("ref") or "").split(":", 1)[0], "").lower()
            if pack in known and pack not in packs:
                packs.append(pack)
    return packs


def facts_of_task(root: Path, task: str, told: Iterable[str] = ()) -> Optional[Dict[str, List[str]]]:
    """`facts` for a task by its folder name (`<name>` under `.workspace/sandbox/tasks/`). None when there is no such task."""
    data = tasks.read(root, f"{tasks.TASKS_DIR}/{task}")
    return None if data is None else facts(root, data, told)


def covers_all(attrs: Dict[str, List[str]], legal: Any) -> bool:
    """True when the attributes name every legal value of some key (all task kinds, every domain): such a skill fits every task, as wide as one with no attribute. `legal[key]` is a set or None (not
    judged); a key with fewer than two legal values is not judged, so a company with one domain is not told its domain skills are general."""
    for key in KEYS:
        wanted = {str(word).lower() for word in attrs.get(key) or []}
        try:
            every = legal[key]
        except Exception:  # noqa: BLE001 - a register that cannot be read judges nothing here
            every = None
        if wanted and every is not None and len(every) >= 2 and every <= wanted:
            return True
    return False


def fits(entry: Dict[str, Any], found: Dict[str, List[str]]) -> int:
    """0: the skill does not fit the task. Else the number of keys that matched plus one (a general skill: 1), so a closer fit is a bigger number."""
    if not entry.get("readable", True):  # empty, no frontmatter, not UTF-8: it says nothing of when it is used, so no task is told of it
        return 0
    score = 1
    for key in KEYS:
        wanted = entry["attrs"].get(key) or []
        if not wanted:
            continue
        have = {str(word).lower() for word in found.get(key) or []}
        if not have.intersection(wanted):
            return 0
        score += 1
    return score


def for_task(root: Path, found: Dict[str, List[str]], items: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """The skills that fit a task and that Copilot does not list, not covered by another: the closest fit first, then by name. A skill with `taken_in: False` (in a repository) is in it too:
    the caller tells it apart by `taken_in`. `items`: the entries, when the caller has them already."""
    chosen = [item for item in (entries(root, with_unknown=False) if items is None else items) if not item["listed"] and item["covered_by"] is None and fits(item, found)]
    return sorted(chosen, key=lambda item: (-fits(item, found), item["name"], item["path"]))
