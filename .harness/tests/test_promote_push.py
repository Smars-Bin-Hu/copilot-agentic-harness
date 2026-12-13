"""1.9.4: a promote commits the work on its feature branch and pushes it; the task stays open for the person's Accept.

Real temporary repositories with a bare repository as the remote. A protected branch name is refused at the dry run (nothing written), a repository with no remote is
only committed, a line that looks like a secret holds the push, a push the remote refuses leaves the commit and says why, a knowledge base with a remote goes the
same way (one without a remote is committed onto its base branch, as before), and nothing closes a promoted task but the person's Accept.
"""

from __future__ import annotations

import json
import subprocess
import unittest
from pathlib import Path
from typing import Any, Dict, List

import support  # noqa: F401  (puts the engine on sys.path)
from core import messages, tasks
from modules.task.common import CommandError
from modules.task import accept, promote_target, task as task_ops, tasklife
from support import GIT, make_repo, run_git
from test_promote import BRANCH, PromoteCase, porcelain

MESSAGE = "Add a column to a.sql\n\nWhy: the report needs it.\n"


def add_remote(repo: Path, bare: Path, name: str = "origin") -> Path:
    bare.mkdir(parents=True)
    run_git(bare, "init", "-q", "--bare")
    run_git(repo, "remote", "add", name, str(bare))
    run_git(repo, "push", "-q", "-u", name, "main")
    return bare


@unittest.skipUnless(GIT, "git is not installed")
class PushCase(PromoteCase):
    def setUp(self) -> None:
        super().setUp()
        self.bare = add_remote(self.repo_b, self.root / "remotes" / "repo_b.git")

    def remote_branches(self) -> List[str]:
        return run_git(self.bare, "branch", "--format=%(refname:short)").split()

    def go(self, outputs: Dict[str, str], message: str = MESSAGE) -> str:
        task = self.flow(outputs)
        (self.root / task / "COMMIT-MESSAGE.md").write_text(message, encoding="utf-8")
        return task

    def promote(self, outputs: Dict[str, str], message: str = MESSAGE) -> Dict[str, Any]:
        task = self.go(outputs, message)
        self.promote_for_real(task)
        self.last = task
        return self.data(task)["promote"]


