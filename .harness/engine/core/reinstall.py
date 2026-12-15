"""`harness reinstall --from <old copy>`: carry what only this machine holds from an older copy of the harness to this one (1.5.8).

A new copy of the repository has the shipped files only. What git ignores is the person's: the tasks, the reports, the
goals, the home of the super agent (`.workspace/super/`, file by file, as `runtime/`), `.harness/runtime/` (which session holds which task, the logs the reports read, the repository map cache), the
`*.override.json` policies, the identities for the servers (`.harness/.env`, 1.7.10) and the knowledge base with its own `.git`. Lose `runtime/` and a chat that goes on in an old
session no longer finds its task. This copies all of it; the old copy is not changed.

Without `--apply` nothing is written (an agent may run that). With it, only a person at a terminal may run it.
Never overwritten: what the new copy already has is skipped and listed, so a run can be repeated.
Not carried: `runtime/capture/` (debug input, large, holds code), `runtime/board-serve.json` (the old process's port), `runtime/skillcache.json` (keyed by the old copy's paths),
the target repositories (outside the harness), the short command (in PATH; `doctor` says when it points at the old copy).
Shipped files the company changed (the code standards, the knowledge base instructions) are carried
when git in the old copy says they were changed there. Any other changed file is only listed. Every skill folder of the old `.github/skills/` is carried but the harness's own and the unchanged copies the harness made of
company or pack skills (they are read where they are kept); what is not carried is named. Then `company sync`: the copies in `.github/` come from the company content of the knowledge base.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import approval, company as company_content, config, messages, skillcheck, tasks
from .paths import long_path, runtime_dir, short_path
from .registry import harness_version

KB_DIR = "knowledge-base"
GOALS_DIR = ".workspace/goals"
REPORTS_DIR = ".workspace/reports/tasks"
POLICIES_DIR = ".harness/policies"
SKILLS_DIR = ".github/skills"
HARNESS_WORDS = ("harness", "generic")  # the first word of the skills the harness ships (`domain-*` are the company's)
RUNTIME_LEFT_OUT = {"capture", "board-serve.json", "skillcache.json"}  # the last: it is keyed by the paths of the old copy
SUPER_DIR = ".workspace/super"  # the home of the super agent: carried file by file, like `runtime/`
COMPANY_FILES = (".harness/standards/code-standards.md", ".github/instructions/knowledgebase.instructions.md")
PLACEHOLDER = {"README.md", ".gitkeep"}  # what an empty knowledge base ships with
LEFT_ALONE_SHOWN = 20
FAILED_FILES_SHOWN = 20  # the files of one item that could not be copied, by name; the rest are counted
ERROR_CODE = re.compile(r"^\[(?:Errno|WinError) -?\d+\]\s*")
ERROR_PATHS = re.compile(r":\s*'[^']*'(?:\s*->\s*'[^']*')?\s*$")
GIT_SECONDS = 60


class ReinstallError(Exception):
    pass


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, **values)


def numbers(version: str) -> tuple:
    from .registry import version_numbers

    return version_numbers(version)  # `1.9.0-beta` is 1.9.0, not (0,)


def source_of(root: Path, raw: str) -> Path:
    """The old copy, checked: an absolute path, a folder with a registry, not this copy and not inside or around it, not newer."""
    path = Path(raw).expanduser() if raw else Path("")
    if not raw or not path.is_absolute():
        raise ReinstallError(say("reinstall.from.relative", path=raw))
    old = path.resolve()
    if not (old / ".harness" / "registry.json").is_file():
        raise ReinstallError(say("reinstall.from.not_harness", path=str(old)))
    here = root.resolve()
    if old == here or old in here.parents or here in old.parents:
        raise ReinstallError(say("reinstall.from.same", path=str(old)))
    try:  # the file as it is: an older release has an older registry form that the schema of this one would refuse
        before = str(json.loads((old / ".harness" / "registry.json").read_text(encoding="utf-8-sig"))["version"])
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ReinstallError(say("reinstall.from.not_harness", path=f"{old} ({error})")) from None
    if numbers(before) > numbers(harness_version(root)):
        raise ReinstallError(say("reinstall.from.newer", old=before, new=harness_version(root)))
    return old


def git_changes(path: Path) -> Optional[List[str]]:
    """The files git says were changed or added in a copy; None when git cannot say (not a repository, no git)."""
    if not (path / ".git").exists():
        return None
    try:
        done = subprocess.run(["git", "-C", str(path), "status", "--porcelain", "-z", "--untracked-files=all"], capture_output=True, text=True, encoding="utf-8", timeout=GIT_SECONDS, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    return [entry[3:] for entry in done.stdout.split("\0") if len(entry) > 3]


def is_placeholder(folder: Path) -> bool:
    return not (folder / ".git").exists() and all(item.name in PLACEHOLDER for item in folder.iterdir())


def files_under(folder: Path) -> List[Path]:
    """Every file under `folder` but `.gitkeep`, sorted; a link to a folder is not followed. The listing of a folder says what is a file and what is a folder,
    so no file is looked at one by one: on a work computer that checks each file access, an old copy of many files took minutes (1.6.109)."""
    found: List[Path] = []
    stack = [long_path(folder)]  # a deep folder on Windows is listed past 260 characters too
    while stack:
        try:
            entries = list(os.scandir(stack.pop()))
        except OSError:
            continue
        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                stack.append(entry.path)
            elif entry.is_file() and entry.name != ".gitkeep":
                found.append(Path(short_path(entry.path)))
    return sorted(found)


class Plan:
    def __init__(self) -> None:
        self.steps: List[Dict[str, Any]] = []  # what to copy: {group, name, kind, src, dst, count}
        self.skipped: List[Dict[str, str]] = []

    def copy(self, group: str, name: str, kind: str, src: Path, dst: Path, count: int = 1) -> None:
        self.steps.append({"group": group, "name": name, "kind": kind, "src": src, "dst": dst, "count": count})

    def skip(self, what: str, why: str) -> None:
        self.skipped.append({"what": what, "why": why})

    def folders(self, group: str, src: Path, dst: Path) -> None:
        """Each folder in `src` (a task, a report, a goal) goes whole to `dst`, unless it is there."""
        if not src.is_dir():
            return
        for item in sorted(src.iterdir()):
            if not item.is_dir() or item.name.startswith("."):
                continue
            if (dst / item.name).exists():
                self.skip(f"{group}/{item.name}", say("reinstall.why.exists"))
            else:
                self.copy(group, item.name, "dir", item, dst / item.name)

    def runtime(self, old: Path, root: Path) -> None:
        """The files of each runtime folder that this copy does not have yet. A session id is unique, so a file seldom collides."""
        self.files_of("runtime", runtime_dir(old), runtime_dir(root), RUNTIME_LEFT_OUT)

    def super_home(self, old: Path, root: Path) -> None:
        """The home of the super agent (rules, memory, skills, loops, journal, settings): every file this copy does not have yet. What exists here is kept and listed. `.gitkeep` is not carried."""
        self.files_of("super", old / SUPER_DIR, root / SUPER_DIR, {".gitkeep"})

    def files_of(self, group: str, source: Path, target: Path, left_out: set) -> None:
        if not source.is_dir():
            return
        for item in sorted(source.iterdir()):
            if item.name in left_out:
                continue
            files = files_under(item) if item.is_dir() else [item]
            base = item if item.is_dir() else source
            here = target / item.name
            have = {path.relative_to(target).as_posix().casefold() for path in files_under(here)} if here.is_dir() else ({item.name.casefold()} if here.exists() else set())  # one listing, not a look per file; casefold: never over a file that differs only in case
            new = [path for path in files if path.relative_to(source).as_posix().casefold() not in have]
            if new:
                self.copy(group, item.name, "files", base, target / item.name if item.is_dir() else target, len(new))
                self.steps[-1]["files"] = new
                self.steps[-1]["root"] = (source, target)
            if len(files) > len(new):
                self.skip(f"{group}/{item.name}", say("reinstall.why.files_exist", count=len(files) - len(new)))

    def policies(self, old: Path, root: Path) -> None:
        source = old / POLICIES_DIR
        if not source.is_dir():
            return
        for item in sorted(source.glob(f"*{config.OVERRIDE_SUFFIX}")):
            if (root / POLICIES_DIR / item.name).exists():
                self.skip(f"policies/{item.name}", say("reinstall.why.exists"))
            else:
                self.copy("policies", item.name, "file", item, root / POLICIES_DIR / item.name)

    def identities(self, old: Path, root: Path) -> None:
        """The person's identities for the servers (`.harness/.env`, 1.7.10): carried as they are, unless this copy has its own."""
        source, target = old / ".harness" / ".env", root / ".harness" / ".env"
        if not source.is_file():
            return
        if target.exists():
            self.skip(".harness/.env", say("reinstall.why.exists"))
        else:
            self.copy("identities", ".env", "file", source, target)
        certs, here = old / ".harness" / "certs", root / ".harness" / "certs"  # the CA bundle Settings made (1.7.11): `.env` names it inside the copy
        if certs.is_dir() and not here.exists():
            self.copy("identities", "certs", "dir", certs, here)

    def knowledge_base(self, old: Path, root: Path) -> None:
        source, target = old / KB_DIR, root / KB_DIR
        if not source.is_dir() or is_placeholder(source):
            return  # nothing of the team's in the old one
        if target.is_dir() and not is_placeholder(target):
            self.skip(KB_DIR, say("reinstall.why.kb_has_content"))
        else:
            self.copy("knowledge-base", KB_DIR, "dir", source, target)  # copied whole; counting its files (its .git too) only cost time

    def company(self, old: Path, root: Path, before: Optional[List[str]], now: Optional[List[str]]) -> None:
        """Shipped files the company changed: carried only when git in the old copy says it changed them. Then the skills of the old `.github/skills/` (`skills`)."""
        for relative in COMPANY_FILES:
            source, target = old / relative, root / relative
            if not source.is_file() or (target.is_file() and source.read_bytes() == target.read_bytes()):
                continue
            if before is None:
                self.skip(relative, say("reinstall.why.not_git"))
            elif relative not in before:
                continue  # the old one is the shipped one: this copy has the newer shipped file
            elif now is None or relative in now:
                self.skip(relative, say("reinstall.why.both_changed"))
            else:
                self.copy("company", relative, "file", source, target)
        self.skills(old, root)

    def skills(self, old: Path, root: Path) -> None:
        """Every skill folder of the old `.github/skills/` is carried, but the harness's own (`harness-*`, `generic-*`) and the copies the harness made of a company or pack skill that nobody changed
        (`company.prove_copy` in the old copy: `same`): those are read where they are kept. A copy that was changed, one with no source to prove it by, a link, a `domain-*` skill and a person's own skill
        all come over: nothing a person owns is left behind. What is not carried and is not shipped here again is named in `skipped`. What this copy has already is kept."""
        folder = old / SKILLS_DIR
        if not folder.is_dir():
            return
        made: List[str] = []
        gone: List[str] = []
        for item in sorted(folder.iterdir()):
            name = item.name
            if name.startswith(".") or not item.is_dir():
                continue
            own = name.split("-")[0] in HARNESS_WORDS
            if (root / SKILLS_DIR / name).exists():
                if not own:
                    self.skip(f"{SKILLS_DIR}/{name}", say("reinstall.why.exists"))
                continue
            if own:
                gone.append(name)
                continue
            try:
                state = company_content.prove_copy(old, name)[0]
            except Exception:  # noqa: BLE001 - a source that cannot be read proves nothing: the skill is carried
                state = "unproven"
            if state == "same":
                made.append(name)
            else:
                self.copy("company", f"{SKILLS_DIR}/{name}", "dir", item, root / SKILLS_DIR / name)
        for names, why in ((made, "reinstall.why.copy_made"), (gone, "reinstall.why.shipped_gone")):
            if names:
                more = f" (+{len(names) - LEFT_ALONE_SHOWN})" if len(names) > LEFT_ALONE_SHOWN else ""
                self.skip(f"{SKILLS_DIR}/" + ", ".join(names[:LEFT_ALONE_SHOWN]) + more, say(why))


