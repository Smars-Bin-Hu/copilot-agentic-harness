"""The Company tab of the knowledge base window (1.7.32): what this company's agent can do, from the files that are in place.

One section for each part of `company/`: the company itself, its tools (one block for each active tool pack), its standards and instructions. Only reads. Nothing is configured for it. The page draws it (dock.js).
Since 2.0 the skills are not here: the Skills tab has them (`skills_tab`, below), read where they are kept (core/skillcatalog.py).
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from core import config, connections, messages, reach, skillboard, skillcatalog, skillcheck, skillgroups, standards, targets, toolpacks

FIRST_LINE = 160
NO_WORD = re.compile(r"\\.")
OPTION = re.compile(r"(?<![\w-])--?[A-Za-z][\w-]*")  # `--json`, `-h`: an option is no command
WORD = re.compile(r"[A-Za-z][\w-]*")


def _json(path: Path) -> Dict[str, Any]:
    try:
        found = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def first_line(path: Path) -> str:
    """The first line with words in it, without the Markdown marks; the front matter of a file is skipped."""
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return ""
    if lines and lines[0].strip() == "---":
        end = next((index for index in range(1, len(lines)) if lines[index].strip() == "---"), None)
        lines = lines[end + 1:] if end is not None else lines
    for line in lines:
        text = line.strip().lstrip("#>*- ").strip()
        if text:
            return text if len(text) <= FIRST_LINE else text[:FIRST_LINE].rsplit(" ", 1)[0] + "..."
    return ""


# --- tools --------------------------------------------------------------------------------------------------------------------------------------------

def _text(value: Any, lang: str) -> str:
    if isinstance(value, dict):
        return str(value.get(lang) or value.get("en") or "")
    return str(value or "")


def _words(pattern: str) -> List[str]:
    """The command words a verb pattern names (`\\b(?:comment|set-state)\\b` gives comment, set-state)."""
    return list(dict.fromkeys(word for word in WORD.findall(OPTION.sub(" ", NO_WORD.sub(" ", pattern))) if len(word) > 1))


def _lines(kinds: List[Dict[str, Any]], verb: str, lang: str) -> List[Dict[str, str]]:
    """One line for each thing of this verb that a type allows: its `say` text in the language of the page, else the pattern. `{1}` in a text shows as an ellipsis."""
    out: List[Dict[str, str]] = []
    for kind in kinds:
        says = [item for item in kind.get("say") or [] if isinstance(item, dict) and item.get("pattern")]
        for entry in kind.get("verbs") or []:
            if not isinstance(entry, dict) or entry.get("verb") != verb or not entry.get("pattern"):
                continue
            found: List[str] = []
            for word in _words(str(entry["pattern"])):
                for item in says:
                    try:
                        hit = re.search(str(item["pattern"]), word + " 1 1 1")
                    except re.error:
                        continue
                    if hit:
                        found.append(re.sub(r"\{\d+\}", "…", _text(item.get("text"), lang)))
                        break
            lines = [{"text": text, "pattern": ""} for text in dict.fromkeys(found) if text]
            out += lines or [{"text": "", "pattern": str(entry["pattern"])}]
    return out


def _kinds(folder: Path) -> List[Dict[str, Any]]:
    return [found for found in (_json(path) for path in sorted((folder / "types").glob("*.json"))) if found.get("type")] if (folder / "types").is_dir() else []


def _state(lines: List[Dict[str, Any]]) -> str:
    states = [line["state"] for line in lines]
    return reach.DENIED if reach.DENIED in states else reach.FAILED if reach.FAILED in states else reach.UNKNOWN if reach.UNKNOWN in states or not states else reach.OK


def reason(line: Dict[str, Any]) -> str:
    """Why a connection was not reached, in words (the same words as the Enter screen's table)."""
    if line["state"] == reach.DENIED:
        return str(line.get("launch") or messages.text("desk.reach.why.identity"))
    return reach.failed_words(line)


def _read_names(manifest: Dict[str, Any], kinds: List[Dict[str, Any]]) -> List[str]:
    """The commands the agent may run without asking, by name: a pack that lists its `commands`, less those a write, exec or destroy verb names (1.7.35)."""
    commands = [str(one) for one in manifest.get("commands") or [] if isinstance(one, str)]
    held = {word for kind in kinds for entry in kind.get("verbs") or [] if isinstance(entry, dict) and entry.get("verb") in ("write", "exec", "destroy") for word in _words(str(entry.get("pattern") or ""))}
    return [one for one in commands if one not in held]


def _reads(manifest: Dict[str, Any], kinds: List[Dict[str, Any]]) -> int:
    """How many commands the agent may run without asking. A pack that lists its `commands`: those that no write, exec or destroy verb names (ado: 37 - 6 - 4 = 27).
    One that does not: the command words of its read verbs."""
    listed = sum(len([one for one in kind["reads"] if isinstance(one, str) and one]) for kind in kinds if isinstance(kind.get("reads"), list) and kind["reads"])  # 1.7.38: a type with lists (`reads`): its pass list is what the agent may do, a pattern each
    kinds = [kind for kind in kinds if not (isinstance(kind.get("reads"), list) and kind["reads"])]  # the verbs of such a type no longer decide whether a call passes: they are not read words
    commands = [str(one) for one in manifest.get("commands") or [] if isinstance(one, str)]
    if commands:
        held = {word for kind in kinds for entry in kind.get("verbs") or [] if isinstance(entry, dict) and entry.get("verb") in ("write", "exec", "destroy") for word in _words(str(entry.get("pattern") or ""))}
        return listed + len([one for one in commands if one not in held])
    return listed + sum(max(1, len(_words(str(entry.get("pattern") or "")))) for kind in kinds for entry in kind.get("verbs") or [] if isinstance(entry, dict) and entry.get("verb") == "read")


def tools(root: Path, lang: str) -> List[Dict[str, Any]]:
    packs = skillgroups.active_packs(root)
    if not packs:
        return []
    systems = config.policy_or_empty(root, "tools").get("systems") or {}
    seen = reach.view(root, systems) if systems else []
    listed = connections.listed(root)
    needs = toolpacks.needs_report(root)
    out: List[Dict[str, Any]] = []
    for name, item in packs.items():
        manifest, folder = item["manifest"], item["folder"]
        kinds = _kinds(folder)
        types = {str(kind["type"]): kind for kind in kinds}
        programs = [{"name": row["program"], "found": row["found"], "path": row["path"], "why": row["why"]} for row in needs.get(name, [])]  # the pack's own and its connections' sign-in ways (1.7.37)
        links: List[Dict[str, Any]] = []
        for alias, server in listed.items():
            if str(server.get("type")) not in types:
                continue
            rows = [line for line in seen if line["system"] == alias]
            via_mcp = types[str(server["type"])].get("via") == "mcp"
            state = _state(rows) if rows and not via_mcp else "none" if via_mcp else reach.UNKNOWN
            links.append({"name": alias, "type": str(server["type"]), "env": str(server.get("env") or ""), "own": bool(server.get("own")), "state": state,
                          "who": ", ".join(dict.fromkeys(line["who"] for line in rows if line.get("who"))), "why": "; ".join(dict.fromkeys(reason(line) for line in rows if line["state"] in (reach.DENIED, reach.FAILED))),
                          "at": max([str(line.get("at") or "") for line in rows] or [""]), "envs": [{"env": line["env"], "state": line["state"]} for line in rows]})
        missing: List[str] = []
        if any(kind.get("via") != "mcp" for kind in kinds) and not links:
            missing.append("connection")
        if links and all(link["state"] == reach.UNKNOWN for link in links):
            missing.append("untested")
        missing += list(dict.fromkeys(f"program:{program['name']}" for program in programs if not program["found"]))
        reads = _reads(manifest, kinds)
        out.append({"name": name, "source": str(item.get("source") or ""), "version": str(manifest.get("version") or ""), "about": str(manifest.get("description") or ""), "programs": programs, "reads": reads, "read_names": _read_names(manifest, kinds),
                    "writes": _lines(kinds, "write", lang), "execs": _lines(kinds, "exec", lang), "destroys": _lines(kinds, "destroy", lang),
                    "types": [{"type": key, "label": str(kind.get("label") or key), "via": str(kind.get("via") or "cli")} for key, kind in types.items()], "connections": links, "missing": missing})
    return out


# --- the other parts --------------------------------------------------------------------------------------------------------------------------------------

def files(folder: Path, suffix: str = ".md") -> List[Dict[str, str]]:
    try:
        found = sorted(path for path in folder.iterdir() if path.is_file() and path.suffix == suffix and path.name not in ("README.md", ".gitkeep"))
    except OSError:
        return []
    return [{"file": path.name, "first": first_line(path)} for path in found]


def instruction_state(root: Path, path_name: str, source: Path) -> str:
    """`copied` / `not-copied` for an instruction file the engine copies (`<name>.instructions.md`, to `.github/instructions/<word>-<name>.instructions.md`, 1.7.38); `never` for every other file: it is listed but nothing copies it."""
    from core import company as company_core

    if not path_name.endswith(company_core.INSTRUCTION_SUFFIX):
        return "never"
    prefix = skillcheck.company_prefix(root)
    if not prefix and path_name != company_core.MAIN_INSTRUCTION:
        return "not-copied"  # a sync cannot name the copy before the company's word is set
    return "copied" if company_core.same(source, root / company_core.INSTRUCTIONS_DIR / company_core.instruction_copy(path_name, prefix)) else "not-copied"


def instruction_copy(root: Path, path_name: str) -> str:
    """The name of the copy a sync makes, for the hover; empty for a file nothing copies."""
    from core import company as company_core

    if not path_name.endswith(company_core.INSTRUCTION_SUFFIX):
        return ""
    prefix = skillcheck.company_prefix(root)
    return company_core.instruction_copy(path_name, prefix) if prefix or path_name == company_core.MAIN_INSTRUCTION else ""


def standard_rows(folder: Path) -> List[Dict[str, Any]]:
    """The files of the standards folder, each with its state: `inplace` for a rules file, which the code-standards skill reads where it lies; `other` for the rest: not copied and not read by the harness itself."""
    read = {path.name for path in standards.rule_files(folder)}
    return [dict(row, state="inplace" if row["file"] in read else "other") for row in files(folder)]


def company(root: Path, lang: str = "") -> Dict[str, Any]:
    lang = lang or messages.language()
    folder = targets.company_folder(root)
    prefix = skillcheck.company_prefix(root)
    out: Dict[str, Any] = {"found": folder is not None, "prefix": prefix, "name": "", "version": "", "made": "", "stale": 0, "standards": [], "instructions": [], "tools": tools(root, lang),
                           "unknown_use": toolpacks.unknown_use(root), "unreadable": [{"name": one["name"], "problem": one["problem"]} for one in toolpacks.unreadable(root)]}
    if folder is None:
        return out
    config_file = _json(folder / "company.json")
    out.update(name=str(config_file.get("name") or ""), version=str(_json(folder / "manifest.json").get("version") or ""), made=str(_json(folder / "manifest.json").get("made") or ""),
               standards=standard_rows(folder / standards.COMPANY_FOLDER),
               instructions=[dict(row, state=instruction_state(root, row["file"], folder / "instructions" / row["file"]), copy=instruction_copy(root, row["file"])) for row in files(folder / "instructions")])
    try:
        from core import company as company_core

        stale = company_core.drift(root)
        out["stale"] = len(stale["stale"]) if stale else 0
    except Exception:  # noqa: BLE001 - a view must not fail for a broken copy
        pass
    return out


# --- the Skills tab -----------------------------------------------------------------------------------------------------------------------------------
# One function gives the page everything it draws; the page parses nothing. Every text that comes from a skill or from a file that was taken in is cleaned and cut here (`skillboard.clean`).

PLACES = ("harness", "shelf", "company", "domain", "pack", "repo")  # the order of the rows; the words of each are in the message table (`dock.sk.place.*`, `.when.*`)
NAME_MAX, WORD_MAX, WORDS_MAX = 120, 60, 12
CONFLICT_TEXT = 400


def place_of(entry: Dict[str, Any]) -> str:
    if entry["owner"] == "harness":
        return "harness" if entry["listed"] else "shelf"
    return str(entry["owner"])


def _taken_to(found: List[Dict[str, Any]]) -> Dict[str, Dict[str, str]]:
    """For a skill kept in a repository that a skill of the company or of a domain was made from: where it went. The origin that was recorded is the folder of the original."""
    by_folder = {}
    for entry in found:
        if entry["owner"] == "repo":
            try:
                by_folder[str(entry["folder"].resolve())] = entry
            except OSError:
                continue
    out: Dict[str, Dict[str, str]] = {}
    for entry in found:
        origin = (entry.get("source") or {}).get("origin")
        if not origin or entry["owner"] not in ("company", "domain"):
            continue
        try:
            original = by_folder.get(str(Path(origin).resolve()))
        except (OSError, ValueError):
            continue
        if original is not None:
            out[original["path"]] = {"to": entry["owner"], "name": skillboard.clean(entry["owner_name"], WORD_MAX)}
    return out


def _row(entry: Dict[str, Any], pinned: set, taken: Dict[str, Dict[str, str]]) -> Dict[str, Any]:
    source = entry.get("source") or {}
    unknown = {key: [skillboard.clean(word, WORD_MAX) for word in words[:WORDS_MAX]] for key, words in (entry.get("unknown") or {}).items()}
    to = taken.get(entry["path"])
    state = "changed" if source.get("changed") is True else "nomatch" if unknown else "covered" if entry.get("covered_by") else "taken" if to else ""  # one mark, in this order
    attrs = {key: [skillboard.clean(word, WORD_MAX) for word in (entry["attrs"].get(key) or [])[:WORDS_MAX]] for key in skillcatalog.KEYS}
    return {"name": skillboard.clean(entry["name"], NAME_MAX), "about": skillboard.first_sentence(skillboard.clean(entry.get("description"), 400)), "owner": entry["owner"], "owner_name": skillboard.clean(entry["owner_name"], WORD_MAX),
            "state": state, "pinned": entry["name"] in pinned and not entry.get("covered_by"), "pin": not entry.get("covered_by"), "attrs": attrs, "general": bool(entry["general"]), "person": entry["start"] == "user-only", "unknown": unknown,
            "origin": skillboard.clean(source.get("origin"), 200) if state == "changed" else "", "covered_by": skillboard.clean(entry.get("covered_by"), 200) if entry.get("covered_by") else "", "taken_to": to}


def _record(item: Dict[str, Any]) -> Dict[str, Any]:
    """One take-in as `core/skillintake.records` gives it, with every text cleaned and cut again: the page draws what this gives."""
    def side(found: Any) -> Dict[str, str]:
        found = found if isinstance(found, dict) else {}
        return {"text": skillboard.clean(found.get("text"), CONFLICT_TEXT), "where": skillboard.clean(found.get("where"), 200), "skill": skillboard.clean(found.get("skill"), NAME_MAX)}

    counts = item.get("counts") if isinstance(item.get("counts"), dict) else {}
    conflicts = [{"paragraph": skillboard.clean(one.get("paragraph"), 20), "theirs": side(one.get("theirs")), "ours": side(one.get("ours")), "keep": one.get("keep") if one.get("keep") in ("theirs", "ours") else ""}
                 for one in (item.get("conflicts") if isinstance(item.get("conflicts"), list) else [])[:50] if isinstance(one, dict)]
    return {"task": skillboard.clean(item.get("task"), 200), "slug": skillboard.clean(item.get("slug"), 80), "origin": skillboard.clean(item.get("origin"), 120), "origin_place": "repo" if item.get("origin_place") == "repo" else "file",
            "origin_name": skillboard.clean(item.get("origin_name"), WORD_MAX), "to": skillboard.clean(item.get("to"), 80),
            "state": item.get("state") if item.get("state") in ("sorting", "waits", "ready", "taken_in", "changed") else "sorting",
            "counts": {key: counts[key] if isinstance(counts.get(key), int) and not isinstance(counts.get(key), bool) and 0 <= counts[key] < 10 ** 6 else 0 for key in ("knowledge", "have", "add", "conflict", "new")}, "conflicts": conflicts,
            "skills": [skillboard.clean(name, NAME_MAX) for name in (item.get("skills") if isinstance(item.get("skills"), list) else [])[:20]],
            "generals": [{"name": skillboard.clean(one.get("name"), NAME_MAX), "allowed": one.get("allowed") is True} for one in (item.get("generals") if isinstance(item.get("generals"), list) else [])[:20] if isinstance(one, dict)]}  # a draft with no attribute: named in every task, so a person allows it


def takeins(root: Path) -> List[Dict[str, Any]]:
    """The take-ins of this copy, new first (`core/skillintake.records`). A copy that cannot read them shows none."""
    try:
        found = skillboard.intake().records(root)
        return [_record(item) for item in found[:20] if isinstance(item, dict)]
    except Exception:  # noqa: BLE001 - a view must not fail for a take-in it cannot read
        return []


def skills_tab(root: Path, pins: List[str]) -> Dict[str, Any]:
    """What the Skills tab draws: the six places (each: key, count, its skills), the pins (their names, and those whose skill is gone), the take-ins. `pins` is the board's memory of the pinned names: this
    function does not read the pins file."""
    found = skillcatalog.entries(root)
    pinned, taken = set(pins), _taken_to(found)
    rows: Dict[str, List[Dict[str, Any]]] = {key: [] for key in PLACES}
    for entry in found:
        rows[place_of(entry)].append(_row(entry, pinned, taken))
    for key in PLACES:
        rows[key].sort(key=lambda row: (row["owner_name"], row["name"]))
    alive = {entry["name"] for entry in found if not entry.get("covered_by")}
    return {"total": len(found), "places": [{"key": key, "count": len(rows[key]), "skills": rows[key]} for key in PLACES], "pins": list(pins), "gone": [name for name in pins if name not in alive], "takein": takeins(root)}
