"""promote can delete files: `task delete`, the plan, the run, the saved copy and the recovery. A file the task made itself is only taken out of `DEV/`."""

from __future__ import annotations

import io
import json
import subprocess
import unittest
from pathlib import Path
from typing import Any, List

import support  # noqa: F401  (puts the engine on sys.path)
from modules.task import promote_target, task as task_ops
from test_kb import KbCase
from test_promote import BRANCH, PromoteCase, porcelain
from support import run_git


class DeleteCase(PromoteCase):
    def delete_flow(self, deletes: List[str], outputs: Any = None, branch: str = BRANCH) -> str:
        """A task that deletes `deletes` (`<repo>/<path>`, fetched first) and writes `outputs`. Returns the task folder."""
        fetched = list(deletes) + [key for key in (outputs or {}) if key in ("repo_b/src/a.sql",)]
        task = self.flow(outputs or {}, fetched=fetched, branch=branch)
        self.run_cli("task", "delete", "--task", task, *deletes)
        return task


class PlanAndRunTests(DeleteCase):
    def test_the_plan_lists_the_delete(self) -> None:
        request_id = self.delete_flow(["repo_b/src/b.sql"])
        result = self.dry_run(request_id)
        self.assertEqual([(f["path"], f["action"]) for f in result["files"]], [("repo_b/src/b.sql", "delete")])
        self.assertEqual((result["files"][0]["added"], result["files"][0]["removed"]), (0, 1))
        self.assertNotIn("diff", result["files"][0])
        self.assertEqual(self.request(request_id)["promote"]["state"], "dry_run")

    def test_the_approval_screen_says_which_files_are_deleted(self) -> None:
        request_id = self.delete_flow(["repo_b/src/b.sql"])
        self.dry_run(request_id)
        screen = io.StringIO()
        plan = self.request(request_id)["promote"]["plan_sha256"]
        task_ops.approve_promote(self.root, request_id, reader=lambda _prompt: plan[:6], interactive=True, out=screen)
        text = screen.getvalue()
        self.assertIn("delete", text)
        self.assertIn("会被删除", text)
        review = (self.root / request_id / "PROMOTE-PLAN.diff").read_text(encoding="utf-8")  # the diff is read in the editor
        self.assertIn("deleted file", review)
        self.assertIn("-select 2;", review)
        self.assertIn("PROMOTE-PLAN.diff", text)

    def test_the_file_is_deleted_on_the_new_branch_and_committed(self) -> None:
        request_id = self.delete_flow(["repo_b/src/b.sql"])
        main = self.main_commit(self.repo_b)
        self.dry_run(request_id)
        self.approve(request_id)
        self.promote_now(request_id)
        self.assertEqual(run_git(self.repo_b, "symbolic-ref", "--short", "HEAD"), "main")
        self.assertEqual(run_git(self.repo_b, "rev-parse", f"{BRANCH}~1"), main)  # committed (1.9.4)
        self.assertEqual(porcelain(self.repo_b), [])
        self.assertEqual(run_git(self.repo_b, "show", "--name-status", "--format=", BRANCH), "D\tsrc/b.sql")
        self.assertNotIn("src/b.sql", run_git(self.repo_b, "ls-tree", "-r", "--name-only", BRANCH).split())
        self.assertEqual(run_git(self.repo_b, "show", "main:src/b.sql"), "select 2;")
        self.assertEqual(self.request(request_id)["promote"]["files"][0]["action"], "delete")

    def test_a_folder_that_lost_its_last_file_goes_too(self) -> None:
        request_id = self.delete_flow(["repo_b/docs/x.md"])
        self.dry_run(request_id)
        self.approve(request_id)
        self.promote_now(request_id)
        run_git(self.repo_b, "switch", "-q", BRANCH)  # it was switched back to main
        self.assertFalse((self.repo_b / "docs").exists())
        self.assertTrue((self.repo_b / "src").is_dir())

    def test_a_rename_is_a_create_and_a_delete(self) -> None:
        request_id = self.delete_flow(["repo_b/src/b.sql"], outputs={"repo_b/src/c.sql": "select 2;\n"})
        result = self.dry_run(request_id)
        self.assertEqual(sorted((f["path"], f["action"]) for f in result["files"]), [("repo_b/src/b.sql", "delete"), ("repo_b/src/c.sql", "create")])
        self.approve(request_id)
        self.promote_now(request_id)
        self.assertEqual(porcelain(self.repo_b), [])  # committed (1.9.4)
        self.assertEqual(run_git(self.repo_b, "show", "--name-status", "--format=", BRANCH), "R100\tsrc/b.sql\tsrc/c.sql")  # git sees the rename
        self.assertEqual(run_git(self.repo_b, "show", f"{BRANCH}:src/c.sql"), "select 2;")

    def test_the_deleted_file_and_the_patch_are_saved_in_dev(self) -> None:
        request_id = self.delete_flow(["repo_b/src/b.sql"])
        self.dry_run(request_id)
        self.approve(request_id)
        self.promote_now(request_id)
        dev = self.root / request_id / "DEV"
        self.assertEqual((dev / "_deleted" / "repo_b" / "src" / "b.sql").read_text(encoding="utf-8"), "select 2;\n")
        patch = (dev / f"{task_ops.name_of(request_id)}.patch").read_text(encoding="utf-8")
        for needle in ("diff --git a/repo_b/src/b.sql", "deleted file", "+++ /dev/null", "-select 2;"):
            self.assertIn(needle, patch)

    def test_main_changed_after_the_file_was_fetched(self) -> None:
        request_id = self.delete_flow(["repo_b/src/b.sql"])
        (self.repo_b / "src" / "b.sql").write_text("select 22;\n", encoding="utf-8")
        run_git(self.repo_b, "commit", "-aqm", "change b")
        self.assertIn("变了", self.refused("task", "promote", "--task", request_id, "--dry-run"))

    def test_main_lost_the_file_after_it_was_fetched(self) -> None:
        request_id = self.delete_flow(["repo_b/src/b.sql"])
        run_git(self.repo_b, "rm", "-q", "src/b.sql")
        run_git(self.repo_b, "commit", "-qm", "remove b")
        self.assertIn("没有了", self.refused("task", "promote", "--task", request_id, "--dry-run"))

    def test_the_plan_digest_changes_when_a_delete_is_added(self) -> None:
        first = self.delete_flow(["repo_b/src/b.sql"])
        one = self.dry_run(first)["plan_sha256"]
        self.end(first)
        two = self.dry_run(self.delete_flow(["repo_b/src/b.sql"], outputs={"repo_b/src/c.sql": "select 2;\n"}, branch="feature/other"))["plan_sha256"]
        self.assertNotEqual(one, two)


