"""One task in the browser (M16): its documents, its TODO progress, its history, what it changes, and what the person can
do about it now. The board server sends it at /task/<name>; web/desk.js draws it.

The documents are the `.md` files at the root of the task folder, read as they are now and parsed by mdtree (never
passed on as markup). Nothing here writes.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core import systems as outside
from core import approval, approvals, calls, config, gitcard, messages, outbox, pinfiles, tasks, termcard
from core.paths import cli_command, utc_now

from . import accept, autorun, callrecord, cmdview, common, evidence, health, mdtree, stmtview, task as task_ops, taskboard, taskinsight, taskreopen, commitmsg, tasklife, taskfiles, taskpropose, taskreview, tasksnap, taskstages, testdefects, testmd, tasktrace
from . import steps as step_parts

FIRST = (tasks.TASK_FILE, tasks.REQ_FILE, tasks.PLAN_NAME, "TEST-GUIDE.md", tasks.TODO_FILE, tasks.LOG_FILE)  # the order of the tabs
DECISIONS = ("confirm-req", "approve-plan", "approve-promote")  # the person's decisions that move a task on
CHECKED = re.compile(r"^round-\d+ (\S+)( invalid)?$")  # the line a finished check wrote
MAX_DOC_BYTES = 400_000  # a bigger document is shown cut, with a note
MAX_DIFF_LINES = 3000
MAX_CODE_LINES = 5000  # the new code of one changed file that is sent with the page (the code compare of the Changes tab)
MAX_CODE_CHARS = 600_000  # ... and of all the files together; a file past a limit is shown by its changed places only


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, **values)


def row_of(root: Path, name: str) -> Optional[Dict[str, Any]]:
    """The board row of the task called `name`, or None. Only a task the board lists can be opened: no path comes in."""
    return tasklife.row_named(root, name)


def documents(root: Path, task: str) -> List[Dict[str, Any]]:
    folder = tasks.task_dir(root, task)
    names = sorted((path.name for path in folder.glob("*.md") if path.is_file()), key=lambda name: (FIRST.index(name) if name in FIRST else len(FIRST), name.lower()))
    return [document_of(folder, name) for name in names]


def document_of(folder: Path, name: str) -> Dict[str, Any]:
    """One `.md` file at the root of the task folder as the page's element (`documents` and the first part of the page, 1.9.x, build it the same way)."""
    data = (folder / name).read_bytes()
    text = data[:MAX_DOC_BYTES].decode("utf-8", errors="replace")
    if name == tasks.TASK_FILE:
        text = task_ops.without_placeholders(text)  # 1.7.38: the template's `<...>` lines are not an answer
    tree = mdtree.parse(text)
    tree["blocks"] = mdtree.resolve_images(tree["blocks"], "")
    return {"name": name, "blocks": tree["blocks"], "cut": tree["cut"] or len(data) > MAX_DOC_BYTES}


def read_doc(path: Path, base: str = "") -> Optional[Dict[str, Any]]:
    """A markdown file of the task as blocks, or None when it is not there. A BOM and a cut are handled as for the documents.
    `base`: the folder of the file in the task folder ("TEST"), for the images in it."""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    tree = mdtree.parse(data[:MAX_DOC_BYTES].decode("utf-8", errors="replace"))
    return {"blocks": step_parts.laid_out(mdtree.resolve_images(tree["blocks"], base)), "cut": tree["cut"] or len(data) > MAX_DOC_BYTES}



def reviews(root: Path, task: str, data: Dict[str, Any], walk: bool = True) -> Dict[str, Any]:
    """The independent checks of the task: the counts `task review status` gives, and every round with the reviewer's answer
    and the package it was given, newest first. `current`: the round looked at the result as it is now.
    `after` (1.8.18): the checks after the close, in the same form, or None; their rounds are not in `rounds`.
    `walk` False (1.9.x): see `taskreview.summary`; only for a caller that shows nothing that depends on the files as they are now (`past_needs_walk`)."""
    empty = {"n": 0, "passes": 0, "used": 0, "limit": 0, "pending": None, "waived": False, "changed": None, "rounds": [], "after": None}
    try:
        info = taskreview.summary(root, task, data, settled=True, walk=walk)
        later = taskreview.after_summary(root, task, data) if taskreview.after_of(data) else None
        rounds, after_rounds = [], []
        for item in reversed(taskreview.state_of(data)["rounds"]):
            if item.get("kind") == taskreview.SELF:
                continue  # a self-check of a checkpoint is no round of a reviewer: no package, no answer
            number = int(item.get("number") or 0)
            folder = tasks.task_dir(root, task) / tasksnap.REVIEW_DIR / f"round-{number:03d}"
            digest = (later if item.get("after") and later else info)["digest"]
            (after_rounds if item.get("after") else rounds).append({
                "number": number, "task_round": item.get("task_round", 1), "ordinal": item.get("ordinal"), "verdict": item.get("verdict") or "",
                "started_at": item.get("started_at", ""), "current": bool(digest) and item.get("digest") == digest and item.get("task_round") == data.get("round"),
                "answer": read_doc(folder / taskreview.VERDICT_FILE), "package": read_doc(folder / taskreview.PACKAGE),
                "invalid": bool(item.get("invalid")), "refunded": bool(item.get("refunded")), "dismissed": bool(item.get("dismissed")),
                "dropped": [{"why": taskreview.why_text(found), "text": str(found.get("text", ""))[:300]} for found in item.get("dropped") or [] if isinstance(found, dict)],
                "wrong": taskreview.wrong_lines(item),  # kept, with a line the file does not have
            })
        after = None
        if later is not None:
            after = {"n": later["n"], "passes": later["passes"], "used": later["checks_used"], "limit": later["checks_limit"], "pending": later["pending_round"], "rounds": after_rounds}
        return {"n": info["n"], "passes": info["passes"], "used": info["checks_used"], "limit": info["checks_limit"], "pending": info["pending_round"], "waived": info["waived"],
                "changed": info["changed"], "rounds": rounds, "after": after}
    except Exception:  # noqa: BLE001 - a page must not fail over the checks of one task
        return empty


def defects_of(root: Path, task: str) -> Optional[Dict[str, Any]]:
    """`TEST/defects.md` as the page shows it: the open ones, the fixed ones (each with its text), what else the file holds. `stale`: marked open while the
    environment has passed (`task defects sync` has not run yet)."""
    path = testdefects.path_of(root, task)
    if not path.is_file():
        return None
    parsed = testdefects.parse(path.read_text(encoding="utf-8-sig", errors="replace"))
    verdict = testdefects.verdicts(root, task)

    def doc(text: str) -> Optional[Dict[str, Any]]:
        if not text:
            return None
        tree = mdtree.parse(text[:MAX_DOC_BYTES])
        return {"blocks": mdtree.resolve_images(tree["blocks"], "TEST"), "cut": tree["cut"] or len(text) > MAX_DOC_BYTES}

    intro = "\n".join(line for line in parsed["intro"].splitlines() if not line.startswith("# ")).strip()  # the title of the file is not shown again
    items = [{"id": item["id"], "env": item["env"], "title": item["title"], "status": item["status"], "doc": doc(item["body"]),
              "stale": item["status"] == "open" and verdict.get(item["env"].upper(), ("", ""))[0] == "PASS"} for item in parsed["items"]]
    return {"open": [item for item in items if item["status"] == "open"], "fixed": [item for item in items if item["status"] == "fixed"],
            "intro": doc(intro), "other": [{"title": item["title"], "doc": doc(item["body"])} for item in parsed["other"]], "odd": parsed["odd"]}


