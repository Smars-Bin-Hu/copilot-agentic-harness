"""`task archive` (M15-6): closed tasks move out of the repository, with an index; open ones stay."""

from __future__ import annotations

import json
import shutil
import tempfile
import time
from pathlib import Path
from unittest import mock

from taskcase import TASK, TaskCase

from core import tasks
from modules.task import task as task_ops
from modules.task import taskarchive
from modules.task.common import CommandError


class ArchiveTests(TaskCase):
    def setUp(self) -> None:
        super().setUp()
        self.new(name="done1", kind="qa")
        self.new(name="done2", kind="qa")
        self.new(name="busy", kind="qa")
        for name in ("done1", "done2"):
            task_ops.close(self.root, name)
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.shelf = Path(holder.name) / "archive"

    def test_the_list_says_what_can_go_and_why_not(self) -> None:
        result = taskarchive.archive(self.root, [])
        self.assertEqual(sorted(row["name"] for row in result["can_archive"]), ["done1", "done2"])
        self.assertIn("busy", [row["name"] for row in result["cannot"]])

    def test_a_task_whose_run_is_on_or_waits_for_answers_is_not_archived(self) -> None:
        """Row 4: `questions` is a live run, like `on`; an `off` run (or none) lets the task go."""
        for state, can in (("on", False), ("questions", False), ("off", True)):
            with task_ops.locked(self.root, f"{tasks.TASKS_DIR}/done1") as data:
                data["autorun"] = {"state": state}
            row = [item for item in taskarchive.candidates(self.root) if item["name"] == "done1"][0]
            self.assertEqual(row["why_not"] == "", can, state)
    def test_a_dry_run_moves_nothing(self) -> None:
        result = taskarchive.archive(self.root, ["done1"], to=str(self.shelf))
        self.assertEqual([row["name"] for row in result["would_move"]], ["done1"])
        self.assertTrue((self.root / tasks.TASKS_DIR / "done1").is_dir())
        self.assertFalse(self.shelf.exists())

    def test_apply_moves_the_folder_and_its_report_and_writes_the_index(self) -> None:
        report = self.root / ".workspace" / "reports" / "tasks" / "done1"
        report.mkdir(parents=True, exist_ok=True)
        (report / "report.md").write_text("r", encoding="utf-8")
        result = taskarchive.archive(self.root, ["done1"], to=str(self.shelf), apply=True, keep=True)
        self.assertEqual(result["archived"], ["done1"])
        self.assertFalse((self.root / tasks.TASKS_DIR / "done1").exists())
        self.assertTrue((self.shelf / "done1" / ".task").is_dir())
        self.assertTrue((self.shelf / "done1" / "_report" / "report.md").is_file())
        self.assertFalse(report.exists())
        self.assertEqual(json.loads((self.shelf / "archive.json").read_text(encoding="utf-8"))["tasks"][0]["name"], "done1")
        self.assertIn("| done1 |", (self.shelf / "ARCHIVE.md").read_text(encoding="utf-8"))
        self.assertEqual(taskarchive.remembered(self.root), str(self.shelf.resolve()))
        # the next run uses the folder kept, and adds to the index
        taskarchive.archive(self.root, [], everything=True, apply=True)
        self.assertEqual([row["name"] for row in json.loads((self.shelf / "archive.json").read_text(encoding="utf-8"))["tasks"]], ["done1", "done2"])
        self.assertEqual((self.shelf / "ARCHIVE.md").read_text(encoding="utf-8").count("# "), 1)

    def test_the_index_file_shows_local_time_like_the_terminal_does(self) -> None:
        from core import render

        taskarchive.archive(self.root, ["done1"], to=str(self.shelf), apply=True)
        entry = json.loads((self.shelf / "archive.json").read_text(encoding="utf-8"))["tasks"][0]
        self.assertIn(f"| {render.local_time(entry['closed_at'])} | {render.local_time(entry['archived_at'])} |", (self.shelf / "ARCHIVE.md").read_text(encoding="utf-8"))

    def test_a_person_at_a_terminal_is_told_what_to_do_and_the_agent_what_to_ask(self) -> None:
        import io
        from contextlib import redirect_stdout
        import cli

        listed = taskarchive.archive(self.root, [])
        self.assertNotEqual(listed["next"], listed["_next_person"])
        out = io.StringIO()
        with mock.patch.dict("os.environ", {"HARNESS_ROOT": str(self.root)}), mock.patch("cli.output.as_text", return_value=True), redirect_stdout(out):
            cli.main(["task", "archive"])
        self.assertNotIn(listed["next"][:8], out.getvalue())  # what is meant for the agent is not shown to the person
        self.assertIn("--apply", out.getvalue())
        piped = io.StringIO()
        with mock.patch.dict("os.environ", {"HARNESS_ROOT": str(self.root)}), mock.patch("cli.output.as_text", return_value=False), redirect_stdout(piped):
            cli.main(["task", "archive"])
        self.assertEqual(json.loads(piped.getvalue())["next"], listed["next"])
        self.assertNotIn("_next_person", piped.getvalue())

    def test_a_task_moved_back_by_hand_is_on_the_board_again_and_archives_once_more_with_one_entry(self) -> None:
        from modules.task import taskboard

        taskboard.board_rows(self.root, True)  # makes the report page, which goes with the task
        taskarchive.archive(self.root, ["done1"], to=str(self.shelf), apply=True)
        self.assertNotIn("done1", [row["name"] for row in taskboard.board_rows(self.root, True)[0]["tasks"]])
        shutil.move(str(self.shelf / "done1"), str(self.root / tasks.TASKS_DIR / "done1"))
        rows, problems = taskboard.board_rows(self.root, True)
        back = {row["name"]: row for row in rows["tasks"]}["done1"]
        self.assertEqual((back["status"], problems), ("closed", []))
        self.assertIsNotNone(back["brief"])
        self.assertTrue((self.root / ".workspace" / "reports" / "tasks" / "done1" / "report.html").is_file())
        taskarchive.archive(self.root, ["done1"], to=str(self.shelf), apply=True)
        index = json.loads((self.shelf / "archive.json").read_text(encoding="utf-8"))["tasks"]
        self.assertEqual([row["name"] for row in index], ["done1"])
        self.assertEqual((self.shelf / "ARCHIVE.md").read_text(encoding="utf-8").count("| done1 |"), 2)  # the log has both runs

    def test_an_open_task_stops_all_of_it(self) -> None:
        with self.assertRaises(CommandError):
            taskarchive.archive(self.root, ["done1", "busy"], to=str(self.shelf), apply=True)
        self.assertTrue((self.root / tasks.TASKS_DIR / "done1").is_dir())

    def test_a_second_task_of_an_archived_name_gets_a_folder_of_its_own_and_both_stay_in_the_index(self) -> None:
        """1.9.15: the name of an archived task is free again, so a later task of that name is archived too. It moves to `<name>-2`; the first one is not written over, and its entry stays."""
        taskarchive.archive(self.root, ["done1"], to=str(self.shelf), apply=True, keep=True)
        (self.shelf / "done1" / "FIRST.md").write_text("the first one", encoding="utf-8")
        self.new(name="done1", kind="qa")  # the same name, a new task
        task_ops.close(self.root, "done1")
        plan = taskarchive.archive(self.root, ["done1"], to=str(self.shelf))
        self.assertEqual(Path(plan["would_move"][0]["to"]).name, "done1-2", "the dry run says where it would go")
        result = taskarchive.archive(self.root, ["done1"], to=str(self.shelf), apply=True)
        self.assertEqual(result["archived"], ["done1"])
        self.assertTrue((self.shelf / "done1" / "FIRST.md").is_file(), "the first one is as it was")
        self.assertTrue((self.shelf / "done1-2" / ".task").is_dir())
        self.assertFalse((self.root / tasks.TASKS_DIR / "done1").exists())
        index = json.loads((self.shelf / "archive.json").read_text(encoding="utf-8"))["tasks"]
        self.assertEqual([(row["name"], taskarchive.place_of(row)) for row in index], [("done1", "done1"), ("done1", "done1-2")])
        self.assertIn("| done1 (done1-2) |", (self.shelf / "ARCHIVE.md").read_text(encoding="utf-8"))
        self.new(name="done1", kind="qa")  # and a third
        task_ops.close(self.root, "done1")
        taskarchive.archive(self.root, ["done1"], to=str(self.shelf), apply=True)
        self.assertTrue((self.shelf / "done1-3" / ".task").is_dir())
        self.assertEqual(len(json.loads((self.shelf / "archive.json").read_text(encoding="utf-8"))["tasks"]), 3)

    def test_the_old_chat_of_the_second_task_is_pruned_in_its_own_folder(self) -> None:
        from modules.task import chatrounds

        taskarchive.archive(self.root, ["done1"], to=str(self.shelf), apply=True, keep=True)
        self.new(name="done1", kind="qa")
        task_ops.close(self.root, "done1")
        taskarchive.archive(self.root, ["done1"], to=str(self.shelf), apply=True)
        for place in ("done1", "done1-2"):
            (self.shelf / place / tasks.STATE_DIR / chatrounds.FILE_NAME).write_text("{}\n", encoding="utf-8")
        removed = taskarchive.prune_transcripts(self.root, str(self.shelf), now=time.time() + 400 * 86400)
        self.assertEqual(sorted(removed), ["done1", "done1-2"])
        self.assertFalse((self.shelf / "done1-2" / tasks.STATE_DIR / chatrounds.FILE_NAME).exists())

    def test_the_folder_must_be_absolute_and_outside_the_tasks(self) -> None:
        for bad in ("archive", str(self.root / tasks.TASKS_DIR / "x"), ""):
            with self.assertRaises(CommandError):
                taskarchive.archive(self.root, ["done1"], to=bad)

    def test_a_broken_index_stops_before_anything_moves(self) -> None:
        self.shelf.mkdir(parents=True)
        (self.shelf / taskarchive.INDEX_JSON).write_text("{not json", encoding="utf-8")
        with self.assertRaises(CommandError):
            taskarchive.archive(self.root, ["done1"], to=str(self.shelf), apply=True)
        self.assertTrue((self.root / tasks.TASKS_DIR / "done1").is_dir())
        self.assertEqual((self.shelf / taskarchive.INDEX_JSON).read_text(encoding="utf-8"), "{not json")

    def test_a_failure_halfway_leaves_the_moved_tasks_in_the_index(self) -> None:
        real = shutil.move
        calls = []

        def move(source, target):
            calls.append(source)
            if "done2" in str(source):
                raise OSError("in use")
            return real(source, target)

        with mock.patch.object(taskarchive.shutil, "move", side_effect=move):
            with self.assertRaises(OSError):
                taskarchive.archive(self.root, ["done1", "done2"], to=str(self.shelf), apply=True)
        listed = json.loads((self.shelf / taskarchive.INDEX_JSON).read_text(encoding="utf-8"))["tasks"]
        self.assertEqual([entry["name"] for entry in listed], ["done1"])

    def test_the_cli_lists_by_itself(self) -> None:
        result = self.run_cli("task", "archive")
        self.assertIn("can_archive", result)
        self.assertTrue((self.root / TASK).parent.is_dir())
