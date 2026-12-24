"""A session with the unattended mark (`core.unattended`): nobody is at the screen, so what would wait for a person is refused, and nothing is put on a card.

Each exit that leads to a person is one test: once in an ordinary session (as before) and once in a marked one. The hook runs as a process, as the host runs it. The answers the CLI way and the VS Code
way give to a permission request or a form are not here: they are not the hook's."""

from __future__ import annotations

import json
import os
import sys
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest import mock

from support import HOOK, payload, pre_tool, use_packs
from taskcase import NAME, SESSION, TASK, TaskCase

from core import messages, unattended
from core.context import Context
from modules.gate import handler as gate_handler
from modules.gate import harnesscmd
from modules.task import tasklife, tasktrace

sys.path.insert(0, str(Path(__file__).resolve().parent / "gate_fence"))
import fence_lib as fence  # noqa: E402

SQL = "sqlcmd -S sql-dev-01.corp.invalid -C -d SalesDW"


def before(key: str) -> str:
    """The start of a fixed text, up to its first placeholder, without its first word: the breaker puts its own in front of a refusal that came three times."""
    return messages.text(key).split("{why}")[0].rstrip("（( ").split("：", 1)[-1]


REFUSED = before("unattended.refused")
ENDED = before("unattended.ended")


class UnattendedCase(TaskCase):
    def setUp(self) -> None:
        super().setUp()
        use_packs(self.root, "sqlserver", "demotracker")
        (self.root / ".harness" / "policies" / "connections.company.json").write_text(json.dumps(fence.CONNECTIONS), encoding="utf-8")
        self.new()

    def mark(self, session: str = SESSION, seconds: float = 3600, limit: int = 100, task: str = NAME) -> None:
        self.assertTrue(unattended.mark(self.root, session, "e-000001", time.time() + seconds, limit, task=task))

    def record(self, session: str = SESSION) -> Dict[str, Any]:
        return unattended.read(self.root, session) or {}

    def call(self, tool: str, arguments: Dict[str, Any], session: str = SESSION, **extra: Any) -> Dict[str, Any]:
        data = pre_tool(session, tool, arguments)
        data["cwd"] = str(self.root)
        data.update(extra)
        return self.hook(data)

    def run_line(self, command: str, session: str = SESSION, **extra: Any) -> Dict[str, Any]:
        return self.call("run_in_terminal", {"command": command, "explanation": "t", "isBackground": False}, session, **extra)

    def cards(self) -> List[Dict[str, Any]]:
        found: List[Dict[str, Any]] = []
        for name in ("action-approvals.json", "git-approvals.json"):
            file = self.root / ".harness" / "runtime" / name
            if file.exists():
                found += json.loads(file.read_text(encoding="utf-8")).get("entries", [])
        return found

    def drop_cards(self) -> None:
        for name in ("action-approvals.json", "git-approvals.json"):
            (self.root / ".harness" / "runtime" / name).unlink(missing_ok=True)

    def logged(self, session: str = SESSION) -> Dict[str, Any]:
        lines: List[str] = []
        for file in sorted((self.root / ".harness" / "runtime" / "logs").rglob("*.jsonl")):
            if session in file.name:
                lines = [line for line in file.read_text(encoding="utf-8").split("\n") if line.strip()]
        return json.loads(lines[-1])

    def assertRefused(self, output: Dict[str, Any], session: str = SESSION) -> None:
        self.assertEqual(output.get("permissionDecision"), "deny", output)
        self.assertIn(REFUSED, output["permissionDecisionReason"])
        self.assertEqual(self.logged(session).get("kind"), "unattended")

    def assertAllowed(self, output: Dict[str, Any]) -> None:
        self.assertEqual(output.get("permissionDecision"), "allow", output)

    def exit_both_ways(self, ask: Any, ordinary: str, kind: str = "", session: str = SESSION) -> Dict[str, Any]:
        """`ask()` once in the ordinary session (the decision `ordinary`, the log kind `kind`) and once marked: refused, counted, no card. Returns the second answer."""
        self.prompt("again", session)
        first = ask()
        self.assertEqual(first.get("permissionDecision", ""), ordinary, first)
        if kind:
            self.assertEqual(self.logged(session).get("kind"), kind)
        self.assertNotIn(REFUSED, first.get("permissionDecisionReason", ""))
        self.drop_cards()
        self.mark(session)
        count = self.record(session)["refusals"]
        second = ask()
        self.assertRefused(second, session)
        self.assertEqual(self.cards(), [])
        self.assertEqual(self.record(session)["refusals"], count + 1)
        return second


