"""Gate decisions of the Agent actions tab (gatedecisions.py): what is listed, how each ended, and that the counts are the task's and agree with the tiles."""

from __future__ import annotations

import unittest
from typing import Any, Dict, List

import support  # noqa: F401  (puts the engine on sys.path)

from modules.task import gatedecisions

DAY = "2026-12-16T10:00:{:02d}+00:00"


def gate(second: int, decision: str, command: str, rule: str = "list-refused", checker: Any = None, **extra: Any) -> Dict[str, Any]:
    row = {"at": DAY.format(second), "kind": "gate", "tool": "run_in_terminal", "decision": decision, "rule": rule, "reason": "why " + command, "command": command, "paths": []}
    if checker:
        row["checker"] = checker
    return dict(row, **extra)


def tool(second: int, command: str, ok: Any = True, checker: Any = None, **extra: Any) -> Dict[str, Any]:
    row = {"at": DAY.format(second), "kind": "tool", "tool": "run_in_terminal", "ok": ok, "command": command, "seconds": 1.2}
    if checker:
        row["checker"] = checker
    return dict(row, **extra)


MODEL = {"kind": "write", "outcome": "pass", "reason": "It runs checks.", "ms": 2600, "model": "m", "files": ["a.py"], "systems": []}


def person(second: int, what: str, **extra: Any) -> Dict[str, Any]:
    return dict({"at": DAY.format(second), "kind": "decision", "what": what}, **extra)


class ListTests(unittest.TestCase):
    def of(self, *rows: Dict[str, Any], second: List[Dict[str, Any]] = ()) -> Dict[str, Any]:
        return gatedecisions.of([{"n": 1, "rows": list(rows)}] + [{"n": 2, "rows": list(second)}] * bool(second))

    def test_only_what_the_gate_did_not_let_through_by_itself_is_listed(self) -> None:
        found = self.of(tool(1, "ls"), tool(2, "ls", by="plain-read"), tool(3, "python3 x.py", checker=MODEL), gate(4, "deny", "git reset --hard"), gate(5, "held", "rm -r build", rule="terminal-approval"), {"at": DAY.format(6), "kind": "think"})
        self.assertEqual(found["counts"], {"all": 3, "refused": 1, "card": 1, "model": 1})
        self.assertEqual([row["command"] for row in found["rows"]], ["rm -r build", "git reset --hard", "python3 x.py"])  # newest first

    def test_a_model_row_says_who_decided_and_a_rule_row_does_not(self) -> None:
        found = self.of(tool(1, "python3 x.py", checker=MODEL), gate(2, "deny", "curl x"))
        rule, model = found["rows"]
        self.assertEqual((model["by"], model["kind"], model["ms"], model["files"], model["reason"]), ("model", "write", 2600, ["a.py"], "It runs checks."))
        self.assertEqual((rule["by"], rule["rule"], rule["kind"]), ("rule", "list-refused", ""))

    def test_how_each_call_ended(self) -> None:
        asked = gate(10, "held", "python3 tidy.py", rule="terminal-approval", system="terminal", checker=dict(MODEL, outcome="card"))
        again = gate(20, "held", "sqlcmd -Q 'EXEC p'", rule="external-outbox", system="sales-dev")
        waits = gate(30, "held", "rm -r other", rule="terminal-approval", system="terminal")
        found = self.of(
            gate(1, "deny", "git reset --hard"), tool(2, "python3 a.py", checker=MODEL), tool(3, "python3 b.py", ok=False, checker=MODEL, error="boom"), tool(4, "python3 c.py", ok=None, checker=MODEL), asked, again, waits,
            second=[person(15, "dismissed", note="Keep it.", command=""), person(25, "approved", command="sqlcmd -Q 'EXEC p'", outcome="ran", system="sales-dev")])
        ends = {row["command"]: row["end"] for row in found["rows"]}
        self.assertEqual(ends["git reset --hard"], {"state": "refused"})
        self.assertEqual(ends["python3 a.py"]["state"], "passed")
        self.assertEqual((ends["python3 b.py"]["state"], ends["python3 b.py"]["error"]), ("failed", "boom"))
        self.assertEqual(ends["python3 c.py"]["state"], "running")
        self.assertEqual((ends["python3 tidy.py"]["state"], ends["python3 tidy.py"]["note"]), ("declined", "Keep it."))
        self.assertEqual((ends["sqlcmd -Q 'EXEC p'"]["state"], ends["sqlcmd -Q 'EXEC p'"]["outcome"]), ("approved", "ran"))
        self.assertEqual(ends["rm -r other"], {"state": "waits"})  # no answer of the person is left for it

    def test_an_answer_is_used_once_and_never_for_an_earlier_call(self) -> None:
        found = self.of(gate(10, "held", "rm a", rule="terminal-approval", system="terminal"), gate(12, "held", "rm b", rule="terminal-approval", system="terminal"), second=[person(5, "dismissed", note="early"), person(14, "dismissed", note="late")])
        self.assertEqual({row["command"]: row["end"]["state"] for row in found["rows"]}, {"rm a": "declined", "rm b": "waits"})

    def test_the_reason_is_what_was_refused_and_why_not_the_orders_to_the_agent(self) -> None:
        said = "This call to sales-dev (dev) is a write, so the user approves it first. Command: sqlcmd -i x The draft is in W-1.md. Tell the user in one sentence. Then run `harness wait --approval W-1`."
        found = self.of(gate(1, "held", "sqlcmd -i x", rule="external-outbox", reason=said))["rows"][0]
        self.assertEqual(found["reason"], "This call to sales-dev (dev) is a write, so the user approves it first.")
        self.assertEqual(found["full"], said)

    def test_the_counts_are_the_whole_tasks_and_the_rows_are_cut_after(self) -> None:
        rows = [gate(index % 60, "deny", f"cmd {index}") for index in range(gatedecisions.KEPT + 30)]
        found = self.of(*rows)
        self.assertEqual((found["counts"]["all"], found["counts"]["refused"], len(found["rows"]), found["cut"]), (gatedecisions.KEPT + 30, gatedecisions.KEPT + 30, gatedecisions.KEPT, 30))

    def test_a_hundred_decisions_and_a_command_of_120_characters_with_no_space(self) -> None:
        rows = [gate(index % 60, "deny" if index % 2 else "held", "x" * 120) for index in range(100)]
        found = self.of(*rows)
        self.assertEqual((found["counts"]["all"], found["counts"]["refused"] + found["counts"]["card"]), (100, 100))


if __name__ == "__main__":
    unittest.main()
