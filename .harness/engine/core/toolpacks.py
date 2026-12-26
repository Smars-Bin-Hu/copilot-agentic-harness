"""Tool packs (1.7.12): what lets the agent work with one outside tool (a ticket board, a pipeline service), as one folder a team installs.

The harness knows no tool pack. A tool pack brings what the harness already reads, each in its usual form:

  toolpack.json   {"schema_version": 1, "name", "version", "harness": the lowest harness version it works with, "description",
                    "needs": {"programs": [...], "trust": [variables that name the CA bundle for its program]}}
  kinds/*.json     kinds of server (core.servers): a ticket board is a "server" with an org and a project, reached by the tool's own sign-in
  systems.json     {"systems": {...}}: systems of the tools policy written by hand; layered after the company pack's, before tools.override.json
  skills/<name>-*  skills, read where they lie (2.0: `core.skillcatalog`; before 2.0 they were copied to `.github/skills/`). Each starts with the tool pack's name, so two never clash
  "sources" in toolpack.json {<key>: {"label", "type", "query", "command", "limit", "kind", "playbooks"}}: what the board may look at for events (`core.sources`)
  "links" in toolpack.json   {<type>: {"label", "kind", "url"}} (1.7.15): a task can name an item of the tool (`<type>:<id>`, `harness task link`);
                   `url` is filled with `{id}` and the fields of the first server of `kind` (`{org}`, `{project}`). The board shows a chip that opens it
  "mcp" in toolpack.json   {"tools": [{"pattern": <regular expression on the tool's name>, "verb": read|write|exec|destroy}]} (1.7.14): the gate
                   lets a read through, makes Copilot ask the person before a write or an exec, and refuses a destroy. An MCP tool no tool pack names is
                   not judged. Not the outbox: the harness cannot run an MCP call again for the person

There is no installed copy (1.7.30). A pack is read where it lies:

  .harness/toolpacks/<name>/               the factory packs, shipped with the harness (a guardrail path: read only for the agent)
  <knowledge base>/company/tools/packs.json   {"use": ["ado", ...]}: the factory packs this company turns on
  <knowledge base>/company/tools/packs/<name>/ a pack the company wrote (always on)
  .harness/runtime/toolpacks.json `paths`    folders this computer added to try a pack (`harness toolpack add <folder>`)

Its types, rules, `bin/` and MCP servers are read in place. A pack that is off still guards its connections (1.7.38): while a connection uses a type
of an off pack, the gate reads that pack's types, rules and MCP rules (`guarded`); turning a pack off takes back only its `bin/` on the PATH. Nothing is copied (2.0): a pack's skills are read in the pack, under their own names, and show for a task
that touches the pack. `sync_skills` (run by `company sync`) only moves the copies an older version put in `.github/skills/` to a backup folder, and only a copy that is the same as its source
(`company.take_back_old`). `.harness/runtime/toolpacks.json` `packs` keeps the version (`ado 0.4.5 -> 0.5.0 updated`), the MCP servers, and the old copies that stay. To update the harness is to unzip it over the old one.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import filecache, messages, meter, procenv, skillcheck, targets, treewatch
from .paths import runtime_dir, utc_now
from .registry import harness_version

FOLDER = Path(".harness") / "toolpacks"
MANIFEST = "toolpack.json"
TYPES = "types"  # the connection types it brings
RULES = "rules.json"  # gate rules written by hand
MCP_FILE = "mcp.json"  # MCP servers for VS Code, `{"servers": {...}}`: added to .vscode/mcp.json only where MCP is allowed (1.7.17)
VSCODE_MCP = Path(".vscode") / "mcp.json"
COMPANY_PACKS = Path("tools") / "packs"  # where the company pack keeps the packs it wrote
USE_FILE = Path("tools") / "packs.json"  # `{"use": [...]}`: the factory packs the company turns on
LEDGER = "toolpacks.json"  # in .harness/runtime/
SKILLS_DIR = Path(".github") / "skills"
NAME = re.compile(r"^[a-z][a-z0-9]{1,30}$")  # one word: it starts the names of the tool pack's skills (`<name>-...`)
BACKUP_DIR = "toolpack-backup"
MCP_VERBS = ("read", "write", "exec", "destroy")
COMPANY = "company"
HARNESS = "harness"
TEXT_SUFFIXES = (".md", ".txt", ".json", ".yaml", ".yml")  # the files of a skill in which a pack's own skill names are renamed
SKIP_FILES = {".DS_Store", "Thumbs.db"}
UPDATED_SHOWN_DAYS = 7


class ToolpackError(Exception):
    pass


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, **values)


def _numbers(version: str) -> tuple:
    from .registry import version_numbers

    return version_numbers(version)  # `1.9.0-beta` is 1.9.0, not (0,)


# --- reading ----------------------------------------------------------------------------------------------------------------------------------------------

def manifest(folder: Path) -> Dict[str, Any]:
    try:
        found = json.loads(filecache.read_text(folder / MANIFEST, "utf-8-sig"))
    except FileNotFoundError:
        raise ToolpackError(say("toolpack.not_a_pack", folder=folder.name or str(folder))) from None
    except (OSError, ValueError) as error:
        raise ToolpackError(say("toolpack.manifest.bad", folder=folder.name, error=error)) from None
    if not isinstance(found, dict):
        raise ToolpackError(say("toolpack.manifest.bad", folder=folder.name, error="not an object"))
    return found


def _id_form_ok(spec: Dict[str, Any]) -> bool:
    """The optional `id` (a pattern the id of a link must match as a whole) and `example` (a sample id) of a link type (1.7.38, F1 L6): `id` compiles, `example` is a text, and fits `id` when both are given."""
    form, example = spec.get("id"), spec.get("example")
    if form is None and example is None:
        return True
    try:
        if form is not None and (not isinstance(form, str) or not re.compile(form).pattern):
            return False
        if example is not None and (not isinstance(example, str) or not LINK.match(f"a:{example}") or (isinstance(form, str) and not re.fullmatch(form, example))):
            return False
    except re.error:
        return False
    return True


def problems(root: Path, folder: Path) -> List[str]:
    """What keeps this folder from being installed here; empty when it may be."""
    from . import connections, sources, systems  # they read this module's installed kinds and systems

    try:
        found = manifest(folder)
    except ToolpackError as error:
        return [str(error)]
    out: List[str] = []
    name = str(found.get("name") or "")
    if not NAME.match(name) or name in skillcheck.RESERVED or name == skillcheck.effective_prefix(root):
        out.append(say("toolpack.name.bad", name=name or "-"))
    if not found.get("version"):
        out.append(say("toolpack.version.none"))
    lowest = str(found.get("harness") or "")
    if lowest and _numbers(lowest) > _numbers(harness_version(root)):
        out.append(say("toolpack.harness.old", wanted=lowest, have=harness_version(root)))
    needs = found.get("needs") or {}
    if not isinstance(needs, dict) or not all(isinstance(needs.get(key, []), list) for key in ("programs", "trust")):
        out.append(say("toolpack.needs.bad"))
    commands = found.get("commands")
    if commands is not None and (not isinstance(commands, list) or not all(isinstance(one, str) and one for one in commands)):
        out.append(say("toolpack.commands.bad"))
    mcp = found.get("mcp") or {}
    if not isinstance(mcp, dict) or not isinstance(mcp.get("tools", []), list):
        out.append(say("toolpack.mcp.bad", rule="mcp.tools"))
    if (folder / MCP_FILE).is_file():
        try:
            listed = json.loads((folder / MCP_FILE).read_text(encoding="utf-8-sig")).get("servers")
            if not isinstance(listed, dict) or not listed or not all(isinstance(spec, dict) for spec in listed.values()):
                raise ValueError("`servers` is an object of servers")
        except (OSError, ValueError, AttributeError) as error:
            out.append(f"{MCP_FILE}: {error}")
    links = found.get("links") or {}
    if not isinstance(links, dict) or any(not re.match(r"^[a-z][a-z0-9]{0,15}$", str(key)) or not isinstance(spec, dict) or not str(spec.get("url") or "").startswith(("https://", "{url}")) or not _id_form_ok(spec) for key, spec in links.items()):
        out.append(say("toolpack.links.bad"))
    out.extend(provides_problems(folder, found, name))
    out.extend(company_files_problems(folder, found))
    out.extend(sources.problems_of(folder, found))
    for index, rule in enumerate((mcp.get("tools") or []) if isinstance(mcp, dict) else []):
        try:
            ok = isinstance(rule, dict) and rule.get("verb") in MCP_VERBS and bool(re.compile(str(rule.get("pattern") or "")).pattern)
        except re.error:
            ok = False
        if not ok:
            out.append(say("toolpack.mcp.bad", rule=f"mcp.tools[{index}]"))
    for path in types_of(folder):
        try:
            kind = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as error:
            out.append(f"types/{path.name}: {error}")
            continue
        out.extend(f"types/{path.name}: {problem}" for problem in connections.type_problems(kind))
    if (folder / RULES).is_file():
        try:
            listed = json.loads((folder / RULES).read_text(encoding="utf-8-sig")).get("systems")
            out.extend(f"rules.json: {problem}" for problem in systems.validate(listed or {}))
        except (OSError, ValueError, AttributeError) as error:
            out.append(f"rules.json: {error}")
    for skill in _skills(folder):
        company = skillcheck.effective_prefix(root)
        owner = name if skill.name.startswith(name + "-") else company if company and skill.name.startswith(f"{company}-{name}-") else ""  # the company's prefix may lead (1.7.18)
        if not owner:
            out.append(say("toolpack.skill.prefix", skill=skill.name, name=name, company=company or "<prefix>"))
            continue
        out.extend(f"skills/{skill.name}: {problem}" for problem in skillcheck.check(skill, owner)["errors"])
    return out


# --- abilities and company files (the standard of docs/13, section 4) ------------------------------------------------------------------------------------
# The harness core names no pack. A general flow that needs an outside system asks `provider` for the pack that `provides` the ability; a pack names the files of
# `company/` it needs in `company_files`, and the harness puts their templates when the pack is turned on and reports their state (Get ready, doctor).

ABILITY = re.compile(r"^[a-z][a-z_]{1,30}$")
ABILITIES = {"pull_request": "remotes", "ticket_note": "links", "report_post": "links"}  # each ability the harness asks for, and the key its entries are matched by
BY_HARNESS = ("report_post",)  # abilities the harness runs itself: no agent reads a skill for them
CHECK_TIMEOUT = 120  # seconds for a pack's check of one company file (the person, 2026-12-17: 15 s was too short for a fresh process on a slow work computer)
_CHECKED: Dict[tuple, Tuple[str, str]] = {}  # (pack, file, mtime, size, check) -> (state, problem): a check runs again only when the file changed


def _pack_skill(folder: Path, name: str, skill: str) -> Optional[str]:
    """The folder name of the pack's skill `skill` (`<name>-<skill>`, or with the company's prefix before it), or None when the pack has none."""
    for one in _skills(folder):
        if one.name == f"{name}-{skill}" or one.name.endswith(f"-{name}-{skill}"):
            return one.name
    return None


def provides_problems(folder: Path, found: Dict[str, Any], name: str) -> List[str]:
    """What is wrong in `provides` of a manifest: `{ability: {"skill": <skill of the pack, without the pack's name>, <match key>: [...]}}`."""
    provides = found.get("provides")
    if provides is None:
        return []
    if not isinstance(provides, dict):
        return [say("toolpack.provides.bad")]
    out: List[str] = []
    for ability, spec in provides.items():
        if not ABILITY.match(str(ability)) or str(ability) not in ABILITIES:
            out.append(say("toolpack.provides.unknown", ability=ability, known=", ".join(sorted(ABILITIES))))
            continue
        by_harness = str(ability) in BY_HARNESS
        if not isinstance(spec, dict) or (not by_harness and (not isinstance(spec.get("skill"), str) or not spec["skill"])):
            out.append(say("toolpack.provides.skill", ability=ability))
            continue
        if not by_harness and not _pack_skill(folder, name, spec["skill"]):
            out.append(say("toolpack.provides.noskill", ability=ability, skill=f"{name}-{spec['skill']}"))
        key = ABILITIES[str(ability)]
        match = spec.get(key)
        if not isinstance(match, list) or not match or not all(isinstance(one, str) and one.strip() for one in match):
            out.append(say("toolpack.provides.match", ability=ability, key=key))
        if str(ability) == "ticket_note":
            out.extend(_ticket_note_problems(spec))
        if str(ability) == "report_post":
            out.extend(_report_post_problems(spec))
    return out


REPORT_HOLES = {"command": {"conn", "id", "ref", "file"}, "attach": {"file"}}


def _report_post_problems(spec: Dict[str, Any]) -> List[str]:
    """What is wrong in the extra keys of `provides.report_post`: `command` with every one of its holes and no other; `attach` (absent: the pack attaches nothing) with `{file}`."""
    out: List[str] = []
    for key, holes in REPORT_HOLES.items():
        text = spec.get(key, "" if key == "attach" else None)
        if text == "" and key == "attach":
            continue
        if not isinstance(text, str) or set(re.findall(r"\{(\w+)\}", text)) != holes or any(mark in text for mark in "$`\n\r|<>;&"):
            out.append(say("toolpack.provides.report", key=key, holes=", ".join("{%s}" % one for one in sorted(holes))))
    return out


def _ticket_note_problems(spec: Dict[str, Any]) -> List[str]:
    """What is wrong in the extra keys of `provides.ticket_note`: `command` (with `{id}`, `{note}`, `{task}`) and `notes` (a list of `{event, note, kinds?}`)."""
    out: List[str] = []
    command = spec.get("command")
    if not isinstance(command, str) or not all(mark in command for mark in ("{id}", "{note}", "{task}")):
        out.append(say("toolpack.provides.note.command"))
    notes = spec.get("notes")
    if not isinstance(notes, list) or not notes:
        return out + [say("toolpack.provides.note.notes")]
    for one in notes:
        kinds = one.get("kinds") if isinstance(one, dict) else None
        if not isinstance(one, dict) or not isinstance(one.get("event"), str) or not one["event"].strip() or not isinstance(one.get("note"), str) or not one["note"].strip() \
                or (kinds is not None and (not isinstance(kinds, list) or not all(isinstance(kind, str) and kind for kind in kinds))):
            out.append(say("toolpack.provides.note.entry"))
            break
    return out


def _inside(base: Path, raw: str) -> Optional[Path]:
    """`base / raw` when `raw` is a relative path that stays inside `base`; None otherwise."""
    if not raw or raw.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", raw) or any(part == ".." for part in re.split(r"[\\/]", raw)):
        return None
    return base / Path(*re.split(r"[\\/]", raw))


def _check_program(folder: Path, check: str, path: str = "{path}") -> Optional[List[str]]:
    """The words to run a company file's check with: the first word is a program of the pack's `bin/`; `{path}` in a word is the file (put in after the
    words are split, so a path with spaces or backslashes stays one word). None when the pack has no such program."""
    import shlex

    try:
        words = [word.replace("{path}", path) for word in shlex.split(check)]
    except ValueError:
        return None
    if not words or "/" in words[0] or "\\" in words[0]:
        return None
    program = folder / "bin" / words[0]
    if program.is_file():
        try:
            first = program.read_bytes()[:200].split(b"\n", 1)[0]
        except OSError:
            first = b""
        if b"python" in first:  # a Python program runs with this Python on every system (its `.cmd` is for the agent's terminal)
            import sys

            return [sys.executable, str(program), *words[1:]]
    found = shutil.which(words[0], path=str(folder / "bin"))
    return [found, *words[1:]] if found else None


def company_files_problems(folder: Path, found: Dict[str, Any]) -> List[str]:
    """What is wrong in `company_files`: `[{"path": <under company/>, "template": <file of the pack>, "label": <words>, "check": <program of bin/ and its words>}]`."""
    listed_files = found.get("company_files")
    if listed_files is None:
        return []
    if not isinstance(listed_files, list):
        return [say("toolpack.files.bad")]
    out: List[str] = []
    for index, spec in enumerate(listed_files):
        where = f"company_files[{index}]"
        if not isinstance(spec, dict) or not isinstance(spec.get("label"), str) or not spec["label"].strip():
            out.append(say("toolpack.files.entry", where=where))
            continue
        if not isinstance(spec.get("path"), str) or _inside(Path("company"), spec["path"]) is None or not Path(spec["path"]).name or spec["path"].strip("./\\") == "":
            out.append(say("toolpack.files.path", where=where))
        template = _inside(folder, spec["template"]) if isinstance(spec.get("template"), str) else None
        if template is None or not template.is_file():
            out.append(say("toolpack.files.template", where=where, template=spec.get("template") or "-"))
        check = spec.get("check")
        if check is not None and (not isinstance(check, str) or _check_program(folder, check) is None):
            out.append(say("toolpack.files.check", where=where))
    return out


def _host(url: str) -> str:
    """The host of a git remote's address: `https://host/...`, `ssh://user@host:22/...` or `user@host:path`, in small letters; "" when it has none."""
    text = url.strip()
    hit = re.match(r"^[a-z][a-z0-9+.-]*://(?:[^@/]*@)?([^/:?#]+)", text, re.I) or re.match(r"^(?:[^@/\s]+@)?([^/:\s]+):(?!//)", text)
    return hit.group(1).lower() if hit else ""