class PushTests(PushCase):
    def test_the_work_is_committed_with_the_message_and_pushed(self) -> None:
        record = self.promote({"repo_b/src/a.sql": "select 1, 2;\n"})
        self.assertEqual(record["state"], "done")
        self.assertTrue(record["pushed"])
        self.assertEqual((record["branch"], record["remote"]), (BRANCH, "origin"))
        self.assertTrue(record["pushed_at"])
        self.assertNotIn("push_error", record)
        head = run_git(self.repo_b, "rev-parse", BRANCH)
        self.assertEqual(record["commit"], head)
        self.assertEqual(record["repos"]["repo_b"]["commit"], head)
        self.assertTrue(record["repos"]["repo_b"]["pushed"])
        self.assertEqual(run_git(self.bare, "rev-parse", BRANCH), head)  # the remote has the commit
        said = run_git(self.bare, "log", "-1", "--format=%B", BRANCH)
        self.assertTrue(said.startswith("Add a column to a.sql"))
        self.assertIn("Why: the report needs it.", said)
        self.assertIn("Co-authored-by:", said)
        self.assertEqual(self.remote_branches().count("main"), 1)
        self.assertEqual(run_git(self.bare, "rev-parse", "main"), run_git(self.repo_b, "rev-parse", "main"))  # main stays as it is
        self.assertEqual(porcelain(self.repo_b), [])  # nothing left uncommitted
        self.assertEqual(run_git(self.repo_b, "rev-parse", "--abbrev-ref", f"{BRANCH}@{{upstream}}"), f"origin/{BRANCH}")

    def test_only_that_branch_is_pushed(self) -> None:
        run_git(self.repo_b, "branch", "other")
        self.promote({"repo_b/src/a.sql": "select 1, 2;\n"})
        self.assertEqual(sorted(self.remote_branches()), sorted(["main", BRANCH]))

    def test_the_agent_is_told_the_branch_is_on_the_remote_and_how_a_pull_request_is_opened(self) -> None:
        task = self.go({"repo_b/src/a.sql": "select 1, 2;\n"})
        self.promote_for_real(task)
        text = self.run_cli("task", "status", "--task", task)["next"]
        self.assertIsInstance(text, str)
        data = self.data(task)
        self.assertEqual(data["status"], "open")
        done = task_ops.promoted_text({"repos": [{"name": "repo_b", "base_ref": "main", "commit": "abc"}], "branch": BRANCH}, data["promote"])
        self.assertIn(messages.text("promote.done.nopr"), done)  # the core names no pack; a pull request is the person's tick on the approval window (test_pack_abilities)
        self.assertNotIn("ado", done)
        self.assertNotIn("terminal", done.lower())

    def test_the_dry_run_lists_the_three_things_and_the_window_says_them(self) -> None:
        task = self.go({"repo_b/src/a.sql": "select 1, 2;\n"})
        result = self.dry_run(task)
        repo = result["repos"][0]
        self.assertEqual(repo["remote"], "origin")
        self.assertEqual(repo["secret"], [])
        self.assertTrue(repo["message"].startswith("Add a column to a.sql"))
        import io

        out = io.StringIO()
        self.approve_promote(task=task, out=out)
        shown = out.getvalue()
        self.assertIn(messages.text("promote.screen.step.write", count=1, branch=BRANCH, base_ref="main"), shown)
        self.assertIn(messages.text("promote.screen.step.commit", subject="Add a column to a.sql"), shown)
        self.assertIn(messages.text("promote.screen.step.push", remote="origin"), shown)
        self.assertIn(messages.text("promote.screen.nothing_merged", base_refs="main"), shown)
        # the board draws the steps and the note above the plan text: the window gets them apart (prototype H)
        self.assertEqual([line.strip()[:2] for line in out.steps], ["1.", "2.", "3."])
        self.assertEqual(out.note, messages.text("promote.screen.nothing_merged", base_refs="main"))

    def test_a_missing_or_empty_message_stops_the_dry_run_before_anything_is_written(self) -> None:
        task = self.flow({"repo_b/src/a.sql": "select 1, 2;\n"})
        (self.root / task / "COMMIT-MESSAGE.md").unlink()
        failed = self.run_cli("task", "promote", "--task", task, "--dry-run", ok=False)
        self.assertIn("COMMIT-MESSAGE.md", str(failed))
        (self.root / task / "COMMIT-MESSAGE.md").write_text("  \n", encoding="utf-8")
        self.run_cli("task", "promote", "--task", task, "--dry-run", ok=False)
        self.assert_untouched(self.repo_b)
        self.assertEqual(self.remote_branches(), ["main"])

    def test_a_message_with_sections_gives_each_repository_its_own(self) -> None:
        run_git(self.repo_a, "config", "user.name", "t")
        add_remote(self.repo_a, self.root / "remotes" / "repo_a.git")
        task = self.flow({"repo_b/src/a.sql": "select 1, 2;\n", "repo_a/a.sql": "select 10;\n"})
        (self.root / task / "COMMIT-MESSAGE.md").write_text("Shared subject\n\n## repo_b\nBody for b\n\n## repo_a\nBody for a\n", encoding="utf-8")
        self.promote_for_real(task)
        self.assertIn("Body for b", run_git(self.repo_b, "log", "-1", "--format=%B", BRANCH))
        self.assertIn("Body for a", run_git(self.repo_a, "log", "-1", "--format=%B", BRANCH))
        self.assertTrue(self.data(task)["promote"]["pushed"])
        (self.root / task / "COMMIT-MESSAGE.md").write_text("Subject\n\n## repo_b\nOnly b\n", encoding="utf-8")


