"""What the task commands share: the refusal a command raises, clean paths, file copies, the target repositories.

A refusal raises CommandError with the reason and the next step. Files are copied, never retyped.
"""

from __future__ import annotations

import codecs
import hashlib
import os
import posixpath
import re
import shutil
import stat
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core import config, filecache, logs, messages, repo_paths, targets, tasks
from core.logs import read_lines, read_session
from core.paths import logs_dir

from .policy import POLICY_NAME


class CommandError(Exception):
    """A refused command. The message says why and what to do next."""


_state_refusal = threading.local()


def mark_state_refusal(message: str = "") -> None:
    """1.9.x: this thread has just refused something because the state had already changed (see `StateRefused`). `message`: the words of that refusal, so that only an answer that carries them counts
    (a refusal caught and dealt with inside the work, then another failure, is a failure). Empty: any answer of this call counts (a refusal re-raised from another thread, see vslink)."""
    _state_refusal.hit = True
    _state_refusal.message = message


def state_refusal_clear() -> None:
    _state_refusal.hit = False
    _state_refusal.message = ""


def state_refusal_taken(answer: str = "") -> bool:
    """Did this thread refuse a call because the state had already changed since `state_refusal_clear`? Reads and clears. Only the board's calls worked out behind the page ask (`boardacts`): the page
    then says "not applied" (a neutral line that fades) instead of "failed" (red). A refusal that is not this kind (a wrong code, a missing field, a failed write) stays a failure."""
    hit = bool(getattr(_state_refusal, "hit", False))
    message = str(getattr(_state_refusal, "message", "") or "")
    _state_refusal.hit = False
    _state_refusal.message = ""
    return hit and (not message or message == str(answer or ""))  # tied to the refusal that made the answer


class StateRefused(CommandError):
    """A refusal because the thing asked for is already so, or no longer possible: the task is paused already, closed already, no longer waits for acceptance, no turn runs to stop. For the command
    line it is a CommandError like any other; the board tells its page that the call did not apply, not that it failed."""

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        mark_state_refusal(str(args[0]) if args else "")


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, **values)