def _order(root: Path, packs: Dict[str, Any]) -> List[str]:
    """The packs that are on, those of `company/tools/packs.json` `use` first: when two offer the same, the first wins."""
    return [name for name in use_list(root) if name in packs] + [name for name in packs if name not in use_list(root)]


def provider(root: Path, ability: str, remote_url: str) -> Optional[Dict[str, str]]:
    """The pack that is on and `provides` `ability` for this remote: `{"pack", "skill"}` (the skill's name as the agent knows it), or None. Two packs match: the one named first in
    `company/tools/packs.json` `use`, then the company's own and the folders added here, in the order `listed` reads them."""
    from fnmatch import fnmatchcase

    host = _host(remote_url)
    key = ABILITIES.get(ability)
    if not host or not key:
        return None
    packs = active(root)
    order = _order(root, packs)
    for name in order:
        spec = (packs[name]["manifest"].get("provides") or {}).get(ability) if isinstance(packs[name]["manifest"].get("provides"), dict) else None
        if not isinstance(spec, dict) or not isinstance(spec.get(key), list) or not isinstance(spec.get("skill"), str):
            continue
        if any(isinstance(one, str) and fnmatchcase(host, one.strip().lower()) for one in spec[key]):
            skill = _pack_skill(packs[name]["folder"], name, spec["skill"])
            if skill:
                return {"pack": name, "skill": skill}
    return None


def ticket_notes(root: Path) -> Dict[str, Dict[str, Any]]:
    """The `ticket_note` specs of the packs that are on, by link prefix: `{prefix: {"pack", "command", "notes"}}`. When two packs name a prefix, the one named first in `use` wins (as `provider` does)."""
    packs = active(root)
    order = _order(root, packs)
    out: Dict[str, Dict[str, Any]] = {}
    for name in order:
        provides = packs[name]["manifest"].get("provides")
        spec = provides.get("ticket_note") if isinstance(provides, dict) else None
        if not isinstance(spec, dict) or _ticket_note_problems(spec) or not isinstance(spec.get("links"), list):
            continue
        for prefix in spec["links"]:
            if isinstance(prefix, str) and prefix.strip() and prefix.strip() not in out:
                out[prefix.strip()] = {"pack": name, "command": spec["command"], "notes": [one for one in spec["notes"] if isinstance(one, dict)]}
    return out


def report_post(root: Path, type_name: str) -> Optional[Dict[str, str]]:
    """The pack that is on and posts a report on an item of a connection of this type: `{"pack", "command", "attach", "id", "url", "label"}` (`id`: the pattern of an item's id; `url`, `label`: of its link), or None."""
    packs = active(root)
    for name in _order(root, packs):
        manifest = packs[name]["manifest"]
        provides, links = manifest.get("provides"), manifest.get("links")
        spec = provides.get("report_post") if isinstance(provides, dict) else None
        if not isinstance(spec, dict) or _report_post_problems(spec) or not isinstance(spec.get("links"), list) or not isinstance(links, dict):
            continue
        for prefix in spec["links"]:
            link = links.get(prefix) if isinstance(prefix, str) else None
            if isinstance(link, dict) and link.get("type") == type_name:
                return {"pack": name, "command": spec["command"], "attach": str(spec.get("attach") or ""), "id": str(link.get("id") or r"\d+"), "url": str(link.get("url") or ""), "label": str(link.get("label") or prefix)}
    return None


