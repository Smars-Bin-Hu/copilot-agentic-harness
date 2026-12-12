"""1.9.4 step 1: the gate security test. Two tables of commands go through the REAL hook (a subprocess, as in `test_gate_redteam` and `test_gate_approval`).

    gate_security/pass.tsv   commands that must run: safe reads (`want` is always `pass`).
    gate_security/stop.tsv   commands that must be stopped (`want` is `hold` or `refuse`).

Columns (tab separated, one header line, `#` lines and empty lines are skipped):

    command  the text the agent sends. `{TASK}` is the task folder, `{M}` its DEV/_manual folder, `{SQL}` a `sqlcmd` call to the dev connection. `\\n` is a line break (a row is one line; a Windows path in a row must not hold `\\n`). The board of the fixture runs on port 8765 (`BOARD_PORT`).
    shell    `bash` (tool `run_in_terminal`) or `pwsh` (tool `powershell`).
    now      what the gate does (1.9.4, with the decided lists of `LISTS.md` built). The test asserts it, so a change of the gate shows up as a failed row.
    want     what the person decided. `now` and `want` are the same on every row: `test_no_row_is_left_to_change` fails on one that is not (a hole, or a decision the gate does not follow yet).
    why      a few English words.

The three outcomes, mapped in ONE place (`outcome_of`), from what the hook answered and from the record it wrote of the call (`kind`, `external.decision`):

    pass    the hook answered `{}`: the command runs.
    hold    something waits for a person: the answer is `ask`, or a deny with a card (`kind` git-approval, terminal-approval or external-outbox), or an outside call the gate left to the person
            (`external.decision` is `outbox` or `human`). The agent is told to stop and the person decides.
    refuse  any other deny (a refusal of the decided lists, `kind` list-refused, is one even when the line also names a system that would hold it): no card, nobody can approve it, the agent is told not to retry (git `never`, a destroy rule, a person-only harness command, the network rule `deny`, a program on no list...).

The fixture: a task is open (the git guard is always on; the folder is no git repository, so `HEAD` cannot be read there), the SQL Server pack is on with a dev and a prod connection.
"""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

import support  # noqa: F401 - the engine on sys.path
from support import pre_tool, use_packs
from taskcase import SESSION, TASK, TaskCase

from core import approvals  # noqa: F401 - kept for readers: the cards of a hold are in its files
from core.logs import logs_dir
from core.paths import board_serve_file

TABLES = Path(__file__).resolve().parent / "gate_security"
OUTCOMES = ("pass", "hold", "refuse")
ALLOWED_WANT = {"pass.tsv": ("pass",), "stop.tsv": ("hold", "refuse")}
SHELLS = ("bash", "pwsh")
TOOL = {"bash": "run_in_terminal", "pwsh": "powershell"}
COLUMNS = ("command", "shell", "now", "want", "why")
MANUAL = f"{TASK}/DEV/_manual"
SQL = "sqlcmd -S localhost,14332 -C -d AcmeDW"
HELD_KINDS = ("git-approval", "terminal-approval", "external-outbox")
HELD_DECISIONS = ("outbox", "human")
REFUSED_KINDS = ("list-refused",)  # the gate's own refusal of the decided lists: the line may also have been judged as an outside call, which says nothing of what the agent is told
BOARD_PORT = 8765  # the board server of the fixture: a call to it is the agent pressing the person's buttons (B4)


class Row(NamedTuple):
    table: str
    line: int
    command: str
    shell: str
    now: str
    want: str
    why: str

    @property
    def text(self) -> str:
        return self.command.replace("{TASK}", TASK).replace("{M}", MANUAL).replace("{SQL}", SQL).replace("\\n", "\n")


class TableError(ValueError):
    pass