class ProtectedTests(PushCase):
    def test_a_protected_branch_name_is_refused_at_the_dry_run_and_nothing_is_written(self) -> None:
        self.override({"repos_root": str(self.repos), "protected_branches": ["main", "feature/*"]})
        task = self.go({"repo_b/src/a.sql": "select 1, 2;\n"})
        failed = self.run_cli("task", "promote", "--task", task, "--dry-run", ok=False)
        self.assertIn(BRANCH, str(failed))
        self.assertIn("protected", str(failed))
        self.assert_untouched(self.repo_b)
        self.assertEqual(self.remote_branches(), ["main"])
        self.assertEqual(self.data(task)["promote"]["state"], "none")

    def test_a_per_repository_list_decides(self) -> None:
        self.override({"repos_root": str(self.repos), "repos": {"repo_b": {"protected_branches": ["FEATURE/ADD_*"]}}})  # case does not matter
        task = self.go({"repo_b/src/a.sql": "select 1, 2;\n"})
        self.run_cli("task", "promote", "--task", task, "--dry-run", ok=False)
        self.assert_untouched(self.repo_b)


class NoRemoteTests(PushCase):
    def test_a_repository_with_no_remote_is_committed_and_not_pushed(self) -> None:
        task = self.go({"repo_a/a.sql": "select 10;\n"})
        self.promote_for_real(task)
        record = self.data(task)["promote"]
        self.assertEqual(record["state"], "done")
        self.assertFalse(record["pushed"])
        self.assertEqual(record["remote"], "")
        self.assertEqual(record["commit"], run_git(self.repo_a, "rev-parse", BRANCH))
        self.assertEqual(porcelain(self.repo_a), [])
        self.assertEqual(accept.pushed_view(self.data(task))["state"], "committed")


class SecretTests(PushCase):
    def test_a_secret_holds_the_push_and_the_record_names_the_line_not_the_secret(self) -> None:
        secret = "password = 'hunter22xyz'"
        record = self.promote({"repo_b/src/a.sql": f"select 1;\n-- {secret}\n"})
        self.assertEqual(record["state"], "done")
        self.assertFalse(record["pushed"])
        self.assertEqual(self.remote_branches(), ["main"])  # nothing was pushed
        self.assertEqual(record["commit"], run_git(self.repo_b, "rev-parse", BRANCH))  # the commit stays local
        self.assertEqual(record["secret"], ["repo_b/src/a.sql:2"])
        self.assertNotIn("hunter22xyz", json.dumps(record))
        text = json.dumps(self.data(self.last)) + json.dumps(accept.view(self.data(self.last)) or {})
        self.assertNotIn("hunter22xyz", text)
        self.assertEqual(accept.pushed_view(self.data(self.last))["state"], "secret")
        tip = tasklife.promoted_tip(self.data(self.last))  # a secret also sets push_error: the hover still uses the secret words, with the places
        self.assertTrue(tip.startswith(messages.text("desk.accept.pushed.tip.secret", branch=BRANCH, commit=record["commit"][:12], error="repo_b/src/a.sql:2").split("\n")[0]), tip)
        self.assertIn("repo_b/src/a.sql:2", tip)
        summary = self.data(self.last)["deliver"]["summary"]  # the Accept card's line says secret too, not "the push failed"
        self.assertIn(messages.text("promote.summary.secret", name="repo_b", branch=BRANCH, commit=record["commit"][:12], places="repo_b/src/a.sql:2"), summary)
        self.assertNotIn(messages.text("desk.accept.pushed.tip.failed", branch="", commit="", error="").split("\n")[-1].split("{")[0], tip)

    def test_the_dry_run_already_sees_it_and_the_window_says_the_push_will_not_happen(self) -> None:
        import io

        task = self.go({"repo_b/src/a.sql": "select 1;\n-- api_key=abcd1234efgh5678\n"})
        result = self.dry_run(task)
        self.assertEqual(result["repos"][0]["secret"], ["repo_b/src/a.sql:2"])
        self.assertNotIn("abcd1234efgh5678", json.dumps(result))
        out = io.StringIO()
        self.approve_promote(task=task, out=out)
        self.assertIn(messages.text("promote.screen.step.secret", places="repo_b/src/a.sql:2"), out.getvalue())
        self.assertIn(messages.text("promote.screen.step.secret", places="repo_b/src/a.sql:2"), out.steps)
        self.assertNotIn("abcd1234efgh5678", out.getvalue())

    def test_a_line_that_was_there_before_is_not_a_hit_and_a_call_is_not_a_secret(self) -> None:
        self.assertEqual(promote_target.secret_lines(b"a\ntoken = fetch_token()\nx = 1\n", None), [])
        self.assertEqual(promote_target.secret_lines(b"a\npassword = 'hunter22xyz'\n", b"password = 'hunter22xyz'\n"), [])
        self.assertEqual(promote_target.secret_lines(b"a\npassword = 'hunter22xyz'\n", b"a\n"), [2])
        self.assertEqual(promote_target.secret_lines(b"\xff\xfe", None), [])

    def test_a_file_that_is_not_utf8_is_read_in_its_own_encoding_and_one_nobody_reads_is_a_hit(self) -> None:
        """1.9.4 review (blocker 6): a password in a Windows-1252 file with one accented letter, or in UTF-16, is found; text no encoding reads is held as a hit (`[0]`); a binary file (a zero byte, no UTF-16) has no lines."""
        secret = "password = 'hunter22xyz'\n"
        self.assertEqual(promote_target.secret_lines(("# caf\xe9\n" + secret).encode("cp1252"), None), [2])
        self.assertEqual(promote_target.secret_lines(secret.encode("utf-16"), None), [1])
        self.assertEqual(promote_target.secret_lines(secret.encode("utf-16-le"), None), [1])
        self.assertEqual(promote_target.secret_lines(secret.encode("utf-16-be"), None), [1])
        self.assertEqual(promote_target.secret_lines(("\ufeff" + secret).encode("utf-8"), None), [1])
        self.assertEqual(promote_target.secret_lines(("a\n" + secret).encode("cp1252"), ("a\n" + secret).encode("cp1252")), [])  # a line that was there before
        self.assertEqual(promote_target.secret_lines(b"\x81\x8d plain text no encoding reads\n", None), [0])
        self.assertEqual(promote_target.secret_lines(b"\x89PNG\x00\x01\x02\x03", None), [])


