"""What a script can hold the reviewer to (1.5.31). The reviewer's judgment itself is not checked here: only its form.

  done_items    the numbered items of "Done when" in REQ.md: `[T1]` shown by the task files, `[R1] DEV: ...` shown by a
                run the person does before the write-back, `[A1]` shown after the write-back (not the reviewer's)
  missing_runs  the environments of the R items with no file in `RUNS/<env>/` yet: the check of the whole result is refused
  check         the findings of a FAIL: one whose basis is only A items, or whose file does not exist, is
                dropped; a wrong line is kept and marked (`wrong_line`); a FAIL with no finding left is invalid (the check is given back, up to a limit)

A REQ.md without numbered items is checked as before: only `file:line` is looked at.

1.9.6 (Q17): the reviewer of a middle checkpoint judges only its own steps. What belongs to the whole task or to a later step goes in a closing block `Later:` (bullets). It is not a FAIL:
  split_later   the answer without that block, and the bullets of the block
  (1.9.7) every bullet is carried to the last checkpoint as written; none is read as a finding
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core import tasks

RUNS_DIR = "RUNS"
_DONE_HEADINGS = ("done when", "做完的标准")
_HEADING = re.compile(r"^(#{1,6})\s*(.*?)\s*$")
_ITEM = re.compile(r"\[([TRA])(\d{1,3})\]")
_RUN_ENV = re.compile(r"\[R(\d{1,3})\]\s*`?([A-Za-z][A-Za-z0-9_-]{0,39})`?\s*[:：]")
_CITED = re.compile(r"(?<![A-Za-z0-9])\[?([TRA])(\d{1,3})\]?(?![A-Za-z0-9])")  # an item named in a basis, with or without its brackets
_PLACEHOLDER = re.compile(r"\[[TRA]\d{1,3}\]\s*<")  # an item that opens with `<`: still the template's (wider than `tasks.PLACEHOLDER`, which also takes the nested `<ENV>` line: the two agree on every line of the template)
_BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.*)$")
_BASIS = re.compile(r"\|\s*(?:basis|依据)\s*[:：]", re.IGNORECASE)
_PLACE = re.compile(r"^\s*[`*]*([^\s`*|](?:[^`*|\n]*?[^\s`*|])?):(\d+)(?:\s*[-–]\s*\d+)?[`*]*(?=[\s,;:)]|$)")  # markdown marks around it are allowed; W4-25: the path may hold spaces (`Stored Procedures/`)
MAX_LINES_BYTES = 20 * 1024 * 1024
MAX_SEARCH = 5000  # files of a task folder looked through for a bare file name


def done_items(root: Path, task: str) -> Dict[str, Any]:
    """The numbered items of the "Done when" section (either language), by group. `envs`: the environment of each R item, upper case. `text`: the words of each item."""
    found: Dict[str, Any] = {"T": [], "R": [], "A": [], "envs": {}, "text": {}}
    try:
        text = (tasks.task_dir(root, task) / tasks.REQ_FILE).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return found
    inside, level = False, 0
    for line in text.splitlines():
        heading = _HEADING.match(line)
        if heading:
            depth, title = len(heading.group(1)), heading.group(2).strip("*_ ").lower()
            if title in _DONE_HEADINGS:
                inside, level = True, depth
                continue
            if inside and depth <= level:
                inside = False
            continue
        if not inside or _PLACEHOLDER.search(line):
            continue  # a line of the template left as it was is not an item
        for group, number in _ITEM.findall(line):
            name = f"{group}{int(number)}"
            words = _ITEM.sub("", _BULLET.sub(r"\1", line), count=1).strip(" :：")
            if tasks._NOTHING.match(words):
                continue  # `- [A1] none`: the template's slot, answered with "none": no item
            if name not in found[group]:
                found[group].append(name)
                found["text"][name] = words
        for number, env in _RUN_ENV.findall(line):
            found["envs"][f"R{int(number)}"] = env.upper()
    return found


_LATER = re.compile(r"^[\s#>*_-]*Later\s*[:：][\s*_]*(.*?)[\s*_]*$", re.IGNORECASE)
LATER_ITEMS = 12
LATER_SHOWN = 300


def split_later(answer: str) -> Tuple[str, List[str]]:
    """`(answer without the Later block, the items of the block)`. The block starts at a line `Later:` and runs to the end; its items are the bullets (a line that runs on belongs to the bullet before),
    else the lines after it, else what stands on the `Later:` line itself. No such line: `(answer, [])`."""
    lines = answer.splitlines()
    for number, line in enumerate(lines):
        found = _LATER.match(line)
        if not found:
            continue
        rest = lines[number + 1:]
        items: List[str] = []
        going = False
        for text in rest:
            bullet = _BULLET.match(text)
            if bullet:
                items.append(bullet.group(1).strip())
                going = True
            elif going and text.strip():
                items[-1] += " " + text.strip()
            else:
                going = False
        if not items:
            items = [text.strip() for text in rest if text.strip()]
        if not items and found.group(1):
            items = [found.group(1).strip()]
        return "\n".join(lines[:number]), [item[:LATER_SHOWN] for item in items if item][:LATER_ITEMS]
    return answer, []



def has_run(root: Path, task: str, env: str) -> bool:
    """A file is under `RUNS/<env>/` (the folder in any case): the result of a run in that environment is saved."""
    runs = tasks.task_dir(root, task) / RUNS_DIR
    for folder in runs.iterdir() if runs.is_dir() else []:
        if folder.is_dir() and folder.name.upper() == env.upper():
            return any(path.is_file() and not path.is_symlink() for path in folder.rglob("*"))
    return False


def not_run(root: Path, task: str) -> Dict[str, Any]:
    """The runs the user said not to do (`accept.skip_runs`): `{ENV: {at, why, what}}`."""
    found = (tasks.read(root, task) or {}).get("not_run")
    return {str(env).upper(): item for env, item in found.items() if isinstance(item, dict)} if isinstance(found, dict) else {}


def missing_runs(root: Path, task: str, items: Optional[Dict[str, Any]] = None) -> List[str]:
    """The environments named by R items that have no file under `RUNS/<env>/` (any case) yet."""
    items = items if items is not None else done_items(root, task)
    if not items["R"]:
        return []
    runs = tasks.task_dir(root, task) / RUNS_DIR
    skipped = set(not_run(root, task))
    envs, anything = set(skipped), bool(skipped)  # K2: a run the user said not to do is not missing (an R item that names no environment: any skip will do, as any file does)
    for path in runs.rglob("*") if runs.is_dir() else []:
        if path.is_file() and not path.is_symlink():
            anything = True
            parts = path.relative_to(runs).parts
            if len(parts) > 1:
                envs.add(parts[0].upper())
    wanted = sorted({items["envs"].get(name, "") for name in items["R"]})
    missing = [f"{RUNS_DIR}/{env}/" for env in wanted if env and env not in envs]
    if "" in wanted and not anything:  # an R item that names no environment: any file in RUNS/ will do
        missing.append(f"{RUNS_DIR}/")
    return missing


def findings(answer: str) -> List[Dict[str, Any]]:
    """The finding lines of an answer: bullets that carry a `| basis:` part (the others are evidence). A bullet may run on over the next lines."""
    bullets: List[str] = []
    going = False
    for line in answer.splitlines():
        found = _BULLET.match(line)
        if found:
            bullets.append(found.group(1).strip())
            going = True
        elif going and line.strip() and not line.lstrip().startswith("#"):
            bullets[-1] += " " + line.strip()
        else:
            going = False
    out = []
    for text in bullets:
        split = _BASIS.search(text)
        if not split:
            continue
        place = _PLACE.match(text[:split.start()])
        out.append({
            "text": text, "file": place.group(1).strip("`'\"") if place else "", "line": int(place.group(2)) if place else 0,
            "basis": text[split.end():].strip(),
        })
    return out


def _bases(root: Path) -> List[Path]:
    found = [root]
    try:
        from core import targets

        found += [repo.path for _name, repo in sorted(targets.load(root).repos.items())]
    except Exception:  # noqa: BLE001 - a broken targets policy: only the harness and the task folder are looked in
        pass
    return found


def _lines(path: Path) -> int:
    try:
        if path.stat().st_size > MAX_LINES_BYTES:
            return 1 << 30  # too big to count: any line is taken
        data = path.read_bytes()
    except OSError:
        return -1
    return data.count(b"\n") + (0 if data.endswith(b"\n") or not data else 1)


def place_lines(root: Path, task: str, name: str) -> int:
    """The most lines of a file the reviewer may mean by `name`, or -1 when no such file is found.
    Looked for from the repository root, the task folder, the target repositories and the knowledge base, then as the end of a path inside the task folder."""
    name = name.replace("\\", "/")
    while name.startswith("./"):
        name = name[2:]
    if not name:
        return -1
    folder = tasks.task_dir(root, task)
    candidates = [Path(name)] if Path(name).is_absolute() else [base / name for base in [folder] + _bases(root)]
    best = max((_lines(path) for path in candidates if path.is_file()), default=-1)
    if best >= 0:
        return best
    tail = "/" + name.lower()
    seen = 0
    for path in folder.rglob("*") if folder.is_dir() else []:
        seen += 1
        if seen > MAX_SEARCH:
            break
        if path.is_file() and ("/" + path.relative_to(folder).as_posix().lower()).endswith(tail):
            best = max(best, _lines(path))
    return best


def check(root: Path, task: str, answer: str, items: Optional[Dict[str, Any]] = None, later: bool = False) -> Dict[str, Any]:
    """The findings of a FAIL as a script sees them. `dropped`: each with its text and why. `wrong_line`: kept findings whose line is not in the file. `invalid`: no finding is left. `later`: the answer is of a middle checkpoint, whose `Later:` block is not a finding."""
    if later:
        answer = split_later(answer)[0]
    items = items if items is not None else done_items(root, task)
    after = set(items["A"])
    dropped, wrong, kept = [], [], 0
    for item in findings(answer):
        cited = {f"{group}{int(number)}" for group, number in _CITED.findall(item["basis"])}
        why: Dict[str, Any] = {}
        if cited and cited <= after:
            why = {"why": "after", "items": sorted(cited)}
        elif not item["file"]:
            why = {"why": "no_place"}
        else:
            lines = place_lines(root, task, item["file"])
            if lines < 0:
                why = {"why": "no_file", "file": item["file"]}
            elif item["line"] < 1 or item["line"] > max(lines, 1):
                wrong.append({"text": item["text"][:300], "why": "wrong_line", "file": item["file"], "line": item["line"], "lines": lines})  # the file is there: the finding counts
        if why:
            dropped.append({"text": item["text"][:300], **why})
        else:
            kept += 1
    return {"dropped": dropped, "wrong_line": wrong, "kept": kept, "invalid": kept == 0}
