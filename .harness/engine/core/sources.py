"""Event sources: what a tool pack can look at (`sources` of toolpack.json), the watch list of the knowledge base (`company/tools/watch.json`) and one round of looking.

A source is one read-only command of the pack, usually with a query file (without one, the names of the row are arguments of the command: `{names}`). The board fills the query with the names of a watch row, has the gate judge the command (`watches.judge`: one read of
one listed system), runs it with the connection's saved identity and reads one JSON array from the output. This module writes only the filled query file: what was seen is the
caller's `state` (`advance`), and it opens no task.

What differs between sources comes from the declaration: `own` (each connection of its type is a row by itself), `watch` (its own switch, hours and pace; without it those of `events.json`),
`kinds` (what an object may be, and the task for each) and `follow` (the command that reads one thing, `look_at`).

Two kinds of source (`answers`): `events` (the default) returns what went wrong, for the watch list (`look`); `status` returns how each named object did in a period, for whoever asks
(`status`). Everything up to the output is one way for both (`_ask`).
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple

from . import config, connections, redact, skillcheck, targets, tasks, toolpacks, watches
from .paths import runtime_dir

POLICY = "events"
WATCH_FILE = Path("tools") / "watch.json"
RUN_KEYS = ("id", "name", "at", "step", "message")

DEFAULTS = {  # the shipped policies/events.json, for a value that is missing or bad (a test keeps the two the same)
    "on": False,
    "from": "22:00",
    "to": "08:00",
    "every_seconds": 300,
    "source_fail_red": 3,
    "tasks_per_day": 3,
    "at_once": 2,
    "run_minutes": 60,
    "refusals": 5,
    "list_keep": 200,
    "seen_keep": 500,
    "follow_every_seconds": 3600,
    "follow_days": 3,
}
_WAIT_MAX = int(threading.TIMEOUT_MAX)  # a time is the person's to choose: its only ceiling is what Python can wait
RANGES = {  # `seen_keep` starts at the largest `limit` of a source: a run the query still returns must stay known
    "every_seconds": (1, _WAIT_MAX), "source_fail_red": (1, 100), "tasks_per_day": (0, 100), "at_once": (1, 10), "run_minutes": (1, _WAIT_MAX // 60), "refusals": (1, 100),
    "list_keep": (1, 10000), "seen_keep": (200, 10000),
    "follow_every_seconds": (1, _WAIT_MAX), "follow_days": (1, _WAIT_MAX // 86400),
}

SOURCE_KEY = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
SOURCE_NAME = re.compile(r"^[a-z][a-z0-9]{1,30}/[a-z][a-z0-9-]{1,30}$")
SPEC_KEYS = ("label", "about", "answers", "type", "query", "command", "limit", "kind", "playbooks", "own", "names_arg", "follow", "watch", "kinds")
TASK_KEYS = ("kind", "playbooks")  # the task that looks into what the source found: a source of `events` has them; one of `status` may
ANSWERS = {"events": {"names", "limit"}, "status": {"names", "limit", "minutes"}}  # the kind of answer, and the holes its query may have
RESULTS = ("succeeded", "failed", "canceled", "running", "not_run", "missing", "unknown")  # how an object did; `missing`: the server does not have it; `unknown`: never taken for good
LIMIT_MAX = 200
NAMES_MAX = 50
NAME_CHARS = 128
DETAIL_CHARS = 300
MESSAGE_CHARS = 1000
_HOLE = re.compile(r"\{(\w+)\}")
_QUERY_HOLE = re.compile(r"\{(names|limit|minutes)\}")
_SHELL = "$`\n\r|<>;&"
_NOT_IN_NAMES = ("Cc", "Cs", "Zl", "Zp")  # control characters, lone surrogates, line and paragraph separators
_NOT_FIELDS = ("file", "auth", "conn")
_NOT_IN_ARGUMENT = "\"'\\$`%!<>|;&"  # a name that goes into a command line holds none of these, and no control character: no quoting is tried
_KIND_KEY = re.compile(r"^[a-z][a-z0-9-]{0,30}$")
_NAMES_ARG = re.compile(r"^--?[a-z][a-z0-9-]{0,30}$")
_REF = re.compile(r"[0-9]{1,18}")
_OCCURRENCE = re.compile(r"[A-Za-z0-9_-]{1,128}")
_OF_VALUE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")  # whatever a pack's pattern allows, only this goes into a command
NOTE_CHARS = 80


def settings(root: Path) -> Dict[str, Any]:
    """`policies/events.json` with this computer's `events.override.json`. A value that is missing, of the wrong type or out of range is the shipped one."""
    found = config.policy_or_empty(root, POLICY)
    out: Dict[str, Any] = {"on": found.get("on") is True}
    for key, (low, high) in RANGES.items():
        value = found.get(key)
        out[key] = value if isinstance(value, int) and not isinstance(value, bool) and low <= value <= high else DEFAULTS[key]
    hours = (found.get("from"), found.get("to"))
    out["from"], out["to"] = hours if all(clock_ok(one) for one in hours) else (DEFAULTS["from"], DEFAULTS["to"])  # both or neither: one alone would make other hours than anybody chose
    return out


