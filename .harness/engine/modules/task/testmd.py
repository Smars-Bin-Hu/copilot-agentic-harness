"""The Test page of a dev or fix task: what `TEST.md` says, checked against the runs behind it.

The agent writes `TEST.md` at the root of the task: one `## ` section for each check, with the lines Expected, Runs (`[E2] FAIL, [E4] PASS`), Result (PASS, FAIL, SKIPPED, IST), Got, Why and Fix.
It only links runs (`[E<n>]`); the command, the output and the pictures are read from `RUNS/` here. The file is a reference: a PASS counts only when its last run exists, is not a failed one, was on DEV, and is not older than the code.

The file is read once, from its first CAP bytes, in one pass, and is read the way a person writes: case, a list mark, bold marks and missing lines do not matter. A line that cannot be read is said in `notes`
(the page shows them); the page never fails over a bad file.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from core import tasks

from . import common, mdtree, task as task_ops

FILE = "TEST.md"
KINDS = ("dev", "fix")
CAP = 256 * 1024  # bytes of the file that are read
MAX_CHECKS = 200
MAX_RUNS = 30  # of one check: the newest
MAX_NOTES = 5  # lines that were not read, said at the top; each such row says it too
ENV = "DEV"
FIELD_CHARS = 2000
NAME_CHARS = 300
RUN_CHARS = 4000  # of a command or an output, in the page's data; the run's own window has it whole
ROWS = 20  # of a table
PICTURES = 6
KEYS = {"expected": "expected", "runs": "runs", "run": "runs", "result": "result", "got": "got", "why": "why", "fix": "fix"}
RESULTS = {"pass": "pass", "passed": "pass", "ok": "pass", "fail": "fail", "failed": "fail", "skip": "skip", "skipped": "skip", "ist": "ist"}
_KEY_LINE = re.compile(r"^\s*(?:[-*+]\s+)?[*_]{0,2}([A-Za-z]+)[*_]{0,2}\s*[:：]\s*[*_]{0,2}\s*(.*)$")
_HEAD = re.compile(r"^\s{0,3}#{2,6}(?:\s+(.*?))?\s*#*\s*$")
_RUN = re.compile(r"\[?\b([Ee]\d{1,6})\b\]?([^,;\n\u2192\uff0c\uff1b]{0,40}?)(?=\[?\b[Ee]\d{1,6}\b|[,;\u2192\uff0c\uff1b]|->|$)")  # a run and what is said of it, up to the next run or a comma
_RUN_WORD = re.compile(r"(?P<bad>\bnot\s+(?:pass|passed|ok)\b|\b(?:fail|failed|error)\b|[\u274c\u2715\u2717\u2718\u2716])|(?P<good>\b(?:pass|passed|ok)\b|[\u2705\u2713\u2714])", re.IGNORECASE)  # the first one counts
_FIX_FILE = re.compile(r"\s*\(([^()\s]+[/.][^()\s]*)\)\s*$")
_USER = re.compile(r"\b(?:user|you|person)\s+(?:said|says)\s+(?:so|to\s+skip|skip)\b|\b(?:user|you|person)\s+(?:said|asked|told|wanted|chose|decided)\b[^.;]{0,20}\bskip|\b(?:skipped|asked|said|told|chosen|decided)\s+by\s+(?:the\s+)?(?:user|person)\b|\bat\s+(?:the\s+)?user['\u2019]s\s+request\b|(?:\u7528\u6237|\u4eba|\u4f60)(?:\u8bf4|\u8981\u6c42)", re.IGNORECASE)
_NOBODY = re.compile(r"\b(?:not|never|nothing|nobody|no one)\b|n't\b|\u6ca1|\u672a|\u4e0d\u662f", re.IGNORECASE)  # a line that denies it is not the person's word
_DOUBT = re.compile(r"\?|\||(?<!\d)/|/(?!\d)|\b(partly|partial|partially|not|never|but|except|unless|yet|maybe|perhaps|unsure|unclear|probably|pending|to be|fail|failed|skip|skipped|ist)\b", re.IGNORECASE)  # `10/10 rows` is no doubt
_FIRST = re.compile(r"^[^\w?]*(left\s+for\s+ist|[a-z]+)", re.IGNORECASE)
_NO_FAIL = re.compile(r"\b(?:0|no|zero)\s+(?:rows?\s+)?failed\b", re.IGNORECASE)
_PICTURE = re.compile(r"!\[[^\]]*\]\(([^)\s]+)\)")
_STATES = ("good", "again", "bad", "old", "skip", "ist", "unknown")


def _clip(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def result_of(text: str) -> str:
    """pass, fail, skip, ist, or "" when the line says none of them. Only the FIRST word counts (`Passed after the fix`, `SKIPPED, the user said so`, `Left for IST`); a PASS that takes itself back or doubts
    (`PASS?`, `PASS / FAIL`, the template's own line, `Partly pass`, `Did not pass`, `PASS, not run`, `PASS pending`) is not read: it is never a pass."""
    found = _FIRST.match(str(text))
    if not found:
        return ""
    word = re.sub(r"\s+", " ", found.group(1).lower())
    result = "ist" if word == "left for ist" else RESULTS.get(word, "")
    if result == "pass" and _DOUBT.search(_NO_FAIL.sub("", str(text)[found.end():])):
        return ""
    return result


def parse(text: str) -> Dict[str, Any]:
    """`{checks: [{name, expected, runs: [{e, word}], result, got, why, fix}], notes: [{code, ...}]}`. One pass over the lines."""
    checks: List[Dict[str, Any]] = []
    notes: List[Dict[str, Any]] = []
    now: Optional[Dict[str, Any]] = None
    key, hidden = "", False
    for line in text.splitlines():
        if hidden or line.lstrip().startswith("<!--"):  # a comment (the template's example) is no check
            hidden = "-->" not in line
            continue
        head = _HEAD.match(line)
        if head:
            if len(checks) >= MAX_CHECKS:
                notes.append({"code": "many", "n": MAX_CHECKS})
                break
            now, key = {"name": _clip((head.group(1) or "").strip("*_` "), NAME_CHARS), "fields": {}, "deep": line.lstrip().startswith("###")}, ""
            checks.append(now)
            continue
        if now is None or not line.strip() or line.lstrip().startswith("#"):
            continue
        found = _KEY_LINE.match(line)
        if found and found.group(1).lower() in KEYS:
            key = KEYS[found.group(1).lower()]
            if key == "result" and "result" in now["fields"] and result_of(now["fields"]["result"]) != result_of(found.group(2)):
                now["twice"] = True  # two Result lines that do not agree: none is read
            now["fields"][key] = found.group(2)
        elif key:
            now["fields"][key] = (now["fields"][key] + " " + line.strip())[:FIELD_CHARS * 2]  # a line that goes on
    out = []
    for item in checks:
        fields = item["fields"]
        if item["deep"] and not fields:  # `### Notes` with none of the lines of a check: text, no check
            continue
        runs, seen = [], set()
        for one in _RUN.finditer(fields.get("runs", "")):
            name = one.group(1).upper()
            if name not in seen:
                seen.add(name)
                word = _RUN_WORD.search(one.group(2) or "")
                runs.append({"e": name, "word": "" if not word else "FAIL" if word.group("bad") else "PASS"})
        runs = sorted(runs, key=lambda item: int(item["e"][1:]))[-MAX_RUNS:]
        fix, path = fields.get("fix", ""), ""
        place = _FIX_FILE.search(fix)
        if place:
            fix, path = fix[:place.start()], place.group(1)
        result = result_of(fields.get("result", ""))
        if item.get("twice"):
            result = ""
            notes.append({"code": "twice", "name": item["name"]})
        elif "result" not in fields:
            notes.append({"code": "missing", "name": item["name"]})
        elif not result:
            notes.append({"code": "result", "name": item["name"], "text": _clip(fields["result"], 60)})
        out.append({"name": item["name"], "expected": _clip(fields.get("expected", ""), FIELD_CHARS), "runs": runs, "result": result, "by_user": bool(result == "skip" and _USER.search(fields.get("result", "")) and not _NOBODY.search(fields.get("result", ""))),
                    "got": _clip(fields.get("got", ""), FIELD_CHARS), "why": _clip(fields.get("why", ""), FIELD_CHARS), "fix": _clip(fix, FIELD_CHARS), "fix_file": path[:300]})
    many = [note for note in notes if note["code"] == "many"]
    return {"checks": out, "notes": many + [note for note in notes if note["code"] != "many"][:MAX_NOTES]}


def stamp_of(value: str) -> float:
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except ValueError:
        return 0.0


def newer_code(root: Path, task: str, since: float) -> List[str]:
    """The files of `DEV/` written after `since` that the task changed (not as fetched): the record is older than the code. Also the rule of the check gate (`completion.self_test`)."""
    base, later = tasks.base_dir(root, task), []
    for key, path in task_ops.dev_files(root, task):
        try:
            if path.stat().st_mtime <= since:
                continue
            if (base / key).is_file() and common.sha256_file(base / key) == common.sha256_file(path):
                continue
        except OSError:
            continue
        later.append(f"{tasks.DEV_NAME}/{key}")
    return later


def all_skipped(root: Path, task: str) -> bool:
    """The person skipped every check DEV could show: each one is SKIPPED by their word or left for IST, and at least one is SKIPPED by their word."""
    try:
        with open(tasks.task_dir(root, task) / FILE, "rb") as handle:
            checks = parse(handle.read(CAP).decode("utf-8-sig", errors="replace"))["checks"]
    except OSError:
        return False
    return any(one["by_user"] for one in checks) and all(one["by_user"] or one["result"] == "ist" for one in checks)


def pictures_of(folder: Path, items: List[Dict[str, Any]]) -> Dict[str, List[str]]:
    """The pictures of each run, from its results file (`![..](..)` under it), as paths from the task folder: only a picture file that is there, inside `RUNS/` or `TEST/`."""
    found: Dict[str, List[str]] = {}
    texts: Dict[str, str] = {}
    for item in items:
        name = item.get("file") or ""
        if name not in texts:
            try:
                texts[name] = (folder / name).read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                texts[name] = ""
        text = texts[name]
        heads = list(re.finditer(r"^## Run (\d+)(?:\s*\((E\d+)\))?\s*$", text, re.MULTILINE))
        for number, head in enumerate(heads):
            if head.group(2) == item["id"]:
                section = text[head.end():heads[number + 1].start() if number + 1 < len(heads) else len(text)]
                paths = []
                for raw in _PICTURE.findall(section):
                    clean = mdtree.task_path(Path(name).parent.as_posix(), raw)
                    if clean and clean.split("/", 1)[0] in ("RUNS", "TEST") and (folder / clean).is_file() and clean not in paths:
                        paths.append(clean)
                found[item["id"]] = paths[:PICTURES]
    return found


def _tables(view: Any) -> List[Dict[str, Any]]:
    if not isinstance(view, dict) or view.get("kind") != "tables":
        return []
    return [{"columns": [str(name) for name in one["columns"]], "rows": [[str(cell) for cell in row] for row in one["rows"][:ROWS]], "total": one.get("total", len(one["rows"]))} for one in view.get("sets", [])[:5]]


def run_view(item: Dict[str, Any], word: str, pictures: List[str]) -> Dict[str, Any]:
    """One run the check names, from the saved run `item` (`evidence.listing`); `word` is what TEST.md says of it (PASS, FAIL or none)."""
    if item is None:
        return {}
    steps = item.get("steps") or []
    parts = [{"command": step["command"], "output": step["output"], "view": step.get("output_view")} for step in steps] or [{"command": item.get("command") or "", "output": item.get("output") or "", "view": item.get("output_view")}]
    return {"command": _clip_block("\n".join(part["command"] for part in parts), RUN_CHARS), "output": _clip_block("\n".join(part["output"] for part in parts if part["output"]), RUN_CHARS),
            "tables": [table for part in parts for table in _tables(part["view"])][:5], "pictures": pictures}


def _clip_block(text: str, limit: int) -> str:
    text = str(text or "").strip()
    return text if len(text) <= limit else text[:limit] + "\n…"


def state_of(check: Dict[str, Any], runs: List[Dict[str, Any]], older: str, round_old: bool = False) -> Dict[str, str]:
    """`{state, why}`. A PASS is proven only when its last run is saved, did not fail, and is not older than the code (`older`: the files, as one text; "" when it is not)."""
    result = check["result"]
    if result == "pass" and round_old:
        return {"state": "old", "why": "before_round"}
    if result == "fail":
        return {"state": "bad", "why": ""}
    if result == "skip":
        return {"state": "skip", "why": ""}
    if result == "ist":
        return {"state": "ist", "why": ""}
    if result != "pass":
        return {"state": "unknown", "why": ""}
    if not runs:
        return {"state": "old", "why": "no_run"}
    last = runs[-1]
    if not last["found"]:
        return {"state": "old", "why": "missing_run"}
    if last["word"] == "FAIL":
        return {"state": "old", "why": "last_failed"}
    if str(last.get("env") or ENV).upper() != ENV:  # the page says what passed on DEV
        return {"state": "old", "why": "other_env"}
    if older:
        return {"state": "old", "why": "older"}
    return {"state": "again" if any(one["word"] == "FAIL" for one in runs[:-1]) else "good", "why": ""}


def view(root: Path, task: str, data: Dict[str, Any], saved: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """`desk.checks`: None for a kind that has no Test page; else `{there, checks, notes, counts, passed, total, last}`. `saved`: `evidence.listing(root, task)`."""
    if data.get("kind") not in KINDS:
        return None
    folder = tasks.task_dir(root, task)
    path = folder / FILE
    out: Dict[str, Any] = {"there": False, "checks": [], "notes": [], "counts": {name: 0 for name in _STATES}, "passed": 0, "total": 0, "last": ""}
    try:
        with open(path, "rb") as handle:
            raw = handle.read(CAP + 1)
    except OSError:
        return out
    out["there"] = True
    if len(raw) > CAP:
        raw = raw[:CAP]
        out["notes"].append({"code": "cut", "kb": CAP // 1024})
    found = parse(raw.decode("utf-8-sig", errors="replace"))
    out["notes"] += found["notes"]
    by_id = {item["id"]: item for item in saved}
    wanted = [one["e"] for check in found["checks"] for one in check["runs"] if one["e"] in by_id]
    pics = pictures_of(folder, [by_id[name] for name in dict.fromkeys(wanted)])
    cache: Dict[float, str] = {}
    began = stamp_of(data.get("round_started_at") or "") if int(data.get("round") or 1) > 1 else 0.0  # a new round: what was run before it is the last round's
    for check in found["checks"]:
        runs = []
        for one in check["runs"]:
            item = by_id.get(one["e"])
            runs.append({"e": one["e"], "word": one["word"], "found": item is not None, **({"env": item["env"], "at": item["at"], "by": item["by"], **run_view(item, one["word"], pics.get(one["e"], []))} if item else {})})
        older, round_old = "", bool(began and runs and runs[-1]["found"] and 0 < stamp_of(runs[-1]["at"]) < began)
        if check["result"] == "pass" and not round_old and runs and runs[-1]["found"]:
            since = stamp_of(runs[-1]["at"])
            if since not in cache:
                cache[since] = ", ".join(newer_code(root, task, since)[:5]) if since else ""
            older = cache[since]
        said = state_of(check, runs, older, round_old)
        out["counts"][said["state"]] += 1
        out["checks"].append({"name": check["name"], "state": said["state"], "why_not": said["why"], "files": older, "expected": check["expected"], "got": check["got"], "why": check["why"], "fix": check["fix"],
                              "fix_file": check["fix_file"], "by_user": check["by_user"], "runs": runs, "picture": any(one.get("pictures") for one in runs)})
    out["total"] = len(out["checks"])
    out["passed"] = out["counts"]["good"] + out["counts"]["again"]
    out["last"] = max((one["at"] for check in out["checks"] for one in check["runs"] if one.get("at")), default="")
    return out
