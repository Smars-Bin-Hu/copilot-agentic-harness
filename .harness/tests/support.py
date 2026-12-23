"""Shared test helpers. Tests run hook.py and cli.py as real subprocesses, with HARNESS_ROOT pointing at a temp root."""

from __future__ import annotations

import contextlib
import json
import os
import pathlib
import threading
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional
from unittest import mock

os.environ.setdefault("HARNESS_VSCODE_CLI", "off")  # no test touches the real VS Code of the machine (core/ahp.py reads this)
os.environ.setdefault("HARNESS_GH", "off")  # nor the real gh and its sign-in (core/ghauth.py reads this)
os.environ.setdefault("HARNESS_COPILOT_CLI", "off")  # nor the real Copilot CLI (core/acp.py reads this)
os.environ.setdefault("HARNESS_UPDATE_CHECK", "off")  # nor the release tags of the real source (1.9.20: the board asks them at its start, boardserve.start_update)
if "HARNESS_INTEGRITY_DIR" not in os.environ:  # the lists of accepted guardrail files are kept in the home of the person (integrity.py): a test must not write there (1.7.38, C13 FR 17a)
    import atexit
    import shutil as _shutil
    import tempfile as _tempfile

    _INTEGRITY = _tempfile.mkdtemp(prefix="harness-integrity-")
    os.environ["HARNESS_INTEGRITY_DIR"] = _INTEGRITY
    atexit.register(_shutil.rmtree, _INTEGRITY, True)

REPO = Path(__file__).resolve().parents[2]
ENGINE = REPO / ".harness" / "engine"
FIXTURE_PACKS = REPO / ".harness" / "tests" / "fixtures" / "toolpacks"  # tool packs the tests use that are not shipped (demotracker, a made-up ticket board)
HOOK = ENGINE / "hook.py"
CLI = ENGINE / "cli.py"
FIXTURES = REPO / ".harness" / "eval" / "fixtures" / "hooks" / "copilot-sdk"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

# The texts the tests compare are the Chinese ones. The hook and the CLI run as subprocesses and inherit this.
# test_language.py checks the other language: every name has both texts, with the same placeholders.
os.environ["HARNESS_LANGUAGE"] = "zh"


def iter_session(name: str) -> Iterator[Dict[str, Any]]:
    with (FIXTURES / "sessions" / name).open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                yield json.loads(line)


def load_payload(name: str) -> Dict[str, Any]:
    return json.loads((FIXTURES / "payloads" / name).read_text(encoding="utf-8"))


def payload(event: str, session_id: str, **fields: Any) -> Dict[str, Any]:
    """A Copilot (SDK) session payload in the recorded shape."""
    base = {
        "hook_event_name": event,
        "session_id": session_id,
        "timestamp": "2026-01-01T00:00:00.000Z",
        "cwd": "/workspace",
    }
    base.update(fields)
    return base


def slash(skill: str, words: str = "", body: str = "") -> str:
    """The `prompt` a hook gets for `/<skill> <words>`: Copilot puts the skill's whole text around the person's words (recorded 2026-11-04)."""
    text = (
        f'The user explicitly invoked the "/{skill}" skill. Follow its instructions now.\n\n'
        f'<skill-context name="{skill}">\nBase directory for this skill: /x/.github/skills/{skill}\n\n'
        f"# The skill\n\n{body}\n\n"
    )
    return text + (f"\nARGUMENTS: {words}\n" if words else "") + "</skill-context>"


def pre_tool(session_id: str, tool_name: str, tool_input: Optional[dict] = None) -> Dict[str, Any]:
    return payload("PreToolUse", session_id, tool_name=tool_name, tool_input=tool_input or {})


def post_tool(session_id: str, tool_name: str, tool_input: Optional[dict] = None, response: str = "") -> Dict[str, Any]:
    result = {"result_type": "success", "text_result_for_llm": response}
    return payload("PostToolUse", session_id, tool_name=tool_name, tool_input=tool_input or {}, tool_result=result)