class PushFailureTests(PushCase):
    def test_a_remote_that_refuses_leaves_the_commit_and_says_why(self) -> None:
        hook = self.bare / "hooks" / "pre-receive"
        hook.write_text("#!/bin/sh\necho 'rejected by the test: no pushes today' >&2\nexit 1\n", encoding="utf-8")
        hook.chmod(0o755)
        record = self.promote({"repo_b/src/a.sql": "select 1, 2;\n"})
        self.assertEqual(record["state"], "done")  # the work is committed: the promote itself went through
        self.assertFalse(record["pushed"])
        self.assertIn("no pushes today", record["push_error"])
        self.assertNotIn("pushed_at", record)
        self.assertEqual(record["commit"], run_git(self.repo_b, "rev-parse", BRANCH))
        self.assertEqual(self.remote_branches(), ["main"])
        self.assertEqual(accept.pushed_view(self.data(self.last))["state"], "failed")
        self.assertEqual(self.data(self.last)["status"], "open")

    def test_a_branch_that_moved_on_the_remote_is_rejected_not_forced(self) -> None:
        other = self.root / "clone"
        run_git(self.root, "clone", "-q", str(self.bare), str(other))
        run_git(other, "config", "user.name", "o")
        run_git(other, "config", "user.email", "o@example.com")
        run_git(other, "switch", "-q", "-c", BRANCH)
        (other / "x.txt").write_text("theirs\n", encoding="utf-8")
        run_git(other, "add", "-A")
        run_git(other, "commit", "-q", "-m", "theirs")
        run_git(other, "push", "-q", "origin", BRANCH)
        theirs = run_git(self.bare, "rev-parse", BRANCH)
        record = self.promote({"repo_b/src/a.sql": "select 1, 2;\n"})
        self.assertFalse(record["pushed"])
        self.assertTrue(record["push_error"])
        self.assertEqual(run_git(self.bare, "rev-parse", BRANCH), theirs)  # their commit is still there

    def test_the_agent_is_told_what_failed_in_plain_words(self) -> None:
        item = {"remote": "origin", "pushed": False, "push_error": "remote rejected"}
        text = task_ops.promoted_text({"repos": [{"name": "repo_b", "base_ref": "main", "commit": "abc"}], "branch": BRANCH}, {"repos": {"repo_b": item}, "patch": "p", "pushed": False})
        self.assertIn(messages.text("promote.done.push_failed", name="repo_b", branch=BRANCH, commit="abc", remote="origin", error="remote rejected"), text)
        self.assertNotIn("ado pr create", text)

    def test_a_failure_after_writing_still_leaves_a_recovery_that_drops_the_committed_branch(self) -> None:
        import io
        from unittest import mock

        add_remote(self.repo_a, self.root / "remotes" / "repo_a.git")
        task = self.go({"repo_b/src/a.sql": "select 1, 2;\n", "repo_a/a.sql": "select 10;\n"})
        self.dry_run(task)
        self.approve(task)
        real = promote_target.write_repo

        def failing(root: Any, found: Any, repo: Dict[str, Any], branch: str, written: List[Any]) -> bool:
            if repo["name"] == "repo_b":  # repo_a goes first (sorted) and is committed; repo_b is written and committed, then fails
                real(root, found, repo, branch, written)
                raise OSError("disk full")
            return real(root, found, repo, branch, written)

        with mock.patch.object(promote_target, "write_repo", failing):
            with self.assertRaises(CommandError):
                task_ops.run_promote(self.root, task, False)
        record = self.data(task)["promote"]
        self.assertEqual(record["state"], "partial")
        self.assertEqual(self.remote_branches(), ["main"])  # nothing was pushed: the push comes after every repository
        self.assertEqual(run_git(self.bare.parent / "repo_a.git", "branch", "--format=%(refname:short)").split(), ["main"])
        self.assertTrue(record["recovery"])
        task_ops.recover(self.root, task, reader=lambda _p: record["plan_sha256"][:6], interactive=True, out=io.StringIO())
        for repo in (self.repo_b, self.repo_a):
            self.assertEqual(porcelain(repo), [])
            self.assertEqual(self.branches(repo), ["main"])  # the committed branch is dropped with `-D`
        self.assertEqual(self.data(task)["promote"]["state"], "none")