def old_prefix(old: Path) -> str:
    """The company's skill prefix as the old copy has it, read from its override file (an old copy may lack the default policy that names it)."""
    try:
        return skillcheck.usable(config.read_json(config.override_path(old, "user")).get("skill_prefix", ""))
    except (OSError, ValueError, AttributeError):
        return ""


def left_alone(before: Optional[List[str]], plan: Plan) -> List[str]:
    """Files changed in the old copy that nothing here carries: the person decides."""
    if not before:
        return []
    carried = [step["name"] for step in plan.steps if step["group"] == "company"]
    own = (".workspace/", ".harness/runtime/", ".harness/toolpacks/", f"{KB_DIR}/", f"{KB_DIR}")  # toolpacks/ is shipped (1.7.30), not this machine's state
    return [path for path in before if not path.startswith(own) and not any(path == name or path.startswith(name + "/") for name in carried)]


def make_plan(root: Path, old: Path) -> tuple:
    before, now = git_changes(old), git_changes(root)
    plan = Plan()
    plan.folders("tasks", old / tasks.TASKS_DIR, root / tasks.TASKS_DIR)
    plan.folders("reports", old / REPORTS_DIR, root / REPORTS_DIR)
    plan.folders("goals", old / GOALS_DIR, root / GOALS_DIR)
    plan.runtime(old, root)
    plan.super_home(old, root)
    plan.policies(old, root)
    plan.identities(old, root)
    plan.knowledge_base(old, root)
    plan.company(old, root, before, now)
    return plan, left_alone(before, plan)