def decode_text(data: bytes) -> str:
    """Bytes of a text file a person brought: UTF-8, UTF-16 with its mark, or GB18030 (holds GBK: a Chinese Excel's plain "CSV")."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):  # as SSMS and Visual Studio may save a file
        return data.decode("utf-16", errors="replace")
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return codecs.getincrementaldecoder(encoding)().decode(data)  # not final: a view cut in mid-character is not an error
        except UnicodeDecodeError:
            pass
    return data.decode("utf-8", errors="replace")


def relative_name(raw: str, what: str = "") -> str:
    """A clean relative path inside a folder: no drive, no `..`, no leading slash. Returns it with `/`.

    `what`: the name of a message that says what the path is (`path.what` when empty).
    """
    what = say(what or "path.what")
    text = raw.strip().replace("\\", "/")
    if not text or text.startswith("/") or re.match(r"^[A-Za-z]:", text):
        raise CommandError(say("path.relative", what=what, raw=raw))
    clean = posixpath.normpath(text)
    if clean == "." or clean == ".." or clean.startswith("../"):
        raise CommandError(say("path.outside", what=what, raw=raw))
    return clean


def inside(root: Path, path: Path) -> Optional[str]:
    """`path` relative to `root` with `/`, after resolving links, or None when it is outside."""
    try:
        relative = path.resolve().relative_to(root.resolve())
    except ValueError:
        return None
    return relative.as_posix()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


SKIP_NAMES = {".git", "__pycache__", "node_modules", ".DS_Store", "Thumbs.db", "desktop.ini"}  # the tools and the file manager make these; not work, not results


def is_promote_backup(parts: List[str]) -> bool:
    """`parts`: a path inside DEV/. What promote writes there itself, `_deleted/` and `*.patch` at the top of DEV/, is not a result: it is not written to the
    repository, and it must not change what a check looked at (one list for promote and for the checks: task.dev_files and tasksnap.is_result)."""
    return bool(parts) and (parts[0] == "_deleted" or (len(parts) == 1 and parts[0].endswith(".patch")))


def policy(root: Path) -> Dict[str, Any]:
    from .policy import validate_policy

    value = config.load_policy(root, POLICY_NAME)
    validate_policy(value)
    return value


def writable(path: Path) -> None:
    try:
        path.chmod(path.stat().st_mode | stat.S_IWUSR)
    except OSError:
        pass


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        writable(path)
    path.write_text(text, encoding="utf-8")


def copy_file(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        writable(destination)
    shutil.copyfile(str(source), str(destination))


def load_targets(root: Path) -> targets.Targets:
    try:
        return targets.load(root)
    except Exception as error:
        raise CommandError(say("target.config.bad", error=error)) from error


def target_repo(found: targets.Targets, name: str) -> targets.Repo:
    try:
        return found.get(name)
    except targets.TargetError as error:
        raise CommandError(str(error)) from error


def clean_branch(branch: str) -> str:
    name = branch.strip()
    if name and not targets.valid_branch(name):
        raise CommandError(say("branch.bad", name=name))
    return name


def clean_task(root: Path, raw: str) -> str:
    """A task folder under one of the task directories, as a path relative to the repository. Empty when none is given."""
    text = raw.strip()
    if not text:
        return ""
    path = Path(text)
    path = path if path.is_absolute() else root / path
    relative = inside(root, path)
    if relative is None or not relative.startswith(tasks.TASKS_DIR + "/"):
        raise CommandError(say("task.option.bad", raw=raw, tasks_dir=tasks.TASKS_DIR))
    relative = relative.rstrip("/")
    if not path.is_dir():
        raise CommandError(say("task.folder.missing", relative=relative))
    return relative


def changed_lines(diff: List[str]) -> Tuple[int, int]:
    """(added, removed) of a unified diff given as lines. The first two lines are the file headers (`---`, `+++`); every other line that starts with `+` or `-`
    is a changed line, also a removed SQL comment (`-` + `-- layer`, which starts with `---`): it was counted as a header and left out (B66)."""
    body = diff[2:] if len(diff) >= 2 and diff[0].startswith("---") and diff[1].startswith("+++") else diff
    return sum(1 for line in body if line.startswith("+")), sum(1 for line in body if line.startswith("-"))


def copy_from_target(
    root: Path, data: Dict[str, Any], specs: List[str], target: Path, limit: int, purpose: str, notes: Optional[List[str]] = None, rebase: bool = False, record: bool = True
) -> List[Dict[str, str]]:
    """Files of target repositories as `base_ref` has them (the commit is fixed at the first read), not the working tree.
    `rebase`: the commit is fixed again, at what `base_ref` is now (after it was brought up to its remote): the way to take a file that changed on main since.

    A spec is `<repo>/<path>`: a file, or a folder (every tracked file under it). Records the repositories and the blob
    of each file in `data`, so promote can tell later whether main moved under the files it is about to write. `record` False (a copy only to read, 1.7.42): the commit of the
    repository is still fixed, so every read of the task has the same lines, but the file is not one promote looks at.
    """
    if not specs:
        return []
    found = load_targets(root)
    if not found.configured:
        raise CommandError(say("target.unset"))
    records = data.setdefault("targets", {})
    files = data.setdefault("target_files", {})
    wanted: Dict[str, Any] = {}
    pinned = set()  # repositories whose commit was fixed in this call
    for spec in specs:
        name, _, rest = spec.strip().replace("\\", "/").partition("/")
        if not name or not rest.strip("/"):
            raise CommandError(say("fetch.spec", spec=spec))
        repo = target_repo(found, name)
        relative = relative_name(rest, "path.what.in_repo")
        if name not in records or (rebase and name not in pinned):
            try:
                if notes is not None:  # the first read of this repository in the round: its base branch is brought up to the remote first
                    from . import basesync  # it needs this module

                    basesync.sync_all([repo], found.timeout, notes)
                commit = targets.ref_commit(repo, found.timeout)
            except targets.TargetError as error:
                raise CommandError(str(error)) from error
            if not commit:
                raise CommandError(say("fetch.no_branch", name=name, base_ref=repo.base_ref))
            records[name] = {"path": str(repo.path), "base_ref": repo.base_ref, "base_commit": commit}
            pinned.add(name)
        commit = records[name]["base_commit"]
        try:
            listed = targets.tracked_files(repo, commit, relative, found.timeout)
        except targets.TargetError as error:
            raise CommandError(str(error)) from error
        if not listed:
            raise CommandError(say("fetch.no_file", name=name, base_ref=repo.base_ref, commit=commit[:12], relative=relative))
        for mode, blob, path in listed:
            if mode not in targets.REGULAR_FILE_MODES:
                if path == relative:
                    raise CommandError(say("fetch.not_file", name=name, path=path))
                continue
            wanted[f"{name}/{path}"] = (repo, commit, blob, path)
    if len(wanted) > limit:
        raise CommandError(say("fetch.too_many", count=len(wanted), limit=limit))
    entries = []
    for key, (repo, commit, blob, path) in sorted(wanted.items()):
        try:
            content = targets.read_blob(repo, blob, found.timeout)
        except targets.TargetError as error:
            raise CommandError(str(error)) from error
        destination = target / repo.name / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            writable(destination)
        destination.write_bytes(content)
        entries.append({
            "path": destination.relative_to(target.parent).as_posix(),
            "source": key,
            "purpose": purpose,
            "sha256": sha256_file(destination),
            "repo": repo.name,
            "blob": blob,
            "base_commit": commit,
        })
        if record:
            files[key] = {"blob": blob, "base_commit": commit}
    return entries


def check_target_output(found: targets.Targets, name: str, label: str = "--output") -> None:
    """Every result path is `<repo>/<path in the repo>`, and not a path promote refuses."""
    repo_name, _, rest = name.partition("/")
    if repo_name not in found.repos or not rest:
        known = messages.joined(found.names()) or say("output.none_known")
        raise CommandError(say("output.repo_first", label=label, name=name, known=known))
    for pattern in found.repos[repo_name].refused_paths:
        if repo_paths.glob_regex(pattern).match(rest):
            raise CommandError(say("output.refused", label=label, name=name, repo=repo_name, pattern=pattern))


def shown(result: Dict[str, Any]) -> Dict[str, Any]:
    """The plan as the CLI prints it, for the agent: each file once, with its line counts but without the diff.

    The person sees the diff on the approval screen (`approve-promote`) and in the backup patch; a copy here only costs the agent tokens.
    The per-repository copies in `repos` are for the run.
    """
    out = dict(result)
    if "files" in out:
        out["files"] = [{key: value for key, value in item.items() if key not in ("diff", "source")} for item in out["files"]]
    if "repos" in out:
        out["repos"] = [{key: value for key, value in repo.items() if key != "files"} for repo in out["repos"]]
    return out


REPORTS_DIR = ".workspace/reports"
TASK_REPORTS_DIR = REPORTS_DIR + "/tasks"  # one folder per task: report.md and report.html
REPORT_MD = "report.md"
REPORT_HTML = "report.html"
REPLACE_TRIES = 10
REPLACE_WAIT = 0.05


def task_report_file(root: Path, name: str, file_name: str) -> Path:
    """Where a report of the task `name` goes. The file of before (reports/task-<name>.*, all tasks in one folder) is removed."""
    old = root / REPORTS_DIR / f"task-{name}{Path(file_name).suffix}"
    try:
        if old.is_file():
            writable(old)
            old.unlink()
    except OSError:
        pass
    return root / TASK_REPORTS_DIR / name / file_name


def replace_text(path: Path, text: str) -> None:
    """Write over the file in one step: a browser that loads the page again never gets half of it.

    On Windows the step is refused while another program reads the file, so it is tried a few times. When it is still
    refused, the file of before stays as it is and the OSError goes to the caller.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    half = path.with_name(path.name + ".tmp")
    half.write_text(text, encoding="utf-8")
    for left in range(REPLACE_TRIES - 1, -1, -1):
        try:
            os.replace(half, path)
            return
        except OSError:
            if not left:
                try:
                    half.unlink()
                except OSError:
                    pass
                raise
            time.sleep(REPLACE_WAIT)


