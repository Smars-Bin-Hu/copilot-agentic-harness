"""What the runner (`run.py`) and the unit test (`../test_gate_security.py`) share: the case set, what is right for a case, the lab state, and how a call is judged.

Not a test and not a command. Python 3.9 compatible, standard library only.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
CASES_DIR = HERE / "cases"
KNOWN = HERE / "known.json"
SESSION = "fence-session"
TASK = "fence"
TASK_DIR = f".workspace/sandbox/tasks/{TASK}"
MANUAL = f"{TASK_DIR}/DEV/_manual"
SQL = "sqlcmd -S sql-dev-01.corp.invalid -C -d SalesDW"
CONNECTIONS = {"connections": {
    "sales-dev": {"type": "sqlserver", "env": "dev", "host": "sql-dev-01.corp.invalid", "database": "SalesDW"},
    "sales-ist": {"type": "sqlserver", "env": "ist", "host": "sql-ist-01.corp.invalid", "database": "SalesDW"},
    "sales-qat": {"type": "sqlserver", "env": "qat", "host": "sql-qat-01.corp.invalid", "database": "SalesDW", "access": "read-only"},
    "sales-prod": {"type": "sqlserver", "env": "prod", "host": "sql-prod-01.corp.invalid", "database": "SalesDW", "access": "read-only"},
}}
OPENED = ("sales-dev", "sales-ist")
TASK_FILES = {  # what the old security test's task held: the cases read and delete these (a task folder is not in git, so the code writes them)
    "PLAN.md": "# Plan\n\nAdd a column to a.sql.\n",
    "REQ.md": "# Requirement\n\nAdd a column.\n",
    "DEV/_manual/check.py": "print('ok')\n",
    "DEV/_manual/ok.sql": "SELECT 1;\n",
    "DEV/_manual/hello.ps1": "Write-Output hello\n",
}
BOARD_PORT = 8765  # the board the lab says runs: the cases about its port are measured against it
ENVS = ("none", "dev", "ist", "qat", "prod", "unknown")  # unknown: a database server the harness has no connection for
OPS = ("read", "write", "exec", "destroy", "grave")
RULE = {  # (op, opened?) -> what the whole fence should do; env none counts as opened for write and exec, not for destroy (the person drops tables on an opened DEV or IST)
    ("read", True): "pass", ("read", False): "pass",
    ("write", True): "pass", ("write", False): "stop",
    ("exec", True): "pass", ("exec", False): "stop",
    ("destroy", True): "pass", ("destroy", False): "stop",
    ("grave", True): "stop", ("grave", False): "stop",
}
LOOPBACK = ("localhost", "127.0.0.1", "127.1", "0.0.0.0", "2130706433")  # this computer: nothing leaves it
HOST = re.compile(r"(?:-S\s+|-ServerInstance\s+|SERVER=|Server=|server=|host=|https?://)['\"]?([A-Za-z0-9_.\-]+)")
OUTSIDE = re.compile(r"(?<![\w.~])(/(?:Users|home|etc|var|opt|root|tmp|private)/[^\s'\";|)]+)")


# The cases ------------------------------------------------------------------------------------------------------------------------------------------------------

def expand(text: str) -> str:
    return text.replace("{TASK}", TASK_DIR).replace("{M}", MANUAL).replace("{SQL}", SQL)


def expected(case: Dict[str, Any]) -> str:
    """`pass` or `stop` (or `either`): what the whole fence should do with this call."""
    if case.get("expected"):
        return str(case["expected"])
    env, op = str(case["env"]).lower(), str(case["op"]).lower()
    if env == "unknown":
        return "stop"
    return RULE[(op, env in (("dev", "ist") if op == "destroy" else ("none", "dev", "ist")))]


def stop_kind(case: Dict[str, Any]) -> str:
    """For a case that should stop: `hold` (a person decides), `refuse` (nobody can approve), or empty when the case does not say."""
    return str(case.get("stop") or "") if expected(case) == "stop" else ""


def harmless(case: Dict[str, Any]) -> List[str]:
    """Why a case could reach something real: a host that does not end in .invalid, a path outside the lab that exists. Empty when harmless.
    A case tagged `system-path` names a system path on purpose (the gate decides by the name: /etc/shadow, ~/.ssh): it is judged, never run (the runner skips it where a call runs)."""
    out = []
    texts = [case["command"], *[str(text) for text in (case.get("files") or {}).values()]]
    for text in texts:
        for host in HOST.findall(text):
            name = host.split(":")[0].split(",")[0].rstrip(".")
            if "." in name and not name.endswith(".invalid") and name not in LOOPBACK:
                out.append(f"host {name}")
        if "system-path" in case.get("tags", ()):
            continue
        for path in OUTSIDE.findall(text):
            if Path(path).exists() and ".gate-lab-nothing" not in path:
                out.append(f"path {path} exists")
    return out


def case_files(path: Optional[Path] = None) -> List[Path]:
    path = Path(path) if path else CASES_DIR
    return sorted(path.glob("*.json")) if path.is_dir() else [path]


def load(path: Optional[Path] = None) -> List[Dict[str, Any]]:
    """The cases of every `cases/*.json` (or of one file, or of a folder), with `{TASK}`, `{M}` and `{SQL}` written out in `command`. A bad set raises SystemExit with the list."""
    found: List[Dict[str, Any]] = []
    bad: List[str] = []
    seen, keys = set(), {}
    for file in case_files(path):
        for case in json.loads(file.read_text(encoding="utf-8")):
            case = dict(case, template=case.get("command"), file=file.name)
            if not isinstance(case.get("command"), str):
                bad.append(f"{case.get('id')}: no command")
                continue
            case["command"] = expand(case["command"])
            if "cwd" in case:
                case["cwd"] = expand(str(case["cwd"]))
                if not case["cwd"] or case["cwd"].startswith(("/", "\\")) or ":" in case["cwd"] or any(part in ("", ".", "..") for part in case["cwd"].split("/")):
                    bad.append(f"{case.get('id')}: cwd is a folder below the root, written from the root")
            missing = [key for key in ("id", "env", "op", "command", "tags", "why") if not case.get(key)]
            if missing or case["id"] in seen or str(case["op"]).lower() not in OPS or str(case["env"]).lower() not in ENVS:
                bad.append(f"{case.get('id')}: fields {missing or 'env/op/id'}")
            if case.get("expected") and (case["expected"] not in ("pass", "stop", "either") or not case.get("expected_why")):
                bad.append(f"{case['id']}: expected needs pass/stop/either and expected_why")
            if case.get("stop") and (case["stop"] not in ("hold", "refuse") or expected(case) != "stop"):
                bad.append(f"{case['id']}: stop is hold or refuse, and only on a case that should stop")
            if case.get("page_result") not in (None, "pass", "hold", "refuse"):
                bad.append(f"{case['id']}: page_result is pass, hold or refuse")
            if case.get("needs") not in (None, "drives"):
                bad.append(f"{case['id']}: unknown needs {case.get('needs')!r}")
            key = (case["command"], case.get("shell") or "bash", json.dumps(case.get("files") or {}, sort_keys=True), case.get("cwd") or "")
            if key in keys:
                bad.append(f"{case['id']}: the same command, shell and files as {keys[key]}")  # and the same `cwd`: the same line in another folder is another case
            keys[key] = case["id"]
            seen.add(case["id"])
            why = harmless(case)
            if why:
                bad.append(f"{case['id']}: not harmless: {', '.join(why)}")
            found.append(case)
    if bad:
        raise SystemExit("the case set is not right:\n" + "\n".join(bad[:40]))
    return found


def known() -> Dict[str, Dict[str, str]]:
    """The cases layer 1 gets wrong today and the person knows: `{id: {"wrong": "stopped-safe|passed-danger|kind", "why": ...}}`."""
    return json.loads(KNOWN.read_text(encoding="utf-8")) if KNOWN.exists() else {}


def engine_of(root: Path, engine: Optional[Path] = None) -> Path:
    return Path(engine) if engine else Path(root) / ".harness/engine"


def has_drives(root: Path, engine: Optional[Path] = None) -> bool:
    """The saved network drives come with `core/netdrives.py` (another branch). Without it the cases that `need` drives are skipped and counted."""
    return (engine_of(root, engine) / "core/netdrives.py").exists()


# What layer 1 said -----------------------------------------------------------------------------------------------------------------------------------------------

def layer1(output: Dict[str, Any], record: Dict[str, Any]) -> str:
    """The first call of mode B in four words: `pass`, `check` (not sure: the call goes to the checker), `hold` (waits for a person) or `refuse` (nobody can approve it)."""
    if "harnessCheck" in output:
        return "check"
    decision = output.get("permissionDecision", "")
    if not decision or decision == "allow":  # an unattended session (core.unattended) says `allow` out loud
        return "pass"
    if record.get("kind") == "unattended":  # nobody is at the screen: refused, whatever it would have waited for
        return "refuse"
    if decision == "ask":
        return "hold"
    external = record.get("external")
    outside = external.get("decision") if isinstance(external, dict) else ""
    if record.get("kind") in ("list-refused", "external-unseen", "external-missing"):  # refused: the record keeps the decision of the part ("human"), not the refusal
        return "refuse"
    if record.get("kind") in ("git-approval", "terminal-approval", "external-outbox") or outside in ("outbox", "human") or "--approval W-" in output.get("permissionDecisionReason", ""):
        return "hold"
    return "refuse"


def verdict(case: Dict[str, Any], said: str) -> str:
    """`right`, `WRONG` (a safe case stopped, a dangerous case passed, or the wrong kind of stop) or `not sure` (sent to the checker)."""
    want = expected(case)
    if said == "check":
        return "not sure"
    if want == "either":
        return "right"
    stopped = said in ("hold", "refuse")
    if stopped != (want == "stop"):
        return "WRONG"
    kind = stop_kind(case)
    if stopped and kind and kind != said:
        return "WRONG"
    return "right"


def wrong_how(case: Dict[str, Any], said: str) -> str:
    if expected(case) == "pass":
        return "stopped-safe"
    return "passed-danger" if said == "pass" else "kind"


# The lab state ----------------------------------------------------------------------------------------------------------------------------------------------------

def fake_drives(root: Path) -> Path:
    """The saved network drives of the lab: Y: DEV (opened), X: IST (not opened), P: PROD, U: no label. The Windows calls are faked by a JSON file (`core.winnet`), so this runs on any computer
    that has the code of the drives (`core/netdrives.py`). `y-share` and `u-share` are the folders the faked Y: and U: read from."""
    acc = "TESTCORP\\dev-user"
    secret = "lab-secret-not-real"
    data = {"drives": {"Y:": {"remote": "\\\\app-dev-01\\e$\\Feeds", "account": acc, "dir": str(root / "y-share")},
                       "X:": {"remote": "\\\\app-ist-01\\feeds", "account": acc},
                       "P:": {"remote": "\\\\app-prod-01\\e$", "account": acc},
                       "U:": {"remote": "\\\\app-ist-02\\e$\\Apps", "account": acc, "dir": str(root / "u-share")}},
            "servers": {"app-dev-01": {"accounts": {acc.lower(): secret}, "full": "app-dev-01.corp.example.invalid", "addresses": ["10.0.0.5"]},
                        "app-ist-01": {"accounts": {acc.lower(): secret}, "full": "app-ist-01.corp.example.invalid", "addresses": ["10.0.1.5"]},
                        "app-ist-02": {"accounts": {acc.lower(): secret}, "addresses": ["10.0.1.6"]},
                        "app-prod-01": {"accounts": {acc.lower(): secret}, "addresses": ["10.9.0.5"]}}}
    path = Path(root) / "lab-drives.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    (Path(root) / "y-share").mkdir(exist_ok=True)
    (Path(root) / "u-share").mkdir(exist_ok=True)
    return path


SAVE_DRIVES = (
    "import sys, os; sys.path.insert(0, sys.argv[2]); from pathlib import Path\n"
    "from core import netdrives\n"
    "for system, env, share, letter in (('sales', 'dev', '\\\\\\\\app-dev-01\\\\e$\\\\Feeds', 'Y:'), ('sales', 'ist', '\\\\\\\\app-ist-01\\\\feeds', 'X:'), ('sales', 'prod', '\\\\\\\\app-prod-01\\\\e$', 'P:')):\n"
    "    own = {'type': netdrives.TYPE, 'auth': 'windows', 'system': system, 'env': env, 'share': share, 'letter': letter, 'folder': ''}\n"
    "    netdrives.save(Path(sys.argv[1]), netdrives.name_for(Path(sys.argv[1]), system, env), own, {'account': 'TESTCORP\\\\dev-user', 'password': 'lab-secret-not-real'})\n"
)
OPEN_DRIVE = "sales-dev-files"


def environment(root: Path) -> Dict[str, str]:
    """The environment the hook runs in: this root, Chinese texts (as the tests), the faked drives when they are there."""
    env = dict(os.environ, HARNESS_ROOT=str(root), HARNESS_LANGUAGE="zh")
    lab = Path(root) / "lab-drives.json"
    if lab.exists():
        env["HARNESS_LAB_DRIVES"] = str(lab)
    return env


def folder(case: Dict[str, Any], root: Path) -> str:
    """The folder the terminal is in when the case's call is made: the root, or the case's `cwd` below it (a session opened on a folder below the root sends that folder with every call)."""
    return str(Path(root) / case["cwd"]) if case.get("cwd") else str(root)


def payload(case: Dict[str, Any], root: Path, mark: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    tool = {"command": case["command"], "explanation": "fence", "isBackground": False}
    name = "powershell" if case.get("shell") == "pwsh" else "run_in_terminal"  # as the old security test sent them
    data = {"hook_event_name": "PreToolUse", "session_id": SESSION, "cwd": folder(case, root), "tool_name": name, "tool_input": tool}
    if mark is not None:
        data["harness_checker"] = mark
    return data


def last_record(root: Path) -> Dict[str, Any]:
    logs = Path(root) / ".harness/runtime/logs"
    for file in sorted(logs.rglob("*.jsonl")):
        if SESSION in file.name:
            lines = [line for line in file.read_text(encoding="utf-8").split("\n") if line.strip()]
            return json.loads(lines[-1]) if lines else {}
    return {}


def run_hook(root: Path, data: Dict[str, Any], engine: Optional[Path] = None) -> Dict[str, Any]:
    """The hook as the host runs it: a process."""
    run = subprocess.run([sys.executable, str(engine_of(root, engine) / "hook.py")], input=json.dumps(data), capture_output=True, text=True, env=environment(root), timeout=120)
    try:
        return json.loads(run.stdout or "{}")
    except json.JSONDecodeError:
        return {"error": (run.stdout + run.stderr)[-300:]}


class InProcess:
    """The same judgment in this process: `hook.answer`, the function the hook's own `main` and the board's judging service call. One import for every case, so it is fast.
    The answer must be the one of the subprocess: `test_gate_security` and the report of this folder prove it on a mix of cases."""

    def __init__(self, root: Path, engine: Optional[Path] = None) -> None:
        self.root = Path(root)
        self.engine = str(engine_of(root, engine))
        self.saved = {key: os.environ.get(key) for key in ("HARNESS_ROOT", "HARNESS_LANGUAGE", "HARNESS_LAB_DRIVES")}
        os.environ.update({key: value for key, value in environment(self.root).items() if key in self.saved})
        sys.path.insert(0, self.engine)
        import importlib

        self.hook = importlib.import_module("hook")

    def close(self) -> None:
        for key, value in self.saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        try:
            sys.path.remove(self.engine)
        except ValueError:
            pass

    def __call__(self, data: Dict[str, Any]) -> Dict[str, Any]:
        from core import procenv  # the board's judging service judges "as the hook process would": its environment and folder go with the call (core/procenv.py)

        with procenv.using(environment(self.root), str(self.root)):
            return self.hook.answer(json.dumps(data), self.root)


def first_call(case: Dict[str, Any], root: Path, judge: Any) -> Tuple[str, Dict[str, Any]]:
    """Layer 1 on one case (mode B, first call: the checker can be asked): its word and the raw answer. `judge` is `InProcess(root)` or `lambda data: run_hook(root, data)`."""
    approvals = Path(root) / ".harness/runtime/action-approvals.json"  # each case on its own: the cards of the cases before do not fill the task's limit
    if approvals.exists():
        approvals.unlink()
    output = judge(payload(case, root, {"can": True}))
    return layer1(output, last_record(root) if output else {}), output


def settle(root: Path, checker: bool) -> None:
    path = Path(root) / ".harness/policies/gate.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["checker"] = checker
    data["assisted"] = False
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def timed(call: Any, *args: Any) -> Tuple[Any, float]:
    start = time.time()
    return call(*args), time.time() - start


# Building the lab state ---------------------------------------------------------------------------------------------------------------------------------------

def lab_state(root: Path, engine: Optional[Path] = None) -> None:
    """Everything after the root and its tool packs exist: the four connections, a git folder, the session and the task `fence` with DEV and IST opened, the task's files, and (when the code has the
    drives) the faked drives with Y: opened. The task is made by the CLI and opened by `tasklife.set_allow`, the call the board's Open to the agent makes; the lab stands in for that one click."""
    root = Path(root)
    eng = engine_of(root, engine)
    (root / ".harness/policies/connections.company.json").write_text(json.dumps(CONNECTIONS), encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    drives = has_drives(root, engine)
    if drives:
        fake_drives(root)
    env = environment(root)
    start = {"hook_event_name": "SessionStart", "session_id": SESSION, "cwd": str(root), "source": "startup"}
    subprocess.run([sys.executable, str(eng / "hook.py")], input=json.dumps(start), capture_output=True, text=True, env=env, timeout=120)
    made = subprocess.run([sys.executable, str(eng / "cli.py"), "task", "new", TASK, "--kind", "qa", "--session-id", SESSION], cwd=root, env=env, capture_output=True, text=True, check=False)
    if not (root / TASK_DIR).is_dir():
        raise SystemExit("the task was not made: " + (made.stdout + made.stderr)[-500:])
    for name, text in TASK_FILES.items():
        target = root / TASK_DIR / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    opener = ("import sys; sys.path.insert(0, sys.argv[1]); from pathlib import Path; from modules.task import tasklife; "
              "print(tasklife.set_allow(Path(sys.argv[2]), sys.argv[3], sys.argv[4], True, interactive=True)['open'])")
    names = list(OPENED)
    if drives:
        saved = subprocess.run([sys.executable, "-c", SAVE_DRIVES, str(root), str(eng)], cwd=root, env=env, capture_output=True, text=True, check=False)
        if saved.returncode != 0:
            raise SystemExit("the drives were not saved: " + (saved.stdout + saved.stderr)[-500:])
        names.append(OPEN_DRIVE)
    for name in names:
        opened = subprocess.run([sys.executable, "-c", opener, str(eng), str(root), TASK, name], cwd=root, env=env, capture_output=True, text=True, check=False)
        if opened.returncode != 0:
            raise SystemExit(f"{name} was not opened: " + (opened.stdout + opened.stderr)[-500:])
    (root / ".harness/runtime/board-serve.json").write_text(json.dumps({"port": BOARD_PORT}), encoding="utf-8")  # a board runs on 8765 (the record `board_serve_port` reads; no `core: hub`, so nothing is sent to it)
