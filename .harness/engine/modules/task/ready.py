"""What the Enter screen of the board asks (`/api/ready`, 1.6 B86): is everything the board needs in place? One line for each check, as data; the page says it in words.

Two blocks (1.7.38, block B).
- REQUIRED, Harness & Local: this copy is set up, this browser is paired, `harness doctor` has no error, Copilot is connected (1.8.34: four lines; VS Code is read inside the Copilot line, not as a line of its own). Every line must be ok before Enter is on:
  without one the harness cannot work here. They are `checks`, each with `group: "required"` and `blocking: true`, and a `level` for its dot: ok, grey, yellow, red.
- OPTIONAL, from the company: knowledge base, instructions, company skills, code standards, tool packs, connections, code repositories (`core/readyitems.py`). They never block. `optional` holds the items and the
  `problems` to look at; each problem has the place that mends it.
`problems.required` is what is not ok in the first block (the red block of the board after Enter), and `button` is the one button of the Enter screen (the first thing that holds, or Enter; H6: the board runs its own
agent host, so VS Code only has to be installed).

Nothing here waits on the outside world, so the server never hangs on it:
- VS Code and Copilot are read from the cache of the link thread (`vslink`) and of the board's own agent host (`core.agenthost`), which own every `code` and `gh` command and its timeout.
- `harness doctor` takes about a second (a minute and more on a slow work computer): it runs once in a thread of its own, in a child process with a deadline (`board.doctor_seconds`), and its result is kept. A board started from a terminal starts it at once, before a page asks (1.6.104). It is run again only
  when it failed or found an error (and not sooner than RETRY_FAILED), or very late when it was clean. A poll only reads the kept result.
- The optional items are file listings, kept for a few seconds, and again at once when a policy, the sign-ins or the packs change.
A check that goes wrong itself is a line that failed with its reason, never an error of the request.
"""

from __future__ import annotations

import json
import re
import shutil
import os
import subprocess
import sys
import copy
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from core import acp, acpbridge, byokcost, config, ghauth, launchenv, messages, meter, netway, pace, readyitems, shortcmd, targets, tasks, treewatch, updatecheck, updatestate
from core import connections as conn_core
from core import reach, setup as setup_core, systems as outside

from . import bundlejob, cliway, reachcheck
from core import procrun

LINES = 6  # errors of doctor shown at the end of the setup
DOCTOR_TIMEOUT = 300.0  # seconds the child `doctor` may take; `board.doctor_seconds` in the policy `task` (1.6.104: 90 was too short for a work computer that took 80 s)
DOCTOR_LIMITS = (30.0, 1800.0)
RETRY_FAILED = (60.0, 120.0, 300.0, 600.0)  # 1.7.45: a doctor that failed or found errors is run again after 1, 2, 5, then every 10 minutes (it was every 20 s: on a busy work computer doctor ran without a stop); Check again, or a changed configuration file, runs it at once
RETRY_TIMEOUT = 600.0  # a doctor that gave no answer in time is run again after 10 minutes, not sooner: the computer was busy
REFRESH_CLEAN = 600.0  # a clean doctor is looked at again after this long (doctor-split: its records part; the setup part waits for SETUP_EVERY or a changed file)
SETUP_EVERY = 3600.0  # (doctor-split) a clean setup part is run again after this long even when no marked file changed: what the mark does not cover (the knowledge base's text, a skill) is still looked at
MARK_EVERY = 30.0  # (doctor-split) seconds the mark of the configuration files is kept: the answer is worked out every 2 s while a page watches, and the mark lists folders
FOLDERS_FOR = 10.0  # seconds the optional items are kept
REASON_MAX = 300
FRESH_FOR = 20.0  # 1.8.13: seconds after the page's last question that the answer is still worked out
KEEP_EVERY = 10.0  # 1.8.13: the pause between two answers worked out (2 s until 1.9.1). 1.9.2 (P3): 10 s, while an Enter screen is in front (`latest(live)`); a change the board itself makes (`dirty`: Check again, a sign-in, a setting) ends the pause at once
FIRST_WAIT = 5.0  # 1.8.13: how long the first question waits for the first answer
GH_KEEP = 20.0  # 1.8.x: seconds what gh said (found, signed in, as whom) is kept; a sign-in that ends, or a folder given, asks again at once
GH_KEEP_OK = 300.0  # 1.8.x: a signed-in answer seen by a page that does not watch the checks is kept this long (it was 20 s: gh started twice every 21 s for ever on a board page); not signed in, failed or live: GH_KEEP
QUIET_EVERY = 900.0  # 1.8.x: a page that does not watch the checks (the board's red block, a task page) gets the kept answer; it is worked out again at most this often for such askers (15 min, the person's choice 2026-11-25: on a slow computer one pass is 10 s of work; the Enter screen, Settings and anything the board itself changes still ask at once)
WAIT_EVERY = 15.0  # a kept answer whose Copilot line waits (`state: wait`: it comes by itself, e.g. the agent host starting) is worked out again after this, not QUIET_EVERY: the link coming up marks nothing stale (H12)
QUIET_LIMIT = QUIET_EVERY + 300.0  # 1.8.x: a kept answer older than this that could not be worked out again is shown as not known (checking), never as it was
MODELS_GRACE = 30.0  # 1.8.x: seconds after gh's token was handed in which "no model yet" is still waiting; after that the host refused it
VSCODE_PAGE = "https://code.visualstudio.com/"
SLOW_ANSWER = 3.0  # 1.8.13: an answer that took longer is written to the board's log, with the time of each part


EFFECTS = {"kb": "ready.effect.kb", "instructions": "ready.effect.instructions", "skills": "ready.effect.skills", "standards": "ready.effect.standards", "packs": "ready.effect.packs", "connections": "ready.effect.connections", "repos": "ready.effect.repos"}  # what is lost while an item is not set up (O1)
NOTES = {"kb": "ready.note.kb", "instructions": "ready.note.instructions", "skills": "ready.note.skills", "standards": "ready.note.standards", "packs": "ready.note.packs", "connections": "ready.note.connections", "repos": "ready.note.repos"}  # the words of its dot on the gear
BUTTONS = {"pair": "ready.btn.pair", "setup": "ready.btn.setup", "program": "ready.btn.program", "doctor": "ready.btn.doctor", "signin": "ready.btn.signin", "signing": "ready.btn.signing", "preparing": "ready.btn.preparing", "restart-host": "ready.btn.restart-host",
           "wait": "ready.btn.wait", "check": "ready.btn.check", "enter": "ready.btn.enter"}  # the label of each kind of the middle button
RED_FIX = {"signin": "signin", "refused": "signin", "no-gh": "get-gh", "no-code": "get-vscode", "cli-failed": "restart", "cli-unguarded": "restart"}  # the board's red block (readybar.js): the fix button of a Copilot line, by its reason
KNOWN_FAIL = {"setup": ("new",), "paired": ("unpaired",), "doctor": ("failed", "errors", "stale"), "copilot": ("no-code", "off", "no-gh", "gh-broken", "signin", "refused", "host-failed", "cli-failed", "cli-unguarded")}  # the reasons a failed required line can have that the button and the red block know; any other (`error`: the check itself broke) is shown, never left as "Checking…"
WHAT = {"setup": "ready.what.setup", "paired": "ready.what.paired", "doctor": "ready.what.doctor", "copilot": "ready.what.copilot"}  # the name of a required line, for the text of one that could not be checked
PROGRAM_PAGES = {"vscode": "https://code.visualstudio.com/download", "gh": ghauth.DOWNLOAD_PAGE}


def short(text: Any) -> str:
    one = " ".join(str(text).split())
    return one if len(one) <= REASON_MAX else one[: REASON_MAX - 1] + "…"


def clip(text: str, size: int) -> str:
    """At most `size` characters, cut at the end of a sentence or between words, never inside a word."""
    if len(text) <= size:
        return text
    head = text[:size]
    end = head.rfind(". ")
    if end >= size // 2:
        return head[:end + 1]
    return head[:head.rfind(" ")].rstrip(" ,;:(") + "…" if " " in head else head[:size - 1] + "…"


def plain(text: Any) -> str:
    """Words of the engine for a person at a page: the marks that are for a terminal are left out."""
    return str(text).replace("`", "")


def setup_done(root: Path) -> bool:
    """Is this copy set up? The rule is `core.setup.set_up` (the wizard's mark uses it too)."""
    return setup_core.set_up(root)


def doctor_seconds(root: Path) -> float:
    """The deadline of the child `doctor`: `board.doctor_seconds` of the policy `task` (DOCTOR_TIMEOUT when it is not set or not a number), times the pace factor,
    kept between DOCTOR_LIMITS. 1.8.15: the value is scaled too, as `git_timeout_seconds` is: the shipped policy sets 300, written for a quick computer."""
    value = (config.policy_or_empty(root, "task").get("board") or {}).get("doctor_seconds")
    base = DOCTOR_TIMEOUT if isinstance(value, bool) or not isinstance(value, (int, float)) else float(value)
    return min(max(pace.scaled(base), DOCTOR_LIMITS[0]), DOCTOR_LIMITS[1])