class KnowledgeBaseTests(PushCase):
    def kb(self, remote: bool) -> Path:
        path = make_repo(self.repos / "kb", {"README.md": "kb\n", "cards/a.md": "a\n"})
        if remote:
            add_remote(path, self.root / "remotes" / "kb.git")
        self.override({"repos_root": str(self.repos), "repos": {"kb": {"knowledge_base": True}}})
        return path

    def test_a_knowledge_base_with_a_remote_gets_a_branch_a_commit_and_a_push(self) -> None:
        kb = self.kb(True)
        task = self.flow({"kb/cards/a.md": "a changed\n"}, fetched=["kb/cards/a.md"])
        (self.root / task / "COMMIT-MESSAGE.md").write_text(MESSAGE, encoding="utf-8")
        self.promote_for_real(task)
        record = self.data(task)["promote"]
        self.assertTrue(record["pushed"])
        self.assertFalse(record.get("direct"))
        self.assertEqual(run_git(kb, "rev-parse", "main"), run_git(self.root / "remotes" / "kb.git", "rev-parse", "main"))  # main is as it was
        self.assertEqual(len(run_git(self.root / "remotes" / "kb.git", "rev-list", "--count", BRANCH).split()), 1)
        self.assertEqual(run_git(self.root / "remotes" / "kb.git", "log", "-1", "--format=%s", BRANCH), "Add a column to a.sql")  # the agent's message

    def test_a_knowledge_base_with_no_remote_is_committed_onto_its_base_branch_as_before(self) -> None:
        kb = self.kb(False)
        before = run_git(kb, "rev-parse", "main")
        task = self.flow({"kb/cards/a.md": "a changed\n"}, fetched=["kb/cards/a.md"])
        self.promote_for_real(task)
        record = self.data(task)["promote"]
        self.assertFalse(record["pushed"])
        self.assertNotEqual(run_git(kb, "rev-parse", "main"), before)
        self.assertEqual(record["commit"], run_git(kb, "rev-parse", "main"))
        self.assertEqual(self.branches(kb), ["main"])


