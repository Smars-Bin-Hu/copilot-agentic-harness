"""Notes on a work item at a task's milestones (smars-beta): `ado note`.

  ado note <id> --note <name> --task <task> [--text-file F] [--json]

The harness names the milestone (a line at Stop, or in the message that wakes the agent) and gives this command whole. Without `--text-file` it only reads: it asks the harness for
the facts of the milestone (`harness task facts ... --json`, run as the harness's own CLI of the copy this program is installed in), renders the note from `templates/notes/` and
prints it; the parts only the agent can write are marked `<!-- write: ... -->`. With `--text-file` it sends the text: a new comment, or an edit of the comment the same note sent
before (`<task>/OUT/ado/<id>/<note>.md` holds its id). A text with a mark left in it is not sent. After a result note (rca, design) it also attaches RCA.md / DESIGN.md.

The notes a pack offers and the harness events they belong to are in `provides.ticket_note` of toolpack.json; this file maps a note's name back to its event.

  ado report <id> --ref <ref> --file F [--attach F2 ...] [--json]

One report on one work item for each reference (`provides.report_post`: the harness runs it, no agent does). The comment ends with a line that holds the reference; the comments of the
item are read first, and the one that ends with the same line is edited. So a run that is sent again, or whose answer was lost on the way, never makes a second comment.

This file lives in `lib/`, not in `bin/`. `bin/ado` loads it and hands itself over (`bind`).
"""

import hashlib
import json
import re
import subprocess
import sys
import types
from datetime import date, datetime, timezone
from pathlib import Path

m = None  # the ado program (bin/ado), set by bind()
PACK = Path(__file__).resolve().parent.parent
MARK = re.compile(r"<!--\s*write:.*?-->", re.DOTALL)
TASKS = Path(".workspace") / "sandbox" / "tasks"  # as core/tasks.py TASKS_DIR
PREFIX = "ado"  # the key of this pack's link in toolpack.json `links`; the folder under OUT/
PASSED = ("pass", "passed", "ok", "success", "succeeded", "true")
REFERENCE = "Report reference: "  # the last line of a report's comment: the only thing that says which report it is
TITLES = {"RCA.md": "Root cause analysis", "DESIGN.md": "Design"}
LIMIT = 8  # files named in one line of the recap


def bind(names: dict) -> None:
    global m
    m = types.SimpleNamespace(**names)


def register(add) -> None:
    one = add("note", "a note on a work item at a task's milestone: without --text-file it prints the draft (a read); with it, sends the note (a write)", "id")
    one.add_argument("--note", required=True, help="the note's name the harness gave (plan-r1, dev-r1, test-IST, result)")
    one.add_argument("--task", required=True, help="the task folder or its name")
    one.add_argument("--text-file", default="", help="the finished note; sent as a new comment, or as an edit of the comment this note sent before")
    one = add("report", "one report on a work item for each reference: a new comment, or an edit of the comment with the same reference (a write)", "id")
    one.add_argument("--ref", required=True, help="which report this is, such as run-report-2026-12-25: letters, digits, dot, dash, underscore")
    one.add_argument("--file", required=True, help="the report, Markdown")
    one.add_argument("--attach", action="append", default=[], help="a file to attach to the item, more than once; one already attached with the same content is left")


# --- the notes of the pack ------------------------------------------------------------------------------------------------------------------------------

