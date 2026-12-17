"""The company's own content: `<knowledge base>/company/`, kept apart from the harness so that a copy of the harness stays clean.

  company/company.json      { "skill_prefix": "<word>" }
  company/standards/        code-standards.md and the other rules files, read where they are (`standards.py`)
  company/skills/           `<prefix>-<name>/`, read where they lie (2.0: `core.skillcatalog`; before 2.0 they were copied to `.github/skills/`, so Copilot listed them in every chat)
  company/instructions/     `<name>.instructions.md`, any number, copied to `.github/instructions/` as `<skill_prefix>-<name>.instructions.md` (1.7.38), for the same reason;
                            `knowledgebase.instructions.md` keeps its name: it replaces the one the harness ships. A file that left the content is taken back by a sync a person asked for
  company/tools/            packs.json (`{"use": ["ado", ...]}`: the factory packs of `.harness/toolpacks/` this company turns on), packs/<name>/: a tool pack
                            the company wrote (core.toolpacks); both are read where they lie, skills included;
                            connections.json (`{"connections": {...}}`), copied to `.harness/policies/connections.company.json` (1.7.17). These paths are fixed:
                            pack, update and sync count on them
                            computer.json (`{"ca_bundle": {host, proxy}, "tool_folders": [{label, hint}]}`), copied to `.harness/policies/computer.company.json` (1.7.31)
  company/manifest.json     what a package holds; made by `pack`, written last by `update`

`sync` makes the copies (instructions and the two policy files; 2.0: no skill), moves the skill copies an older version made to a backup folder when each is provably the same as its source (`take_back_old`), and never touches any other file. `pack` makes a zip of what git has in the knowledge base;
`update` puts one in place, for a team with no git server to pull from. It keeps a copy of the files changed here first.
`update --apply` is for a person at a terminal. `folder_update` (1.7.38) is the same for a folder of git: a pull, listed first, never replacing a commit of this copy.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional, Tuple

from . import approval, domainskills, filecache, gitread, kbstd, messages, skillcheck, standards, targets, treewatch
from .paths import runtime_dir
from .registry import harness_version
from . import procrun

CONFIG_FILE = "company.json"
MANIFEST_FILE = "manifest.json"
MANIFEST_PATH = f"{targets.COMPANY_DIR}/{MANIFEST_FILE}"
SKILLS_DIR = ".github/skills"
INSTRUCTIONS_DIR = ".github/instructions"
INSTRUCTION_SUFFIX = ".instructions.md"  # the only files Copilot reads from `.github/instructions/`
MAIN_INSTRUCTION = "knowledgebase.instructions.md"  # keeps its name (it replaces the harness's own); every other file gets the company's word in front, so a copy never replaces a file the harness ships for itself
TOOLS_DIR = "tools"
CONNECTIONS_FILE = "connections.json"
CONNECTIONS_COPY = ".harness/policies/connections.company.json"
COMPUTER_FILE = "computer.json"  # 1.7.31: the recipe for "This computer" (core.launchenv.recipe): CA bundle host and proxy, hints for the tool folders. No secret
COMPUTER_COPY = ".harness/policies/computer.company.json"
NOT_CONTENT = {".git", ".DS_Store", "Thumbs.db"}
PLACEHOLDER = {"README.md", ".gitkeep"}  # what an empty knowledge base ships with
BACKUP_DIR = "company-backup"
COPIES_LEDGER = "company-copies.json"  # in `.harness/runtime/`: the skills (before 2.0) and instruction files the last sync put in `.github/`; with it a sync takes back a copy whose name the company has left (a new `skill_prefix`)
SHOWN = 20
DIFF_SHOWN = 200  # lines of `diff`; `total` has them all
GIT_SECONDS = 60


class CompanyError(Exception):
    pass


class BadSkills(CompanyError):
    """Company skills with an error, which stop a package: each with its reason, so that the words say what to change."""

    def __init__(self, skills: List[str]) -> None:
        super().__init__(say("company.pack.bad_skills", names="; ".join(skills)))
        self.skills = skills


class DirtyError(CompanyError):
    """The knowledge base has changes git does not hold. The board lists them and offers to commit them."""

    def __init__(self, kb: Path, lines: Optional[List[str]] = None) -> None:
        super().__init__(say("company.pack.dirty", path=str(kb)))
        self.path = str(kb)
        self.lines = list(lines or [])


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, **values)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def is_program(name: str) -> bool:
    """A file in the `bin/` of a tool pack the company wrote: `company/tools/packs/<pack>/bin/<file>`. It must run, so its zip entry says so (1.7.38)."""
    parts = PurePosixPath(name).parts
    return len(parts) >= 6 and parts[:3] == (targets.COMPANY_DIR, TOOLS_DIR, "packs") and parts[4] == "bin"


def zip_mode(kb: Path, name: str, data: bytes) -> int:
    """The mode a file gets in the package: 755 when the file runs here, or is a program of a company pack that starts with `#!` (a package made on Windows has no run bit to read), else 644."""
    try:
        runs = bool((kb / name).stat().st_mode & 0o111)
    except OSError:
        runs = False
    return 0o755 if runs or (is_program(name) and data[:2] == b"#!") else 0o644


def zip_entry(name: str, mode: int) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, date_time=time.localtime()[:6])
    info.compress_type = zipfile.ZIP_DEFLATED
    info.create_system = 3  # Unix: the mode in `external_attr` counts
    info.external_attr = (mode & 0o777) << 16
    return info


def run_bit(path: Path) -> None:
    """Give a file the run bit where it can be read. Windows ignores it; a file that cannot be changed stays as it is."""
    try:
        mode = path.stat().st_mode
        path.chmod(mode | ((mode & 0o444) >> 2))
    except OSError:
        pass


def restore_modes(kb: Path, package: zipfile.ZipFile, names: List[str]) -> None:
    """After a package is put in place: a file the package marks as one that runs gets its run bit (also when its content did not change), and so does a program of a company pack that starts with
    `#!` in a package that says nothing about modes (an older one). Without it the program cannot run on macOS or Linux (1.7.38)."""
    for name in names:
        path = kb / name
        if not path.is_file():
            continue
        info = package.getinfo(name)
        marked = info.create_system == 3 and bool((info.external_attr >> 16) & 0o111)
        if (marked or (is_program(name) and path.read_bytes()[:2] == b"#!")) and not path.stat().st_mode & 0o111:
            run_bit(path)


def digests(folder: Path) -> Dict[str, str]:
    """{path from the folder: hash} of its files, without git's folder and the files an OS leaves behind."""
    found: Dict[str, str] = {}
    for path in sorted(folder.rglob("*")):
        relative = path.relative_to(folder)
        if path.is_file() and not NOT_CONTENT.intersection(relative.parts):
            found[relative.as_posix()] = digest(path.read_bytes())
    return found