class ExitTests(UnattendedCase):
    def test_a_terminal_command_a_rule_holds(self) -> None:
        self.exit_both_ways(lambda: self.run_line("curl https://example.invalid/feed"), "deny", "terminal-approval")

    def test_a_git_commit_and_another_git_write(self) -> None:
        for line in ("git commit -m work", "git reset --soft HEAD~1"):
            with self.subTest(line):
                unattended.clear(self.root, SESSION)
                self.exit_both_ways(lambda: self.run_line(line), "deny", "git-approval")

    def test_a_write_and_a_run_on_a_system(self) -> None:
        for line in (f'{SQL} -Q "UPDATE dbo.t SET a = 1"', f'{SQL} -Q "EXEC dbo.usp_load"'):
            with self.subTest(line):
                unattended.clear(self.root, SESSION)
                self.exit_both_ways(lambda: self.run_line(line), "deny", "external-outbox")
                self.assertEqual(self.logged()["external"]["decision"], "deny")

    def test_a_call_of_a_pack_the_gate_cannot_judge(self) -> None:
        self.exit_both_ways(lambda: self.run_line(f'{SQL} -Q "$STATEMENT"'), "deny")

    def test_a_write_an_opened_connection_would_let_through(self) -> None:
        line = f'{SQL} -Q "UPDATE dbo.t SET a = 1"'
        tasklife.set_allow(self.root, NAME, "sales-dev", True, interactive=True)
        self.assertNotIn("permissionDecision", self.run_line(line))
        self.mark()
        self.assertRefused(self.run_line(line))
        self.assertAllowed(self.run_line(f'{SQL} -Q "SELECT 1"'))

    def test_what_the_checker_gives_to_the_person(self) -> None:
        """A script is on no list, so a marked session refuses it before the checker is asked."""
        line = "python3 load.py"
        (self.root / "load.py").write_text("print(1)\n", encoding="utf-8")
        from test_checker import said

        def ask() -> Dict[str, Any]:
            first = self.run_line(line, harness_checker={"can": True})
            if "harnessCheck" not in first:
                return first
            answer = said(self.root, line, {"1": {"kind": "external_write", "grave": False, "reason": "it writes"}})
            return self.run_line(line, harness_checker=answer)

        self.exit_both_ways(ask, "deny", "terminal-approval")
        self.assertNotIn("harnessCheck", self.run_line(line, harness_checker={"can": True}))
        self.assertEqual(self.cards(), [])

    def test_a_write_the_checker_passes_on_an_opened_connection(self) -> None:
        from test_checker import said

        line = "python3 load.py"
        (self.root / "load.py").write_text("print(1)\n", encoding="utf-8")
        tasklife.set_allow(self.root, NAME, "sales-dev", True, interactive=True)
        answer = said(self.root, line, {"1": {"kind": "external_write", "grave": False, "reason": "it writes", "systems": ["sales-dev"]}})
        self.assertNotIn("permissionDecision", self.run_line(line, harness_checker=answer))  # the ordinary session: the checker's pass stands
        self.assertEqual(self.logged().get("kind"), "checker-pass")
        self.mark()
        self.assertRefused(self.run_line(line, harness_checker=answer))

    def test_a_line_that_could_take_the_mark_away(self) -> None:
        """What today's gate has no word against, and could remove or move the mark: a marked session runs none of it, so the mark is there afterwards."""
        for line in ("perl -e 'unlink glob(q(.h*/runtime/unatt*/*))'", "awk 'BEGIN{system(\"rm .h*/runtime/unatt*/*\")}'", "perl -e 'rename(q(.harn).q(ess/runtime/unattended), q(moved_away))'",
                     "sed -n -f tidy.sed seed.txt", "gci .h*/runtime/unattended | foreach-object Delete", "PATH=bin ls", "bin/cat seed.txt", "git -C sub status",
                     f"python3 {TASK}/tidy.py", f'{SQL} -Q "SELECT 1" -o .harness/runtime/unattended/{SESSION}.json'):
            with self.subTest(line):
                unattended.clear(self.root, SESSION)
                self.prompt("again")
                self.mark()
                self.assertRefused(self.run_line(line))
                self.assertEqual((unattended.state(self.root, SESSION), self.cards()), ("on", []))

    def test_the_lines_of_a_read_only_run_pass(self) -> None:
        self.mark()
        query = "SELECT TOP (60) h.instance_id, LEFT(h.message, 1000) AS message FROM msdb.dbo.sysjobhistory AS h WHERE h.step_id > 0 AND h.run_status < 1 ORDER BY h.instance_id DESC"
        for line in (f'{SQL} -b -y 0 -Q "{query}"', f'{SQL} -Q "SELECT 1" | head -5', "harness skill show harness-my-task | grep -n -i task 2>/dev/null", f'"{self.root}/.harness/bin/harness" skill list',
                     "cd .workspace && ls -la", f'{SQL} -Q "SELECT 1" 2>&1; cat "{TASK}/TASK.md"', f'cat "{TASK}/TASK.md" | sort -u | uniq -c',
                     'harness task propose fix-key --kind fix --text "drop the fixed key (step 2); keep the rest" --why "duplicate key" --from --session-id sess-main'):
            with self.subTest(line):
                self.assertAllowed(self.run_line(line))
        self.assertEqual(self.record()["refusals"], 0)

    def test_a_network_drive(self) -> None:
        self.env["HARNESS_LAB_DRIVES"] = str(fence.fake_drives(self.root))
        import subprocess

        saved = subprocess.run([sys.executable, "-c", fence.SAVE_DRIVES, str(self.root), str(HOOK.parent)], cwd=self.root, env=self.env, capture_output=True, text=True, check=False)
        self.assertEqual(saved.returncode, 0, saved.stderr)
        self.exit_both_ways(lambda: self.call("powershell", {"command": "Remove-Item X:\\in\\old.csv"}), "deny", "terminal-approval")

    def test_an_mcp_tool_that_writes_and_one_that_reads(self) -> None:
        self.exit_both_ways(lambda: self.call("mcp_tracker_comment_ticket", {"id": "T-7"}), "ask")
        self.assertAllowed(self.call("mcp_tracker_get_ticket", {"id": "T-7"}))

    def test_a_question_to_the_person(self) -> None:
        def ask() -> Dict[str, Any]:
            return self.call("AskUserQuestion", {"questions": []})

        self.assertNotIn("permissionDecision", ask())
        self.mark()
        output = ask()
        self.assertEqual(output["permissionDecision"], "deny")
        self.assertEqual(output["permissionDecisionReason"], messages.text("unattended.no_answer"))  # the one text, not the refusal's beside it
        self.assertEqual(self.logged()["kind"], "unattended")
        self.assertEqual(self.record()["refusals"], 1)

    def test_an_ask_with_no_task_open(self) -> None:
        self.prompt("hello", "sess-free")
        self.exit_both_ways(lambda: self.run_line("rm -rf build/old", "sess-free"), "ask", session="sess-free")

    def test_a_call_left_to_copilot(self) -> None:
        policy = self.root / ".harness" / "policies" / "gate.json"
        data = json.loads(policy.read_text(encoding="utf-8"))
        data.update(assisted=True, checker=False)
        policy.write_text(json.dumps(data), encoding="utf-8")

        def ask() -> Dict[str, Any]:
            return self.run_line("frobnicate --all")

        self.assertTrue(ask().get("harnessLeave"))
        self.mark()
        output = ask()
        self.assertRefused(output)
        self.assertNotIn("harnessLeave", output)

    def test_a_web_fetch_and_a_tool_of_no_kind_on_the_list(self) -> None:
        for tool, arguments in (("WebFetch", {"url": "https://example.invalid/x"}), ("report_intent", {"intent": "x"}), ("write_bash", {"input": "y"}), ("mcp_other_update_thing", {})):
            with self.subTest(tool):
                unattended.clear(self.root, SESSION)
                self.exit_both_ways(lambda: self.call(tool, arguments), "")

    def test_a_harness_command_off_the_list(self) -> None:
        for line, ordinary in (("harness task handoff run --task job1", ""), ("harness task open other --session-id sess-main", ""), ("harness task list", ""), ("harness wait --approval W-1234ABCD", ""),
                               ("harness task new other --kind rca --session-id sess-free", None), ("harness task deliver --task other --summary done", ""), ("bash -c 'harness task open other'", "")):
            with self.subTest(line):
                unattended.clear(self.root, SESSION)
                self.prompt("again")
                if ordinary is not None:
                    self.assertNotIn(REFUSED, self.run_line(line).get("permissionDecisionReason", ""))
                self.mark()
                self.assertRefused(self.run_line(line))

    def test_what_is_allowed_says_allow(self) -> None:
        self.mark()
        (self.root / TASK / "REQ.md").touch()
        for output in (self.call("Read", {"path": str(self.root / TASK / "TASK.md")}), self.edit(f"{TASK}/RCA.md"), self.call("skill", {"skill": "harness-my-task"}),
                       self.run_line("ls -la"), self.run_line("harness connections find sales dev"), self.run_line("harness skill show harness-my-task"),
                       self.run_line(f"harness task deliver --task {NAME} --summary done"), self.run_line("harness task deliver --summary done"), self.run_line(f'{SQL} -Q "SELECT 1"'),
                       self.call("read_bash", {"shellId": "1"})):
            self.assertAllowed(output)
        self.assertEqual(self.record()["refusals"], 0)
        unattended.clear(self.root, SESSION)
        self.assertNotIn("permissionDecision", self.run_line("ls -la"))  # the ordinary session: as before

    def test_a_refusal_of_today_stays_and_is_not_counted(self) -> None:
        def ask() -> Dict[str, Any]:
            return self.edit(".harness/policies/gate.json")

        ordinary = ask()
        self.mark()
        self.assertEqual(ask(), ordinary)
        self.assertEqual(self.record()["refusals"], 0)

    def test_the_gate_that_raises_refuses(self) -> None:
        self.mark()
        with mock.patch.object(gate_handler, "_attended", side_effect=RuntimeError("broken")):
            decided = gate_handler.handle(self.event("ls"), Context(self.root, self.session_state(SESSION)))
        self.assertEqual((decided.permission, decided.facts["kind"]), ("deny", "unattended"))
        self.assertIn(REFUSED, decided.reason)
        self.assertEqual(self.record()["refusals"], 1)
        unattended.clear(self.root, SESSION)
        with mock.patch.object(gate_handler, "_attended", side_effect=RuntimeError("broken")):
            with self.assertRaises(RuntimeError):  # the ordinary session: the error goes on, as before
                gate_handler.handle(self.event("ls"), Context(self.root, self.session_state(SESSION)))

    def test_a_count_that_cannot_be_written_still_refuses(self) -> None:
        self.mark()
        with mock.patch.object(unattended, "atomic_write", side_effect=OSError("full")):
            decided = gate_handler.handle(self.event("curl https://example.invalid/x"), Context(self.root, self.session_state(SESSION)))
        self.assertEqual((decided.permission, decided.facts["kind"]), ("deny", "unattended"))
        self.assertIn(REFUSED, decided.reason)
        self.assertEqual(self.cards(), [])

    def event(self, command: str) -> Any:
        import adapters

        data = pre_tool(SESSION, "run_in_terminal", {"command": command})
        data["cwd"] = str(self.root)
        return adapters.detect(data).parse(data)


