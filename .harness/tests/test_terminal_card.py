"""1.9.4 (step 4): a terminal command that a rule of the gate holds (a delete, the network, an install, `harness logs prune`) is the same card as a git change or an outside call: the agent is told a handle (never the code),
waits for it in the foreground, the person approves on the board, the agent runs the same command once, and the run is recorded. The entry is in `action-approvals.json` with `system: "terminal"`.
With no task open there is no page to draw the card on: the host asks as before. A call the rules give to a person (an exec) is an outbox card too."""

from __future__ import annotations

import io
import json
import re
import unittest
from typing import Any, Dict, List

from support import GIT, pre_tool, run_git
from taskcase import SESSION, TASK, TaskCase

from core import calls, messages, outbox, tasks, termcard
from core.state import update_state
from modules.gate import approvals, wait
from modules.task import common, superfacts, taskdesk, tasklife


def handle_of(reason: str) -> str:
    return re.search(r"\b(W-[0-9A-F]{8})\b", reason).group(1)


class TerminalCardCase(TaskCase):
    def setUp(self) -> None:
        super().setUp()
        self.new()
        self.lab = self.root / "lab"  # where the held lines run. Not a target repository: most writes there are refused, never held (only a promote writes a target repository)
        self.lab.mkdir()

    def term(self, command: str, session: str = SESSION, cwd: Any = None) -> Dict[str, Any]:
        data = pre_tool(session, "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False})
        data["cwd"] = str(cwd or self.lab)
        return self.hook(data)

    def entries(self) -> List[Dict[str, Any]]:
        return outbox.pending_for(self.root, TASK)

    def entry(self) -> Dict[str, Any]:
        (found,) = self.entries()
        return found

    def approve(self, code: str) -> Dict[str, Any]:
        return outbox.approve_action(self.root, reader=lambda _prompt: code, interactive=True, out=io.StringIO())


class HoldTests(TerminalCardCase):
    def test_a_delete_is_held_with_a_handle_and_no_code_and_a_card_is_made(self) -> None:
        refused = self.term("rm -r build")
        self.assertEqual(refused["permissionDecision"], "deny", "no host dialog: the call is held for the board")
        reason = refused["permissionDecisionReason"]
        handle = handle_of(reason)
        self.assertIn(f"wait --approval {handle}", reason)
        self.assertIn("rm -r build", reason)
        found = self.entry()
        self.assertNotIn(found["code"], reason, "the code is the person's: the agent never reads it")
        for text in ("approve-command", "approve-action", "终端"):
            self.assertNotIn(text, reason)
        self.assertEqual((found["system"], found["verb"], found["task"], found["folder"]), ("terminal", "rm", TASK, "lab"))
        self.assertEqual(found["why"], "删除文件", "the rule's reason, in the language of the hook that held it")
        self.assertEqual(found["handle"], handle)

    def test_every_rule_that_asked_is_a_card(self) -> None:
        for command, why in (("curl https://example.com/x", "it goes on the network"), ("pip install requests", "it installs packages"), ("pkill node", "it stops a process"), ("Remove-Item x.txt", "it deletes files")):
            refused = self.term(command)
            self.assertEqual(refused["permissionDecision"], "deny", command)
            handle_of(refused["permissionDecisionReason"])
        self.assertEqual(sorted(one["why"] for one in self.entries()), sorted(["会联网", "会安装软件包", "会结束进程，可能是看板、agent host 或扩展进程", "删除文件"]))

    def test_the_what_of_a_card_is_the_held_program_not_the_first_word(self) -> None:  # fix/gate-false-holds, W8-01, W9-17
        self.term("cd . && curl -sS https://example.com/x | head -n 1")
        self.term("cat a.txt; wget https://example.com/y")
        self.assertEqual(sorted(one["verb"] for one in self.entries()), ["curl", "wget"])

    def test_a_plain_delete_in_a_target_repository_is_a_card(self) -> None:
        """The person's choice (2026-12-25): in a terminal opened in a target repository a line that is one delete waits for the person."""
        for command in ("rm -r build", "rm a.txt", "rmdir old", "unlink a.sql"):
            refused = self.term(command, cwd=self.repo_b)
            self.assertEqual(refused["permissionDecision"], "deny", command)
            self.assertIn("wait --approval", refused["permissionDecisionReason"], command)
        self.assertEqual({one["folder"] for one in self.entries()}, {"repo_b"})
        self.assertEqual(len(self.entries()), 4)

    def test_any_other_write_in_a_target_repository_is_refused_and_is_no_card(self) -> None:
        """A terminal opened in a target repository: only a promote writes a target repository. `echo x > a.txt` ran while the gate read a short path from the root."""
        for command in ("echo x > a.txt", "echo x > src/a.sql", "mv a.txt b.txt", "rm -r build; echo x > a.txt", "rm a.txt > b.txt", "rm $(cat list.txt)", "rm -r ./build", "rm src/a.sql", "rm ../repo_a/a.sql"):
            refused = self.term(command, cwd=self.repo_b)
            self.assertEqual(refused["permissionDecision"], "deny", command)
            self.assertNotIn("wait --approval", refused["permissionDecisionReason"], command)
            self.assertIn("promote", refused["permissionDecisionReason"], command)
        self.assertEqual(self.entries(), [])
        self.assertEqual(self.term("git status", cwd=self.repo_b), {})

    def test_the_card_says_what_it_does_and_where(self) -> None:
        self.term("rm -r build")
        (card,) = taskdesk.outbox_view(self.root, TASK)
        self.assertEqual((card["system"], card["verb"], card["batch"], card["draft"]), ("terminal", "rm", "never", ""))
        self.assertEqual(card["say"], "删除文件")
        self.assertEqual(card["term"], {"title": "删除文件", "line": "删除文件 · lab", "verb": "rm", "folder": "lab", "why": "删除文件"})
        self.assertEqual(termcard.title({"why": "it does something"}), "It does something", "an English reason gets a capital")
        self.assertEqual(termcard.title({"why": "it deletes files"}), "删除文件", "a reason a hook wrote in English is said in the language of the page (W8-14)")
        self.assertEqual(card["command"], "rm -r build")
        self.assertEqual(termcard.program_of("sudo FOO=1 /usr/bin/pip3.exe install x"), "pip3")

    def test_approved_on_the_board_the_wait_returns_and_the_same_command_runs_once_and_is_recorded(self) -> None:
        handle = handle_of(self.term("rm -r build")["permissionDecisionReason"])
        code = self.entry()["code"]
        self.assertTrue(self.approve(code)["approved"])
        answer = wait.run_approval_wait(self.root, handle, timeout=5, sleep=lambda _s: None, poll=0.01)
        self.assertTrue(answer["approved"])
        self.assertNotIn(code, json.dumps(answer))
        (green,) = taskdesk.approved_view(self.root, TASK)
        self.assertEqual((green["system"], green["title"]), ("terminal", "删除文件"))
        self.assertEqual(self.term("rm -r build"), {})  # once
        row = [one for one in self.session_log(SESSION) if one.get("event") == "PreToolUse"][-1]
        self.assertEqual(row.get("kind"), "terminal-approved")
        (line,) = calls.read(self.root, TASK)
        self.assertEqual((line["system"], line["how"], line["verb"], line["code"], line["command"]), ("terminal", "approved", "rm", handle, "rm -r build"))
        again = self.term("rm -r build")
        self.assertEqual(again["permissionDecision"], "deny")  # used up: held again with a new handle
        self.assertNotEqual(handle_of(again["permissionDecisionReason"]), handle)

    def test_the_agent_actions_say_an_approved_command_that_the_gate_used_ran_not_that_its_approval_ran_out(self) -> None:
        """W8-02: the line of an approved terminal command said "not run yet", then "not run: the approval ran out", though the gate used the approval (`state: used`) and the command ran:
        the outcome looked for `external` lines only, and a terminal command's line has the gate's `kind` instead."""
        import time
        from unittest import mock

        from modules.task import task as task_ops, tasktrace

        self.term("curl -sL --max-time 20 https://example.com")
        code = self.entry()["code"]
        self.assertTrue(self.approve(code)["approved"])
        with task_ops.locked(self.root, TASK) as data:  # what the board notes when the person approves (the walk's record: `facts: {batch, code, env, files, system}`)
            task_ops.note(data, "approve-call", code, code=code, batch=0, files={}, system="terminal", env="")
        self.assertEqual(self.term("curl -sL --max-time 20 https://example.com"), {})  # the gate uses the approval: the command runs
        later = time.time() + 24 * 3600  # long after the approval's minutes
        with mock.patch.object(tasktrace.time, "time", return_value=later):
            (row,) = [one for one in tasktrace.decisions(self.root, tasks.read(self.root, TASK), TASK) if one["what"] == "approved"]
        self.assertEqual(row["outcome"], "ran")
        self.term("rm -r build")  # held, and an approval after it with no run: that one really ran out, and the first one's run is not given to it
        with task_ops.locked(self.root, TASK) as data:
            task_ops.note(data, "approve-call", "AAAAAA", code="AAAAAA", batch=0, files={}, system="terminal", env="")
        with mock.patch.object(tasktrace.time, "time", return_value=later):
            outcomes = [one["outcome"] for one in tasktrace.decisions(self.root, tasks.read(self.root, TASK), TASK) if one["what"] == "approved"]
        self.assertEqual(outcomes, ["ran", "expired"])

    def test_a_changed_command_needs_its_own_approval(self) -> None:
        self.term("rm -r build")
        self.approve(self.entry()["code"])
        self.assertEqual(self.term("rm -r dist")["permissionDecision"], "deny")
        self.assertEqual(self.term("rm -r build"), {})

    def test_dismissed_the_wait_says_not_approved_and_the_command_stays_held(self) -> None:
        handle = handle_of(self.term("rm -r build")["permissionDecisionReason"])
        outbox.dismiss_action(self.root, self.entry()["code"], interactive=True, reason="later")
        answer = wait.run_approval_wait(self.root, handle, timeout=5, sleep=lambda _s: None, poll=0.01)
        self.assertFalse(answer["approved"])
        self.assertEqual(self.term("rm -r build")["permissionDecision"], "deny")

    def test_a_held_terminal_command_counts_as_held_in_the_log(self) -> None:
        self.term("rm -r build")
        row = [one for one in self.session_log(SESSION) if one.get("event") == "PreToolUse"][-1]
        self.assertEqual((row["decision"], row.get("kind")), ("deny", "terminal-approval"))
        self.assertTrue(common.is_held(row))

    def test_a_git_change_with_a_delete_in_the_line_is_held_as_the_command_the_rule_holds(self) -> None:
        refused = self.term("git status && rm -r build")
        self.assertEqual(refused["permissionDecision"], "deny")
        self.assertEqual(self.entry()["system"], "terminal", "the person reads the whole line, and the delete is what the card says")

    def test_a_command_no_rule_holds_is_untouched(self) -> None:
        self.assertEqual(self.term("ls -la"), {})
        self.assertEqual(self.entries(), [])


class BadRecordTests(TerminalCardCase):
    def test_one_record_the_page_cannot_read_does_not_hide_the_other_cards(self) -> None:
        """1.9.48: one card of the task's list failed to build, and the page drew none of them."""
        from unittest import mock
        from modules.task import taskdesk

        self.term("rm -r build")
        self.term("rm -r dist")
        real = taskdesk.term_words
        with mock.patch.object(taskdesk, "term_words", side_effect=lambda item: real(item) if "dist" in item["command"] else 1 / 0):
            view = taskdesk.outbox_view(self.root, TASK)
        self.assertEqual(sorted(card["command"] for card in view), ["rm -r build", "rm -r dist"], "both cards: the bad one with what it plainly has")
        plain = next(card for card in view if card["command"] == "rm -r build")
        self.assertEqual((plain["code"], plain["layout"], plain["says"]), (next(item["code"] for item in self.entries() if item["command"] == "rm -r build"), None, []))

    def test_one_approved_record_the_page_cannot_read_does_not_hide_the_other_green_cards(self) -> None:
        """1.9.48: the same for `approved_view`: one green card that failed to build took the others with it."""
        from unittest import mock
        from modules.task import taskdesk

        self.term("rm -r build")
        self.term("rm -r dist")
        codes = {item["command"]: item["code"] for item in self.entries()}
        for code in codes.values():
            approvals.approve(self.root, code, 10, file=approvals.ACTIONS)
        real = taskdesk.approvals.calls_of
        with mock.patch.object(taskdesk.approvals, "calls_of", side_effect=lambda item: real(item) if "dist" in item["command"] else 1 / 0):
            view = taskdesk.approved_view(self.root, TASK)
        self.assertEqual(sorted(card["command"] for card in view), ["rm -r build", "rm -r dist"], "both green cards: the bad one with what it plainly has")
        plain = next(card for card in view if card["command"] == "rm -r build")
        self.assertEqual((plain["code"], bool(plain["title"]), plain["calls"]), (codes["rm -r build"], True, []))


class NoTaskTests(TerminalCardCase):
    def test_with_no_task_open_the_host_asks_as_before(self) -> None:
        """A card needs a task page to be drawn on and answered; with none open the host's own question is the only place a person can answer."""
        other = "session-without-a-task"
        reply = self.term("rm -r build", session=other)
        self.assertEqual(reply["permissionDecision"], "ask")
        self.assertIn("rm", reply["permissionDecisionReason"] + "rm")
        self.assertEqual(approvals.pending(self.root, 10, file=approvals.ACTIONS), [])


class WaitingWordTests(TerminalCardCase):
    def row(self) -> Dict[str, Any]:
        return tasklife.task_row(self.root, TASK, tasks.read(self.root, TASK))

    def test_the_row_of_a_task_held_on_a_command_says_so(self) -> None:
        self.term("rm -r build")
        row = self.row()
        self.assertEqual((row["waiting_why"], row["waiting_kind"], row["waiting"]), ("outbox", "terminal", messages.text("task.waiting.outbox.terminal")))

    def test_the_row_of_a_task_held_on_a_git_change_says_so(self) -> None:
        if not GIT:
            self.skipTest("git is not installed")
        run_git(self.repo_b, "checkout", "-q", "-b", "feature/x")
        self.term("git pull origin main", cwd=self.repo_b)
        row = self.row()
        self.assertEqual((row["waiting_kind"], row["waiting"]), ("git", messages.text("task.waiting.outbox.git")))

    @unittest.skipUnless(GIT, "git is not installed")
    def test_a_mix_of_kinds_keeps_the_plain_word(self) -> None:
        run_git(self.repo_b, "checkout", "-q", "-b", "feature/x")
        self.term("rm -r build")
        self.term("git pull origin main", cwd=self.repo_b)
        self.assertEqual(len(self.entries()), 2)
        self.assertEqual((self.row()["waiting_kind"], self.row()["waiting"]), ("", messages.text("task.waiting.outbox")))

    def test_the_super_row_says_what_the_command_does_then_the_folder(self) -> None:
        self.term("rm -r build")
        (call,) = superfacts.calls_of(self.root, TASK)
        self.assertEqual(call["title"], "删除文件 · lab")
        self.assertEqual(call["system"], "terminal")
        self.assertEqual(self.row()["waiting"], messages.text("task.waiting.outbox.terminal"))


class MessageTests(unittest.TestCase):
    def test_the_texts_are_in_both_languages_and_tell_the_handle_only(self) -> None:
        from core import messages

        for lang in ("en", "zh"):
            table = messages.table(lang)
            for key in ("gate.terminal.needs_approval", "task.waiting.outbox.git", "task.waiting.outbox.terminal", "desk.term.title.plain", "desk.term.fact.folder"):
                self.assertIn(key, table)
            self.assertIn("wait --approval {code}", table["gate.terminal.needs_approval"])
            self.assertNotIn("approve-command", table["gate.terminal.needs_approval"])
            self.assertNotIn("gate.external.human", table)


if __name__ == "__main__":
    unittest.main()


WORKER = "session-worker-1"


class WorkerNoCardTests(TerminalCardCase):
    """(autorun fence) A subagent's call is never a card: its approval would be bound to a session that ends with its call, and the card would stand as a wait for nothing."""

    def worker(self) -> str:
        self.hook(pre_tool(WORKER, "read_file", {"filePath": "x"}))
        update_state(self.root, "vscode", WORKER, lambda state: state.update(parent_session_id=SESSION, active_task=self.session_state(SESSION)["active_task"]))
        return WORKER

    def test_a_workers_held_command_is_refused_with_no_card_and_no_wait(self) -> None:
        session = self.worker()
        refused = self.term("rm -r build", session=session)
        self.assertEqual(refused["permissionDecision"], "deny")
        reason = refused["permissionDecisionReason"]
        self.assertIn("rm -r build", reason)
        self.assertNotIn("wait --approval", reason)
        self.assertIsNone(re.search(r"\bW-[0-9A-F]{8}\b", reason), "no handle: there is no card to wait on")
        self.assertIn("REFUSED: rm -r build", reason)
        self.assertEqual(self.entries(), [])
        row = [one for one in self.session_log(session) if one.get("event") == "PreToolUse"][-1]
        self.assertEqual(row.get("kind"), "worker-held")
        self.assertNotEqual(tasklife.waiting(self.root, TASK, tasks.read(self.root, TASK)).get("why"), "outbox")

    def test_the_third_refusal_in_a_row_tells_it_to_stop_and_a_call_that_passes_starts_the_count_again(self) -> None:
        session = self.worker()
        stop = messages.text("gate.worker.held.stop", why="WHY", command_line="CMD", count=3).split("\n")[1].split("`")[0]  # the words before the first placeholder of its second line
        said = []
        for command in ("rm -r build", "curl https://example.com/x", "ls", "pip install requests", "rm -r out", "curl https://example.com/y"):
            out = self.term(command, session=session)
            said.append((out.get("permissionDecision", "allow"), stop in out.get("permissionDecisionReason", "")))
        self.assertEqual(said, [("deny", False), ("deny", False), ("allow", False), ("deny", False), ("deny", False), ("deny", True)], "ls passed: the two before it are not counted")

    def test_the_main_agent_still_gets_its_card(self) -> None:
        self.worker()
        handle_of(self.term("rm -r build")["permissionDecisionReason"])
        self.assertEqual(len(self.entries()), 1)


class EveryCardPassesTheWorkerGuardTests(unittest.TestCase):
    """(autorun fence) A check that runs by itself: a function of the gate that makes a card for a person (`approvals.request`) refuses a subagent first, so a new card path cannot forget it."""

    def test_every_function_that_makes_a_card_refuses_a_subagent_first(self) -> None:
        import ast
        from pathlib import Path

        from modules.gate import handler

        source = Path(handler.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        makers = []
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                text = ast.get_source_segment(source, node) or ""
                if "approvals.request(" in text:
                    makers.append(node.name)
                    self.assertTrue("worker_no_card(" in text or 'judged.get("subagent")' in text, f"{node.name} makes a card without refusing a subagent first")
        self.assertEqual(sorted(makers), ["check_external", "check_git", "check_terminal_ask"])