def carry(step: Dict[str, Any]) -> None:
    kind, source, target = step["kind"], step["src"], step["dst"]  # every path through long_path: a file deeper than 260 characters on Windows is copied too
    if kind == "dir":
        shutil.copytree(long_path(source), long_path(target), symlinks=True, dirs_exist_ok=True)
    elif kind == "file":
        Path(long_path(target.parent)).mkdir(parents=True, exist_ok=True)
        shutil.copy2(long_path(source), long_path(target))
    else:
        base, destination = step["root"]
        errors = []
        for path in step["files"]:  # one file that cannot be copied does not stop the others, as with copytree
            made = destination / path.relative_to(base)
            try:
                Path(long_path(made.parent)).mkdir(parents=True, exist_ok=True)
                shutil.copy2(long_path(path), long_path(made))
            except OSError as error:
                errors.append((str(path), str(made), str(error)))
        if errors:
            raise shutil.Error(errors)


def short_why(text: str) -> str:
    """`[Errno 13] Permission denied: '<the whole path>'` as `Permission denied`: the path is shown beside it already."""
    return ERROR_PATHS.sub("", ERROR_CODE.sub("", text)).strip() or text


def failure(step: Dict[str, Any], error: OSError) -> Dict[str, Any]:
    """What could not be copied, short. A folder copy says it for each file (`shutil.Error`), all in one message: that was a wall of text (1.6.109).
    Here: how many files, then the first FAILED_FILES_SHOWN by their path in the item, each with its own reason."""
    what = f"{step['group']}/{step['name']}"
    rows = error.args[0] if isinstance(error, shutil.Error) and error.args and isinstance(error.args[0], list) else None
    if rows is None:
        return {"what": what, "why": str(error)}
    files = []
    for row in rows[:FAILED_FILES_SHOWN]:
        source, _target, why = (list(row) + ["", "", ""])[:3] if isinstance(row, (list, tuple)) else (str(row), "", "")
        try:
            shown = Path(short_path(str(source))).relative_to(step["src"]).as_posix()
        except ValueError:
            shown = short_path(str(source))
        files.append({"path": shown, "why": short_why(str(why))})
    return {"what": what, "why": say("reinstall.why.some_files", count=len(rows)), "files": files, "more": max(0, len(rows) - FAILED_FILES_SHOWN)}