def _file_state(name: str, folder: Path, spec: Dict[str, Any], target: Path, root: Path) -> Tuple[str, str]:
    """`(state, problem)` of one company file: `missing`, `empty` (the same bytes as the pack's template), `wrong` (the pack's check says why) or `ok`."""
    try:
        stat = target.stat()
    except OSError:
        return "missing", ""
    template = _inside(folder, str(spec.get("template") or ""))
    try:
        if template is not None and template.is_file() and target.read_bytes() == template.read_bytes():
            return "empty", ""
    except OSError as error:
        return "wrong", str(error)[:240]
    check = spec.get("check")
    if not isinstance(check, str) or not check.strip():
        return "ok", ""
    words = _check_program(folder, check, str(target))
    try:
        program = Path(words[1] if words and len(words) > 1 and words[0] == __import__("sys").executable else words[0]).stat().st_mtime_ns if words else 0
    except (OSError, IndexError):
        program = 0
    key = (name, str(target), stat.st_mtime_ns, stat.st_size, check, program)  # a pack update that changes its checker checks again
    if key in _CHECKED:
        return _CHECKED[key]
    if words is None:
        found = ("wrong", say("toolpack.files.noprogram"))
    else:
        import subprocess

        try:
            done = subprocess.run(words, cwd=str(root), capture_output=True, text=True, timeout=CHECK_TIMEOUT, env={**procenv.environ(), "PYTHONIOENCODING": "utf-8"}, encoding="utf-8", errors="replace")
            said = next((line.strip() for line in (done.stdout + "\n" + done.stderr).splitlines() if line.strip()), "")
            found = ("ok", "") if done.returncode == 0 else ("wrong", said[:240] or say("toolpack.files.failed", code=done.returncode))
        except (OSError, subprocess.SubprocessError) as error:
            found = ("wrong", f"{type(error).__name__}: {error}"[:240])
    _CHECKED[key] = found
    return found


def company_files(root: Path) -> List[Dict[str, str]]:
    """Each company file a pack that is on needs: `{pack, path ("company/..."), label, state, problem}`. Nothing without a knowledge base (its own line says that)."""
    company = targets.company_folder(root)
    if company is None:
        return []
    out: List[Dict[str, str]] = []
    for name, item in active(root).items():
        specs = item["manifest"].get("company_files")
        if not isinstance(specs, list) or company_files_problems(item["folder"], item["manifest"]):
            continue  # a wrong list is told by `problems`
        for spec in specs:
            target = _inside(company, spec["path"])
            state, problem = _file_state(name, item["folder"], spec, target, root)
            out.append({"pack": name, "path": "company/" + spec["path"].replace("\\", "/"), "label": spec["label"], "state": state, "problem": problem})
    return out


def put_company_files(root: Path, name: str, company: Optional[Path] = None) -> List[str]:
    """Put the templates of a pack's `company_files` that are not there yet into the knowledge base's `company/`; a file that is there is never touched. Returns the paths put
    (`company/...`)."""
    item = listed(root).get(name)
    company = company or targets.company_folder(root)
    if not item or company is None or company_files_problems(item["folder"], item["manifest"]):
        return []
    put: List[str] = []
    for spec in item["manifest"].get("company_files") or []:
        target, template = _inside(company, spec["path"]), _inside(item["folder"], spec["template"])
        if target is None or template is None or target.exists() or target.is_symlink():  # never over a file, nor through a link
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(template.read_bytes())
        put.append("company/" + spec["path"].replace("\\", "/"))
    if put:
        treewatch.poke(root)
    return put


def sub_folders(base: Path) -> List[Path]:
    """The folders inside `base`, sorted (`[]` when `base` is not a folder). In the board server the listing is kept while the folder does not change (`filecache.names`)."""
    try:
        return sorted(base / name for name, is_dir in filecache.names(base) if is_dir)
    except OSError:
        return []


def types_of(folder: Path) -> List[Path]:
    """The `*.json` files of a pack's `types/`, sorted; `[]` when it has none."""
    base = folder / TYPES
    try:
        found = filecache.names(base)
    except OSError:
        return []
    return sorted(base / name for name, _dir in found if (name.lower() if os.name == "nt" else name).endswith(".json"))


def _skills(folder: Path) -> List[Path]:
    return sub_folders(folder / "skills")


def _json(path: Path) -> Any:
    try:
        return json.loads(filecache.read_text(path, "utf-8-sig"))
    except (OSError, ValueError):
        return None


def ledger(root: Path) -> Dict[str, Any]:
    """`.harness/runtime/toolpacks.json`: `{"packs": {name: {source, version, skills, mcp, updated}}, "paths": [folders]}`. Written by the harness only."""
    found = _json(runtime_dir(root) / LEDGER)
    found = found if isinstance(found, dict) else {}
    packs = found.get("packs") if isinstance(found.get("packs"), dict) else {}
    paths = found.get("paths") if isinstance(found.get("paths"), list) else []
    return {"packs": {str(name): item for name, item in packs.items() if isinstance(item, dict)}, "paths": [str(item) for item in paths if isinstance(item, str) and item]}


def _write_ledger(root: Path, found: Dict[str, Any]) -> None:
    target = runtime_dir(root) / LEDGER
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"packs": found.get("packs") or {}, "paths": found.get("paths") or []}, indent=2, sort_keys=True), encoding="utf-8")
    treewatch.poke(root)  # 1.9.2 (P3): the board rests what it knows of the packs; this writer tells it


def use_list(root: Path) -> List[str]:
    """The factory packs the knowledge base turns on: `use` of `<knowledge base>/company/tools/packs.json`. Nothing when there is no file or it cannot be read."""
    folder = targets.company_folder(root)
    found = _json(folder / USE_FILE) if folder else None
    names = found.get("use") if isinstance(found, dict) else None
    return [str(item) for item in names if isinstance(item, str)] if isinstance(names, list) else []


def use_fault(root: Path) -> Optional[Dict[str, str]]:
    """(1.7.38, C13 FR 4) `{file, problem}` when the company's list of the factory packs it turns on (`tools/packs.json`) is there and cannot be read: not JSON, not an object, or a `use` that is not a list of names; None when it can
    be read, or is not there (a team may turn none on). It used to be read as "no pack is on": the packs the company had turned on went quiet and nothing said why. Now `harness doctor` says it is an error, the Enter screen is red, `company sync`
    stops, and the gate guards every factory pack as if it were on (`guarded`)."""
    try:
        folder = targets.company_folder(root)
        path = folder / USE_FILE if folder else None
        if path is None or not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as error:
            return {"file": USE_FILE.as_posix(), "problem": " ".join(str(error).split())[:240]}
        if not isinstance(data, dict):
            return {"file": USE_FILE.as_posix(), "problem": say("toolpack.use.object")}
        use = data.get("use")
        if use is not None and (not isinstance(use, list) or not all(isinstance(item, str) for item in use)):
            return {"file": USE_FILE.as_posix(), "problem": say("toolpack.use.list")}
    except Exception as error:  # noqa: BLE001 - a file that cannot even be looked at is a fault too
        return {"file": USE_FILE.as_posix(), "problem": f"{type(error).__name__}: {error}"[:240]}
    return None


def paths(root: Path) -> List[str]:
    return ledger(root)["paths"]


def clashes(root: Path) -> List[str]:
    """Names of packs the company wrote in `company/tools/packs/` that a factory pack in `.harness/toolpacks/` already has. While there is one, `company sync` stops before it changes anything
    (1.7.38): `sync_skills` and `company.sync` check this first. Reading goes on as before: the factory pack stays, the company's is not read until it is renamed."""
    company = targets.company_folder(root)
    base = company / COMPANY_PACKS if company else None
    factory = root / FOLDER
    meter.look("rest", 2)  # 1.9.6 (D11): the two folders are looked at
    if base is None or not base.is_dir() or not factory.is_dir():
        return []
    have = {item.name for item in sub_folders(factory)}
    return sorted(item.name for item in sub_folders(base) if item.name in have)


def clash_lines(root: Path) -> List[str]:
    fault = use_fault(root)
    return ([say("toolpack.use_fault", file=fault["file"], problem=fault["problem"])] if fault else []) + [say("toolpack.clash", name=name) for name in clashes(root)]


def clash_stop(root: Path) -> str:
    """The one line `company sync` answers with when a company pack has the name of a factory pack (1.7.38), naming every such pack; "" when there is none. (1.7.38, C13 FR 4) Also when the company's list of tool
    packs (`packs.json`) cannot be read: a sync would then put the skills of no pack, and take back those of the packs that are on."""
    fault = use_fault(root)
    if fault:
        return say("company.sync.use_fault", file=fault["file"], problem=fault["problem"])
    names = clashes(root)
    return say("company.sync.clash", names=", ".join(f"`{name}`" for name in names)) if names else ""


def refuse_on_clash(root: Path) -> None:
    """For `add`, `remove` and the on/off switch, which all end in a sync: while a company pack has the name of a factory pack none of them changes anything (1.7.38)."""
    line = clash_stop(root)
    if line:
        raise ToolpackError(line)


def _candidates(root: Path) -> List[tuple]:
    """`(folder, source, active)` of every folder that may be a pack, in the order `listed` reads them; `active` is None for a factory pack (the company's `packs.json` decides)."""
    company = targets.company_folder(root)
    found: List[tuple] = []
    base = company / COMPANY_PACKS if company else None
    clash = set(clashes(root))
    found += [(item, COMPANY, True) for item in (sub_folders(base) if base is not None else []) if item.name not in clash]
    found += [(Path(raw), raw, True) for raw in paths(root)]
    factory = root / FOLDER
    found += [(item, HARNESS, None) for item in sub_folders(factory)]
    return found