STRAY = "repo_b/docs/system.md.new"  # a file the agent made by mistake: main does not have it


class NewFileTests(DeleteCase):
    """`task delete` of a file the task made itself. It used to answer "fetch it first", and `task fetch` answered "main does not have it: a new file needs no fetch"."""

    def actions(self, result: Any) -> List[Any]:
        return sorted((item["path"], item["action"]) for item in result["files"])

    def test_a_file_the_task_made_is_taken_out_of_dev(self) -> None:
        task = self.flow({"repo_b/src/a.sql": "select 1, 2;\n", STRAY: "draft\n"}, fetched=["repo_b/src/a.sql"])
        self.assertIn((STRAY, "create"), self.actions(self.run_cli("task", "diff", "--task", task)))
        result = self.run_cli("task", "delete", "--task", task, STRAY)
        self.assertEqual(result["removed"], [STRAY])
        self.assertIn("任务自己新建的文件", result["removed_note"])
        self.assertEqual(result["deletes"], [])  # nothing is deleted in the repository
        self.assertNotIn("next", result)  # the hint is about a rename: for a file marked for deletion only
        self.assertFalse(self.dev(STRAY, task=task).exists())
        self.assertEqual(self.data(task)["deletes"], [])
        self.assertEqual([event for event in self.data(task)["events"] if event["what"] == "delete"], [])  # "marked for deletion" in the report: not said of it
        self.assertEqual(self.actions(self.run_cli("task", "diff", "--task", task)), [("repo_b/src/a.sql", "modify")])
        self.assertEqual(self.actions(self.dry_run(task)), [("repo_b/src/a.sql", "modify")])
        self.assert_untouched(self.repo_b)

    def test_a_fetched_file_is_marked_as_before(self) -> None:
        task = self.flow({}, fetched=["repo_b/src/b.sql"])
        result = self.run_cli("task", "delete", "--task", task, "repo_b/src/b.sql")
        self.assertEqual(sorted(result), ["deletes", "next", "task"])
        self.assertEqual((result["task"], result["deletes"]), (task, ["repo_b/src/b.sql"]))
        self.assertIn("改名或移动", result["next"])
        self.assertFalse(self.dev("repo_b/src/b.sql", task=task).exists())
        self.assertEqual(self.data(task)["deletes"], ["repo_b/src/b.sql"])
        self.assertEqual([event["detail"] for event in self.data(task)["events"] if event["what"] == "delete"], ["repo_b/src/b.sql"])
        self.assertEqual(self.actions(self.dry_run(task)), [("repo_b/src/b.sql", "delete")])

    def test_a_new_file_and_a_fetched_one_in_one_call(self) -> None:
        task = self.flow({STRAY: "draft\n"}, fetched=["repo_b/src/b.sql"])
        result = self.run_cli("task", "delete", "--task", task, STRAY, "repo_b/src/b.sql", STRAY)
        self.assertEqual((result["removed"], result["deletes"]), ([STRAY], ["repo_b/src/b.sql"]))
        self.assertIn("next", result)
        self.assertEqual([event["detail"] for event in self.data(task)["events"] if event["what"] == "delete"], ["repo_b/src/b.sql"])
        self.assertEqual(self.actions(self.dry_run(task)), [("repo_b/src/b.sql", "delete")])

    def test_a_file_main_has_and_the_task_did_not_fetch_is_still_sent_to_fetch(self) -> None:
        task = self.flow({"repo_b/docs/x.md": "by hand\n"}, fetched=["repo_b/src/a.sql"])
        refused = self.refused("task", "delete", "--task", task, "repo_b/docs/x.md")
        self.assertIn("还没有从 main 取过", refused)
        self.assertIn("task fetch repo_b/docs/x.md", refused)
        self.assertEqual(self.dev("repo_b/docs/x.md", task=task).read_text(encoding="utf-8"), "by hand\n")
        self.fetch("repo_b/docs/x.md", "--overwrite", task=task)  # what the answer says to do works
        self.assertEqual(self.run_cli("task", "delete", "--task", task, "repo_b/docs/x.md")["deletes"], ["repo_b/docs/x.md"])

    def test_a_path_that_is_nowhere_is_not_sent_to_fetch(self) -> None:
        task = self.flow({STRAY: "draft\n"}, fetched=["repo_b/src/a.sql"])
        refused = self.refused("task", "delete", "--task", task, "repo_b/docs/nothing.md")
        self.assertIn("没有可删的", refused)
        self.assertNotIn("task fetch", refused)

    def test_a_folder_is_not_sent_to_fetch(self) -> None:
        """It was: "fetch it first", the fetch took the files of the folder, and the same answer came again."""
        task = self.flow({"repo_b/newdir/one.md": "x\n"}, fetched=["repo_b/docs"])
        for folder in ("repo_b/docs", "repo_b/src", "repo_b/newdir"):  # main has it and its files are fetched; main has it; the task made it
            refused = self.refused("task", "delete", "--task", task, folder)
            self.assertIn("是文件夹", refused, folder)
            self.assertNotIn("task fetch", refused, folder)
        self.assertTrue(self.dev("repo_b/docs/x.md", task=task).is_file())
        self.assertEqual(self.run_cli("task", "delete", "--task", task, "repo_b/newdir/one.md", "repo_b/docs/x.md")["removed"], ["repo_b/newdir/one.md"])
        self.assertEqual(self.data(task)["deletes"], ["repo_b/docs/x.md"])

    def test_a_repository_the_task_has_not_read_yet(self) -> None:
        task = self.flow({"repo_a/stray.sql": "x\n", "repo_a/a.sql": "select 9, 1;\n"}, fetched=[])
        self.assertEqual(self.data(task)["targets"], {})  # no commit is fixed: main is asked as it is now
        self.assertIn("还没有从 main 取过", self.refused("task", "delete", "--task", task, "repo_a/a.sql"))
        self.assertTrue(self.dev("repo_a/a.sql", task=task).is_file())
        self.assertEqual(self.run_cli("task", "delete", "--task", task, "repo_a/stray.sql")["removed"], ["repo_a/stray.sql"])
        self.assertEqual(self.data(task)["targets"], {})  # and the look fixes none

    def test_one_bad_path_changes_nothing(self) -> None:
        task = self.flow({STRAY: "draft\n"}, fetched=["repo_b/src/b.sql"])
        self.assertIn("没有可删的", self.refused("task", "delete", "--task", task, "repo_b/src/b.sql", STRAY, "repo_b/docs/nothing.md"))
        self.assertTrue(self.dev("repo_b/src/b.sql", task=task).is_file())
        self.assertTrue(self.dev(STRAY, task=task).is_file())
        self.assertEqual(self.data(task)["deletes"], [])

    def test_a_dry_run_made_before_no_longer_stands(self) -> None:
        task = self.flow({"repo_b/src/a.sql": "select 1, 2;\n", STRAY: "draft\n"}, fetched=["repo_b/src/a.sql"])
        self.assertIn((STRAY, "create"), self.actions(self.dry_run(task)))
        self.run_cli("task", "delete", "--task", task, STRAY)
        self.assertEqual(self.request(task)["promote"]["state"], "none")  # the plan the person would approve listed the file

    def test_a_fetched_file_named_in_other_letters_is_not_taken_for_a_new_one(self) -> None:
        """A Mac and Windows find `docs/X.md` when the file is `docs/x.md`: the copy of a fetched file, with the work in it, would go as "a file the task made"."""
        task = self.flow({"repo_b/docs/x.md": "the work\n"}, fetched=["repo_b/docs/x.md"])
        self.assertIn("没有可删的", self.refused("task", "delete", "--task", task, "repo_b/docs/X.md"))
        self.assertEqual(self.dev("repo_b/docs/x.md", task=task).read_text(encoding="utf-8"), "the work\n")
        self.assertEqual(self.data(task)["deletes"], [])

    def test_after_the_write_back_a_new_file_stays(self) -> None:
        """It is committed on the branch by then: "no longer written back" would not be true."""
        task = self.flow({"repo_b/src/a.sql": "select 1, 2;\n", STRAY: "draft\n"}, fetched=["repo_b/src/a.sql"])
        self.promote_for_real(task)
        self.assertEqual(self.request(task)["promote"]["state"], "done")
        self.assertIn("已经 promote 过", self.refused("task", "delete", "--task", task, STRAY))
        self.assertTrue(self.dev(STRAY, task=task).is_file())

    def test_what_main_has_as_a_link_is_not_sent_to_fetch(self) -> None:
        """`task fetch` refuses a link or a submodule: "fetch it first" was a circle here too."""
        try:
            (self.repo_b / "src" / "link.sql").symlink_to("a.sql")
        except (OSError, NotImplementedError):
            self.skipTest("this machine makes no links")
        run_git(self.repo_b, "add", "-A")
        run_git(self.repo_b, "commit", "-qm", "a link")
        task = self.flow({"repo_b/src/link.sql": "by hand\n"}, fetched=[])
        refused = self.refused("task", "delete", "--task", task, "repo_b/src/link.sql")
        self.assertIn("不是普通文件", refused)
        self.assertNotIn("task fetch", refused)
        self.assertTrue(self.dev("repo_b/src/link.sql", task=task).is_file())

    def test_a_link_in_dev_goes_and_what_it_points_at_stays(self) -> None:
        task = self.flow({"repo_b/src/new.sql": "select 3;\n"}, fetched=[])
        outside = self.root / "outside.txt"
        outside.write_text("keep\n", encoding="utf-8")
        outside.chmod(0o444)
        self.addCleanup(outside.chmod, 0o644)  # the folder of the test is deleted afterwards
        try:
            self.dev("repo_b/to-file", task=task).symlink_to(outside)
            self.dev("repo_b/to-nothing", task=task).symlink_to(self.root / "nothing-there")
        except (OSError, NotImplementedError):
            self.skipTest("this machine makes no links")
        result = self.run_cli("task", "delete", "--task", task, "repo_b/to-file", "repo_b/to-nothing")
        self.assertEqual(result["removed"], ["repo_b/to-file", "repo_b/to-nothing"])
        for name in ("repo_b/to-file", "repo_b/to-nothing"):
            self.assertFalse(self.dev(name, task=task).is_symlink(), name)
        self.assertEqual(outside.read_text(encoding="utf-8"), "keep\n")
        self.assertEqual(outside.stat().st_mode & 0o222, 0)  # still read-only: nothing was done through the link

    def test_a_link_out_of_dev_is_not_followed(self) -> None:
        task = self.flow({"repo_b/src/new.sql": "select 3;\n"}, fetched=[])
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "victim.txt").write_text("keep\n", encoding="utf-8")
        try:
            self.dev("repo_b/out", task=task).symlink_to(outside, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("this machine makes no links")
        self.assertIn("没有可删的", self.refused("task", "delete", "--task", task, "repo_b/out/victim.txt"))
        self.assertEqual((outside / "victim.txt").read_text(encoding="utf-8"), "keep\n")


class KnowledgeBaseTests(KbCase):
    def test_a_stray_file_of_a_kb_task_is_taken_out(self) -> None:
        """Where it was seen: a `kb` task, the knowledge base as the repository."""
        stray = "kb/systems/ords/system.md.new"
        self.kb_task({"kb/orders/delay.md": "new\n", stray: "placeholder\n"}, ["kb/orders/delay.md"])
        self.assertEqual(self.run_cli("task", "delete", stray)["removed"], [stray])
        self.assertFalse(self.dev(stray).exists())
        plan = self.run_cli("task", "promote", "--dry-run")
        self.assertEqual([(item["path"], item["action"]) for item in plan["files"]], [("kb/orders/delay.md", "modify")])


class RecoveryTests(DeleteCase):
    def test_a_deleted_file_is_put_back_with_restore(self) -> None:
        repo = {"path": "/x/repo_b", "base_ref": "main", "current_branch": "main"}
        written = [
            {"relative": "src/b.sql", "action": "delete"},
            {"relative": "src/a.sql", "action": "modify"},
            {"relative": "src/new.sql", "action": "create"},
        ]
        steps = promote_target.recovery_steps(repo, BRANCH, True, written)
        self.assertEqual(steps[0]["git"], ["restore", "--", "src/b.sql", "src/a.sql"])
        self.assertEqual(steps[1]["git"], ["clean", "-f", "--", "src/new.sql"])

    def test_recover_brings_a_deleted_file_back(self) -> None:
        request_id = self.delete_flow(["repo_b/src/b.sql"])
        self.dry_run(request_id)
        self.approve(request_id)
        # a failure after the delete: the same record `partial` would hold
        found = promote_target.common.load_targets(self.root)
        item = {"relative": "src/b.sql", "action": "delete"}
        repo = {"path": str(self.repo_b), "base_ref": "main", "current_branch": "main", "name": "repo_b"}
        run_git(self.repo_b, "switch", "-c", BRANCH, "main")
        (self.repo_b / "src" / "b.sql").unlink()
        self.assertEqual(porcelain(self.repo_b), [" D src/b.sql"])
        steps = promote_target.recovery_steps(repo, BRANCH, True, [item])
        results = promote_target.run_recovery(steps, BRANCH, found.timeout)
        self.assertTrue(all(r["status"] in ("done", "skipped") for r in results), results)
        self.assertEqual((self.repo_b / "src" / "b.sql").read_text(encoding="utf-8"), "select 2;\n")
        self.assertEqual(self.branches(self.repo_b), ["main"])


if __name__ == "__main__":
    unittest.main()
