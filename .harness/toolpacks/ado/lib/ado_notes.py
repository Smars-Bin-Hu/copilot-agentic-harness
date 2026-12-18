"""Notes on a work item at a task's milestones (smars-beta): `ado note`.

  ado note <id> --note <name> --task <task> [--text-file F] [--json]

The harness names the milestone (a line at Stop, or in the message that wakes the agent) and gives this command whole. Without `--text-file` it only reads: it asks the harness for
the facts of the milestone (`harness task facts ... --json`, run as the harness's own CLI of the copy this program is installed in), renders the note from `templates/notes/` and
prints it; the parts only the agent can write are marked `<!-- write: ... -->`. With `--text-file` it sends the text: a new comment, or an edit of the comment the same note sent
before (`<task>/OUT/ado/<id>/<note>.md` holds its id). A text with a mark left in it is not sent. After a result note (rca, design) it also attaches RCA.md / DESIGN.md.

The notes a pack offers and the harness events they belong to are in `provides.ticket_note` of toolpack.json; this file maps a note's name back to its event.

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


def first(row, *keys, default=""):
    if isinstance(row, dict):
        for key in keys:
            if row.get(key) not in (None, "", [], {}):
                return row[key]
    return default


def lines(rows: list, none: str) -> str:
    return "\n".join(rows) if rows else none


def changed_lines(facts: dict) -> list:
    promote = facts.get("promote") or {}
    out = []
    for repo in first(promote, "repositories", "repos", default=[]):
        files = []
        for one in repo.get("files") or [] if isinstance(repo, dict) else []:
            path, action = (one, "") if isinstance(one, str) else (str(first(one, "path", "file")), str(first(one, "action", "status")))
            files.append(f"`{path}`" + (f" ({action})" if action else ""))
        name = first(repo, "repo", "name", "repository", default="repository")
        shown = ", ".join(files[:LIMIT]) + (f" and {len(files) - LIMIT} more" if len(files) > LIMIT else "")
        out.append(f"- {name}: {shown or 'no file listed'}")
    if out and first(promote, "branch") and first(promote, "commit"):
        out.append(f"- Branch `{promote['branch']}`, commit `{str(promote['commit'])[:10]}`")
    return out


def run_lines(facts: dict) -> list:
    return [f"- {first(row, 'env', default='DEV')}: run {first(row, 'run', default='?')}" + (f", evidence {first(row, 'evidence', 'evidence_id')}" if first(row, "evidence", "evidence_id") else "")
            for row in facts.get("runs") or [] if isinstance(row, dict)]


def verdict_of(value) -> str:
    return str(value).strip().lower()


def test_lines(facts: dict) -> list:
    return [f"- {first(row, 'env', default='?')}: {first(row, 'verdict', 'status', default='no verdict')}" for row in facts.get("tests") or [] if isinstance(row, dict)]


def criteria_of(facts: dict, env: str) -> list:
    rows = [row for row in facts.get("tests") or [] if isinstance(row, dict)]
    mine = [row for row in rows if str(first(row, "env")) == env] or (rows if len(rows) == 1 else [])
    return list(first(mine[0], "criteria", default=[])) if mine else []


def system_of(facts: dict, env: str) -> str:
    rows = [row for row in facts.get("tests") or [] if isinstance(row, dict) and str(first(row, "env")) == env]
    found = first((facts.get("event") or {}).get("facts"), "system") or first(facts, "system") or (first(rows[0], "system") if rows else "")
    return str(found)


def render(entry: dict, note: str, round_no, env: str, facts: dict, edit: bool, today: str) -> str:
    event = entry.get("event")
    values = {"round": round_no if round_no is not None else (facts.get("event") or {}).get("round", "")}
    if event == "approve-plan":
        values.update(scope=hole("the files this task will change, one line"), design=hole("the design in 2-4 sentences"), testing=hole("how it will be tested, where"))
        return fill(template("plan"), values).strip() + "\n"
    if event == "promote":
        values.update(changed=lines(changed_lines(facts), "- none recorded"), runs=lines(run_lines(facts), "- none recorded"), tests=lines(test_lines(facts), "- none recorded"), extra="")
        return fill(template("dev"), values).strip() + "\n"
    if event == "test-record":
        passed, failed = [], []
        for row in criteria_of(facts, env):
            name = str(first(row, "criterion", "name", "text", "id", default=row if isinstance(row, str) else "?"))
            (passed if verdict_of(first(row, "verdict", "status", "result")) in PASSED else failed).append(f"- {name}")
        verdict = ""
        for row in facts.get("tests") or []:
            if isinstance(row, dict) and str(first(row, "env")) == env:
                verdict = str(first(row, "verdict", "status"))
        values.update(system=system_of(facts, env) or hole("the system tested"), env=env or hole("the environment"), verdict=verdict or "unknown", conclusion=hole("one sentence: what the run shows"),
                      passed=lines(passed, "- none recorded"), failed=("\n**Failed or not passed**\n" + "\n".join(failed)) if failed else "")
        return fill(template("test"), values).strip() + "\n"
    results = attachments_of(facts)
    title = TITLES.get(results[0].name, "Result") if results else "Result"
    summary = first(facts.get("results") if isinstance(facts.get("results"), dict) else {}, "summary", "delivery", default="")
    values.update(title=title, summary=hole("3-5 lines for people: what was found or decided, and what follows" + (f" (the delivery said: {str(summary)[:200]})" if summary else "")),
                  files=", ".join(path.name for path in results) or "none", updated=f"Updated {today}" if edit else "")
    return fill(template("result"), values).strip() + "\n"


def attachments_of(facts: dict) -> list:
    """RCA.md / DESIGN.md of the facts' `results`, where the file exists (a path from the task folder or the repository root)."""
    found, seen = [], set()

    def walk(value) -> None:
        if isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, str) and Path(value).name in TITLES and value not in seen:
            seen.add(value)
            found.append(Path(value))
    walk(facts.get("results"))
    return found