def crash_words(stderr: str, root: Path) -> str:
    """What a crashed `doctor` says, with where: `modules/gate/pin.py:1: SyntaxError: invalid syntax` (the last file and line of its traceback, from the root, and the last line of it); the last line alone when there is no file."""
    lines = stderr.strip().splitlines()
    if not lines:
        return ""
    for line in lines:  # `cli.py` already says it in one sentence when the engine cannot load (the file, the line and the fault)
        if line.startswith("harness: the engine cannot load: "):
            return line[len("harness: the engine cannot load: "):]
    found = [re.match(r'\s*File "(.+?)", line (\d+)', line) for line in lines]
    frame = next((item for item in reversed(found) if item), None)
    if frame is None:
        return lines[-1]
    name = frame.group(1)
    try:
        name = Path(name).resolve().relative_to(Path(root).resolve() / ".harness" / "engine").as_posix()
    except (ValueError, OSError):
        pass
    return f"{name}:{frame.group(2)}: {lines[-1]}"


class _Done:
    def __init__(self, returncode: int, stdout: bytes, stderr: bytes) -> None:
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


def _run_with_steps(command: List[str], root: Path, env: Dict[str, str], flags: int, timeout: float, progress: Callable[[int, int, str], None]) -> _Done:
    """The child `doctor`, its stderr read line by line while it runs: a line `doctor.PROGRESS_MARK <done>/<total> <step>` goes to `progress`, the rest is kept as its stderr (1.7.43)."""
    child = subprocess.Popen(command, cwd=str(root), stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, env=env, creationflags=flags, **({} if os.name == "nt" else {"start_new_session": True}))  # its own group: at the deadline doctor and what it started end together (1.7.45)
    out: List[bytes] = []
    err: List[bytes] = []

    def read_err() -> None:
        for raw in iter(child.stderr.readline, b""):  # type: ignore[union-attr]
            words = raw.decode("utf-8", errors="replace").split(None, 2)
            if len(words) >= 2 and words[0] == PROGRESS_MARK and "/" in words[1]:
                done, _, total = words[1].partition("/")
                try:
                    progress(int(done), int(total), words[2].strip() if len(words) > 2 else "")
                except (ValueError, Exception):  # noqa: BLE001 - a progress line is a helper: never a reason to fail doctor
                    pass
                continue
            err.append(raw)

    readers = [threading.Thread(target=read_err, daemon=True), threading.Thread(target=lambda: out.append(child.stdout.read()), daemon=True)]  # type: ignore[union-attr]
    for reader in readers:
        reader.start()
    try:
        code = child.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        procrun.end_tree(child)  # 1.7.45: not doctor alone; a probe it started (sqlcmd, az, git) would stay and keep the computer busy
        child.wait()
        raise
    for reader in readers:
        reader.join(5)
    for pipe in (child.stdout, child.stderr):
        if pipe is not None:
            pipe.close()
    return _Done(code, b"".join(out), b"".join(err))


PROGRESS_MARK = "harness-doctor-step"  # the line `doctor` writes on stderr at each step when HARNESS_DOCTOR_PROGRESS is set (1.7.43): the same word as doctor.PROGRESS_MARK


def hook_events(text: str) -> List[str]:
    """(1.8.x, F13) The identities in the `hook-timeouts` mark of doctor's own run: a JSON list of strings, bounded. Anything else is none (the button is not shown)."""
    try:
        found = json.loads(text) if 0 < len(text) <= 200 * 320 else []
    except (ValueError, RecursionError):
        return []
    return found if isinstance(found, list) and len(found) <= 200 and all(isinstance(item, str) and 0 < len(item) <= 300 for item in found) else []


PARTS = ("setup", "records")  # (doctor-split) the two parts of doctor (`doctor.RECORD_STEPS`): the board runs both at its start and on Check again, then each by its own clock


def read_doctor(text: str, returncode: int, ran: str = "setup") -> Dict[str, Any]:
    """What a doctor run printed, kept by part: `{part: {"items": [[step number, kind, text]], "hooks": [...], "seen": "", "steps": n}}`. A line belongs to the step marked before it
    (`[MARK]  step <part>:<name>:<place>`, the place among all the steps); the lines before the first mark, and a doctor of before the parts (no marks), are of `setup`. `kind`: error, warn, company or copies."""
    parts: Dict[str, Dict[str, Any]] = {}
    current, number = (ran if ran in PARTS else "setup"), 0  # a line before any step mark (an unreadable registry) belongs to the part that ran
    kinds = (("[ERROR]", "error"), ("[WARN:company]", "company"), ("[WARN:copies]", "copies"), ("[WARN:hooks]", "seen"), ("[WARN]", "warn"))
    for line in text.splitlines():
        if line.startswith("[MARK]"):
            words = line[len("[MARK]"):].split(None, 1)
            if len(words) == 2 and words[0] == "step" and ":" in words[1]:
                pieces = words[1].strip().split(":")
                current = pieces[0] if pieces[0] in PARTS else "setup"
                number = int(pieces[2]) + 1 if len(pieces) > 2 and pieces[2].isdigit() else number + 1  # its place among all the steps: a part run alone sorts with the other part's kept lines
                parts.setdefault(current, {"items": [], "hooks": [], "seen": "", "steps": 0})["steps"] += 1
            elif len(words) == 2 and words[0] == "hook-timeouts":
                parts.setdefault(current, {"items": [], "hooks": [], "seen": "", "steps": 0})["hooks"] = hook_events(words[1])  # (1.8.x, F13) the identities of the preToolUse timeouts nobody acknowledged: the Acknowledge button hands them back
            continue
        for mark, kind in kinds:
            if line.startswith(mark):
                part = parts.setdefault(current, {"items": [], "hooks": [], "seen": "", "steps": 0})
                words = line[len(mark):].strip()
                if kind == "seen":  # the same events, acknowledged: a warning with their time and calls
                    part["seen"] = part["seen"] or words
                else:
                    part["items"].append([number, kind, words])
                break
    parts.setdefault("setup", {"items": [], "hooks": [], "seen": "", "steps": 0})
    errors = any(item[1] == "error" for part in parts.values() for item in part["items"])
    for name, part in parts.items():  # the exit code says only that a run found an error it printed no line for: it goes with one part, so that the next run of that part clears it
        part["code"] = returncode if not errors and name == (ran if ran in PARTS else "setup") else 0
    return parts


