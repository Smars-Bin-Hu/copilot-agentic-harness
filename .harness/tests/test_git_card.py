"""1.9.4 (step 3): a git change that needs approval is the same card as an outside call: the agent is told a handle (never the code), waits for it in the foreground, the person approves on the board, the agent
runs the same command once, and the run is recorded. The entry is in `action-approvals.json` with `system: "git"`."""

from __future__ import annotations

import io
import json
import re
import unittest
from pathlib import Path
from typing import Any, Dict, List

from support import GIT, pre_tool, run_git
from taskcase import SESSION, TASK, TaskCase

from core.state import update_state

from core import calls, gitcard, messages, outbox
from modules.gate import approvals, commands, wait
from modules.task import common, superfacts, taskdesk


def handle_of(reason: str) -> str:
    return re.search(r"\b(W-[0-9A-F]{8})\b", reason).group(1)


@unittest.skipUnless(GIT, "git is not installed")
class GitCardCase(TaskCase):
    def setUp(self) -> None:
        super().setUp()
        self.new()
        self.remote = self.root / "remote.git"
        run_git(self.root, "clone", "-q", "--bare", str(self.repo_b), str(self.remote))
        run_git(self.repo_b, "remote", "add", "origin", str(self.remote))
        run_git(self.repo_b, "fetch", "-q", "origin")
        run_git(self.repo_b, "checkout", "-q", "-b", "feature/late-files")

    def term(self, command: str, session: str = SESSION, cwd: Any = None) -> Dict[str, Any]:
        data = pre_tool(session, "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False})
        data["cwd"] = str(cwd or self.repo_b)
        return self.hook(data)

    def entries(self) -> List[Dict[str, Any]]:
        return outbox.pending_for(self.root, TASK)

    def entry(self) -> Dict[str, Any]:
        (found,) = self.entries()
        return found

    def approve(self, code: str) -> Dict[str, Any]:
        return outbox.approve_action(self.root, reader=lambda _prompt: code, interactive=True, out=io.StringIO())

    def commit(self, name: str, text: str = "x\n") -> None:
        (self.repo_b / name).write_text(text, encoding="utf-8")
        run_git(self.repo_b, "add", "-A")
        run_git(self.repo_b, "commit", "-q", "-m", f"Add {name}")


class PullTests(GitCardCase):
    def test_a_pull_is_held_with_a_handle_and_no_code_and_a_card_is_made(self) -> None:
        refused = self.term("git pull origin main")
        self.assertEqual(refused["permissionDecision"], "deny")
        reason = refused["permissionDecisionReason"]
        handle = handle_of(reason)
        self.assertIn(f"wait --approval {handle}", reason)
        self.assertIn("git pull origin main", reason)
        found = self.entry()
        self.assertEqual(found["code"] not in reason, True, "the code is the person's: the agent never reads it")
        for text in ("approve-command", "终端"):
            self.assertNotIn(text, reason)
        self.assertEqual((found["system"], found["verb"], found["repo"], found["branch"], found["remote"], found["task"]), ("git", "pull", "repo_b", "feature/late-files", "origin", TASK))
        self.assertEqual(found["handle"], handle)
        self.assertEqual(len(approvals.pending(self.root, 10)), 0, "nothing goes to the old git-approvals.json any more")

    def test_the_card_says_what_it_does_and_where(self) -> None:
        run_git(self.repo_b, "checkout", "-q", "main")
        self.commit("a.txt")
        run_git(self.repo_b, "push", "-q", "origin", "main")
        run_git(self.repo_b, "reset", "-q", "--hard", "HEAD~1")
        run_git(self.repo_b, "fetch", "-q", "origin")  # origin/main is one commit ahead
        self.term("git pull origin main")
        (card,) = taskdesk.outbox_view(self.root, TASK)
        self.assertEqual((card["system"], card["verb"]), ("git", "pull"))
        self.assertEqual(card["git"]["repo"], "repo_b")
        self.assertEqual(card["git"]["branch"], "main")
        self.assertEqual(card["say"], gitcard.title(self.entry()))
        self.assertEqual(card["say"], messages.text("desk.git.title.pull.one", branch="main"))
        self.assertEqual(card["batch"], "never", "a git change is never in a batch")
        self.assertEqual(card["draft"], "", "no draft file for a git change")
        self.assertTrue(card["git"]["why"])

    def test_approved_on_the_board_the_wait_returns_and_the_same_command_runs_once_and_is_recorded(self) -> None:
        handle = handle_of(self.term("git pull origin main")["permissionDecisionReason"])
        code = self.entry()["code"]
        self.assertTrue(self.approve(code)["approved"])
        answer = wait.run_approval_wait(self.root, handle, timeout=5, sleep=lambda _s: None, poll=0.01)
        self.assertTrue(answer["approved"])
        self.assertEqual(answer["code"], handle)
        self.assertNotIn(code, json.dumps(answer))
        (green,) = taskdesk.approved_view(self.root, TASK)
        self.assertEqual(green["system"], "git")
        self.assertEqual(green["title"], messages.text("desk.git.title.pull.plain", branch="feature/late-files"))
        self.assertEqual(self.term("git pull origin main"), {})  # once
        row = [one for one in self.session_log(SESSION) if one.get("event") == "PreToolUse"][-1]
        self.assertEqual(row.get("kind"), "git-approved")
        (line,) = calls.read(self.root, TASK)
        self.assertEqual((line["system"], line["how"], line["verb"], line["code"], line["command"]), ("git", "approved", "pull", handle, "git pull origin main"))
        self.assertEqual(taskdesk.ran_view(self.root, TASK)[0]["code"], code, "the green card says it ran")
        again = self.term("git pull origin main")
        self.assertEqual(again["permissionDecision"], "deny")  # used up: held again with a new handle
        self.assertNotEqual(handle_of(again["permissionDecisionReason"]), handle)

    def test_a_changed_command_needs_its_own_approval(self) -> None:
        self.term("git pull origin main")
        self.approve(self.entry()["code"])
        self.assertEqual(self.term("git pull origin develop")["permissionDecision"], "deny")
        self.assertEqual(self.term("git pull origin main"), {})

    def test_dismissed_the_wait_says_not_approved_and_the_command_stays_held(self) -> None:
        handle = handle_of(self.term("git pull origin main")["permissionDecisionReason"])
        outbox.dismiss_action(self.root, self.entry()["code"], interactive=True, reason="later")
        answer = wait.run_approval_wait(self.root, handle, timeout=5, sleep=lambda _s: None, poll=0.01)
        self.assertFalse(answer["approved"])
        self.assertTrue(answer["dismissed"])
        self.assertEqual(self.term("git pull origin main")["permissionDecision"], "deny")

    def test_a_git_hold_counts_as_held_in_the_log(self) -> None:
        self.term("git pull origin main")
        row = [one for one in self.session_log(SESSION) if one.get("event") == "PreToolUse"][-1]
        self.assertTrue(common.is_held(row))
        self.assertFalse(common.is_held({"decision": "deny", "kind": "git-never"}))

    def test_the_person_only_command_finds_the_git_card_and_nothing_else(self) -> None:
        self.term("git pull origin main")
        code = self.entry()["code"]
        done = commands.approve(self.root, reader=lambda _prompt: code, interactive=True, out=io.StringIO())
        self.assertTrue(done["approved"])
        self.assertEqual(self.term("git pull origin main"), {})
        with self.assertRaises(commands.CommandError):
            commands.approve(self.root, reader=lambda _prompt: "ZZZZZZ", interactive=True, out=io.StringIO())

    def test_the_super_row_says_what_the_call_does_and_where(self) -> None:
        self.term("git pull origin main")
        (row,) = superfacts.calls_of(self.root, TASK)
        self.assertEqual(row["system"], "git")
        self.assertEqual(row["title"], gitcard.line(self.entry()))
        self.assertIn("repo_b", row["title"])
        self.assertNotIn("git pull", row["title"])

    def test_nothing_is_stored_for_a_call_the_unreadable_target_policy_refuses(self) -> None:
        (self.root / ".harness" / "policies" / "target.override.json").write_text("{ not json", encoding="utf-8")
        out = self.term("git pull origin main")
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertNotIn("wait --approval", out["permissionDecisionReason"])
        self.assertEqual(approvals.pending(self.root, 10, file=approvals.ACTIONS), [])

    def test_a_chat_with_no_task_still_holds_and_the_call_is_listed_as_held_elsewhere(self) -> None:
        out = self.term("git pull origin main", session="stray")
        handle = handle_of(out["permissionDecisionReason"])
        (gone,) = outbox.held_elsewhere(self.root, lambda _task: True)
        self.assertEqual((gone["system"], gone["verb"]), ("git", "pull"))
        self.assertTrue(handle)

    def test_fetch_passes_and_is_not_a_card(self) -> None:
        self.assertEqual(self.term("git fetch origin"), {})
        self.assertEqual(self.entries(), [])


class PushTests(GitCardCase):
    def test_a_push_lists_the_commits_it_sends_and_what_stays(self) -> None:
        self.commit("one.txt")
        self.commit("two.txt")
        self.term("git push -u origin feature/late-files")
        found = self.entry()
        self.assertEqual((found["verb"], found["remote"], found["branch"], found["base"], found["total"]), ("push", "origin", "feature/late-files", "main", 2))
        self.assertEqual([one["subject"] for one in found["commits"]], ["Add two.txt", "Add one.txt"])
        self.assertTrue(all(re.fullmatch(r"[0-9a-f]{7,}", one["sha"]) for one in found["commits"]))
        self.assertIn("main", found["protected"])
        (card,) = taskdesk.outbox_view(self.root, TASK)
        self.assertEqual(card["git"]["push"], True)
        self.assertEqual(card["git"]["protected"], True)
        self.assertEqual(card["say"], messages.text("desk.git.title.push", n=2, where="origin/feature/late-files"))
        self.assertEqual(card["git"]["more"], 0)

    def test_more_than_five_commits_fold_and_the_total_is_kept(self) -> None:
        for number in range(7):
            self.commit(f"f{number}.txt")
        self.term("git push origin feature/late-files")
        (card,) = taskdesk.outbox_view(self.root, TASK)
        self.assertEqual(len(card["git"]["commits"]), 5)
        self.assertEqual((card["git"]["total"], card["git"]["more"], len(card["git"]["folded"])), (7, 2, 2))

    def test_a_branch_the_remote_has_lists_only_what_is_new(self) -> None:
        self.commit("one.txt")
        run_git(self.repo_b, "push", "-q", "origin", "feature/late-files")
        self.commit("two.txt")
        self.term("git push origin feature/late-files")
        self.assertEqual([one["subject"] for one in self.entry()["commits"]], ["Add two.txt"])

    def test_the_approved_push_runs_once(self) -> None:
        self.commit("one.txt")
        handle = handle_of(self.term("git push origin feature/late-files")["permissionDecisionReason"])
        self.approve(self.entry()["code"])
        self.assertTrue(wait.run_approval_wait(self.root, handle, timeout=5, sleep=lambda _s: None, poll=0.01)["approved"])
        self.assertEqual(self.term("git push origin feature/late-files"), {})
        self.assertEqual(self.term("git push origin feature/late-files")["permissionDecision"], "deny")

    def test_a_long_subject_is_cut_and_a_hostile_one_stays_text(self) -> None:
        self.commit("one.txt")
        run_git(self.repo_b, "commit", "-q", "--allow-empty", "-m", "<img src=x onerror=1> " + "long " * 80)
        self.term("git push origin feature/late-files")
        (card,) = taskdesk.outbox_view(self.root, TASK)
        self.assertLessEqual(max(len(one["subject"]) for one in card["git"]["commits"]), gitcard.SUBJECT_CHARS)

    def test_a_push_the_gate_refuses_makes_no_card(self) -> None:
        for command in ("git push origin main", "git push --force origin feature/late-files", "git push"):
            self.assertEqual(self.term(command)["permissionDecision"], "deny", command)
        self.assertEqual(approvals.pending(self.root, 10, file=approvals.ACTIONS), [])


class MessageTests(unittest.TestCase):
    def test_the_hold_message_never_names_the_terminal_or_the_code(self) -> None:
        for language in ("en", "zh"):
            text = messages.table(language)["gate.git.needs_approval"]
            self.assertNotIn("approve-command", text)
            self.assertIn("wait --approval {code}", text)
            self.assertIn("{minutes}", text)
            self.assertNotIn("terminal" if language == "en" else "终端", text)

    def test_every_title_key_exists_in_both_languages(self) -> None:
        keys = [key for key in messages.table("en") if key.startswith("desk.git.")]
        self.assertGreaterEqual(len(keys), 20)
        for key in keys:
            self.assertIn(key, messages.table("zh"))

    def test_titles(self) -> None:
        self.assertEqual(gitcard.title({"verb": "pull", "branch": "feature/x", "behind": 2}), messages.text("desk.git.title.pull", n=2, branch="feature/x"))
        self.assertEqual(gitcard.title({"verb": "pull", "branch": "feature/x"}), messages.text("desk.git.title.pull.plain", branch="feature/x"))
        self.assertEqual(gitcard.title({"verb": "push", "remote": "origin", "branch": "b", "total": 1}), messages.text("desk.git.title.push.one", where="origin/b"))
        self.assertEqual(gitcard.title({"verb": "merge", "from": "origin/main", "branch": "b"}), messages.text("desk.git.title.merge", **{"from": "origin/main"}, branch="b"))
        self.assertEqual(gitcard.title({"verb": "commit"}), messages.text("desk.git.title.other.nobranch", verb="commit"))
        self.assertEqual(gitcard.line({"verb": "pull", "branch": "feature/x", "behind": 2, "repo": "orders"}), gitcard.title({"verb": "pull", "branch": "feature/x", "behind": 2}) + " · orders")


if __name__ == "__main__":
    unittest.main()


class WorkerNoCardTests(GitCardCase):
    def test_a_workers_git_change_is_refused_with_no_card(self) -> None:  # (autorun fence) a subagent's approval could never be used: no card, the worker is told to go another way
        worker = "session-worker-1"
        self.hook(pre_tool(worker, "read_file", {"filePath": "x"}))
        update_state(self.root, "vscode", worker, lambda state: state.update(parent_session_id=SESSION, active_task=self.session_state(SESSION)["active_task"]))
        refused = self.term("git pull origin main", session=worker)
        self.assertEqual(refused["permissionDecision"], "deny")
        self.assertIn("REFUSED: git pull origin main", refused["permissionDecisionReason"])
        self.assertNotIn("wait --approval", refused["permissionDecisionReason"])
        self.assertEqual(self.entries(), [])