def locate(root: Path, folder: Path, path: Path) -> Path:
    for base in (root, folder):
        if (base / path).is_file():
            return base / path
    return path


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
    if round_no is not None and str((facts.get("event") or {}).get("round", round_no)) != str(round_no):
        raise m.Stop(f"{args.note} is for round {round_no}, but the harness gives round {(facts.get('event') or {}).get('round')} for {entry.get('event')}: take the note name from the newest reminder")
    if not args.text_file:
        draft = render(entry, args.note, round_no, env, facts, edit, today)
        if args.json:
            return json.dumps({"note": args.note, "item": args.id, "mode": "update" if edit else "new", "comment": before.get("comment", ""), "text": draft, "to_write": len(MARK.findall(draft))}, indent=2)
        where = target.with_name(f"{args.note}.draft.md")
        todo = len(MARK.findall(draft))
        ask = (f"Write the {todo} marked part{'s' if todo != 1 else ''} (the HTML comments that start with write) in your own English words, short, for people, no working notes, " if todo else "Nothing is left to write. ") \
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
    done = []
    for path in attach:
        mark = digest(path)
        if edit and kept.get(path.name) == mark:
            continue  # the same file is on the item already
        m.attach(ado, types.SimpleNamespace(id=args.id, file=str(path), name=path.name, comment=f"Attached by note {args.note}"))
        kept[path.name] = mark
        done.append(path.name)
    head = ["---", f"comment: {comment_id}", f"sent: {datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}", f"note: {args.note}", f"event: {entry.get('event')}", f"item: {args.id}"]
    if kept:
        head.append("attached: " + ";".join(f"{name}={mark}" for name, mark in sorted(kept.items())))
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("\n".join(head) + "\n---\n" + text, encoding="utf-8")
    except OSError as error:
        raise m.Stop(f"comment {comment_id} was sent to #{args.id} but {target} could not be written ({error}): a later run would post a new comment") from None
    if args.json:
        return json.dumps({"note": args.note, "item": args.id, "mode": "update" if edit else "new", "comment": comment_id, "attached": done, "file": target.as_posix()}, indent=2)
    return f"note {args.note} {'updated comment' if edit else 'sent as comment'} {comment_id} on #{args.id}" + (f"; attached {', '.join(done)}" if done else (" (attachments unchanged)" if attach else "")) + f": {ado.web}/_workitems/edit/{args.id}"