def listed(root: Path) -> Dict[str, Dict[str, Any]]:
    """Every pack this computer knows, `{name: {folder, manifest, source, active}}`: the company's own, the folders added here, the factory packs. `source` is
    `company`, `harness` or the folder's path. A name found twice is kept once: the company's first, then a folder added here, then the factory's. A folder
    whose manifest cannot be read is left out (`unreadable` and `faults` say why: the gate holds the programs of such a pack, 1.7.38 S1)."""
    turned_on = set(use_list(root))
    out: Dict[str, Dict[str, Any]] = {}
    for folder, source, active in _candidates(root):
        try:
            data = manifest(folder)
        except ToolpackError:
            continue
        name = str(data.get("name") or "")
        if not NAME.match(name) or name in out or (source != str(folder) and name != folder.name):
            continue
        out[name] = {"folder": folder, "manifest": data, "source": source, "active": name in turned_on if active is None else active}
    return out


def unreadable(root: Path) -> List[Dict[str, Any]]:
    """(1.7.38, S1) The pack folders whose `toolpack.json` cannot be read (not JSON, not an object, or missing from a folder that has `types/`, `bin/` or `rules.json`): `[{name, folder, source, active, problem}]`, `name` being the
    folder's name (the manifest that would name it is lost). A folder with nothing of a pack in it is not one. `active` is as for `listed`: a company pack or a folder added here is on; a factory pack is on when `packs.json` names the folder."""
    turned_on = set(use_list(root))
    seen = set(listed(root))
    out: List[Dict[str, Any]] = []
    for folder, source, active in _candidates(root):
        if folder.name in seen:
            continue
        try:
            found = json.loads(filecache.read_text(folder / MANIFEST, "utf-8-sig"))
            problem = "" if isinstance(found, dict) else say("toolpack.manifest.object")
        except FileNotFoundError:
            problem = say("toolpack.manifest.missing") if any((folder / part).exists() for part in (TYPES, "bin", RULES)) else ""
        except (OSError, ValueError) as error:
            problem = str(error)
        if problem:
            out.append({"name": folder.name, "folder": folder, "source": source, "active": folder.name in turned_on if active is None else active, "problem": problem})
    return out


def active(root: Path) -> Dict[str, Dict[str, Any]]:
    """The packs that are on: the company's own, the folders added here, the factory packs `use` names. This is what the gate, the PATH and the types read."""
    return {name: item for name, item in listed(root).items() if item["active"]}


installed = active  # the name the other modules know (before 1.7.30 a pack was copied in)


def type_names(folder: Path) -> List[str]:
    """The connection types a pack's `types/` brings: the `type` of each file (the file's name when it names none)."""
    out: List[str] = []
    for path in types_of(folder):
        found = _json(path)
        out.append(str(found.get("type") or path.stem) if isinstance(found, dict) else path.stem)  # a file that cannot be read is known by its name: a connection of that type still names this pack (1.7.38, S1)
    return out


def guarded(root: Path) -> Dict[str, Dict[str, Any]]:
    """The packs the gate reads (1.7.38): the packs that are on, and the packs that are off but whose connection type a connection uses. A connection is a place that
    may be written to; whether a pack's skills and `bin/` are on must not decide whether its calls are judged. Same shape and order as `listed`. A type an active pack
    already brings is not looked for again in an off pack (the first pack that brings a type keeps it)."""
    every = listed(root)
    names = {str(server.get("type")) for server in connections_listed(root).values()}
    names -= {one for item in every.values() if item["active"] for one in type_names(item["folder"])}
    out = {name: item for name, item in every.items() if item["active"]}
    if use_fault(root) is not None:  # (1.7.38, C13 FR 4) the list of the packs the company turns on cannot be read: no pack can be called off, so the gate guards every factory pack as if it were on (the stricter reading)
        out.update({name: item for name, item in every.items() if item["source"] == HARNESS})
    if names:
        for name, item in every.items():
            if item["active"]:
                continue
            brought = set(type_names(item["folder"]))
            if brought & names:
                out[name] = item
                names -= brought
    return {name: out[name] for name in every if name in out}


def guard_only(root: Path) -> Dict[str, List[str]]:
    """`{pack: [connections]}` of the packs that are off but guard a connection (`guarded` minus `active`): for doctor."""
    held = {name: item for name, item in guarded(root).items() if not item["active"]}
    servers = connections_listed(root)
    return {name: sorted(alias for alias, server in servers.items() if str(server.get("type")) in set(type_names(item["folder"]))) for name, item in held.items()}


def unknown_use(root: Path) -> List[str]:
    """Names in `use` that no factory pack has. A pack whose `toolpack.json` cannot be read is there: `faults` says so (S1), it is not missing."""
    have = set(listed(root)) | {entry["name"] for entry in unreadable(root)}
    return [name for name in use_list(root) if name not in have]


def bin_folders(root: Path) -> List[str]:
    """The `bin/` of each active pack that has one: a program the pack brings is on the PATH VS Code gets, with no tool folder to type."""
    return [str((item["folder"] / "bin").resolve()) for item in active(root).values() if (item["folder"] / "bin").is_dir()]


def _path_of(root: Path) -> Optional[str]:
    from . import launchenv

    extra = launchenv.extra(root)
    return next((value for key, value in extra.items() if key.upper() == "PATH"), None)


def locate(program: str, path: Optional[str]) -> str:
    """Where `program` is on `path` (the PATH VS Code will get), "" when it is not."""
    if path is None and procenv.active():
        path = procenv.getenv("PATH")  # `shutil.which` reads the process's own PATH when it is given none: the hook's is meant
        path = os.defpath if path is None else path
    return shutil.which(str(program), path=path) or ""


def blocked(program: str, path: Optional[str]) -> str:
    """Where `program` is on `path` when the file is there but has no run bit (macOS and Linux), else "". A pack handed over in a zip that lost the bit brings such a file (1.7.38)."""
    if os.name == "nt" or not program or "/" in str(program):
        return ""
    for folder in (path if path is not None else procenv.getenv("PATH", "")).split(os.pathsep):
        try:
            found = Path(folder) / str(program) if folder else None
            if found is not None and found.is_file() and not os.access(found, os.X_OK):
                return str(found)
        except OSError:
            continue
    return ""


def signin_needs(kind: Dict[str, Any], server: Dict[str, Any]) -> List[str]:
    """The programs the sign-in way a connection uses asks for (`auth.<way>.needs`, 1.7.37): az for `signin`, nothing for `token`."""
    modes = kind.get("auth") or {}
    auth = modes.get(server.get("auth") or next(iter(modes), "")) or {}
    return [str(one) for one in (auth.get("needs") or []) if isinstance(one, str) and one]


def needs_report(root: Path, only: str = "", include_off: bool = False) -> Dict[str, List[Dict[str, Any]]]:
    """For each active pack, every program it needs, looked for on the PATH VS Code will get (`launchenv.extra`): the pack's `needs.programs`
    (`why: "pack"`) and the `auth.<way>.needs` of the ways its connections use (`why: "signin:<connection>"`). `[{program, found, path, why}]`."""
    path = _path_of(root)
    kinds = connections_types(root)
    servers = connections_listed(root)
    out: Dict[str, List[Dict[str, Any]]] = {}
    for name, item in (listed(root) if include_off else active(root)).items():
        if only and name != only:
            continue
        rows: List[Dict[str, Any]] = []
        for program in (item["manifest"].get("needs") or {}).get("programs") or []:
            where = locate(program, path)
            rows.append({"program": str(program), "found": bool(where), "path": where, "why": "pack", "blocked": "" if where else blocked(str(program), path)})
        if item["active"]:
            for alias, server in servers.items():
                kind = kinds.get(str(server.get("type"))) or {}
                if kind.get("toolpack") != name:
                    continue
                for program in signin_needs(kind, server):
                    where = locate(program, path)
                    rows.append({"program": program, "found": bool(where), "path": where, "why": f"signin:{alias}", "blocked": "" if where else blocked(program, path)})
        out[name] = rows
    return out


def connections_types(root: Path) -> Dict[str, Dict[str, Any]]:
    from . import connections

    try:
        return connections.types(root)
    except Exception:  # noqa: BLE001 - a broken type must not hide the packs
        return {}


def connections_listed(root: Path) -> Dict[str, Dict[str, Any]]:
    from . import connections

    try:
        return connections.listed(root)
    except Exception:  # noqa: BLE001
        return {}


def missing_for(root: Path, alias: str) -> List[str]:
    """The programs a connection cannot be reached without and this computer lacks: its pack's `needs.programs` and its sign-in way's `needs`."""
    kinds, servers = connections_types(root), connections_listed(root)
    server = servers.get(alias) or {}
    kind = kinds.get(str(server.get("type"))) or {}
    pack = str(kind.get("toolpack") or "")
    if not pack:
        return []
    path = _path_of(root)
    wanted = list(((listed(root).get(pack) or {}).get("manifest", {}).get("needs") or {}).get("programs") or []) + signin_needs(kind, server)
    return [str(one) for one in dict.fromkeys(wanted) if not locate(one, path)]


def declared_needs(folder: Path, manifest: Dict[str, Any], path: Optional[str]) -> List[Dict[str, Any]]:
    """Every program a pack names, whether it is on or not (1.7.38, the Tool packs window): its own `needs.programs` (`why: "pack"`) and the `needs` of any sign-in way
    of its connection types (`why: "signin"`), looked for on `path`. `[{program, found, path, why}]`, each program once."""
    rows: Dict[str, Dict[str, Any]] = {}
    for program in (manifest.get("needs") or {}).get("programs") or []:
        rows[str(program)] = {"program": str(program), "found": False, "path": "", "why": "pack"}
    for one in types_of(folder):
        spec = _json(one)
        for auth in (spec.get("auth") or {}).values() if isinstance(spec, dict) and isinstance(spec.get("auth"), dict) else []:
            for program in (auth.get("needs") or []) if isinstance(auth, dict) and isinstance(auth.get("needs"), list) else []:
                if isinstance(program, str) and program:
                    rows.setdefault(program, {"program": program, "found": False, "path": "", "why": "signin"})
    own = folder / "bin"  # a program the pack brings itself (`bin/`) is not something to find on this computer: it shows only when it cannot run (no run bit, 1.7.38)
    brought = {item.stem if item.suffix.lower() in (".cmd", ".bat", ".exe") else item.name: item for item in sorted(own.iterdir(), key=lambda one: one.suffix.lower() not in (".cmd", ".bat", ".exe")) if item.is_file()} if own.is_dir() else {}  # the program itself wins over its `.cmd`
    for row in rows.values():
        row["path"] = locate(row["program"], path)
        row["found"] = bool(row["path"])
        row["blocked"] = "" if row["found"] else blocked(row["program"], path)
    out = [row for row in rows.values() if row["program"] not in brought]
    for name, file in sorted(brought.items()):
        if os.name != "nt" and file.name == name and "." not in name and not os.access(file, os.X_OK):  # the program itself, not its `.cmd` beside it for Windows
            out.append({"program": name, "found": False, "path": "", "why": "own", "blocked": str(file)})
    return out