def subagent_start(session_id: str, agent: str) -> Dict[str, Any]:
    """The parent session's SubagentStart: camelCase, no event name (recorded 2026-10-01)."""
    return {
        "sessionId": session_id,
        "timestamp": 1790907432584,
        "cwd": "/workspace",
        "transcriptPath": "<COPILOT_HOME>/session-state/events.jsonl",
        "agentName": agent,
        "agentDescription": "",
    }


def subagent_stop(session_id: str, agent: str, child_session_id: str = "", message: str = "") -> Dict[str, Any]:
    """The parent session's SubagentStop. `agent_id` is the child's session id."""
    return payload(
        "SubagentStop",
        session_id,
        agent_id=child_session_id,
        agent_type=agent,
        agent_name=agent,
        last_assistant_message=message,
        stop_reason="end_turn",
    )


@contextlib.contextmanager
def counting_stats() -> Iterator[List[str]]:
    """1.9.x: the paths this thread asks the file system about (`os.stat`, `os.lstat`, and `Path.stat` of Python 3.9, which keeps its own copy of `os.stat`) while the block runs. Other threads are not counted."""
    seen: List[str] = []
    me = threading.get_ident()

    def wrap(real: Any) -> Any:
        def counted(path: Any, *arguments: Any, **keywords: Any) -> Any:
            if threading.get_ident() == me:
                seen.append(str(path))
            return real(path, *arguments, **keywords)

        return counted

    patches = [mock.patch.object(os, "stat", wrap(os.stat)), mock.patch.object(os, "lstat", wrap(os.lstat))]
    accessor = getattr(pathlib, "_NormalAccessor", None)  # Python 3.9: Path.stat goes through here, not through `os.stat` looked up again
    if accessor is not None:
        patches += [mock.patch.object(accessor, name, staticmethod(wrap(getattr(accessor, name)))) for name in ("stat", "lstat") if hasattr(accessor, name)]
    with contextlib.ExitStack() as stack:
        for patch in patches:
            stack.enter_context(patch)
        yield seen


def make_root(root: Path, with_registry: bool = True, with_policy: bool = True) -> None:
    """Minimal harness root: registry and policies. The engine code always comes from the real repo."""
    (root / ".harness").mkdir(parents=True, exist_ok=True)
    if with_registry:
        shutil.copy(REPO / ".harness" / "registry.json", root / ".harness" / "registry.json")
    if with_policy:
        # Not the override files: they are the user's own settings (a target repository, a gate rule) and must not leak into a test
        shutil.copytree(REPO / ".harness" / "policies", root / ".harness" / "policies", ignore=shutil.ignore_patterns("*.override.json"))
        shutil.copytree(REPO / ".harness" / "contracts", root / ".harness" / "contracts")


def join_board_tells() -> None:
    """Wait for the boards' background "tell the agent" threads (`Board.tell_soon`) to end."""
    import threading

    for thread in threading.enumerate():
        if thread.name == "board-tell":
            thread.join(15)


class HarnessTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.addCleanup(join_board_tells)  # runs first: a board tells the agent in the background (1.8.55) and writes in the folder that goes next
        self.root = Path(self._temporary.name)
        make_root(self.root)
        # COPILOT_HOME: the report reads Copilot's own session record; a test must not read the real one of this machine
        self.env = {**os.environ, "HARNESS_ROOT": str(self.root), "COPILOT_HOME": str(self.root / "copilot-home")}

    # --- running the engine -------------------------------------------------------------------

    def run_script(self, script: Path, *arguments: str, stdin: Optional[str] = None) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(script), *arguments],
            input=stdin,
            text=True,
            encoding="utf-8",
            capture_output=True,
            env=self.env,
            check=False,
        )

    def hook(self, data: Dict[str, Any]) -> Dict[str, Any]:
        completed = self.run_script(HOOK, stdin=json.dumps(data))
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return json.loads(completed.stdout)

    def cli(self, *arguments: str) -> subprocess.CompletedProcess:
        return self.run_script(CLI, *arguments)

    def cli_json(self, *arguments: str) -> Dict[str, Any]:
        completed = self.cli(*arguments)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return json.loads(completed.stdout)

    # --- state --------------------------------------------------------------------------------

    def session_state(self, session_id: str) -> Dict[str, Any]:
        """The state file of a session, as it is on disk."""
        return json.loads(self.state_file(session_id).read_text(encoding="utf-8"))

    def module_state(self, session_id: str, name: str = "task") -> Dict[str, Any]:
        return self.session_state(session_id)["modules"].get(name, {})

    def state_file(self, session_id: str) -> Path:
        return self.root / ".harness" / "runtime" / "state" / "vscode" / f"{session_id}.json"

    def log_lines(self, filename: str) -> List[Dict[str, Any]]:
        path = self.root / ".harness" / "runtime" / "logs" / filename
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def session_log(self, session_id: str, surface: str = "vscode") -> List[Dict[str, Any]]:
        """The call log of one session: one line per hook call."""
        return self.log_lines(f"{surface}/{session_id}.jsonl")

    def call_lines(self) -> List[Dict[str, Any]]:
        """Every call of every session, oldest first."""
        base = self.root / ".harness" / "runtime" / "logs"
        rows: List[Dict[str, Any]] = []
        for path in sorted(base.glob("*/*.jsonl")):
            rows.extend(json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip())
        return sorted(rows, key=lambda row: row["at"])


# --- git repositories for tests ---------------------------------------------------------------------

GIT = shutil.which("git")
IDENTITY = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}


def run_git(path: Path, *arguments: str) -> str:
    done = subprocess.run(["git", "-C", str(path), *arguments], capture_output=True, text=True, env={**os.environ, **IDENTITY}, check=True)
    return done.stdout.strip()


def make_repo(path: Path, files: Optional[Dict[str, str]] = None, branch: str = "main") -> Path:
    """A git repository with one commit on `branch`."""
    path.mkdir(parents=True)
    run_git(path, "init", "-q")
    run_git(path, "symbolic-ref", "HEAD", f"refs/heads/{branch}")
    run_git(path, "config", "user.name", "t")  # the promote commits (1.9.4): its own git needs an identity of the repository
    run_git(path, "config", "user.email", "t@example.com")
    for name, body in (files or {"README.md": "x\n"}).items():
        target = path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(body.encode("utf-8"))  # the text as written: Windows must not turn \n into \r\n
    run_git(path, "add", "-A")
    run_git(path, "commit", "-q", "-m", "first")
    return path


def confirm_requirement(root: Path, task: str, text: str = "给 a.sql 加一列。") -> None:
    """REQ.md written (the template's placeholder replaced) and confirmed by the person, as `task confirm-req` does: a plan can then be approved alone (1.5.30)."""
    import hashlib
    import io

    from modules.task import task as task_ops

    path = root / task / "REQ.md"
    body = path.read_text(encoding="utf-8")
    for mark in ("<One or two paragraphs", "<一两段"):
        body = body.replace(mark, text + " ")
    path.write_text(body, encoding="utf-8")
    code = hashlib.sha256(path.read_text(encoding="utf-8").encode("utf-8")).hexdigest()[:6]
    task_ops.confirm_req(root, task, reader=lambda _prompt: code, interactive=True, out=io.StringIO())



def put_type(root: Path, kind: Dict[str, Any], pack: str = "testpack") -> Path:
    """A connection type, brought by a tool pack this computer added by its folder (1.7.30: a pack is read where it lies; types come only from packs)."""
    folder = root / ".harness" / "toolpacks" / pack
    (folder / "types").mkdir(parents=True, exist_ok=True)
    if not (folder / "toolpack.json").is_file():
        (folder / "toolpack.json").write_text(json.dumps({"schema_version": 1, "name": pack, "version": "1.0.0", "description": "test"}), encoding="utf-8")
    path = folder / "types" / (str(kind.get("type") or "x") + ".json")
    path.write_text(json.dumps(kind), encoding="utf-8")
    add_path(root, folder)
    return path


