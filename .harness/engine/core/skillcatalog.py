"""The skill catalog (2.0): one reader for every place the harness keeps skills, and what each skill says about when it is used.

A skill says "use me when the task touches X" with four frontmatter keys: `task-kind`, `task-domain`, `task-system`, `task-repo` (one value or several, with commas).
A place can give its skills a key by itself: a skill under `domains/<d>/skills/` has `task-domain: d`, a tool pack's skill has `task-system: <pack>`, a repository's skill has
`task-repo: <repo>`. A skill with no key at all, place included, is general: every task fits it. Keys are "and"; the values of one key are "or".

The places (`roots`): `.github/skills/` (Copilot lists these in every chat), `.harness/skills/`, `company/skills/` and `domains/<d>/skills/` of each knowledge base,
`skills/` of each active tool pack, `.github/skills/` of each registered target repository. A skill in a repository is not taken in (`taken_in: False`): the company has not
accepted it. One rule reads all of them; adding a place is one more row from `roots`. No cache: 200 skills read in about 10 ms (see test/premise.md of the goal).

Only the first 8 KB of a SKILL.md is read (the frontmatter). A file that cannot be read is left out. Nothing here raises for a broken policy: that place is left out.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Sequence, Set

from . import domainskills, skillcheck, tasks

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


class Root(NamedTuple):
    folder: Path  # the `skills/` folder
    owner: str  # one of OWNERS
    owner_name: str  # the domain, the pack, the repository, the knowledge base (company); "" for the harness
    listed: bool  # Copilot lists its skills itself
    taken_in: bool  # the company has taken them in
    own_key: str  # the key of `attrs` the place gives its skills ("" for none)
    own_value: str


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
            out.append(Root(base / GITHUB_DIR, "repo", name, False, False, "repos", name))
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


def _pages(folder: Path) -> List[Path]:
    try:
        items = sorted(folder.iterdir()) if folder.is_dir() else []
    except OSError:
        return []
    return [item / SKILL_FILE for item in items if (item / SKILL_FILE).is_file()]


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
    (a single file: its name). Folders and files that start with `.` are not read. None when it cannot be read, or has more than ORIGIN_MAX_FILES files or ORIGIN_MAX_BYTES bytes."""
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
        total, lines = 0, []
        for relative, file in sorted(files):
            data = file.read_bytes()
            total += len(data)
            if total > ORIGIN_MAX_BYTES:
                return None
            lines.append(f"{relative}\0{hashlib.sha256(data).hexdigest()}\n")
        return hashlib.sha256("".join(lines).encode("utf-8")).hexdigest()
    except OSError:
        return None


def _source(fields: Dict[str, str]) -> Optional[Dict[str, Any]]:
    origin, recorded = str(fields.get(ORIGIN_KEY, "")).strip(), str(fields.get(ORIGIN_HASH_KEY, "")).strip().lower()
    if not origin or not recorded:
        return None
    now = origin_hash(Path(origin)) if os.path.isabs(origin) else None
    return {"origin": origin, "sha256": recorded, "changed": None if now is None else now != recorded}


def _shower(root: Path) -> Any:
    """`domainskills.shown_path` for many paths: the root is resolved once."""
    here = root.resolve()

    def shown_path(path: Path) -> str:
        try:
            return path.resolve().relative_to(here).as_posix()
        except ValueError:
            return str(path)

    return shown_path


def _entry(shown_path: Any, place: Root, place_shown: str, page: Path, legal: Legal) -> Optional[Dict[str, Any]]:
    try:
        with open(page, "rb") as handle:
            text = handle.read(HEAD_BYTES).decode("utf-8", errors="replace")
    except OSError:
        return None
    fields, _body = skillcheck.frontmatter(text)
    declared = {key: words(fields, FIELD[key]) for key in KEYS}
    attrs = {key: list(value) for key, value in declared.items()}
    if place.own_key and place.own_value.lower() not in attrs[place.own_key]:
        attrs[place.own_key].insert(0, place.own_value.lower())
    unknown = legal.unknown({key: [word for word in value if not (key == place.own_key and word == place.own_value.lower())] for key, value in declared.items()})
    return {
        "name": fields.get("name") or page.parent.name, "path": shown_path(page), "folder": page.parent,
        "owner": place.owner, "owner_name": place.owner_name, "listed": place.listed, "taken_in": place.taken_in,
        "attrs": attrs, "general": not any(attrs.values()),
        "description": fields.get("description", ""), "start": "user-only" if str(fields.get("disable-model-invocation", "")).lower() == "true" else "agent",
        "source": _source(fields), "covered_by": None, "unknown": unknown,
        "place": place_shown,
    }


def entries(root: Path, owners: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
    """Every skill of every place, in the order of `roots`, by folder name inside a place. `owners`: only the places of these owners (cheaper; what covers what is then judged among those). See the fields in INTERFACE §2 of the goal; also `place`: the folder of its place, as the agent can read it.
    `covered_by`: the path of the taken-in skill with the same name that covers a skill not taken in."""
    legal = Legal(root)
    shown_path = _shower(root)
    found: List[Dict[str, Any]] = []
    for place in roots(root, owners):
        place_shown = ""
        for page in _pages(place.folder):
            place_shown = place_shown or shown_path(place.folder)
            item = _entry(shown_path, place, place_shown, page, legal)
            if item is not None:
                found.append(item)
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
    found = [item for item in entries(root) if item["taken_in"] and item["covered_by"] is None]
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
    from . import calls, config, connections, toolpacks  # noqa: PLC0415

    try:
        systems = config.policy_or_empty(root, "tools").get("systems") or {}
    except Exception:  # noqa: BLE001
        systems = {}
    systems = systems if isinstance(systems, dict) else {}
    aliases, kinds = connections.listed(root), connections.types(root)
    known = {name.lower() for name in toolpacks.listed(root)}
    names: List[str] = [str(alias) for alias in told]
    names += sorted(data["allow_conn"]) if isinstance(data.get("allow_conn"), dict) else []
    folder = str(data.get("task") or "")
    if folder.startswith(tasks.TASKS_DIR + "/"):  # `task.json` names its own folder
        names += [str(item.get("system") or "") for item in calls.read(root, folder)]
    packs: List[str] = []
    for name in names:
        pack = _pack_of(name, systems, aliases, kinds).lower()
        if pack in known and pack not in packs:
            packs.append(pack)
    by_type = {str(item.get("type")): str(item.get("toolpack") or "") for item in toolpacks.link_types(root)}
    for link in data.get("links") if isinstance(data.get("links"), list) else []:
        pack = by_type.get(str(link.get("ref") if isinstance(link, dict) else "").split(":", 1)[0], "").lower()
        if pack in known and pack not in packs:
            packs.append(pack)
    return packs


def facts_of_task(root: Path, task: str, told: Iterable[str] = ()) -> Optional[Dict[str, List[str]]]:
    """`facts` for a task by its folder name (`<name>` under `.workspace/sandbox/tasks/`). None when there is no such task."""
    data = tasks.read(root, f"{tasks.TASKS_DIR}/{task}")
    return None if data is None else facts(root, data, told)


def fits(entry: Dict[str, Any], found: Dict[str, List[str]]) -> int:
    """0: the skill does not fit the task. Else the number of keys that matched plus one (a general skill: 1), so a closer fit is a bigger number."""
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
    chosen = [item for item in (entries(root) if items is None else items) if not item["listed"] and item["covered_by"] is None and fits(item, found)]
    return sorted(chosen, key=lambda item: (-fits(item, found), item["name"], item["path"]))