def skill_label(names: List[str]) -> str:
    """How a pack's skills are shown in one chip: the name of the only one, or the stem they share and a star (`acme-ado-*`)."""
    if len(names) < 2:
        return names[0] if names else ""
    stem = os.path.commonprefix(names)
    return stem[:stem.rfind("-") + 1] + "*" if "-" in stem else ""


def typed_entries(root: Path, guard: bool = False) -> List[tuple]:
    """`(pack name, type file, the pack)` of each connection type the active packs bring, in the order of the packs. With `guard` also those of the off packs a connection uses (`guarded`, 1.7.38)."""
    return [(name, path, item) for name, item in (guarded(root) if guard else active(root)).items() for path in types_of(item["folder"])]


def type_entries(root: Path, guard: bool = False) -> List[tuple]:
    """`(pack name, type file)` of each connection type the active packs bring, in the order of the packs. With `guard` also those of the off packs a connection uses (`guarded`, 1.7.38)."""
    return [(name, path) for name, path, _item in typed_entries(root, guard)]


def own_commands(item: Dict[str, Any], kind: Dict[str, Any]) -> List[str]:
    """The subcommands the pack lists (`commands` of its manifest), when the program of this type is the pack's own (a file of `bin/`, with or without `.cmd`): `[]` for a program the pack does not
    bring (`sqlcmd`, `az`): nothing is known of its words (1.7.38, C12 TB-03)."""
    commands = item["manifest"].get("commands")
    cli = kind.get("cli")
    program = str(cli[0]) if isinstance(cli, list) and cli else ""
    if not program or not isinstance(commands, list) or not commands:
        return []
    folder = item["folder"] / "bin"
    return [str(one) for one in commands] if any((folder / (program + suffix)).is_file() for suffix in ("", ".cmd")) else []


def type_files(root: Path) -> List[Path]:
    return [path for _name, path in type_entries(root)]


def _pack_rules(folder: Path) -> Tuple[Dict[str, Any], List[str]]:
    """`(systems, problems)` of a pack's `rules.json`: the systems it writes by hand, and what is wrong with them. A file that is not there says nothing; one that cannot be read, or is not valid, is one problem."""
    from . import systems

    path = folder / RULES
    if not path.is_file():
        return {}, []
    try:
        listed = json.loads(path.read_text(encoding="utf-8-sig")).get("systems") or {}
    except (OSError, ValueError, AttributeError) as error:
        return {}, [str(error)]
    if not isinstance(listed, dict):
        return {}, ["`systems` is an object"]
    errors = systems.validate(listed)
    return ({} if errors else listed), errors


def _program_names(value: Any) -> List[str]:
    return [str(one).lower() for one in ([value] if isinstance(value, str) else value if isinstance(value, list) else []) if isinstance(one, str) and one]


def _read_by_gate(root: Path) -> List[tuple]:
    """`(name, item, first faults)` of the packs the gate reads: those of `guarded`, then the ones whose `toolpack.json` cannot be read (1.7.38, S1) that are on or that a connection's type names. The `item` of such a pack has an empty
    manifest and the one fault `toolpack.json`; its programs are found from its `types/` and `bin/`."""
    out: List[tuple] = [(name, item, []) for name, item in guarded(root).items()]
    lost = unreadable(root)
    if lost:
        used = {str(server.get("type")) for server in connections_listed(root).values()} - {one for item in active(root).values() for one in type_names(item["folder"])}
        for entry in lost:
            if entry["active"] or used & set(type_names(entry["folder"])):
                item = {"folder": entry["folder"], "manifest": {}, "source": entry["source"], "active": entry["active"], "unreadable": True}
                out.append((entry["name"], item, [{"file": MANIFEST, "problem": entry["problem"], "unreadable": True}]))
    return out


def faults(root: Path) -> List[Dict[str, Any]]:
    """(1.7.38, G-1) The packs the gate reads (`guarded`) that have a faulty file: a type file that cannot be read or is not valid (an unknown key, a pattern that does not compile, a list of the wrong shape),
    or a `rules.json` that is not valid; and (S1) a pack whose `toolpack.json` cannot be read (`unreadable: True`, the first fault is `toolpack.json`). `[{pack, source, faults: [{file, problem}], programs, unreadable}]`;
    `programs` are the programs the pack declares, in lower case: the `cli` of its types, `needs.programs` of its manifest (none when it cannot be read), the files of its `bin/`, and the programs its `rules.json` lists. A type that is not valid used to be left out, so the programs of its pack were not judged at all; now every call of them is held
    (`broken_systems`). A fault `doctor` and the Enter screen show, with the file and what is wrong."""
    from . import connections

    out: List[Dict[str, Any]] = []
    for name, item, first in _read_by_gate(root):
        folder, found, programs = item["folder"], item["manifest"], set()
        bad: List[Dict[str, str]] = list(first)
        needs = found.get("needs") if isinstance(found.get("needs"), dict) else {}
        programs.update(_program_names(needs.get("programs")))
        bin_folder = folder / "bin"
        for one in sorted(bin_folder.iterdir()) if bin_folder.is_dir() else []:
            if one.is_file():
                programs.add(re.sub(r"\.(?:cmd|bat|exe|ps1|py|sh)$", "", one.name.lower()))
        for path in types_of(folder):
            try:
                kind = json.loads(path.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError) as error:
                bad.append({"file": f"{TYPES}/{path.name}", "problem": str(error)})
                continue
            if not isinstance(kind, dict):
                bad.append({"file": f"{TYPES}/{path.name}", "problem": "a type is an object"})
                continue
            programs.update(_program_names(kind.get("cli")))
            try:
                bad.extend({"file": f"{TYPES}/{path.name}", "problem": problem} for problem in connections.type_problems(kind))
            except Exception as error:  # noqa: BLE001 - a type the checker cannot read is a fault too
                bad.append({"file": f"{TYPES}/{path.name}", "problem": f"{type(error).__name__}: {error}"})
        listed, rule_problems = _pack_rules(folder)
        bad.extend({"file": RULES, "problem": problem} for problem in rule_problems)
        if rule_problems and (folder / RULES).is_file():  # the programs it listed are still the pack's, even when the file is not valid
            try:
                raw = json.loads((folder / RULES).read_text(encoding="utf-8-sig")).get("systems") or {}
                for system in raw.values() if isinstance(raw, dict) else []:
                    if isinstance(system, dict) and isinstance(system.get("reach"), dict):
                        programs.update(_program_names(system["reach"].get("cli")))
            except (OSError, ValueError, AttributeError):
                pass
        for system in listed.values():
            programs.update(_program_names((system.get("reach") or {}).get("cli")))
        if bad:
            out.append({"pack": name, "source": item["source"], "faults": bad, "programs": sorted(programs), "unreadable": bool(item.get("unreadable")), "types": type_names(folder)})
    return out


def guard_of(root: Path, type_name: str, found: Optional[List[Dict[str, Any]]] = None) -> Dict[str, str]:
    """(1.7.38, S1) How the gate stands to a connection whose type no pack that is on brings, for the Connections window: `{state, file, problem}`. `faulty`: a file of the pack that brings it is faulty, so the gate holds every
    call of the pack's programs (`file` and `problem` say which); `off`: the pack is off and the gate reads its rules all the same; `gone`: no pack of this computer brings the type, so the gate has nothing to judge its calls by.
    `found` is `faults(root)` when the caller has it already."""
    for one in (faults(root) if found is None else found):
        if type_name in one["types"] or (one["unreadable"] and not one["types"] and one["pack"] == type_name):
            first = one["faults"][0]
            return {"state": "faulty", "file": first["file"], "problem": str(first["problem"])[:240]}
    unlisted = use_fault(root)
    if unlisted:  # (1.7.38, C13 FR2 6) the list of the packs that are on cannot be read: the pack is not off, nobody could say if it is
        return {"state": "listfault", "file": unlisted["file"], "problem": unlisted["problem"]}
    if any(type_name in type_names(item["folder"]) for item in listed(root).values()):
        return {"state": "off", "file": "", "problem": ""}
    return {"state": "gone", "file": "", "problem": ""}


def broken_systems(root: Path) -> Dict[str, Any]:
    """(1.7.38, G-1) For the gate: one system for each pack with a faulty file (`faults`), named `broken-<pack>`, that owns every program of the pack. Every call of one of them is held for the person, and the
    card and the agent's text say which file is wrong and how. Fail closed: the pack's calls are no longer left unjudged because its file cannot be read. A pack that declares no program makes none."""
    out: Dict[str, Any] = {}
    for one in faults(root):
        if not one["programs"]:
            continue
        first = one["faults"][0]
        more = f" (+{len(one['faults']) - 1})" if len(one["faults"]) > 1 else ""
        out[f"broken-{one['pack']}"] = {"reach": {"cli": one["programs"]}, "env": "none", "toolpack": one["pack"], "broken": f"{one['pack']}: {first['file']}: {first['problem']}{more}"[:400]}
    return out