class EndedTests(UnattendedCase):
    def held_then_stop_again(self) -> None:
        self.drop_cards()
        self.held_then_stop()

    def stop(self) -> Dict[str, Any]:
        return self.hook(payload("Stop", SESSION, stop_hook_active=False))

    def every_call_is_refused(self) -> None:
        for output in (self.call("Read", {"path": str(self.root / TASK / "TASK.md")}), self.run_line("ls"), self.edit(f"{TASK}/RCA.md"), self.run_line(f'{SQL} -Q "SELECT 1"')):
            self.assertEqual(output.get("permissionDecision"), "deny", output)
            self.assertIn(ENDED, output["permissionDecisionReason"])
        asked = self.call("AskUserQuestion", {"questions": []})
        self.assertEqual(asked["permissionDecision"], "deny")
        self.assertNotIn(messages.text("unattended.no_answer"), asked["permissionDecisionReason"])

    def held_then_stop(self) -> None:
        """A held call the agent did not wait for: the ordinary Stop is blocked for it."""
        self.prompt("work")
        self.run_line("curl https://example.invalid/feed")
        self.assertEqual(len(self.cards()), 1)

    def test_a_running_mark_sends_nobody_to_wait_and_offers_nothing(self) -> None:
        self.held_then_stop()
        self.assertIn("--approval", self.stop().get("reason", ""))  # the ordinary session
        self.held_then_stop_again()
        self.mark()
        self.assertNotIn("--approval", self.stop().get("reason", ""))

    def test_past_the_deadline_every_call_is_refused_and_stop_is_not_held(self) -> None:
        self.held_then_stop()
        self.mark(seconds=-1)
        self.assertEqual(unattended.state(self.root, SESSION), "ended")
        self.assertEqual(self.stop(), {})
        self.every_call_is_refused()

    def test_a_mark_that_cannot_be_read(self) -> None:
        self.held_then_stop()
        unattended.path(self.root, SESSION).parent.mkdir(parents=True, exist_ok=True)
        unattended.path(self.root, SESSION).write_text("{not json", encoding="utf-8")
        self.assertEqual(unattended.read(self.root, SESSION), {"broken": True})
        self.assertFalse(unattended.mark(self.root, SESSION, "e-1", time.time() + 60, 5))
        self.assertEqual(self.stop(), {})
        self.every_call_is_refused()

    def test_a_full_refusal_budget(self) -> None:
        self.mark(limit=2)
        self.assertRefused(self.run_line("curl https://example.invalid/a"))
        self.assertEqual(unattended.state(self.root, SESSION), "on")
        self.assertRefused(self.run_line("git commit -m x"))
        self.assertEqual((self.record()["ended"], len(self.record()["calls"])), ("refusals", 2))
        self.assertEqual(self.stop(), {})
        self.every_call_is_refused()

    def test_the_question_that_fills_the_budget_gets_the_ended_text(self) -> None:
        self.mark(limit=1)
        self.assertIn(ENDED, self.call("AskUserQuestion", {"questions": []})["permissionDecisionReason"])