def summary(parts: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The answer of the doctor line from the kept parts, in the order the steps run (as one whole run says it): `{errors, first, failed, lines, warned, warning, company, company_n[, hooks, hooks_seen]}`."""
    items = sorted((item for part in parts for item in part["items"]), key=lambda item: item[0])  # stable: a step's lines keep their order
    errors = [text for _number, kind, text in items if kind == "error"]
    warnings = [text for _number, kind, text in items if kind == "warn"]
    company = [text for _number, kind, text in items if kind == "company"]  # about the company's content: they go with the Optional block
    copies = [text for _number, kind, text in items if kind == "copies"]  # the copies differ: the board counts them itself, with a Sync button (readyitems.sync_item)
    noted = warnings + company + copies
    code = max((int(part.get("code") or 0) for part in parts), default=0)
    result = {"errors": len(errors) if errors else (1 if code else 0), "first": short(errors[0]) if errors else "", "failed": "", "lines": [short(line) for line in errors[:LINES]], "warned": len(noted), "warning": clip(" ".join(noted[0].split()), REASON_MAX) if noted else "", "company": [short(line) for line in company[:LINES]], "company_n": len(company)}
    hooks = [event for part in parts for event in part.get("hooks") or []]
    if hooks:  # F13: only when there is something, so the shape of the answer stays as it was
        result["hooks"] = hooks
    seen = next((part["seen"] for part in parts if part.get("seen")), "")
    if seen:
        result["hooks_seen"] = clip(" ".join(seen.split()), REASON_MAX)
    return result


def run_doctor(root: Path, timeout: Optional[float] = None, progress: Optional[Callable[[int, int, str], None]] = None, part: str = "") -> Dict[str, Any]:
    """`doctor` in a child process: `{errors, first, failed, ...}` (see `summary`), with `parts`: what each part said, for the board to keep apart. `failed`: why it could not be run or read (empty when it ran). Never raises.
    `progress(done, total, step)` (1.7.43): called at each step while it runs, for the Enter screen's bar: on a work computer it takes a minute or more. `part` (doctor-split): `setup` or `records` runs that part only."""
    timeout = doctor_seconds(root) if timeout is None else timeout
    command = [sys.executable, str(root / ".harness" / "engine" / "cli.py"), "doctor"]
    flags = (getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)) if os.name == "nt" else 0  # 1.7.45: below normal, and what it starts too: VS Code and Copilot come first
    if os.name != "nt" and shutil.which("nice"):
        command = ["nice", "-n", "10", *command]
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PATH=shortcmd.fresh_path(), HARNESS_DOCTOR_TOPICS="1")  # what a new terminal sees: the person may have added the short command after the board started
    env.pop("HARNESS_DOCTOR_PART", None)
    if part in PARTS:
        env["HARNESS_DOCTOR_PART"] = part
    try:
        if progress is not None:
            env["HARNESS_DOCTOR_PROGRESS"] = "1"
            done: Any = _run_with_steps(command, root, env, flags, timeout, progress)
        else:
            done = procrun.run(command, cwd=str(root), capture_output=True, timeout=timeout, env=env, creationflags=flags, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return {"errors": 0, "first": "", "failed": f"no answer in {timeout:g} s", "timeout": timeout}
    except (OSError, subprocess.SubprocessError) as error:
        return {"errors": 0, "first": "", "failed": short(f"{type(error).__name__}: {error}")}
    text = done.stdout.decode("utf-8", errors="replace")
    errors = [line for line in text.splitlines() if line.startswith("[ERROR]")]
    if not errors and done.returncode != 0 and '"errors"' not in text:  # it did not get as far as its summary line
        return {"errors": 0, "first": "", "failed": short(crash_words(done.stderr.decode("utf-8", errors="replace"), root) or f"exit code {done.returncode}")}
    parts = read_doctor(text, done.returncode, part)
    if part in PARTS:
        parts = {part: parts.get(part) or {"items": [], "hooks": [], "seen": "", "steps": 0, "code": done.returncode}}
    return {**summary(list(parts.values())), "parts": parts}


BUSY_FOR = 10.0  # 1.9.20: seconds a count of the tasks at work is kept for the update line of /api/ready (it reads every open task; the answer waits for nothing)
UPDATE_WHY = ("network", "timeout", "git", "badzip", "version", "write", "mixed", "busy")  # the failure codes of the self-update (.harness/contracts/update/README.md)


class Ready:
    REQUIRED = ("setup", "paired", "doctor", "copilot")  # Harness & Local: every one must be ok before Enter (1.7.38; 1.8.34: VS Code is no line of its own, the Copilot line holds it)

    def __init__(self, root: Path, link: Any, doctor: Optional[Callable[[Path], Dict[str, Any]]] = None, clock: Callable[[], float] = time.monotonic, checker: Any = None) -> None:
        self.root = root
        self.link = link
        self.doctor = doctor or run_doctor
        self.clock = clock
        self.lock = threading.Lock()
        self.found: Optional[Dict[str, Any]] = None  # the kept result of doctor
        self.steps: Dict[str, Any] = {}  # where the doctor that runs is: done, total, step, began (1.7.43)
        self.mark_seen: Optional[str] = None  # the mark of the configuration files when doctor's setup part last started (`config_mark`)
        self.mark_kept: Optional[tuple] = None  # (doctor-split) (when, mark): `config_mark` worked out at most every MARK_EVERY
        self.parts: Dict[str, Dict[str, Any]] = {}  # (doctor-split) by part: {"data": what it said (`read_doctor`), "at": when, "misses": runs in a row with errors}; empty for a doctor that gives no parts (a test's)
        self.running_part = ""  # "all", "setup" or "records": what the doctor that runs is
        self.misses = 0  # doctor runs in a row that failed or found errors: the wait before the next one grows (RETRY_FAILED)
        self.at = 0.0
        self.running = False
        self.busy_of: Optional[Callable[[], List[str]]] = None  # 1.9.20 (self-update): the tasks at work now (the board sets `working_tasks`); read for the update line only while a release is offered or an upgrade runs
        self.code_of: Optional[Callable[[], str]] = None  # 1.9.20: the pairing code of the restart (the board sets it)
        self.busy_kept: Optional[tuple] = None  # 1.9.20: (when, count) of the last `busy_of`: it reads every open task, so a count up to BUSY_FOR s old is used
        self.started = ""  # 1.8.23: the release number this board process started with (the board sets it); "" in a test without a board
        self.kept: Optional[Dict[str, Any]] = None  # 1.8.13: the last answer of `keep_fresh`
        self.confirmed = 0  # bumped by `setup_now_done`: an answer worked out before that read `setup_done` too early
        self.asked_at = -1e9
        self.looking: Optional[Callable[[], bool]] = None  # 1.9.x (hub core): true while a page is connected and in front (`boardlook.Looks.watching`); the board sets it. None: the thread works as it did
        self.worker: Optional[threading.Thread] = None
        self.first = threading.Event()
        self.took: Dict[str, float] = {}
        self.asked_again = False  # 1.8.13: the running doctor was asked for by Check again: its line shows the bar, not the old answer
        self.optional_kept: Any = None  # (what the items read, when, the answer)
        self.checker = checker or reachcheck.Checker(root)  # the board's own look at the connections (1.7.19)
        self.bundle = bundlejob.Auto(root)  # (1.8.34) the board puts its own here; the state of the certificate bundle that is made in the background
        self.gh_kept: Optional[Any] = None  # 1.8.x: (what `ghauth.check` said, when, the sign-in state then)
        self.gh_known: Dict[str, str] = {}  # 1.8.x: gh's version by its path: `gh --version` runs once per board run, until a path changes or `forget_gh`
        self.kept_at: Optional[float] = None  # 1.8.x: when `kept` was worked out (None: set by hand, taken as new)
        self.dirty = False  # 1.8.x: something the board knows changed (sign-in, setting, Check again): the next question of any page works the answer out again at once
        self.once: Optional[threading.Thread] = None  # 1.8.x: the one pass a page that does not watch the checks asks for
        self.mode = threading.local()  # 1.8.x: `live` of the pass that runs on this thread (no value: live, as before)

    # --- doctor: once, off the request thread ----------------------------------------------------------------------

    CONFIG_FILES = (".github/hooks/*.json", ".github/extensions/harness/*", ".github/agents/*.agent.md", ".github/skills/*/SKILL.md", ".harness/skills/*/SKILL.md", ".harness/policies/*.json", ".harness/registry.json", ".harness/toolpacks/*/toolpack.json", ".harness/toolpacks/*/types/*.json", ".harness/toolpacks/*/rules.json", "knowledge-base/company/tools/*.json",
                    "knowledge-base/company/tools/packs/*/toolpack.json", "knowledge-base/company/tools/packs/*/types/*.json", "knowledge-base/company/tools/packs/*/rules.json")  # the files whose change `doctor` may report (1.7.38, C13 FR 13)

    def config_mark(self) -> str:
        """A short mark of the configuration files (their names, sizes and times): when it changes, what doctor said is old, and the next question runs it again. Two stats for each file; never raises."""
        try:
            parts: List[str] = []
            for pattern in self.CONFIG_FILES:
                for path in sorted(self.root.glob(pattern)):
                    info = path.stat()
                    parts.append(f"{path.relative_to(self.root).as_posix()}:{info.st_size}:{info.st_mtime_ns}")
            return "|".join(parts)
        except Exception:  # noqa: BLE001 - a mark that cannot be made is no mark: the timer decides as before
            return ""

    def kept_mark(self) -> str:
        """`config_mark`, worked out again only after MARK_EVERY seconds (doctor-split)."""
        now = self.clock()
        kept = self.mark_kept
        if kept is not None and 0 <= now - kept[0] < MARK_EVERY:
            return kept[1]
        mark = treewatch.rested(("ready.config_mark", str(self.root)), self.config_mark)  # 1.9.2 (P3): the configuration files rest in the board's process: looked at for each generation (the start, 4 hours, a write of the harness itself)
        self.mark_kept = (now, mark)
        return mark

    def due(self, now: float, mark: str) -> str:
        """(doctor-split) What doctor runs now: "all" (none yet, Check again, a doctor that gives no parts), "setup" (a marked file changed, or its wait is over), "records" (its wait is over), both as "all", or ""."""
        changed = bool(mark) and mark != self.mark_seen
        if self.found is None or self.at <= -1e8 or set(self.parts) != set(PARTS):
            return "all" if self.found is None or self.at <= -1e8 or now - self.at >= self.next_wait() or changed else ""
        setup = changed or now - self.parts["setup"]["at"] >= self.part_wait("setup")
        records = now - self.parts["records"]["at"] >= self.part_wait("records")
        return "all" if setup and records else "setup" if setup else "records" if records else ""

    def part_wait(self, name: str) -> float:
        """Seconds after a part ran before it runs again: SETUP_EVERY / REFRESH_CLEAN when it was clean; else 1, 2, 5, then 10 minutes as it keeps finding errors (as `next_wait`)."""
        kept = self.parts[name]
        if not kept["errors"]:
            return SETUP_EVERY if name == "setup" else REFRESH_CLEAN
        return RETRY_FAILED[min(max(kept["misses"], 1), len(RETRY_FAILED)) - 1]

    def start_doctor(self) -> None:
        mark = self.kept_mark()
        with self.lock:
            if self.running:
                return
            which = self.due(self.clock(), mark)
            if not which:
                return
            self.running, self.running_part = True, which
            if which != "records":
                self.mark_seen = mark
        threading.Thread(target=self.run_doctor, name="ready-doctor", daemon=True).start()

    def next_wait(self) -> float:
        """Seconds after the last doctor before the next (1.7.45): 10 minutes when it was clean, or gave no answer in time; else 1, 2, 5, then 10 minutes as it keeps failing."""
        found = self.found or {}
        if not found.get("errors") and not found.get("failed"):
            return REFRESH_CLEAN
        if found.get("timeout"):
            return pace.scaled(RETRY_TIMEOUT)
        return RETRY_FAILED[min(max(self.misses, 1), len(RETRY_FAILED)) - 1]

    def note_step(self, done: int, total: int, step: str) -> None:
        with self.lock:
            self.steps = {"done": max(0, min(done, total)), "total": max(total, 0), "step": step[:60], "began": self.steps.get("began", self.clock())}

    def doctor_progress(self) -> Dict[str, Any]:
        """While the first doctor runs (1.7.43): `{progress: {done, total, step, seconds}}` for the Enter screen's bar; `total` 0 before its first step is told."""
        with self.lock:
            steps = dict(self.steps)
        if not steps:
            return {}
        return {"progress": {"done": steps.get("done", 0), "total": steps.get("total", 0), "step": steps.get("step", ""), "seconds": int(max(0.0, self.clock() - steps.get("began", self.clock())))}}

    def run_doctor(self) -> None:
        with self.lock:
            self.steps = {"done": 0, "total": 0, "step": "", "began": self.clock()}
            which = self.running_part or "all"
        began = time.monotonic()
        try:
            if self.doctor is run_doctor:
                found = run_doctor(self.root, progress=self.note_step, part="" if which == "all" else which)
            else:
                found = self.doctor(self.root)  # a doctor given by a test takes the root only (and may give parts)
        except Exception as error:  # noqa: BLE001 - a doctor that breaks is a line that failed, not a dead thread
            found = {"errors": 0, "first": "", "failed": short(f"{type(error).__name__}: {error}")}
        with self.lock:
            if found.get("timeout"):  # 1.7.45: where it stopped, and when it is tried again
                step = str(self.steps.get("step") or "") or "-"
                found = dict(found, failed=messages.text("ready.doctor.timeout", seconds=f"{found['timeout']:g}", step=step))
            now = self.clock()
            parts = found.pop("parts", None) if isinstance(found.get("parts"), dict) else None
            if parts is None or found.get("failed"):  # a failed run, or a doctor that gives no parts: one answer for the whole, as before the parts
                self.parts = {}
                self.misses = self.misses + 1 if found.get("errors") or found.get("failed") else 0
                self.found, self.at = found, now
            else:
                for name, data in parts.items():
                    errors = sum(1 for item in data["items"] if item[1] == "error") or (1 if data.get("code") else 0)  # its own error lines, or the exit code that went with it (`read_doctor`)
                    misses = (self.parts.get(name) or {}).get("misses", 0)
                    self.parts[name] = {"data": data, "at": now, "errors": errors, "misses": misses + 1 if errors else 0}
                if set(self.parts) == set(PARTS):
                    self.found = summary([self.parts[name]["data"] for name in PARTS])
                else:  # a part ran while the other is not known (no whole run kept): what it said is all there is
                    self.found = summary([self.parts[name]["data"] for name in PARTS if name in self.parts])
                self.misses = self.misses + 1 if self.found.get("errors") else 0
                self.at = now if which == "all" else self.at
            self.running, self.asked_again, self.running_part = False, False, ""
            errors = (self.found or {}).get("errors", 0)
        try:
            print(messages.text("ready.doctor.ran", part=which, seconds=f"{time.monotonic() - began:.1f}", errors=errors), flush=True)  # (doctor-split) one line in the board's log for each run: which part, how long
        except Exception:  # noqa: BLE001 - a log line is a helper
            pass

    # --- the required checks ---------------------------------------------------------------------------------------

    def vscode(self) -> Dict[str, Any]:
        """1.8.x: VS Code is installed (the board starts its agent host from it); it never has to be open."""
        found = self.link.installed()
        if not found["found"]:
            return {"state": "fail", "why": "off" if found.get("off") else "no-code", "download": VSCODE_PAGE}
        return {"state": "ok", "why": "ok", "version": found.get("version", "")}

    def gh_state(self, login: Dict[str, Any]) -> Dict[str, Any]:
        """What gh says (`ghauth.check`), kept GH_KEEP seconds; asked again at once when the sign-in the page started changed its state. Runs gh twice: on the answer's thread, never a request's."""
        now = self.clock()
        live = getattr(self.mode, "live", True)
        with self.lock:
            kept = self.gh_kept
            known = {} if live else dict(self.gh_known)
        keep = GH_KEEP_OK if (kept and not live and kept[0].get("signed_in") is True) else GH_KEEP  # 1.8.x: only a signed-in answer, and only for a page that does not watch the checks
        if kept and now - kept[1] < keep and kept[2] == login.get("state"):
            return kept[0]
        found = ghauth.check(self.root, launchenv.extra(self.root), known=known) if known else ghauth.check(self.root, launchenv.extra(self.root))
        with self.lock:
            self.gh_kept = (found, now, login.get("state"))
            if found.get("gh") and found.get("version"):
                self.gh_known = {found["gh"]: found["version"]}
            else:
                self.gh_known = {}
        return found

    def forget_gh(self) -> None:
        with self.lock:
            self.gh_kept = None
            self.gh_known = {}
            self.dirty = True

    def copilot(self, vscode: Dict[str, Any]) -> Dict[str, Any]:
        line = self.copilot_of(vscode)
        found = cliway.copilot(self.root)
        way = cliway.way(self.root, found)
        if found.get("found") or way["chosen"] == "cli":  # 1.10: the switch of Settings, You, Copilot shows only where Copilot CLI is (or was picked)
            line["cliway"] = {**way, "found": bool(found.get("found")), "version": found.get("version", ""), "path": found.get("path", ""),
                              "min": ".".join(str(part) for part in acp.MIN_VERSION), "waiting": list(getattr(self.link, "waiting_for", []) or [])}
        return line

    def copilot_of(self, vscode: Dict[str, Any]) -> Dict[str, Any]:
        """1.8.x: "Copilot signed in (gh)". Three things: gh is found, gh is signed in, the host has models once it got gh's token. `host` rides along while the agent host
        is being prepared (the download of a first start), whatever the rest says, so the page can show its progress beside a sign-in."""
        way = cliway.way(self.root)
        if way["way"] == "cli":  # 1.10: Copilot CLI needs neither VS Code nor gh
            return self.cli_line()
        if vscode["state"] == "fail":  # 1.8.34: VS Code missing or switched off (`no-code`, `off`) is the Copilot line failing; its button is the VS Code download
            return {"state": "fail", "why": vscode["why"], "download": vscode.get("download") or VSCODE_PAGE}
        if vscode["state"] != "ok":
            return {"state": "wait", "why": "vscode"}
        host = self.link.host_state()
        login = self.link.login_state()
        line = self.copilot_line(host, login)
        if host.get("state") in ("starting", "preparing"):
            line["host"] = {key: host.get(key) for key in ("state", "seconds", "downloaded_mb", "total_mb", "percent") if host.get(key) is not None}
        return line

    def cli_line(self) -> Dict[str, Any]:
        """1.10, the CLI way: Copilot CLI runs behind the board's bridge. `byok` and `copilot`: how many models each source gives (an API key, Copilot's quota);
        `providers`: the file of the API key seen from outside (found, private, path), never its contents; `unguarded`: chats whose harness extension did not load."""
        found = cliway.copilot(self.root)
        host = self.link.host_state()
        about: Dict[str, Any] = {"way": "cli", "cli_version": host.get("version") or found.get("version", ""), "cli_path": found.get("path", ""), "providers": found.get("providers") or {},
                                 "host_seconds": host.get("seconds"), "host_starts": host.get("starts"),
                                 "month": byokcost.month(self.root, acpbridge.home_of(self.root))}  # the API key's estimate of the month (each events file read again only when it changed)
        state = host.get("state")
        if state == "failed":
            return {"state": "fail", "why": "cli-failed", "detail": short(host.get("why", "")), **about}
        if state != "ready" or not self.link.status().get("ready"):
            return {"state": "wait", "why": "cli-starting", **about}
        models = self.link.model_list()
        byok = sum(1 for item in models if item.get("source") == "byok")
        about.update(byok=byok, copilot=len(models) - byok, unguarded=int(host.get("unguarded") or 0))
        if about["unguarded"]:  # a chat whose harness extension did not load has no gate: nothing goes on until Copilot CLI starts again
            return {"state": "fail", "why": "cli-unguarded", **about}
        if models:
            return {"state": "ok", "why": "ok", "n": len(models), **about}
        return {"state": "wait", "why": "models", **about}

    def copilot_line(self, host: Dict[str, Any], login: Dict[str, Any]) -> Dict[str, Any]:
        if login.get("state") in ("starting", "waiting"):
            return {"state": "wait", "why": "signing-in", "code": login.get("code", ""), "url": login.get("url", ""), "left": login.get("left"), "waited": login.get("waited")}
        gh = self.gh_state(login)
        if gh["why"] == "no-gh":
            return {"state": "fail", "why": "no-gh", "download": ghauth.DOWNLOAD_PAGE}
        if gh["why"] in ("cannot-run", "slow"):
            return {"state": "fail", "why": "gh-broken", "detail": gh["why"], "gh": gh["gh"]}
        if not gh["signed_in"]:
            out: Dict[str, Any] = {"state": "fail", "why": "signin", "gh": gh["gh"], "gh_version": gh["version"]}
            if login.get("state") in ("failed", "expired", "cancelled"):
                out.update(last=login["state"], detail=short(login.get("why", "")))  # how the sign-in the page started ended
                if login["state"] == "failed" and netway.about_network(login.get("why", "")):
                    out["net"] = True  # 1.9.22: gh could not reach GitHub: the page asks for the way, not for another sign-in
            return out
        about = {"login": gh["login"], "gh": gh["gh"], "gh_version": gh["version"], "host_version": host.get("version", ""), "host_seconds": host.get("seconds"), "host_last": host.get("last_took"), "host_starts": host.get("starts")}
        state = host.get("state")
        if state in ("stopped", "starting"):
            return {"state": "wait", "why": "host-starting", **about}
        if state == "preparing":
            return {"state": "wait", "why": "host-preparing", **about}
        if state == "failed":
            return {"state": "fail", "why": "host-failed", "detail": short(host.get("why", "")), **about}
        if state in ("no-code", "off"):  # VS Code went away after the probe
            return {"state": "fail", "why": state, "download": VSCODE_PAGE}
        if not self.link.status().get("ready"):
            return {"state": "wait", "why": "connecting", **about}
        listed = self.link.copilot()
        models = int(listed.get("models") or 0)
        if models:
            return {"state": "ok", "why": "ok", "n": models, **about}
        handed = self.link.signin_state()
        # 1.9.7 (C4): "Copilot lists no model" is what the host said, not what the board has not asked yet: after a lost connection the cache is empty until the host is read again (no page in front, no read)
        if handed.get("state") == "refused" or (handed.get("state") == "handed" and (handed.get("ago") or 0) >= pace.scaled(MODELS_GRACE) and listed.get("read", True)):
            return {"state": "fail", "why": "refused", **about}
        if handed.get("state") in ("no-gh", "not-signed-in", "cannot-run", "slow"):  # gh is signed in now, but was not when the host was opened: hand it now
            self.link.sign_in_again()
        return {"state": "wait", "why": "models", **about}

    def stale(self) -> Optional[Dict[str, str]]:
        """1.8.23: the release this board process started with, when the folder now holds another one (`{started, now}`), else None. The board runs in the background
        since 1.8.11, so an update of the folder no longer meets a start of the board: the guardrail files of the new release stay unaccepted (the hook refuses the agent's
        commands meanwhile) and the old code serves new pages. A restart of the board accepts them (`integrity.accept_on_start`)."""
        if not self.started:
            return None
        try:
            from core import registry

            now = str(registry.harness_version(self.root) or "")
        except Exception:  # noqa: BLE001 - a registry that cannot be read is doctor's to report
            return None
        return {"started": self.started, "now": now} if now and now != self.started else None

    def doctor_line(self) -> Dict[str, Any]:
        old = self.stale()
        if old:  # before anything doctor says: its errors after an update are this
            return {"state": "fail", "why": "stale", **old}
        self.start_doctor()
        with self.lock:
            found, again = self.found, self.running and self.found is not None and self.asked_again
        if found is None or again:  # 1.8.13: Check again shows the bar too; before, the old answer stayed until the new one came, so the press seemed to do nothing
            return {"state": "check", "why": "running", **self.doctor_progress()}
        if found["failed"]:
            return {"state": "fail", "why": "failed", "detail": found["failed"]}
        if found["errors"]:
            try:  # 1.9.8: doctor's own run counts changed guardrail files as an error too; the row then had no Accept, and the Enter screen had no way on (the person, 2026-12-05)
                import integrity

                stale = len(integrity.changes(self.root))
            except Exception:  # noqa: BLE001 - the line is shown without the button
                stale = 0
            return {"state": "fail", "why": "errors", "n": found["errors"], "detail": found["first"], **({"hooks": found["hooks"]} if found.get("hooks") else {}), **({"integrity": stale} if stale else {})}  # F13: the row has a button that acknowledges the timeouts of the hook
        try:
            from core import toolpacks

            clash = toolpacks.clash_lines(self.root)  # 1.7.38 (C11 T2-09): a company pack with the name of a factory pack is an error of `doctor`; the kept clean answer is older than the file, so it is looked at here (two folder listings)
        except Exception:  # noqa: BLE001 - a look at two folders must not break the line
            clash = []
        if clash:
            return {"state": "fail", "why": "errors", "n": len(clash), "detail": short(clash[0])}
        try:  # 1.7.38 (C13 FR 17a): a guardrail file that is not what the person accepted is an error of doctor too, and the hook refuses commands and writes meanwhile: the screen says so at once, not when doctor runs again
            import integrity

            changed = integrity.changes(self.root)
            listed = integrity.read(self.root) if changed else None
        except Exception:  # noqa: BLE001
            changed, listed = [], None
        if changed:
            was, now = str((listed or {}).get("harness") or ""), integrity._registry_version(self.root)  # noqa: SLF001
            files = ", ".join(changed[: integrity.SHOWN])
            words = messages.text("doctor.integrity.upgrade.board", n=len(changed), files=files, was=was, now=now) if was != now else messages.text("doctor.integrity.changed.board", n=len(changed), files=files)  # no command text on a page (FR2 8)
            return {"state": "fail", "why": "errors", "n": len(changed), "detail": short(words), "integrity": len(changed)}  # the row has a button that accepts them (1.7.39)
        if found.get("hooks_seen"):  # F13: only acknowledged timeouts of the hook are left: Enter is open, and the line stays amber with their time and calls
            return {"state": "ok", "why": "ok", "n": 0, "acked": found["hooks_seen"], "level": "yellow"}
        return {"state": "ok", "why": "ok", "n": 0}

    def drop_doctor(self) -> None:
        """What doctor said is old (a sync was done, or the person pressed Check again): the next question runs it again."""
        with self.lock:
            self.at = -1e9
            self.dirty = True

    def setup_now_done(self) -> None:
        """Confirm of the wizard just wrote `setup_done` (1.8.x): the kept answer says "new" until the next round, and the page would go back to the wizard. Set that line to ok and work out `ready`,
        `button` and `problems.required` again from the kept lines: no slow work, nothing is run."""
        with self.lock:
            self.confirmed += 1
            self.dirty = True
            if self.kept is not None:
                self.patch_setup(self.kept)

    def patch_setup(self, answer: Dict[str, Any]) -> None:
        """The setup line of an answer set to ok, and `ready`, `button` and `problems.required` worked out again (the caller holds the lock)."""
        for line in answer["checks"]:
            if line["id"] == "setup":
                line.update(state="ok", why="ok", level="ok")
        is_ready = all(line["state"] == "ok" for line in answer["checks"])
        answer["ready"] = is_ready
        answer["problems"]["required"] = self.required_problems(answer["checks"])
        answer["button"] = self.button(answer["checks"], is_ready)

    def doctor_again(self) -> bool:
        """Check again, pressed by the person (1.7.45): doctor runs now, not when its wait is over. False when one runs already."""
        with self.lock:
            busy = self.running
        if busy:
            return False
        self.drop_doctor()
        with self.lock:
            self.asked_again = True
        self.start_doctor()
        return True

    def doctor_after_setup(self) -> None:
        """Confirm of the wizard (1.8.34): doctor runs again. When the last answer was clean, the line keeps it meanwhile (no bar, `asked_again` stays off), so the page after Confirm shows its real button at once instead of
        a grey "Checking" for the 2 to 5 s a cold doctor takes; what the new run finds shows at the next poll. When the last answer had errors (or none yet), the line says `check` as before: an old problem is not shown
        for seconds and then taken back."""
        with self.lock:
            found = self.found
            clean = found is not None and not found.get("errors") and not found.get("failed")
        if clean:
            self.drop_doctor()
            self.start_doctor()
        else:
            self.doctor_again()

    def drop_optional(self) -> None:
        """What the optional items said is old (a sync was done, F3 FB1-b): the next question reads them again at once, so a yellow note that a sync mended is gone on the poll that follows it, not when the kept answer runs out."""
        with self.lock:
            self.optional_kept = None
            self.dirty = True

    def doctor_notes(self) -> Dict[str, Any]:
        """What `harness doctor` warned of about the company's content, from the kept result: `{n, first}`."""
        with self.lock:
            found = self.found or {}
        return {"n": int(found.get("company_n") or 0), "first": (found.get("company") or [""])[0]}

    # --- the optional items ----------------------------------------------------------------------------------------

    def identity_lacks(self) -> List[str]:
        """(H6) The connections whose saved identity the agent host does not hold: it holds another Windows account (`core.connections.identity_lacks`). Never raises."""
        try:
            return conn_core.identity_lacks(self.root)
        except Exception:  # noqa: BLE001 - a note must not break the screen
            return []

    def table(self, systems: Dict[str, Any], raw: List[Dict[str, Any]]) -> Dict[str, Any]:
        """For the hover of the connections row (1.7.19): `names`, a state for each system (ok, down, unknown, partly), and `rows` for the table, one per system and environment.
        The environment of a system that has none (`none`, `any`) is empty."""
        kind = lambda state: "ok" if state == reach.OK else "unknown" if state == reach.UNKNOWN else "down"  # noqa: E731
        names, rows = [], []
        order = {"dev": 0, "ist": 1, "qat": 2, "prod": 3}
        pack_of = lambda system: str((systems.get(system) or {}).get("toolpack") or "")  # noqa: E731
        first_env = lambda system: min(order.get(item["env"], -1) for item in raw if item["system"] == system)  # noqa: E731
        try:
            listed, kinds = conn_core.listed(self.root), conn_core.types(self.root)
        except Exception:  # noqa: BLE001 - a broken list is doctor's to report; the table then keeps the order of the packs
            listed, kinds = {}, {}
        try:
            loose = set(conn_core.unsigned(self.root)) | {one["name"] for one in readyitems.connection_states(self.root) if one["state"] == "none"}  # a connection with no sign-in kept here: its row says so, as the name with its dot did (C12 N7), and the yellow line counts the same ones (RC-1)
        except Exception:  # noqa: BLE001 - see above
            loose = set()
        try:
            held = readyitems.held_by_fault(self.root)  # 1.7.38 (F3): the pack that brings their type has a faulty file, so the gate holds their calls: a yellow row with the file, whatever the sign-in or the last test says
        except Exception:  # noqa: BLE001 - see above
            held = {}
        lacks = set(self.identity_lacks())  # H6: the agent host holds another Windows account: a yellow note on the row of the connection
        label_of = lambda system: str((kinds.get(str((listed.get(system) or {}).get("type") or "")) or {}).get("label") or "").casefold()  # noqa: E731
        # The order of the Connections window: by the label of the kind, then environment, then name (`servers.js`); the table was ordered by the name of the pack, so the two lists differed (C12 N6)
        raw = sorted(raw, key=lambda item: (not label_of(item["system"]), label_of(item["system"]), not pack_of(item["system"]), pack_of(item["system"]), first_env(item["system"]), item["system"], order.get(item["env"], -1)))
        for system in dict.fromkeys(item["system"] for item in raw):
            mine = [item for item in raw if item["system"] == system]
            for item in mine:
                why = ""
                if system in held:
                    rows.append({"system": system, "env": "" if item["env"] in ("none", "any") else item["env"], "state": "held", "reason": short(messages.text("board.enter.sys.held.reason", fault=held[system])), "at": "", "pack": pack_of(system)})
                    continue
                if item["state"] == reach.DENIED:
                    why = item.get("launch") or messages.text("desk.reach.why.identity")
                elif item["state"] == reach.FAILED:
                    why = reach.failed_words(item)
                elif item["state"] == reach.OK:
                    why = item.get("who", "")
                elif system in loose:
                    why = messages.text("board.enter.cs.none")
                rows.append({"system": system, "env": "" if item["env"] in ("none", "any") else item["env"], "state": kind(item["state"]), "reason": short(why), "at": item.get("at", ""),
                             "pack": str((systems.get(system) or {}).get("toolpack") or ""), **({"note": messages.text("board.enter.sys.identity")} if system in lacks else {})})
            states = {row["state"] for row in rows if row["system"] == system}
            names.append({"name": system, "state": "partly" if len(states) > 1 else next(iter(states))})
        for system in held:  # a held connection that has no line of its own in the checks (its pack's rules are not read) still has its row
            if not any(row["system"] == system for row in rows):
                rows.append({"system": system, "env": "" if str((listed.get(system) or {}).get("env") or "") in ("none", "any") else str((listed.get(system) or {}).get("env") or ""), "state": "held",
                             "reason": short(messages.text("board.enter.sys.held.reason", fault=held[system])), "at": "", "pack": ""})
                names.append({"name": system, "state": "held"})
        return {"names": names, "rows": rows, "checking": self.checker.busy()}

    def connection_facts(self) -> Dict[str, Any]:
        """For the connections row: the table of the hover."""
        systems = config.policy_or_empty(self.root, "tools").get("systems") or {}
        raw = reach.view(self.root, systems) if systems and not outside.validate(systems) else []
        off = set(readyitems.connections_off(self.root))  # their tool pack is off: not in the table, the row says how many more there are (1.7.38)
        raw = [line for line in raw if line["system"] not in off]
        return {"rows": self.table(systems, raw)["rows"] if raw else [], "checking": self.checker.busy()}

    def optional_mark(self) -> List[Any]:
        """What the items read: the policies, the sign-ins, the answers of the connections, the packs, the skills, the knowledge base. A change shows at once, not after the cache."""
        mark: List[Any] = []
        for path in [*sorted((self.root / ".harness" / "policies").glob("*.json")), self.root / ".harness" / ".env", reach.path(self.root), self.root / ".harness" / "runtime" / "toolpacks.json", self.root / ".harness" / "toolpacks",
                     self.root / ".github" / "skills", self.root / ".github" / "instructions", *sorted((self.root / ".github" / "instructions").glob("*.md")), self.root / targets.KB_DIR, self.root / ".harness" / "certs"]:
            try:
                mark.append((path.name, path.stat().st_mtime_ns))
            except OSError:
                mark.append((path.name, 0))
        mark.append(("busy", self.checker.busy()))
        return mark

    def optional_made(self) -> Dict[str, Any]:
        listed = readyitems.items(self.root)
        for entry in listed:
            if entry["key"] == "connections":
                try:
                    entry.update(self.connection_facts())
                except Exception:  # noqa: BLE001 - the hover table is a detail
                    entry.update({"rows": [], "checking": False})
        return {"items": listed}

    def optional(self) -> Dict[str, Any]:
        """The optional block: `{items, problems, count, kb}`. The items are kept for FOLDERS_FOR and read again at once when what they read changes. The notes of doctor go with the knowledge base."""
        mark = self.optional_mark()
        now = self.clock()
        with self.lock:
            kept = self.optional_kept
            gen = treewatch.rest_gen()
            if kept and kept[0] == mark and (now - kept[1] < FOLDERS_FOR or (gen is not None and kept[3] == gen)):  # 1.9.2 (P3): in the board's process the items rest with the rest of the files they read: the mark above is what shows a change at once
                base = kept[2]
            else:
                base = None
        if base is None:
            try:
                base = self.optional_made()
            except Exception as error:  # noqa: BLE001 - never an error of the request
                base = {"items": [], "error": short(f"{type(error).__name__}: {error}")}
            with self.lock:
                self.optional_kept = (mark, now, base, gen if treewatch.rest_gen() == gen else None)
        notes = self.doctor_notes()
        listed = [dict(entry) for entry in base["items"]]
        gaps = [entry for entry in listed if entry["state"] in ("yellow", "red")]  # before the notes of doctor and the identities colour a row: those are not a thing left to set up
        for entry in listed:
            entry["kind"] = "setup"
            if entry["state"] != "ok":
                entry["effect"] = messages.text(EFFECTS[entry["key"]]) if entry["key"] in EFFECTS else ""
        if notes["n"]:
            for entry in listed:
                if entry["key"] == "kb":
                    problem = {"key": "doctor", "text": messages.text("ready.p.doctor.one" if notes["n"] == 1 else "ready.p.doctor", n=notes["n"]), "why": clip(plain(notes["first"]), 180), "short": messages.text("ready.p.doctor.short.one" if notes["n"] == 1 else "ready.p.doctor.short", n=notes["n"]),
                               "fix": {"to": "term", "run": "harness doctor", "label": messages.text("ready.fix.doctor")}}
                    entry["problems"] = [*entry["problems"], dict(problem, kind="note")]
                    entry["state"] = "yellow"
        lacks = self.identity_lacks()
        if lacks:  # not in Required: a yellow note on the connections row (1.7.38, C13 D3-3)
            for entry in listed:
                if entry["key"] == "connections":
                    entry["problems"] = [*entry["problems"], readyitems.identity_problem(lacks, len((conn_core.state(self.root).get("accounts") or [])) > 1)]
                    entry["state"] = "yellow" if entry.get("state") != "red" else "red"
        problems = readyitems.problems(listed)
        notes_out = self.notes(gaps, listed)
        if readyitems.certificate_missing(self.root) and self.bundle.view()["state"] != "making":  # (1.8.34) the bundle the recipe asks for is not there (not made, or the make failed): its own dot, to Settings
            notes_out = [*notes_out, {"key": "cert", "text": messages.text("ready.note.cert"), "effect": messages.text("ready.effect.cert")}]
        if base.get("error"):  # the items could not be read: that is a note of its own, never a gear with no dot as if everything were set up
            said = messages.text("ready.note.read")
            problems = [*problems, {"key": "read", "kind": "note", "text": said, "why": base["error"], "short": said, "fix": {}}]
            notes_out = [*notes_out, {"key": "read", "text": said, "effect": base["error"]}]
        return {"items": listed, "problems": problems, "count": len(problems), "kb": any(entry["key"] == "kb" and entry.get("found") for entry in listed), "notes": notes_out}

    def notes(self, gaps: List[Dict[str, Any]], listed: List[Dict[str, Any]]) -> List[Dict[str, str]]:
        """The dot on the gear (O1): `{key, text, effect}` for each thing of the company that is not set up, and for each reminder of kind `note`."""
        out = [{"key": entry["key"], "text": messages.text(NOTES[entry["key"]]) if entry["key"] in NOTES else entry["key"], "effect": messages.text(EFFECTS[entry["key"]]) if entry["key"] in EFFECTS else ""} for entry in gaps]
        for entry in listed:
            for problem in entry["problems"]:
                if problem.get("kind") == "note":
                    out.append({"key": str(problem["key"]), "text": problem["text"], "effect": problem.get("why", "")})
        return out

    # --- VS Code: the button --------------------------------------------------------------------------------------

    def button(self, checks: List[Dict[str, Any]], is_ready: bool) -> Dict[str, Any]:
        """The one button in the middle of the Enter screen (O1): the first of BUTTONS that holds. `{kind, label, off, code, url, left, percent, program, download, detail, n}`; the page only draws it."""
        say = messages.text
        found = {entry["id"]: entry for entry in checks}
        setup, paired, doctor, copilot = (found.get(name) or {} for name in self.REQUIRED)
        out: Dict[str, Any] = {"kind": "", "label": "", "off": False, "code": "", "url": "", "left": None, "percent": None, "program": "", "download": "", "detail": "", "n": 0}
        why = str(copilot.get("why") or "")
        kind = "check"
        if paired.get("state") == "fail":
            kind = "pair"
        elif setup.get("state") == "fail" and setup.get("why") == "new":
            kind = "setup"
        elif copilot.get("state") == "fail" and why in ("no-code", "off"):
            kind, out["program"], out["download"] = "program", "VS Code", PROGRAM_PAGES["vscode"]
        elif copilot.get("state") == "fail" and why in ("no-gh", "gh-broken"):
            kind, out["program"], out["download"], out["detail"] = "program", "GitHub CLI", str(copilot.get("download") or PROGRAM_PAGES["gh"]), str(copilot.get("detail") or "")
        elif doctor.get("state") == "fail":
            kind, out["n"] = "doctor", int(doctor.get("n") or 1)
        elif any(self.unknown_fail(entry) for entry in checks):  # a check that broke: the card lists it, with its reason, and Check again
            kind, out["n"] = "doctor", len([entry for entry in checks if self.unknown_fail(entry)])
        elif copilot.get("state") == "fail" and why in ("signin", "refused"):
            kind = "signin"
        elif copilot.get("state") == "wait" and why == "signing-in":
            kind, out["code"], out["url"], out["left"] = "signing", str(copilot.get("code") or ""), str(copilot.get("url") or ""), copilot.get("left")
        elif copilot.get("state") == "wait" and why == "host-preparing":
            kind, out["percent"] = "preparing", (copilot.get("host") or {}).get("percent")
        elif copilot.get("state") == "fail" and why == "host-failed":
            kind, out["detail"] = "restart-host", str(copilot.get("detail") or "")
        elif copilot.get("state") == "fail" and why in ("cli-failed", "cli-unguarded"):  # 1.10: Copilot CLI stopped, or a chat has no harness extension (no gate): the same red button
            kind, out["detail"] = "restart-host", str(copilot.get("detail") or "") if why == "cli-failed" else say("board.enter.m.copilot.cli-unguarded")
        elif copilot.get("state") == "wait" and why in ("host-starting", "connecting", "models", "vscode", "cli-starting"):
            kind = "wait"
        elif any(entry.get("state") == "check" for entry in checks):
            kind = "check"
        elif is_ready:
            kind = "enter"
        elif any(entry.get("state") == "wait" for entry in checks):
            kind = "wait"
        out["kind"], out["off"] = kind, kind in ("signing", "preparing", "wait", "check")
        words = {"doctor": "ready.btn.doctor.one" if out["n"] == 1 else "ready.btn.doctor", "preparing": "ready.btn.preparing" if isinstance(out["percent"], (int, float)) else "ready.btn.preparing.plain",
                 **({"wait": "ready.btn.cli.starting"} if why == "cli-starting" else {})}
        out["label"] = say(words.get(kind) or BUTTONS[kind], program=out["program"], n=out["n"], percent=out["percent"])
        return out

    # --- the answer -----------------------------------------------------------------------------------------------

    @staticmethod
    def unknown_fail(line: Dict[str, Any]) -> bool:
        """A required line that failed for a reason nobody has words for (`why: error`: the check itself raised)."""
        return line.get("state") == "fail" and line.get("why", "") not in KNOWN_FAIL.get(str(line.get("id")), ())

    def level(self, line: Dict[str, Any]) -> str:
        """The dot of a required line: ok (green), grey (not known yet), yellow (it comes by itself), red (needs the person)."""
        if line.get("level"):
            return str(line["level"])
        return "ok" if line["state"] == "ok" else "grey" if line["state"] == "check" else "yellow" if line["state"] == "wait" else "red"

    def required_problems(self, checks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """What is not ok in the first block, as words for the red block of the board: `{key, level, text, why, fix}`. Copilot waiting for VS Code is not a problem of its own."""
        out: List[Dict[str, Any]] = []
        say = messages.text
        for line in checks:
            state, why, key = line["state"], line.get("why", ""), line["id"]
            if state in ("ok", "check"):
                continue
            text, reason, fix = "", "", {}
            if self.unknown_fail(line):
                text, reason = say("ready.r.error", what=say(WHAT[key])), say("ready.r.error.why", detail=line.get("detail") or why)
                fix = {"to": "doctor", "label": say("board.enter.doctor.again")}
            elif key == "setup":
                text, reason, fix = say("ready.r.setup.new"), say("ready.r.setup.new.why"), {"to": "setup", "sec": "you", "label": say("ready.btn.setup")}
            elif key == "paired":
                text, reason = say("ready.r.paired"), say("ready.r.paired.why")
            elif key == "doctor":
                text, reason = (say("ready.r.doctor.failed"), line.get("detail", "")) if why == "failed" else (say("ready.r.doctor.errors.one" if line.get("n") == 1 else "ready.r.doctor.errors", n=line.get("n", "")), line.get("detail", ""))
                fix = {} if line.get("integrity") else {"to": "doctor", "label": say("board.enter.doctor.again")}  # 1.7.45: run it now, not when its wait is over; guardrail files have their own button
                if line.get("hooks"):  # F13: the person has seen the timeouts of the hook: this button writes down those events (only the ones shown)
                    fix = {"to": "hookack", "events": line["hooks"], "label": say("board.hooks.button"), "tip": say("board.hooks.tip")}
            elif key == "copilot":
                if why == "vscode":
                    continue
                text, reason = say(f"ready.r.copilot.{why}"), say(f"board.enter.m.copilot.{why}", n=line.get("n", ""), detail=line.get("detail", ""))
                kind = RED_FIX.get(why, "")
                if kind:
                    fix = {"to": "copilot", "kind": kind, "url": line.get("download", ""), "label": say(f"ready.act.{kind}")}
            out.append({"key": key, "level": "red" if state == "fail" else "yellow", "code": why, "text": plain(text), "why": plain(short(reason)), "fix": fix})
        return out

    def busy_count(self) -> int:
        """1.9.20: how many tasks are at work, from `busy_of`, at most BUSY_FOR s old (the real clock: this is a look at files, not a check). 0 when the board gave no way to ask; never raises."""
        if self.busy_of is None:
            return 0
        now = time.monotonic()
        with self.lock:
            kept = self.busy_kept
        if kept is not None and now - kept[0] < BUSY_FOR:
            return kept[1]
        try:
            count = len(self.busy_of())
        except Exception:  # noqa: BLE001 - a look that fails is not an update that cannot be offered
            count = 0
        with self.lock:
            self.busy_kept = (now, count)
        return count

    def update_view(self) -> Dict[str, Any]:
        """1.9.20 (self-update): the `update` key of /api/ready, every field always there: `version` (the release on offer, `""` for none; while an upgrade has a stage, the one it installs), `have` (this process's
        release), `busy` (tasks at work, counted only while there is something to offer or an upgrade has a stage: else 0), `stage`, `percent` (a number during the download, else null), `why` (a failure code, only
        at the stage `failed`), `words` (that failure in the person's language), `code` (the pairing code of the restart, only at the stage `install`). A check older than this process is not an offer. Never raises."""
        try:
            found = updatestate.read(self.root)
            check, apply = found["check"], found["apply"]
            have = self.started or str(check.get("have") or "")
            stage = str(apply.get("stage") or "")
            offered = str(check.get("version") or "") if check.get("state") == "new" else ""
            if offered and updatecheck.newest([offered], have) != offered:
                offered = ""
            version = str(apply.get("version") or "") if stage else offered
            percent = apply.get("percent") if stage == "download" and isinstance(apply.get("percent"), int) and not isinstance(apply.get("percent"), bool) else None
            why = str(apply.get("why") or "write") if stage == "failed" else ""
            if why and why not in UPDATE_WHY:
                why = "write"
            busy = self.busy_count() if version else 0
            words = messages.text(f"update.why.{why}", n=busy) if why else ""
            detail = str(apply.get("detail") or "")[:300] if why in ("write", "mixed") else ""
            if detail:  # 1.9.46: the file and the error, so a failure on a work computer can be traced from the screen
                words += " " + messages.text("update.why.detail", detail=detail)
            code = str(self.code_of() or "") if stage == "install" and self.code_of is not None else ""
            return {"version": version, "have": have, "busy": busy, "stage": stage, "percent": percent, "why": why, "words": words, "code": code}
        except Exception:  # noqa: BLE001 - the Enter screen must not fail for a line about updates
            return {"version": "", "have": self.started, "busy": 0, "stage": "", "percent": None, "why": "", "words": "", "code": ""}

    def latest(self, paired: bool, live: bool = False, block: bool = True) -> Dict[str, Any]:
        """1.8.13: what `/api/ready` sends: the last answer a thread of its own worked out, at once. On a work computer one answer took more than the page's 8 s, the page
        counted that as "the board did not answer" and turned Enter off, with every line green. Until the first answer is there: every line is still being checked.
        1.8.x, two speeds: a page that watches the checks (`live`: the Enter screen, the wizard, Settings > Copilot) keeps the thread working FRESH_FOR s after its last question, an answer every
        KEEP_EVERY s. Any other page (the board's red block, a task page) gets the kept answer and makes at most one pass every QUIET_EVERY s (at once when the board itself changed something: `dirty`).
        1.9.x: `block` False (the stream's reader) never waits for the first answer: until it is there the lines say "checking", as they do for a page that waited FIRST_WAIT in vain."""
        with self.lock:
            now = self.clock()
            if live:
                self.asked_at = now
                if self.worker is None or not self.worker.is_alive():
                    self.worker = threading.Thread(target=self.keep_fresh, name="ready-answer", daemon=True)
                    self.worker.start()
            kept = self.kept
            age = None if self.kept_at is None else now - self.kept_at
            passing = kept is not None and any(line.get("id") == "copilot" and line.get("state") == "wait" for line in kept.get("checks") or [])
            if not live and (self.worker is None or not self.worker.is_alive()) and (self.once is None or not self.once.is_alive()) and (kept is None or self.dirty or (age is not None and age >= (WAIT_EVERY if passing else QUIET_EVERY))):
                self.once = threading.Thread(target=self.pass_once, name="ready-once", daemon=True)
                self.once.start()
            if kept is not None and age is not None and age > QUIET_LIMIT:
                kept = None  # old and not worked out again: not known, as at the start, never shown as it was
        if kept is None:
            if self.kept is None and block:
                self.first.wait(pace.scaled(FIRST_WAIT))
            with self.lock:
                kept = self.kept
                if kept is not None and self.kept_at is not None and self.clock() - self.kept_at > QUIET_LIMIT:
                    kept = None
        if kept is None:
            checking = [{"id": name, "blocking": True, "group": "required", "kind": "setup" if name == "setup" else "run", "state": "check", "why": "running", "level": "grey"} for name in self.REQUIRED]
            return {"ready": False, "checks": checking, "optional": {"items": [], "problems": [], "count": 0, "notes": []}, "problems": {"required": [], "optional": []}, "button": self.button(checking, False), "notes": [], "update": self.update_view()}
        out = copy.deepcopy(kept)
        out["bundle"] = self.bundle.view()  # (1.8.34) live, not from the kept answer: the wizard's line follows it
        if isinstance(out.get("button"), dict) and isinstance(out.get("checks"), list):
            out["button"] = self.button(out["checks"], bool(out.get("ready")))  # (1.8.32) the label in the language of now: the kept answer may be from before a language change
        if not paired:  # worked out for a paired browser: this one is not
            for line in out["checks"]:
                if line["id"] == "paired":
                    line.update(state="fail", why="unpaired")
                    line["level"] = self.level(line)
            out["ready"] = False
            out["problems"]["required"] = self.required_problems(out["checks"])
            out["button"] = self.button(out["checks"], False)
        out["update"] = self.update_view()  # 1.9.20: live, not from the kept answer
        return out

    def keep_fresh(self) -> None:
        """Work the answer out again and again while a live page asks; stop FRESH_FOR s after its last question."""
        while True:
            with self.lock:
                looking = self.looking
                if self.clock() - self.asked_at > FRESH_FOR or (looking is not None and not looking()):  # 1.9.x: nobody asks, or no page looks (the hub core): it stops; the next question starts it again
                    self.worker = None
                    return
            self.work_out(True)
            self.rest_between()

    def rest_between(self) -> None:
        """1.9.2 (P3): the pause between two answers of `keep_fresh`: KEEP_EVERY seconds, or less when the board itself changed something (`dirty`) or no page asks any more. Looks at memory only, twice a second."""
        end = time.monotonic() + KEEP_EVERY  # the real clock: the pause is a wait of this thread, whatever clock the board's checks are measured on
        while time.monotonic() < end:
            time.sleep(max(0.0, min(0.5, end - time.monotonic())))
            with self.lock:
                if self.dirty or self.clock() - self.asked_at > FRESH_FOR:
                    return

    def pass_once(self) -> None:
        """1.8.x: one pass for pages that do not watch the checks: gh is kept longer (GH_KEEP_OK)."""
        self.work_out(False)

    def work_out(self, live: bool) -> None:
        """One answer, kept. A slow answer is written to the board's log with the time of each part."""
        self.mode.live = live
        began = time.monotonic()
        with self.lock:
            gen = self.confirmed
            self.dirty = False
        try:
            with meter.timed("bg.ready"):
                found = self.answer(True)
        except Exception as error:  # noqa: BLE001 - the page shows that the check itself failed
            broken = [{"id": "doctor", "blocking": True, "group": "required", "kind": "run", "state": "fail", "why": "failed", "level": "red", "detail": short(f"{type(error).__name__}: {error}")}]
            found = {"ready": False, "checks": broken, "optional": {"items": [], "problems": [], "count": 0, "notes": []}, "problems": {"required": self.required_problems(broken), "optional": []},
                     "button": self.button(broken, False), "notes": []}  # the doctor button, with the error in its card: a check that broke is shown, never a "Checking…" that does not end
        finally:
            self.mode.live = True
        spent = time.monotonic() - began
        if spent > SLOW_ANSWER:
            parts = ", ".join(f"{name} {value:.1f}" for name, value in sorted((getattr(self, "took", {}) or {}).items(), key=lambda item: -item[1]) if value >= 0.1)
            print(messages.text("ready.slow", seconds=f"{spent:.1f}", parts=parts or "-"), flush=True)
        with self.lock:
            if self.confirmed != gen and any(line.get("id") == "setup" for line in found.get("checks", [])):
                self.patch_setup(found)  # Confirm came while this answer was worked out: it read the state before it
            self.kept = found
            self.kept_at = self.clock()
        self.first.set()

    def answer(self, paired: bool) -> Dict[str, Any]:
        """`{ready, checks, optional, problems, button, notes}`. `checks`: the five required lines `{id, group, blocking, level, state, why, ...}`. `state`: ok, wait (it comes by itself), fail (needs the person), check
        (not known yet). `ready`: every required line is ok, and only then Enter is on (1.7.38)."""
        checks: List[Dict[str, Any]] = []
        took: Dict[str, float] = {}

        def add(name: str, make: Callable[[], Dict[str, Any]]) -> Dict[str, Any]:
            began = time.monotonic()
            try:
                line = make()
            except Exception as error:  # noqa: BLE001 - a check that breaks is told as failed, with its reason
                line = {"state": "fail", "why": "error", "detail": short(f"{type(error).__name__}: {error}")}
            finally:
                took[name] = time.monotonic() - began
            line = dict(line, id=name, blocking=True, group="required", kind="setup" if name == "setup" else "run")
            checks.append(line)
            return line

        add("setup", lambda: {"state": "fail", "why": "new"} if not setup_done(self.root) else {"state": "ok", "why": "ok"})
        add("paired", lambda: {"state": "ok", "why": "ok"} if paired else {"state": "fail", "why": "unpaired"})
        add("doctor", self.doctor_line)
        add("copilot", lambda: self.copilot(self.vscode()))  # 1.8.34: the VS Code probe runs inside the Copilot line
        began = time.monotonic()
        try:
            self.checker.maybe()  # the board asks the connections itself: the screen need not wait for a chat
        except Exception:  # noqa: BLE001 - a check of the connections that cannot start is not a reason to fail a poll
            pass
        took["connections"] = time.monotonic() - began
        began = time.monotonic()
        optional = self.optional()
        took["optional"] = time.monotonic() - began
        self.took = took
        for line in checks:
            line["level"] = self.level(line)
        return {"ready": all(line["state"] == "ok" for line in checks), "checks": checks, "optional": optional, "problems": {"required": self.required_problems(checks), "optional": optional["problems"]},
                "button": self.button(checks, all(line["state"] == "ok" for line in checks)), "notes": optional["notes"]}