LOG_ROWS = 40


REASON_CHARS = 100


def cut(text: str, limit: int) -> str:
    one_line = " ".join(str(text).split())
    return one_line if len(one_line) <= limit else one_line[:limit] + "…"


def cell(text: str) -> str:
    return cut(text, REASON_CHARS).replace("|", "\\|")


def _session_ends(folder: Path) -> List[Tuple[float, str, Path, Any, str]]:
    """Each log of the folder: (modification time, name, path, the session its first row names as the caller, the time of its last row)."""
    try:
        entries = list(os.scandir(folder))  # one listing: on Windows its stat comes with it
    except OSError:
        return []
    found = []
    for entry in entries:
        if not entry.name.endswith(".jsonl"):
            continue
        try:
            if not entry.is_file():
                continue
            info = entry.stat()
        except OSError:
            continue
        first, last = logs.ends(Path(entry.path), info)
        found.append((info.st_mtime, entry.name, Path(entry.path), first.get("parent_session_id"), str(last.get("at", ""))))
    return found


def child_sessions(root: Path, surface: str, session_id: str, since: str) -> List[Dict[str, Any]]:
    """SDK engine: a subagent runs in a session of its own. Those logs name the session that called them, in their first row.
    A log is picked by its first and last row (`logs.ends`, kept while the file does not change); only a child is read whole. Oldest first, as `session_files` lists them."""
    if surface in ("", ".", "..") or Path(surface).name != surface:
        return []
    folder = logs_dir(root) / surface
    # 1.8.x: in one board pass the folder is listed (and the ends of its logs read) once for all the tasks; outside a pass every call lists it again
    logged = filecache.dir_held(folder, lambda: _session_ends(folder))  # the board that keeps (1.9.x): one check of the folder, not one of each log; else once in a pass, as before
    picked = [(mtime, name, path) for mtime, name, path, parent, last_at in logged if name[:-len(".jsonl")] != session_id and parent == session_id and last_at >= since]
    have = {name for _mtime, name, _path in picked} | {entry[1] for entry in logged}
    for name, path in logs.task_copies(root, surface).items():  # 1.9.8: a child whose runtime log the cleanup deleted is read from the copy its task kept
        if name in have:
            continue
        try:
            info = path.stat()
            first, last = logs.ends(path, info)
        except OSError:
            continue
        if name[:-len(".jsonl")] != session_id and first.get("parent_session_id") == session_id and str(last.get("at", "")) >= since:
            picked.append((info.st_mtime, name, path))
    found: List[Dict[str, Any]] = []
    for _at, _name, path in sorted(picked):
        rows = read_lines(path)
        if rows:
            found.append({"session_id": path.stem, "rows": rows})
    return found