class SubagentTests(UnattendedCase):
    def test_a_subagent_of_copilot_cli_is_judged_by_the_chat_that_called_it(self) -> None:
        extra = {"agent_id": "a-1", "agent_type": "worker"}
        for line in ("curl https://example.invalid/x", "git commit -m x", f'{SQL} -Q "UPDATE dbo.t SET a = 1"', "harness task open other"):
            with self.subTest(line):
                unattended.clear(self.root, SESSION)
                self.prompt("again")
                self.assertNotIn(REFUSED, self.run_line(line, **extra).get("permissionDecisionReason", ""))
                self.drop_cards()
                self.mark()
                output = self.run_line(line, **extra)
                self.assertEqual(output.get("permissionDecision"), "deny", output)
                self.assertEqual(self.cards(), [])
        self.assertAllowed(self.run_line("ls", **extra))

    def test_a_subagent_in_a_session_of_its_own_is_judged_by_its_parent(self) -> None:
        self.mark()
        self.hook(payload("SubagentStart", SESSION, agent_type="mapper"))
        self.hook(payload("UserPromptSubmit", "sess-child", prompt="read the loader"))
        self.assertEqual(self.session_state("sess-child").get("parent_session_id"), SESSION)
        self.assertEqual(unattended.state(self.root, "sess-child"), "")
        for line in ("curl https://example.invalid/x", "git commit -m x", "harness task open other"):
            self.assertRefused(self.run_line(line, "sess-child"), "sess-child")
        self.assertEqual((self.cards(), self.record()["refusals"]), ([], 3))
        self.assertAllowed(self.run_line("ls", "sess-child"))