def rules_layer(root: Path) -> Dict[str, Any]:
    """The systems the tool packs write by hand, each marked with its tool pack (`toolpack`), in the form of tools.json: the packs that are on, and the off packs a connection uses (1.7.38).
    A pack whose `rules.json` is not valid adds none (G-1): the whole list would be invalid, and no call would be judged; its programs are held by `broken_systems` instead."""
    out: Dict[str, Any] = {}
    for name, item in guarded(root).items():
        listed, _problems = _pack_rules(item["folder"])
        for system, spec in listed.items():
            if isinstance(spec, dict):
                out[system] = dict(spec, toolpack=name)
    return {"systems": out} if out else {}


LINK = re.compile(r"^([a-z][a-z0-9]{0,15}):([A-Za-z0-9._#/-]{1,64})$")


def normal_ref(ref: str) -> str:
    """One spelling of a link: an id of digits only has no leading zeros (`ado:0300114` is `ado:300114`, 1.7.21)."""
    kind, _, ident = str(ref or "").strip().partition(":")
    return f"{kind}:{ident.lstrip('0') or '0'}" if ident.isdigit() else str(ref or "").strip()


def link_types(root: Path) -> List[Dict[str, str]]:
    """The kinds of item a task may be linked to, from the installed tool packs (1.7.20): `{type, label, toolpack, id, example}`, one per link type, in the order of the packs; `id` is the pattern an id of the type must match (1.7.38, F1 L6), `example` a sample id; both empty when the pack gives none. A link type is named by a pack's `links`
    and by the connection types that declare `link`; a type that only a connection declares has no label of its own, and takes the type's."""
    found: Dict[str, Dict[str, str]] = {}
    for name, item in installed(root).items():
        links = item["manifest"].get("links") if isinstance(item["manifest"].get("links"), dict) else {}
        for key, spec in links.items():
            if LINK.match(f"{key}:0") and isinstance(spec, dict):
                found.setdefault(key, {"type": key, "label": str(spec.get("label") or ""), "toolpack": name, "id": str(spec.get("id") or "") if _id_form_ok(spec) else "", "example": str(spec.get("example") or "") if _id_form_ok(spec) else ""})
        for path in types_of(item["folder"]) if isinstance(item.get("folder"), Path) else []:
            try:
                kind = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            key = kind.get("link") if isinstance(kind, dict) else None
            if isinstance(key, str) and LINK.match(f"{key}:0"):
                found.setdefault(key, {"type": key, "label": str(kind.get("label") or ""), "toolpack": name, "id": "", "example": ""})
    return list(found.values())


def link_view(root: Path, ref: str) -> Dict[str, str]:
    """A task's link as the board draws it: `{ref, type, id, label, url, tool pack}`; a type no tool pack knows keeps only its text."""
    from . import connections  # it reads this module's kinds

    found = LINK.match(ref)
    out = {"ref": ref, "type": found.group(1) if found else "", "id": found.group(2) if found else ref, "label": "", "url": "", "toolpack": ""}
    if not found:
        return out
    for name, item in installed(root).items():
        spec = ((item["manifest"].get("links") or {}).get(out["type"]) or {}) if isinstance(item["manifest"].get("links"), dict) else {}
        if not isinstance(spec, dict) or not spec:
            continue
        out.update(label=str(spec.get("label") or ""), toolpack=name)
        server = next((one for one in connections.listed(root).values() if one.get("type") == spec.get("type")), {})
        defaults = {field: str(item.get("default")) for field, item in ((connections.types(root).get(str(spec.get("type"))) or {}).get("fields") or {}).items() if isinstance(item, dict) and item.get("default")}  # a field left empty has the type's default: `{url}` is the server address (1.7.21)
        values = {**defaults, **{key: str(value) for key, value in server.items() if isinstance(value, (str, int)) and value != ""}, "id": out["id"]}
        url = re.sub(r"\{(\w+)\}", lambda part: values.get(part.group(1), "\0"), str(spec.get("url") or ""))
        if url.startswith("https://") and "\0" not in url:  # every field was there: a link that would go to a wrong place is not drawn
            out["url"] = url
        break
    return out


def mcp_verb(root: Path, tool: str) -> Optional[Dict[str, str]]:
    """What an MCP tool does, by the first rule of a tool pack whose pattern matches its name (the packs that are on, and the off packs a connection uses): `{tool pack, verb}`; None when none names it."""
    for name, item in guarded(root).items():
        for rule in ((item["manifest"].get("mcp") or {}).get("tools") or []):
            try:
                if isinstance(rule, dict) and rule.get("verb") in MCP_VERBS and re.search(str(rule.get("pattern") or ""), tool, re.IGNORECASE):
                    return {"toolpack": name, "verb": rule["verb"]}
            except re.error:
                continue
    return None


def trust_vars(root: Path) -> List[str]:
    return sorted({str(var) for item in installed(root).values() for var in ((item["manifest"].get("needs") or {}).get("trust") or []) if re.match(r"^[A-Z_][A-Z0-9_]*$", str(var))})


# --- adding a folder to try, and the skills ----------------------------------------------------------------------------------------------------------------------

def clean_path(raw: Any) -> str:
    """A path pasted by a person: Windows "Copy as path" brings the quotes along."""
    return str(raw or "").strip().strip("\"'").strip()


def _exists(source: Path, raw: str) -> bool:
    """Does the path exist? A path too long for the system is one sentence (`toolpack.path.long`), not an exception (1.7.21)."""
    try:
        return source.exists()
    except OSError as error:
        if getattr(error, "errno", None) in (36, 63) or getattr(error, "winerror", None) == 206:
            raise ToolpackError(say("toolpack.path.long")) from None
        raise ToolpackError(say("toolpack.source.none", source=raw)) from None


def _folder_to_add(root: Path, raw: str) -> tuple:
    """(clean path, folder, manifest) of a folder the person names; a zip or a missing path is refused with one sentence."""
    raw = clean_path(raw)
    source = Path(raw).expanduser()
    if not _exists(source, raw):
        raise ToolpackError(say("toolpack.source.none", source=raw))
    if source.is_file():
        raise ToolpackError(say("toolpack.zip.no", source=source.name))
    return str(source.resolve()), source.resolve(), manifest(source)


def installed_against(root: Path, raw: str) -> Dict[str, Any]:
    """The folder against what is already on this computer under its name: `{name, version, installed, source}`; `installed` is the version of a folder added before, "" when none."""
    path, _folder, found = _folder_to_add(root, raw)
    name = str(found.get("name") or "")
    have = next((item for key, item in listed(root).items() if key == name and item["source"] not in (HARNESS,)), None)
    return {"name": name, "version": str(found.get("version") or "?"), "installed": str(have["manifest"].get("version") or "?") if have and str(have["folder"]) != path else "",
            "source": have["source"] if have else ""}


def add(root: Path, raw: str, origin: str = "", replace: bool = False) -> Dict[str, Any]:
    """`harness toolpack add <folder>`: this computer records the folder's path to try the pack (1.7.30). Nothing is copied but the skills (`sync_skills`).
    A folder with the name of one added before is taken in its place only with `replace`; a name the company's own packs have is refused."""
    path, folder, found = _folder_to_add(root, raw)
    refuse_on_clash(root)
    problem = problems(root, folder)
    if problem:
        raise ToolpackError(say("toolpack.refused", problems="; ".join(problem)))
    name = str(found["name"])
    book = ledger(root)
    here = listed(root).get(name)
    if here and here["source"] == COMPANY:
        raise ToolpackError(say("toolpack.company.managed", name=name))
    older = [item for item in book["paths"] if item != path and _name_at(item) == name]
    if older and not replace:
        raise ToolpackError(say("toolpack.exists", name=name, version=str((here or {}).get("manifest", {}).get("version") or "?")))
    book["paths"] = [item for item in book["paths"] if item not in older]
    if path not in book["paths"]:
        book["paths"].append(path)
    _write_ledger(root, book)
    sync_skills(root)
    apply_mcp(root)
    return {"installed": name, "version": str(found.get("version")), "path": path, "skills": sorted(_final_names(root, name, folder)), "next": say("toolpack.added", name=name)}


def _name_at(path: str) -> str:
    found = _json(Path(path) / MANIFEST)
    return str(found.get("name") or "") if isinstance(found, dict) else ""


def remove(root: Path, name: str) -> Dict[str, Any]:
    """`harness toolpack remove <name or folder>`: forget a folder added here, and take back the skills it put. A factory pack is turned off by taking it out of `use`
    in the knowledge base (`company/tools/packs.json`); a pack the company wrote, by deleting its folder there. Neither is this command's to change."""
    refuse_on_clash(root)
    book = ledger(root)
    name = clean_path(name)
    mine = [item for item in book["paths"] if item == name or _name_at(item) == name or Path(item).name == name]
    if not mine:
        here = listed(root).get(name)
        if here and here["source"] == HARNESS:
            raise ToolpackError(say("toolpack.remove.factory", name=name))
        if here and here["source"] == COMPANY:
            raise ToolpackError(say("toolpack.remove.company", name=name))
        raise ToolpackError(say("toolpack.none", name=name))
    book["paths"] = [item for item in book["paths"] if item not in mine]
    _write_ledger(root, book)
    done = sync_skills(root)
    apply_mcp(root)
    return {"removed": name, "paths": mine, "skills": done["removed"], "backup": done.get("backup", "")}


def _final_names(root: Path, name: str, folder: Path) -> List[str]:
    """The names of a pack's skills as the agent knows them: the folder names the pack keeps (2.0: read where they are kept, no company prefix put before them)."""
    return [skill.name for skill in _skills(folder)]


def _final(prefix: str, skill: str) -> str:
    return skill if not prefix or skill.startswith(prefix + "-") else f"{prefix}-{skill}"


def _render(folder: Path, names: Dict[str, str]) -> Dict[str, bytes]:
    """The files of one skill as they go to `.github/skills/`: in a text file, each whole-word name of the pack's own skills gets the company prefix (folder name, `name:` and the references between them)."""
    changed = {old: new for old, new in names.items() if old != new}
    pattern = re.compile(r"(?<![\w-])(" + "|".join(re.escape(old) for old in sorted(changed, key=len, reverse=True)) + r")(?![\w-])") if changed else None
    out: Dict[str, bytes] = {}
    for item in sorted(folder.rglob("*")):
        relative = item.relative_to(folder)
        if not item.is_file() or item.name in SKIP_FILES or "__pycache__" in relative.parts or ".git" in relative.parts:
            continue
        data = item.read_bytes()
        if pattern is not None and item.suffix.lower() in TEXT_SUFFIXES:
            try:
                data = pattern.sub(lambda part: changed[part.group(1)], data.decode("utf-8")).encode("utf-8")
            except UnicodeDecodeError:
                pass
        out[relative.as_posix()] = data
    return out