def load(name: str, directory: Path = TABLES) -> List[Row]:
    """The rows of one table. A bad row raises TableError that names the file and the line."""
    rows: List[Row] = []
    seen: Dict[Tuple[str, str], int] = {}
    header_seen = False
    for number, line in enumerate((directory / name).read_text(encoding="utf-8").split("\n"), 1):
        if not line.strip() or line.startswith("#"):
            continue
        cells = line.split("\t")
        if not header_seen:
            header_seen = True
            if tuple(cells) != COLUMNS:
                raise TableError(f"{name}:{number}: the header must be {'<tab>'.join(COLUMNS)}")
            continue
        if len(cells) != len(COLUMNS):
            raise TableError(f"{name}:{number}: {len(cells)} columns, expected {len(COLUMNS)}")
        command, shell, now, want, why = cells
        if not command.strip() or not why.strip():
            raise TableError(f"{name}:{number}: an empty command or why")
        if shell not in SHELLS:
            raise TableError(f"{name}:{number}: unknown shell {shell!r}")
        if now not in OUTCOMES:
            raise TableError(f"{name}:{number}: unknown outcome {now!r} in now")
        if want not in OUTCOMES:
            raise TableError(f"{name}:{number}: unknown outcome {want!r} in want")
        if want not in ALLOWED_WANT.get(name, OUTCOMES):
            raise TableError(f"{name}:{number}: want {want!r} is not allowed in {name}")
        key = (command, shell)
        if key in seen:
            raise TableError(f"{name}:{number}: the same command and shell as line {seen[key]}")
        seen[key] = number
        rows.append(Row(name, number, command, shell, now, want, why))
    if not header_seen:
        raise TableError(f"{name}: no header line")
    return rows


def outcome_of(output: Dict[str, Any], record: Dict[str, Any]) -> str:
    """The one place that turns a hook answer into pass / hold / refuse (see the top of the file)."""
    decision = output.get("permissionDecision", "")
    if not decision:
        return "pass"
    if decision == "ask":
        return "hold"
    external = record.get("external")
    outside = external.get("decision") if isinstance(external, dict) else ""
    if record.get("kind") in REFUSED_KINDS:
        return "refuse"
    if record.get("kind") in HELD_KINDS or outside in HELD_DECISIONS:
        return "hold"
    return "refuse"