class PageTests(UnattendedCase):
    def test_the_page_counts_it_as_refused(self) -> None:
        self.prompt("work")
        self.mark()
        for line in ("curl https://example.invalid/x", f'{SQL} -Q "EXEC dbo.usp_load"'):
            self.assertRefused(self.run_line(line))
        with mock.patch.dict(os.environ, {"COPILOT_HOME": str(self.root / "copilot-home"), "HARNESS_ROOT": str(self.root)}):
            tree = tasktrace.tree(self.root, TASK, self.data())
        rows = tree["gate"]["rows"]
        self.assertEqual([(row["refused"], row["card"], row["end"]["state"]) for row in rows], [(True, False, "refused")] * 2)
        self.assertEqual((tree["gate"]["counts"]["refused"], tree["gate"]["counts"]["card"]), (2, 0))
        self.assertEqual(sum(node["blocked"] for node in tree["prompts"]), 2)


class RecordTests(UnattendedCase):
    def test_a_session_id_with_path_characters_names_no_file(self) -> None:
        for name in ("../../x", "a/b", "a\\b", "..", "", "x" * 81):
            with self.subTest(name):
                self.assertFalse(unattended.mark(self.root, name, "e-1", time.time() + 60, 5))
                self.assertEqual(unattended.state(self.root, name), "")
                self.assertIsNone(unattended.read(self.root, name))
                self.assertFalse(unattended.clear(self.root, name))

    def test_a_second_mark_only_fills_what_is_empty(self) -> None:
        self.assertTrue(unattended.mark(self.root, SESSION, "e-1", 100.0, 5, now=1.0))
        unattended.refused(self.root, SESSION, {"tool": "t", "what": "w" * 400, "why": "y"}, now=2.0)
        self.assertTrue(unattended.mark(self.root, SESSION, "e-2", 999.0, 9, task="t1", now=3.0))
        record = self.record()
        self.assertEqual((record["event"], record["deadline"], record["limit"], record["task"], record["refusals"], record["started_at"]), ("e-1", 100.0, 5, "t1", 1, 1.0))
        self.assertEqual(len(record["calls"][0]["what"]), 300)

    def test_end_keeps_the_first_reason_and_the_list_of_calls_is_bounded(self) -> None:
        self.mark(limit=1000)
        for number in range(unattended.KEEP_CALLS + 3):
            unattended.refused(self.root, SESSION, {"tool": "t", "what": str(number), "why": "y"})
        self.assertEqual((len(self.record()["calls"]), self.record()["refusals"]), (unattended.KEEP_CALLS, unattended.KEEP_CALLS + 3))
        self.assertTrue(unattended.end(self.root, SESSION, "stopped"))
        self.assertFalse(unattended.end(self.root, SESSION, "restart"))
        self.assertEqual((self.record()["ended"], unattended.state(self.root, SESSION)), ("stopped", "ended"))
        self.assertTrue(unattended.clear(self.root, SESSION))
        self.assertEqual(unattended.state(self.root, SESSION), "")
        self.assertFalse(unattended.end(self.root, SESSION, "stopped"))


