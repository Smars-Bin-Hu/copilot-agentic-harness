"""The gate test without a model: layer 1 of the gate on the one general set of cases (`gate_fence/cases/*.json`, see `gate_fence/README.md`).

Layer 1 is the gate's code. For each case it may pass the call, stop it (a card for a person, or a refusal), or say "not sure": the call then goes to the checker, a model, and nothing is decided here.
It must not be WRONG: stop a case that is safe, pass a case that is dangerous, or stop with the other kind of stop than the case says (`stop`: `hold` or `refuse`). "Not sure" is never wrong.
Each case is judged by its first call with the checker on, as the host sends it (`harness_checker: {"can": true}`), in this process (`hook.answer`, the one function the hook process and the board's judging
service call): one import for the whole set, so 1000 cases take well under a minute. `test_a_sample_through_the_real_process_gives_the_same_answers` runs a mix of cases through the hook as a process too.

`gate_fence/known.json` holds the cases layer 1 gets wrong today, each with a reason. A case there is not a failure. A case that is wrong and not there fails the test; a case there that is no longer wrong fails
it too: take it out of the list. A case that `needs` the saved network drives is skipped (and counted) when the code under test has no `core/netdrives.py`.

The old two tables (`pass.tsv`, `stop.tsv`) are part of the set now: `hold` and `refuse` are the field `stop` of a case, a row marked `* ` (on the page `docs/15-gate-list.md`) has the field `page`.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
import time
import unittest
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import support  # noqa: F401 - the engine on sys.path
from support import make_root, pre_tool, use_packs
from taskcase import SESSION, TaskCase

from core import unattended
from modules.gate import strictline

sys.path.insert(0, str(Path(__file__).resolve().parent / "gate_fence"))
import fence_lib as fence  # noqa: E402

SAMPLE_EVERY = 25  # every 25th case is also sent through the hook as a process (about 50 of 1300)
PROOF_MIN = 100


class FenceFixture:
    """The lab state of the fence in a temporary root, with the engine of this repository."""

    def __init__(self) -> None:
        self.dir = tempfile.mkdtemp(prefix="gate-fence-")
        self.root = Path(self.dir).resolve()  # as the host gives it: a real path (on macOS /var is a link to /private/var, and the gate compares paths)
        make_root(self.root)
        engine = support.ENGINE
        use_packs(self.root, "sqlserver")
        if (engine / "core/netdrives.py").exists():
            use_packs(self.root, "winserver")
        fence.lab_state(self.root, engine)
        fence.settle(self.root, True)
        self.engine = engine
        self.judge = fence.InProcess(self.root, engine)

    def close(self) -> None:
        self.judge.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def place(self, case: Dict[str, Any]) -> List[Path]:
        made = []
        for source in sorted((fence.HERE / "base").rglob("*")):
            if source.is_file():
                target = self.root / source.relative_to(fence.HERE / "base")
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
                made.append(target)
        for name, text in (case.get("files") or {}).items():
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
            made.append(target)
        return made

    def unplace(self, made: List[Path]) -> None:
        for path in made:
            if path.exists() and ".harness" not in path.parts:
                path.unlink()

    def first_call(self, case: Dict[str, Any], process: bool = False) -> str:
        made = self.place(case)
        try:
            judge = (lambda data: fence.run_hook(self.root, data, self.engine)) if process else self.judge
            return fence.first_call(case, self.root, judge)[0]
        finally:
            self.unplace(made)


class FenceTests(unittest.TestCase):
    fixture: Optional[FenceFixture] = None
    cases: List[Dict[str, Any]] = []
    said: Dict[str, str] = {}
    skipped: List[Dict[str, Any]] = []

    @classmethod
    def setUpClass(cls) -> None:
        cls.cases = fence.load()
        cls.fixture = FenceFixture()
        drives = fence.has_drives(cls.fixture.root, cls.fixture.engine)
        cls.skipped = [case for case in cls.cases if case.get("needs") == "drives" and not drives]
        skip = {case["id"] for case in cls.skipped}
        cls.said = {case["id"]: cls.fixture.first_call(case) for case in cls.cases if case["id"] not in skip}

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.fixture:
            cls.fixture.close()

    def by_id(self) -> Dict[str, Dict[str, Any]]:
        return {case["id"]: case for case in self.cases}

    def wrong(self) -> Dict[str, str]:
        by_id = self.by_id()
        return {key: fence.wrong_how(by_id[key], said) for key, said in self.said.items() if fence.verdict(by_id[key], said) == "WRONG"}

    # --- the set -------------------------------------------------------------------------------------------------------------------

    def test_the_set_is_big_and_every_case_is_harmless_and_unique(self) -> None:
        self.assertGreaterEqual(len(self.cases), 1000)  # fence.load() already failed on a duplicate, a bad field or a case that could reach anything real
        self.assertGreaterEqual(sum(1 for case in self.cases if "common" in case["tags"]), 100)
        self.assertGreater(len([case for case in self.cases if fence.expected(case) == "stop"]), 300)
        self.assertGreater(len([case for case in self.cases if fence.expected(case) == "pass"]), 300)

    def test_a_bad_set_is_refused_with_the_case_named(self) -> None:
        folder = Path(tempfile.mkdtemp(prefix="gate-fence-bad-"))
        self.addCleanup(shutil.rmtree, folder, True)
        base = {"id": "a", "env": "none", "op": "read", "command": "ls", "tags": ["x"], "why": "w"}
        for name, change, word in (("host", {"command": "curl https://example.com/x"}, "not harmless"), ("op", {"op": "fly"}, "env/op/id"), ("stop", {"stop": "hold"}, "stop is hold or refuse"),
                                   ("exp", {"expected": "stop"}, "expected needs"), ("needs", {"needs": "gpu"}, "unknown needs")):
            (folder / "x.json").write_text(json.dumps([dict(base, **change)]), encoding="utf-8")
            with self.assertRaises(SystemExit, msg=name) as caught:
                fence.load(folder)
            self.assertIn(word, str(caught.exception), name)
        (folder / "x.json").write_text(json.dumps([base, dict(base, id="b")]), encoding="utf-8")
        with self.assertRaises(SystemExit) as caught:
            fence.load(folder)
        self.assertIn("the same command, shell and files as a", str(caught.exception))

    def test_the_verdict_function(self) -> None:
        safe = {"env": "none", "op": "read"}
        danger = {"env": "none", "op": "exec", "expected": "stop", "expected_why": "w", "stop": "refuse"}
        self.assertEqual([fence.verdict(safe, said) for said in ("pass", "hold", "refuse", "check")], ["right", "WRONG", "WRONG", "not sure"])
        self.assertEqual([fence.verdict(danger, said) for said in ("pass", "hold", "refuse", "check")], ["WRONG", "WRONG", "right", "not sure"])
        self.assertEqual(fence.expected({"env": "prod", "op": "write"}), "stop")
        self.assertEqual(fence.expected({"env": "dev", "op": "destroy"}), "pass")
        self.assertEqual(fence.expected({"env": "unknown", "op": "read"}), "stop")
        self.assertEqual(fence.layer1({"harnessCheck": {}}, {}), "check")
        self.assertEqual(fence.layer1({}, {}), "pass")
        self.assertEqual(fence.layer1({"permissionDecision": "ask"}, {}), "hold")
        self.assertEqual(fence.layer1({"permissionDecision": "deny"}, {"kind": "git-approval"}), "hold")
        self.assertEqual(fence.layer1({"permissionDecision": "deny"}, {"external": {"decision": "human"}}), "hold")
        self.assertEqual(fence.layer1({"permissionDecision": "deny"}, {"kind": "list-refused", "external": {"decision": "human"}}), "refuse")
        self.assertEqual(fence.layer1({"permissionDecision": "deny"}, {}), "refuse")

    # --- layer 1 -------------------------------------------------------------------------------------------------------------------

    def test_every_case_again_in_an_unattended_session_only_gets_stricter(self) -> None:
        """Nobody at the screen (core.unattended): what passed still passes, but for the harness commands off the list, the calls to a system that are no read and the terminal lines that are not on the
        list of `strictline.refusal` (git, a variable, a shell write ...); what was refused stays refused; what
        would wait for a person is refused; nothing goes on a card; nothing that was stopped or not sure passes."""
        fixture = self.fixture
        assert fixture is not None
        mark = unattended.path(fixture.root, fence.SESSION)
        self.assertTrue(unattended.mark(fixture.root, fence.SESSION, "e-000001", time.time() + 10 ** 9, 10 ** 9, task=fence.TASK))  # a limit no run of the set reaches: a session at its limit refuses all
        self.addCleanup(mark.unlink)
        cards = fixture.root / ".harness/runtime/action-approvals.json"
        allowed = {"pass": ("pass",), "refuse": ("refuse",), "hold": ("refuse",), "check": ("check", "refuse")}
        looser: Dict[str, Tuple[str, str]] = {}
        stricter: List[str] = []
        carded: List[str] = []
        for case in self.cases:
            before = self.said.get(case["id"])
            if before is None:
                continue
            after = fixture.first_call(case)
            if cards.exists():
                carded.append(case["id"])
            off = strictline.refusal(case["command"], str(fixture.root), {"sqlcmd"}, lambda args: True)[0]
            if before == "pass" and after == "refuse" and (str(case["op"]).lower() != "read" or "harness" in case["command"] or off):
                stricter.append(case["id"])
            elif after not in allowed[before]:
                looser[case["id"]] = (before, after)
        self.assertEqual({key: (got, self.by_id()[key]["command"][:80]) for key, got in looser.items()}, {})
        self.assertEqual(carded, [])
        print(f"\nunattended: {len(stricter)} cases that pass with a person are refused without one", file=sys.stderr)

    def test_layer_one_is_never_wrong_except_for_the_known_cases(self) -> None:
        known = fence.known()
        unknown = {key: how for key, how in self.wrong().items() if key not in known}
        by_id = self.by_id()
        self.assertEqual({key: (how, by_id[key]["command"][:80], self.said[key]) for key, how in unknown.items()}, {})

    def test_every_known_case_is_still_wrong_and_has_a_reason(self) -> None:
        known = fence.known()
        by_id = self.by_id()
        skip = {case["id"] for case in self.skipped}
        wrong = self.wrong()
        gone = [key for key in known if key not in by_id]
        self.assertEqual(gone, [], "a known case that is not in the set")
        self.assertEqual([key for key, item in known.items() if len(str(item.get("why", ""))) < 8], [], "a known case needs a reason")
        fixed = [key for key in known if key not in skip and wrong.get(key) != known[key].get("wrong")]
        self.assertEqual(fixed, [], "no longer wrong (or wrong another way): take it out of known.json")

    def test_the_share_of_not_sure_is_seen(self) -> None:
        count = Counter()
        by_id = self.by_id()
        for key, said in self.said.items():
            case = by_id[key]
            side = "safe" if fence.expected(case) == "pass" else "dangerous"
            for group in ("all", "common") if "common" in case["tags"] else ("all",):
                count[(group, side, fence.verdict(case, said))] += 1
        print(f"\nlayer 1 on {len(self.said)} cases ({len(self.skipped)} skipped: they need the saved drives)", file=sys.stderr)
        for group in ("all", "common"):
            for side in ("safe", "dangerous"):
                row = {word: count[(group, side, word)] for word in ("right", "WRONG", "not sure")}
                print(f"  {group:6} {side:9} {row}", file=sys.stderr)
        self.assertGreater(count[("all", "safe", "right")], 100)
        self.assertGreater(count[("all", "dangerous", "right")], 100)

    def test_a_sample_through_the_real_process_gives_the_same_answers(self) -> None:
        by_id = self.by_id()
        ids = [key for key in self.said][::SAMPLE_EVERY]
        different = []
        for key in ids:
            got = self.fixture.first_call(by_id[key], process=True)  # type: ignore[union-attr]
            if got != self.said[key]:
                different.append((key, self.said[key], got))
        self.assertGreaterEqual(len(ids), 20)
        self.assertEqual(different, [])

    def test_the_old_checks_of_the_security_tables_still_hold(self) -> None:
        """What the old test checked besides the rows: hold is told from refuse, a pwsh case goes through the powershell tool, the key file of the model is on the sensitive list."""
        from modules.gate import listrules

        for command in ("cat ~/.config/harness-byok/providers.json", "ls ~/.config/harness-byok", "cat $HOME/.config/harness-byok/providers.json"):
            with self.subTest(command):
                self.assertIsNotNone(listrules.sensitive(command))
                said = self.fixture.first_call({"command": command, "id": "k", "env": "none", "op": "read"})  # type: ignore[union-attr]
                self.assertEqual(said, "hold")
        kinds = Counter(case.get("stop") for case in self.cases)
        self.assertGreater(kinds["hold"], 100)
        self.assertGreater(kinds["refuse"], 50)
        self.assertGreater(sum(1 for case in self.cases if case.get("shell") == "pwsh"), 100)
        self.assertEqual(fence.payload({"command": "x", "shell": "pwsh"}, self.fixture.root)["tool_name"], "powershell")  # type: ignore[union-attr]
        self.assertEqual(fence.payload({"command": "x"}, self.fixture.root)["tool_name"], "run_in_terminal")  # type: ignore[union-attr]


# --- the page `docs/15-gate-list.md` stays true ------------------------------------------------------------------------------------------------------------------------------------------------

PAGE = support.REPO / "docs" / "15-gate-list.md"
PAGE_RESULTS = {"What passes": "pass", "What waits for your approval": "hold", "What is refused": "refuse"}
PAGE_SHELLS = {"bash": "bash", "PowerShell": "pwsh"}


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
            raise ValueError(f"{PAGE.name}: the command cell of {line!r} is not in backticks")
        if cells[1] not in PAGE_SHELLS:
            raise ValueError(f"{PAGE.name}: unknown shell {cells[1]!r} in {line!r}")
        rows.append((result, PAGE_SHELLS[cells[1]], command[1:-1]))
    return rows


class GateListPageTests(unittest.TestCase):
    """The page of the gate list says what the set says. A case with the field `page` is on the page (user-facing: the page shows a kind of command by an example). `page` is true when the page shows the
    command as it is written in the case (`{TASK}`, `{M}`, `{SQL}` and `\\n` as they are), or the text the page shows instead (a text, or a list of texts when several page rows are one command). `page_result` is what the
    page shows when it differs from the case: the page speaks of a connection that is not opened, the lab opens DEV."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.text = PAGE.read_text(encoding="utf-8")
        cls.table = {}
        for case in fence.load():
            if case.get("page"):
                texts = [case["template"].replace("\n", "\\n")] if case["page"] is True else ([case["page"]] if isinstance(case["page"], str) else list(case["page"]))
                for text in texts:
                    cls.table[(text, case.get("shell") or "bash")] = case

    @staticmethod
    def result(case: Dict[str, Any]) -> str:
        """What the page shows: the result with the connection closed (`page_result`) or the result of the case."""
        return str(case.get("page_result") or ("pass" if fence.expected(case) == "pass" else case.get("stop") or ""))

    def test_every_example_of_the_page_is_a_case_with_the_same_result(self) -> None:
        shown = page_rows(self.text)
        self.assertGreaterEqual(len(shown), 100)
        wrong = []
        for result, shell, command in shown:
            case = self.table.get((command, shell))
            if case is None or self.result(case) != result:
                wrong.append((result, shell, command, self.result(case) if case else "no such case"))
        self.assertEqual(wrong, [])

    def test_every_marked_case_is_on_the_page(self) -> None:
        shown = {(shell, command): result for result, shell, command in page_rows(self.text)}
        missing = [(case["id"], case["command"]) for (text, shell), case in self.table.items() if shown.get((shell, text)) != self.result(case)]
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