def read_json(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        raise CompanyError(say("company.bad_file", path=str(path), error=error)) from None
    if not isinstance(data, dict):
        raise CompanyError(say("company.bad_file", path=str(path), error="not a JSON object"))
    return data


def git(folder: Path, *arguments: str) -> subprocess.CompletedProcess:
    try:
        return procrun.run(gitread.command(folder, arguments), capture_output=True, timeout=GIT_SECONDS, env=gitread.env(), check=False)
    except (OSError, subprocess.SubprocessError) as error:
        raise CompanyError(say("company.git_failed", error=error)) from None


# --- sync: the copies Copilot needs -------------------------------------------------------------------------------------------------------------------------


def copies(root: Path, folder: Path) -> Dict[str, Any]:
    """What the company content asks of `.github/`: `pairs` (name, source, target; no skill since 2.0), `refused` (a skill with an error of `skill check`, or an instruction file whose copy has the name of another, and why), `only_here` (always empty since 2.0: the skill copies an older version made are `old_copies`), `files_gone`."""
    wanted = str(read_json(folder / CONFIG_FILE).get("skill_prefix") or "")
    have = skillcheck.company_prefix(root)
    source = folder / "skills"
    skills = sorted(item for item in source.iterdir() if item.is_dir()) if source.is_dir() else []
    notes = [item for item in instruction_sources(folder) if item.name != MAIN_INSTRUCTION]
    if notes and not have:  # the word names the copies of the instruction files; a skill is read where it lies, with or without the word
        raise CompanyError(say("company.no_prefix", word=wanted or "<word>"))
    if notes and wanted and wanted.casefold() != have.casefold():  # `BNS` in the file and `bns` here are one word: the form of a word is the harness's, not the company's
        raise CompanyError(say("company.other_prefix", wanted=wanted, have=have))
    pairs: List[Tuple[str, Path, Path]] = []
    refused: List[Dict[str, str]] = []
    for item in skills:
        errors = skillcheck.check(item, have)["errors"]
        if errors:
            refused.append({"skill": item.name, "why": "; ".join(errors)})
    copied: Dict[str, str] = {}  # the name of a copy -> the file it came from: two files with one copy name would write one over the other
    for item in instruction_sources(folder):
        name = instruction_copy(item.name, have)
        if name in copied:
            refused.append({"skill": item.name, "why": say("company.why.instruction.same", other=copied[name], name=name)})
            continue
        copied[name] = item.name
        pairs.append((f"{INSTRUCTIONS_DIR}/{name}", item, root / INSTRUCTIONS_DIR / name))
    if (folder / TOOLS_DIR / CONNECTIONS_FILE).is_file():
        pairs.append((CONNECTIONS_COPY, folder / TOOLS_DIR / CONNECTIONS_FILE, root / CONNECTIONS_COPY))
    if (folder / TOOLS_DIR / COMPUTER_FILE).is_file():
        pairs.append((COMPUTER_COPY, folder / TOOLS_DIR / COMPUTER_FILE, root / COMPUTER_COPY))
    here_files = root / INSTRUCTIONS_DIR  # 1.7.38: an instruction copy of the last sync whose file left the content, or whose name the company's word changed
    files_gone = sorted(name for name in ledger_files(root) if name not in copied and name != MAIN_INSTRUCTION and (here_files / name).is_file())
    return {"pairs": pairs, "refused": refused, "only_here": [], "files_gone": files_gone}


# --- the skill copies an older version made ----------------------------------------------------------------------------------------------------------------------

LOOSE_WORDS = ("harness", "generic", "domain")  # the first word of the names that are the harness's: never taken back by the rule below, whatever a ledger says
TREE_MAX = 8 * 1024 * 1024  # the most bytes of one folder read to prove a copy
KEEP_PARTS = {".git", "__pycache__"}


def tree(place: Path) -> Optional[Dict[str, bytes]]:
    """`{path from the folder: bytes}` of a skill folder without git's folder and the files an OS leaves behind; None when it holds a link (never followed), cannot be read, or is too big."""
    found: Dict[str, bytes] = {}
    total = 0
    try:
        for here, folders, files in os.walk(str(place), followlinks=False):
            if any(os.path.islink(os.path.join(here, name)) for name in folders + files):
                return None
            folders[:] = sorted(name for name in folders if name not in KEEP_PARTS)
            for name in sorted(files):
                if name in NOT_CONTENT:
                    continue
                path = Path(here) / name
                total += path.stat().st_size
                if total > TREE_MAX:
                    return None
                found[path.relative_to(place).as_posix()] = path.read_bytes()
    except OSError:
        return None
    return found


def copy_place(root: Path, name: str) -> Tuple[Optional[Path], str]:
    """`(folder, "")` of `.github/skills/<name>` when it is a plain folder right in that folder (no link; the real path is inside it), else `(None, why)`: why is `missing`, `link` or `unproven`."""
    if not name or name.startswith(".") or any(mark in name for mark in "/\\:") or name.split("-")[0] in LOOSE_WORDS:
        return None, "unproven"
    base = root / SKILLS_DIR
    place = base / name
    try:
        if place.is_symlink():
            return None, "link"
        if not place.exists():
            return None, "missing"
        if not place.is_dir() or place.resolve().parent != base.resolve():
            return None, "unproven"
    except OSError:
        return None, "unproven"
    return place, ""


def prove_copy(root: Path, name: str) -> Tuple[str, str]:
    """`(state, why)` of a recorded copy in `.github/skills/`: `same` (it is exactly what a company skill, or a pack's skill as the older version renamed it, is now: the harness made it and nobody changed it),
    `changed` (it differs: a person changed it, or its source did), `unproven` (no source here to compare with), `link` (it is or holds a link), `missing` (not there any more)."""
    from . import skillcatalog, toolpacks  # noqa: PLC0415 - they read this module

    place, why = copy_place(root, name)
    if place is None:
        return why, ""
    have = tree(place)
    if have is None:
        return "link", ""
    sources: List[Dict[str, bytes]] = []
    for item in skillcatalog.roots(root, owners=["company"]):
        found = item.folder / name
        if found.is_dir() and not found.is_symlink():
            one = tree(found)
            if one is not None:
                sources.append(one)
    try:
        sources += toolpacks.old_renderings(root, name)
    except (OSError, ValueError):  # a pack that cannot be read is no source
        pass
    if not sources:
        return "unproven", ""
    return ("same", "") if any(one == have for one in sources) else ("changed", "")



COPY_WHY = {"changed": "company.copy.why.changed", "unproven": "company.copy.why.unproven", "link": "company.copy.why.link"}  # why an old copy stays: the keys are written out, so the check for unused texts finds them

def old_copies(root: Path) -> List[Dict[str, str]]:
    """The skill copies an older version made, as its two ledgers record them and as they lie in `.github/skills/` now: `[{name, state, why}]`; `state` as `prove_copy` (a name no longer there is left out).
    Reads files only."""
    from . import toolpacks  # noqa: PLC0415

    names = list(ledger_names(root))
    for entry in toolpacks.ledger(root)["packs"].values():
        names += [str(one) for one in entry.get("skills") or [] if isinstance(one, str)]
    out: List[Dict[str, str]] = []
    for name in dict.fromkeys(names):
        state, _why = prove_copy(root, name)
        if state != "missing":
            out.append({"name": name, "state": state, "why": say(COPY_WHY[state]) if state != "same" else ""})
    return out


def take_back_old(root: Path) -> Dict[str, Any]:
    """2.0: move the skill copies an older version made out of `.github/skills/`, so Copilot does not list them: a copy a ledger names AND that is the same as its source (`prove_copy`). It goes to
    `company-backup/<time>/<name>` (the company's) or `toolpack-backup/<time>/skills/<name>` (a pack's), and the name leaves the ledger. A copy that differs, has no source here or is a link stays,
    with the reason; so does a name no ledger has (a person's own skill). Nothing outside `.github/skills/` of this root is touched, and a second run changes nothing.
    Returns `{moved: [names], kept: [{name, why}], backup: str, lines: [...]}`."""
    from . import toolpacks  # noqa: PLC0415

    company_names = ledger_names(root)
    pack_names = [str(one) for entry in toolpacks.ledger(root)["packs"].values() for one in entry.get("skills") or [] if isinstance(one, str)]
    moved: List[str] = []
    gone: List[str] = []
    kept: List[Dict[str, str]] = []
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backups: Dict[str, Path] = {}
    for name in dict.fromkeys(company_names + pack_names):
        state, _why = prove_copy(root, name)
        if state == "missing":
            gone.append(name)
        elif state != "same":
            kept.append({"name": name, "why": say(COPY_WHY[state])})
        else:
            mine = name in company_names and name not in pack_names
            base = runtime_dir(root) / (BACKUP_DIR if mine else toolpacks.BACKUP_DIR) / stamp
            target = base / name if mine else base / "skills" / name
            place, _ = copy_place(root, name)  # looked at again: the move is of the folder proved just now
            if place is None:
                continue
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                spot, number = target, 1
                while spot.exists():
                    number += 1
                    spot = target.parent / f"{name}-{number}"
                shutil.move(str(place), str(spot))
            except OSError as error:
                kept.append({"name": name, "why": str(error)[:120]})
                continue
            moved.append(name)
            backups.setdefault("company" if mine else "pack", base)
    if moved or gone:
        if company_names:
            write_ledger(root, [name for name in company_names if name not in moved and name not in gone])
        toolpacks.forget_copies(root, moved + gone)
        treewatch.poke(root)
    lines: List[str] = []
    backup = str(backups.get("company") or backups.get("pack") or "")
    if moved:
        lines.append(say("company.copy.moved", n=len(moved), backup=" + ".join(dict.fromkeys(str(one) for one in backups.values()))))
    if kept:
        lines.append(say("company.copy.kept", items="; ".join(f"{item['name']} ({item['why']})" for item in kept)))
    return {"moved": moved, "kept": kept, "backup": backup, "lines": lines}


def ledger_names(root: Path) -> List[str]:
    """The skills the last sync put in `.github/skills/` (the company's own)."""
    try:
        found = json.loads((runtime_dir(root) / COPIES_LEDGER).read_text(encoding="utf-8"))
        return [str(name) for name in found.get("skills") or [] if isinstance(name, str) and name and "/" not in name]
    except (OSError, ValueError, AttributeError):
        return []


def ledger_files(root: Path) -> List[str]:
    """The instruction files the last sync put in `.github/instructions/` under the company's word (never `knowledgebase.instructions.md`: it is the harness's file, replaced)."""
    try:
        found = json.loads((runtime_dir(root) / COPIES_LEDGER).read_text(encoding="utf-8"))
        return [str(name) for name in found.get("instructions") or [] if isinstance(name, str) and name and "/" not in name]
    except (OSError, ValueError, AttributeError):
        return []


def write_ledger(root: Path, names: List[str], files: Optional[List[str]] = None) -> None:
    names = sorted(dict.fromkeys(names))
    files = sorted(dict.fromkeys(ledger_files(root) if files is None else files))
    if names == sorted(ledger_names(root)) and files == sorted(ledger_files(root)):
        return
    try:
        target = runtime_dir(root) / COPIES_LEDGER
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps({"skills": names, "instructions": files}, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass  # only the taking back of an old name needs it


def same(source: Path, target: Path) -> bool:
    if source.is_dir():
        return target.is_dir() and digests(source) == digests(target)
    return target.is_file() and source.read_bytes() == target.read_bytes()


def instruction_sources(folder: Path) -> List[Path]:
    """The instruction files of the company content: the `*.instructions.md` files right in `<company>/instructions/`, in the order of their names. A hidden file is none."""
    return [item for item in listed_files(folder / "instructions") if item.name.endswith(INSTRUCTION_SUFFIX) and item.name != INSTRUCTION_SUFFIX and not item.name.startswith(".")]


def instruction_copy(name: str, prefix: str) -> str:
    """The name of the copy in `.github/instructions/`: `<prefix>-<name>`; `knowledgebase.instructions.md` keeps its name, and a name that has the word already is not given it twice."""
    if name == MAIN_INSTRUCTION or not prefix or name.casefold().startswith(prefix.casefold() + "-"):
        return name
    return f"{prefix}-{name}"


def sync(root: Path, remove: bool = False) -> Dict[str, Any]:
    """Copy the content to `.github/`. `remove`: a skill of the company's word that left the content goes too, into the backup folder (a person asked for this sync; a sync at the end of another command removes nothing).
    1.7.38: a company pack in `company/tools/packs/` with the name of a factory pack stops the sync as a whole, before anything is copied, removed or written: `{found, failed: True, clashes, error, next, exit_code: 1}`.
    What the last good sync put stays as it was. The failure is read from the files each time (`toolpacks.clashes`), so there is nothing to clear once the pack is renamed."""
    from . import toolpacks  # it reads the policies this module's copies feed

    folder = targets.company_folder(root)
    if folder is None:
        packs = toolpacks.sync_skills(root)  # a folder added here for a trial still has skills to put
        return {"found": False, "next": say("company.sync.none"), **({"toolpacks": packs} if packs["lines"] or packs["put"] or packs["removed"] else {})}
    stop = toolpacks.clash_stop(root)
    if stop:
        return {"found": True, "failed": True, "company": str(folder), "copied": [], "clashes": toolpacks.clashes(root), "error": stop, "refused": [], "only_here": [], "files_gone": [], "already_same": 0, "next": stop, "exit_code": 1,
                "toolpacks": {"put": [], "removed": [], "updated": [], "refused": [], "unknown_use": [], "lines": toolpacks.clash_lines(root), "failed": True}}
    plan = copies(root, folder)
    done: List[str] = []
    for name, source, target in plan["pairs"]:
        if same(source, target):
            continue
        if source.is_dir():
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(source, target, ignore=shutil.ignore_patterns(*NOT_CONTENT))
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        done.append(name)
    taken_back: List[str] = []
    if remove and (plan["only_here"] or plan["files_gone"]):
        taken_back = plan["only_here"] + plan["files_gone"]
        backup = runtime_dir(root) / BACKUP_DIR / time.strftime("%Y%m%d-%H%M%S")
        backup.mkdir(parents=True, exist_ok=True)
        for name in plan["only_here"]:
            shutil.move(str(root / SKILLS_DIR / name), str(backup / name))
            done.append(f"{SKILLS_DIR}/{name}")
        for name in plan["files_gone"]:
            shutil.move(str(root / INSTRUCTIONS_DIR / name), str(backup / name))
            done.append(f"{INSTRUCTIONS_DIR}/{name}")
        plan["only_here"], plan["files_gone"] = [], []
    same_now = len(plan["pairs"]) - len([name for name in done if name in {pair[0] for pair in plan["pairs"]}])  # copies already as they should be (a copy taken back is not one of them)
    kept = [name for name in ledger_names(root) if (root / SKILLS_DIR / name).is_dir()]  # one that was taken back is gone from the folder now
    kept_files = [name for name in ledger_files(root) if (root / INSTRUCTIONS_DIR / name).is_file()]
    write_ledger(root, [Path(name).name for name, _source, _target in plan["pairs"] if name.startswith(SKILLS_DIR + "/")] + kept,
                 [Path(name).name for name, _source, _target in plan["pairs"] if name.startswith(INSTRUCTIONS_DIR + "/") and Path(name).name != MAIN_INSTRUCTION] + kept_files)
    packs = toolpacks.sync_skills(root)  # 2.0: puts no skill; moves the skill copies of an older version (the company's and the packs') that are provably the same as their source to the backup folder
    done += [f"{SKILLS_DIR}/{name}" for name in packs["put"] + packs["removed"]]
    if done:
        treewatch.poke(root)  # 1.9.2 (P3): the board rests what it knows of the company's files; a sync that put or took back something tells it
    plan["refused"] += [{"skill": item["skill"], "why": item["why"]} for item in packs["refused"]]
    return {"found": True, "company": str(folder), "copied": done, "taken_back": taken_back, "toolpacks": packs, "already_same": same_now, "refused": plan["refused"], "only_here": plan["only_here"], "files_gone": plan["files_gone"],
            "next": " ".join([say("company.sync.problems" if plan["refused"] else "company.sync.done"), *([say("company.sync.only_here", names=", ".join(plan["only_here"] + plan["files_gone"]))] if plan["only_here"] or plan["files_gone"] else [])]), "exit_code": 1 if plan["refused"] else 0}


def sync_after(root: Path, remove: bool = False) -> Optional[Dict[str, Any]]:
    """`sync` at the end of another command: a problem goes in that command's answer, it does not undo what was done. `remove` (the Save of Settings: the person asked, as for Sync now) takes back what left the content."""
    try:
        found = sync(root, remove=remove)
    except (CompanyError, OSError) as error:
        return {"error": str(error)}
    found.pop("exit_code", None)
    if found.get("failed"):  # the same shape as any other problem of a sync at the end of a command (1.7.38)
        return {"error": found["error"], "clashes": found.get("clashes") or []}
    return found if found["found"] or found.get("toolpacks") else None


def drift(root: Path) -> Optional[Dict[str, Any]]:
    """For `doctor`: the copies that differ from the company content; None when there is no company content."""
    folder = targets.company_folder(root)
    if folder is None:
        return None
    try:
        plan = copies(root, folder)
    except CompanyError as error:
        return {"problem": str(error), "stale": [], "refused": []}
    return {"problem": "", "stale": [name for name, source, target in plan["pairs"] if not same(source, target)] + [f"{INSTRUCTIONS_DIR}/{name}" for name in plan["files_gone"]] + [row["path"] for row in pack_changes(root)],
            "refused": [item["skill"] for item in plan["refused"]], "version": str(read_json(folder / MANIFEST_FILE).get("version") or "")}


def difference(name: str, source: Path, target: Path) -> List[Dict[str, str]]:
    """What a sync would do to one copy, file by file: `add`, `change` or `remove`."""
    if not source.is_dir():
        return [] if same(source, target) else [{"path": name, "change": "change" if target.exists() else "add"}]
    new, old = digests(source), digests(target) if target.is_dir() else {}
    return [{"path": f"{name}/{path}", "change": "add" if path not in old else "remove" if path not in new else "change"} for path in sorted(set(new) | set(old)) if new.get(path) != old.get(path)]


def pack_changes(root: Path) -> List[Dict[str, str]]:
    """What `sync` would do to the skills in `.github/skills/` (2.0): take back each copy an older version made that is provably the same as its source. Never put one."""
    try:
        return [{"path": f"{SKILLS_DIR}/{row['name']}", "change": "remove"} for row in old_copies(root) if row["state"] == "same"]
    except Exception:  # noqa: BLE001 - a broken pack must not stop the comparison
        return []


def wanted_prefix(folder: Path) -> str:
    """The word of `company.json`, in the form the harness takes; "" when it cannot be read."""
    try:
        return str(read_json(folder / CONFIG_FILE).get("skill_prefix") or "").strip().lower()
    except CompanyError:
        return ""


def diff(root: Path) -> Dict[str, Any]:
    """The company content against its copies, and what a sync would change. It reads files only, so the board can ask every 2 minutes.
    An instruction file taken out of the content is seen by the ledger of the last sync (`ledger_files`), except `knowledgebase.instructions.md`: its copy then looks like the file the harness ships."""
    folder = targets.company_folder(root)
    if folder is None:
        return {"found": False, "in_sync": True, "changes": [], "total": 0, "refused": [], "problem": "", "next": say("company.sync.none")}
    from . import toolpacks

    stop = toolpacks.clash_stop(root)
    if stop:  # a sync would stop at once (1.7.38): the window says why instead of offering it
        return {"found": True, "in_sync": False, "changes": [], "total": 0, "refused": [], "problem": stop, "clashes": toolpacks.clashes(root), "next": stop}
    try:
        plan = copies(root, folder)
    except CompanyError as error:
        word, have = skillcheck.usable(wanted_prefix(folder)), skillcheck.company_prefix(root)
        problem = (say("company.prefix.board", word=word, have=have) if have else say("company.prefix.board.none", word=word)) if word else str(error)  # 1.7.38: "another one" only when there is one
        return {"found": True, "in_sync": False, "changes": [], "total": 0, "refused": [], "problem": problem, "fix": word, "next": str(error)}
    changes = [row for name, source, target in plan["pairs"] for row in difference(name, source, target)] + [{"path": f"{SKILLS_DIR}/{name}", "change": "remove"} for name in plan["only_here"]]
    changes += [{"path": f"{INSTRUCTIONS_DIR}/{name}", "change": "remove"} for name in plan["files_gone"]]  # a file taken out of the content (1.7.38)
    changes += pack_changes(root)
    same_now = not changes and not plan["refused"]
    return {"found": True, "in_sync": same_now, "changes": changes[:DIFF_SHOWN], "total": len(changes), "refused": plan["refused"], "problem": "", "next": say("company.diff.same" if same_now else "company.sync.problems" if not changes else "company.diff.differs.one" if len(changes) == 1 else "company.diff.differs", count=len(changes))}


# --- pack: the owner's zip ----------------------------------------------------------------------------------------------------------------------------------


def listed_files(folder: Path) -> List[Path]:
    """The files right in a folder; none when it cannot be read."""
    try:
        return sorted(item for item in folder.iterdir() if item.is_file())
    except OSError:
        return []


def misplaced(kb: Path, word: str, wanted: str) -> List[str]:
    """Files in the usual places whose name has `word`, other than the one the harness reads, as paths inside the knowledge base: a person put it in the wrong place or spelled it another way."""
    places = (kb, kb / targets.COMPANY_DIR, (kb / wanted).parent)
    found = {item.relative_to(kb).as_posix() for place in places for item in listed_files(place) if word in item.name.casefold() and item.suffix.casefold() == ".md"}
    return sorted(found - {wanted})[:3]


def layout(kb: Path) -> List[Dict[str, Any]]:
    """How a knowledge base folder stands against the layout the harness reads, part by part: `{key, ok, count, text}`. A look at files; nothing runs and nothing is refused."""
    company = kb / targets.COMPANY_DIR
    count = len(domainskills.domain_folders(kb))
    out: List[Dict[str, Any]] = [{"key": "domains", "ok": count > 0, "count": count, "text": say("setup.layout.domains", n=count) if count else say("setup.layout.domains.none")}]
    if not company.is_dir():
        out.append({"key": "company", "ok": False, "count": 0, "text": say("setup.layout.company.none")})
    guide = f"{targets.COMPANY_DIR}/instructions/{MAIN_INSTRUCTION}"
    near = misplaced(kb, "instructions", guide)
    many = len(instruction_sources(company))
    if many:
        out.append({"key": "instructions", "ok": True, "count": many, "text": say("setup.layout.instructions" if many == 1 and (kb / guide).is_file() else "setup.layout.instructions.many", n=many)})
    elif near or company.is_dir():
        out.append({"key": "instructions", "ok": False, "count": 0, "text": say("setup.layout.moved", found=near[0], wanted=guide) if near else say("setup.layout.instructions.none", wanted=guide)})
    rules = f"{targets.COMPANY_DIR}/{standards.COMPANY_FILE}"
    near = misplaced(kb, "standard", rules)
    many = len(standards.rule_files(company / standards.COMPANY_FOLDER))
    if many:
        out.append({"key": "standards", "ok": True, "count": many, "text": say("setup.layout.standards")})
    elif near or company.is_dir():
        out.append({"key": "standards", "ok": False, "count": 0, "text": say("setup.layout.moved", found=near[0], wanted=rules) if near else say("setup.layout.standards.none", wanted=rules)})
    if company.is_dir():
        out += skills_part(company)
        out += tools_part(company)
    return out


def tools_part(company: Path) -> List[Dict[str, Any]]:
    """The tools of a company pack (`tools/packs.json`, `tools/packs/`, `tools/connections.json`): how many packs and connections, or what is wrong. None is no fault: a team may reach no tool."""
    from . import toolpacks  # it reads what this module syncs

    base = company / toolpacks.COMPANY_PACKS
    packs = sorted(item for item in base.iterdir() if item.is_dir()) if base.is_dir() else []
    path = company / TOOLS_DIR / CONNECTIONS_FILE
    recipe = company / TOOLS_DIR / COMPUTER_FILE
    use_file = company / toolpacks.USE_FILE
    if not packs and not path.is_file() and not recipe.is_file() and not use_file.is_file():
        return []
    errors: List[str] = []
    if recipe.is_file():
        from . import launchenv

        try:
            for fault in launchenv.recipe_errors(json.loads(recipe.read_text(encoding="utf-8-sig"))):
                errors.append(f"{COMPUTER_FILE}: {fault}")
        except ValueError as error:
            errors.append(f"{COMPUTER_FILE}: {error}")
    for folder in packs:
        try:
            toolpacks.manifest(folder)
        except toolpacks.ToolpackError as error:
            errors.append(str(error))
    used: List[Any] = []
    if use_file.is_file():
        try:
            used = read_json(use_file).get("use") or []
            if not isinstance(used, list) or not all(isinstance(item, str) for item in used):
                raise ValueError("`use` is a list of pack names")
        except Exception as error:  # noqa: BLE001 - told here, in one line
            errors.append(f"{use_file.name}: {error}")
            used = []
    listed: Dict[str, Any] = {}
    if path.is_file():
        try:
            listed = read_json(path).get("connections") or {}
            if not isinstance(listed, dict):
                raise ValueError("`connections` is not an object")
        except Exception as error:  # noqa: BLE001 - told here, in one line
            errors.append(f"{CONNECTIONS_FILE}: {error}")
    if errors:
        return [{"key": "tools", "ok": False, "count": 0, "text": say("setup.layout.tools.bad", error=errors[0])}]
    return [{"key": "tools", "ok": True, "count": len(packs) + len(used) + len(listed), "text": say("setup.layout.tools", packs=len(packs) + len(used), n=len(listed))}]


def skills_part(company: Path) -> List[Dict[str, Any]]:
    """The company skills of a knowledge base: how many, and which names lack the word of `company.json`. Every one is read where it lies, so a missing word is told and is no fault. No skills is no fault: a team may have none."""
    try:
        word = skillcheck.usable(str(read_json(company / CONFIG_FILE).get("skill_prefix") or "").strip().lower())
    except Exception:  # noqa: BLE001 - a broken file is told by the sync; here it is a word that is not there
        word = ""
    try:
        names = sorted(item.name for item in (company / "skills").iterdir() if item.is_dir() and not item.name.startswith("."))
    except OSError:
        names = []
    if not names:
        return []
    if not word:
        return [{"key": "skills", "ok": True, "count": len(names), "text": say("setup.layout.skills.word", n=len(names), file=f"{targets.COMPANY_DIR}/{CONFIG_FILE}")}]
    other = [name for name in names if not name.startswith(word + "-")]
    if other:
        return [{"key": "skills", "ok": True, "count": len(names), "text": say("setup.layout.skills.names", n=len(names), names=", ".join(other[:5]), word=word)}]
    return [{"key": "skills", "ok": True, "count": len(names), "text": say("setup.layout.skills", n=len(names))}]


FOUND_FOR = 10.0  # seconds a "found in place" answer is kept in the board server, at most
FOUND_KEPT = 8
_found: Dict[str, Tuple[float, Tuple[Any, ...], List[str]]] = {}
_FOUND_LOCK = threading.Lock()  # (hook concurrency) the board judges calls of several sessions in threads of one process; `_found` is read and trimmed under it, never while `layout` runs


def _looks(kb: Path) -> Tuple[Any, ...]:
    """The stamps (modification time, size) of the folders and files `layout` looks at; None for one that is not there. A stat each, no listing."""
    company = kb / targets.COMPANY_DIR
    places = [kb, kb / "domains", company, company / "instructions", company / "standards", company / "skills", company / TOOLS_DIR, company / TOOLS_DIR / "packs",
              company / CONFIG_FILE, company / TOOLS_DIR / CONNECTIONS_FILE, company / TOOLS_DIR / COMPUTER_FILE, company / "tools" / "packs.json"]
    stamps: List[Any] = []
    for place in places:
        try:
            info = place.stat()
            stamps.append((info.st_mtime_ns, info.st_size, info.st_ino))
        except OSError:
            stamps.append(None)
    return tuple(stamps)


def found_in_place(root: Path) -> List[str]:
    """1.9.2 (P3): in the board's process the answer stands for a generation of the rest (`treewatch`: the start, 4 hours, a write of the harness itself); the knowledge base is looked at then, not at each drawing."""
    return treewatch.rested(("found_in_place", str(root)), lambda: _found_in_place(root), deep=True)


def _found_in_place(root: Path) -> List[str]:
    """What the board shows in green: the parts of the knowledge base in place that are right. Quick: a few file looks. Empty with no knowledge base.
    1.8.x: in the board server the answer is kept while the stamps of what `layout` looks at stay the same and for FOUND_FOR seconds at most (it was nine listings for every poll); a hook and the command line look every time."""
    for _name, path in targets.knowledge_bases(root):
        if targets.knowledge_base_content(path):
            if not filecache.enabled():
                return [item["text"] for item in layout(path) if item["ok"]]
            key, looks, now = str(path), _looks(path), time.monotonic()
            with _FOUND_LOCK:
                held = _found.get(key)
            if held is not None and held[1] == looks and now - held[0] < FOUND_FOR:
                return list(held[2])
            lines = [item["text"] for item in layout(path) if item["ok"]]
            with _FOUND_LOCK:
                while len(_found) >= FOUND_KEPT and key not in _found:
                    _found.pop(next(iter(_found)))
                _found[key] = (now, looks, lines)
            return list(lines)
    return []


def skill_trouble(folder: Path, word: str) -> str:
    """The first error of `skill check` in a company skill, with its name; "" when there is none. A name without the word is no error: the skill is read all the same."""
    why = next(iter(skillcheck.check(folder, word)["errors"]), "")
    stops = ". \u3002"  # a full stop in English and in Chinese; outside the f-string: Python before 3.12 refuses a backslash there
    return f"{folder.name}: {why.rstrip(stops)}" if why else ""  # the message that holds the list ends with its own full stop


def changed_lines(status: bytes) -> List[str]:
    """The lines of `git status --porcelain` that count. A `__pycache__` is no change of a person's, and a package holds only what git has anyway."""
    return [line for line in status.decode("utf-8", "replace").splitlines() if line.strip() and "__pycache__" not in line and not line.endswith(".pyc")]


def check_for_pack(root: Path, kb: Path) -> str:
    """The word of the company's skills, once what would go in the package passes the same checks a colleague's copy will run."""
    if not (kb / ".git").exists():
        raise CompanyError(say("company.pack.no_git", path=str(kb)))
    state = git(kb, "status", "--porcelain")
    if state.returncode != 0:
        raise CompanyError(say("company.git_failed", error=state.stderr.decode("utf-8", "replace").strip()))
    dirty = changed_lines(state.stdout)
    if dirty:
        raise DirtyError(kb, dirty)
    word = skillcheck.usable(read_json(kb / targets.COMPANY_DIR / CONFIG_FILE).get("skill_prefix", ""))
    if not word:
        raise CompanyError(say("company.pack.no_word", path=f"{targets.COMPANY_DIR}/{CONFIG_FILE}"))
    source = kb / targets.COMPANY_DIR / "skills"
    bad = [why for why in (skill_trouble(item, word) for item in sorted(source.iterdir()) if item.is_dir()) if why] if source.is_dir() else []
    if bad:
        raise BadSkills(bad)
    errors = kbstd.check(root)["errors"]
    if errors:
        raise CompanyError(say("company.pack.kb_errors", count=errors))
    return word


def pack_check(root: Path) -> Dict[str, Any]:
    """The checks a package passes before it is made, with no folder chosen yet (1.7.38: the board checks first and asks where to put the file afterwards): nothing uncommitted, the skills,
    the form of the knowledge base. `{ok, word}`; the errors are those of `pack`."""
    folder = targets.company_folder(root)
    if folder is None:
        raise CompanyError(say("company.pack.none"))
    return {"ok": True, "word": check_for_pack(root, folder.parent)}


def commit_changes(root: Path) -> Dict[str, Any]:
    """Commit what is changed in the knowledge base, for the person who pressed Commit on the board (`git add -A`, one commit). `{committed, lines}`."""
    folder = targets.company_folder(root)
    if folder is None:
        raise CompanyError(say("company.pack.none"))
    kb = folder.parent
    if not (kb / ".git").exists():
        raise CompanyError(say("company.pack.no_git", path=str(kb)))
    state = git(kb, "status", "--porcelain")
    lines = changed_lines(state.stdout) if state.returncode == 0 else []
    if not lines:
        return {"committed": False, "lines": []}
    for arguments in (("add", "-A"), ("commit", "-q", "-m", "Update the knowledge base")):
        done = git(kb, *arguments)
        if done.returncode != 0:
            raise CompanyError(say("company.git_failed", error=(done.stderr or done.stdout).decode("utf-8", "replace").strip()[:300]))
    return {"committed": True, "lines": lines}


def next_version(out: Path, word: str) -> str:
    """The date and the minute (1.7.38): two packages of one day do not overwrite each other. Made in the same minute, the second gets `.2`."""
    today = time.strftime("%Y.%m.%d-%H%M")
    version, count = today, 1
    while (out / f"{word}-kb-{version}.zip").exists():
        count += 1
        version = f"{today}.{count}"
    return version


def pack(root: Path, raw_out: str) -> Dict[str, Any]:
    folder = targets.company_folder(root)
    if folder is None:
        raise CompanyError(say("company.pack.none"))
    kb = folder.parent
    out = Path(raw_out).expanduser()
    if not out.is_absolute() or not out.is_dir():
        raise CompanyError(say("company.pack.out", path=raw_out))
    if kb.resolve() == out.resolve() or kb.resolve() in out.resolve().parents:
        raise CompanyError(say("company.pack.out", path=raw_out))
    word = check_for_pack(root, kb)
    listed = git(kb, "ls-files", "-z")
    if listed.returncode != 0:
        raise CompanyError(say("company.git_failed", error=listed.stderr.decode("utf-8", "replace").strip()))
    names = sorted(name for name in listed.stdout.decode("utf-8").split("\0") if name and name != MANIFEST_PATH)
    linked = [name for name in names if (kb / name).is_symlink()]
    if linked:
        raise CompanyError(say("company.pack.links", names=", ".join(linked[:SHOWN])))
    version = next_version(out, word)
    target = out / f"{word}-kb-{version}.zip"
    manifest: Dict[str, Any] = {"schema_version": 1, "version": version, "made": time.strftime("%Y-%m-%d %H:%M"), "harness": harness_version(root), "skill_prefix": word, "files": {}}
    try:
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as package:
            for name in names:
                data = (kb / name).read_bytes()
                manifest["files"][name] = digest(data)
                package.writestr(zip_entry(name, zip_mode(kb, name, data)), data)
            package.writestr(zip_entry(MANIFEST_PATH, 0o644), json.dumps(manifest, indent=2, sort_keys=True))
    except OSError:
        target.unlink(missing_ok=True)
        raise
    return {"package": str(target), "version": version, "harness": manifest["harness"], "files": len(names), "next": say("company.pack.done")}


# --- update: a colleague's copy of the knowledge base from a zip ----------------------------------------------------------------------------------------------


def safe_name(name: str) -> bool:
    path = PurePosixPath(name)
    return bool(name) and "\\" not in name and ":" not in name and not path.is_absolute() and ".." not in path.parts and not NOT_CONTENT.intersection(path.parts)


def manifest_fault(error: Exception) -> str:
    """What went wrong with a package, in words: a part the manifest lacks is named (a bare `KeyError: 'files'` said nothing), a manifest that is not an object is said so."""
    key = error.args[0] if isinstance(error, KeyError) and error.args else None
    if isinstance(key, str) and re.fullmatch(r"\w+", key):
        return say("company.update.bad.part", file=MANIFEST_PATH, part=key)
    if isinstance(error, (TypeError, AttributeError)):
        return say("company.update.bad.shape", file=MANIFEST_PATH)
    if isinstance(error, zipfile.BadZipFile):
        return say("company.update.bad.not_zip")
    if isinstance(error, (json.JSONDecodeError, UnicodeDecodeError)):
        return say("company.update.bad.json", file=MANIFEST_PATH)
    if isinstance(error, OSError):
        return say("company.update.bad.read", reason=error.strerror or type(error).__name__)
    return str(error)


def load(raw: str) -> Tuple[Path, Dict[str, Any]]:
    """The package and its manifest, every file checked against it: a bad zip stops here, before any file is touched."""
    path = Path(raw).expanduser()
    if not path.is_absolute() or not path.is_file():
        raise CompanyError(say("company.update.from", path=raw))
    try:
        with zipfile.ZipFile(path) as package:
            if MANIFEST_PATH not in package.namelist():
                raise CompanyError(say("company.update.not_package", path=str(path), file=MANIFEST_PATH))
            manifest = json.loads(package.read(MANIFEST_PATH).decode("utf-8"))
            files = manifest["files"]
            if set(package.namelist()) != set(files) | {MANIFEST_PATH} or not all(safe_name(name) for name in files):
                raise ValueError(say("company.update.bad.files", file=MANIFEST_PATH))
            for name, wanted in files.items():
                if digest(package.read(name)) != wanted:
                    raise ValueError(say("company.update.bad.damaged", name=name))
            str(manifest["version"])
    except (OSError, KeyError, TypeError, AttributeError, ValueError, zipfile.BadZipFile) as error:
        raise CompanyError(say("company.update.bad_zip", path=str(path), error=manifest_fault(error))) from None
    return path, manifest


def target_kb(root: Path) -> Path:
    """Where a package goes: the knowledge base with company content, else the first one there is."""
    folder = targets.company_folder(root)
    if folder is not None:
        return folder.parent
    return next((path for _name, path in targets.knowledge_bases(root) if path.is_dir()), root / targets.KB_DIR)


def compare(kb: Path, files: Dict[str, str]) -> Dict[str, List[str]]:
    """`new`, `changed`, `removed`: what the package does to the knowledge base. `local`: files someone changed here since the last package."""
    here = digests(kb) if kb.is_dir() else {}
    here.pop(MANIFEST_PATH, None)
    was = read_json(kb / MANIFEST_PATH).get("files") or {}
    empty = not was and set(here) <= PLACEHOLDER
    return {
        "new": sorted(name for name in files if name not in here),
        "changed": sorted(name for name in files if name in here and here[name] != files[name]),
        "removed": sorted(name for name in here if name not in files),
        "local": [] if empty else sorted(name for name, value in here.items() if value != files.get(name) and value != was.get(name)),
    }


def commit(kb: Path, version: str) -> bool:
    """The knowledge base is a repository a task writes back to: it stays clean, on its base branch."""
    if not (kb / ".git").exists():
        return False
    return git(kb, "add", "-A").returncode == 0 and git(kb, "commit", "-q", "-m", f"Company package {version}").returncode == 0


def apply_package(root: Path, kb: Path, path: Path, manifest: Dict[str, Any], change: Dict[str, List[str]]) -> Optional[Path]:
    backup = None
    if change["local"]:
        backup = runtime_dir(root) / BACKUP_DIR / time.strftime("%Y%m%d-%H%M%S")
        for name in change["local"]:
            (backup / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(kb / name, backup / name)
    with zipfile.ZipFile(path) as package:
        for name in change["new"] + change["changed"]:
            (kb / name).parent.mkdir(parents=True, exist_ok=True)
            (kb / name).write_bytes(package.read(name))
        restore_modes(kb, package, sorted(manifest["files"]))  # before the commit below: the run bit is part of the version
        for name in change["removed"]:
            (kb / name).unlink()
        for folder in sorted((item for item in kb.rglob("*") if item.is_dir() and ".git" not in item.relative_to(kb).parts), key=lambda item: len(item.parts), reverse=True):
            if not any(folder.iterdir()):
                folder.rmdir()
        (kb / MANIFEST_PATH).parent.mkdir(parents=True, exist_ok=True)
        (kb / MANIFEST_PATH).write_bytes(package.read(MANIFEST_PATH))  # last: a run that stopped halfway can simply be run again
    return backup


# --- update from a folder: a git pull, listed first (Q5, 1.7.38) -------------------------------------------------------------------------------------------


UPDATE_SHOWN = 12  # files listed in the preview; `total` has them all
UPDATE_SUBJECTS = 3  # commit subjects told when the copy is ahead
SEND_SUBJECTS = 10  # the titles the window of "Send to the folder" lists (1.7.38, C13 FA-3)


def _git_say(result: subprocess.CompletedProcess) -> str:
    """The first line git said on a failure, for a person."""
    text = (result.stderr or b"").decode("utf-8", "replace").strip() or (result.stdout or b"").decode("utf-8", "replace").strip()
    return next((line.strip() for line in text.splitlines() if line.strip()), "")[:240]


def _commit_subjects(kb: Path, span: str, limit: int = UPDATE_SUBJECTS) -> List[str]:
    done = git(kb, "log", "--format=%s", "-n", str(limit), span)
    return [line.strip() for line in done.stdout.decode("utf-8", "replace").splitlines() if line.strip()] if done.returncode == 0 else []


def _pull_branch(kb: Path, fallback: str) -> str:
    """The branch the folder pulls: the one this copy is on, or the folder's own when this copy has none checked out."""
    named = git(kb, "rev-parse", "--abbrev-ref", "HEAD")
    here = named.stdout.decode("utf-8", "replace").strip() if named.returncode == 0 else ""
    return here if here and here != "HEAD" else fallback


def _pull_line(kb: Path, source: Path, fallback: str) -> str:
    """The one command that brings the commits of this copy into the folder (the board's button runs it in its Terminal, after a window that names the folder, the branch and the commits): a fast-forward only, so the folder never gets a merge. Empty when a path cannot be quoted."""
    branch = _pull_branch(kb, fallback)
    if '"' in str(source) or '"' in str(kb) or not re.fullmatch(r"[\w./+-]+", branch):
        return ""
    return f'git -C "{source}" pull --ff-only "{kb}" {branch}'


def folder_update(root: Path, raw: str, apply: bool = False) -> Dict[str, Any]:
    """Update the knowledge base here from a folder that holds it, by git (Q5): what the folder has that this copy has not is listed first, and only a person who says yes gets it.
    Nothing here replaces or drops a commit of this copy. `state`:

      behind     the folder has commits this copy has not (`behind`), and the copy has none the folder lacks: `changes` (first UPDATE_SHOWN of `total`), `counts`; with `apply` they are merged (fast-forward only)
      same       the copy has everything the folder has
      ahead      the copy has commits the folder lacks (`ahead`, `subjects`): stop; they are never replaced. `behind` says whether the folder has new ones too; `pull` is the command that brings them into the folder (none when the folder moved on too: that needs a merge)
      unrelated  the two share no history: stop
      dirty      files changed here and not committed would be changed by the update (`files`): stop
      plain      the folder or this copy is no git repository: nothing to pull; the caller falls back to the old way (copy the folder, the old one to a backup)
      error      git could not read the folder (`why`)

    `why` is the sentence for the person (empty when all is well); `text` the preview. A fetch writes objects into this copy's `.git`, never a branch, never a file."""
    kb = root / targets.KB_DIR
    source = Path(raw)
    out: Dict[str, Any] = {"state": "plain", "why": "", "text": "", "behind": 0, "ahead": 0, "changes": [], "total": 0, "counts": {"add": 0, "change": 0, "remove": 0}, "subjects": [], "files": [], "uncommitted_there": 0, "branch": "", "pull": "", "send": {}}
    if not (kb / ".git").exists() or not (source / ".git").exists():
        return out
    branch = git(source, "rev-parse", "--abbrev-ref", "HEAD")
    if branch.returncode != 0:
        return dict(out, state="error", why=say("company.folder.error", error=_git_say(branch)))
    name = branch.stdout.decode("utf-8", "replace").strip() or "HEAD"
    out["branch"] = name
    fetched = git(kb, "fetch", "--no-tags", "--quiet", str(source), name)
    if fetched.returncode != 0:
        return dict(out, state="error", why=say("company.folder.error", error=_git_say(fetched)))
    counts = git(kb, "rev-list", "--left-right", "--count", "HEAD...FETCH_HEAD").stdout.decode("utf-8", "replace").split()
    ahead, behind = (int(counts[0]), int(counts[1])) if len(counts) == 2 and all(item.isdigit() for item in counts) else (0, 0)
    out.update(ahead=ahead, behind=behind)
    if ahead and git(kb, "merge-base", "HEAD", "FETCH_HEAD").returncode != 0:  # nothing of this copy is in the folder: if it had no commit of its own, the folder would contain it (a process costs a second on a work computer: asked only here)
        return dict(out, state="unrelated", why=say("company.folder.unrelated"))
    there = git(source, "status", "--porcelain")
    out["uncommitted_there"] = len(changed_lines(there.stdout)) if there.returncode == 0 else 0
    if ahead:  # a commit of this copy the folder lacks: never replaced, never dropped
        out["subjects"] = _commit_subjects(kb, "FETCH_HEAD..HEAD")
        count = lambda n: say("company.commits.one") if n == 1 else say("company.commits", n=n)  # noqa: E731
        if behind:  # both moved on: a fast-forward cannot join them, and a merge is for the person's git tool; no button
            return dict(out, state="ahead", why=say("company.folder.ahead.both", here=count(ahead), there=count(behind)))
        pull = _pull_line(kb, source, name)
        send = {"folder": str(source), "branch": _pull_branch(kb, name), "subjects": _commit_subjects(kb, "FETCH_HEAD..HEAD", SEND_SUBJECTS), "ahead": ahead} if pull else {}  # what the window of "Send to the folder" shows before it runs the line (C13 FA-3)
        return dict(out, state="ahead", pull=pull, send=send, why=say("company.folder.ahead" if ahead > 1 else "company.folder.ahead.one", n=ahead))
    if not behind:
        return dict(out, state="same", text=say("company.folder.same"))
    listed = git(kb, "diff", "--name-status", "--no-renames", "-z", "HEAD", "FETCH_HEAD")
    if listed.returncode != 0:
        return dict(out, state="error", why=say("company.folder.error", error=_git_say(listed)))
    parts = listed.stdout.decode("utf-8", "replace").split("\0")
    rows = [(parts[index], parts[index + 1]) for index in range(0, len(parts) - 1, 2) if parts[index]]
    kinds = {"A": "add", "D": "remove"}
    order = {"add": 0, "change": 1, "remove": 2}  # the order of the sentence: new, changed, removed
    changes = sorted(({"path": path, "change": kinds.get(code[:1], "change")} for code, path in rows), key=lambda row: (order[row["change"]], row["path"]))
    for row in changes:
        out["counts"][row["change"]] += 1
    out.update(changes=changes[:UPDATE_SHOWN], total=len(changes))
    mine = git(kb, "status", "--porcelain", "-z")
    held = {chunk[3:] for chunk in mine.stdout.decode("utf-8", "replace").split("\0") if len(chunk) > 3 and chunk[:2] != "??"} if mine.returncode == 0 else set()
    clash = sorted(held & {row["path"] for row in changes})
    if clash:  # git would refuse to overwrite them: said before, with the names
        return dict(out, state="dirty", files=clash[:UPDATE_SHOWN], why=say("company.folder.dirty", files=", ".join(clash[:UPDATE_SHOWN]) + (" ..." if len(clash) > UPDATE_SHOWN else "")))
    counts_out = out["counts"]
    what = messages.joined(say(key, n=counts_out[kind]) for kind, key in (("add", "company.part.new"), ("change", "company.part.changed"), ("remove", "company.part.removed")) if counts_out[kind]) or say("company.part.none")  # a part of nothing is left out
    out["text"] = say("company.folder.behind" if behind > 1 else "company.folder.behind.one", n=behind, what=what) \
        + (" " + say("company.folder.uncommitted.one" if out["uncommitted_there"] == 1 else "company.folder.uncommitted", n=out["uncommitted_there"]) if out["uncommitted_there"] else "")
    out["state"] = "behind"
    if not apply:
        return out
    merged = git(kb, "merge", "--ff-only", "--quiet", "FETCH_HEAD")
    if merged.returncode != 0:
        raise CompanyError(say("company.folder.error", error=_git_say(merged)))
    treewatch.poke(root)  # 1.9.2 (P3)
    return dict(out, state="updated", text=say("company.folder.done", commits=say("company.commits.one") if behind == 1 else say("company.commits", n=behind), files=say("ready.files.one") if len(changes) == 1 else say("ready.files", n=len(changes))))


def update(root: Path, raw: str, apply: bool = False, interactive: Optional[bool] = None) -> Dict[str, Any]:
    if apply:
        try:
            approval.require_person("company update --apply", interactive, typed=False)
        except approval.Refused as error:
            raise CompanyError(str(error)) from error
    path, manifest = load(raw)
    kb = target_kb(root)
    if kb.resolve() in path.resolve().parents:
        raise CompanyError(say("company.update.from", path=raw))
    change = compare(kb, manifest["files"])
    result: Dict[str, Any] = {"package": str(path), "version": manifest["version"], "made": manifest.get("made", ""), "tested_on_harness": manifest.get("harness", ""), "this_harness": harness_version(root), "knowledge_base": str(kb),
                              "skill_prefix": manifest.get("skill_prefix", ""), "new": len(change["new"]), "changed": len(change["changed"]), "removed": len(change["removed"]), "changed_here": change["local"][:SHOWN], "changed_here_count": len(change["local"])}
    if not apply:
        result.update(next=say("company.update.dry"), _next_person=say("company.update.person"))
        return result
    backup = apply_package(root, kb, path, manifest, change)
    treewatch.poke(root)  # 1.9.2 (P3): the board rests what it knows of the company's files
    result.update(backup=str(backup) if backup else "", committed=commit(kb, str(manifest["version"])), synced=sync_after(root), next=say("company.update.done"))
    return result