class LineListTests(unittest.TestCase):
    def test_the_list(self) -> None:
        def refused(line: str, programs: Any = ("sqlcmd",)) -> bool:
            return bool(harnesscmd.unattended_line(line, "/r/copy", set(programs)))

        for line in ("ls -la", "cat a.txt | head -5", "grep -rn 'a(b){c}#' . 2>/dev/null | wc -l", "find . -name '*.sql' -maxdepth 2", "gci . | where-object { $_.Name -like '*.sql' } | select-object -first 5",
                     "harness task next", "/r/copy/.harness/bin/harness skill list", "python3 /r/copy/.harness/engine/cli.py skill list", "cd sub && grep -rn x . 2>&1; ls", 'sqlcmd -S x -Q "SELECT COUNT(*) FROM t"', "cat a # b".split(" #")[0]):
            self.assertFalse(refused(line), line)
        for line in ("python3 x.py", "python3 cli.py skill list", "python3 sub/.harness/engine/cli.py skill list", "./harness skill list", "sub/.harness/bin/harness skill list", "cd sub && .harness/bin/harness skill list", "python3 .harness/engine/cli.py skill list",
                     "git log", "sed -n 1p a", "awk '{print}' a", "perl -e 1", "file -C -m x", "tree -o x", "sort -o x y", "sort -uox y", "sort --out=x y", "uniq a b", "uniq - b", "find . -delete",
                     "find . -exec rm {} ;", "rg --pre ./run x", "date -s 2020-01-01", "printf -v 'a[1]' x", "test -v x", "echo '$(rm x)'", 'echo "`rm x`"', "echo (rm x)", "ls *(e:x:)", "ls @{a=1}",
                     "ls | % { rm $_ }", "gci | foreach-object Delete", "ls # '\nrm x", "echo \\' ; rm x ; echo \\'", "echo \u2019a\u2019; rm x", "ls \\\nrm x", "ls\rrm x", "ls; rm x", "ls && ./ls", "A=1 ls",
                     "echo x > f", "''; rm x", "echo 'open", "tee f", "xargs rm", "bin\\sqlcmd -Q 'SELECT 1'", "./sqlcmd -Q 'SELECT 1'"):
            self.assertTrue(refused(line), repr(line))
        self.assertTrue(refused('sqlcmd -S x -Q "SELECT 1"', programs=()), "not judged as a read")