def listed(plan: Plan) -> Dict[str, List[str]]:
    shown: Dict[str, List[str]] = {}
    for step in plan.steps:
        shown.setdefault(step["group"], []).append(step["name"] if step["group"] not in ("runtime", "super") else say("reinstall.runtime.files", folder=step["name"], count=step["count"]))
    return shown


def run(root: Path, raw: str, apply: bool = False, interactive: Optional[bool] = None, check: Optional[Callable[[List[str]], Dict[str, Any]]] = None) -> Dict[str, Any]:
    """`check(task names)` runs after the copy (doctor and the task list); its result goes in the answer as `checked`."""
    if apply:
        try:
            approval.require_person("reinstall --apply", interactive, typed=False)
        except approval.Refused as error:
            raise ReinstallError(str(error)) from error
    old = source_of(root, raw)
    plan, others = make_plan(root, old)
    result: Dict[str, Any] = {"from": str(old), "to": str(root)}
    if not plan.steps and not plan.skipped:
        raise ReinstallError(say("reinstall.nothing", path=str(old)))
    if not apply:
        result.update(would_copy=listed(plan), skipped=plan.skipped, changed_in_old_not_copied=others[:LEFT_ALONE_SHOWN])
        result.update(next=say("reinstall.next.dry"), _next_person=say("reinstall.person.dry"))
        return result
    failed: List[Dict[str, str]] = []
    done = Plan()
    for step in plan.steps:
        try:
            carry(step)
            done.steps.append(step)
        except OSError as error:
            failed.append(failure(step, error))
    result.update(copied=listed(done), skipped=plan.skipped, failed=failed, changed_in_old_not_copied=others[:LEFT_ALONE_SHOWN])
    if len(others) > LEFT_ALONE_SHOWN:
        result["changed_in_old_more"] = len(others) - LEFT_ALONE_SHOWN
    synced = company_content.sync_after(root)
    if synced is not None:
        result["company_sync"] = synced
    names = [step["name"] for step in done.steps if step["group"] == "tasks"]
    if check is not None:
        result["checked"] = check(names)
    result["next"] = say("reinstall.next.failed" if failed else "reinstall.next.done")
    return result


def check_tasks(root: Path, names: List[str]) -> Dict[str, Any]:
    """Every task that came over has a state file that reads."""
    broken = [name for name in names if tasks.read(root, f"{tasks.TASKS_DIR}/{name}") is None]
    return {"tasks_copied": len(names), "tasks_unreadable": broken}