def evidence_pictures(folder: Path, env: str) -> List[str]:
    """The pictures in `TEST/evidence/<ENV>/` as paths from the task folder, by name. The page shows those the results text does not show itself."""
    where = folder / "TEST" / "evidence" / env.upper()
    try:
        return sorted(f"TEST/evidence/{env.upper()}/{item.name}" for item in where.iterdir() if item.suffix.lower() in mdtree.IMAGE_TYPES and item.is_file() and not item.is_symlink())
    except OSError:
        return []


def _program(text: str) -> str:
    """The program a statement runs, as the gate names it: the first word, with no folder, no `.cmd`, `.bat` or `.exe`, in lower case."""
    found = cmdview.tokens(text)
    word = found[0]["text"] if found else ""
    return re.sub(r"\.(?:cmd|bat|exe)$", "", re.split(r"[\\/]", word)[-1], flags=re.IGNORECASE).lower()


def system_of(text: str, listed: Dict[str, Any]) -> Optional[Dict[str, str]]:
    """The system one statement reaches, `{system, env}`: of the systems whose program it runs, the one whose `reach.when` pattern matches the most of its arguments (the way the gate tells two servers
    on one host apart); one with no pattern only when no other matches. A name for a card, not a judgment: the gate decides."""
    program = _program(text)
    args = cmdview.args_of(text, [program]) if program else ""
    best, best_len, fallback = None, -1, None
    for name, system in listed.items():
        if not isinstance(system, dict) or program not in outside.clis(system):
            continue
        when = str((system.get("reach") or {}).get("when") or "")
        if not when:
            fallback = fallback or name
            continue
        try:
            found = re.search(when, args, re.IGNORECASE)
        except re.error:
            continue
        if found and len(found.group(0)) > best_len:
            best, best_len = name, len(found.group(0))
    name = best or fallback
    return {"system": name, "env": str((listed[name] or {}).get("env") or "")} if name else None


def reached(command: str, listed: Optional[Dict[str, Any]]) -> List[Dict[str, str]]:
    """The systems a command line reaches, each once, in the order of the line: `[{system, env}]` (1.7.38). Each statement of the line (cut as `cmdview.commands` cuts it) on its own."""
    out: List[Dict[str, str]] = []
    for text in cmdview.commands(command) if listed else []:
        one = system_of(text, listed or {})
        if one and one not in out:
            out.append(one)
    return out


def _whose(body: Any, text: str, command: str, listed: Optional[Dict[str, Any]]) -> Any:
    """The one text of a line that reaches more than one system (a script on one, a statement on the other) says whose it is: `system` and `env` in its body (1.7.38)."""
    if not isinstance(body, dict) or len(reached(command, listed)) < 2:
        return body
    there = system_of(text, listed or {})
    return dict(body, system=there["system"], env=there["env"]) if there else body