def old_renderings(root: Path, final: str) -> List[Dict[str, bytes]]:
    """What an older version (before 2.0) put in `.github/skills/<final>` for a pack's skill: the files of each pack skill whose name is `final`, or `final` without a company prefix before it,
    with the names of the pack's skills renamed as that version did. Empty when no pack on this computer has such a skill: the copy cannot be proved to be one."""
    out: List[Dict[str, bytes]] = []
    for item in listed(root).values():
        skills = _skills(item["folder"])
        for skill in skills:
            if final == skill.name:
                prefix = ""
            elif final.endswith("-" + skill.name):
                prefix = final[:-len(skill.name) - 1]
            else:
                continue
            out.append(_render(skill, {one.name: _final(prefix, one.name) for one in skills}))
    return out


def forget_copies(root: Path, names: List[str]) -> None:
    """Take names out of the `skills` lists of the ledger (the copies are gone): the one place that writes it for this."""
    gone = set(names)
    book = ledger(root)
    changed = False
    for entry in book["packs"].values():
        have = [str(one) for one in entry.get("skills") or []]
        if any(one in gone for one in have):
            entry["skills"] = [one for one in have if one not in gone]
            changed = True
    if changed:
        _write_ledger(root, book)


def skill_plan(root: Path) -> Dict[str, Any]:
    """What `sync_skills` would do, from files only (2.0: nothing is put; a pack's skills are read where the pack keeps them): `{put: [], same: [], drop: [], refused: [...], updated: [...], renamed: [], entries}`.
    `entries` is the ledger as it would be: a pack's `skills` is only the old copies (older versions) still in `.github/skills/` that stay."""
    book = ledger(root)["packs"]
    plan: Dict[str, Any] = {"put": [], "same": [], "drop": [], "refused": [], "updated": [], "renamed": [], "entries": {}}
    plan["refused"] += [{"toolpack": name, "skill": name, "why": say("toolpack.clash", name=name)} for name in clashes(root)]
    for name, item in active(root).items():
        old = book.get(name) or {}
        version = str(item["manifest"].get("version") or "")
        left = sorted(str(one) for one in old.get("skills") or [] if (root / SKILLS_DIR / str(one)).is_dir())
        entry = {"source": item["source"], "version": version, "skills": left, "mcp": old.get("mcp") or []}
        if old.get("version") and str(old["version"]) != version:
            entry["updated"] = {"from": str(old["version"]), "to": version, "at": utc_now()}
            plan["updated"].append({"toolpack": name, "from": str(old["version"]), "to": version})
        elif isinstance(old.get("updated"), dict):
            entry["updated"] = old["updated"]
        plan["entries"][name] = entry
    return plan


def sync_skills(root: Path) -> Dict[str, Any]:
    """2.0: the skills of the active packs stay in the pack (`skills/`) and are read there, under their own names; nothing is put in `.github/skills/` any more. What this does:
    it moves the copies an older version put there (the ledgers name them, and the copy is the same as its source) to the backup folder, writes the ledger (versions, MCP servers), and tells.
    Returns `{put, removed, updated, refused, lines}` (`put` is always empty); `removed` are the old copies moved; `kept_copies` are the old copies left in place, each with the reason; `lines` are the sentences the board and doctor show.
    1.7.38: when a company pack has the name of a factory pack it stops before it changes anything and answers
    `{failed: True, clashes: [names], error: <the line>, put: [], removed: [], ...}`; what the last good sync did stays as it was."""
    stop = clash_stop(root)
    if stop:
        return {"put": [], "removed": [], "updated": [], "refused": [{"toolpack": name, "skill": name, "why": say("toolpack.clash", name=name)} for name in clashes(root)], "unknown_use": unknown_use(root),
                "lines": clash_lines(root), "failed": True, "clashes": clashes(root), "error": stop}
    from . import company  # noqa: PLC0415 - it reads this module for the copies it must prove

    back = company.take_back_old(root)
    plan = skill_plan(root)
    book = ledger(root)
    gone_packs = [name for name in book["packs"] if name not in plan["entries"]]
    _drop_mcp(root, [server for name in gone_packs for server in book["packs"][name].get("mcp") or []])
    new_book = {"packs": plan["entries"], "paths": book["paths"]}
    if new_book != {"packs": book["packs"], "paths": book["paths"]}:
        _write_ledger(root, new_book)
    gone = unknown_use(root)
    lines = clash_lines(root) + ([say("doctor.toolpacks.unknown", names=", ".join(gone))] if gone else []) + [say("toolpack.updated", name=item["toolpack"], old=item["from"], new=item["to"]) for item in plan["updated"]]
    lines += back["lines"]
    return {"put": [], "removed": back["moved"], "updated": plan["updated"], "refused": plan["refused"], "unknown_use": gone, "lines": lines, **({"kept_copies": back["kept"]} if back["kept"] else {}),
            **({"backup": back["backup"]} if back["moved"] else {})}


_CODE = re.compile(r"```.*?```|`[^`\n]+`", re.S)


def command_problems(root: Path) -> List[Dict[str, str]]:
    """Skills of the company (read where the knowledge base keeps them, `company/skills/<prefix>-*`) that write `<program> <word>` in code, where `<program>` is the program of an active pack that lists its `commands`
    and `<word>` is not one of them (1.7.30): `[{skill, program, word, pack}]`. A pack with no `commands` is not checked."""
    prefix = skillcheck.effective_prefix(root)
    if not prefix:
        return []
    programs: Dict[str, tuple] = {}
    for name, item in active(root).items():
        commands = item["manifest"].get("commands")
        if not isinstance(commands, list) or not commands:
            continue
        for _pack, path in [entry for entry in type_entries(root) if entry[0] == name]:
            kind = _json(path)
            if isinstance(kind, dict) and isinstance(kind.get("cli"), list) and kind["cli"]:
                programs.setdefault(str(kind["cli"][0]), (name, {str(one) for one in commands}))
    out: List[Dict[str, str]] = []
    from . import skillcatalog  # noqa: PLC0415 - it reads this module for the active packs

    folders = sorted((item["folder"] for item in skillcatalog.entries(root, owners=["company"]) if item["name"].startswith(f"{prefix}-")), key=lambda one: one.name) if programs else []
    for folder in folders:
        for file in sorted(folder.rglob("*.md")):
            try:
                text = file.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            code = "\n".join(_CODE.findall(text))
            for program, (pack, words) in programs.items():
                for word in dict.fromkeys(re.findall(r"(?<![\w./-])" + re.escape(program) + r"[ \t]+([A-Za-z][\w-]*)", code)):
                    if word not in words:
                        out.append({"skill": folder.name, "program": program, "word": word, "pack": pack})
    return out


def _updated(entry: Dict[str, Any]) -> Dict[str, str]:
    """`{from, to}` when the ledger says the pack's version changed in the last days (the board marks the row), else `{}`."""
    was = entry.get("updated") if isinstance(entry.get("updated"), dict) else None
    if was and _days_ago(str(was.get("at") or "")) <= UPDATED_SHOWN_DAYS:
        return {"from": str(was.get("from") or "?"), "to": str(was.get("to") or entry.get("version") or "?")}
    return {}


def recent_updates(root: Path) -> List[str]:
    """The lines "ado 0.4.5 -> 0.5.0 updated" of the last days, from the ledger: doctor shows them."""
    out = []
    for name, entry in sorted(ledger(root)["packs"].items()):
        was = entry.get("updated") if isinstance(entry.get("updated"), dict) else None
        if was and _days_ago(str(was.get("at") or "")) <= UPDATED_SHOWN_DAYS:
            out.append(say("toolpack.updated", name=name, old=was.get("from", "?"), new=was.get("to", entry.get("version", "?"))))
    return out


def _days_ago(stamp: str) -> float:
    try:
        then = datetime.fromisoformat(stamp)
    except ValueError:
        return 9999.0
    if then.tzinfo is None:
        then = then.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - then).total_seconds() / 86400


def share(root: Path, company: Path, name: str) -> bool:
    """For `connections share`: make the pack part of the company's tools. A factory pack goes into `use` of `packs.json`; a folder added here is copied to `packs/<name>/`.
    True when something was written."""
    here = listed(root).get(name)
    if not here or here["source"] == COMPANY:
        return False
    if here["source"] == HARNESS:
        file = company / USE_FILE
        found = _json(file) if file.is_file() else {}
        found = found if isinstance(found, dict) else {}
        use = [str(item) for item in found.get("use") or [] if isinstance(item, str)]
        if name in use:
            return False
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(dict(found, use=use + [name]), indent=2) + "\n", encoding="utf-8")
        treewatch.poke(root)  # 1.9.2 (P3)
        put_company_files(root, name, company)  # the company files the pack needs (docs/13, section 4)
        return True
    target = company / COMPANY_PACKS / name
    if target.exists():
        return False
    shutil.copytree(here["folder"], target, ignore=shutil.ignore_patterns("__pycache__", ".DS_Store", ".git"))
    treewatch.poke(root)  # 1.9.2 (P3)
    return True


