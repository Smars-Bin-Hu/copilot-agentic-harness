"""A task's life, apart from a session (M11-1, M11-2): make it, pick it up, give it more files, list them all.

  task new       a new folder under `.workspace/sandbox/tasks/` with the files of its tier; the session picks it up.
                 From the middle tier on there is a REQ.md: the agent writes the requirement there as it understands it
                 and keeps it up to date; the person's own documents go into REQ/, which the agent only reads
  task open      the session picks up a task that exists; a closed one is opened again
  task upgrade   a higher tier: the files that are missing are added, the ones that exist are left alone
  task list      every task with its kind, tier, state, what it waits for and since when; read from `.task/task.json`, not from Markdown

A task is open or closed in its state, wherever its folder is: closing moves nothing. A session holds one task at a
time and may change it; the task it leaves stays open.
What a task writes back and the two approvals are in `task.py`.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core import config, copilot_events, domainskills, filecache, messages, meter, outbox, skillcheck, tasks
from core.lazywork import LazyModule
from core.logs import reading_path, session_log_path
from core.paths import cli_command, repo_root, utc_now
from core.state import SUBAGENT_ACTIVE_TTL_SECONDS, admin_on, atomic_write, session, state_lock, state_path

from . import autorun, commitmsg, reviewcheck, superfiles, task as task_ops, taskstages
from .common import CommandError, StateRefused

unattended = LazyModule("core.unattended")  # loaded when a task is made, not with the command line (test_cli_imports)

# 1.9.2 (U3): the name of a new task is the folder name and the name in every command, so it is plain: lowercase a-z, 0-9 and single `-`, starting with a letter, 3 to 48 characters, and not a name Windows keeps
# for a device. Old tasks keep their names (the rule is for new names only). The board's form fixes what can be fixed while typing (`fixed_name` is its twin); `clean_name` only checks.
NAME_MIN = 3
NAME_LIMIT = 48
NAME_FORM = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")
RESERVED_NAMES = frozenset(["con", "prn", "aux", "nul"] + [f"com{n}" for n in range(1, 10)] + [f"lpt{n}" for n in range(1, 10)])
ON_WINDOWS = os.name == "nt"
TEMPLATES = Path(".harness") / "contracts" / "templates" / "task"
# What each tier adds to the one below it. A name that ends in `/` is a folder.
TIER_FILES = {
    "light": (tasks.TASK_FILE,),
    "medium": (tasks.REQ_FILE, "REQ/", "REF/", tasks.LOG_FILE),
    "full": (tasks.TODO_FILE, tasks.DEV_NAME + "/", "TEST/", "TEST.md"),
}
FALLBACK = "# {name}\n"


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, command=cli_command(), **values)


def label(group: str, value: str) -> str:
    return messages.text(f"task.{group}.{value or 'none'}")


def fixed_name(raw: str) -> str:
    """What can be fixed of a typed name, the way the form fixes it while typing: lowercase, a space, `_` or `.` becomes `-`, a run of `-` becomes one, none at either end. What cannot be fixed (another
    script, a character that is no letter or digit) is left in: `clean_name` then refuses it."""
    return re.sub("-+", "-", re.sub(r"[\s_.]+", "-", str(raw or "").strip().lower())).strip("-")


def clean_name(raw: str) -> str:
    """The name of a new task as it is, when it follows the rule above; else a CommandError that says which part and gives the name that would do (`fixed_name`)."""
    name = str(raw or "").strip()
    if not name:
        raise CommandError(say("task.name.empty"))
    if not NAME_FORM.fullmatch(name):
        fixed = fixed_name(name)
        example = fixed if NAME_FORM.fullmatch(fixed) and len(fixed) >= NAME_MIN else safe_example(name)
        raise CommandError(say("task.name.form", name=name, example=example))
    if len(name) < NAME_MIN or len(name) > NAME_LIMIT:
        raise CommandError(say("task.name.length", name=name, low=NAME_MIN, limit=NAME_LIMIT))
    if name in RESERVED_NAMES:
        raise CommandError(say("task.name.reserved", name=name, example=name + "-task"))  # the name is the folder name: Windows keeps these for devices
    return name


def safe_example(name: str) -> str:
    """A name to suggest for one that cannot be fixed (its letters are in another script, or none is left): the letters and digits it has, else a plain word."""
    text = fixed_name(re.sub("[^a-z0-9]+", "-", str(name or "").lower()))
    return text if NAME_FORM.fullmatch(text) and len(text) >= NAME_MIN else "my-task"


def files_of(tier: str) -> List[str]:
    """Every file and folder a task of this tier has, lower tiers first."""
    names: List[str] = []
    for step in tasks.TIERS[: tasks.TIERS.index(tier) + 1]:
        names.extend(TIER_FILES[step])
    return names


def template(root: Path, name: str) -> str:
    """The shipped template in the language of this run, or one line when it is missing: a task must not fail to start over a template.

    Templates are in one folder per language. A template right in `templates/task/` (a team's own, in one language) is
    used when the language folder has none; the default language is the last resort.
    """
    for folder in (messages.language(), "", messages.DEFAULT_LANGUAGE):
        for base in (root, repo_root()):
            try:
                return (base / TEMPLATES / folder / name).read_text(encoding="utf-8")
            except OSError:
                continue
    return FALLBACK


def fill(text: str, values: Dict[str, str]) -> str:
    """Only the known `{names}` are replaced: a template is Markdown and may hold other braces."""
    for key, value in values.items():
        text = text.replace("{" + key + "}", value)
    return text


def add_files(root: Path, task: str, tier: str, kind: str) -> List[str]:
    """Make what the tier needs and the folder lacks. Returns what was made. Nothing that exists is touched."""
    folder = tasks.task_dir(root, task)
    values = {"name": task_ops.name_of(task), "kind": label("kind", kind), "tier": label("tier", tier), "created": utc_now()[:10]}
    made = []
    for name in files_of(tier):
        path = folder / name.rstrip("/")
        if path.exists() or (name == tasks.REQ_FILE and kind in tasks.NO_REQ_KINDS) or (name == "TEST.md" and kind not in ("dev", "fix")):  # a fix and a test have no REQ.md (2026-12-14, 2026-12-21); only dev and fix tasks have a Test page
            continue
        if name.endswith("/"):
            path.mkdir(parents=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(fill(template(root, name), values), encoding="utf-8")
        made.append(name)
    return made


def check_session(root: Path, session_id: str, surface: str) -> None:
    """The refusals that need no task: said before a folder is made, so a refused `task new` leaves nothing behind."""
    if not state_path(root, surface, session_id).exists():
        raise CommandError(say("task.session.missing", session_id=session_id))
    with session(root, surface, session_id) as state:
        if state.get("parent_session_id"):
            raise CommandError(say("task.session.subagent"))
        if admin_on(state):
            raise CommandError(say("task.session.admin"))


def next_text(root: Path, task: str, data: Dict[str, Any], left: str, name_domains: bool = True) -> str:
    tier = data.get("tier") or "medium"
    text = say("task.next.fix" if data.get("kind") == "fix" else "task.next.test", task=task) if data.get("kind") in tasks.NO_REQ_KINDS else say(f"task.next.{tier}", task=task)  # a fix and a test have their own words (no REQ.md)
    if data.get("kind") == "qa" and tier == "light":  # a Q&A ends when it is answered: no task left waiting on the board
        text += say("task.next.qa", name=task_ops.name_of(task))
    if tier == "full" or tasks.plan_digest(root, task):
        text += task_ops.next_step(root, task, data)
    elif data.get("kind") != "qa":
        text += task_ops.finish_text(task, data) + " "  # an RCA, a design, an analysis: no plan, so no next step names how it ends (1.7.38)
    if left:
        text += say("task.next.switched", other=left, other_name=task_ops.name_of(left))
    text += attached_note(root, task)
    if not data.get("domains"):
        known = domainskills.domains(root) if name_domains else []  # `task new --domain` sets them in the same command: its answer does not ask for them
        if known:  # the knowledge base has domains: the agent names the task's, so their skills reach it
            text += say("domain.next.name", domains=", ".join(known), task=task_ops.name_of(task))
    else:
        from core import kbdomain  # noqa: PLC0415 - only a task with domains loads it

        sentence = kbdomain.pointer(root, data["domains"])
        text += f" {sentence}" if sentence else ""
    return text


def attached_note(root: Path, task: str) -> str:
    """1.9.11: the files the person attached (`REF/attached/`, superfiles.ATTACHED), named for the agent each time it opens the task: a new chat or a chat after a compaction no longer has the
    first message that named them. Empty without files; at most 10 named, then how many more."""
    folder = tasks.task_dir(root, task) / superfiles.ATTACHED
    try:
        names = sorted(item.name for item in folder.iterdir() if item.is_file())
    except OSError:
        return ""
    if not names:
        return ""
    paths = ", ".join(f"{task}/{superfiles.ATTACHED}/{name}" for name in names[:superfiles.MAX_REFS]) + (f" (+{len(names) - superfiles.MAX_REFS})" if len(names) > superfiles.MAX_REFS else "")
    return say("task.next.attached", paths=paths)


def attach(root: Path, task: str, session_id: str, surface: str, kind: str = "", tier: str = "", name_domains: bool = True) -> Dict[str, Any]:
    result = task_ops.attach(root, task, session_id, surface, kind=kind, tier=tier)
    data = task_ops.read(root, task)
    result["next"] = next_text(root, task, data, result.get("left_open", ""), name_domains)
    result["read_first"] = f"{task}/{tasks.TASK_FILE}"
    return result


def new(root: Path, raw_name: str, kind: str, tier: str, session_id: str, surface: str = "vscode", name_domains: bool = True) -> Dict[str, Any]:
    name = clean_name(raw_name)
    tier = board_tier(root, name, kind) or tier or tasks.DEFAULT_TIER[kind]  # the person's Quick switch in New task wins over the agent's --tier
    task = f"{tasks.TASKS_DIR}/{name}"
    if tasks.task_dir(root, task).exists() or any(task_ops.name_of(folder).lower() == name for folder in tasks.folders(root)):  # 1.9.2 (U3): unique without case, whatever the file system says
        raise CommandError(say("task.exists", task=task, name=name))
    check_session(root, session_id, surface)
    run = kept_run(root, name)
    if run is not None and not mark_run(root, name, session_id, run):  # before anything is made: a run nobody watches starts marked, or not at all (the start file stays)
        raise CommandError(say("unattended.nomark"))
    tasks.task_dir(root, task).mkdir(parents=True)
    made = add_files(root, task, tier, kind)
    result = attach(root, task, session_id, surface, kind, tier, name_domains)
    result["made"] = made
    alone = task_ops.alone_text(root, task, session_id)  # nobody at the screen: nothing in the answer asks for a person, or names a command such a run is refused
    if alone:
        result["next"] = alone
    if run:
        note_run(root, task, run)
    chosen = take_start(root, name)  # 1.9.2 (N2): what the person chose in the board's New task form is on the task before the agent's next call
    if chosen:
        chosen.pop("unattended", None)  # the mark is written above; it is no setting of the task
    if chosen:
        result["start_settings"] = apply_start(root, task, chosen)
        if "files" in result["start_settings"]["applied"]:
            result["next"] += attached_note(root, task)  # the files came after `attach` wrote the next step
    return result


# --- what the person chose in the New task form (1.9.2, N2) ----------------------------------------------------------------------------------------
# The agent makes the task itself (`task new`, in its first turn), so the board cannot set anything on it before. The board writes the choices into a file of the runtime folder (a place only the board
# writes: the gate refuses an agent's writes under `.harness`) named by the task; `task new` reads and removes it in the same call that makes the task, so the choices hold before the agent's next tool call.
# The link thread applies a file that is still there when it binds the chat (`take_start` again): a task made another way (`task open`) gets them at the latest then. A file nobody took goes after START_KEEP.
START_DIR = "newtask"
START_KEEP = 3600.0  # seconds: as long as the board waits for the task to appear (`chatnew.KEEP_PENDING`)


def start_file(root: Path, name: str) -> Path:
    from core.paths import runtime_dir

    return runtime_dir(root) / START_DIR / (str(name).lower() + ".json")


def stash_start(root: Path, name: str, chosen: Optional[Dict[str, Any]]) -> None:
    """Keep what the person chose for the task `name` until the task exists. `chosen` empty or None: nothing is kept, and a file of an earlier try with this name is removed. Old files are cleaned here."""
    folder = start_file(root, name).parent
    now = time.time()
    try:
        for old in folder.glob("*.json"):
            if now - old.stat().st_mtime > START_KEEP and _run_of(old) is None:
                old.unlink()
    except OSError:
        pass
    path = start_file(root, name)
    if not chosen:
        try:
            path.unlink()
        except OSError:
            pass
        return
    folder.mkdir(parents=True, exist_ok=True)
    atomic_write(path, {"name": str(name), "at": utc_now(), "settings": chosen})


def take_start(root: Path, name: str) -> Optional[Dict[str, Any]]:
    """The choices kept for `name`, once (the file is removed), or None: none kept, too old, or not readable (a file that cannot be read is dropped: nothing is opened by a guess)."""
    path = start_file(root, name)
    try:
        if time.time() - path.stat().st_mtime > START_KEEP and _run_of(path) is None:
            path.unlink()
            return None
        found = json.loads(path.read_text(encoding="utf-8"))
        path.unlink()
    except (OSError, ValueError):
        try:
            path.unlink()
        except OSError:
            pass
        return None
    chosen = found.get("settings") if isinstance(found, dict) else None
    return chosen if isinstance(chosen, dict) and chosen else None


def _run_of(path: Path) -> Optional[Dict[str, Any]]:
    """The `unattended` setting of a start file (`{event, deadline, limit}`), None when there is no file or it is an ordinary one. A file that cannot be read, or a value that is no run, is `{}`:
    nobody can tell that it is an ordinary one, so `mark_run` fails on it."""
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))["settings"]
        if not isinstance(settings, dict):
            return {}
        if "unattended" not in settings:
            return None
    except (FileNotFoundError, NotADirectoryError):
        return None
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    run = settings["unattended"]
    return run if isinstance(run, dict) else {}


def kept_run(root: Path, name: str) -> Optional[Dict[str, Any]]:
    """The unattended run the board keeps for the task `name`, read without taking the file."""
    return _run_of(start_file(root, name))


def mark_run(root: Path, name: str, session_id: str, run: Dict[str, Any]) -> bool:
    """The mark of the unattended run on the session that works on `name`. False: not written."""
    if not run:
        return False
    return unattended.mark(root, session_id, run.get("event"), run.get("deadline"), run.get("limit"), task=name)


def note_run(root: Path, task: str, run: Dict[str, Any]) -> None:
    """`unattended: {event}` on the task, for the pages only: the gate reads the mark of the session, never this."""
    with task_ops.locked(root, task) as data:
        data["unattended"] = {"event": str(run.get("event") or "")}


def board_tier(root: Path, name: str, kind: str) -> str:
    """The tier the person chose in New task for `name` ("light"), read without taking the file (`take_start` takes it once the task is made), or "": none chosen, too old, not readable,
    or a kind Quick is not for (`tasks.QUICK_KINDS`; `chatnew` refuses that pair, and a kind the agent gave differently is not made light by a guess)."""
    path = start_file(root, name)
    try:
        if time.time() - path.stat().st_mtime > START_KEEP:
            return ""
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    chosen = found.get("settings") if isinstance(found, dict) else None
    wanted = chosen.get("tier") if isinstance(chosen, dict) else None
    return "light" if wanted == "light" and kind in tasks.QUICK_KINDS else ""


def apply_start(root: Path, task: str, chosen: Dict[str, Any]) -> Dict[str, Any]:
    """Put the choices of the New task form on the task: connections opened for writes (`allow_conn`, each one checked as `set_allow_set` checks it), the independent checks, the workers, the credits limit,
    and autorun armed for the plan's approval. Each part is its own step: one that cannot be applied (a connection the company closed since, a value out of range) is left out and named in `failed`, and the
    rest is kept. Returns `{applied: [..], failed: [{what, why}]}`. The choices were checked by `chatnew` when the board took them; they are checked again here."""
    from core import config as cfg, systems as outside

    from . import subagents, taskreview

    applied: List[str] = []
    failed: List[Dict[str, str]] = []

    def step(what: str, run: Any) -> None:
        try:
            run()
            applied.append(what)
        except CommandError as error:
            failed.append({"what": what, "why": str(error)})

    writes = [" ".join(str(name or "").split()).lower() for name in chosen.get("writes") or [] if str(name or "").strip()]
    if writes:
        step("writes", lambda: set_allow_set(root, task, writes, interactive=True))
    if isinstance(chosen.get("review"), int) and chosen["review"] > 0:
        step("review", lambda: taskreview.set_by_person(root, task, chosen["review"], interactive=True))
    workers = chosen.get("workers") if isinstance(chosen.get("workers"), int) and chosen.get("workers", 1) > 1 else None
    limit = chosen["credits"] if isinstance(chosen.get("credits"), int) and not isinstance(chosen.get("credits"), bool) else subagents.KEEP
    if workers is not None or limit is not subagents.KEEP:
        step("subagents", lambda: subagents.set_by_person(root, task, None, workers, limit, by="board", interactive=True))
    title = str(chosen.get("title") or "").strip()[:80]
    if title:  # the display name typed in New task (the folder name stays the task name)
        def name_it() -> None:
            with task_ops.locked(root, task) as data:
                data["title"] = title
                task_ops.note(data, "title", title)
        step("title", name_it)
    if chosen.get("files"):  # 1.9.11: the files of New task (and the super agent's, through it) move from the board's stash into REF/attached/
        def move() -> None:
            try:
                superfiles.take(root, task, task_ops.name_of(task))
            except OSError as error:
                raise CommandError(type(error).__name__) from None
        step("files", move)
    if chosen.get("autorun"):
        def arm() -> None:
            with task_ops.locked(root, task) as data:
                task_ops.require_open(data)
                data[AUTORUN_PLAN_KEY] = {"at": utc_now()}
                task_ops.note(data, "autorun-plan", "on")
        step("autorun", arm)
    if failed or applied:
        try:
            with task_ops.locked(root, task) as data:
                task_ops.note(data, "start-settings", ", ".join(applied) or "-")
        except CommandError:
            pass
    return {"applied": applied, "failed": failed}


def open_task(root: Path, raw_name: str, session_id: str, surface: str = "vscode") -> Dict[str, Any]:
    """Pick up a task that exists: started before or only a folder the person made. A closed one is opened again."""
    text = raw_name.strip()
    name = task_ops.name_of(text) if text else ""
    task = (tasks.find(root, text) if "/" not in text.replace("\\", "/").strip("/") else "") or ""
    if text and not task and "/" in text.replace("\\", "/").strip("/"):
        task = task_ops.resolve(root, text)
    if not task:
        raise CommandError(say("task.missing", name=name or say("task.name.placeholder")))
    check_session(root, session_id, surface)
    before = tasks.read(root, task)
    result = attach(root, task, session_id, surface)
    result["reopened"] = bool(before and before.get("status") == "closed")
    kind = (before or {}).get("kind")
    if result["reopened"] and kind and kind not in taskstages.WRITES_BACK:  # no write-back, so no new round: a changed requirement is a new task (fork)
        result["next"] += say("task.next.reopened", name=task_ops.name_of(task))
    return result


def upgrade(root: Path, raw_task: str, tier: str = "", kind: str = "") -> Dict[str, Any]:
    """A higher tier, or a Q&A task that turned into other work: a new kind, at that kind's tier when the task is lower. No other kind changes: it would leave the stages and the checks it has."""
    task = task_ops.resolve(root, raw_task)
    with task_ops.locked(root, task) as data:
        if data["status"] != "open":
            raise CommandError(say("task.closed", task=task, name=task_ops.name_of(task)))
        current, was = data.get("tier", ""), data.get("kind", "")
        if kind:
            if was not in ("", "qa"):
                raise CommandError(say("task.upgrade.kind", kind=label("kind", was)))
            wanted = tasks.DEFAULT_TIER[kind]
            tier = current if current and tasks.TIERS.index(current) >= tasks.TIERS.index(wanted) else wanted
        elif current == tier:
            raise CommandError(say("task.upgrade.same", current=label("tier", current)))
        elif current and tasks.TIERS.index(tier) < tasks.TIERS.index(current):
            raise CommandError(say("task.upgrade.down", current=label("tier", current), wanted=label("tier", tier)))
        made = add_files(root, task, tier, kind or was)
        from core import kindskills, skillcatalog  # noqa: PLC0415 - only a task that tells skills loads the catalog (`task list` does not)
        facts_before = skillcatalog.facts(root, data)
        data["tier"], data["kind"] = tier, kind or was
        if kind:
            task_ops.note(data, "kind", f"{was or '-'} -> {kind}")
        if tier != current:
            task_ops.note(data, "upgrade", f"{current or '-'} -> {tier}")
    done = say("task.upgrade.kind.done", task=task, kind=label("kind", kind), tier=label("tier", tier)) if kind else say("task.upgrade.done", task=task, tier=label("tier", tier))
    if not kind and was == "qa":  # more files do not make it another kind of work: the page goes on saying Q&A
        done += say("task.upgrade.kind.hint")
    result = {"task": task, "kind": data["kind"], "tier": tier, "from": current, "made": made, "next": done + next_text(root, task, data, "")}
    news = skill_news(root, facts_before, data) if kind else ""  # the skills of the new kind, in the answer of the command that set it
    if news:
        result["skills"] = news
    return result


def set_domains(root: Path, raw_task: str, names: List[str]) -> Dict[str, Any]:
    """The business domains the task is about. From then on the agent is told the skills of these domains."""
    task = task_ops.resolve(root, raw_task)
    wanted = known_domains(root, names, new_ok=(tasks.read(root, task) or {}).get("kind") == "kb")
    with task_ops.locked(root, task) as data:
        if data["status"] != "open":
            raise CommandError(say("task.closed", task=task, name=task_ops.name_of(task)))
        from core import kindskills, skillcatalog  # noqa: PLC0415 - only a task that tells skills loads the catalog (`task list` does not)
        facts_before = skillcatalog.facts(root, data)
        data["domains"] = wanted
        task_ops.note(data, "domain", ", ".join(wanted) or "-")
    found = domainskills.skills(root, wanted)
    from core import kbdomain  # noqa: PLC0415 - only the command that sets domains loads it

    result = {"task": task, "domains": wanted, "skills": found, "next": say("domain.next" if found else "domain.next.none"), "overview": kbdomain.overview(root, wanted)}
    news, described = skill_news_of(root, facts_before, data)  # what fits now and did not before: in the answer of the command that set the domain
    if news:
        result["skills_new"] = news
        result["skills"] = [item for item in found if item["name"] not in described]  # a skill is told once in the answer: in `skills_new`, or here
    return result


def known_domains(root: Path, names: List[str], new_ok: bool = False) -> List[str]:
    """The names as their folders have them (a name matches in any case), without repeats; an error naming the ones no
    knowledge base has. `new_ok`: a `kb` task may name a domain it is about to learn, which is in the knowledge base
    only after its write-back (a folder name all the same)."""
    known = domainskills.domains(root)
    wanted: List[str] = []
    unknown: List[str] = []
    for name in (name.strip() for name in names if name.strip()):
        found = domainskills.find(known, name) or (name if new_ok and domainskills.NAME.match(name) else None)
        if found is None:
            unknown.append(name)
        elif found.lower() not in {item.lower() for item in wanted}:
            wanted.append(found)
    if unknown:
        raise CommandError(say("domain.unknown", names=", ".join(unknown), known=", ".join(known) or "-"))
    return wanted


# --- the skills that fit a task (2.0): which are named to the agent, and when ---------------------------------------------------------------------------------

NAMES_MAX = 12  # names in the line every prompt carries; the rest are counted (`skills.inject.more`)
NEW_MAX = 4000  # characters of the lines that describe skills a chat has not been told of, in one turn; the rest wait for the next turn
WHEN_CAP = 500  # characters of one description in those lines
PATH_CAP = 200
NAME_CAP = 80
REPO_NAMES_MAX = 8  # names of one repository's skills (not taken in), and the repositories that are named
REPOS_MAX = 5
TOLD_MAX = 400  # names a chat remembers it has described
WHY = {"kinds": "skills.why.kinds", "domains": "skills.why.domains", "repos": "skills.why.repos", "systems": "skills.why.systems"}  # written out: the checks that look for unused texts read the names
CONTROL = "".join(chr(code) for code in list(range(0, 32)) + [127])


def clean(text: Any, cap: int) -> str:
    """Words a skill from outside wrote, made safe to put in a prompt: no control, line-break or invisible format characters (a bidi switch, a zero-width mark), one space between words, cut at `cap`."""
    import unicodedata

    kept = "".join(" " if char in CONTROL or char in "\u2028\u2029\x85" else char for char in str(text or "")[:4000] if unicodedata.category(char) not in ("Cf", "Cs", "Co"))
    words = " ".join(kept.split())
    return words if len(words) <= cap else words[:max(cap - 4, 0)].rstrip() + " ..."


def skill_name(item: Dict[str, Any]) -> str:
    """The name of a skill as it may be said to the agent: a legal skill name (`skillcheck.legal_name`, at most 64 characters) of a skill that can be read, else empty (the skill is then not named)."""
    name = str(item.get("name") or "")
    return name if skillcheck.legal_name(name) and item.get("readable", True) else ""


def _inside(root: Path, item: Dict[str, Any]) -> bool:
    """True when the skill's folder is inside the harness root (both sides resolved). A folder that cannot be judged is not inside: the agent's own file read of a skill kept elsewhere is often refused by the host."""
    try:
        Path(item["folder"]).resolve().relative_to(Path(root).resolve())
        return True
    except Exception:  # noqa: BLE001 - cannot judge: the command, which works everywhere
        return False


def skill_line(item: Dict[str, Any], root: Optional[Path] = None) -> str:
    """The line that describes a skill a chat has not been told of: its name, the path of its page and what it is for. The path is said only for a skill inside the harness root (`root`; none given: not inside) and
    when it is clean and at most PATH_CAP long (never cut: the agent would be given one that does not exist). Any other skill: the line says `skill show <name>` gives the page, which works wherever the file is kept."""
    from core import kindskills  # noqa: PLC0415 - only a task that tells skills loads it (`task list` does not)

    when = clean(kindskills.when(item["description"]), WHEN_CAP)
    path = str(item["path"])
    clear = root is not None and clean(path, len(path) + 4) == path and len(path) <= PATH_CAP and _inside(root, item)
    line = say("skills.inject.line", name=item["name"], path=path, when=when) if clear else say("skills.inject.line.show", name=item["name"], when=when)
    return line + (say("skills.inject.user") if item["start"] == "user-only" else "")


RANK = {"systems": 0, "repos": 0, "domains": 1, "kinds": 2}  # among skills with as many attributes: a system or a repository names the task closer than a domain, and that closer than a kind


def ordered(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Before any cap: the skills that fit by an attribute first (more attributes first; among equals a system or repository before a domain before a kind), the skills with no attribute last. Stable otherwise."""
    def key(item: Dict[str, Any]) -> Tuple[int, int]:
        have = [name for name in RANK if (item.get("attrs") or {}).get(name)]
        return (-len(have), min((RANK[name] for name in have), default=0))

    return sorted(items, key=key)


def _why(item: Dict[str, Any], found: Dict[str, List[str]]) -> List[str]:
    """The facts of the task that made a skill fit, as words (`kind dev`, `domain orders`); a skill with no attribute fits every task."""
    out: List[str] = []
    from core import kindskills, skillcatalog  # noqa: PLC0415 - only a task that tells skills loads the catalog (`task list` does not)
    for key in skillcatalog.KEYS:
        have = [str(word).lower() for word in found.get(key) or []]
        for word in item["attrs"].get(key) or []:
            if word in have:
                out.append(say(WHY[key], value=clean(word, NAME_CAP)))
    return out or [say("skills.why.general")]


def skill_hint(root: Path, data: Dict[str, Any], ctx: Any = None, reasons: bool = False, remember: bool = True) -> str:
    """What a prompt of a task is told of the skills that fit it (INTERFACE §5 of the 2.0 goal). `ctx`: the hook's context, or a session state; the chat's gate state tells which systems it has reached,
    and the task's own part of it, which skills this chat has been told of. Never raises: a prompt does not stop for help.
    Every prompt: one line with the names (at most NAMES_MAX, then a count), one line per repository that has skills the company has not taken in (names only). The turn a skill first fits in this chat:
    also one line for it with its description, cleaned; at most NEW_MAX characters, the skills that do not fit in are told the next turn.
    `reasons` (`task new`, `task open`, a worker's start): every skill fitting with its description, up to the same limit; the names line only for those left out. `remember`: not for a worker, which is a chat of its own."""
    try:
        from core import once  # noqa: PLC0415 - a prompt that tells skills only

        with once.judgment():  # the policies and the knowledge bases are read once for this prompt's skills
            return _skill_hint(root, data, ctx, reasons, remember)
    except Exception:  # noqa: BLE001 - help for the agent: a prompt is never refused for it
        return ""


def chat_state(ctx: Any) -> Dict[str, Any]:
    state = getattr(ctx, "state", ctx)
    return state if isinstance(state, dict) else {}


def _skill_hint(root: Path, data: Dict[str, Any], ctx: Any, reasons: bool, remember: bool) -> str:
    state = chat_state(ctx)
    modules = state.get("modules") if isinstance(state.get("modules"), dict) else {}
    gate = modules.get("gate") if isinstance(modules.get("gate"), dict) else {}
    told = [str(alias) for alias in gate.get("told") or []] if isinstance(gate.get("told"), list) else []
    from core import kindskills, skillcatalog  # noqa: PLC0415 - only a task that tells skills loads the catalog (`task list` does not)
    found = skillcatalog.facts(root, data, told)
    fitting = ordered(skillcatalog.for_task(root, found))
    taken: List[Dict[str, Any]] = []
    seen: set = set()
    for item in fitting:
        name = skill_name(item)
        if item["taken_in"] and name and name not in seen:
            seen.add(name)
            taken.append(item)
    mine = modules.get("task") if isinstance(modules.get("task"), dict) else {}
    memory = mine.get("skills_told") if isinstance(mine.get("skills_told"), dict) else {}
    task = str(data.get("task") or "")
    said_order = [str(name) for name in memory.get("names") or []] if memory.get("task") == task and isinstance(memory.get("names"), list) else []  # the order they were told in: the oldest go first past TOLD_MAX
    said = set(said_order)
    fresh = taken if reasons else [item for item in taken if item["name"] not in said]
    lines: List[str] = []
    shown: List[Dict[str, Any]] = []
    for item in fresh:
        line = skill_line(item, root)
        if sum(len(one) + 1 for one in lines) + len(line) <= NEW_MAX:
            lines.append(line)
            shown.append(item)
    out: List[str] = []
    if shown:
        why = list(dict.fromkeys(word for item in shown for word in _why(item, found)))
        out.append(say("skills.inject.new", why=", ".join(why), lines="\n".join(lines)))
    named = [item for item in taken if not reasons or item not in shown]
    if named:
        rest = len(named) - NAMES_MAX
        more = (" " + say("skills.inject.more", n=rest, task=clean(data.get("name") or task.rsplit("/", 1)[-1], NAME_CAP))) if rest > 0 else ""
        out.insert(0, say("skills.inject", names=", ".join(item["name"] for item in named[:NAMES_MAX]), more=more))
    by_repo: Dict[str, List[str]] = {}
    for item in fitting:
        name = skill_name(item)
        if not item["taken_in"] and name and name not in by_repo.setdefault(item["owner_name"], []):
            by_repo[item["owner_name"]].append(name)
    for repo in sorted(by_repo)[:REPOS_MAX]:
        if by_repo[repo]:
            out.append(say("skills.inject.repo", repo=clean(repo, NAME_CAP), names=", ".join(by_repo[repo][:REPO_NAMES_MAX])))
    if remember and shown and isinstance(state.get("modules"), dict):
        names = said_order + [item["name"] for item in shown if item["name"] not in said]  # never the set's order: it changes with each process's hash seed, so the service and a hook process kept different names
        state["modules"].setdefault("task", {})["skills_told"] = {"task": task, "names": names[-TOLD_MAX:]}
    return "\n".join(out)


def _told_in_holder(root: Path, data: Dict[str, Any], names: List[str]) -> None:
    """The chat that holds the task has been told these skills by a command's answer: its next prompt need not describe them again. Never raises."""
    try:
        surface, session_id = str(data.get("surface") or "vscode"), str(data.get("session_id") or "")
        if not session_id or not state_path(root, surface, session_id).exists():
            return
        with session(root, surface, session_id) as state:
            if tasks.open_of(root, state) is None or str(state.get("active_task")) != str(data.get("task")):
                return
            mine = state.setdefault("modules", {}).setdefault("task", {})
            memory = mine.get("skills_told") if isinstance(mine.get("skills_told"), dict) and mine["skills_told"].get("task") == data.get("task") else {}
            kept = [str(name) for name in memory.get("names") or []] if isinstance(memory.get("names"), list) else []
            mine["skills_told"] = {"task": data.get("task"), "names": (kept + [name for name in names if name not in kept])[-TOLD_MAX:]}
    except Exception:  # noqa: BLE001 - the worst is a description said twice
        pass


def skill_news(root: Path, before: Dict[str, List[str]], data: Dict[str, Any]) -> str:
    """The skills that fit the task now and did not before (`before`: its facts then): a command that changes what the task touches (a kind, a domain) tells the agent in its own answer, as `task new` does.
    Described as in a first turn (`skills.inject.new`), up to the same limit. Empty when nothing new fits. Never raises."""
    return skill_news_of(root, before, data)[0]


def skill_news_of(root: Path, before: Dict[str, List[str]], data: Dict[str, Any]) -> Tuple[str, List[str]]:
    """`skill_news` and the names of the skills it describes (a caller that has a list of its own leaves their words out of it)."""
    try:
        from core import once, skillcatalog  # noqa: PLC0415 - only a task that tells skills loads the catalog (`task list` does not)

        with once.judgment():
            now = skillcatalog.facts(root, data)
            entries = skillcatalog.entries(root, with_unknown=False)
            was = {item["path"] for item in skillcatalog.for_task(root, before, entries)}
            found = [item for item in ordered(skillcatalog.for_task(root, now, entries)) if item["taken_in"] and item["path"] not in was and skill_name(item)]
            lines: List[str] = []
            shown: List[Dict[str, Any]] = []
            for item in found:
                line = skill_line(item, root)
                if sum(len(one) + 1 for one in lines) + len(line) <= NEW_MAX:
                    lines.append(line)
                    shown.append(item)
            if not shown:
                return "", []
            _told_in_holder(root, data, [item["name"] for item in shown])
            return say("skills.inject.new", why=", ".join(dict.fromkeys(word for item in shown for word in _why(item, now))), lines="\n".join(lines)), [item["name"] for item in shown]
    except Exception:  # noqa: BLE001
        return "", []


def last_event(data: Dict[str, Any], *names: str) -> str:
    return next((event.get("at", "") for event in reversed(data.get("events") or []) if event.get("what") in names), "")


HANDOFFS = ("tests", "run")  # work for the person outside the harness; `task handoff` sets the mark, `task handoff clear` takes it away. `run`: a run before the write-back (1.5.31)
WHAT_LENGTH = 200
ENV_LENGTH = 40
GO_MARKS = ("go-req", "go-plan", "go-promote", "go-recover", "go-review")  # an approval was given and the agent has not been told (the next prompt takes the mark away)
TAKEN = "deliver_taken"  # 2026-12-16: the delivery the person's message took away, with the digest of the result at that moment: when the agent stops and the result is the same, it is delivered again
PROMOTED_TAKEN = "deliver_promoted"  # W1-09: a promote's delivery the person's message took away ("Not yet"), kept in task.json until the agent's turn ends (`set_waiting`)


def waiting(root: Path, task: str, data: Dict[str, Any]) -> Dict[str, str]:
    """What the task waits on the person for and since when, told from facts. `why` is empty when it waits for nothing.

    The order is by how much it blocks: a broken promote, the plan (a write-back stands on an approved plan, so a plan that lapsed comes before it), the write-back, checks that ran out, and last the mark the
    Stop hook left (the agent of the task's session stopped: the next move is the person's) or an approval left (`go-*`).
    """
    state = (data.get("promote") or {}).get("state", "none")
    updated = data.get("updated_at", "")
    asking = data.get("waiting")
    if isinstance(asking, dict) and asking.get("why") == "asking" and asking.get("since") and not (cancelled_at(data) > str(asking["since"])):
        return {"why": "asking", "since": str(asking["since"])}  # the agent waits in the tool that asks the person (1.7.20): this comes first; held calls can still be approved meanwhile
    if state == "partial":
        return {"why": "recover", "since": last_event(data, "promote-partial") or updated}
    if data.get("kind") != "test" and tasks.plan_digest(root, task) and not tasks.plan_approved(root, task, data) and task_ops.req_waits(root, task, data):
        try:
            written = datetime.fromtimestamp((tasks.task_dir(root, task) / tasks.REQ_FILE).stat().st_mtime, timezone.utc).isoformat()
        except OSError:
            written = updated
        return {"why": "req", "since": written}  # 1.8.49: a plan waits for the requirement; the person confirms it first, then the plan
    if data.get("kind") != "test" and tasks.plan_digest(root, task) and not tasks.plan_approved(root, task, data):  # a test task writes nothing back: a plan it has is not asked for (B65)
        try:
            changed = datetime.fromtimestamp(tasks.plan_file(root, task).stat().st_mtime, timezone.utc).isoformat()
        except OSError:
            changed = updated
        return {"why": "plan", "since": changed}
    if state == "dry_run" and "approved_plan_sha256" not in (data.get("promote") or {}):
        return {"why": "promote", "since": last_event(data, "promote-dry-run") or updated}
    try:
        from . import taskreview  # it needs this module

        if taskreview.state_of(data)["n"] and taskreview.has_something(root, task, data):
            info = taskreview.summary(root, task, data)
            if not info["waived"] and info["passes"] < info["n"] and not info["pending_round"] and info["checks_used"] >= info["checks_limit"]:
                return {"why": "review", "since": last_event(data, "review") or updated}
    except Exception:  # noqa: BLE001 - a list must not fail over one task's checks
        pass
    mark = data.get("waiting")
    held = held_waits(root, task, data)
    req_waits = not tasks.plan_approved(root, task, data) and task_ops.req_waits(root, task, data)
    if isinstance(mark, dict) and mark.get("why") == "accept" and mark.get("since") and isinstance(data.get("deliver"), dict) and data.get("status") == "open" and not held and not req_waits:
        return {"why": "accept", "since": str(mark["since"])}  # delivered: the person accepts the work. A call held for an answer still comes first, and (1.9.32) so does a requirement a full task stands on that is not confirmed: work is not accepted on it (`accept.deliver` refuses it too)
    if req_waits:
        try:
            written = datetime.fromtimestamp((tasks.task_dir(root, task) / tasks.REQ_FILE).stat().st_mtime, timezone.utc).isoformat()
        except OSError:
            written = last_event(data, "confirm-req") or updated
        return {"why": "req", "since": written}  # written, not confirmed: no plan can be approved on it (1.5.30). It waits since the agent wrote it, not since the task was opened
    if held:
        return {"why": "outbox", "since": str(held[0].get("created_at") or updated), "kind": held_kind(held)}  # a call to an outside system waits in the outbox (1.7.7): the agent stopped on it
    handed = data.get("handoff")
    if isinstance(handed, dict) and handed.get("what") in HANDOFFS and handed.get("since"):
        return {"why": str(handed["what"]), "since": str(handed["since"])}  # the agent handed work to the person that only they can do: it stays until the agent clears it
    if state == "done" and data.get("status") == "open" and commitmsg.to_commit(data):
        return {"why": "commit", "since": last_event(data, "promote") or updated}  # written back, not committed: the person commits, then closes the task (B63)
    ended_at = run_ended_at(root, data)
    if ended_at:
        return {"why": "stopped", "since": ended_at}  # an unattended run that is over with nothing delivered: the person's move
    if isinstance(mark, dict) and mark.get("since"):
        if mark.get("why") in GO_MARKS:
            return {"why": str(mark["why"]), "since": str(mark["since"])}  # approved on a page or in a terminal; the agent is not told yet
        if mark.get("why") == "cancelled":
            return {"why": "cancelled", "since": str(mark["since"]), "kind": cancel_kind(data)}  # kept through a question turn (`handler.keep_cancel`): Copilot's record has a newer prompt then
        if mark.get("why") == "accept":
            return {"why": "accept", "since": str(mark["since"])}  # the agent delivered and stopped: the person accepts the work, or says not yet (1.7.38)
        run = data.get("autorun") if isinstance(data.get("autorun"), dict) else {}
        ended = run.get("stopped") if run.get("state") == "off" else None
        if isinstance(ended, dict) and not ended.get("answered") and not came_back_after(data, ended) and str(ended.get("at", "")) <= str(mark["since"]) and ended.get("why") not in ("person",):  # 1.9.3: only the first turn end after the stop; once the person has written (`answered`), the later turn ends are plain waits from their own time
            return {"why": "autorun", "since": str(ended.get("at") or mark["since"])}  # the run ended and nobody has answered yet
        return {"why": "stopped", "since": str(mark["since"])}
    cancelled = cancelled_at(data)
    if cancelled:
        return {"why": "cancelled", "since": cancelled, "kind": cancel_kind(data)}
    return {"why": "", "since": ""}


def run_ended_at(root: Path, data: Dict[str, Any]) -> str:
    """Since when the unattended run of an open task has been over with nothing delivered. "" for an ordinary task, a run that is on, and a task a person has taken over (the mark of its session is gone)."""
    if not data.get("unattended") or data.get("status") != "open" or data.get("deliver") or not data.get("session_id"):
        return ""
    record = unattended.read(root, str(data["session_id"]))
    if record is None or not unattended.over(record):
        return ""
    stamp = 0 if record.get("broken") else record.get("ended_at") or min(time.time(), record["deadline"])
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat() if stamp else str(data.get("updated_at") or "")


def cancel_kind(data: Dict[str, Any]) -> str:
    """`stopping` while a worker the person stopped has not ended: the page says "Stopping", not yet "Cancelled, waits for you"."""
    return "stopping" if autorun.stopping(data) else ""


def came_back_after(data: Dict[str, Any], ended: Dict[str, Any]) -> bool:
    """A record from before 1.9.3 has no `answered` stamp. A session that picked the task up after the run stopped (`sessions[].at`, written by `task open`) is a fact that the person came back: treat the stop as answered.
    A person who wrote in the same chat leaves no such fact in the record (the prompt hook keeps no time in the task), so that case stays as it was."""
    stopped = str(ended.get("at") or "")
    return bool(stopped) and any(isinstance(item, dict) and str(item.get("at") or "") > stopped for item in data.get("sessions") or [])


def left_by_cancel(held: List[Dict[str, Any]], data: Dict[str, Any], mark: Any) -> List[Dict[str, Any]]:
    """1.9.3 (D12): the person pressed Stop (Copilot's record has the cancel, or the board kept it as the mark `cancelled`): the agent's `harness wait` died with the turn, so a held call whose wait last
    beat (or that was held) before the cancel is no longer waited for. It stays in the outbox for the person to approve or dismiss, but the task says what the page says: cancelled. A call held after the cancel stays."""
    cut = stamp_seconds(cancelled_at(data))
    if isinstance(mark, dict) and mark.get("why") == "cancelled":
        kept = stamp_seconds(mark.get("since"))
        cut = max(cut or 0.0, kept or 0.0) or None
    if cut is None:
        return held
    out = []
    for item in held:
        wait = item.get("wait") if isinstance(item.get("wait"), dict) else {}
        try:
            seen = float(wait.get("beat") or item.get("at") or 0)
        except (TypeError, ValueError):
            seen = 0.0
        if seen > cut:
            out.append(item)
    return out


def held_waits(root: Path, task: str, data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """1.9.32: THE held calls of a task that wait for the person: those the agent waits for (`waited_calls`), less those a Stop of the person cut off (`left_by_cancel`). `waiting` decides by them, and a row's
    `held_calls` counts them (`task_row`), so the list, the task page, Super and `task list` show the same calls."""
    held = waited_calls(root, task)
    return left_by_cancel(held, data, data.get("waiting")) if held else held


def waited_calls(root: Path, task: str) -> List[Dict[str, Any]]:
    """The calls to outside systems of this task that wait for the person and that the agent waits for (1.7.38): a call the agent did not wait for (it went on, or delivered) is no wait of the person's."""
    return outbox.pending_for(root, task)


LIVE_WAITS = ("confirm", "question", "auth")  # what the chat in VS Code waits for right now (1.6, B75): told by the board's link to the host, not by a file; `apply_ask` puts it on a row
WAIT_WHAT = 70  # characters of the command or the question in the state tag


def ask_text(ask: Dict[str, Any]) -> str:
    """The words of the state tag for a waiting item of the chat (`chatask.shown`): the command, the question, or that only VS Code can take it."""
    if ask.get("kind") == "auth":  # B5: a tool waits for a sign-in to its server
        return messages.text("task.waiting.auth", what=" ".join(str(ask.get("server") or ask.get("tool") or "").split())[:WAIT_WHAT])
    if ask.get("kind") == "confirm" and ask.get("stage") == "result":
        return messages.text("task.waiting.result", what=" ".join(str(ask.get("command") or ask.get("tool") or "").split())[:WAIT_WHAT])
    if ask.get("kind") == "confirm":
        return messages.text("task.waiting.confirm", what=" ".join(str(ask.get("command") or ask.get("tool") or "").split())[:WAIT_WHAT])
    if not ask.get("supported"):
        return messages.text("task.waiting.question-vs")
    return messages.text("task.waiting.asking")  # the same words as a question the agent put with its ask tool; the question itself is in `waiting_tip` (1.7.21)


def apply_ask(row: Dict[str, Any], ask: Optional[Dict[str, Any]], data: Optional[Dict[str, Any]] = None) -> bool:
    """Say on a row of an open task that is not put aside that its chat waits for the person to allow a command or answer a question: this comes before anything else the task waits for, and the
    agent is not "working" then. The row of a task with no such item is left alone. True when the row changed. `data`: the task, for the time aside: an item can outlast a night of Off work."""
    if not ask or row.get("status") != "open" or row.get("paused_since"):
        return False
    waited = waited_since(data or {}, str(ask.get("since") or ""))
    row.update({"waiting": ask_text(ask), "waiting_why": ask["kind"] if ask.get("kind") in ("confirm", "auth") else "question", "waiting_tip": " ".join(str(ask.get("message") or ask.get("command") or ask.get("server") or "").split())[:600], "waiting_since": ask.get("since", ""), "waiting_from": wait_clock(data or {}, str(ask.get("since") or "")),
                "waited_s": round(waited) if waited is not None else None, "state": "waiting", "active": False})
    return True


def sort_rows(rows: List[Dict[str, Any]]) -> None:
    """The order of `list_tasks` again (state, then the longest wait first), after a row changed its state. Stable: the rest keeps its order."""
    rows.sort(key=row_key)


def row_key(row: Dict[str, Any]) -> Tuple[int, int]:
    """The key of the order of the list: the state, then the longest wait first (the same key `list_tasks` sorts by)."""
    return (STATES.index(row["state"]), -(row.get("waited_s") or 0))  # 1.9.2: `.get`, a row the board's last step gave a state (`Shown.decide`) may be a hand-made one with no wait field


def dismiss_of(data: Dict[str, Any]) -> str:
    """`round-NNN`: the newest check that counts and did not pass, which the person may dismiss (`task review dismiss`). Empty when none."""
    try:
        from . import taskreview  # it needs this module

        found = taskreview.dismissable(data)
    except Exception:  # noqa: BLE001 - a list must not fail over one task's checks
        return ""
    return f"round-{int(found['number']):03d}" if found else ""


def checks_of(data: Dict[str, Any], root: Optional[Path] = None, task: str = "") -> Dict[str, Any]:
    """The independent checks of a task as the board draws them (`taskreview.dots`); with `root`, an open task's passes counted on its files as they
    are now (1.8.59). Empty when they cannot be read."""
    try:
        from . import taskreview  # it needs this module

        return taskreview.dots(data, root, task or str(data.get("task") or ""))
    except Exception:  # noqa: BLE001 - a list must not fail over one task's checks
        return {}


def cancelled_at(data: Dict[str, Any]) -> str:
    """The person cancelled the newest prompt in the task's session (Copilot's own record says so). Empty when not."""
    try:
        path = copilot_events.events_path(str(data.get("session_id") or ""))
        found = copilot_events.cancelled_at(path) if path is not None else None
    except Exception:  # noqa: BLE001 - Copilot's file is not ours; a list must not fail over it
        return ""
    if not found:
        return ""
    stamp = copilot_events.seconds(found)
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat() if stamp is not None else ""


def waited_since(data: Dict[str, Any], stamp: str) -> Optional[float]:
    """How long the task has waited since `stamp`, less the time the person had it put aside (`task pause` to its resume). A wait told
    from a file or an event (a plan, a requirement, a handoff) starts before a pause and goes on after it: the time aside is not waiting."""
    waited = seconds_since(stamp)
    if waited is None:
        return None
    try:
        start = datetime.fromisoformat(stamp).timestamp()
    except (TypeError, ValueError):
        return waited
    return max(0.0, waited - aside_since(data, start, datetime.now(timezone.utc).timestamp()))


def wait_clock(data: Dict[str, Any], stamp: str) -> str:
    """When a clock that reads what `waited_since` says would have started: `stamp`, moved on by the time aside. It stands still while the wait goes on, so a page can count up from it, and every
    place that shows this wait shows one number. Empty when `stamp` cannot be read."""
    try:
        start = datetime.fromisoformat(stamp)
        return (start + timedelta(seconds=aside_since(data, start.timestamp(), datetime.now(timezone.utc).timestamp()))).isoformat()
    except (TypeError, ValueError):
        return ""


def aside_since(data: Dict[str, Any], start: float, now: float) -> float:
    """How many seconds from `start` to `now` the person had the task put aside."""
    aside, began = 0.0, None
    for event in data.get("events") or []:
        what = event.get("what")
        try:
            at = datetime.fromisoformat(str(event.get("at", ""))).timestamp()
        except ValueError:
            continue
        if what == "pause" and began is None:
            began = at
        elif what in ("unpause", "close") and began is not None:
            aside += max(0.0, min(now, at) - max(start, began))
            began = None
    if began is not None:
        aside += max(0.0, now - max(start, began))
    return aside


def seconds_since(stamp: str) -> Optional[float]:
    try:
        return max(0.0, (datetime.now(timezone.utc) - datetime.fromisoformat(stamp)).total_seconds())
    except (TypeError, ValueError):
        return None


def set_waiting(root: Path, task: str, mark: Optional[Dict[str, Any]]) -> None:
    """The Stop hook's mark: the agent stopped, the person is next. A new prompt takes it away. `updated_at` is left alone."""
    path = tasks.state_file(root, task)
    with state_lock(path):
        data = tasks.read(root, task)
        if data is None:
            return
        promote = data.get("promote") if isinstance(data.get("promote"), dict) else {}
        if mark is not None and mark.get("why") == "stopped" and isinstance(data.get(PROMOTED_TAKEN), dict) and promote.get("state") == "done" and promote.get("branch"):
            data["deliver"] = data.pop(PROMOTED_TAKEN)  # W1-09: the promoted work still waits on its branch: the turn after "Not yet" ends, and the Accept is offered again
            mark = dict(mark, why="accept")
        if mark is not None and mark.get("why") in ("stopped", "accept"):
            mark = dict(mark, why=delivered_why(root, task, data))
        changed = data.get("waiting") != mark
        if mark is None:  # 1.9.3: the person wrote (or answered): a stopped run's wait is theirs to have answered, so the next turn end is a plain wait from that turn end (`waiting`)
            changed = task_ops.clear_waiting(data) or changed
        else:
            data["waiting"] = mark
        taken = data.pop("deliver", None) if mark is None else None
        if taken is not None:  # the person answered: the work they were asked to accept is not delivered any more (1.7.38)
            changed = True
            if isinstance(taken, dict) and taken.get("promoted"):
                data[PROMOTED_TAKEN] = taken  # a promote's delivery is kept aside: the agent is not told to deliver after a promote, so nothing else would bring the Accept back
            elif isinstance(taken, dict):
                from . import tasksnap  # it needs the task modules

                data[TAKEN] = {"deliver": taken, "digest": tasksnap.results_digest(root, task)}
        if changed:
            atomic_write(path, data)


def delivery_stands(root: Path, task: str, data: Dict[str, Any]) -> bool:
    """The work is delivered, or the person's message took the delivery aside and no result file changed since."""
    from . import tasksnap  # it needs the task modules

    if isinstance(data.get("deliver"), dict):
        return True
    taken = data.get(TAKEN)
    return isinstance(taken, dict) and isinstance(taken.get("deliver"), dict) and taken.get("digest") == tasksnap.results_digest(root, task)


def delivered_why(root: Path, task: str, data: Dict[str, Any]) -> str:
    """The agent stopped: `accept` when the work is delivered and its checks (if any) passed, else `stopped`. Puts back a delivery the person's message took away when the result files are as they were then;
    over changed work it is dropped (the agent delivers again: the prompt told it). Not in a run of autorun, and not while the person owes a run: that wait comes first. Inside the task lock."""
    from . import taskreview  # it needs this module

    if isinstance(data.get(TAKEN), dict) and not isinstance(data.get("deliver"), dict) and not data.get("handoff") and not tasks.autorun_live(data):
        stands = delivery_stands(root, task, data)
        taken = data.pop(TAKEN)
        if stands:
            data["deliver"] = taken["deliver"]
    if not isinstance(data.get("deliver"), dict):
        return "stopped"
    return "stopped" if taskreview.needs_check(root, task, data) else "accept"


def promoted_wait(data: Dict[str, Any], why: str) -> str:
    """1.9.4: `pushed`, `committed` or `failed` while a promoted task waits for the Accept; else "". The pages draw it as the small second word of the wait."""
    record = data.get("promote") if isinstance(data.get("promote"), dict) else {}
    if why != "accept" or record.get("state") != "done" or not record.get("branch"):
        return ""  # the agent's own delivery after a promote (a pull request done) is still the Accept of work that is pushed
    return "pushed" if record.get("pushed") else "failed" if record.get("push_error") or record.get("secret") else "held" if record.get("held") else "committed"  # held: the person unticked Push


def promoted_tip(data: Dict[str, Any]) -> str:
    """The hover of the wait after a promote (prototype H): where the work is (remote, branch, commit, time), or why it was not pushed. The list row, the head and Super say it the same."""
    record = data.get("promote") if isinstance(data.get("promote"), dict) else {}
    commit = str(record.get("commit") or next((item.get("commit") for item in (record.get("repos") or {}).values() if isinstance(item, dict) and item.get("commit")), ""))
    after = promoted_wait(data, "accept")
    if not after:
        return ""
    secret = after == "failed" and bool(record.get("secret"))  # a secret also sets push_error: its own words, with the places
    error = "; ".join(str(one) for one in (record.get("secret") or [])[:5]) if secret else str(record.get("push_error") or "")
    key = "desk.accept.pushed.tip." + (after if after in ("pushed", "committed", "held") else "secret" if secret else "failed")
    return messages.text(key, remote=str(record.get("remote") or ""), branch=str(record.get("branch") or ""), commit=commit[:12], at=str(record.get("pushed_at") or record.get("at") or "")[:16].replace("T", " "), error=error)


def held_kind(held: List[Dict[str, Any]]) -> str:
    """What the calls that wait are, when they are all of one kind that is not an outside call (1.9.4, step 4): `git` (a git change), `terminal` (a command a rule holds), else "" (an outside call, or a mix: the plain word)."""
    kinds = {str(item.get("system") or "") for item in held}
    return kinds.pop() if len(kinds) == 1 and kinds <= {"git", "terminal"} else ""


def waiting_text(data: Dict[str, Any], why: str, kind: str = "") -> str:
    if not why:
        return ""
    after = promoted_wait(data, why)
    if after:  # the promote left it waiting: where the work is says it
        key = "task.waiting.accept." + after
        return messages.text(key)
    text = messages.text(f"task.waiting.{why}.{kind}" if (why == "outbox" and kind in ("git", "terminal")) or (why == "cancelled" and kind == "stopping") else f"task.waiting.{why}")
    if why in HANDOFFS and (data.get("handoff") or {}).get("env"):
        text += say("note.brackets", text=data["handoff"]["env"])
    if why == "autorun":
        ended = (data.get("autorun") or {}).get("stopped") or {}
        why = messages.text(f"autorun.why.{ended.get('why') or 'done'}")
        text += say("note.brackets", text=say("note.detail", what=why, detail=ended["detail"]) if ended.get("detail") else why)
    return text


def defects_synced(root: Path, task: str) -> Dict[str, Any]:
    """The status of the defects of a test task follows its results at every handoff (`task defects sync` does it; here it is not left to the agent)."""
    try:
        from . import testdefects  # it needs this module's neighbours

        found = testdefects.sync(root, task)
        return {"defects": found} if found["file"] else {}
    except Exception:  # noqa: BLE001 - a handoff must not fail over a defects file
        return {}


def handoff(root: Path, raw_task: str, what: str, env: str, detail: str = "") -> Dict[str, Any]:
    """The agent hands work to the person that only they can do outside the harness: the tests of an environment, or a run before the write-back
    (`run`, with what to run). The board says so, and no check can start, until `handoff_clear`."""
    env = " ".join(str(env or "").split())
    detail = " ".join(str(detail or "").split())
    if what == "run" and (not detail or len(detail) > WHAT_LENGTH):
        raise CommandError(say("task.handoff.run_what", limit=WHAT_LENGTH))
    if what not in HANDOFFS:
        raise CommandError(say("task.handoff.what", what=what, allowed=", ".join(HANDOFFS)))
    if not env or len(env) > ENV_LENGTH:
        raise CommandError(say("task.handoff.env", limit=ENV_LENGTH))
    task = task_ops.resolve(root, raw_task)
    if what == "tests":
        guide = taskstages.read(tasks.task_dir(root, task) / taskstages.GUIDE)  # the person is sent to a part of the guide: it has to be there
        if not taskstages.guide_parts(guide, [env]).get(env.upper(), "").strip():
            raise CommandError(say("task.handoff.no_part", guide=f"{task}/{taskstages.GUIDE}", env=env.upper()))
    with task_ops.locked(root, task) as data:
        task_ops.require_open(data)
        data["handoff"] = {"what": what, "env": env, "since": utc_now(), **({"detail": detail} if detail else {})}
        if isinstance(data.get("not_run"), dict):
            data["not_run"].pop(env.upper(), None)  # K2: handed over again: the skip no longer stands
        task_ops.note(data, "handoff", f"{what} {env}" + (f": {detail}" if detail else ""))
    if what == "run":
        return {"task": task, "handoff": what, "env": env, "detail": detail, "next": say("task.handoff.next.run", env=env, folder=f"{task}/RUNS/{env.upper()}/")}
    return {"task": task, "handoff": what, "env": env, "next": say("task.handoff.next"), **defects_synced(root, task)}


ALLOW_KEY = "allow_conn"  # 1.7.38: the connections the person opened for this task, `{name: {at, env}}`. Before it was `allow_env` (environments); that old key is not read any more: nothing is opened by it
RETIRED_KEY = "allow_env"
RETIRED_ENVS = ("dev", "ist", "qat", "prod")  # the names an environment switch had; `task allow --env` says it is gone
LINKS = "links"  # 1.7.18: not a connection: the items the task is linked to (a work item); the agent's writes to them go through, to no other item
LINKS_KEY = "allow_links"
LINKS_CLOSED_KEY = "links_closed"  # (smars-beta) the person closed the linked items: `{at}`. A ticket linked after that is not opened by itself, until the person opens them again
AUTORUN_PLAN_KEY = "autorun_plan"  # 1.9.2 (N2): the person chose "Autorun after the plan is approved" in New task: `{at}`; the board starts autorun when the plan is approved, and takes the mark away


def allowed_conn(data: Dict[str, Any], name: str) -> bool:
    """Did the person open this connection for this task? The gate then lets a write or a run on it through, instead of holding it."""
    found = data.get(ALLOW_KEY) if isinstance(data.get(ALLOW_KEY), dict) else {}
    return str(name) in found


def conn_scope(system: Dict[str, Any]) -> str:
    """How far Open to the agent may go for a connection (1.7.38): its type's rule for its environment. A system that serves several environments (written by hand with `env_from`) takes the widest
    of its non-prod ones; the gate still asks again for each call, with the environment of that call."""
    from core import systems as outside

    envs = {system["env"]} if system.get("env") else {rule["env"] for rule in system.get("env_from") or []} | ({system["default_env"]} if system.get("default_env") else set())
    scopes = [outside.open_scope(system, env) for env in sorted(envs)] or [outside.open_scope(system, "none")]
    return max(scopes, key=outside.OPEN_SCOPES.index)


def set_allow(root: Path, raw_task: str, name: str, on: bool, interactive: Optional[bool] = None, env: str = "") -> Dict[str, Any]:
    """The person opens one connection for one task (the agent's writes and runs on it go through with no further approval), or closes it again; `links` opens the items the task is linked to.
    Terminal only, no code: the switch ends with the task and can be turned off at once. Since 1.8.51 every call on an opened connection passes except the type's refuse list and a call the gate cannot see whole; a statement of the type's `grave` list (a dropped
    database, schema, user or login, 2026-12-15) is still the person's. QAT and PROD open only when the connection says `access: read-only`. Every call still leaves its line in the log.
    What a connection may be opened to is its type's word (`open`), lowered by the company: `all`, `items` (the linked items) or `no`. The board's card asks for the code of the held call first
    (`core.outbox.offer_for`); this function is what both call. `env`: the environment the card's call was in; a system written by hand that serves several environments is then opened for that one only."""
    task_ops.person("task allow", interactive, typed=False)
    name = " ".join(str(name or "").split()).lower()
    if name == LINKS:
        return _set_allow_links(root, raw_task, on)
    from core import config, systems as outside

    system = (config.policy_or_empty(root, "tools").get("systems") or {}).get(name)
    task = task_ops.resolve(root, raw_task)
    from core import netdrives

    drive = netdrives.may_open(root, name) if not isinstance(system, dict) else None  # a network drive of the Windows server pack opens like a connection, DEV and IST only
    if drive is not None:
        if on and drive:
            raise CommandError(drive)
        system = {"env": (netdrives.saved(root).get(name) or {}).get("env", "")}
    if on and drive is None:
        if not isinstance(system, dict):
            raise CommandError(say("task.allow.retired" if name in RETIRED_ENVS else "task.allow.unknown", name=name or "-", open=say("desk.outbox.open", name="...")))  # the label of the card's button, as the page draws it
        why = outside.may_open_any(system)  # 1.8.51: a connection opens whole (every call passes); QAT and PROD only when declared read-only
        if why and conn_scope(system) == outside.ITEMS:  # it cannot open whole, but its type opens the linked items (ado): the card's button for a linked item
            return dict(_set_allow_links(root, raw_task, True), conn=name)
        if why:
            raise CommandError(say("task.allow.readonly" if why == "read-only" else "task.allow.no", name=name))
    with task_ops.locked(root, task) as data:
        task_ops.require_open(data)
        held = data.get(ALLOW_KEY) if isinstance(data.get(ALLOW_KEY), dict) else {}
        before = name in held
        if on:
            held[name] = {"at": utc_now(), "env": str((system or {}).get("env") or env or "").lower()}
        else:
            held.pop(name, None)
        data[ALLOW_KEY] = held
        if before != on:
            where = str(held.get(name, {}).get("env") or env or (system or {}).get("env") or "").lower() if on else str(env or "").lower()  # the scope: the environment it was opened for (F3 AP)
            task_ops.note(data, "allow-env", f"{name}{f' ({where})' if where and where != 'none' else ''}: {'on' if on else 'off'}", name=name, env=where if where != "none" else "")
    return {"task": task, "conn": name, "on": on, "changed": before != on, "open": sorted(held), "next": say("task.allow.conn.on" if on else "task.allow.conn.off", name=name)}


def set_allow_set(root: Path, raw_task: str, names: List[str], interactive: Optional[bool] = None) -> Dict[str, Any]:
    """(1.8.51) The Apply of the Open to the agent dialog: after it, exactly these connections are open for the task (the linked items keep their own switch). Every name is checked first, and nothing
    changes when one cannot be opened; then the whole set is written under one lock, with a line in the task's record for each connection that changed."""
    task_ops.person("task allow", interactive, typed=False)
    from core import config, systems as outside

    from core import netdrives

    wanted = sorted({" ".join(str(name or "").split()).lower() for name in names or [] if str(name or "").strip()} - {LINKS})
    systems = config.policy_or_empty(root, "tools").get("systems") or {}
    task = task_ops.resolve(root, raw_task)
    kept = tasks.read(root, task) or {}
    already = set(kept.get(ALLOW_KEY) or {}) if isinstance(kept.get(ALLOW_KEY), dict) else set()
    for name in [one for one in wanted if one not in already]:  # only what is newly ticked is checked: one opened before may stay as it is
        system = systems.get(name)
        drive = netdrives.may_open(root, name) if not isinstance(system, dict) else None  # a network drive: DEV and IST open, QAT and PROD do not
        if drive is not None:
            if drive:
                raise CommandError(drive)
            continue
        if not isinstance(system, dict):
            raise CommandError(say("task.allow.unknown", name=name, open=say("desk.outbox.open", name="...")))
        why = outside.may_open_any(system)
        if why:
            raise CommandError(say("task.allow.readonly" if why == "read-only" else "task.allow.no", name=name))
    with task_ops.locked(root, task) as data:
        task_ops.require_open(data)
        held = data.get(ALLOW_KEY) if isinstance(data.get(ALLOW_KEY), dict) else {}
        gone = [name for name in sorted(held) if name not in wanted]
        added = [name for name in wanted if name not in held]
        for name in gone:
            where = str((held.get(name) or {}).get("env") or "").lower()
            held.pop(name, None)
            task_ops.note(data, "allow-env", f"{name}{f' ({where})' if where and where != 'none' else ''}: off", name=name, env=where if where != "none" else "")
        for name in added:
            where = str((systems.get(name) or {}).get("env") or (netdrives.saved(root).get(name) or {}).get("env") or "").lower()
            held[name] = {"at": utc_now(), "env": where}
            task_ops.note(data, "allow-env", f"{name}{f' ({where})' if where and where != 'none' else ''}: on", name=name, env=where if where != "none" else "")
        data[ALLOW_KEY] = held
    return {"task": task, "open": sorted(held), "added": added, "closed": gone, "changed": bool(added or gone),
            "next": say("task.allow.set", names=", ".join(sorted(held)) or "-")}


def _set_allow_links(root: Path, raw_task: str, on: bool) -> Dict[str, Any]:
    """The person lets the agent write the items this task is linked to (`ado:<id>`), with no approval each time (1.7.18). A write to an item the task is not
    linked to is refused, a new item is still held, a destroy is refused. It ends with the task."""
    task = task_ops.resolve(root, raw_task)
    with task_ops.locked(root, task) as data:
        task_ops.require_open(data)
        before = bool(data.get(LINKS_KEY))
        if on:
            # every item linked now is opened; a ticket linked later is opened when it is linked (`link`, smars-beta)
            data[LINKS_KEY] = {"at": utc_now(),
                               "refs": [str(item.get("ref")) for item in (data.get("links") or []) if isinstance(item, dict) and item.get("ref")]}
            data.pop(LINKS_CLOSED_KEY, None)
        else:
            data.pop(LINKS_KEY, None)
            data[LINKS_CLOSED_KEY] = {"at": utc_now()}  # the person's no stays: a ticket linked later is not opened by itself
        if before != on:
            task_ops.note(data, "allow-env", f"{LINKS}: {'on' if on else 'off'}")
        refs = [str(item.get("ref")) for item in (data.get("links") or []) if isinstance(item, dict)]
    return {"task": task, "env": LINKS, "on": on, "changed": before != on, "links": refs, "next": say("task.allow.links.on" if on else "task.allow.links.off", links=", ".join(refs) or "-")}


def check_link_type(root: Path, ref: str) -> None:
    """The board takes a ticket of a type an installed tool pack gives, and says which types there are when it is another (1.7.22). With no type installed, any `<type>:<id>` is kept as text."""
    from core import toolpacks

    found = toolpacks.link_types(root)
    types = [item["type"] for item in found]
    kind, _, ident = str(ref or "").partition(":")
    if types and kind not in types:
        raise CommandError(say("task.link.type", type=kind, types=", ".join(types)))
    spec = next((item for item in found if item["type"] == kind), None)
    if spec and spec.get("id") and not re.fullmatch(spec["id"], ident):  # (1.7.38, F1 L6) the type says what an id looks like: `ado:bad` is not a work item
        raise CommandError(say("task.link.id", type=kind, ref=str(ref)[:64], example=f"{kind}:{spec['example']}" if spec.get("example") else kind + ":<id>"))


def link(root: Path, raw_task: str, ref: str, on: bool, by_person: bool = False) -> Dict[str, Any]:
    """A task names an item of an outside tool (`ado:12345`, 1.7.15): the board shows it. (smars-beta) A linked item is opened to the agent at once (`allow_links`), whoever linked it,
    unless the person closed the linked items of this task. The harness keeps only the type and the id; the tool pack of the type knows its address. `by_person` is kept for the board's call."""
    from core import toolpacks

    ref = str(ref or "").strip()
    if not toolpacks.LINK.match(ref):
        raise CommandError(say("task.link.form", ref=ref or "-"))
    ref = toolpacks.normal_ref(ref)
    task = task_ops.resolve(root, raw_task)
    with task_ops.locked(root, task) as data:
        held = [item for item in (data.get("links") or []) if isinstance(item, dict) and item.get("ref")]
        there = any(toolpacks.normal_ref(item["ref"]) == ref for item in held)
        if on and not there:
            held.append({"ref": ref, "at": utc_now()})
            opened = data.get(LINKS_KEY)
            if isinstance(opened, dict):  # (smars-beta) a ticket linked to a task is opened to the agent, whoever linked it (the New task window has the agent link the person's tickets)
                opened["refs"] = sorted(set(opened.get("refs") or []) | {ref})
            elif data.get("status") == "open" and not data.get(LINKS_CLOSED_KEY):  # the first link opens the linked items, unless the person closed them
                data[LINKS_KEY] = {"at": utc_now(), "refs": [ref]}  # no `allow-env` line: the record would say the person opened them; the `link` line below is the trace
        elif not on:
            held = [item for item in held if toolpacks.normal_ref(item["ref"]) != ref]
            opened = data.get(LINKS_KEY)
            if isinstance(opened, dict):
                opened["refs"] = [item for item in opened.get("refs") or [] if item != ref]
        data["links"] = held
        if there != on:
            task_ops.note(data, "link", f"{ref}: {'on' if on else 'off'}")
    known = toolpacks.link_view(root, ref)
    return {"task": task, "links": [item["ref"] for item in held], "changed": there != on,
            **({"warning": say("task.link.unknown", type=known["type"])} if on and not known["toolpack"] else {})}


def links_hint(root: Path, data: Dict[str, Any], still_open: bool = False) -> str:
    """One line for the agent when a task that names outside items is done: it may offer to update them, never update them unasked. `still_open`: the task is delivered and waits to be accepted (1.7.38), so it need not be opened again."""
    refs = [str(item.get("ref")) for item in (data.get("links") or []) if isinstance(item, dict) and item.get("ref")]
    if not refs or data.get("kind") == "qa":
        return ""  # a look only reads: nothing to offer
    noted = noted_refs(root, data)
    rest = [ref for ref in refs if ref not in noted]
    out = say("task.link.notes", links=", ".join(noted)) if noted else ""  # (smars-beta) their notes are told at Stop, with the command: "do not update unasked" would contradict that
    if rest:
        key = "task.link.suggest.open" if still_open else "task.link.suggest"
        out = (out + " " if out else "") + say(key, links=", ".join(rest), name=str(data.get("name") or ""))
    return out


def noted_refs(root: Path, data: Dict[str, Any]) -> List[str]:
    """(smars-beta) The linked items the person opened whose tool pack writes notes at the milestones (`provides.ticket_note`): the agent writes those notes when Stop names them."""
    allowed = data.get(LINKS_KEY)
    refs = [str(ref) for ref in (allowed.get("refs") if isinstance(allowed, dict) else None) or []]
    if not refs:
        return []
    from core import toolpacks  # noqa: PLC0415 - only a task with open linked items asks

    specs = toolpacks.ticket_notes(root)
    return [ref for ref in refs if ref.partition(":")[0] in specs]


def handoff_clear(root: Path, raw_task: str) -> Dict[str, Any]:
    """The person came back with the result: the agent takes the mark away before it works on it."""
    task = task_ops.resolve(root, raw_task)
    with task_ops.locked(root, task) as data:
        task_ops.require_open(data)
        found = data.get("handoff")
        if not found:
            raise CommandError(say("task.handoff.none", name=task_ops.name_of(task)))
        env = str(found.get("env") or "")
        if found.get("what") == "run" and env and not reviewcheck.has_run(root, task, env):  # the result is saved first, then the mark goes (B63)
            raise CommandError(say("task.handoff.clear_no_result", folder=f"{task}/RUNS/{env.upper()}/"))
        data.pop("handoff", None)
        task_ops.note(data, "handoff-clear", f"{found.get('what', '')} {found.get('env', '')}".strip())
    if found.get("what") == "run":
        return {"task": task, "cleared": True, "next": say("task.handoff.cleared.run", folder=f"{task}/RUNS/{str(found.get('env') or '').upper()}/")}
    return {"task": task, "cleared": True, "next": say("task.handoff.cleared"), **defects_synced(root, task)}


def paused_since(data: Dict[str, Any]) -> str:
    mark = data.get("paused")
    return str(mark.get("since") or "") if isinstance(mark, dict) else ""


def waiting_now(root: Path, task: str, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """What an open task that is not put aside waits for at this moment: the words, since when, for how long. None: nothing."""
    if data.get("status") != "open" or paused_since(data):
        return None
    found = waiting(root, task, data)
    if not found["why"]:
        return None
    waited = waited_since(data, found["since"])
    return {"text": waiting_text(data, found["why"], found.get("kind", "")), "why": found["why"], "since": found["since"], "seconds": round(waited) if waited is not None else None}


def pause(root: Path, raw_task: str = "", interactive: Optional[bool] = None, force: bool = False) -> Dict[str, Any]:
    """The person puts the task aside: the board stops saying it waits, and the time aside is not counted as waiting."""
    task_ops.person("task pause", interactive, typed=False)
    task = task_ops.resolve(root, raw_task)
    with task_ops.locked(root, task) as data:
        task_ops.require_open(data)
        if paused_since(data):
            raise StateRefused(messages.text("task.pause.already", command=cli_command(), name=task_ops.name_of(task)))
        require_idle(root, data, "task pause", force)
        data["paused"] = {"since": utc_now()}
        task_ops.note(data, "pause")
        return {"task": task, "paused": True, "since": data["paused"]["since"], "next": messages.text("task.pause.next", command=cli_command(), name=task_ops.name_of(task))}


def resume_in(data: Dict[str, Any]) -> bool:
    """Take the task back. What it waited for goes on from where it stood: `waited_since` leaves the time aside out. False when it was not aside."""
    if not paused_since(data):
        return False
    data["paused"] = None
    task_ops.note(data, "unpause")  # `resume` is taken: a session picking the task up again
    return True


def resume(root: Path, raw_task: str = "", interactive: Optional[bool] = None) -> Dict[str, Any]:
    task_ops.person("task resume", interactive, typed=False)
    task = task_ops.resolve(root, raw_task)
    with task_ops.locked(root, task) as data:
        task_ops.require_open(data)
        if not resume_in(data):
            raise StateRefused(messages.text("task.resume.not_paused", name=task_ops.name_of(task)))
    return {"task": task, "paused": False}


OFFWORK = "offwork"  # `paused.by` of the tasks the person put aside all at once; `task onwork` takes back only those


def waits_for_person(why: str) -> bool:
    """Is this waiting reason (`waiting()["why"]`) a real wait for the person? Empty is no wait; a `go-` mark (an approval was given, the agent is not told yet) is the person's own answer, no wait."""
    return bool(why) and not str(why).startswith("go-")


BLOCKING_WAITS = ("confirm", "question", "auth", "asking", "outbox")  # waits that hold the agent itself: they show while it works
WAIT_FIELDS = ("waiting", "waiting_why", "waiting_tip", "waiting_since", "waiting_from")
DECISION_ACTIONS = ("confirm-req", "approve-plan", "approve-promote", "recover", "review extend", "review waive", "accept")


def waits_while_working(why: str) -> bool:
    """Does this wait count while the agent is in a turn? Only one that holds the agent (1.8.49)."""
    return why in BLOCKING_WAITS


def hold_while_working(row: Dict[str, Any]) -> bool:
    """A row whose agent is in a turn (`state` "working") waits for the person only for what holds the agent (1.8.49, work PC 2026-11-24: the super agent called the person
    and the task page said "waits for you" while REQ.md was half written, and nothing could be pressed). Any other wait (req, plan, promote, accept, ...) comes when the turn ends:
    its fields are emptied, the decisions are taken off `actions`, and `after_turn` keeps the reason (Off work still puts such a task aside). Call it once the row's state is final
    (`boardserve.settle`, the static board, `task list`). True when it held one."""
    why = str(row.get("waiting_why") or "")
    if row.get("status") != "open" or row.get("state") != "working" or not why or why.startswith("go-") or waits_while_working(why):
        return False
    row["after_turn"] = why
    for key in WAIT_FIELDS:
        if key in row:
            row[key] = ""
    row["waited_s"] = None
    if isinstance(row.get("actions"), list):
        row["actions"] = [item for item in row["actions"] if item.get("action") not in DECISION_ACTIONS]
    return True


WAITING_WHY = waiting  # `offwork` has a parameter of the same name


def offwork(root: Path, interactive: Optional[bool] = None, waiting: Optional[Any] = None, working: Optional[Any] = None) -> Dict[str, Any]:
    """The person leaves for the day (1.8.25): every open task that is not paused and not under autorun, and that waits for the person, is put aside at once, so the night is not counted as waiting.
    Whether the agent is in the middle of a turn does not matter for a task that waits (a chat that asks "Allow this command?", a plan to approve): only a task that is really working, and one under autorun, are left and named.
    A pause changes the board only: no hook refuses a call of a paused task, `harness wait` goes on, an Allow in the chat lets the agent go on; a prompt or a pick-up of the session ends the pause.
    `waiting`: names or folders of tasks the caller knows wait for the person (the served board knows what the chat in VS Code asks; a file does not). `working`: tasks the caller knows are at work (the board's word, from the chat, wins over the hook log): they are left, whatever the files say."""
    task_ops.person("task offwork", interactive, typed=False)
    known = {str(item) for item in (waiting or ())}
    busy_now = {str(item) for item in (working or ())}
    paused, at_it, auto = [], [], []
    for item in task_ops.open_tasks(root):
        task = item["task"]
        name = task_ops.name_of(task)
        with task_ops.locked(root, task) as data:
            if data.get("status") != "open" or paused_since(data):
                continue
            if autorun.is_live(data):  # a run waiting for answers is left alone too
                auto.append(name)
                continue
            if task not in known and name not in known and (task in busy_now or name in busy_now or (at_work(root, data) and not waits_for_person(WAITING_WHY(root, task, data)["why"]))):
                at_it.append(name)
                continue
            data["paused"] = {"since": utc_now(), "by": OFFWORK}
            task_ops.note(data, "pause", OFFWORK)
            paused.append(name)
    busy = at_it + auto
    return {"paused": paused, "left": busy, "left_work": at_it, "left_autorun": auto, "next": messages.text("task.offwork.next", count=len(paused), command=cli_command())
            + (" " + messages.text("task.offwork.left", names=", ".join(busy)) if busy else "")}


NAMES_SHOWN = 4  # names in the board's answer; the rest is "+N more" and the full list is in the hover


def names_line(names: List[str]) -> str:
    """The names for a sentence: the first few, then how many more."""
    names = [str(name) for name in names]
    shown = ", ".join(names[:NAMES_SHOWN])
    return shown + (" " + messages.text("board.offwork.more", count=len(names) - NAMES_SHOWN) if len(names) > NAMES_SHOWN else "")


def board_said(action: str, result: Dict[str, Any]) -> Dict[str, str]:
    """What the board says after Off work or Back to work, with no command in it (the board has a button): `text`, and `tip` with the full lists of names."""
    if action == "offwork":
        parts = [("board.offwork.done", {"count": len(result.get("paused") or [])}, None), ("board.offwork.left.work", {}, result.get("left_work") or []), ("board.offwork.left.autorun", {}, result.get("left_autorun") or [])]
    else:
        parts = [("board.onwork.done", {"count": len(result.get("resumed") or [])}, None), ("board.onwork.kept", {}, result.get("still_paused") or [])]
    text, tip = [], []
    for key, args, names in parts:
        if names is None:
            text.append(messages.text(key, **args))
        elif names:
            text.append(messages.text(key, names=names_line(names)))
            tip.append(messages.text(key, names=", ".join(names)))
    return {"text": " ".join(text), "tip": "\n".join(tip) if len(tip) and any(len(r) > NAMES_SHOWN for r in [result.get(k) or [] for k in ("left_work", "left_autorun", "still_paused")]) else ""}


def onwork(root: Path, interactive: Optional[bool] = None, only: Optional[Any] = None) -> Dict[str, Any]:
    """Back at work: the tasks `task offwork` put aside are taken back, each as it was. One the person paused by hand stays paused.
    `only` (1.9.5, the Undo of Off work): names or folders; just those are taken back, so an earlier Off work's tasks stay aside. One task that cannot be taken back (its file is locked or broken) does not stop the others:
    it is named in `failed` with its reason, and stays aside."""
    task_ops.person("task onwork", interactive, typed=False)
    wanted = {str(item) for item in (only or ())}
    resumed, kept, failed = [], [], []
    for item in task_ops.open_tasks(root):
        task = item["task"]
        name = task_ops.name_of(task)
        try:
            with task_ops.locked(root, task) as data:
                if not paused_since(data):
                    continue
                if (data.get("paused") or {}).get("by") != OFFWORK:
                    kept.append(name)
                elif (not wanted or task in wanted or name in wanted) and resume_in(data):
                    resumed.append(name)
        except Exception as error:  # noqa: BLE001 - one task never stops the others; the person sees which one and why
            failed.append({"name": name, "why": str(error)[:300]})
    return {"resumed": resumed, "still_paused": kept, "failed": failed, "next": messages.text("task.onwork.next", count=len(resumed))
            + (" " + messages.text("task.onwork.kept", names=", ".join(kept)) if kept else "")}


def resume_on_prompt(root: Path, task: str) -> None:
    """A prompt in the task's session: the person is back at it. `updated_at` is left alone."""
    path = tasks.state_file(root, task)
    with state_lock(path):
        data = tasks.read(root, task)
        if data is not None and resume_in(data):
            atomic_write(path, data)


def promote_queue(root: Path) -> List[Dict[str, Any]]:
    """The tasks in line for a promote, in order (M12-2). From the task files; `task queue` adds the state of the repositories."""
    try:
        from . import taskqueue  # it needs this module's neighbours

        return taskqueue.order(root)
    except Exception:  # noqa: BLE001 - a list must not fail over the queue
        return []


ACTIVE_SECONDS = 300  # `board.active_seconds` in task.json


def active_limit(root: Path) -> int:
    """`board.active_seconds`: how long after its last hook call a task still counts as at work."""
    try:
        return config.whole((config.policy_or_empty(root, "task").get("board") or {}).get("active_seconds"), ACTIVE_SECONDS)
    except (OSError, ValueError, TypeError):
        return ACTIVE_SECONDS


def active_now(root: Path, data: Dict[str, Any]) -> bool:
    """Did the session of this task make a hook call lately (a tool call, a prompt)? The board moves a tag for work only then.
    The mtime of the session log is read, not the log: no hook call, no change. A task nobody works on any more stays "open"."""
    try:
        limit = config.whole((config.policy_or_empty(root, "task").get("board") or {}).get("active_seconds"), ACTIVE_SECONDS)
        path = session_log_path(root, str(data.get("surface") or "vscode"), str(data.get("session_id") or ""))
        meter.look("tasks")  # 1.9.6 (D11): one look
        return time.time() - path.stat().st_mtime <= limit
    except (OSError, ValueError, TypeError):
        return False


STUCK_SECONDS = 600  # `board.stuck_seconds` in task.json (1.8.4): a chat that runs a turn while the session log has not been written for this long is "stuck"


def stuck_limit(root: Path) -> int:
    """`board.stuck_seconds`, read as `board.active_seconds` is (a whole number, else the default)."""
    try:
        return config.whole((config.policy_or_empty(root, "task").get("board") or {}).get("stuck_seconds"), STUCK_SECONDS)
    except (OSError, ValueError, TypeError):
        return STUCK_SECONDS


AGE_UP_SECONDS = 900  # `board.age_up_seconds` in task.json (1.8.4): an item of the super view that has waited this long moves up one group


def age_up_limit(root: Path) -> int:
    """`board.age_up_seconds`, read as `stuck_limit` reads its key."""
    try:
        return config.whole((config.policy_or_empty(root, "task").get("board") or {}).get("age_up_seconds"), AGE_UP_SECONDS)
    except (OSError, ValueError, TypeError):
        return AGE_UP_SECONDS


def log_age(root: Path, data: Dict[str, Any]) -> Optional[Tuple[int, str]]:
    """`(seconds, time)` since the session log of this task was last written (the same mtime `active_now` reads: the last hook call), and that time as ISO text. None: no log."""
    try:
        path = reading_path(root, str(data.get("surface") or "vscode"), str(data.get("session_id") or ""))  # 1.9.8: the task's copy once the cleanup deleted the log (the copy keeps its time)
        stamp = path.stat().st_mtime
        return max(0, int(time.time() - stamp)), datetime.fromtimestamp(stamp, timezone.utc).isoformat()
    except (OSError, ValueError, TypeError):
        return None


def waits_quietly(root: Path, data: Dict[str, Any]) -> bool:
    """The agent makes no hook call for a good reason (1.8.4): it sits in `harness wait` on a held call, or a subagent runs. Such a silence is not "stuck"."""
    return outbox.agent_waiting(root, str(data.get("task") or "")) or subagent_running(root, data)


CONTROLS = ("pause", "resume", "close", "autorun on")  # what changes the course of a task; the person may do them only when the agent is not in the middle of a turn


def at_work(root: Path, data: Dict[str, Any], why: Optional[str] = None) -> bool:
    """Is the agent in the middle of a turn? A session holds the task, made a hook call lately (or waits for a subagent, such as the reviewer, that is running), and has not stopped since (the Stop hook leaves a mark,
    and a new prompt takes it away); an agent the person cancelled has stopped too. This is the state *working*. `why`: the waiting reason, when the caller has it already.
    Pause, close and autorun would change the task under the agent's hands; the approvals do not (each is bound to the digest of what the person saw)."""
    if data.get("status") != "open" or paused_since(data) or data.get("waiting") or data.get("handoff"):
        return False
    if not held(root, data) or not (active_now(root, data) or subagent_running(root, data)):
        return False
    if outbox.agent_waiting(root, str(data.get("task") or "")):  # 1.7.38: it sits in `harness wait --approval` on a held call: it makes no call, it waits for the person
        return False
    if why is None:
        why = "cancelled" if cancelled_at(data) else ""
    return why != "cancelled"


def require_idle(root: Path, data: Dict[str, Any], command: str, force: bool = False) -> None:
    """Refuse a command that changes the course of a task while the agent is in the middle of a turn. `force`: the person says go on."""
    if not force and at_work(root, data):
        raise CommandError(messages.text("task.busy", command=command, minutes=ACTIVE_SECONDS // 60))


STATES = ("broken", "error", "waiting", "working", "quiet", "unheld", "paused", "closed", "new")  # the order of the list; `state_of` picks one. `error` (1.8.5): only the served board gives it, from the chat (`boardserve.settle`)


def session_state(root: Path, data: Dict[str, Any]) -> Dict[str, Any]:
    """The state file of the session of this task, as it is on disk (never written); empty when it is gone or cannot be read."""
    try:
        state = json.loads(filecache.read_text(state_path(root, str(data.get("surface") or "vscode"), str(data.get("session_id") or "")), encoding="utf-8-sig"))
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def held(root: Path, data: Dict[str, Any]) -> bool:
    """Does the session of this task still hold it (`active_task` in the session's state file)? A session that opened another task, a session that
    closed this one, a state file that is gone (a reinstall without `runtime/`): not held."""
    return session_state(root, data).get("active_task") == data.get("task")


def subagent_running(root: Path, data: Dict[str, Any]) -> bool:
    """Is a subagent (the reviewer, a mapper) running for the session of this task? The agent waits for it and makes no call of its own, for minutes;
    the session's state lists it from its start until it ends or the agent stops (an entry older than the time core keeps it is not believed)."""
    try:
        now = time.time()
        return any(now - float(entry["at"]) <= SUBAGENT_ACTIVE_TTL_SECONDS for entry in session_state(root, data)["subagents"]["active"])
    except (KeyError, TypeError, ValueError):
        return False


def state_of(status: str, paused: str, why: str, is_held: bool, is_active: bool) -> str:
    """The one state of a task, from the facts, first that holds (design 1.5.16, changed in 1.5.21): closed, new, paused, working (the agent is in the middle of
    a turn, even when a plan already waits for the person), waiting, no session, quiet."""
    if status == "new":
        return "new"
    if status != "open":
        return "closed"
    if paused:
        return "paused"
    if is_active:
        return "working"
    if why:
        return "waiting"
    return "quiet" if is_held else "unheld"


def task_row(root: Path, task: str, data: Optional[Dict[str, Any]], everything: bool = True) -> Optional[Dict[str, Any]]:
    """The row of one task as `list_tasks` has it (`data`: its task.json, None when it cannot be read). None: a task that is not open and `everything` is not asked."""
    if data is None:
        return {
            "task": task, "name": task_ops.name_of(task), "status": "new", "kind": "", "tier": "", "updated_at": "", "waiting": "",
            "waiting_why": "", "waiting_since": "", "waited_s": None, "session_id": "", "paused_since": "", "paused_by": "",
            "state": "broken" if tasks.damaged(root, task) else "new", "held": False, "active": False,
        }
    if data.get("status") != "open" and not everything:
        return None
    aside = paused_since(data) if data.get("status") == "open" else ""
    found = waiting(root, task, data) if data.get("status") == "open" and not aside else {"why": "", "since": ""}
    waited = waited_since(data, found["since"]) if found["why"] else None
    is_open = data.get("status") == "open"
    is_held = is_open and held(root, data)
    working = is_open and not aside and at_work(root, data, found["why"])
    row = {
        "task": task, "name": data.get("name") or task_ops.name_of(task), "title": str(data.get("title") or ""), "status": data.get("status", ""),
        "kind": data.get("kind", ""), "reviews": data.get("reviews", ""), "tier": data.get("tier", ""), "updated_at": data.get("updated_at", ""),
        "waiting": waiting_text(data, found["why"], found.get("kind", "")), "waiting_why": found["why"], "waiting_kind": found.get("kind", ""), "promoted_wait": promoted_wait(data, found["why"]), "waiting_tip": promoted_tip(data) if found["why"] == "accept" else "", "waiting_since": found["since"], "waiting_from": wait_clock(data, found["since"]) if found["why"] else "",
        "waited_s": round(waited) if waited is not None else None, "session_id": data.get("session_id", ""),
        "paused_since": aside, "paused_by": str((data.get("paused") or {}).get("by") or "") if aside else "",
        "autorun": autorun.is_live(data),  # on, or waiting for answers: the super agent's `autorun off` works in both
        "held": is_held, "active": working, "dismiss": dismiss_of(data) if is_open and not aside else "", "checks": checks_of(data, root, task),
        "state": state_of(data.get("status", ""), aside, found["why"], is_held, working),
    }
    if is_open:  # 1.9.2 (U2): the list row shows the orange triangle while a connection (or the task's items) is open to the agent; from the task.json already read, no new look
        opened = sorted(str(name) for name in (data.get(ALLOW_KEY) or {})) if isinstance(data.get(ALLOW_KEY), dict) else []
        if opened:
            row["open_conn"] = opened
        if data.get(LINKS_KEY):
            row["open_links"] = True
    if is_open and not aside:
        calls = len(held_waits(root, task, data))
        if calls:
            row["held_calls"] = calls  # 1.9.32: the one count of held calls that wait for the person, whatever else the task waits for: the shield of every place (common.js `heldCall`) reads it
    if row["state"] == "unheld":
        left = seconds_since(data.get("updated_at", ""))
        row["unheld_s"] = round(left) if left is not None else None  # how long nobody has touched it
    return row


def row_named(root: Path, name: str) -> Optional[Dict[str, Any]]:
    """The row of the task called `name` (open or closed), or None. 1.8.25: one task is read, not all of them (a task page asks this every 3 s): the folder of that name first,
    then, for a task whose name is not its folder's, every task as `list_tasks` does."""
    for task in tasks.folders(root):
        if task_ops.name_of(task) == name:
            row = task_row(root, task, tasks.read(root, task), True)
            if row is not None and row["name"] == name:
                return row
    return next((row for row in list_tasks(root, True)["tasks"] if row["name"] == name), None)


def list_tasks(root: Path, everything: bool = False, hold: bool = False) -> Dict[str, Any]:
    """`hold`: the rows are final (`task list`): a working row's wait waits for the turn to end (`hold_while_working`). The served board holds them itself, after the chat's word.
    Tasks by state (STATES): those that wait for the person first, the one that waited longest on top; then the one touched last. A folder that was never started is listed as `new`; one whose task.json is damaged, as `broken` (its status stays `new`: nothing else of it can be read).
    Every row has `state` (one of STATES), `held` and `active`; a row with no session on it has `unheld_s`."""
    rows = []
    for task in tasks.folders(root):
        row = task_row(root, task, tasks.read(root, task), everything)
        if row is not None:
            if hold:
                hold_while_working(row)
            rows.append(row)
    rows.sort(key=lambda row: row["updated_at"], reverse=True)
    rows.sort(key=lambda row: (STATES.index(row["state"]), -(row["waited_s"] or 0)))
    return {
        "tasks": rows, "open": len([row for row in rows if row["status"] == "open"]), "waiting": len([row for row in rows if row["status"] == "open" and row["state"] == "waiting"]),  # 1.9.32: the count of the board's "wait for you" (common.js `waitsForYou`): open, and the one state says waiting
        "paused": len([row for row in rows if row.get("paused_since")]),
        "promote_queue": promote_queue(root),
    }


# --- 1.9.2 (U8): one display state per task, from the two sources -------------------------------------------------
#
# A (files and hooks): `task_row`'s `state`, `waiting_why`, `waiting_since`. B (the host chat): `row["chat"]` (`state` busy / idle / input / error, `started_at` of the running turn) and `row["starting"]`.
# The board's steps (`Board.settle`, `with_ask`) bring B into the row; `Shown.decide` then looks at the result once, in one place, and puts on the row the four fields every place draws:
#   `state`          one of STATES (the order of the list), the same word in the list, the task page, Super and the digest
#   `state_why`      the reason, one of WHYS or a waiting reason (`waiting_why`): what the state says in one more word
#   `state_v`        a number that grows only when `state` or `state_why` changes (and is never lower after a restart: it starts from the time), so a page never paints an older state over a newer one
#   `working_since`  the start of the current stretch of work (the host's turn start when a turn runs), empty when the task does not work; a new turn that follows while the task stays working does not move it
# The sources can disagree for a moment at the end of a turn (the host says idle, the Stop hook's mark is not written yet, or the other way round; seconds on a slow computer). Leaving "working" is then held for HOLD_SECONDS
# unless both agree, so the state never flashes "waits" and back.

HOLD_SECONDS = 2.0  # how long one source alone may say "the turn is over" before the row follows it
CHAT_STILL = ("idle", "error", "input")  # the host says the chat runs no turn: it waits for the person, or its last turn failed
TURN_END_MARKS = ("stopped", "accept", "autorun", "cancelled")  # the marks the Stop hook leaves when a turn ends; a new turn takes them away (slowly on a busy computer)
WHYS_WORKING = ("starting", "turn", "log", "stuck")  # the reasons of the state "working": the board sent something and the agent is not seen yet / the host runs a turn / only the hook log says so / a turn that left no trace for the quiet limit
WHY_NO_SESSION = "no-session"


def stamp_seconds(stamp: Any) -> Optional[float]:
    """An ISO time (`Z` or an offset; no offset is UTC) as seconds since the epoch, or None when it cannot be read."""
    if not isinstance(stamp, str) or not stamp or len(stamp) > 64:
        return None
    try:
        when = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        return (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).timestamp()
    except (TypeError, ValueError):
        return None


def ended_with_turn(row: Dict[str, Any], chat: Dict[str, Any]) -> bool:
    """Is the row's wait a mark the Stop hook left when the turn that runs now has ended (the mark is not older than the turn)? Then the chat is about to say so, and the row does not call it answered by a turn.
    False when the turn's start is not known: the mark is then taken for one of an earlier turn (the chat's word wins, as before)."""
    if str(row.get("waiting_why") or "") not in TURN_END_MARKS:
        return False
    began, mark = stamp_seconds(chat.get("started_at")), stamp_seconds(row.get("waiting_since"))
    return began is not None and mark is not None and mark >= began


def quiet_of(root: Path, data: Dict[str, Any], started_at: Any, known: bool = False, floor: float = 0.0) -> Optional[Tuple[int, str]]:
    """`(seconds, time)` the agent has been quiet: since the later of the last write to the session log, the start of the turn that runs (S1: a task resumed after hours was "stuck" for its first minutes because the
    log was hours old) and `floor` (seconds since the epoch: when the last wait for the person ended; the agent could not write to the log while it waited for an approval). `known`: only when the turn's start is known
    (else None, never a guess)."""
    began = stamp_seconds(started_at)
    if known and began is None:
        return None
    if floor and (began is None or floor > began):
        began = floor
    age = log_age(root, data)
    if began is None:
        return age
    now = time.time()
    if age is None or now - age[0] < began:
        return max(0, int(now - began)), datetime.fromtimestamp(began, timezone.utc).isoformat()
    return age


def stuck_of(root: Path, row: Dict[str, Any], limit: int, known: bool = True, floor: float = 0.0) -> Optional[Tuple[int, str]]:
    """`(quiet seconds, since)` when the chat of this row runs a turn that has been quiet for `limit` seconds and the row waits for nothing: stuck. Not while the agent sits in `harness wait` or a subagent runs, and not
    while the task is put aside. The cheap checks come first: a turn that began less than `limit` seconds ago cannot be stuck, and nothing is read for it."""
    chat = row.get("chat") or {}
    why = str(row.get("waiting_why") or "")
    starting = row.get("starting") if isinstance(row.get("starting"), dict) else None
    if row.get("paused_since") or not chat.get("bound") or chat.get("state") != "busy" or (why and not why.startswith("go-")) or (starting and not starting.get("late")):
        return None
    began = stamp_seconds(chat.get("started_at"))
    if known and (began is None or time.time() - max(began, floor) < limit):
        return None
    data = tasks.read(root, str(row.get("task") or ""))
    if not data:
        return None
    found = quiet_of(root, data, chat.get("started_at"), known, floor)
    if found is None or found[0] < limit or waits_quietly(root, data):
        return None
    return found


def derive_state(row: Dict[str, Any]) -> Tuple[str, str]:
    """`(state, why)` worked out from the row's `state`, `waiting_why`, `starting`, `paused_since` and `chat`, whatever `state_why` says. A blocking wait (BLOCKING_WAITS) beats "working": the agent is held
    and the person has something to do (U8, mismatch 4)."""
    state, why = str(row.get("state") or ""), str(row.get("waiting_why") or "")
    if row.get("status") != "open" or state in ("closed", "new", "broken"):
        return state or str(row.get("status") or "new"), state or str(row.get("status") or "new")
    if row.get("paused_since") or state == "paused":
        return "paused", "paused"
    if state == "error":
        return "error", "error"
    if state == "working" and why in BLOCKING_WAITS:
        state = "waiting"
    if state == "working":
        chat = row.get("chat") or {}
        return "working", "starting" if row.get("starting") else "turn" if chat.get("bound") and chat.get("state") == "busy" else "log"
    if state == "waiting":
        return "waiting", why or "stopped"
    if state == "unheld":
        return "unheld", WHY_NO_SESSION
    return state or "quiet", "quiet"


def view_state(row: Dict[str, Any]) -> Tuple[str, str]:
    """`(state, why)` of a row: what `Shown.decide` put on it (`state_why`), or, for a row it has not seen (a row of `task list`, a hand-made row), `derive_state`. Every reader on the server (Super's view, the digest,
    the task page, the live topic) asks this, so they cannot differ."""
    if row.get("state_why") and row.get("state"):
        return str(row["state"]), str(row["state_why"])
    return derive_state(row)


class Shown:
    """What the board has shown for each task (memory only): the state, its reason, its version, the start of its work, and, while the sources disagree at the end of a turn, since when. One per board; every build of a row
    (the hub's, the task page's) goes through `decide`, so they all end on the same state. Thread safe."""

    def __init__(self, hold: float = HOLD_SECONDS, clock: Any = time.monotonic, wall: Any = time.time) -> None:
        self.lock = threading.Lock()
        self.hold, self.clock, self.wall = hold, clock, wall
        self.seq = int(wall() * 1000)  # a version of this run is never one of the run before
        self.tasks: Dict[str, Dict[str, Any]] = {}

    def decide(self, row: Dict[str, Any], a_work: bool, root: Optional[Path] = None, limit: int = 0) -> bool:
        """Put `state`, `state_why`, `state_v` and `working_since` on the row, after the steps that bring the chat in. `a_work`: the files and hooks said "working" before the chat was asked. `root` and `limit`: for the
        stuck check (a turn quiet for `limit` seconds). True when the row's `state` changed here. No file is read unless a turn has run `limit` seconds."""
        before = row.get("state")
        key = str(row.get("task") or "")
        state, why = derive_state(row)
        is_open = row.get("status") == "open" and not row.get("paused_since")
        chat = row.get("chat") or {}
        bound = bool(chat.get("bound"))
        busy = bound and chat.get("state") == "busy"
        now = self.clock()
        with self.lock:
            mem = self.tasks.setdefault(key, {})
            prev, held = mem.get("state"), False
            if (is_open and prev == "working" and mem.get("busy") and state in ("waiting", "quiet", "unheld") and why not in BLOCKING_WAITS and not row.get("starting")
                    and (busy or (bound and chat.get("state") in CHAT_STILL)) and a_work != busy):  # a turn the board saw running (`busy`) ends and the two sources disagree about it for a moment; a chat that was idle from the start, or a row only the files call working, is not held (1.6.105: an idle chat wins at once)
                began = mem.get("dis")
                if began is None:
                    began = mem["dis"] = now
                if now - began < self.hold:  # the end of the turn is held until both say so, or one of them has said so for HOLD_SECONDS: the row stays exactly as it was shown
                    held, state, why = True, "working", str(mem.get("why") or "turn")
                    row["state"], row["active"] = "working", True
                    hold_while_working(row)
                    if why == "stuck" and mem.get("idle"):
                        row["idle_s"], row["idle_at"] = mem["idle"]
            else:
                mem["dis"] = None
            if prev == "waiting" and state != "waiting":  # a wait for the person ended (an approval, an answer): the agent could not write to its log meanwhile, so the quiet starts again now
                mem["resumed"] = self.wall()
            if state in ("working", "quiet") and not held:
                if state == "working":
                    why = "starting" if row.get("starting") else "turn" if busy else "log"
                stuck = stuck_of(root, row, limit, True, float(mem.get("resumed") or 0.0)) if busy and not row.get("starting") and root is not None and limit > 0 else None
                if stuck:  # a turn that runs and has been quiet for the limit: working, and stuck (a chat whose hook log went quiet reads "quiet" from the files; the host says the turn runs)
                    state, why = "working", "stuck"
                    row["state"] = "working"
                    row["idle_s"], row["idle_at"] = mem["idle"] = stuck
            if state != "working" and row.get("state") == "working":  # a held call or a question while a turn runs: the person has to act
                row["state"] = state
            if (state, why) != (prev, mem.get("why")):
                self.seq += 1
                mem.update(state=state, why=why, v=self.seq)
            if state == "working":
                turn = str(chat.get("started_at") or "") if busy else ""
                if prev != "working" or not mem.get("since"):  # a new stretch of work; the same turn after a wait that held it goes on from its start
                    kept = bool(turn) and turn == mem.get("turn") and bool(mem.get("since"))
                    mem["since"] = mem["since"] if kept else turn or str((row.get("starting") or {}).get("since") or "") or utc_now()
                    mem["turn"] = turn
                elif turn and not mem.get("turn"):  # first told by the host later than the board said: the host's start is the true one if it is earlier
                    mem["turn"] = turn
                    if (stamp_seconds(turn) or 1e18) < (stamp_seconds(mem["since"]) or 0.0):
                        mem["since"] = turn
            if mem.get("dis") is None:
                mem["busy"] = busy  # what the host said when both sources were not in disagreement: during a hold it keeps the turn the board saw
            row["working_since"] = str(mem.get("since") or "") if state == "working" else ""
            row["state"], row["state_why"], row["state_v"] = state, why, mem["v"]
            if state != "working" and isinstance(row.get("active"), bool):
                row["active"] = False
            return row["state"] != before

    def pending(self, row: Dict[str, Any]) -> Optional[float]:
        """Seconds until a held end of turn is let go (None: nothing is held for this row), so the board builds the row again then."""
        with self.lock:
            began = (self.tasks.get(str(row.get("task") or "")) or {}).get("dis")
            return max(0.0, self.hold - (self.clock() - began)) if began is not None else None

    def forget(self, keep: Any) -> None:
        """Drop what is held of tasks that are not in `keep` (the full build's set of folders), so a deleted task leaves no memory."""
        with self.lock:
            for key in [name for name in self.tasks if name not in keep]:
                del self.tasks[key]