def entries() -> list:
    try:
        found = json.loads((PACK / "toolpack.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise m.Stop("toolpack.json of this pack cannot be read") from None
    return ((found.get("provides") or {}).get("ticket_note") or {}).get("notes") or []


def pattern(name: str) -> re.Pattern:
    """`plan-r{round}` as a pattern: `{round}` is a number, `{env}` any name."""
    out, at = "", 0
    for part in re.finditer(r"\{(round|env)\}", name):
        out += re.escape(name[at:part.start()]) + (r"(?P<round>\d+)" if part.group(1) == "round" else r"(?P<env>.+)")
        at = part.end()
    return re.compile("^" + out + re.escape(name[at:]) + "$")


def which(note: str) -> tuple:
    """(entry, round, env) of the note's name; Stop when no entry of this pack makes that name."""
    for entry in entries():
        found = pattern(str(entry.get("note", ""))).match(note)
        if found:
            groups = found.groupdict()
            return entry, int(groups["round"]) if groups.get("round") else None, groups.get("env") or ""
    raise m.Stop(f"no note named {note}: this pack's notes are " + ", ".join(str(entry.get("note")) for entry in entries()))


# --- the harness ----------------------------------------------------------------------------------------------------------------------------------------

def task_folder(root: Path, task: str) -> Path:
    given = Path(task)
    if given.is_absolute():
        return given
    if len(given.parts) > 1 or (root / given).is_dir():
        return root / given
    return root / TASKS / task


def facts_of(root: Path, task: str, event: str, env: str) -> dict:
    """The harness's own CLI of the copy this program sits in (`<root>/.harness/engine/cli.py`, as `bin/harness` starts it), run with the Python running this program."""
    command = [sys.executable, str(root / ".harness" / "engine" / "cli.py"), "task", "facts", "--task", task, "--event", event] + (["--env", env] if env else []) + ["--json"]
    try:
        done = subprocess.run(command, cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    except OSError as error:
        raise m.Stop(f"the harness cannot be started to give the facts of the note: {error}") from None
    if done.returncode != 0:
        raise m.Stop(f"harness task facts failed: {(done.stderr or done.stdout).strip()[:400]}")
    try:
        found = json.loads(done.stdout)
    except ValueError:
        raise m.Stop("harness task facts did not answer with JSON") from None
    if not isinstance(found, dict):
        raise m.Stop("harness task facts did not answer with an object")
    return found


# --- the text -------------------------------------------------------------------------------------------------------------------------------------------

def hole(what: str) -> str:
    return f"<!-- write: {what} -->"


def fill(text: str, values: dict) -> str:
    return re.sub(r"\{(\w+)\}", lambda found: str(values.get(found.group(1), found.group(0))), text)


def template(name: str) -> str:
    try:
        return (PACK / "templates" / "notes" / f"{name}.md").read_text(encoding="utf-8")
    except OSError:
        raise m.Stop(f"the template templates/notes/{name}.md of this pack is missing") from None


def lines(rows: list, none: str) -> str:
    return "\n".join(rows) if rows else none


def changed_lines(facts: dict) -> list:
    """`promote`: {branch, commit, repos: {name: {files: [{path, action}]}}}"""
    promote = facts.get("promote") or {}
    out = []
    for name, repo in (promote.get("repos") or {}).items():
        files = [f"`{one['path']}`" + (f" ({one['action']})" if one.get("action") else "") for one in repo.get("files") or []]
        shown = ", ".join(files[:LIMIT]) + (f" and {len(files) - LIMIT} more" if len(files) > LIMIT else "")
        out.append(f"- {name}: {shown or 'no file listed'}")
    if out and promote.get("branch") and promote.get("commit"):
        out.append(f"- Branch `{promote['branch']}`, commit `{str(promote['commit'])[:10]}`")
    return out


def test_lines(facts: dict) -> list:
    """`tests`: {ENV: {verdict, file}}"""
    return [f"- {env}: {row.get('verdict') or 'no verdict'}" for env, row in (facts.get("tests") or {}).items()]


def test_row(facts: dict, env: str) -> dict:
    return next((row for name, row in (facts.get("tests") or {}).items() if name.upper() == env.upper()), {})


def render(entry: dict, note: str, round_no, env: str, facts: dict, edit: bool, today: str) -> str:
    event = entry.get("event")
    values = {"round": round_no if round_no is not None else facts.get("round", "")}
    if event == "approve-plan":
        values.update(scope=hole("the files this task will change, one line"), design=hole("the design in 2-4 short bullets"), testing=hole("how it will be tested, where"))
        return fill(template("plan"), values).strip() + "\n"
    if event == "promote":
        values.update(changed=lines(changed_lines(facts), "- none recorded"), done=hole("3-5 short bullets: what was done, what was run on DEV and what came back"), tests=lines(test_lines(facts), "- none recorded"), extra="")
        return fill(template("dev"), values).strip() + "\n"
    if event == "test-record":
        row = test_row(facts, env)
        passed, failed = [], []
        for one in row.get("criteria") or []:
            (passed if str(one.get("verdict", "")).strip().lower() in PASSED else failed).append(f"- {one.get('criterion', '?')}")
        domains = ", ".join(str(one) for one in facts.get("domains") or [])
        values.update(system=hole("the system tested" + (f"; the task's domains: {domains}" if domains else "")), env=env, verdict=row.get("verdict") or "unknown", conclusion=hole("one sentence: what the run shows"),
                      passed=lines(passed, "- none recorded"), failed=("\n**Failed or not passed**\n" + "\n".join(failed)) if failed else "")
        return fill(template("test"), values).strip() + "\n"
    results = facts.get("results") or {}
    names = [str(one) for one in results.get("files") or []]
    title = TITLES.get(names[0], "Result") if names else "Result"
    summary = str(results.get("summary") or "")
    values.update(title=title, summary=hole("3-5 short bullets for people: what was found or decided, and what follows" + (f" (the delivery said: {summary[:200]})" if summary else "")),
                  files=", ".join(names) or "none", updated=f"Updated {today}" if edit else "")
    return fill(template("result"), values).strip() + "\n"


def attachments_of(facts: dict) -> list:
    """RCA.md / DESIGN.md of `results.files`: names in the task folder."""
    return [Path(str(one)) for one in (facts.get("results") or {}).get("files") or []]


def locate(root: Path, folder: Path, path: Path) -> Path:
    return folder / path


# --- the files of a note --------------------------------------------------------------------------------------------------------------------------------

def note_path(folder: Path, item: str, note: str) -> Path:
    if not re.fullmatch(r"[^\\/:*?\"<>|\x00-\x1f]+", note) or note in (".", "..") or ".." in note:
        raise m.Stop(f"{note} cannot be a file name: the note's name stays as the harness gave it")
    return folder / "OUT" / PREFIX / item / f"{note}.md"


def stored(path: Path) -> dict:
    """The front matter of a note this program wrote: `comment`, `sent`, `attached` ... ; {} when there is none."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return {}
    if not text.startswith("---\n") or "\n---\n" not in text[4:]:
        return {}
    head = text[4:].split("\n---\n", 1)[0]
    return {key.strip(): value.strip() for key, _, value in (line.partition(":") for line in head.splitlines()) if key.strip()}


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


def note(ado, args) -> str:
    entry, round_no, env = which(args.note)
    root = m.harness_root()
    folder = task_folder(root, args.task)
    if not folder.is_dir():
        raise m.Stop(f"no task folder {args.task} (looked for {folder})")
    target = note_path(folder, args.id, args.note)
    before = stored(target)
    edit = bool(before.get("comment"))
    today = date.today().isoformat()
    facts = facts_of(root, args.task, str(entry.get("event")), env)
    if round_no is not None and str(facts.get("round", round_no)) != str(round_no):
        raise m.Stop(f"{args.note} is for round {round_no}, but the harness gives round {facts.get('round')} for {entry.get('event')}: take the note name from the newest reminder")
    if not args.text_file:
        draft = render(entry, args.note, round_no, env, facts, edit, today)
        if args.json:
            return json.dumps({"note": args.note, "item": args.id, "mode": "update" if edit else "new", "comment": before.get("comment", ""), "text": draft, "to_write": len(MARK.findall(draft))}, indent=2)
        where = target.with_name(f"{args.note}.draft.md")
        todo = len(MARK.findall(draft))
        ask = (f"Write the {todo} marked part{'s' if todo != 1 else ''} (the HTML comments that start with write) in your own English words, short, for people, no working notes; " if todo else "Nothing is left to write; ") \
            + f"save the text to {where.as_posix()} and run:\n  ado note {args.id} --note {args.note} --task {args.task} --text-file {where.as_posix()}"
        return f"Draft of note {args.note} for #{args.id} ({'edits comment ' + before['comment'] if edit else 'a new comment'}):\n\n{draft}\n{ask}"
    text = m.read_text(types.SimpleNamespace(file=args.text_file, text=""))
    if MARK.search(text):
        raise m.Stop(f"not sent: {args.text_file} still has a mark <!-- write: ... -->; write that part, then run again")
    text = text.replace("\r\n", "\n").strip() + "\n"
    attach = [locate(root, folder, path) for path in attachments_of(facts)] if entry.get("event") == "deliver" else []
    attach = [path for path in attach if path.is_file()]
    if edit and entry.get("event") == "deliver" and not re.search(r"^Updated \d{4}-\d{2}-\d{2}\s*$", text, re.MULTILINE):
        text += f"\nUpdated {today}\n"
    sent = m.send_comment(ado, args.id, text, before.get("comment", "") if edit else "")
    comment_id = str(sent.get("id") or before.get("comment", ""))
    kept = dict(item.split("=", 1) for item in before.get("attached", "").split(";") if "=" in item)
    sent_at = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')

    def record() -> None:
        """The note file, written as soon as the comment is on the item and again after each file attached: a failure later in this run never makes the next run post a second comment."""
        head = ["---", f"comment: {comment_id}", f"sent: {sent_at}", f"note: {args.note}", f"event: {entry.get('event')}", f"item: {args.id}"]
        if kept:
            head.append("attached: " + ";".join(f"{name}={mark}" for name, mark in sorted(kept.items())))
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("\n".join(head) + "\n---\n" + text, encoding="utf-8")
        except OSError as error:
            raise m.Stop(f"comment {comment_id} was sent to #{args.id} but {target} could not be written ({error}): a later run would post a new comment") from None

    record()
    done = []
    for path in attach:
        mark = digest(path)
        if edit and kept.get(path.name) == mark:
            continue  # the same file is on the item already
        try:
            m.attach(ado, types.SimpleNamespace(id=args.id, file=str(path), name=path.name, comment=f"Attached by note {args.note}"))
        except Exception as error:  # noqa: BLE001 - any failure: the comment is on the item, so say how to finish without a second one
            raise m.Stop(f"note {args.note} is on #{args.id} (comment {comment_id}) but {path.name} was not attached: {error}. Run the same command again: it edits that comment and attaches the file") from None
        kept[path.name] = mark
        done.append(path.name)
        record()
    if args.json:
        return json.dumps({"note": args.note, "item": args.id, "mode": "update" if edit else "new", "comment": comment_id, "attached": done, "file": target.as_posix()}, indent=2)
    return f"note {args.note} {'updated comment' if edit else 'sent as comment'} {comment_id} on #{args.id}" + (f"; attached {', '.join(done)}" if done else (" (attachments unchanged)" if attach else "")) + f": {ado.web}/_workitems/edit/{args.id}"


# --- a report --------------------------------------------------------------------------------------------------------------------------------------------

def reported(ado, item: str, ref: str) -> str:
    """The id of the comment that ends with this reference; "" when none does. The newest 200 comments are read: a report is sent again within its day. Two (one was sent twice by hand): the older."""
    found = ado.call("GET", ado.api + f"wit/workItems/{item}/comments", {"$top": 200, "order": "desc", "api-version": m.COMMENTS})
    mine = [row.get("id") for row in found.get("comments") or [] if any(text.strip().endswith(REFERENCE + ref) for text in (str(row.get("text") or ""), m.plain(row.get("text"))))]  # as sent, or as the text of what the server made HTML of
    return str(min(mine)) if mine else ""


def report(ado, args) -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}", args.ref):
        raise m.Stop("--ref is one word of letters, digits, dot, dash and underscore, 100 at most")
    text = m.read_text(types.SimpleNamespace(file=args.file, text="")).replace("\r\n", "\n").strip()
    if not text:
        raise m.Stop(f"nothing to write: {args.file} is empty")
    files = [Path(one) for one in args.attach]
    lost = [str(one) for one in files if not one.is_file()]
    if lost:
        raise m.Stop("not sent, no such file: " + ", ".join(lost))
    before = reported(ado, args.id, args.ref)
    sent = m.send_comment(ado, args.id, f"{text}\n\n{REFERENCE}{args.ref}", before)
    comment_id = str(sent.get("id") or before)
    done = []
    try:
        relations = ado.call("GET", ado.api + f"wit/workitems/{args.id}", {"$expand": "relations", "api-version": m.API}).get("relations") or [] if files else []
        there = {((one.get("attributes") or {}).get("name"), (one.get("attributes") or {}).get("comment")) for one in relations if one.get("rel") == "AttachedFile"}
        for path in files:
            mark = f"{args.ref} {digest(path)}"
            if (path.name, mark) in there:
                continue  # the same file is on the item already
            m.attach(ado, types.SimpleNamespace(id=args.id, file=str(path), name=path.name, comment=mark))
            there.add((path.name, mark))
            done.append(path.name)
    except Exception as error:  # noqa: BLE001 - any failure: the comment is on the item, so say how to finish without a second one
        raise m.Stop(f"report {args.ref} is on #{args.id} (comment {comment_id}) but not every file was attached: {error}. Run the same command again: it edits that comment and attaches the rest") from None
    url = f"{ado.web}/_workitems/edit/{args.id}"
    if args.json:
        return json.dumps({"ref": args.ref, "item": args.id, "mode": "update" if before else "new", "comment": comment_id, "attached": done, "url": url}, indent=2)
    return f"report {args.ref} {'updated comment' if before else 'sent as comment'} {comment_id} on #{args.id}" + (f"; attached {', '.join(done)}" if done else "") + f": {url}"