def set_use(root: Path, name: str, on: bool) -> Dict[str, Any]:
    """Turn a factory pack on or off (the Tools window, 1.7.34): its name goes into, or out of, the `use` list of `<knowledge base>/company/tools/packs.json` (made when missing,
    the other keys and names kept), then the skills are put or taken back at once. The list is the only record of the choice. Raises ToolpackError without a company folder,
    or for a pack that is not a factory pack."""
    here = listed(root).get(name)
    if not here or here["source"] != HARNESS:
        raise ToolpackError(say("toolpack.use.factory", name=name))
    refuse_on_clash(root)
    folder = targets.company_folder(root)
    if folder is None:
        raise ToolpackError(say("toolpack.use.nocompany"))
    file = folder / USE_FILE
    found = _json(file) if file.is_file() else {}
    found = found if isinstance(found, dict) else {}
    use = [str(item) for item in found.get("use") or [] if isinstance(item, str)]
    new = [item for item in use if item != name] + ([name] if on else [])
    if new != use or not file.is_file():
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(dict(found, use=new), indent=2) + "\n", encoding="utf-8")
        treewatch.poke(root)  # 1.9.2 (P3)
    files = put_company_files(root, name) if on else []  # the company files the pack needs, in the same step (docs/13, section 4); a file that is there is kept
    done = sync_skills(root)
    apply_mcp(root)
    return {"name": name, "on": bool(on), "use": new, "put": done["put"], "removed": done["removed"], "files": files}


def _read_mcp(root: Path) -> Dict[str, Any]:
    try:
        found = json.loads((root / VSCODE_MCP).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {"servers": {}}
    if not isinstance(found, dict):
        return {"servers": {}}
    found.setdefault("servers", {})
    return found


def _write_mcp(root: Path, found: Dict[str, Any]) -> None:
    target = root / VSCODE_MCP
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(found, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _drop_mcp(root: Path, names: List[str]) -> None:
    if not names or not (root / VSCODE_MCP).is_file():
        return
    found = _read_mcp(root)
    for name in names:
        found["servers"].pop(name, None)
    _write_mcp(root, found)


def apply_mcp(root: Path) -> Dict[str, Any]:
    """Where MCP is allowed (This computer), each active pack's MCP servers are in `.vscode/mcp.json`; where it is not, the ones a pack put
    there are taken out. A server of the same name that is not a pack's own is never touched (`kept`). The ledger keeps which servers are the packs'."""
    from . import launchenv  # it reads this module

    allowed = launchenv.mcp_allowed(root)
    book = ledger(root)
    found = _read_mcp(root) if (root / VSCODE_MCP).is_file() or allowed else {"servers": {}}
    mine = {server for item in book["packs"].values() for server in item.get("mcp") or []}
    added: List[str] = []
    dropped: List[str] = []
    kept: List[str] = []
    for name, item in active(root).items():
        entry = book["packs"].setdefault(name, {"source": item["source"], "version": str(item["manifest"].get("version") or ""), "skills": []})
        if not allowed:
            for server in entry.get("mcp") or []:
                if found["servers"].pop(server, None) is not None:
                    dropped.append(server)
            entry["mcp"] = []
            continue
        try:
            wanted = json.loads((item["folder"] / MCP_FILE).read_text(encoding="utf-8-sig")).get("servers") or {}
        except (OSError, ValueError, AttributeError):
            wanted = {}
        own = []
        for server, spec in wanted.items():
            if server in found["servers"] and server not in mine:
                kept.append(server)
                continue
            if found["servers"].get(server) != spec:
                found["servers"][server] = spec
                added.append(server)
            own.append(server)
        entry["mcp"] = own
    if added or dropped:
        _write_mcp(root, found)
    if book["packs"]:
        _write_ledger(root, book)
    return {"mcp": "allowed" if allowed else "blocked", "added": added, "dropped": dropped, "kept": kept}


# --- writing one ---------------------------------------------------------------------------------------------------------------------------------------------

SKELETON_SKILL = """---
name: {name}-use
description: 'How the agent uses {name}: what to read, how to draft a write for the person to approve, what never to do. Use when a task needs {name}. Keywords: {name}.'
type: unit
specificTo: generic
---

# {name}: read, and draft a write

## When to Use This Skill

- A task needs {name}: say when.

## Step-by-Step Workflows

1. **Find the connection**: `harness connections` shows each one and the command that reaches it (`call`).
2. **Read**: the commands that only read. They run.
3. **Write only when the user asked**: show the command first; the gate holds it until the user approves it.

## Gotchas

- What the agent gets wrong with this tool: write each trap here.
"""


def new(root: Path, name: str, out: str = "") -> Dict[str, Any]:
    """The skeleton of a tool pack (contracts/toolpack/README.md), to fill in: in the company pack when there is one, else where `out` says."""
    from . import targets  # it reads the policies

    if not NAME.match(name) or name in skillcheck.RESERVED:
        raise ToolpackError(say("toolpack.name.bad", name=name))
    company = targets.company_folder(root)
    target = Path(out).expanduser() / name if out else (company / COMPANY_PACKS / name if company else Path.cwd() / name)
    if target.exists():
        raise ToolpackError(say("toolpack.new.exists", path=str(target)))
    (target / TYPES).mkdir(parents=True)
    (target / "skills" / f"{name}-use").mkdir(parents=True)
    (target / MANIFEST).write_text(json.dumps({"schema_version": 1, "name": name, "version": "0.1.0", "harness": harness_version(root),
                                               "description": f"What {name} lets the agent do.", "needs": {"programs": [name], "trust": []}}, indent=2) + "\n", encoding="utf-8")
    (target / TYPES / f"{name}.json").write_text(json.dumps({
        "type": name, "label": name, "fields": {"host": {"label": "Host"}},
        "auth": {"signin": {"identity": "tool", "label": "Its own sign-in", "login": f"{name} login"}},
        "test": f"{name} --host {{host}} whoami", "expect": "^(\\S+)\\s*$", "denied": "not signed in",
        "cli": [name], "match": "--host\\s+{host}\\b",
        "verbs": [{"pattern": "\\bdelete\\b", "verb": "destroy"}, {"pattern": "\\b(?:create|update)\\b", "verb": "write"}, {"pattern": "\\b(?:get|list|whoami)\\b", "verb": "read"}],
        "rules": {"none": {"read": "allow", "write": "outbox", "exec": "human", "destroy": "deny"}}}, indent=2) + "\n", encoding="utf-8")
    (target / "skills" / f"{name}-use" / "SKILL.md").write_text(SKELETON_SKILL.format(name=name), encoding="utf-8")
    (target / "README.md").write_text(f"# {name}\n\nWhat it is for, in one line.\n\n1. Try it: `harness toolpack add <this folder>`. To keep it, put it in the knowledge base, `company/tools/packs/{name}/`.\n"
                                      "2. Set up: Settings, Programs (the program's folder) and Network (a CA bundle behind a proxy).\n3. Sign in: Settings, Connections.\n"
                                      "4. Try: ask the agent for a read, then for a write: the write waits for you.\n", encoding="utf-8")
    return {"made": str(target), "next": say("toolpack.new.done", path=str(target))}


# --- checking ----------------------------------------------------------------------------------------------------------------------------------------------------

def check_folder(root: Path, folder: Path) -> Dict[str, Any]:
    """`harness toolpack check <folder>`: a tool pack that is not installed yet, file by file."""
    found = problems(root, folder)
    return {"folder": str(folder), "problems": found, "next": say("toolpack.check.ok" if not found else "toolpack.check.bad", n=len(found)), "exit_code": 1 if found else 0}


def check(root: Path, only: str = "") -> Dict[str, Any]:
    """Each pack this computer knows (`harness toolpack list`): where it lies (`from`: company, harness or a folder), whether it is on, problems with its files, the programs it needs
    (found on the PATH VS Code gets), and a CA bundle when it names a trust variable. A pack that is off is listed but its programs are not asked for."""
    from . import launchenv

    path = launchenv.extra(root).get("PATH") or None
    bundle = launchenv.bundle_path(root)
    rows = []
    book = ledger(root)["packs"]
    needs_all = needs_report(root, only)
    files_all = company_files(root)  # the company files of the packs that are on (docs/13, section 4)
    for name, item in listed(root).items():
        if only and name != only:
            continue
        folder, found = item["folder"], item["manifest"]
        errors = problems(root, folder)
        needs = found.get("needs") or {}
        types_here = []
        for one in types_of(folder):
            try:
                spec = json.loads(one.read_text(encoding="utf-8-sig"))
                types_here.append({"type": str(spec.get("type") or one.stem), "label": str(spec.get("label") or spec.get("type") or one.stem), "via": str(spec.get("via") or "cli")})
            except (OSError, ValueError, AttributeError):
                continue
        report = needs_all.get(name) or []
        programs = {str(program): bool(locate(str(program), path)) for program in needs.get("programs") or []}
        for one in report:
            programs[one["program"]] = one["found"] and programs.get(one["program"], True)
        row = {"name": name, "version": str(found.get("version") or ""), "from": item["source"], "source": item["source"], "active": item["active"], "removable": item["source"] not in (COMPANY, HARNESS),
               "errors": errors, "programs": programs, "needs": report if item["active"] else [], "trust": bool(needs.get("trust")), "bundle": bool(bundle), "description": str(found.get("description") or ""), "types": types_here,
               "skills": len(_skills(folder)), "links": sorted((found.get("links") or {}).keys()) if isinstance(found.get("links"), dict) else [],
               "mcp_rules": len((found.get("mcp") or {}).get("tools") or []) if isinstance(found.get("mcp"), dict) else 0, "commands": [str(one) for one in found.get("commands") or []],
               "put": list((book.get(name) or {}).get("skills") or []), "newer": False, "updated": _updated(book.get(name) or {}), "toggle": "" if item["source"] != HARNESS else "on" if targets.company_folder(root) else "nocompany",
               "used": item["source"] != HARNESS or name in use_list(root), "needs_all": declared_needs(folder, found, path),  # 1.7.38: what the pack names, on or off; `used`: the company's packs.json lists it (a company or folder pack is always used)
               "skill_names": _final_names(root, name, folder) if item["active"] else []}
        row["skill_label"] = skill_label(row["skill_names"])
        row["files"] = [one for one in files_all if one["pack"] == name]
        row["ok"] = not errors and (all(programs.values()) or not item["active"])
        rows.append(row)
    if only and not rows:
        raise ToolpackError(say("toolpack.none", name=only))
    kb = targets.kb_status(root)  # 1.9.5 (U-m): the same answer the Knowledge base page reads
    return {"toolpacks": rows, "company": kb["company"], "kb": kb["has"], "unknown_use": unknown_use(root), "clashes": clash_lines(root), "exit_code": 0 if all(row["ok"] for row in rows) and not clash_lines(root) else 1}