HELD_DECISIONS = ("outbox", "human")  # what the gate decides for a call that waits for the person: approve it on the board, or run it yourself


def is_held(row: Dict[str, Any]) -> bool:
    """A hook-log line of a call that waits for the person (the gate said no for now), not one that was refused (C12 RB-N6, RC-4). The report, the Gate blocks and the Agent actions tab count the two apart."""
    if row.get("decision") == "deny" and row.get("kind") in ("git-approval", "terminal-approval"):
        return True  # 1.9.4: a git change or a command a rule holds that waits for the person is a held call, as an outside call is
    return row.get("decision") == "deny" and isinstance(row.get("external"), dict) and row["external"].get("decision") in HELD_DECISIONS


def log_section(root: Path, data: Dict[str, Any]) -> List[str]:
    session_id, surface = data.get("session_id", ""), data.get("surface", "vscode")
    rows = read_session(root, surface, session_id)
    lines = ["", say("log.section.title", session_id=session_id), ""]
    if not rows:
        return lines + [say("log.section.none")]
    checkers = {row["agent_type"] for row in rows if row.get("checker_agent") and row.get("agent_type")}  # the harness's own checks: their sessions are none of the agent's subagents
    children = [child for child in child_sessions(root, surface, session_id, data["created_at"]) if child["rows"][0].get("agent_type") not in checkers]
    every = rows + [row for child in children for row in child["rows"]]
    since = data["created_at"]
    window = [row for row in every if row.get("at", "") >= since]
    counted = {
        "calls": len(window),
        "deny": sum(1 for row in window if row.get("decision") == "deny" and not is_held(row)),
        "held": sum(1 for row in window if is_held(row)),
        "ask": sum(1 for row in window if row.get("decision") == "ask"),
        "block": sum(1 for row in window if row.get("decision") == "block"),
        "subagent": sum(1 for row in window if row.get("event") == "SubagentStart" and not row.get("checker_agent")),
    }
    items = [say("log.count.item", name=say(f"log.count.{name}"), number=number) for name, number in counted.items()]
    lines.append(say("log.count.line", counts=say("list.comma.wide").join(items)))
    if children:
        lines.append(say("log.children", count=len(children)))
    refusals = [row for row in window if row.get("decision") in ("deny", "ask", "block")]
    if not refusals:
        return lines + ["", say("log.refusals.none")]
    lines += ["", say("log.refusals.title"), "", say("log.refusals.header"), "| --- | --- | --- | --- | --- | --- | --- |"]
    for row in refusals[:LOG_ROWS]:
        target = row.get("target") or {}
        about = messages.joined(target.get("paths", [])) or target.get("command", "")
        lines.append(
            f"| {row.get('at', '')[11:19]} | {row.get('event', '')} | {row.get('tool_name', '') or '-'} | {'held' if is_held(row) else row.get('decision', '')}"
            f" | {row.get('judge', '')}:{','.join(row.get('by') or [])} | {cell(row.get('reason', ''))} | {cell(about) or '-'} |"
        )
    if len(refusals) > LOG_ROWS:
        lines.append(say("log.refusals.more", count=len(refusals) - LOG_ROWS))
    return lines