def call_words(command: str, system: Dict[str, Any], folder: Path, root: Optional[Path] = None, listed: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """What a connection type says of its held calls (1.7.20): `say`, the title in words, and `body`, the text the call writes (inline, or read from a file in the task). Nothing when the type says none.
    1.7.38: a held line of several writes has one part for each (`parts`: `{say, facts, body, system?}`), cut where the line is cut outside quotes, so a card can say every write on a line of its own with its own facts;
    with `listed` (the systems of the tools policy) a part names the system and the environment its own command reaches, when the line reaches more than one (`system`, `env`);
    `says` is every title; `writes` their number; `say`, `facts` and `body` are those of the first (or, for a call that says nothing, of the whole command). `parts` is there only for more than one."""
    programs = outside.clis(system)
    rules = system.get("say")
    parts = []
    texts = []  # a type that says nothing in words but has a statement or a text of each command (SQL): one part for each command that has one (C12 N5)
    for text in cmdview.commands(command):
        args = cmdview.args_of(text, programs)
        said = cmdview.say_of(args, rules)
        body = cmdview.body_of(args, system.get("body"), folder, root)
        if said:
            parts.append({"say": said, "why": cmdview.why_of(args, rules), "note": cmdview.note_of(args, rules), "facts": cmdview.facts(text, system.get("show")), "body": body, "at": text})  # by command, not by the word `ado` (a `--conn ado` is no second write)
        if body:
            texts.append({"say": said, "facts": cmdview.facts(text, system.get("show")), "body": body, "at": text})
    if len(texts) > 1 and len(texts) > len(parts):
        parts = texts  # the line runs several statements, and they do not all have a title: each is shown with its own server and text, the second is not hidden behind the first
    if len(parts) > 1 and len(reached(command, listed)) > 1:  # two statements on two systems: each says its own (a card that names the first only is wrong for the second)
        for part in parts:
            there = reached(part["at"], listed)
            if there:
                part.update(system=there[0]["system"], env=there[0]["env"])
    if len(parts) == 1:
        parts[0]["body"] = _whose(parts[0]["body"], parts[0]["at"], command, listed)
    for part in parts:
        part.pop("at", None)
    if parts:
        return {"say": parts[0]["say"], "why": parts[0].get("why", "") if len(parts) == 1 else "", "note": parts[0].get("note", "") if len(parts) == 1 else "", "says": [part["say"] for part in parts if part["say"]], "writes": len(parts), "facts": parts[0]["facts"] if len(parts) == 1 else {}, "body": parts[0]["body"], **({"parts": parts} if len(parts) > 1 else {})}
    args = cmdview.args_of(command, programs)
    body = cmdview.body_of(args, system.get("body"), folder, root)
    if body and len(texts) == 1:
        body = _whose(texts[0]["body"], texts[0]["at"], command, listed)
    return {"say": "", "why": "", "note": "", "says": [], "writes": 0, "facts": cmdview.facts(command, system.get("show")), "body": body}


def tools_systems(root: Path) -> Dict[str, Any]:
    """The systems of the tools policy (tool packs, connections and the .env merged in): read once per page and given to each view (1.8.25: each view read them again, some 60 files a time)."""
    found = config.policy_or_empty(root, "tools").get("systems")
    return found if isinstance(found, dict) else {}


def git_words(item: Dict[str, Any]) -> Dict[str, Any]:
    """What a held git change says of itself (1.9.4): the same keys `call_words` gives an outside call, so the card is drawn by the same code: the title in words, why it waits, no facts of a pack and no text it writes; `git` has the rest
    (repository, branch, remote, the commits a push sends, the protected list), read by the gate when it held the call (`core.gitcard`)."""
    shown = gitcard.view(item)
    return {"say": shown["title"], "why": shown["why"], "note": "", "says": [shown["title"]], "writes": 1, "facts": {}, "body": None, "git": shown}


def term_words(item: Dict[str, Any]) -> Dict[str, Any]:
    """The same for a held terminal command (1.9.4, step 4): the title is the rule's reason, `term` has the program, the folder and why (`core.termcard`)."""
    shown = termcard.view(item)
    return {"say": shown["title"], "why": shown["why"], "note": "", "says": [shown["title"]], "writes": 1, "facts": {}, "body": None, "term": shown}


def outbox_view(root: Path, task: str, systems: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """The calls of this task that wait for the person (1.7.7), oldest first, each with its facts (the pack's `show` patterns), the layout of its command and the file it reads, if any.
    The page draws a card for each; the code is in the draft's name too."""
    try:
        systems = tools_systems(root) if systems is None else systems
        folder = tasks.task_dir(root, task)
        out = []
        waiting = outbox.pending_for(root, task)
        task_data = tasks.read(root, task) or {}
        for item in waiting:
            try:
                out.append(_outbox_card(root, task, item, systems, folder, task_data))
            except Exception:  # noqa: BLE001 - (1.9.48) one record the page cannot read must not hide the other cards: it is drawn with what it plainly has
                plain = _plain_card(item)
                if plain:
                    out.append(plain)
        return out
    except Exception:  # noqa: BLE001 - a page must not fail over the outbox of one task
        return []


def _plain_card(item: Any) -> Optional[Dict[str, Any]]:
    """A card of a waiting call whose record could not be read in full: its code and command, so the person can still decide. None when it has neither."""
    if not isinstance(item, dict) or not item.get("code") or not item.get("command"):
        return None
    return {"batch": "", "agent": "", "code": str(item["code"]), "system": str(item.get("system") or ""), "env": str(item.get("env") or ""), "verb": str(item.get("verb") or ""), "target": "", "named": True,
            "zone": "", "zone_note": "", "zone_words": "", "zone_outside": "", "holds": [], "offers": [], "command": str(item["command"]), "calls": [], "created_at": str(item.get("created_at") or ""),
            "session_id": str(item.get("session_id") or ""), "draft": "", "layout": None, "reaches": [], "seen": [], "stmts": None, "say": "", "why": "", "note": "", "says": [], "writes": 1, "facts": {}, "body": None}


def _outbox_card(root: Path, task: str, item: Dict[str, Any], systems: Dict[str, Any], folder: Path, task_data: Dict[str, Any]) -> Dict[str, Any]:
    """One card of `outbox_view`."""
    system = systems.get(item.get("system", "")) or {}
    place = outbox.agent_place(item)
    if place == "wait" and not tasklife.left_by_cancel([item], task_data, task_data.get("waiting")):
        place = "away"  # 1.9.3 (D12): the person pressed Stop: the agent's wait died with the turn, so the card does not say it waits (the head says cancelled)
    there = reached(item["command"], systems)
    pinned = pinfiles.pins(str(item["command"]), root, str(item.get("task") or ""), str(item.get("cwd") or ""))
    listing = stmtview.of_call(root, task, str(item["command"]), systems, pinned, str(item.get("cwd") or ""))  # F3 AP: each statement of a call that carries many, judged by the lists of its type
    return {"batch": outbox.batch_class(item), "agent": "" if place == "ended" and (item.get("wait") or {}).get("state") != "timeout" else place,  # "" for a call held a moment ago: it has not started its wait yet, and says nothing
        "code": item["code"], "system": item.get("system", ""), "env": item.get("env", ""), "verb": "unknown" if item.get("zone") == "broken" else item.get("verb", ""), "target": item.get("target", ""), "named": item.get("named", True), "zone": item.get("zone", ""), "zone_note": item.get("zone_note", ""), "zone_words": item.get("zone_words", ""), "zone_outside": item.get("zone_outside", ""), "holds": [{"system": str(one.get("system", "")), "env": str(one.get("env", "")), "zone": str(one.get("zone", "")), "note": str(one.get("note", "")), "opens": bool(one.get("opens"))} for one in item.get("holds") or [] if isinstance(one, dict)],
        "offers": [{"system": str(one.get("system", "")), "env": str(one.get("env", "")), "scope": str(one.get("scope", "")), "refs": [str(ref) for ref in one.get("refs") or []]} for one in item.get("offers") or [] if isinstance(one, dict) and one.get("system")],  # 1.7.38: the connections this card may open for the task
        "command": item["command"], "calls": approvals.calls_of(item), "created_at": item.get("created_at", ""), "session_id": item.get("session_id", ""), "draft": outbox.draft_of(item).split("/", 4)[-1] if outbox.draft_of(item) else "",
        "layout": cmdview.layout(item["command"], folder, root, str(item.get("cwd") or "")),
        "reaches": there if len(there) > 1 else [],  # 1.7.38: a line on more than one system names each (the head of the card shows them all)
        "seen": pinned, "stmts": listing if listing and listing["total"] > 1 else None,  # the files the line names, as they are as this card is drawn: what View shows and Approve is held to (RB-N5)
        **(git_words(item) if gitcard.is_git(item) else term_words(item) if termcard.is_terminal(item) else call_words(item["command"], system, folder, root, systems)),
    }


def cut_command(command: Any, size: int = 80) -> str:
    """The start of a command, on one line, for the title of a card: with a mark when it was cut (C12 N14)."""
    one = " ".join(str(command).split())
    return one if len(one) <= size else one[: size - 1].rstrip() + "\u2026"


def told_of(item: Dict[str, Any]) -> Dict[str, str]:
    """How far the board got in telling the agent about the person's decision (`approvals.told`, 1.8.55): `told` (wait, message, steer, telling, failed, left, or "" when nothing was tried), `told_at` (the
    agent has it since then: the card counts down from it, the same on every page and after a reload), `told_why` (why it failed, in the person's words)."""
    return {"told": str(item.get("told") or ""), "told_at": str(item.get("told_at") or ""), "told_why": str(item.get("told_why") or "")}


def approved_view(root: Path, task: str, systems: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """The calls of this task approved on the board or in a terminal and not run yet (1.7.24): the page keeps its green card, and tells the agent, until the command has run.
    1.7.25: each has a `title` (the sentence of its type's `say`, else the start of the command), so the card says which call was approved."""
    try:
        systems = tools_systems(root) if systems is None else systems
        out = []
        for item in outbox.approved_for(root, task):
            said = ""
            try:
                said = gitcard.title(item) if gitcard.is_git(item) else termcard.title(item) if termcard.is_terminal(item) else " \u00b7 ".join(call_words(item["command"], systems.get(item.get("system", "")) or {}, tasks.task_dir(root, task), root)["says"])
            except Exception:  # noqa: BLE001 - a title is a help; the card has the command anyway
                said = ""
            try:
                out.append({"code": item["code"], "system": item.get("system", ""), "env": item.get("env", ""), "verb": item.get("verb", ""), "target": item.get("target", ""), "command": item["command"], "calls": approvals.calls_of(item),
                            "approved_at": item.get("approved_at", ""), "title": said or cut_command(item["command"]), **told_of(item)})
            except Exception:  # noqa: BLE001 - (1.9.48) one record the page cannot read must not hide the other green cards: it is drawn with what it plainly has
                if isinstance(item, dict) and item.get("code") and item.get("command"):
                    out.append({"code": str(item["code"]), "system": "", "env": "", "verb": "", "target": "", "command": str(item["command"]), "calls": [], "approved_at": "", "title": said or cut_command(item["command"]), "told": "", "told_at": "", "told_why": ""})
        return out
    except Exception:  # noqa: BLE001 - a page must not fail over the outbox of one task
        return []


def opened_view(root: Path, task: str, systems: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """The held calls of this task whose connections the person opened from the card and that the agent has not run again (1.7.38): the page keeps a green card, and asks the person to tell the agent."""
    try:
        systems = tools_systems(root) if systems is None else systems
        out = []
        for item in outbox.opened_for(root, task):
            said = ""
            try:
                said = " \u00b7 ".join(call_words(item["command"], systems.get(item.get("system", "")) or {}, tasks.task_dir(root, task), root)["says"])
            except Exception:  # noqa: BLE001 - a title is a help; the card has the code anyway
                said = ""
            names = [str(name) for name in item.get("opened_for") or []]
            out.append({"code": item["code"], "names": names, "shown": [outbox.opened_words(name, item.get("opened_offers")) for name in names], "title": said or cut_command(item["command"]), "command": item["command"], **told_of(item)})
        return out
    except Exception:  # noqa: BLE001 - a page must not fail over the outbox of one task
        return []


def ran_view(root: Path, task: str) -> List[Dict[str, Any]]:
    """The calls of this task that ran a moment ago (1.8.55, `outbox.ran_for`), and those that ran and did not write (`unwritten`: how many writes; `written`: how many of the same command were made): the card of
    one of these says so until it is closed. `ran_at`: when."""
    try:
        return [{"code": item["code"], "ran_at": str(item.get("used_at") or ""), "opened": bool(item.get("opened_for")), "unwritten": len(item.get("unwritten") or []), "written": int(item.get("written") or 0),
                 "title": cut_command(item.get("command") or ""), "command": str(item.get("command") or ""), **told_of(item)} for item in outbox.ran_for(root, task)]
    except Exception:  # noqa: BLE001 - a help: the card then goes when the call leaves the list
        return []


def withdrawn_view(root: Path, task: str, systems: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """The calls of this task just withdrawn (`outbox.withdrawn_for`), for the line that says so: no code, a few words, the whole command, when it was asked and since when it shows (seconds)."""
    try:
        systems = tools_systems(root) if systems is None else systems
        out = []
        for item in outbox.withdrawn_for(root, task):
            try:
                said = " \u00b7 ".join(call_words(item["command"], systems.get(item.get("system", "")) or {}, tasks.task_dir(root, task), root)["says"])
            except Exception:  # noqa: BLE001 - the words are help
                said = ""
            out.append({"title": said or cut_command(item["command"], 60), "command": str(item["command"]), "created_at": str(item.get("created_at") or ""), "since": float(item["since"])})
        return out
    except Exception:  # noqa: BLE001 - a page must not fail over the outbox of one task
        return []


def allow_view(root: Path, data: Dict[str, Any], task: str = "", systems: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The Task settings field "Open to the agent" (1.7.38): the connections the person opened for this task (`open`, each can be closed), the linked items when a connection of the task's tickets
    is opened by them (`links`), and the connections a held call of THIS task offers to open (`can`, for the words of the pop: not every connection there is). `any`: some connection could be opened,
    so the field is drawn even before a call is held. Nothing to draw when there is none of these. The switch ends with the task."""
    try:
        systems = tools_systems(root) if systems is None else systems
        systems = systems if systems and not outside.validate(systems) else {}
    except Exception:  # noqa: BLE001 - a broken list is doctor's to report; the field is then not drawn
        systems = {}
    is_open = data.get("status") == "open"
    held = data.get(tasklife.ALLOW_KEY) if isinstance(data.get(tasklife.ALLOW_KEY), dict) and is_open else {}
    rows = [{"name": name, "env": str((item or {}).get("env") or (systems.get(name) or {}).get("env") or ""), "since": str((item or {}).get("at") or ""), "known": name in systems} for name, item in sorted(held.items())]
    openable = sorted(name for name, system in systems.items() if name not in held and isinstance(system, dict) and tasklife.conn_scope(system) == outside.ALL)
    try:  # the ones a held call of this task offers: those have to do with this task
        offered = {str(one.get("system")) for item in (outbox.pending_for(root, task) if task and is_open else []) for one in item.get("offers") or [] if isinstance(one, dict)}
    except Exception:  # noqa: BLE001 - the pop then says less
        offered = set()
    can = [name for name in openable if name in offered]
    refs = {str(item.get("ref", "")).split(":", 1)[0] for item in (data.get("links") or []) if isinstance(item, dict)}
    scoped = sorted(name for name, system in systems.items() if isinstance(system, dict) and system.get("item") and system.get("link") in refs and tasklife.conn_scope(system) in (outside.ITEMS, outside.ALL)) if refs else []
    links = None
    if scoped:  # 1.7.18: the items the task is linked to: the agent's writes to them only
        on = bool(data.get(tasklife.LINKS_KEY)) and is_open
        links = {"systems": scoped, "open": on, "since": str((data.get(tasklife.LINKS_KEY) or {}).get("at") or "") if on else "", "refs": [str(item.get("ref")) for item in (data.get("links") or []) if isinstance(item, dict) and item.get("ref")]}
    every = _every_connection(root, systems, held)
    return {"open": rows, "links": links, "can": can, "any": bool(openable) or bool(every), "never": [], "all": every}


def _every_connection(root: Path, systems: Dict[str, Any], held: Dict[str, Any]) -> List[Dict[str, Any]]:
    """(1.8.51) What the Open to the agent dialog lists: every connection the gate knows, `{name, group, env, open, why}`, sorted by group, then environment (dev, ist, qat, prod), then name.
    `group` is the label of the connection's type (the system it reaches); `why` is empty when it may be ticked, else `systems.may_open`'s word. A system written by hand (no connection) is listed too."""
    try:
        from core import connections

        listed = connections.listed(root)
        kinds = connections.types(root)
    except Exception:  # noqa: BLE001 - the dialog then groups by name only
        listed, kinds = {}, {}
    order = {env: index for index, env in enumerate(outside.ENVS)}
    out = []
    for name, system in systems.items():
        if not isinstance(system, dict) or name.startswith("broken-") or system.get("blocked") or system.get("broken") or system.get("base"):  # nothing to open: refused whatever is ticked; a rider (smars-beta 2.0.18) opens with its connection
            continue
        kind = str((listed.get(name) or {}).get("type") or "")
        label = (kinds.get(kind) or {}).get("label") if kind else ""
        group = str(messages.pick(label) if label else kind or system.get("toolpack") or name)
        env = str(system.get("env") or "").lower() or ",".join(sorted({str(rule.get("env")) for rule in system.get("env_from") or [] if isinstance(rule, dict) and rule.get("env")}))
        out.append({"name": name, "group": group, "env": env, "open": name in held, "why": outside.may_open_any(system), "access": str(system.get("access") or "")})
    return sorted(out, key=lambda item: (item["group"].lower(), order.get(item["env"], len(order)), item["name"]))


def links_view(root: Path, data: Dict[str, Any]) -> List[Dict[str, str]]:
    """The outside items the task names (1.7.15), each with its tool pack's label and address when one knows the type."""
    try:
        from core import toolpacks

        return [toolpacks.link_view(root, str(item.get("ref"))) for item in (data.get("links") or []) if isinstance(item, dict) and item.get("ref")]
    except Exception:  # noqa: BLE001 - a broken tool pack: the links are not drawn
        return []


def link_types(root: Path) -> List[Dict[str, str]]:
    """The kinds of ticket a person may add to the task (1.7.20): from the installed tool packs."""
    try:
        from core import toolpacks

        return toolpacks.link_types(root)
    except Exception:  # noqa: BLE001 - a broken tool pack: the page offers a free field
        return []


def testing(root: Path, task: str, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The Test tab of a test task: its guide, and each environment with the results file and the verdict the agent judged. None for any other kind.
    An environment is done on PASS, failed on FAIL; the first that is neither is the one the task is at (`waits`: the agent handed it to the person)."""
    if data.get("kind") != "test":
        return None
    try:
        _guide, envs, results = taskstages.test_results(root, task)
        handed = str((data.get("handoff") or {}).get("env") or "").upper()
        out, at = [], False
        files = taskstages.env_files(root, task, envs)
        skips = taskstages.skipped(data, envs, results)
        for env in envs:
            verdict, path = results.get(env.upper(), ("", None))
            state = "done" if verdict == "PASS" else "failed" if verdict == "FAIL" else "skipped" if env.upper() in skips else "now" if not at else "todo"
            at = at or state == "now"
            out.append({"name": env, "verdict": verdict, "state": state, "file": path.name if path else "", "results": read_doc(path, "TEST") if path else None, "waits": bool(handed) and env.upper() == handed,
                        "why": skips.get(env.upper(), ""),  # state `skipped`: the user's reason (a skipped environment is not counted: not passed, not open)
                        "pictures": evidence_pictures(tasks.task_dir(root, task), env),  # the evidence files of the environment, for a row of thumbnails
                        "runs": taskstages.verdicts_in(taskstages.read(path)) if path else [],  # every verdict line of the file, in order
                        "ignored": [other.name for other in files.get(env.upper(), []) if path and other != path]})  # other files of the environment: older, not counted
        folder = tasks.task_dir(root, task)
        return {"guide": read_doc(folder / taskstages.GUIDE), "envs": out, "passed": sum(1 for item in out if item["state"] == "done"), "total": sum(1 for item in out if item["state"] != "skipped"), "skipped": [item["name"] for item in out if item["state"] == "skipped"],
                "cases_skipped": taskstages.cases_skipped(taskstages.read(folder / taskstages.GUIDE)),  # the cases of the guide the user skipped by word: shown beside the verdict, never counted as passed
                "defects": defects_of(root, task),
                "failed": [item["name"] for item in out if item["state"] == "failed"]}  # 2026-12-14: a failed environment no longer points back to the task it was forked from: the agent puts a fix card
    except Exception:  # noqa: BLE001 - a page must not fail over the tests of one task
        return None


def standout(what: str, detail: str) -> Tuple[str, str]:
    """The lines a person looks for in the trail: the decisions that move a task on, and the verdict of a check. The mark of the line (`good`, `bad` or none) and its message."""
    if what in DECISIONS:
        return "good", f"event.{what}"
    if what in ("run-record", "test-record") and detail.endswith("by the agent"):
        return "agent", f"event.{what}"  # the agent ran an environment itself: a person looks for these (1.7.9)
    if what == "allow-env":
        return ("open" if detail.endswith(": on") else ""), f"event.{what}"  # the person opened an environment to the agent
    verdict = CHECKED.match(detail) if what == "review" else None
    if not verdict:
        return "", f"event.{what}"
    return ("good", "event.review.pass") if verdict.group(1) == "PASS" and not verdict.group(2) else ("bad", "event.review.fail")


def history(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The audit trail, newest first, each line in words. The line `board` (the action came from the page) is folded into
    the line the action wrote just before it, as `via`. A session's note is told again in the language set now."""
    out: List[Dict[str, Any]] = []
    for event in data.get("events") or []:
        what = str(event.get("what", ""))
        if what == "board" and out:
            out[-1]["via"] = "board"
            continue
        detail = taskinsight.SESSION_IN_DETAIL.sub(lambda found: say("task.note.session", session_id=found.group(1)), str(event.get("detail", "")))
        mark, key = standout(what, detail)
        values: Dict[str, Any] = {}
        if what in ("allow-env", "link", "test-runner", "approve-call"):
            facts = event.get("facts") if isinstance(event.get("facts"), dict) else {}
            key, detail = common.plain_event(what, detail, facts)
            values = {"n": int(facts.get("batch") or 0)}
        else:
            plain_key, detail = common.plain_detail(what, detail)  # 1.9.5 (U-f): no engine words, no command text
            if plain_key != f"event.{what}":
                key = plain_key
            elif what.startswith("board-") and key not in messages.table(messages.language()):
                key = "event.board-place"
        label = say(key, **values) if key in messages.table(messages.language()) else what
        out.append({"at": event.get("at", ""), "round": event.get("round", 1), "what": what, "label": label, "detail": detail, "via": "", "mark": mark})
    out.reverse()
    return out


def req_approval(root: Path, task: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """1.8.16: the Requirement tab's line, as the Plan tab has one: `approved` (ever confirmed), when, the code the person typed (the start of the sha256 of REQ.md as they
    read it, from the newest `confirm-req` event; "" when the event is gone), and `changed`: what it asks for is not what was confirmed.
    1.8.21: `again` (a new round asked for the requirement again: round above 1, nothing confirmed now, and the round before kept what it had), with `round`, `was_round`,
    `was_at` and `was_code` (from the `confirm-req` event of that round; "" when it is gone): the page says what the person confirmed before."""
    kept = data.get("req") if isinstance(data.get("req"), dict) else {}
    out: Dict[str, Any] = {"approved": False, "at": "", "code": "", "changed": False, "again": False, "round": int(data.get("round") or 1), "was_round": 0, "was_at": "", "was_code": ""}
    events = [event for event in data.get("events") or [] if isinstance(event, dict) and event.get("what") == "confirm-req"]
    if kept.get("confirmed_sha256"):
        said = str(events[-1].get("detail") or "") if events else ""
        out.update(approved=True, at=str(kept.get("confirmed_at") or ""), code=approval.code_of(said) if said else "", changed=task_ops.req_state(root, task) == "changed")
        return out
    past = [item for item in data.get("rounds") or [] if isinstance(item, dict)]
    before = past[-1].get("req") if past and isinstance(past[-1].get("req"), dict) else {}
    if out["round"] > 1 and before.get("confirmed_sha256"):
        number = int(past[-1].get("round") or out["round"] - 1)
        said = next((str(event.get("detail") or "") for event in reversed(events) if event.get("round") == number), "")
        out.update(again=True, was_round=number, was_at=str(before.get("confirmed_at") or ""), was_code=approval.code_of(said) if said else "")
    return out


def promote_stamp(data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """1.8.16: the Changes tab's line once the work was written back: `state` done or partial, when, the branch, when the promote was approved and its code (the start of the
    plan's sha256, as approve-promote asked for it). None before a promote."""
    record = data.get("promote") if isinstance(data.get("promote"), dict) else {}
    if record.get("state") not in ("done", "partial"):
        return None
    digest = str(record.get("approved_plan_sha256") or "")
    return {"state": record["state"], "at": str(record.get("at") or ""), "branch": str(record.get("branch") or ""), "approved_at": str(record.get("approved_at") or ""), "code": approval.code_of(digest) if digest else ""}


def server_runs(rows: List[Dict[str, Any]], paths: List[str]) -> Dict[str, List[Dict[str, Any]]]:
    """1.8.16: for each script of `DEV/_server/`, the calls the gate let through that named it, oldest first: the rows of `callrecord.listing` (the call, what let it through, how it ended).
    A call names a script when its command holds the script's file name as a word of its own. A run before 1.7.9 left no line."""
    out: Dict[str, List[Dict[str, Any]]] = {}
    for row in rows:
        if row.get("script") in paths:
            out.setdefault(row["script"], []).append(row)
    return out


def plan_approval(root: Path, task: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """What the Plan tab says about the approval, from what approve-plan stored: `approved` (ever), when, the code (the start of the plan's sha256 the person
    typed when the requirement was confirmed before; with one code for both files it is the plan's part), and `changed`: PLAN.md or the requirement is not what was approved."""
    kept = data.get("plan") if isinstance(data.get("plan"), dict) else {}
    digest = str(kept.get("approved_sha256") or "")
    if not digest:
        return {"approved": False, "at": "", "code": "", "changed": False}
    return {"approved": True, "at": str(kept.get("approved_at") or ""), "code": approval.code_of(digest), "changed": not tasks.plan_approved(root, task, data)}


def diff_lines(path: Path) -> Dict[str, Any]:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines() if path.is_file() else []
    return {"lines": lines[:MAX_DIFF_LINES], "cut": len(lines) > MAX_DIFF_LINES}


def changed(root: Path, task: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """What DEV/ changes now (file by file, and the diff), the deletions asked for, and the plan of the last dry run."""
    try:
        items, text = task_ops.changes(root, task, data)
    except Exception:  # noqa: BLE001 - a task that changes no repository has no DEV/: nothing to show
        items, text = [], ""
    lines = text.splitlines()[1:] if items else []  # the first line is the header of the file
    folder = tasks.task_dir(root, task)
    shown = [dict(item, by_hand=True) if tasks.is_manual(item["path"]) else dict(item) for item in items if item["action"] != "unchanged"]  # DEV/_server/: a script run on a server, never promoted
    budget = MAX_CODE_CHARS
    for item in shown:  # the new code of a changed file: the compare rebuilds the lines between the hunks from it
        if item["action"] != "modify":
            continue
        try:
            code = (tasks.dev_dir(root, task) / item["path"]).read_bytes().decode("utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        size = sum(len(line) + 1 for line in code)
        if len(code) <= MAX_CODE_LINES and size <= budget:
            item["text"] = code
            budget -= size
    return {
        "files": shown,
        "unchanged": sum(1 for item in items if item["action"] == "unchanged"),
        "unchanged_files": [item["path"] for item in items if item["action"] == "unchanged"],  # fetched into DEV/ and left as it was: listed without a diff
        "deletes": list(data.get("deletes") or []),
        "diff": {"lines": lines[:MAX_DIFF_LINES], "cut": len(lines) > MAX_DIFF_LINES},
        "promote_plan": diff_lines(folder / tasks.REVIEW_NAME),
    }


TEST_RECORDS = re.compile(r"(results-.*\.md|summary\.md|defects\.md|steps-.*\.md|given\.txt|ran\.txt)$", re.IGNORECASE)  # written by `task test record` and friends
TEST_RECORD_DIRS = ("evidence", "runs")


def scripts(files: List[Dict[str, Any]], changes_view: Dict[str, Any], runs: Optional[Dict[str, List[Dict[str, Any]]]] = None) -> Optional[Dict[str, Any]]:
    """The Scripts tab: the files of `DEV/_server/` (scripts run on a server; `mark` new or changed from the Changes data) and the check scripts of `TEST/`, never the records of a test run.
    `files` is the Files tab list (same order, no hidden name, no link). None when there is nothing."""
    marks = {item["path"]: {"create": "new", "modify": "changed"}.get(item.get("action"), "") for item in changes_view.get("files") or []}
    dev, test = [], []
    for item in files:
        parts = item["path"].split("/")
        if item.get("kind") == "folder":
            continue
        if parts[0] == "DEV" and len(parts) > 2 and tasks.is_manual("/".join(parts[1:])):
            dev.append({"path": item["path"], "size": item["size"], "mark": marks.get("/".join(parts[1:]), ""), "runs": (runs or {}).get(item["path"], [])})
        elif parts[0] == "TEST" and len(parts) > 1 and parts[1].lower() not in TEST_RECORD_DIRS and not (len(parts) == 2 and TEST_RECORDS.match(parts[1])):
            test.append({"path": item["path"], "size": item["size"]})
    return {"dev": dev, "test": test} if dev or test else None


def scripts_view(root: Path, task: str, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """1.9.x, the board's Scripts part: what `scripts(taskfiles.listing(...), changed(...), server_runs(callrecord.listing(...), paths))` gives, without the whole listing of the folder, the whole diff of DEV/, or
    the calls and saved runs of any file but the scripts: the listing of the files the tab uses (`taskfiles.script_listing`), the marks of the files of `DEV/_server/` only (`task_ops.manual_changes`), and the calls
    that name a script (`callrecord.script_rows`, which loads the saved runs, lightly, only when there is one)."""
    listed = taskfiles.script_listing(root, task)
    dev_paths = [item["path"] for item in listed if item["path"].startswith(tasks.DEV_NAME + "/") and tasks.is_manual(item["path"].split("/", 1)[-1])]
    marks = {"files": task_ops.manual_changes(root, task, data) if dev_paths else []}
    runs = server_runs(callrecord.script_rows(root, task, dev_paths, lambda: evidence.listing(root, task, light=True)), dev_paths) if dev_paths else {}
    return scripts(listed, marks, runs)


def round_diff(root: Path, entry: Dict[str, Any]) -> Dict[str, Any]:
    """The changes of an earlier round from the diff kept when it was archived (`CHANGES_r<n>.diff`): file by file, and the diff.
    `kept` is false for a round archived before diffs were kept: then only the file names are known (`files`, `deletes` of the round)."""
    path = root / entry["diff_file"] if entry.get("diff_file") else None
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[1:] if path is not None and path.is_file() else []  # the first line is the header of the file
    deletes = [str(key) for key in entry.get("deletes") or []]
    if not lines:
        shown = [{"path": str(key), "action": "modify", "added": 0, "removed": 0} for key in entry.get("files") or [] if key not in deletes]
        return {"kept": False, "files": shown, "unchanged": 0, "deletes": deletes, "diff": {"lines": [], "cut": False}, "promote_plan": {"lines": [], "cut": False}}
    items: List[Dict[str, Any]] = []
    chunk: List[str] = []

    def close() -> None:
        if not chunk:
            return
        key = chunk[0][len("diff --git a/"):].rsplit(" b/", 1)[0]
        action = "create" if len(chunk) > 1 and chunk[1] == "--- /dev/null" else "delete" if len(chunk) > 1 and chunk[1] == "deleted file" else "modify"
        added, removed = common.changed_lines(chunk[1:]) if action == "modify" else (len(chunk) - 3, 0) if action == "create" else (0, max(len(chunk) - 4, 0))
        items.append({"path": key, "action": action, "added": max(added, 0), "removed": removed})

    for line in lines:
        if line.startswith("diff --git a/"):
            close()
            chunk = [line]
        elif chunk:
            chunk.append(line)
    close()
    return {"kept": True, "files": items, "unchanged": 0, "deletes": deletes, "diff": {"lines": lines[:MAX_DIFF_LINES], "cut": len(lines) > MAX_DIFF_LINES},
            "promote_plan": {"lines": [], "cut": False}}


def plan_snapshot_req(root: Path, task: str, entry: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """REQ.md as it was when the plan of the round was approved: from the first `plan` snapshot taken at or after the approval. None when none is kept (snapshots are pruned)."""
    approved = str((entry.get("plan") or {}).get("approved_at") or "")
    if not approved:
        return None
    found = sorted((item for item in tasksnap.snapshots(root, task) if item["gate"] == "plan" and item["at"] >= approved), key=lambda item: item["at"])
    for item in found[:1]:
        return read_doc(tasks.task_dir(root, task) / tasksnap.SNAPSHOT_DIR / item["snapshot"].rsplit("/", 1)[-1] / "files" / tasks.REQ_FILE)
    return None


def past_rounds(root: Path, task: str, data: Dict[str, Any], review: Dict[str, Any], events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One read-only bundle for each earlier round (a written back task that was opened again): what the page shows when that round is picked.
    The files of its DEV_r<n>/ are only listed; the page asks for one when it is opened, as for DEV/."""
    out = []
    for entry in data.get("rounds") or []:
        if not isinstance(entry, dict) or not isinstance(entry.get("round"), int):
            continue
        number = entry["round"]
        plan_path = root / entry["plan_file"] if entry.get("plan_file") else None
        docs = [(tasks.REQ_FILE, plan_snapshot_req(root, task, entry)), (tasks.PLAN_NAME, read_doc(plan_path) if plan_path is not None else None)]
        promote = entry.get("promote") if isinstance(entry.get("promote"), dict) else {}
        out.append({
            "round": number, "started_at": entry.get("started_at", ""), "branch": str(promote.get("branch") or entry.get("branch") or ""),
            "promote": {"state": str(promote.get("state") or ""), "at": str(promote.get("approved_at") or promote.get("at") or "")},
            "docs": [dict(found, name=name) for name, found in docs if found],
            "files": taskfiles.listing(root, task, (f"{tasks.DEV_NAME}_r{number}",)),
            "changes": round_diff(root, entry),
            "review": dict(review, n=0, passes=0, used=0, limit=0, pending=None, waived=False, rounds=[item for item in review["rounds"] if item.get("task_round") == number]),
            "history": [event for event in events if event["round"] == number],
            "marks": past_marks(root, task, data, number),
        })
    return out


def past_rounds_listed(data: Dict[str, Any]) -> bool:
    """Are there earlier rounds `past_rounds` would give a bundle for? Memory only."""
    return any(isinstance(entry, dict) and isinstance(entry.get("round"), int) for entry in data.get("rounds") or [])


def past_needs_walk(data: Dict[str, Any]) -> bool:
    """1.9.x: does `past_rounds` show anything of `reviews` that depends on the files of the task as they are now? Of the review it keeps `changed` (set only for an unsettled task whose last counted check passed on a digest:
    `taskreview.outdated`), `after` (the checks after the close: counted on the digest of now) and the digest in `current` of a round of the review (only a round of the review that is the task's present round, and
    a past bundle is of another). Where none of these applies the walk of the task folder is not made. Any doubt (a record that cannot be read) says yes."""
    try:
        if taskreview.after_of(data):
            return True
        if taskreview.is_settled(data):
            return False
        done = taskreview.done_now(data)
        if done and done[-1]["verdict"] == "PASS" and done[-1].get("digest"):
            return True
        return any(isinstance(entry, dict) and entry.get("round") == data.get("round") for entry in data.get("rounds") or [])
    except Exception:  # noqa: BLE001 - not known: the review is made as it always was
        return True


def past_marks(root: Path, task: str, data: Dict[str, Any], number: int) -> Optional[Dict[str, Any]]:
    """The checks of an earlier round for the pill beside its ribbon, as they stood when it ended; None when it had none or they cannot be read."""
    try:
        return taskstages.reviewer(root, task, data, number)
    except Exception:  # noqa: BLE001 - a picture of an earlier round must not stop the page
        return None


def intake_view(root: Path, task: str, data: Dict[str, Any], row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The Intake tab of an open task that has a requirement: the files of `REQ/`, and whether `INTAKE.md` is there. None for any other."""
    from . import intake

    if row.get("status") != "open" or not (tasks.task_dir(root, task) / tasks.REQ_FILE).is_file():
        return None
    files = sorted(intake.req_files(root, task), key=lambda item: item["path"] != "INTAKE.md")  # INTAKE.md first; the rest keep their order (stable sort)
    return {"files": files, "unread": unread_originals(files), "has_intake": any(item["path"] == "INTAKE.md" for item in files), "limit_mb": 28, "domains": intake.kb_domains(root), "task_domains": intake.task_domains(root, data)}


def unread_originals(files: List[Dict[str, Any]]) -> List[str]:
    """The originals in `REQ/originals/` that gave no text file (a scanned PDF, a .doc): the agent cannot read them. A converted file is named `<stem>.<type>` or `<stem>--<sheet>.<type>`."""
    texts = [Path(item["path"]).name for item in files if not item["original"] and not item["report"] and "/" not in item["path"]]
    found = []
    for item in files:
        if not item["original"]:
            continue
        name = Path(item["path"]).name
        stem = name[: -len(Path(name).suffix)] if Path(name).suffix else name
        if not any(text.startswith(stem + ".") or text.startswith(stem + "--") for text in texts):
            found.append(name)
    return found


def needs_req(data: Dict[str, Any]) -> bool:
    """A full task (dev, kb) and a task of kind `other` stand on a requirement the person confirmed; an RCA, a design or a look goes from the clues to the result in one run (M40-4). The rule is `tasks.needs_req`."""
    return tasks.needs_req(data)


def offered(root: Path, row: Dict[str, Any], task: str, served: Tuple[str, ...], data: Dict[str, Any]) -> List[Dict[str, str]]:
    """What the person can do about the task: the board's actions, and on its page also: confirm the requirement once the agent wrote it."""
    found = taskboard.actions(row, served)
    unfilled = row.get("status") == "open" and task_ops.req_placeholders(root, task) > 0  # REQ.md still holds the template's text (1.7.22): no Confirm, in any tier
    if row.get("status") == "open" and "confirm-req" in served and not unfilled and task_ops.req_state(root, task) in ("open", "changed") and not any(item["action"] == "confirm-req" for item in found):
        found.insert(0, {"action": "confirm-req", "command": f"{cli_command()} task confirm-req --task {row['name']}"})
    if row.get("status") != "open" or not tasks.plan_approved(root, task, data) or not autorun.has_work(root, task, data):  # `autorun on` is refused then (autorun.need.todo, need.approval): not offered
        found = [item for item in found if item["action"] != "autorun on"]
    if unfilled:
        found = [item for item in found if item["action"] != "confirm-req"]
    held = dict(row, actions=found)  # 1.9.5: a held call comes first, whatever else the task waits for (the list row says the same)
    taskboard.with_held_call(root, held, served)
    found = held["actions"]
    return found


def held_calls(root: Path, row: Dict[str, Any], served: Tuple[str, ...]) -> int:
    """1.9.5: how many calls wait for approval while the task waits for something that comes before them (the page's head draws the shield: common.js `heldCall`)."""
    probe = dict(row, actions=[])
    taskboard.with_held_call(root, probe, served)
    return int(probe.get("held_calls") or 0)


def desk(root: Path, name: str, served: Any = (), trace_tree: bool = True) -> Dict[str, Any]:
    """Everything the task page shows."""
    row = row_of(root, name)
    if row is None:
        raise common.CommandError(say("desk.unknown", name=name))
    task = row["task"]
    data = tasks.read(root, task) or {}
    docs = documents(root, task)
    steps = autorun.steps_of(root, task)  # the same steps the engine counts: the template's `<step 1>` is not one (B63)
    done, total = sum(1 for step in steps if step["done"]), len([step for step in steps if not step.get("dropped")])
    report = common.task_report_file(root, name, common.REPORT_HTML)
    review, events = reviews(root, task, data), history(data)
    listed, changes_view = taskfiles.listing(root, task), changed(root, task, data)
    systems, is_open = tools_systems(root), row.get("status") == "open"
    saved_runs = evidence.listing(root, task)
    call_rows = callrecord.listing(root, task, saved_runs)  # the calls to outside systems with how each ended: the Runs tab lists those that wrote or ran, the Scripts tab every run of a script
    return {
        "name": name, "task": task, "title": row.get("title") or "", "as_of": utc_now(),
        "kind": data.get("kind", ""), "tier": data.get("tier", ""), "status": row.get("status", ""), "state": row.get("state", ""), "round": data.get("round", 1), "branch": str((data.get("promote") or {}).get("branch") or data.get("branch") or ""),
        "promote_direct": bool((data.get("promote") or {}).get("direct")), "domains": list(data.get("domains") or []), "autorun": bool(row.get("autorun")), "autorun_run": bool(autorun.state_of(data).get("started_at")), "paused_since": row.get("paused_since") or "",
        "waiting": row.get("waiting") or "", "waiting_why": row.get("waiting_why") or "", "waiting_kind": row.get("waiting_kind") or "", "halt": autorun.halt_shown(data), "waiting_tip": row.get("waiting_tip") or "", "promoted_wait": row.get("promoted_wait") or "", "waited_s": row.get("waited_s"), "waiting_from": row.get("waiting_from") or "",
        "handoff": {key: str((data.get("handoff") or {}).get(key) or "") for key in ("what", "env", "detail")} if isinstance(data.get("handoff"), dict) else None,
        "created_at": data.get("created_at", ""), "updated_at": data.get("updated_at", ""),
        "reopen": taskreopen.plan_of(root, task) if row.get("status") == "closed" else None,  # 1.8.21: what Reopen would do (same round, a new round, or why not)
        "forked_from": task_ops.name_of(str(data.get("forked_from"))) if data.get("forked_from") else "",
        "links": links_view(root, data), "link_types": link_types(root),
        "forked_to": [task_ops.name_of(str(event.get("detail", ""))) for event in data.get("events") or [] if event.get("what") == "fork" and event.get("detail")],
        "todo": {"done": done, "total": total}, "proposals": taskpropose.view(data) if is_open else [],  # 1.9.10: the tasks the agent proposed, to Start or Dismiss
        "docs": docs, "files": listed, "scripts": scripts(listed, changes_view, server_runs(call_rows, [item["path"] for item in listed if item["path"].startswith(tasks.DEV_NAME + "/") and tasks.is_manual(item["path"].split("/", 1)[-1])])), "evidence": saved_runs, "calls": [item for item in call_rows if item["listed"]], "checks": testmd.view(root, task, data, saved_runs), "allow": allow_view(root, data, task, systems), "outbox": outbox_view(root, task, systems) if is_open else [], "batch_max": outbox.BATCH_MAX, "approved": approved_view(root, task, systems) if is_open else [], "opened": opened_view(root, task, systems) if is_open else [], "ran": ran_view(root, task) if is_open else [], "withdrawn": withdrawn_view(root, task, systems) if is_open else [], "accept": accept.view(data), "intake": intake_view(root, task, data, row), "history": events, "changes": changes_view, "rounds": past_rounds(root, task, data, review, events),
        "plan_approval": plan_approval(root, task, data), "req_approval": req_approval(root, task, data), "promote_stamp": promote_stamp(data), "review": review, "test": testing(root, task, data), "commit": commitmsg.view(root, task, data), "todo_left": len(task_ops.todo_left(root, task)), "req_placeholders": task_ops.req_placeholders(root, task) if row.get("status") == "open" else 0, "req_sections": task_ops.req_unfilled(root, task) if row.get("status") == "open" else [], "needs_req": needs_req(data), "req_unconfirmed": needs_req(data) and row.get("status") == "open" and task_ops.req_state(root, task) in ("open", "changed"),
        "plan_after_req": row.get("waiting_why") == "req" and bool(tasks.plan_digest(root, task)) and not tasks.plan_approved(root, task, data), "stages": taskstages.of(root, task, data, timing=True), "active": bool(row.get("active")),  # plan_after_req (1.8.49): the plan is written and comes after the requirement
        "state": row.get("state") or "", "held": bool(row.get("held")), "unheld_s": row.get("unheld_s"),
        "actions": offered(root, row, task, tuple(served), data), "held_calls": held_calls(root, row, tuple(served)),
        "req_changed": needs_req(data) and row.get("status") == "open" and (taskreview.req_changed(root, task) or tasks.plan_req_changed(root, task, data)),
        "trace": tasktrace.of_task(root, data, task if trace_tree else ""), "warn": health.check(root, row, data) if row.get("status") == "open" else [],
        "report": "/" + report.relative_to(root / common.REPORTS_DIR).as_posix() if report.is_file() else "",
    }


MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_EMBED_BYTES = 1_500_000  # a saved copy takes pictures in as data up to this size each, and 12 MB in all


def image_file(root: Path, name: str, relative: str) -> Optional[Path]:
    """The picture `relative` (from the task folder) of the task the board lists as `name`, or None: only a picture type, only inside the task folder,
    no link, not too large. The path comes from a page: it is never trusted."""
    row = row_of(root, name)
    if row is None or "\x00" in relative:
        return None
    clean = mdtree.task_path("", relative)
    if not clean:
        return None
    folder = tasks.task_dir(root, row["task"])
    walk = folder
    try:
        for part in Path(clean).parts:  # no link anywhere on the way: a link could lead out of the task folder
            walk = walk / part
            if walk.is_symlink():
                return None
        resolved = walk.resolve()
        if folder.resolve() not in resolved.parents or not resolved.is_file() or resolved.stat().st_size > MAX_IMAGE_BYTES:
            return None
    except (OSError, ValueError):
        return None
    return resolved


def download_file(root: Path, name: str, relative: str) -> Optional[Path]:
    """A file of the Files tab of the task the board lists as `name`, for a download link, or None. The path comes from a page."""
    row = row_of(root, name)
    return taskfiles.download(root, row["task"], relative) if row is not None else None


def embed_images(root: Path, name: str, node: Any, budget: Optional[List[int]] = None) -> None:
    """For a saved copy (one file, no server): each picture of the page gets its bytes as a data URI (`data`), small ones only."""
    import base64

    budget = budget if budget is not None else [12 * 1024 * 1024]
    if isinstance(node, list):
        for item in node:
            embed_images(root, name, item, budget)
    elif isinstance(node, dict):
        if node.get("t") == "img":
            found = image_file(root, name, str(node.get("src", "")))
            if found is not None and found.stat().st_size <= min(MAX_EMBED_BYTES, budget[0]):
                data = found.read_bytes()
                budget[0] -= len(data)
                node["data"] = f"data:{mdtree.IMAGE_TYPES[found.suffix.lower()]};base64," + base64.b64encode(data).decode("ascii")
            return
        for value in node.values():
            embed_images(root, name, value, budget)