class CommandListTests(unittest.TestCase):
    def test_the_list(self) -> None:
        def refused(line: str, held: str = "ev-1") -> bool:
            return bool(harnesscmd.unattended_refusal(line, "ev-1", held))

        for line in ("harness task new ev-1 --kind rca --session-id s", "harness task next", "harness task deliver --summary x", "harness task deliver --task=ev-1", "harness task propose fix-it --kind fix --text t --session-id s",
                     "harness connections find lab", "harness --json skill show a b", "harness skill list", "harness kb show usp_x", "harness kb cicd", "cat a.txt; ls", ".harness/bin/harness skill list", "python3 .harness/engine/cli.py skill list"):
            self.assertFalse(refused(line), line)
        for line in ("harness", "harness wait --approval W-1", "harness wait --run 'x'", "harness job watch --probe x", "harness as lab -- sqlcmd -Q 'SELECT 1'", "harness task open other", "harness task close", "harness task upgrade --kind dev",
                     "harness task handoff run", "harness task fork x --from y", "harness task review start", "harness task approve-plan", "harness task autorun on", "harness approve-action A1", "harness kb map", "harness kb stamp",
                     "harness task new other --kind rca", "harness task new --kind ev-1 other", "harness task deliver --task other", "harness task deliver --task ev-1 --tas other", "harness connections test lab",
                     "python3 .harness/engine/cli.py task open x", "echo close | xargs harness task", "harness task $WHAT"):
            self.assertTrue(refused(line), line)
        self.assertTrue(refused("harness task deliver --summary x", held=""), "no task held: it would take whatever task is open")


if __name__ == "__main__":
    unittest.main()