def add_path(root: Path, folder: Path) -> None:
    """What `harness toolpack add <folder>` records (1.7.30): the path, in the ledger of this computer."""
    ledger = root / ".harness" / "runtime" / "toolpacks.json"
    book = json.loads(ledger.read_text(encoding="utf-8")) if ledger.is_file() else {"packs": {}, "paths": []}
    if str(folder) not in book["paths"]:
        book["paths"].append(str(folder))
    ledger.parent.mkdir(parents=True, exist_ok=True)
    ledger.write_text(json.dumps(book), encoding="utf-8")


def pack_source(name: str) -> Path:
    """The folder of a pack by name: a factory pack of the repository, else one of the tests' fixtures."""
    shipped = REPO / ".harness" / "toolpacks" / name
    return shipped if shipped.is_dir() else FIXTURE_PACKS / name


def use_packs(root: Path, *names: str) -> None:
    """Turn factory packs on the way a company does (1.7.30): copy them from the repository into this root and name them in `company/tools/packs.json` of the knowledge base.
    A pack of the tests' own (`FIXTURE_PACKS`) stands in for a factory pack the same way: its files in the copy's `.harness/toolpacks/`, where a release puts a factory pack."""
    company = root / "knowledge-base" / "company"
    (company / "tools").mkdir(parents=True, exist_ok=True)
    (root / "knowledge-base" / "README.md").touch()
    for name in names:
        shutil.copytree(pack_source(name), root / ".harness" / "toolpacks" / name, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
    (company / "tools" / "packs.json").write_text(json.dumps({"use": list(names)}), encoding="utf-8")


# --- a knowledge base with domains, a pipeline, systems and connections (smars-beta: `harness kb domain`, `harness kb system`) -------

SAMPLE_CONNECTIONS = {
    "ords-dev": {"type": "sqlserver", "env": "dev", "auth": "windows", "host": "ordsdev01.example.local", "port": "1450", "database": "orders", "label": "Orders, DEV"},
    "ords-dev-stage": {"type": "sqlserver", "env": "dev", "auth": "windows", "host": "ordsdev01.example.local", "port": "1450", "database": "stage", "label": "Orders staging, DEV"},
    "ords-dev-files": {"type": "netdrive", "env": "dev", "auth": "windows", "system": "ORDS", "share": "\\\\ordsdev01\\Feeds", "letter": "O:"},
    "ords-ist": {"type": "sqlserver", "env": "ist", "auth": "windows", "host": "ordsist01.example.local", "port": "1450", "database": "orders", "label": "Orders, IST"},
    "whse-dev": {"type": "sqlserver", "env": "dev", "auth": "windows", "host": "whsedev01.example.local", "port": "1433", "database": "stock", "label": "Warehouse, DEV"},
}
SAMPLE_SYSTEMS = {
    "ords": {"schema_version": 1, "code": "ORDS", "name": "Orders platform", "what": "holds the orders databases and runs their nightly loads", "servers": [
        {"env": "dev", "name": "ORDSDEV01", "os": "Windows Server 2019 Standard", "level": "verified", "evidence": "SERVERPROPERTY and @@VERSION through ords-dev", "services": [
            {"connections": ["ords-dev", "ords-dev-stage"], "version": "SQL Server 2019", "what": "the orders databases and the agent jobs that load them"},
            {"connections": ["ords-dev-files"], "what": "the folders that incoming files land in"},
            {"kind": "iis", "port": 443, "what": "the orders web API; the team does not change it"}]},
        {"env": "ist", "name": "ORDSIST01", "os": "Windows Server 2019 Standard", "level": "verified", "evidence": "SERVERPROPERTY and @@VERSION through ords-ist", "services": [
            {"connections": ["ords-ist"], "version": "SQL Server 2019", "what": "the orders databases and the agent jobs that load them"}]},
        {"env": "qat", "name": "ORDSQAT01", "level": "supported", "evidence": "said by the person who runs it", "services": [
            {"kind": "sqlserver", "port": 1450, "what": "the orders databases and the agent jobs that load them"}]},
        {"env": "prod", "name": "ORDSPRD01", "level": "supported", "evidence": "said by the person who runs it", "services": [
            {"kind": "sqlserver", "port": 1450, "what": "the orders databases and the agent jobs that load them"}]}]},
    "whse": {"schema_version": 1, "code": "WHSE", "name": "Warehouse", "what": "keeps the stock and takes the orders that are ready to ship", "servers": [
        {"env": "dev", "name": "WHSEDEV01", "os": "Windows Server 2022 Standard", "level": "verified", "evidence": "SERVERPROPERTY and @@VERSION through whse-dev", "services": [
            {"connections": ["whse-dev"], "version": "SQL Server 2022", "what": "the stock database"}]},
        {"env": "prod", "name": "WHSEPRD01", "level": "supported", "evidence": "said by the person who runs it", "services": [
            {"kind": "sqlserver", "port": 1433, "what": "the stock database"}]}]},
}
SAMPLE_SYSTEM_PAGE = "# {code}\n\n{name}: what the team loads and reads there.\n\n## Who may get in\n\nDEV and IST: the agent, through the connections. QAT and PROD: a person only, with an account asked for per incident.\n\n## Traps\n\nNothing known.\n\n## Not known\n\nNothing known.\n"
SAMPLE_DOMAINS = {  # name: (description, the systems it names, entry points, [(id, type, path in shop_db)])
    "Orders": ("Loads the orders of the shop every night and hands the ready ones to the warehouse.", [("ORDS", "processing"), ("WHSE", "target")], ["job:Orders Nightly"],
               [("table:Shop.dbo.orders", "table", "Shop/Tables/orders.sql"), ("sp:Shop.dbo.load_orders", "sp", "Shop/Procs/load_orders.sql"), ("job:Orders Nightly", "job", "jobs/nightly.sql")]),
    "Sales": ("Keeps the customers of the shop.", [], [], [("table:Shop.dbo.customers", "table", "Shop/Tables/customers.sql")]),
}


def sample_kb(root: Path) -> Path:
    """A whole small knowledge base under `root`: two repositories, the domains `Orders` (over two systems) and `Sales` (no system named), the pipeline `shop-release` in `cicd/`,
    the systems `ORDS` and `WHSE` in `systems/` ([systems.md](../contracts/kb/systems.md)), and the connections they name. `harness kb check` passes on it. Returns the knowledge base folder."""
    repos = root / "repos"
    shop = make_repo(repos / "shop_db", {"Shop/Tables/orders.sql": "t", "Shop/Tables/customers.sql": "t", "Shop/Procs/load_orders.sql": "p", "jobs/nightly.sql": "j", "docs/a.md": "x"})
    make_repo(repos / "tools", {"run.py": "r", "sql/load.sql": "l"})
    commit = run_git(shop, "rev-parse", "HEAD").strip()
    policies = root / ".harness" / "policies"
    policies.mkdir(parents=True, exist_ok=True)
    (policies / "target.override.json").write_text(json.dumps({"repos_root": str(repos)}), encoding="utf-8")
    use_packs(root, "sqlserver", "winserver")
    (policies / "connections.company.json").write_text(json.dumps({"connections": SAMPLE_CONNECTIONS}), encoding="utf-8")
    kb = root / "knowledge-base"
    for name, (description, systems, entry_points, objects) in SAMPLE_DOMAINS.items():
        folder = kb / "domains" / name
        (folder / "objects").mkdir(parents=True)
        named = "".join(f"  - name: {code}\n    role: {role}\n    level: verified\n" for code, role in systems)
        (folder / "domain.yaml").write_text(f"schema_version: 1\ndomain: {name}\ndescription: {description}\nsources:\n  - repo: shop_db\n    branch: main\n    commit: {commit}\n"
                                            f"entry_points: {json.dumps(entry_points)}\n" + (f"systems:\n{named}" if named else ""), encoding="utf-8")
        (folder / "architecture.md").write_text(f"# {name}\n\n## Purpose\n\n{description}\n", encoding="utf-8")
        for kind in sorted({kind for _ident, kind, _path in objects}):
            (folder / "objects" / f"{kind}.md").write_text(f"# {kind}\n" + "".join(f"\n## {ident}\n\ntext\n" for ident, its, _path in objects if its == kind), encoding="utf-8")
        (folder / "objects" / "index.jsonl").write_text("".join(json.dumps({"id": ident, "type": kind, "repo": "shop_db", "sources": [{"path": path, "sha": ""}], "card": f"objects/{kind}.md#{ident}", "level": "verified"}) + "\n"
                                                                for ident, kind, path in objects), encoding="utf-8")
    cicd = kb / "cicd"
    pipe = cicd / "shop-release"
    pipe.mkdir(parents=True)
    (cicd / "_snapshots").mkdir()
    step = {"does": "x", "rerun": "unknown", "level": "inferred", "evidence": "its name"}
    taken = [{"n": n, "job": "J", "name": name, "on": True, "mark": "a"} for n, name in (("1", "Publish"), ("2", "Make jobs"))]
    files = {
        cicd / "index.jsonl": json.dumps({"pipeline": "shop-release", "what": "deploys the shop", "kind": "classic release", "definition": 7, "revision": 3, "repos": ["shop_db", "tools"],
                                          "stages": ["DEV", "IST", "PRD"], "card": "shop-release/pipeline.md"}) + "\n",
        cicd / "shared.jsonl": "",
        pipe / "pipeline.json": json.dumps({"definition": 7, "revision": 3, "artifacts": [{"alias": "_shop", "built_by": "shop-ci", "packs": [{"file": "drop/Shop.dacpac", "from": ["shop_db/Shop/**"]}]}, {"alias": "_tools", "repo": "tools"}],
                                            "stages": [{"name": "DEV", "starts": "now", "steps": "own"}, {"name": "IST", "starts": "after DEV", "steps": "same as DEV"}, {"name": "PRD", "starts": "after IST", "steps": "same as IST"}],
                                            "uses": [], "variables": [], "secrets": []}),
        pipe / "steps.jsonl": "".join(json.dumps(row) + "\n" for row in ({"stage": "DEV", "n": "1", "step": "Publish", **step, "deploys": ["_shop/drop/Shop.dacpac"]},
                                                                         {"stage": "DEV", "n": "2", "step": "Make jobs", **step, "deploys": ["shop_db/jobs/*.sql"]})),
        pipe / "pipeline.md": "# shop-release\n\nDeploys the shop.\n\n## When you change something\n\n- A table: nothing.\n\n## Traps\n\nNothing known.\n\n## Not known\n\nNothing known.\n",
        cicd / "_snapshots" / "shop-release.json": json.dumps({"definition": 7, "revision": 3, "stages": {name: {"steps": taken} for name in ("DEV", "IST", "PRD")}}),
    }
    for path, text in files.items():
        path.write_text(text, encoding="utf-8")
    for folder, facts in SAMPLE_SYSTEMS.items():
        (kb / "systems" / folder).mkdir(parents=True)
        (kb / "systems" / folder / "system.json").write_text(json.dumps(facts, indent=1), encoding="utf-8")
        (kb / "systems" / folder / "system.md").write_text(SAMPLE_SYSTEM_PAGE.format(code=facts["code"], name=facts["name"]), encoding="utf-8")
    return kb