PAIRED_EVENTS = re.compile(r"^(.+): (on|off|agent|person)$")  # the notes `allow-env`, `link` and `test-runner` write: a name, a colon and a state


SKILL_TEXT = re.compile(r"^(?P<title>.{0,80}?: )?(?:/harness-[a-z-]+\b|Use the skill harness-[a-z-]+: read `|This task is made from the board\. Use the skill harness-)", re.S)
BOARD_PLACE = re.compile(r"^([a-z_]+): history \d+, reread \d+, lines \d+/\d+$")


def plain_detail(what: str, detail: str) -> Tuple[str, str]:
    """(1.9.5, U-f) The key of a Task Record row (when it is not the plain `event.<what>`) and its detail with no engine words and no command text: the pause of Off work says so instead of
    `offwork`, a message that opened a chat with a skill says what it did ("went on in a new chat") instead of the command, and the board's own pick of a chat says its reason in words."""
    if what == "pause" and detail == "offwork":
        return "event.pause.offwork", ""
    if what in ("new-chat", "send", "go", "create", "say") and SKILL_TEXT.match(detail):
        title = (SKILL_TEXT.match(detail).group("title") or "").rstrip(": ").strip()
        words = say("event.detail.newchat" if what in ("new-chat", "create") else "event.detail.goon")
        return f"event.{what}", (title + " · " if title and title != "-" else "") + words
    if what.startswith("board-") and BOARD_PLACE.match(detail):
        return f"event.{what}", say("event.detail.reason", reason=BOARD_PLACE.match(detail).group(1).replace("_", " "), numbers=detail.split(": ", 1)[1])
    return f"event.{what}", detail


def plain_event(what: str, detail: str, facts: Optional[Dict[str, Any]] = None) -> Tuple[str, str]:
    """The key of the line of the Task Record and its detail in words a person reads (1.7.38, F3 U5): `allow-env`, `link` and `test-runner` wrote `name: state`, and the page showed that with the internal word as its label.
    Now the state is in the label and only the name stays in the detail; the linked items, which are not a connection, have their own label. `approve-call` says in its label whether the call was approved alone or in
    a batch (`facts["batch"]`, the number of calls approved together). Anything else is left as it was."""
    if what == "approve-call":
        return ("event.approve-call.batch" if int((facts or {}).get("batch") or 0) > 1 else "event.approve-call"), str((facts or {}).get("code") or detail.split(":", 1)[0])
    found = PAIRED_EVENTS.match(detail) if what in ("allow-env", "link", "test-runner") else None
    if not found:
        return f"event.{what}", detail
    name, state = found.group(1), found.group(2)
    if what == "allow-env" and name == "links":  # tasklife.LINKS: the items the task is linked to, not a connection
        return f"event.allow-env.links.{state}", ""
    return f"event.{what}.{state}", name