class StaysOpenTests(PushCase):
    def test_the_board_does_not_close_a_promoted_task_and_the_person_accepts(self) -> None:
        record = self.promote({"repo_b/src/a.sql": "select 1, 2;\n"})
        task = self.last
        data = self.data(task)
        self.assertEqual(data["status"], "open")
        self.assertTrue(data["deliver"]["promoted"])
        self.assertFalse(hasattr(accept, "sweep"))  # nothing closes it on a clock any more
        # the agent stopped: the Stop hook leaves the accept mark, as for a delivered task
        tasklife.set_waiting(self.root, task, {"since": data["deliver"]["at"], "why": "accept"})
        data = self.data(task)
        self.assertEqual(tasklife.waiting(self.root, task, data)["why"], "accept")
        self.assertEqual(tasklife.waiting_text(data, "accept"), messages.text("task.waiting.accept.pushed"))
        view = accept.view(data)
        self.assertEqual(view["promoted"]["state"], "pushed")
        self.assertEqual(view["promoted"]["branch"], BRANCH)
        from core.paths import utc_now

        self.assertIn(messages.text("accept.status.pushed", date=utc_now()[:10]), (self.root / task / "TASK.md").read_text(encoding="utf-8"))
        accept.accept(self.root, task)
        self.assertEqual(self.data(task)["status"], "closed")

    def test_the_agent_may_deliver_after_a_promote(self) -> None:
        self.promote({"repo_b/src/a.sql": "select 1, 2;\n"})
        done = accept.deliver(self.root, self.last, summary="The pull request is open.")
        self.assertTrue(done["delivered"])
        self.assertEqual(self.data(self.last)["status"], "open")
        self.assertNotIn("promoted", self.data(self.last)["deliver"])

    def stopped(self) -> None:
        """The agent ends its turn (the Stop hook; a Stop the harness blocks once is answered, and the second one is the real one)."""
        from support import payload
        from taskcase import SESSION

        if self.hook(payload("Stop", SESSION)).get("decision") == "block":
            self.hook(payload("Stop", SESSION, stop_hook_active=True))

    def test_after_not_yet_the_accept_comes_back_when_the_agent_turn_ends(self) -> None:  # W1-09: only Close was left, the work still committed on its branch
        self.promote({"repo_b/src/a.sql": "select 1, 2;\n"})
        task = self.last
        summary = self.data(task)["deliver"]["summary"]
        self.stopped()
        self.assertEqual(tasklife.waiting(self.root, task, self.data(task))["why"], "accept")
        tasklife.set_waiting(self.root, task, None)  # "Not yet": the board sends the person's words and takes the card away
        self.prompt("Not yet: say in the log why the column is needed.")
        self.assertIsNone(accept.view(self.data(task)), "while the agent works there is nothing to accept")
        self.assertNotEqual(tasklife.waiting(self.root, task, self.data(task))["why"], "accept")
        self.stopped()
        data = self.data(task)
        self.assertEqual(tasklife.waiting(self.root, task, data)["why"], "accept")
        self.assertEqual(accept.view(data)["summary"], summary)
        self.assertEqual(accept.view(data)["promoted"]["branch"], BRANCH)
        accept.accept(self.root, task)
        self.assertEqual(self.data(task)["status"], "closed")

    def test_after_not_yet_an_agent_delivery_still_comes_first(self) -> None:
        self.promote({"repo_b/src/a.sql": "select 1, 2;\n"})
        task = self.last
        self.stopped()
        self.prompt("Not yet: open the pull request.")
        accept.deliver(self.root, task, summary="The pull request is open.")
        self.stopped()
        self.assertEqual(accept.view(self.data(task))["summary"], "The pull request is open.")

    def test_the_words_when_nothing_was_pushed(self) -> None:
        data = {"deliver": {"promoted": True}, "promote": {"state": "done", "branch": "feature/x", "pushed": False, "push_error": "x"}}
        self.assertEqual(tasklife.waiting_text(data, "accept"), messages.text("task.waiting.accept.failed"))
        data["promote"] = {"state": "done", "branch": "feature/x", "pushed": False}
        self.assertEqual(tasklife.waiting_text(data, "accept"), messages.text("task.waiting.accept.committed"))
        self.assertEqual(tasklife.waiting_text({"deliver": {}}, "accept"), messages.text("task.waiting.accept"))


if __name__ == "__main__":
    unittest.main()