def watch_of(root: Path, source: str, spec: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """`{"on", "from", "to", "every_seconds"}` of a source. One with `watch` has its own, off until this computer's `events.override.json` says on (`sources`); any other has the shared ones.
    `spec`: what `declared` says of the source, when the caller has it ({} for a source nobody declares)."""
    shared = settings(root)
    if spec is None:
        spec = declared(root).get(source)
    watch = (spec or {}).get("watch")
    if not isinstance(watch, dict):
        return {key: shared[key] for key in ("on", "from", "to", "every_seconds")}
    kept = config.policy_or_empty(root, POLICY).get("sources")
    mine = kept.get(source) if isinstance(kept, dict) else None
    mine = mine if isinstance(mine, dict) else {}
    hours_of = (mine.get("from"), mine.get("to"))
    begin, end = hours_of if all(clock_ok(one) for one in hours_of) else (watch["from"], watch["to"])
    every = mine.get("every_seconds")
    low, high = RANGES["every_seconds"]
    every = every if isinstance(every, int) and not isinstance(every, bool) and low <= every <= high else watch["every_seconds"]
    return {"on": mine.get("on") is True, "from": begin, "to": end, "every_seconds": every}


def any_on(root: Path) -> bool:
    """Is any source watched: the shared switch, or the own switch of a source with `watch`."""
    if settings(root)["on"]:
        return True
    return any("watch" in spec and watch_of(root, source, spec)["on"] for source, spec in declared(root).items())


def clock_ok(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"([01][0-9]|2[0-3]):[0-5][0-9]", value) is not None


class Hours(NamedTuple):
    """The watch hours at one moment, by this computer's clock."""

    open: bool
    day: str  # the date the latest hours began: what "today" and the day's limits mean, so that a night is one day
    since: float  # when they began; 0 when the hours are the whole day
    until: float  # when they end (or ended)
    change: float  # when they open or close next


def hours(found: Dict[str, Any], now: float) -> Hours:
    """`from` equal to `to` is the whole day, which begins at midnight."""
    moment = datetime.fromtimestamp(now)
    begin, end = (timedelta(hours=int(found[key][:2]), minutes=int(found[key][3:])) for key in ("from", "to"))
    midnight = moment.replace(hour=0, minute=0, second=0, microsecond=0)
    one = timedelta(days=1)
    if begin == end:
        after = (midnight + one).timestamp()
        return Hours(True, midnight.date().isoformat(), 0.0, after, after)
    first = midnight + begin if midnight + begin <= moment else midnight - one + begin
    last = datetime.combine(first.date(), datetime.min.time()) + end + (one if end < begin else timedelta(0))
    is_open = moment < last
    return Hours(is_open, first.date().isoformat(), first.timestamp(), last.timestamp(), (last if is_open else first + one).timestamp())


# -- the sources a pack brings ----------------------------------------------------------------------------------------


def _skill_pages(folder: Path) -> Dict[str, Path]:
    return {one.name: one / "SKILL.md" for one in toolpacks._skills(folder) if (one / "SKILL.md").is_file()}  # noqa: SLF001


def _query_path(folder: Path, raw: Any) -> Optional[Path]:
    path = toolpacks._inside(folder, raw) if isinstance(raw, str) else None  # noqa: SLF001
    try:
        if path is None or not path.is_file() or folder.resolve() not in path.resolve().parents:  # a link may not lead out of the pack
            return None
    except OSError:
        return None
    return path


def _commands_ok(listed: Any) -> bool:
    """A list of read commands whose only holes are `{conn}` and `{ref}`."""
    return isinstance(listed, list) and bool(listed) and all(
        isinstance(one, str) and one.strip() and not any(mark in one for mark in _SHELL) and set(_HOLE.findall(one)) <= {"conn", "ref"} for one in listed)


def _watch_ok(watch: Any) -> bool:
    if not isinstance(watch, dict) or set(watch) != {"from", "to", "every_seconds"}:
        return False
    every = watch["every_seconds"]
    low, high = RANGES["every_seconds"]
    return clock_ok(watch["from"]) and clock_ok(watch["to"]) and isinstance(every, int) and not isinstance(every, bool) and low <= every <= high


def _pattern_ok(pattern: Any) -> bool:
    try:
        return isinstance(pattern, str) and bool(pattern) and re.compile(pattern) is not None
    except re.error:
        return False


def _follow_ok(follow: Any) -> bool:
    if not isinstance(follow, dict) or set(follow) - {"command", "of", "look", "names"}:
        return False
    command, of, look = follow.get("command"), follow.get("of"), follow.get("look", {})
    if not isinstance(command, str) or "{of}" not in command or "{file}" in command or any(mark in command for mark in _SHELL):
        return False
    if not isinstance(of, dict) or not of or not all(_KIND_KEY.fullmatch(str(what)) and _pattern_ok(pattern) for what, pattern in of.items()):
        return False
    names = follow.get("names", {})  # what each form is called on the screen: "Ticket 300118"
    if not isinstance(names, dict) or set(names) - set(of) or not all(isinstance(one, str) and one.strip() for one in names.values()):
        return False
    return isinstance(look, dict) and set(look) <= set(of) and all(_commands_ok(listed) for listed in look.values())


def _kind_ok(key: str, one: Any, skills: Dict[str, Path]) -> bool:
    if not _KIND_KEY.fullmatch(key) or not isinstance(one, dict) or set(one) - {"label", "says", "many", "shows", "icon", "kind", "playbooks", "ask", "goal", "follow"}:
        return False
    if not all(isinstance(one.get(field), str) and one[field].strip() for field in ("label", "goal")) or not all(isinstance(one.get(field, ""), str) for field in ("says", "icon", "many", "shows", "follow")):
        return False
    if set(_HOLE.findall(one.get("many", ""))) - {"n"} or set(_HOLE.findall(one.get("shows", ""))) - {"note"}:
        return False
    playbooks = one.get("playbooks")
    return one.get("kind") in tasks.KINDS and isinstance(playbooks, list) and bool(playbooks) and all(isinstance(each, str) and each in skills for each in playbooks) and _commands_ok(one.get("ask"))


def _source_problems(folder: Path, name: str, key: str, spec: Any) -> List[str]:
    where = f"sources.{key}"
    say = toolpacks.say
    if not SOURCE_KEY.fullmatch(key):
        return [say("sources.bad.key", where=where)]
    if not isinstance(spec, dict):
        return [say("sources.bad.object", where=where)]
    out = [say("sources.bad.unknown", where=where, key=one) for one in spec if one not in SPEC_KEYS]
    answers = spec.get("answers", "events")
    if not isinstance(answers, str) or answers not in ANSWERS:
        return [*out, say("sources.bad.answers", where=where, known=", ".join(ANSWERS))]
    allowed = ANSWERS[answers]
    for field in ("label", "type"):
        if not isinstance(spec.get(field), str) or not spec[field].strip():
            out.append(say("sources.bad.text", where=where, key=field))
    if not isinstance(spec.get("about", ""), str):  # what it watches, in one sentence, while its switch is off
        out.append(say("sources.bad.text", where=where, key="about"))
    command = spec.get("command")
    if "query" in spec:
        path = _query_path(folder, spec.get("query"))
        if path is None:
            out.append(say("sources.bad.query", where=where))
        else:
            try:
                holes = set(_HOLE.findall(path.read_text(encoding="utf-8-sig")))
            except (OSError, ValueError):
                holes = None
            if holes is None:
                out.append(say("sources.bad.query", where=where))
            elif holes - allowed:
                out.append(say("sources.bad.holes", where=where, holes=", ".join(sorted(holes - allowed)), known=", ".join(sorted(allowed))))
        if not isinstance(command, str) or "{file}" not in command or any(mark in command for mark in _SHELL):
            out.append(say("sources.bad.command", where=where))
    elif not isinstance(command, str) or not command.strip() or "{file}" in command or "{of}" in command or any(mark in command for mark in _SHELL):
        out.append(say("sources.bad.command.bare", where=where))
    elif "{names}" in command and not _NAMES_ARG.fullmatch(str(spec.get("names_arg") or "")):
        out.append(say("sources.bad.names_arg", where=where))
    if not isinstance(spec.get("own", False), bool):
        out.append(say("sources.bad.own", where=where))
    if "watch" in spec and not _watch_ok(spec["watch"]):
        out.append(say("sources.bad.watch", where=where))
    if "follow" in spec and not _follow_ok(spec["follow"]):
        out.append(say("sources.bad.follow", where=where))
    limit = spec.get("limit")
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= LIMIT_MAX:
        out.append(say("sources.bad.limit", where=where, high=LIMIT_MAX))
    if "kinds" in spec:
        kinds, skills = spec["kinds"], _skill_pages(folder)
        if answers != "events" or any(one in spec for one in TASK_KEYS) or not isinstance(kinds, dict) or not kinds or not all(_kind_ok(str(what), one, skills) for what, one in kinds.items()):
            out.append(say("sources.bad.kinds", where=where, name=name))
        return out
    if answers != "events" and not any(one in spec for one in TASK_KEYS):
        return out
    if spec.get("kind") not in tasks.KINDS:
        out.append(say("sources.bad.kind", where=where, known=", ".join(tasks.KINDS)))
    playbooks = spec.get("playbooks")
    skills = _skill_pages(folder)
    if not isinstance(playbooks, list) or not playbooks or not all(isinstance(one, str) and one in skills for one in playbooks):
        out.append(say("sources.bad.playbooks", where=where, name=name))
    return out


def problems_of(folder: Path, found: Dict[str, Any]) -> List[str]:
    """What is wrong in `sources` of a manifest; empty when the pack has none."""
    listed = found.get("sources")
    if listed is None:
        return []
    if not isinstance(listed, dict):
        return [toolpacks.say("sources.bad.all")]
    name = str(found.get("name") or "")
    return [problem for key, spec in listed.items() for problem in _source_problems(Path(folder), name, str(key), spec)]


def declared(root: Path) -> Dict[str, Dict[str, Any]]:
    """`{"pack/key": spec}` of the packs that are on, each with `pack`, `query_path` (when it has a query) and `playbook_notes` (skill -> its one-line description). A source with a problem is left out."""
    out: Dict[str, Dict[str, Any]] = {}
    for name, item in toolpacks.active(root).items():
        listed = item["manifest"].get("sources")
        if not isinstance(listed, dict):
            continue
        folder = item["folder"]
        for key, spec in listed.items():
            if _source_problems(folder, name, str(key), spec):
                continue
            pages = _skill_pages(folder)
            notes: Dict[str, str] = {}
            named = [each for one in (spec.get("kinds") or {}).values() for each in one["playbooks"]] or spec.get("playbooks") or []
            for skill in named:
                try:
                    fields = skillcheck.frontmatter(pages[skill].read_text(encoding="utf-8-sig"))[0]
                except (OSError, ValueError):
                    fields = {}
                notes[skill] = " ".join(str(fields.get("description") or "").split())
            path = {"query_path": str(_query_path(folder, spec["query"]).resolve())} if "query" in spec else {}
            out[f"{name}/{key}"] = dict(spec, pack=name, playbook_notes=notes, **path)
    return out


# -- the watch list ---------------------------------------------------------------------------------------------------


def _name_ok(name: Any) -> bool:
    return isinstance(name, str) and 0 < len(name) <= NAME_CHARS and not any(unicodedata.category(char) in _NOT_IN_NAMES for char in name)


def _argument_ok(name: str) -> bool:
    return _name_ok(name) and not any(mark in name for mark in _NOT_IN_ARGUMENT)


def _watch_list(root: Path) -> Tuple[List[Any], bool]:
    """(the entries of `company/tools/watch.json`, whether the file is there and cannot be read)."""
    company = targets.company_folder(root)
    if company is None:
        return [], False
    path = company / WATCH_FILE
    if not path.is_file():
        return [], False
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        listed = data.get("watch", [])
        if not isinstance(listed, list):
            raise ValueError("watch")
    except (OSError, ValueError, AttributeError, RecursionError):
        return [], True
    return listed, False


def watch_rows(root: Path) -> List[Dict[str, Any]]:
    """The rows of `company/tools/watch.json`, read at every call, and one for each connection of an `own` source that no line names (a line for it only adds `names` and `domain`).
    A row that is wrong has `ok` False and `why`; a file that cannot be read is one such row."""
    listed, bad = _watch_list(root)
    found = declared(root)
    own = {source: spec for source, spec in found.items() if spec.get("own") is True}
    out: List[Dict[str, Any]] = [{"key": "watch.json", "source": "", "connection": "", "env": "", "names": [], "domain": "", "ok": False, "why": "sources.file_bad"}] if bad else []
    if not listed and not own:
        return out
    from . import domainskills

    try:
        servers = connections.listed(root)
    except Exception:  # noqa: BLE001 - `ready` then says there is no such connection
        servers = {}
    domains = domainskills.domains(root)
    seen = set()
    named = set()
    for number, item in enumerate(listed, 1):
        item = item if isinstance(item, dict) else {}
        source = item.get("source") if isinstance(item.get("source"), str) else ""
        connection = item.get("connection") if isinstance(item.get("connection"), str) else ""
        names = item.get("names", [] if source in own else None)
        domain = item.get("domain")
        key = f"{source}|{connection}" if source and connection else f"row-{number}"
        spec = found.get(source) or {}
        fits = _argument_ok if spec and "query_path" not in spec else _name_ok
        why = ""
        if not SOURCE_NAME.fullmatch(source) or not connections.ALIAS.fullmatch(connection):
            why = "sources.row.form"
        elif not isinstance(names, list) or not (0 if source in own else 1) <= len(names) <= NAMES_MAX or not all(isinstance(one, str) and fits(one) for one in names):
            why = "sources.row.names"
        elif key in seen:
            why = "sources.row.twice"
        if not why:
            seen.add(key)  # a row that is wrong does not take the place of a right one
        named.add(key)
        server = servers.get(connection) or {}
        out.append({"key": key, "source": source, "connection": connection, "env": str(server.get("env") or ""), "names": [] if why else list(names),
                    "domain": (domainskills.find(domains, domain) or "") if isinstance(domain, str) and domain else "", "ok": not why, "why": why})
    for source, spec in own.items():
        for connection, server in servers.items():
            key = f"{source}|{connection}"
            if str(server.get("type")) == spec["type"] and key not in named and connections.ALIAS.fullmatch(connection):
                out.append({"key": key, "source": source, "connection": connection, "env": str(server.get("env") or ""), "names": [], "domain": "", "ok": True, "why": ""})
    return out


# -- one round --------------------------------------------------------------------------------------------------------


def _holes(kind: Dict[str, Any], server: Dict[str, Any], template: str) -> Tuple[str, List[str]]:
    """The way in's arguments of this connection, and every hole the command and they have."""
    modes = kind.get("auth") or {}
    auth = modes.get(server.get("auth") or next(iter(modes), "")) or {}
    args = str(auth.get("args") or "")
    return args, _HOLE.findall(template) + _HOLE.findall(args)


def _values(kind: Dict[str, Any], server: Dict[str, Any], identity: Dict[str, str], alias: str) -> Dict[str, str]:
    """What the holes of a command take, as `connections.command` gives them (not quoted yet)."""
    fields = {field: (server.get(field) if server.get(field) not in (None, "") else spec.get("default", "")) for field, spec in (kind.get("fields") or {}).items() if isinstance(spec, dict)}
    return {key: str(value) for key, value in {**fields, "account": identity.get("account", ""), "keyfile": identity.get("keyfile", ""), "conn": alias}.items()}


def _prepare(root: Path, row: Dict[str, Any], answers: str = "events", follow: bool = False) -> Tuple[str, str, Dict[str, Any]]:
    """(why-not key or "", what is missing, the source and the connection of a ready row). `answers`: the kind of source the caller can read."""
    if not row.get("ok", True):
        return str(row.get("why") or "sources.row.form"), "", {}
    spec = declared(root).get(row["source"])
    if spec is None:
        return "sources.no_source", row["source"], {}
    if spec.get("answers", "events") != answers:
        return "sources.wrong_answers", row["source"], {}
    alias = row["connection"]
    try:
        server = connections.listed(root).get(alias)
        kind = connections.types(root).get(str(server.get("type"))) if server else None
        identity = connections.identity_of(connections.read_env(root), alias, kind, server) if server and kind else {}
        how = connections.delivery(kind, server)["identity"] if server and kind else ""
    except Exception as error:  # noqa: BLE001 - a connection that cannot be read is no connection
        return "sources.no_connection", type(error).__name__, {}
    if not server:
        return "sources.no_connection", alias, {}
    if str(server.get("type")) != spec["type"] or not kind:
        return "sources.wrong_type", spec["type"], {}
    if follow and "follow" not in spec:
        return "sources.of", row["source"], {}
    _args, holes = _holes(kind, server, spec["follow"]["command"] if follow else spec["command"])
    values = _values(kind, server, identity, alias)
    ours = _NOT_FIELDS + (("of",) if follow else () if "query_path" in spec else ("names",))  # the holes the board fills itself
    missing = sorted({hole for hole in holes if hole not in ours and not values.get(hole)})
    if missing:
        return "sources.field_missing", ", ".join(missing), {}
    if how != "tool" and identity.get("account") and not (identity.get("password") or identity.get("keyfile") or identity.get("token")):
        return "sources.no_password", alias, {}
    return "", "", {"spec": spec, "server": server, "kind": kind, "identity": identity}


def ready(root: Path, row: Dict[str, Any], answers: str = "events") -> Tuple[bool, str]:
    """Can this row be looked at? (True, "") or (False, message key)."""
    why, _detail, _found = _prepare(root, row, answers)
    return not why, why


def fill(spec: Dict[str, Any], row: Dict[str, Any], folder: Path, minutes: int = 0, of: str = "") -> Tuple[str, Optional[Path]]:
    """Write the query of this row into `folder` (one file a row) and give (the command, the file; None for a source without a query). `of`: the command of `follow` for that one thing instead.
    `row` also carries `server`, `kind` and `identity` of its connection."""
    folder.mkdir(parents=True, exist_ok=True)
    path = None
    template = spec["follow"]["command"] if of else spec["command"]
    if not of and "query_path" in spec:
        values = {"names": ", ".join("N'%s'" % name.replace("'", "''") for name in row["names"]), "limit": str(int(spec["limit"])), "minutes": str(int(minutes))}
        query = _QUERY_HOLE.sub(lambda found: values[found.group(1)], Path(spec["query_path"]).read_text(encoding="utf-8-sig"))  # one pass: a name is never read as a hole
        key = str(row["key"])
        slug = re.sub(r"[^a-z0-9]+", "-", key.lower()).strip("-")[:60]
        path = folder.resolve() / f"{slug}-{hashlib.sha1(key.encode('utf-8')).hexdigest()[:8]}.sql"
        if '"' in str(path):
            raise ValueError("a quote in the path")
        path.write_text(query, encoding="utf-8" if all(ord(char) < 128 for char in query) else "utf-8-sig")  # the mark tells a Windows sqlcmd it is UTF-8

    kind, server = row["kind"], row["server"]
    quoted = {key: connections._quote(value) for key, value in _values(kind, server, row.get("identity") or {}, row["connection"]).items()}  # noqa: SLF001
    args, _all = _holes(kind, server, template)
    quoted["auth"] = connections._fill(args, quoted)  # noqa: SLF001
    quoted["file"] = "\0"  # put in last: the path is not to be cut at its spaces
    listed = ""
    if of:
        quoted["of"] = of
    elif "query_path" not in spec:
        if not all(_argument_ok(name) for name in row["names"]):
            raise ValueError("a name that cannot be an argument")
        listed = "".join(f' {spec.get("names_arg", "")} "{name}"' for name in row["names"])
        quoted["names"] = "\1"  # put in last, as the path is
    template = template.replace('"{file}"', "{file}").replace("'{file}'", "{file}")
    command = " ".join(connections._fill(template, quoted).split())  # noqa: SLF001
    return command.replace("\0", f'"{path}"').replace("\1", listed), path


def _text(value: Any) -> str:
    """The server's text as it can be written to a file: half of a surrogate pair becomes `?`."""
    return str(value).encode("utf-8", "replace").decode("utf-8")


def _age(ident: str) -> Tuple[int, int, str]:
    """Sorts ids from old to new: numbers by size, without reading them as one."""
    return (0, len(ident), ident) if ident.isdecimal() else (1, 0, ident)


def _objects(output: str, names: Optional[List[str]]) -> Tuple[str, List[Tuple[str, Dict[str, Any]]], int]:
    """(why-not key, the listed name and the object of each, how many were dropped). Only `\\r` and `\\n` are taken out: the program breaks long lines where it likes.
    `names` None: the answer is not filtered by names; each object keeps its own."""
    text = output.replace("\r", "").replace("\n", "")
    if len(text) > watches.OUTPUT_CAP:
        return "sources.too_big", [], 0
    if not text.strip():
        return "sources.empty", [], 0
    try:
        listed = json.loads(text)
    except (ValueError, RecursionError):
        return "sources.not_json", [], 0
    if not isinstance(listed, list):
        return "sources.not_json", [], 0
    wanted = None if names is None else {name.casefold(): name for name in names}
    found = []
    for item in listed:
        name = item.get("name") if isinstance(item, dict) else None
        if not isinstance(name, str):
            continue
        name = _printable(name, NAME_CHARS) if wanted is None else wanted.get(name.casefold(), "")
        if name:
            found.append((name, item))
    return "", found, len(listed) - len(found)


def _printable(value: Any, most: int) -> str:
    return "".join(char for char in str(value or "") if char.isprintable())[:most]


def _ident(value: Any) -> str:
    """The id of one occurrence as text; "" when it is none."""
    return "" if isinstance(value, bool) or not isinstance(value, (int, str)) else _text(value)


def _whole(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return 0


def _runs(output: str, names: Optional[List[str]], kinds: Optional[Dict[str, Any]] = None) -> Tuple[str, List[Dict[str, Any]], int]:
    """(why-not key, the runs of the listed names, how many objects were dropped). `kinds`: what `what` of an object may be; one with another, or without an id and a number that can go into a
    command, is dropped."""
    why, found, dropped = _objects(output, names)
    runs: List[Dict[str, Any]] = []
    for name, item in found:
        ident, at = _ident(item.get("id")), item.get("at")
        if not ident or not isinstance(at, str) or not at:
            dropped += 1
            continue
        run = {"id": ident, "name": name, "at": _text(at), "step": _whole(item.get("step")), "message": _text(item.get("message") or "")[:MESSAGE_CHARS]}
        if kinds is not None:
            what, ref = item.get("what"), _ident(item.get("ref"))
            if not isinstance(what, str) or what not in kinds or not _REF.fullmatch(ref) or not _OCCURRENCE.fullmatch(ident):
                dropped += 1
                continue
            run.update(at=_printable(at, NAME_CHARS), what=what, ref=ref, note=_printable(item.get("note"), NOTE_CHARS), by=_printable(item.get("by"), NAME_CHARS),
                       quiet=item.get("quiet") is True, final=item.get("final") is True, lasts=item.get("lasts") is True)
        runs.append(run)
    runs.sort(key=(lambda run: _age(run["id"])) if kinds is None else (lambda run: (run["at"], run["id"])))  # ids of several kinds have no order: the time is the order
    return why, runs, dropped


def _ask(root: Path, row: Dict[str, Any], runner: Optional[Callable[[str], Tuple[Optional[int], str]]], answers: str, minutes: int = 0, of: str = "") -> Tuple[str, str, str, str, int]:
    """Send the read of one row: `(why-not key, detail, output, where, limit)`; `where` is the server the ids come from, as the connection names it. A command the gate does not pass is not run."""
    why, detail, found = _prepare(root, row, answers, bool(of))
    if why:
        return why, detail, "", "", 0
    spec = found["spec"]
    where, limit = json.dumps([found["server"].get(field) for field in sorted(found["kind"].get("fields") or {})], ensure_ascii=False), spec["limit"]
    folder = runtime_dir(root) / "sources"
    try:
        command, _file = fill(spec, dict(row, **found), folder, minutes, of)
    except (OSError, ValueError) as error:
        return "sources.write", type(error).__name__, "", where, limit
    passed, system, _env, why = watches.judge(root, command, folder)
    if not passed:
        return why, "", "", where, limit
    try:
        run = runner or watches.identity_runner(root, folder, system) or watches.default_runner(root, folder)
        code, output = run(command)
    except Exception as error:  # noqa: BLE001 - a round that cannot run has failed; the next one tries again
        return "sources.run", type(error).__name__, "", where, limit
    if code != 0:
        return "sources.exit", redact.text((output or "").strip())[-DETAIL_CHARS:], "", where, limit
    return "", "", output or "", where, limit


def look(root: Path, row: Dict[str, Any], runner: Optional[Callable[[str], Tuple[Optional[int], str]]] = None) -> Dict[str, Any]:
    """One round of one row: `{"ok", "why", "detail", "runs", "dropped", "full", "names", "where", "seconds"}`; `open` too when the answer is not filtered by the names (a source without a query)."""
    return _look(root, row, runner, "")


def _look(root: Path, row: Dict[str, Any], runner: Optional[Callable[[str], Tuple[Optional[int], str]]], of: str) -> Dict[str, Any]:
    started = time.monotonic()
    why, detail, output, where, limit = _ask(root, row, runner, "events", of=of)
    spec = declared(root).get(row["source"]) or {}
    is_open = bool(spec) and (bool(of) or "query_path" not in spec)
    runs: List[Dict[str, Any]] = []
    dropped = 0
    if not why:
        why, runs, dropped = _runs(output, None if is_open else row["names"], spec.get("kinds"))
    result = {"ok": not why, "why": why, "detail": detail, "runs": runs, "dropped": dropped, "full": not why and not of and len(runs) >= limit, "names": list(row.get("names") or []), "where": where,
              "seconds": round(time.monotonic() - started, 3)}
    return dict(result, open=True) if is_open else result


def look_at(root: Path, source: str, connection: str, of: str, runner: Optional[Callable[[str], Tuple[Optional[int], str]]] = None) -> Dict[str, Any]:
    """One thing of a source (`of`: `<what>:<number>`, as its `follow.of` declares): the same dict as `look`. Nothing is built from an `of` that the declaration does not allow."""
    spec = declared(root).get(source) or {}
    patterns = (spec.get("follow") or {}).get("of") or {}
    what, _, ref = str(of).partition(":")
    pattern = patterns.get(what)
    if not pattern or not _OF_VALUE.fullmatch(ref) or not re.fullmatch(pattern, ref) or not connections.ALIAS.fullmatch(str(connection)):
        return {"ok": False, "why": "sources.of", "detail": _printable(of, NAME_CHARS), "runs": [], "dropped": 0, "full": False, "names": [], "where": "", "seconds": 0.0}
    row = {"key": f"{source}|{connection}", "source": source, "connection": connection, "names": [], "ok": True, "why": ""}
    return _look(root, row, runner, f"{what}:{ref}")


def follow_forms(root: Path) -> List[Dict[str, Any]]:
    """What a follow-up can point at now: `{"source", "connection", "what", "pattern", "look"}` for each declared source with `follow`, each connection of its type that is ready and each `what`."""
    out: List[Dict[str, Any]] = []
    for source, spec in declared(root).items():
        follow = spec.get("follow")
        if not follow:
            continue
        try:
            servers = connections.listed(root)
        except Exception:  # noqa: BLE001 - a list that cannot be read has no connection
            return []
        for connection, server in servers.items():
            row = {"source": source, "connection": connection, "ok": True}
            if str(server.get("type")) != spec["type"] or not connections.ALIAS.fullmatch(connection) or _prepare(root, row, spec.get("answers", "events"), True)[0]:
                continue
            out.extend({"source": source, "connection": connection, "what": what, "pattern": pattern, "look": list((follow.get("look") or {}).get(what) or [])} for what, pattern in follow["of"].items())
    return out


def status(root: Path, row: Dict[str, Any], minutes: int, runner: Optional[Callable[[str], Tuple[Optional[int], str]]] = None) -> Dict[str, Any]:
    """How each name of the row did in the last `minutes` by the server's own clock: `{"ok", "why", "detail", "where", "jobs"}`, one of `jobs` for every name, in the row's order:
    `{name, result, at, seconds, runs, failed, failed_id, step, message, enabled, usual, ago, due_in, expected}`. `failed`, `failed_id`, `step` and `message` are of the period's failures, also when a later run went
    well. `usual`: how many seconds a good run takes; `ago`: seconds since the latest run began; `due_in`: seconds until the next one, -1 when none is planned; `expected`: it runs in these hours as a rule. A round that failed gives every name as `unknown`, a name the server does not have as `missing`: nothing that was not seen is called good."""
    why, detail, output, where, _limit = _ask(root, row, runner, "status", minutes)
    found: List[Tuple[str, Dict[str, Any]]] = []
    if not why:
        why, found, _dropped = _objects(output, row["names"])
    seen = dict(found)
    jobs: List[Dict[str, Any]] = []
    for name in row.get("names") or []:
        item = seen.get(name)
        result = "unknown" if why else "missing" if item is None else item.get("result")
        item = item or {}
        jobs.append({"name": name, "result": result if result in RESULTS else "unknown", "at": _text(item.get("at") or ""), "seconds": max(0, _whole(item.get("seconds"))), "runs": max(0, _whole(item.get("runs"))),
                     "failed": max(0, _whole(item.get("failed"))), "failed_id": _ident(item.get("failed_id")), "step": _whole(item.get("step")), "message": _text(item.get("message") or "")[:MESSAGE_CHARS],
                     "enabled": item.get("enabled") not in (0, False), "usual": max(0, _whole(item.get("usual"))), "ago": max(0, _whole(item.get("ago"))),
                     "due_in": max(0, _whole(item["due_in"])) if item.get("due_in") is not None else -1, "expected": item.get("expected") in (1, True)})
    return {"ok": not why, "why": why, "detail": detail, "where": where, "jobs": jobs}


def advance(state: Dict[str, Any], result: Dict[str, Any], keep: int, now: float) -> List[Dict[str, Any]]:
    """Put one round into the row's `state` and give the runs that are new. The first round that succeeds only marks what is there (`baseline_at`).

    An edit of the watch list may not turn old failures into new ones. A run is only marked, not given, when its name was not on the list at the last good round (`names`), or when
    that round was cut at the `limit` and the run is older than all it returned (`floor`): it was out of sight then, and has slid in since. A connection that now leads to
    another server (`where`) starts the row again, as its first round did.

    A run that says `quiet` is marked and never given; one that says `final` is given by the first round too. Where the answer is not filtered by the names (`open`), only the runs of a name that
    was added since the last good round are marked and not given. One that says `lasts` is a state, not an occurrence: when a good round no longer returns it, it is forgotten, so that it is
    new when it comes back (a work item that is sent back)."""
    state["looked_at"] = now
    if not result.get("ok"):
        state["fails"] = int(state.get("fails") or 0) + 1
        state["why"], state["detail"] = result.get("why", ""), result.get("detail", "")
        return []
    state.update(fails=0, why="", detail="", dropped=result.get("dropped", 0), full=bool(result.get("full")))
    if result.get("where") and state.get("where") not in (None, result["where"]):
        for old in ("baseline_at", "seen", "names", "floor", "floor_at", "lasting"):
            state.pop(old, None)
    state["where"] = result.get("where") or state.get("where")
    there = {run["id"] for run in result.get("runs") or []}
    cut = bool(result.get("full") or result.get("dropped"))  # a dropped object took a place of the `limit` too
    ended = set() if cut else {str(one) for one in state.get("lasting") or []} - there
    known = [str(one) for one in state.get("seen") or [] if str(one) not in ended]  # the newest first
    seen = set(known)
    watched = state.get("names")
    listed = {name.casefold() for name in result.get("names") or []}
    floor, floor_at = str(state.get("floor") or ""), str(state.get("floor_at") or "")
    new: List[Dict[str, Any]] = []
    current: List[str] = []  # from old to new
    for run in result.get("runs") or []:
        ident = run["id"]
        if ident in current:
            continue
        current.append(ident)
        name = run["name"].casefold()
        added = watched is not None and name not in watched and (not result.get("open") or name in listed)
        if ident.isdecimal():
            slid_in = floor.isdecimal() and _age(ident) < _age(floor)
        else:
            slid_in = bool(floor_at) and run["at"] < floor_at  # other ids have no order to go by: their time has
        if ident not in seen and not added and not slid_in and not run.get("quiet"):
            new.append(run)
    here = set(current)
    state["seen"] = (current[::-1] + [one for one in known if one not in here])[: max(keep, len(current))]  # what the query still returns is never forgotten
    state["names"] = [name.casefold() for name in result.get("names") or []]
    state["floor"] = current[0] if current and cut else ""
    state["floor_at"] = min(run["at"] for run in result["runs"]) if current and result.get("open") and result.get("full") else ""
    lasting = [run["id"] for run in result.get("runs") or [] if run.get("lasts")]
    if not cut or lasting:
        state["lasting"] = lasting if not cut else sorted({*(state.get("lasting") or []), *lasting})
    if not state.get("baseline_at"):
        state["baseline_at"] = now
        return [run for run in new if run.get("final")]
    return new