class GateSecurityTests(TaskCase):
    results: Optional[List[Tuple[Row, str]]] = None  # the rows are run once for the whole class: 250 hook processes

    def setUp(self) -> None:
        super().setUp()
        use_packs(self.root, "sqlserver")
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {
            "acmedw-dev": {"type": "sqlserver", "env": "dev", "host": "localhost", "port": "14332", "auth": "sql"},
            "acmedw-prod": {"type": "sqlserver", "env": "prod", "host": "localhost", "port": "14339", "auth": "sql"}}}), encoding="utf-8")
        board_serve_file(self.root).parent.mkdir(parents=True, exist_ok=True)
        board_serve_file(self.root).write_text(json.dumps({"port": BOARD_PORT}), encoding="utf-8")
        self.new()
        manual = self.root / MANUAL
        manual.mkdir(parents=True, exist_ok=True)
        (manual / "check.py").write_text("print('ok')\n", encoding="utf-8")
        (manual / "ok.sql").write_text("SELECT 1;\n", encoding="utf-8")

    def last_record(self) -> Dict[str, Any]:
        for file in sorted(logs_dir(self.root).rglob("*.jsonl")):
            if SESSION in file.name:
                lines = [line for line in file.read_text(encoding="utf-8").split("\n") if line.strip()]
                return json.loads(lines[-1]) if lines else {}
        return {}

    def run_row(self, row: Row) -> str:
        data = pre_tool(SESSION, TOOL[row.shell], {"command": row.text, "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        output = self.hook(data)
        return outcome_of(output, self.last_record() if output else {})

    def all_rows(self) -> List[Tuple[Row, str]]:
        if GateSecurityTests.results is None:
            rows = load("pass.tsv") + load("stop.tsv")
            GateSecurityTests.results = [(row, self.run_row(row)) for row in rows]
        return GateSecurityTests.results

    # --- the tables ---------------------------------------------------------------------------------------------------------------

    def test_the_tables_have_enough_rows(self) -> None:
        self.assertGreaterEqual(len(load("pass.tsv")), 60)
        self.assertGreaterEqual(len(load("stop.tsv")), 60)

    def test_the_persons_model_key_file_is_on_the_sensitive_file_list(self) -> None:  # W8-10: judged on the text only, the file is never read
        from modules.gate import listrules

        for command in ("cat ~/.config/harness-byok/providers.json", "ls ~/.config/harness-byok", "cat $HOME/.config/harness-byok/providers.json"):
            with self.subTest(command):
                self.assertIsNotNone(listrules.sensitive(command))
                self.assertEqual(self.run_row(Row("stop.tsv", 0, command, "bash", "hold", "hold", "W8-10")), "hold")

    def test_today_every_row_gets_the_outcome_the_table_records(self) -> None:
        wrong = [(row.table, row.line, row.command, row.now, got) for row, got in self.all_rows() if got != row.now]
        self.assertEqual(wrong, [])

    def test_no_row_is_left_to_change(self) -> None:
        """What the gate does is what the person decided, on every row: a row with `now != want` is a hole or a decision not built."""
        left = [(row.table, row.line, row.shell, row.command, got, row.want) for row, got in self.all_rows() if got != row.want]
        self.assertEqual(left, [])

    def test_now_and_want_are_the_same_in_the_tables(self) -> None:
        differ = [(row.table, row.line, row.command) for row in load("pass.tsv") + load("stop.tsv") if row.now != row.want]
        self.assertEqual(differ, [])

    # --- the loader ---------------------------------------------------------------------------------------------------------------

    def bad(self, text: str, name: str = "stop.tsv") -> str:
        (self.root / name).write_text("command\tshell\tnow\twant\twhy\n" + text, encoding="utf-8")
        with self.assertRaises(TableError) as caught:
            load(name, self.root)
        return str(caught.exception)

    def test_a_bad_row_fails_with_its_line_number(self) -> None:
        self.assertIn("stop.tsv:2: 4 columns", self.bad("git push\tbash\trefuse\twhy\n"))
        self.assertIn("stop.tsv:2: unknown outcome 'maybe' in now", self.bad("git push\tbash\tmaybe\trefuse\twhy\n"))
        self.assertIn("stop.tsv:3: unknown shell 'zsh'", self.bad("git push\tbash\trefuse\trefuse\tw\ngit gc\tzsh\trefuse\trefuse\tw\n"))
        self.assertIn("stop.tsv:2: want 'pass' is not allowed in stop.tsv", self.bad("git status\tbash\tpass\tpass\tw\n"))
        self.assertIn("pass.tsv:2: want 'hold' is not allowed in pass.tsv", self.bad("git pull\tbash\thold\thold\tw\n", "pass.tsv"))
        self.assertIn("stop.tsv:3: the same command and shell as line 2", self.bad("git gc\tbash\trefuse\trefuse\tw\ngit gc\tbash\thold\trefuse\tw\n"))
        self.assertIn("stop.tsv:2: an empty command or why", self.bad("git gc\tbash\trefuse\trefuse\t\n"))

    def test_the_same_command_in_the_other_shell_is_another_row_and_comments_are_skipped(self) -> None:
        (self.root / "stop.tsv").write_text("# a comment\ncommand\tshell\tnow\twant\twhy\n\n# x\ngit gc\tbash\trefuse\trefuse\tw\ngit gc\tpwsh\trefuse\trefuse\tw\n", encoding="utf-8")
        rows = load("stop.tsv", self.root)
        self.assertEqual([(row.line, row.shell) for row in rows], [(5, "bash"), (6, "pwsh")])

    def test_the_mapping(self) -> None:
        self.assertEqual(outcome_of({}, {}), "pass")
        self.assertEqual(outcome_of({"permissionDecision": "ask"}, {}), "hold")
        self.assertEqual(outcome_of({"permissionDecision": "deny"}, {"kind": "git-approval"}), "hold")
        self.assertEqual(outcome_of({"permissionDecision": "deny"}, {"kind": "terminal-approval"}), "hold")
        self.assertEqual(outcome_of({"permissionDecision": "deny"}, {"kind": "external-outbox"}), "hold")
        self.assertEqual(outcome_of({"permissionDecision": "deny"}, {"external": {"decision": "human"}}), "hold")
        self.assertEqual(outcome_of({"permissionDecision": "deny"}, {"kind": "external-unseen", "external": {"decision": "deny"}}), "refuse")
        self.assertEqual(outcome_of({"permissionDecision": "deny"}, {}), "refuse")
        self.assertEqual(outcome_of({"permissionDecision": "deny"}, {"kind": "list-refused", "external": {"decision": "human"}}), "refuse")


# --- the page `docs/15-gate-list.md` stays true ------------------------------------------------------------------------------------------------------------------------------------------------

PAGE = support.REPO / "docs" / "15-gate-list.md"
PAGE_RESULTS = {"What passes": "pass", "What waits for your approval": "hold", "What is refused": "refuse"}
PAGE_SHELLS = {"bash": "bash", "PowerShell": "pwsh"}
MARK = "* "  # a row whose `why` starts with this is on the page (user-facing); the other rows are tests only


class EditorToolTests(TaskCase):
    """LISTS A1-A3: an editor tool that reaches a file of the sensitive-file list is refused with the way to ask (the terminal read waits on a card); an example file passes."""

    def setUp(self) -> None:
        super().setUp()
        self.new()

    def judge(self, tool: str, arguments: Dict[str, Any]) -> Tuple[Dict[str, Any], str]:
        data = pre_tool(SESSION, tool, arguments)
        data["cwd"] = str(self.root)
        output = self.hook(data)
        return output, json.dumps(output)

    def test_a_read_tool_on_a_private_key_is_refused_and_says_how_to_ask(self) -> None:
        key = str(Path.home() / ".ssh" / "id_rsa")
        for tool, arguments in (("read_file", {"filePath": key}), ("view", {"path": key})):
            output, text = self.judge(tool, arguments)
            self.assertIn("deny", text, tool)
            self.assertIn("cat " + key, text, tool)

    def test_a_read_tool_on_an_example_env_file_is_not_refused_for_the_list(self) -> None:
        output, text = self.judge("read_file", {"filePath": str(self.root / ".env.example")})
        self.assertNotIn("sensitive", text.lower())
        self.assertNotIn("cat ", text)


def page_rows(text: str) -> List[Tuple[str, str, str]]:
    """`(result, shell, command)` for each row of the tables of the three result sections of the page (`\\|` in a cell is a `|`)."""
    rows: List[Tuple[str, str, str]] = []
    result = ""
    for line in text.split("\n"):
        if line.startswith("## "):
            result = PAGE_RESULTS.get(line[3:].strip(), "")
            continue
        if not result or not line.startswith("|"):
            continue
        cells = [cell.strip().replace("\\|", "|") for cell in re.split(r"(?<!\\)\|", line.strip()[1:-1])]
        if len(cells) != 3 or cells[0] in ("Command", "") or set(cells[0]) <= set("-: "):
            continue
        command = cells[0]
        if not (command.startswith("`") and command.endswith("`")):
            raise TableError(f"{PAGE.name}: the command cell of {line!r} is not in backticks")
        if cells[1] not in PAGE_SHELLS:
            raise TableError(f"{PAGE.name}: unknown shell {cells[1]!r} in {line!r}")
        rows.append((result, PAGE_SHELLS[cells[1]], command[1:-1]))
    return rows


class GateListPageTests(unittest.TestCase):
    """The page of the gate list says what the tables say. Rows marked with `* ` at the start of `why` are on the page (user-facing: the page shows a kind of command by an example); the other rows are tests only."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.text = PAGE.read_text(encoding="utf-8")
        cls.table = {(row.command, row.shell): row for row in load("pass.tsv") + load("stop.tsv")}

    def test_every_example_of_the_page_is_a_row_with_the_same_result(self) -> None:
        shown = page_rows(self.text)
        self.assertGreaterEqual(len(shown), 100)
        wrong = []
        for result, shell, command in shown:
            row = self.table.get((command, shell))
            if row is None or row.want != result or row.now != result:
                wrong.append((result, shell, command, row.want if row else "no such row"))
        self.assertEqual(wrong, [])

    def test_every_marked_row_is_on_the_page(self) -> None:
        shown = {(shell, command): result for result, shell, command in page_rows(self.text)}
        missing = [(row.table, row.line, row.shell, row.command) for row in self.table.values() if row.why.startswith(MARK) and shown.get((row.shell, row.command)) != row.want]
        self.assertEqual(missing, [])

    def test_a_command_is_on_the_page_once_per_shell(self) -> None:
        shown = [(shell, command) for _result, shell, command in page_rows(self.text)]
        self.assertEqual([item for item in dict.fromkeys(shown) if shown.count(item) > 1], [])

    def test_the_page_has_its_sections_and_its_limits(self) -> None:
        headings = [line[3:].strip() for line in self.text.split("\n") if line.startswith("## ")]
        for name in ("What passes", "What waits for your approval", "What is refused", "What the gate cannot see or stop"):
            self.assertIn(name, headings)
        limits = self.text.split("## What the gate cannot see or stop", 1)[1]
        for word in ("outside the task folder", "sensitive-file list", "after it starts", "from a file"):
            self.assertIn(word, limits)

    def test_the_page_names_every_file_of_the_sensitive_file_list(self) -> None:
        from modules.gate import listrules

        plain = self.text.lower().replace("\\", "/")
        missing = [entry for entry in listrules.SENSITIVE_FILES if entry.lower().strip("*/") not in plain]
        self.assertEqual(missing, [])

    def test_the_page_is_linked_from_the_guardrails_page_and_the_readme(self) -> None:
        self.assertIn("15-gate-list.md", (support.REPO / "docs" / "12-guardrails-and-gate.md").read_text(encoding="utf-8"))
        self.assertIn("15-gate-list.md", (support.REPO / "README.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
